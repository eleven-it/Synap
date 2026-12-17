# -*- coding: utf-8 -*-
"""
Migración MPR multi-línea en un solo paso (``manage.py mpr_migrar_multilinea``).

Automatiza el procedimiento que antes era manual:

1. Diagnóstico de solo lectura (esquema, partes por estado, renglones que tocaría cada
   versión del backfill, renglones en riesgo, daño previo).
2. Precheck: código del proveedor parchado (verificado por comportamiento contra tablas
   TEMPORARY, no por texto), permisos MySQL, ``mysqldump`` disponible, snapshot libre.
3. Snapshot (``snap_mpr_parte_linea_<ts>`` / ``snap_mpr_parte_<ts>``) + ``mysqldump`` de las
   tablas ``mpr_*`` y de los snapshots. Aborta si el dump falla.
4. Control de ventana: después del dump vuelve a comparar contra el snapshot; si alguien
   cargó o aprobó partes mientras tanto, aborta antes de migrar.
5. Proveedores en orden: ``mpr_core_tables``, ``mpr_maquina_linea_trazabilidad``,
   ``mpr_roster_multi_turno``, ``mpr_roster_lineas_apoyo`` (idempotentes).
6. Verificación contra el snapshot: lo único que puede cambiar es el backfill esperado
   (renglones de partes aprobados con declarada 0 y aprobada NULL → cantidad) y la cantidad
   tiene que coincidir con lo que informa el proveedor. Cualquier otra diferencia (o un parte
   nuevo/modificado) hace fallar la verificación.
7. Si la verificación falla: rollback de ``cantidad_declarada`` / ``cantidad_aprobada`` desde el
   snapshot dentro de una transacción. El DDL no se puede deshacer así: se informa cómo
   restaurar desde el dump.

Las funciones de evaluación (diagnóstico, verificación, plan de rollback, permisos) son puras
para poder testearlas sin MySQL.
"""

from __future__ import annotations

import datetime as _dt
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple

PROVEEDORES: Tuple[str, ...] = (
    "mpr_core_tables",
    "mpr_maquina_linea_trazabilidad",
    "mpr_roster_multi_turno",
    "mpr_roster_lineas_apoyo",
)
PROVEEDOR_BACKFILL = "mpr_maquina_linea_trazabilidad"

PRIVILEGIOS_REQUERIDOS: Tuple[str, ...] = (
    "SELECT",
    "INSERT",
    "UPDATE",
    "CREATE",
    "ALTER",
    "INDEX",
    "CREATE TEMPORARY TABLES",
)

ESTADOS_EN_RIESGO = ("borrador", "pendiente")
ESTADO_DEFAULT_AL_CREAR = "aprobado"  # DEFAULT de mpr_parte.estado al agregarse la columna

EXIT_OK = 0
EXIT_PRECHECK = 1
EXIT_VERIFICACION_ROLLBACK_OK = 2
EXIT_ROLLBACK_INCOMPLETO = 3

LOCK_NAME = "synap_mpr_migrar_multilinea"


class MigracionAbortada(Exception):
    """Precheck o control de ventana fallido: no se modificó nada de datos."""


def _q(nombre: str) -> str:
    return "`" + nombre.replace("`", "``") + "`"


# ---------------------------------------------------------------------------
# Modelo de datos en memoria
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Renglon:
    id: int
    id_parte: int
    id_articulo: Any
    id_operario: Any
    cantidad: Decimal
    # None en declarada = columna ausente; None en aprobada = NULL o columna ausente
    declarada: Optional[Decimal]
    aprobada: Optional[Decimal]
    id_maquina: Any = None


@dataclass
class EstadoDatos:
    """Foto de mpr_parte / mpr_parte_linea (tabla real o snapshot)."""

    existe_pl: bool = False
    existe_p: bool = False
    tiene_estado: bool = False
    tiene_origen: bool = False
    tiene_declarada: bool = False
    tiene_aprobada: bool = False
    renglones: Dict[int, Renglon] = field(default_factory=dict)
    partes: Dict[int, Tuple[Optional[str], Optional[str]]] = field(default_factory=dict)

    def estado_parte(self, id_parte: int) -> Optional[str]:
        if not self.tiene_estado:
            # La columna se crea con DEFAULT 'aprobado'.
            return ESTADO_DEFAULT_AL_CREAR if id_parte in self.partes else None
        return (self.partes.get(id_parte) or (None, None))[0]

    def declarada_efectiva(self, r: Renglon) -> Decimal:
        # Sin columna: al agregarse queda en DEFAULT 0.
        return r.declarada if (self.tiene_declarada and r.declarada is not None) else Decimal("0")

    def aprobada_efectiva(self, r: Renglon) -> Optional[Decimal]:
        return r.aprobada if self.tiene_aprobada else None


def _dec(v: Any) -> Optional[Decimal]:
    if v is None:
        return None
    return v if isinstance(v, Decimal) else Decimal(str(v))


# ---------------------------------------------------------------------------
# Lectura (solo SELECT / SHOW)
# ---------------------------------------------------------------------------


def _tablas(cursor) -> Dict[str, str]:
    cursor.execute("SHOW TABLES")
    out: Dict[str, str] = {}
    for row in cursor.fetchall() or []:
        name = str(row[0])
        out[name.lower()] = name
    return out


def _columnas(cursor, tabla: str) -> List[str]:
    cursor.execute("SHOW COLUMNS FROM " + _q(tabla))
    return [str(r[0]) for r in cursor.fetchall() or []]


def leer_estado(cursor, tbl_pl: str = "mpr_parte_linea", tbl_p: str = "mpr_parte") -> EstadoDatos:
    tablas = _tablas(cursor)
    st = EstadoDatos()
    real_pl = tablas.get(tbl_pl.lower())
    real_p = tablas.get(tbl_p.lower())
    if real_p:
        st.existe_p = True
        cols_p = {c.lower() for c in _columnas(cursor, real_p)}
        st.tiene_estado = "estado" in cols_p
        st.tiene_origen = "origen" in cols_p
        sel = "id_mpr_parte, {}, {}".format(
            "estado" if st.tiene_estado else "NULL",
            "origen" if st.tiene_origen else "NULL",
        )
        cursor.execute("SELECT {} FROM {}".format(sel, _q(real_p)))
        for row in cursor.fetchall() or []:
            st.partes[int(row[0])] = (row[1], row[2])
    if real_pl:
        st.existe_pl = True
        cols = {c.lower() for c in _columnas(cursor, real_pl)}
        st.tiene_declarada = "cantidad_declarada" in cols
        st.tiene_aprobada = "cantidad_aprobada" in cols
        sel = "id_mpr_parte_linea, id_mpr_parte, id_articulo, id_operario, cantidad, {}, {}, {}".format(
            "cantidad_declarada" if st.tiene_declarada else "NULL",
            "cantidad_aprobada" if st.tiene_aprobada else "NULL",
            "id_mpr_maquina" if "id_mpr_maquina" in cols else "NULL",
        )
        cursor.execute("SELECT {} FROM {}".format(sel, _q(real_pl)))
        for row in cursor.fetchall() or []:
            r = Renglon(
                id=int(row[0]),
                id_parte=int(row[1]),
                id_articulo=row[2],
                id_operario=row[3],
                cantidad=_dec(row[4]) or Decimal("0"),
                declarada=_dec(row[5]),
                aprobada=_dec(row[6]),
                id_maquina=row[7],
            )
            st.renglones[r.id] = r
    return st


def leer_esquema(cursor) -> Dict[str, Any]:
    """Columnas / tablas / índices relevantes (equivalente a diagnostico_previo_solo_lectura.sql)."""
    cursor.execute(
        "SELECT table_name, column_name FROM information_schema.columns "
        "WHERE table_schema = DATABASE() AND ("
        "(table_name = 'mpr_parte' AND column_name IN ('estado','origen')) OR "
        "(table_name = 'mpr_parte_linea' AND column_name IN "
        "('cantidad_declarada','cantidad_aprobada','id_mpr_linea','id_mpr_maquina')) OR "
        "(table_name = 'mpr_parte_ajuste' AND column_name = 'id_mpr_linea') OR "
        "(table_name = 'mpr_transicion_lote' AND column_name IN ('id_mpr_linea','id_solicitud_cc')) OR "
        "(table_name = 'mpr_cc_borrador_linea' AND column_name = 'id_mpr_linea') OR "
        "(table_name = 'mpr_roster_dia' AND column_name = 'id_mpr_linea')) "
        "ORDER BY table_name, column_name"
    )
    columnas = ["{}.{}".format(r[0], r[1]) for r in cursor.fetchall() or []]
    cursor.execute(
        "SELECT table_name FROM information_schema.tables WHERE table_schema = DATABASE() "
        "AND table_name IN ('mpr_roster_linea_apoyo','mpr_cc_borrador_linea','mpr_parte_linea',"
        "'mpr_parte','mpr_linea','mpr_roster_dia') ORDER BY table_name"
    )
    tablas = [str(r[0]) for r in cursor.fetchall() or []]
    cursor.execute(
        "SELECT table_name, index_name FROM information_schema.statistics "
        "WHERE table_schema = DATABASE() AND table_name IN "
        "('mpr_cc_borrador_linea','mpr_roster_dia','mpr_roster_linea_apoyo','mpr_parte_linea') "
        "GROUP BY table_name, index_name ORDER BY table_name, index_name"
    )
    indices = ["{}.{}".format(r[0], r[1]) for r in cursor.fetchall() or []]
    return {"columnas": columnas, "tablas": tablas, "indices": indices}


# ---------------------------------------------------------------------------
# Diagnóstico (puro)
# ---------------------------------------------------------------------------


def renglones_backfill_esperado(st: EstadoDatos) -> Set[int]:
    """Renglones que DEBE completar el backfill parchado (aprobado, declarada 0, aprobada NULL)."""
    out: Set[int] = set()
    for r in st.renglones.values():
        if (
            st.aprobada_efectiva(r) is None
            and st.declarada_efectiva(r) == 0
            and st.estado_parte(r.id_parte) == "aprobado"
        ):
            out.add(r.id)
    return out


def diagnosticar(st: EstadoDatos) -> Dict[str, Any]:
    por_estado: Dict[str, Dict[str, int]] = {}
    for idp, (_estado, origen) in st.partes.items():
        k = "{} / {}".format(st.estado_parte(idp) or "-", origen or "-")
        por_estado.setdefault(k, {"partes": 0, "renglones": 0})["partes"] += 1
    for r in st.renglones.values():
        _estado, origen = st.partes.get(r.id_parte, (None, None))
        k = "{} / {}".format(st.estado_parte(r.id_parte) or "-", origen or "-")
        por_estado.setdefault(k, {"partes": 0, "renglones": 0})["renglones"] += 1

    upd_original = upd_parche = en_riesgo = aprob_null_revisar = danio_previo = 0
    en_riesgo_ids: List[int] = []
    for r in st.renglones.values():
        estado = st.estado_parte(r.id_parte)
        decl = st.declarada_efectiva(r)
        aprob = st.aprobada_efectiva(r)
        if aprob is None:
            upd_original += 1
            if estado == "aprobado" and decl == 0:
                upd_parche += 1
            if estado in ESTADOS_EN_RIESGO and decl > 0:
                en_riesgo += 1
                en_riesgo_ids.append(r.id)
            if estado == "aprobado" and decl > 0:
                aprob_null_revisar += 1
        if (
            st.tiene_declarada
            and st.tiene_aprobada
            and estado in ESTADOS_EN_RIESGO
            and r.cantidad == 0
            and decl == 0
            and aprob == 0
        ):
            danio_previo += 1
    return {
        "renglones": len(st.renglones),
        "partes": len(st.partes),
        "por_estado_origen": dict(sorted(por_estado.items())),
        "upd_original": upd_original,
        "upd_parche": upd_parche,
        "en_riesgo_se_pondrian_en_0": en_riesgo,
        "en_riesgo_ids": sorted(en_riesgo_ids)[:50],
        "aprobado_con_aprobada_null_revisar": aprob_null_revisar,
        "posible_danio_previo": danio_previo,
    }


# ---------------------------------------------------------------------------
# Permisos (puro + lectura)
# ---------------------------------------------------------------------------

_GRANT_RE = re.compile(r"^GRANT (.+?) ON (\S+) TO ", re.IGNORECASE)


def _like_a_regex(patron: str) -> str:
    out = []
    i = 0
    while i < len(patron):
        c = patron[i]
        if c == "\\" and i + 1 < len(patron):
            out.append(re.escape(patron[i + 1]))
            i += 2
            continue
        if c == "%":
            out.append(".*")
        elif c == "_":
            out.append(".")
        else:
            out.append(re.escape(c))
        i += 1
    return "^" + "".join(out) + "$"


def privilegios_efectivos(grants: Iterable[str], base: str) -> Set[str]:
    """Privilegios aplicables a ``base`` (globales ``*.*`` o de la base, con comodines LIKE)."""
    out: Set[str] = set()
    base_l = base.lower()
    for g in grants:
        m = _GRANT_RE.match((g or "").strip())
        if not m:
            continue
        privs, objeto = m.group(1), m.group(2).replace("`", "").lower()
        db, _, tbl = objeto.partition(".")
        if tbl != "*":
            continue
        if db != "*" and db != base_l and not re.match(_like_a_regex(db), base_l):
            continue
        for p in privs.split(","):
            p = p.strip().upper()
            if p in ("ALL", "ALL PRIVILEGES"):
                out.update(PRIVILEGIOS_REQUERIDOS)
                out.add("ALL")
            else:
                out.add(p)
    return out


def privilegios_faltantes(grants: Iterable[str], base: str) -> List[str]:
    ef = privilegios_efectivos(grants, base)
    return [p for p in PRIVILEGIOS_REQUERIDOS if p not in ef]


def leer_grants(cursor) -> List[str]:
    cursor.execute("SHOW GRANTS FOR CURRENT_USER()")
    return [str(r[0]) for r in cursor.fetchall() or []]


# ---------------------------------------------------------------------------
# Verificación del código del proveedor
# ---------------------------------------------------------------------------


def verificar_codigo_proveedor(cursor) -> Dict[str, Any]:
    """
    Verifica que el proveedor use el backfill acotado y que ese backfill NO toque
    renglones borrador/pendiente. Prueba de comportamiento contra tablas TEMPORARY
    (privadas de la sesión: no persisten y no las ve nadie más).
    """
    from core.services.legacy_mysql_schema import catalog

    detalle: List[str] = []
    fn_backfill = getattr(catalog, "backfill_cantidades_parte_linea", None)
    if fn_backfill is None:
        return {"ok": False, "detalle": ["catalog.backfill_cantidades_parte_linea no existe (código sin parche)."]}
    reg = {p["id"]: p for p in catalog.PROVIDER_REGISTRY}
    faltan = [p for p in PROVEEDORES if p not in reg]
    if faltan:
        return {"ok": False, "detalle": ["Faltan proveedores en PROVIDER_REGISTRY: " + ", ".join(faltan)]}
    run_bf = reg[PROVEEDOR_BACKFILL]["run"]
    nombres = set(getattr(getattr(run_bf, "__code__", None), "co_names", ()) or ())
    if "backfill_cantidades_parte_linea" not in nombres:
        return {
            "ok": False,
            "detalle": [
                "El proveedor {} no llama a backfill_cantidades_parte_linea "
                "(¿UPDATE sin filtro?).".format(PROVEEDOR_BACKFILL)
            ],
        }
    detalle.append("El proveedor llama a backfill_cantidades_parte_linea (bytecode).")

    sufijo = os.urandom(4).hex()
    t_p = "tmp_chk_mpr_parte_" + sufijo
    t_pl = "tmp_chk_mpr_parte_linea_" + sufijo
    try:
        cursor.execute(
            "CREATE TEMPORARY TABLE {} (id_mpr_parte BIGINT PRIMARY KEY, "
            "estado VARCHAR(12) NOT NULL)".format(_q(t_p))
        )
        cursor.execute(
            "CREATE TEMPORARY TABLE {} (id_mpr_parte_linea BIGINT PRIMARY KEY, id_mpr_parte BIGINT NOT NULL, "
            "cantidad DECIMAL(15,2) NOT NULL, cantidad_declarada DECIMAL(15,2) NOT NULL DEFAULT 0, "
            "cantidad_aprobada DECIMAL(15,2) NULL)".format(_q(t_pl))
        )
        cursor.execute(
            "INSERT INTO {} VALUES (1,'aprobado'),(2,'pendiente'),(3,'borrador'),(4,'aprobado')".format(_q(t_p))
        )
        # 1: legacy aprobado sin backfill -> se completa. 2/3: pendiente/borrador con
        # cantidad=0 y declarada real -> NO se tocan. 4: aprobado con aprobada ya cargada -> NO.
        cursor.execute(
            "INSERT INTO {} VALUES (1,1,120,0,NULL),(2,2,0,24,NULL),(3,3,0,36,NULL),(4,4,30,36,30)".format(_q(t_pl))
        )
        n = fn_backfill(cursor, t_pl, t_p)
        cursor.execute(
            "SELECT id_mpr_parte_linea, cantidad_declarada, cantidad_aprobada FROM {} ORDER BY 1".format(_q(t_pl))
        )
        got = {int(r[0]): (_dec(r[1]), _dec(r[2])) for r in cursor.fetchall()}
        esperado = {
            1: (Decimal("120"), Decimal("120")),
            2: (Decimal("24"), None),
            3: (Decimal("36"), None),
            4: (Decimal("36"), Decimal("30")),
        }
        ok = got == esperado and n == 1
        detalle.append(
            "Prueba de comportamiento (TEMPORARY): {} (filas tocadas={}, resultado={})".format(
                "OK" if ok else "FALLA", n, {k: [str(x) for x in v] for k, v in got.items()}
            )
        )
        return {"ok": ok, "detalle": detalle}
    except Exception as e:  # depende del servidor / permisos
        detalle.append("No se pudo ejecutar la prueba de comportamiento: {}".format(e))
        return {"ok": False, "detalle": detalle}
    finally:
        for t in (t_pl, t_p):
            try:
                cursor.execute("DROP TEMPORARY TABLE IF EXISTS {}".format(_q(t)))
            except Exception:
                pass


# ---------------------------------------------------------------------------
# Verificación post-migración (pura)
# ---------------------------------------------------------------------------


@dataclass
class ResultadoVerificacion:
    ok: bool
    errores: List[str]
    esperados: Set[int]
    cambiados: Set[int]
    inesperados: Set[int]
    concurrentes: Set[int]  # renglones cuyo parte cambió de estado en paralelo (no se tocan)
    backfill_reportado: Optional[int]

    def resumen(self) -> Dict[str, Any]:
        return {
            "ok": self.ok,
            "errores": self.errores,
            "backfill_esperado": len(self.esperados),
            "renglones_cambiados": len(self.cambiados),
            "backfill_reportado_por_proveedor": self.backfill_reportado,
            "cambios_inesperados": sorted(self.inesperados)[:50],
            "cambios_por_partes_modificados_en_paralelo": sorted(self.concurrentes)[:50],
        }


def partes_modificadas(snap: EstadoDatos, actual: EstadoDatos) -> Tuple[Set[int], Set[int], Set[int]]:
    """(nuevas, borradas, con estado distinto) entre snapshot y estado actual."""
    ids_s, ids_a = set(snap.partes), set(actual.partes)
    nuevas, borradas = ids_a - ids_s, ids_s - ids_a
    cambio_estado: Set[int] = set()
    if snap.tiene_estado:
        for i in ids_s & ids_a:
            if snap.estado_parte(i) != actual.estado_parte(i):
                cambio_estado.add(i)
    return nuevas, borradas, cambio_estado


def diferencias_datos(snap: EstadoDatos, actual: EstadoDatos) -> List[str]:
    """Cambios que la migración NO hace nunca (partes/renglones nuevos, borrados o editados)."""
    errs: List[str] = []
    nuevas, borradas, cambio_estado = partes_modificadas(snap, actual)
    if nuevas:
        errs.append("Partes nuevos durante la corrida: {}".format(sorted(nuevas)[:20]))
    if borradas:
        errs.append("Partes borrados durante la corrida: {}".format(sorted(borradas)[:20]))
    if cambio_estado:
        errs.append("Partes que cambiaron de estado durante la corrida: {}".format(sorted(cambio_estado)[:20]))
    ids_s, ids_a = set(snap.renglones), set(actual.renglones)
    if ids_a - ids_s:
        errs.append("Renglones nuevos durante la corrida: {}".format(sorted(ids_a - ids_s)[:20]))
    if ids_s - ids_a:
        errs.append("Renglones borrados durante la corrida: {}".format(sorted(ids_s - ids_a)[:20]))
    estables = []
    for i in ids_s & ids_a:
        s, a = snap.renglones[i], actual.renglones[i]
        if (s.id_parte, s.id_articulo, s.id_operario, s.cantidad) != (
            a.id_parte,
            a.id_articulo,
            a.id_operario,
            a.cantidad,
        ) or (s.id_maquina is not None and s.id_maquina != a.id_maquina):
            estables.append(i)
    if estables:
        errs.append(
            "Renglones con parte/artículo/operario/cantidad/máquina modificados: {}".format(sorted(estables)[:20])
        )
    return errs


def cambios_cantidades(snap: EstadoDatos, actual: EstadoDatos) -> Set[int]:
    out: Set[int] = set()
    for i in set(snap.renglones) & set(actual.renglones):
        s, a = snap.renglones[i], actual.renglones[i]
        if snap.declarada_efectiva(s) != actual.declarada_efectiva(a) or snap.aprobada_efectiva(
            s
        ) != actual.aprobada_efectiva(a):
            out.add(i)
    return out


def evaluar_verificacion(
    snap: EstadoDatos, actual: EstadoDatos, backfill_reportado: Optional[int]
) -> ResultadoVerificacion:
    errores: List[str] = []
    if actual.existe_pl and not (actual.tiene_declarada and actual.tiene_aprobada):
        errores.append("Faltan columnas cantidad_declarada/cantidad_aprobada después de migrar.")
    errores.extend(diferencias_datos(snap, actual))
    esperados = renglones_backfill_esperado(snap)
    cambiados = cambios_cantidades(snap, actual)
    _, _, cambio_estado = partes_modificadas(snap, actual)
    concurrentes = {i for i in cambiados if actual.renglones[i].id_parte in cambio_estado}
    inesperados = cambiados - esperados - concurrentes
    no_aplicados = esperados - cambiados
    mal_valor = [
        i
        for i in esperados & cambiados
        if not (
            actual.declarada_efectiva(actual.renglones[i]) == actual.renglones[i].cantidad
            and actual.aprobada_efectiva(actual.renglones[i]) == actual.renglones[i].cantidad
        )
    ]
    if inesperados:
        errores.append(
            "Cantidades modificadas fuera del backfill esperado: {} renglón(es), ej. {}".format(
                len(inesperados), sorted(inesperados)[:20]
            )
        )
    if no_aplicados:
        errores.append(
            "Backfill esperado no aplicado en {} renglón(es), ej. {}".format(
                len(no_aplicados), sorted(no_aplicados)[:20]
            )
        )
    if mal_valor:
        errores.append("Backfill con valor distinto de cantidad: {}".format(sorted(mal_valor)[:20]))
    if backfill_reportado is None:
        errores.append("El proveedor no informó backfill_rows.")
    elif backfill_reportado != len(esperados) or backfill_reportado != len(cambiados - concurrentes):
        errores.append(
            "El proveedor informa {} renglón(es) de backfill; esperado {} y cambiados {}.".format(
                backfill_reportado, len(esperados), len(cambiados - concurrentes)
            )
        )
    return ResultadoVerificacion(
        ok=not errores,
        errores=errores,
        esperados=esperados,
        cambiados=cambiados,
        inesperados=inesperados,
        concurrentes=concurrentes,
        backfill_reportado=backfill_reportado,
    )


def plan_rollback(snap: EstadoDatos, actual: EstadoDatos, ver: ResultadoVerificacion) -> Dict[str, Any]:
    """
    Qué renglones se restauran desde el snapshot: todos los que cambiaron, salvo los de
    partes que cambiaron de estado en paralelo (una aprobación real durante la ventana);
    esos quedan para revisión manual para no deshacer una aprobación legítima.
    """
    return {
        "posible": snap.tiene_declarada and snap.tiene_aprobada,
        "restaurar": sorted(ver.cambiados - ver.concurrentes),
        "no_tocar_revision_manual": sorted(ver.concurrentes),
    }


# ---------------------------------------------------------------------------
# Escrituras (solo con --apply)
# ---------------------------------------------------------------------------


def nombres_snapshot(ts: str) -> Tuple[str, str]:
    return "snap_mpr_parte_linea_" + ts, "snap_mpr_parte_" + ts


def crear_snapshot(cursor, ts: str, existe_pl: bool, existe_p: bool) -> List[str]:
    """CREATE TABLE ... LIKE + INSERT ... SELECT (compatible con GTID, a diferencia de CREATE ... SELECT)."""
    snap_pl, snap_p = nombres_snapshot(ts)
    creadas: List[str] = []
    tablas = _tablas(cursor)
    for snap, real, existe in ((snap_p, "mpr_parte", existe_p), (snap_pl, "mpr_parte_linea", existe_pl)):
        if not existe:
            continue
        if snap.lower() in tablas:
            raise MigracionAbortada("Ya existe la tabla snapshot {}.".format(snap))
        cursor.execute("CREATE TABLE {} LIKE {}".format(_q(snap), _q(tablas[real])))
        cursor.execute("INSERT INTO {} SELECT * FROM {}".format(_q(snap), _q(tablas[real])))
        creadas.append(snap)
    return creadas


def ejecutar_rollback(conn, snap_pl: str, ids: Sequence[int], observado: EstadoDatos) -> Dict[str, Any]:
    """
    Restaura cantidad_declarada/cantidad_aprobada desde el snapshot en UNA transacción.
    Cada UPDATE exige que el valor actual siga siendo el observado al verificar (control
    optimista); si el total de filas no coincide, ROLLBACK y no se cambia nada.
    """
    if not ids:
        return {"ok": True, "restaurados": 0, "detalle": "Nada para restaurar."}
    cursor = conn.cursor()
    total = 0
    try:
        cursor.execute("START TRANSACTION")
        for i in ids:
            r = observado.renglones[i]
            cursor.execute(
                "UPDATE mpr_parte_linea pl JOIN {} s ON s.id_mpr_parte_linea = pl.id_mpr_parte_linea "
                "SET pl.cantidad_declarada = s.cantidad_declarada, pl.cantidad_aprobada = s.cantidad_aprobada "
                "WHERE pl.id_mpr_parte_linea = %s AND pl.cantidad_declarada <=> %s "
                "AND pl.cantidad_aprobada <=> %s".format(_q(snap_pl)),
                (i, r.declarada, r.aprobada),
            )
            total += int(cursor.rowcount or 0)
        if total != len(ids):
            conn.rollback()
            return {
                "ok": False,
                "restaurados": 0,
                "detalle": "Filas restauradas {} != esperadas {}: ROLLBACK (no se cambió nada).".format(
                    total, len(ids)
                ),
            }
        conn.commit()
        return {"ok": True, "restaurados": total, "detalle": "COMMIT"}
    except Exception as e:
        conn.rollback()
        return {"ok": False, "restaurados": 0, "detalle": "Error en rollback: {} (ROLLBACK)".format(e)}
    finally:
        cursor.close()


def armar_comando_dump(
    mysqldump_bin: str,
    defaults_file: str,
    base: str,
    tablas: Sequence[str],
    salida: str,
    ssl_flag: Optional[str] = None,
) -> List[str]:
    return [
        mysqldump_bin,
        "--defaults-extra-file=" + defaults_file,  # tiene que ir primero
        "--single-transaction",
        "--skip-lock-tables",
        "--no-tablespaces",
        "--default-character-set=utf8mb4",
        *([ssl_flag] if ssl_flag else []),
        "--result-file=" + salida,
        base,
        *tablas,
    ]


# El cliente exige TLS pero el servidor no lo soporta (mariadb-dump contra MySQL sin TLS).
_SSL_NO_SOPORTADO_RE = re.compile(
    r"(error:\s*2026\b|TLS/SSL error|SSL is required,? but the server does not support it)",
    re.IGNORECASE,
)
# El binario no reconoce la opción SSL que le pasamos.
_OPCION_DESCONOCIDA_RE = re.compile(
    r"(unknown (variable|option|suffix)|unrecognized option)", re.IGNORECASE
)


def es_error_ssl_no_soportado(stderr: str) -> bool:
    return bool(_SSL_NO_SOPORTADO_RE.search(stderr or ""))


def flags_ssl_desactivado(mysqldump_bin: str, runner: Callable[..., Any] = subprocess.run) -> List[str]:
    """
    Flags para desactivar SSL, en orden de preferencia según el binario:
    - mariadb-dump (el ``mysqldump`` de Debian) y Oracle MySQL <= 5.7: ``--skip-ssl``.
    - Oracle MySQL 8.0+: ``--ssl-mode=DISABLED``.
    """
    info = ""
    for arg in ("--version", "--help"):
        try:
            proc = runner([mysqldump_bin, arg], capture_output=True, text=True, timeout=60)
            info += " " + (getattr(proc, "stdout", "") or "") + " " + (getattr(proc, "stderr", "") or "")
        except Exception:
            pass
    low = info.lower()
    if "mariadb" in low:
        return ["--skip-ssl", "--ssl-mode=DISABLED"]
    m = re.search(r"distrib\s+(\d+)\.(\d+)", low) or re.search(r"ver\s+(\d+)\.(\d+)", low)
    if m:
        if int(m.group(1)) >= 8:
            return ["--ssl-mode=DISABLED", "--skip-ssl"]
        return ["--skip-ssl", "--ssl-mode=DISABLED"]
    if "--ssl-mode" in low and "--skip-ssl" not in low:
        return ["--ssl-mode=DISABLED", "--skip-ssl"]
    return ["--skip-ssl", "--ssl-mode=DISABLED"]


def _borrar_si_existe(path: str) -> None:
    try:
        if os.path.exists(path):
            os.unlink(path)
    except OSError:
        pass


def _validar_dump(rc: int, err: str, salida: str) -> None:
    if rc != 0:
        raise MigracionAbortada("mysqldump falló (código {}): {}".format(rc, err[-500:]))
    if not os.path.isfile(salida) or os.path.getsize(salida) == 0:
        raise MigracionAbortada("mysqldump no generó {}.".format(salida))
    with open(salida, "rb") as f:
        f.seek(max(0, os.path.getsize(salida) - 300))
        cola = f.read().decode("utf-8", "replace")
    if "Dump completed" not in cola:
        raise MigracionAbortada("El dump {} parece incompleto (sin 'Dump completed').".format(salida))


def hacer_dump(
    cfg: Dict[str, Any],
    base: str,
    tablas: Sequence[str],
    salida: str,
    mysqldump_bin: str = "mysqldump",
    runner: Callable[..., Any] = subprocess.run,
) -> Dict[str, Any]:
    """
    mysqldump con credenciales en un archivo temporal 0600 (no en la línea de comando).

    Primero corre con el comportamiento normal del cliente (si el servidor soporta TLS, lo usa).
    Si falla SOLO porque el cliente exige TLS y el servidor no lo soporta (error 2026 /
    "TLS/SSL error" / "SSL is required, but the server does not support it"), borra la salida
    parcial y reintenta desactivando SSL con el flag que soporte el binario. Cualquier otro
    error aborta sin reintentar.
    """
    fd, defaults = tempfile.mkstemp(prefix="synap_dump_", suffix=".cnf")
    try:
        with os.fdopen(fd, "w") as f:
            f.write("[client]\n")
            f.write("host={}\n".format(cfg.get("HOST") or "127.0.0.1"))
            f.write("port={}\n".format(cfg.get("PORT") or 3306))
            f.write("user={}\n".format(cfg.get("USER") or ""))
            if cfg.get("PASSWORD"):
                pw = str(cfg["PASSWORD"]).replace("\\", "\\\\").replace('"', '\\"')
                f.write('password="{}"\n'.format(pw))
        os.chmod(defaults, 0o600)

        def correr(ssl_flag: Optional[str]) -> Tuple[int, str]:
            cmd = armar_comando_dump(mysqldump_bin, defaults, base, tablas, salida, ssl_flag)
            try:
                proc = runner(cmd, capture_output=True, text=True, timeout=3600)
            except OSError as e:
                raise MigracionAbortada("No se pudo ejecutar mysqldump: {}".format(e))
            return int(getattr(proc, "returncode", 1)), (getattr(proc, "stderr", "") or "").strip()

        ssl_fallback: Optional[str] = None
        primer_error = ""
        rc, err = correr(None)
        if rc != 0 and es_error_ssl_no_soportado(err):
            primer_error = err
            flags = flags_ssl_desactivado(mysqldump_bin, runner)
            for i, flag in enumerate(flags):
                _borrar_si_existe(salida)
                rc, err = correr(flag)
                if rc == 0:
                    ssl_fallback = flag
                    break
                # Solo se prueba el otro flag si el binario rechazó la opción.
                if not _OPCION_DESCONOCIDA_RE.search(err) or i == len(flags) - 1:
                    break
            if ssl_fallback is None:
                raise MigracionAbortada(
                    "mysqldump falló por SSL no soportado y también al reintentar sin SSL "
                    "(código {}): {}. Error original: {}".format(rc, err[-300:], primer_error[-300:])
                )
        _validar_dump(rc, err, salida)
        os.chmod(salida, 0o600)  # el dump tiene datos de producción
        res: Dict[str, Any] = {
            "ok": True,
            "path": salida,
            "bytes": os.path.getsize(salida),
            "tablas": list(tablas),
            "ssl_fallback": ssl_fallback,
        }
        if ssl_fallback:
            res["ssl_fallback_motivo"] = primer_error[-300:]
        return res
    finally:
        try:
            os.unlink(defaults)
        except OSError:
            pass


# ---------------------------------------------------------------------------
# Orquestación
# ---------------------------------------------------------------------------


def _ahora() -> _dt.datetime:
    try:
        from django.utils import timezone

        return timezone.localtime()
    except Exception:  # pragma: no cover
        return _dt.datetime.now()


def fmt_fecha(d: _dt.datetime) -> str:
    return d.strftime("%d/%m/%Y %H:%M:%S")


@dataclass
class Opciones:
    base: str
    apply: bool = False
    confirmo_ventana: bool = False
    backup_dir: str = "backups/mpr_migrar_multilinea"
    mysqldump_bin: str = "mysqldump"


def instrucciones_restauracion(base: str, dump_path: Optional[str]) -> List[str]:
    p = dump_path or "<dump>"
    return [
        "El DDL (columnas, índices, tablas nuevas) no se deshace con transacciones.",
        "Para volver el esquema MPR al estado previo: pausar Synap y ejecutar",
        "  mysql --defaults-extra-file=<credenciales> {} < {}".format(base, p),
        "El dump hace DROP/CREATE de cada tabla mpr_* incluida: se pierde lo cargado después del backup.",
        "Las tablas nuevas creadas por la migración (p. ej. mpr_roster_linea_apoyo) no están en el dump: "
        "borrarlas a mano si se vuelve atrás.",
    ]


def ejecutar_migracion(
    conn,
    opciones: Opciones,
    db_cfg: Dict[str, Any],
    proveedores: Optional[Dict[str, Callable[[Any], Dict[str, Any]]]] = None,
    dump_fn: Callable[..., Dict[str, Any]] = hacer_dump,
    ahora: Callable[[], _dt.datetime] = _ahora,
) -> Dict[str, Any]:
    """Corre todo el procedimiento. Devuelve el reporte (con ``exit_code``)."""
    from core.services.legacy_mysql_schema import catalog

    if proveedores is None:
        reg = {p["id"]: p["run"] for p in catalog.PROVIDER_REGISTRY}
        proveedores = {pid: reg[pid] for pid in PROVEEDORES if pid in reg}

    t0 = ahora()
    ts = t0.strftime("%Y%m%d_%H%M%S")
    rep: Dict[str, Any] = {
        "modo": "apply" if opciones.apply else "simulacion",
        "base": opciones.base,
        "inicio": fmt_fecha(t0),
        "avisos": [],
        "pasos": [],
        "exit_code": EXIT_OK,
    }

    def paso(txt: str) -> None:
        rep["pasos"].append("{} {}".format(ahora().strftime("%H:%M:%S"), txt))

    lock_key = LOCK_NAME + ":" + opciones.base
    cursor = conn.cursor()
    lock_tomado = False
    try:
        # Prueba de comportamiento del backfill: solo tablas TEMPORARY (privadas de la sesión).
        # Va antes del READ ONLY porque MySQL 5.7 no permite CREATE TEMPORARY en esa sesión.
        codigo = verificar_codigo_proveedor(cursor)
        if not opciones.apply:
            # Garantía de cero escrituras en simulación: desde acá la sesión es READ ONLY.
            cursor.execute("SET SESSION TRANSACTION READ ONLY")
            paso("Sesión en READ ONLY (simulación).")
        cursor.execute("SELECT GET_LOCK(%s, 0)", (lock_key,))
        lock_tomado = bool((cursor.fetchone() or [0])[0])
        if not lock_tomado:
            raise MigracionAbortada("Hay otra corrida de mpr_migrar_multilinea en curso para esta base.")

        # 1) Diagnóstico
        rep["esquema_pre"] = leer_esquema(cursor)
        pre = leer_estado(cursor)
        rep["diagnostico_pre"] = diagnosticar(pre)
        paso("Diagnóstico de solo lectura.")

        # 2) Precheck
        faltan = privilegios_faltantes(leer_grants(cursor), opciones.base)
        dump_bin = shutil.which(opciones.mysqldump_bin) or (
            opciones.mysqldump_bin if os.path.isfile(opciones.mysqldump_bin) else None
        )
        snap_pl, snap_p = nombres_snapshot(ts)
        problemas: List[str] = []
        if not codigo["ok"]:
            problemas.append("Código del proveedor sin el backfill parchado o prueba fallida.")
        if faltan:
            problemas.append("Faltan permisos MySQL: " + ", ".join(faltan))
        if not dump_bin:
            problemas.append("No se encontró mysqldump ({}).".format(opciones.mysqldump_bin))
        if pre.existe_pl and not pre.existe_p:
            problemas.append("Existe mpr_parte_linea pero no mpr_parte.")
        d = rep["diagnostico_pre"]
        if d["en_riesgo_se_pondrian_en_0"] and not codigo["ok"]:
            problemas.append(
                "{} renglón(es) borrador/pendiente quedarían en 0 con el código actual.".format(
                    d["en_riesgo_se_pondrian_en_0"]
                )
            )
        if d["aprobado_con_aprobada_null_revisar"]:
            rep["avisos"].append(
                "{} renglón(es) de partes aprobados con aprobada NULL y declarada > 0: el backfill "
                "no los toca; revisarlos aparte.".format(d["aprobado_con_aprobada_null_revisar"])
            )
        if d["posible_danio_previo"]:
            rep["avisos"].append(
                "{} renglón(es) borrador/pendiente con cantidad, declarada y aprobada en 0: posible "
                "daño de una corrida ANTERIOR. Esta migración no lo repara.".format(d["posible_danio_previo"])
            )
        rep["precheck"] = {
            "ok": not problemas,
            "problemas": problemas,
            "codigo": codigo,
            "privilegios_faltantes": faltan,
            "mysqldump": dump_bin,
        }
        rep["plan"] = {
            "backup": os.path.join(opciones.backup_dir, "{}_mpr_{}.sql".format(opciones.base, ts)),
            "snapshot": [snap_p, snap_pl],
            "proveedores": list(PROVEEDORES),
            "backfill_esperado": len(renglones_backfill_esperado(pre)),
        }
        paso("Precheck {}.".format("OK" if not problemas else "con problemas"))
        if problemas:
            raise MigracionAbortada("; ".join(problemas))
        if not opciones.apply:
            rep["resultado"] = "SIMULACIÓN OK: no se escribió nada. Para aplicar: --apply --confirmo-ventana."
            return rep
        if not opciones.confirmo_ventana:
            raise MigracionAbortada(
                "--apply exige --confirmo-ventana (carga móvil y aprobación de partes pausadas)."
            )

        # 3) Snapshot + dump
        creadas = crear_snapshot(cursor, ts, pre.existe_pl, pre.existe_p)
        conn.commit()
        rep["snapshot_tablas"] = creadas
        paso("Snapshot: {}.".format(", ".join(creadas) or "(no había tablas mpr_parte*)"))
        snap = leer_estado(cursor, snap_pl, snap_p)
        tablas = _tablas(cursor)
        tablas_dump = sorted(v for k, v in tablas.items() if k.startswith("mpr_")) + creadas
        try:
            os.makedirs(opciones.backup_dir, exist_ok=True)
            rep["backup"] = dump_fn(db_cfg, opciones.base, tablas_dump, rep["plan"]["backup"], dump_bin)
        except (MigracionAbortada, OSError) as e:
            rep["avisos"].append("Quedaron creadas las tablas snapshot {} (se pueden borrar).".format(creadas))
            raise MigracionAbortada(str(e))
        paso(
            "mysqldump OK ({} bytes{}).".format(
                rep["backup"].get("bytes"),
                ", fallback sin SSL " + rep["backup"]["ssl_fallback"] if rep["backup"].get("ssl_fallback") else "",
            )
        )

        # 4) Control de ventana antes de migrar
        antes = leer_estado(cursor)
        errs = diferencias_datos(snap, antes)
        if cambios_cantidades(snap, antes):
            errs.append("Cantidades modificadas entre el snapshot y el fin del dump.")
        if errs:
            rep["avisos"].append("Quedaron creadas las tablas snapshot {} (se pueden borrar).".format(creadas))
            raise MigracionAbortada("Hubo cambios en partes durante el backup: " + "; ".join(errs))
        paso("Ventana OK: sin cambios en mpr_parte/mpr_parte_linea desde el snapshot.")

        # 5) Proveedores
        rep["proveedores"] = []
        backfill_reportado: Optional[int] = None
        fallo_prov = None
        for pid in PROVEEDORES:
            run = proveedores.get(pid)
            if run is None:
                fallo_prov = "Proveedor {} no registrado.".format(pid)
                break
            try:
                r = run(conn) or {}
            except Exception as e:  # los proveedores ya capturan, pero por las dudas
                r = {"success": False, "message": str(e)}
            rep["proveedores"].append(
                {
                    "id": pid,
                    "success": bool(r.get("success")),
                    "message": r.get("message"),
                    "migrations_applied": r.get("migrations_applied") or [],
                    "migrations_failed": r.get("migrations_failed") or [],
                }
            )
            if pid == PROVEEDOR_BACKFILL:
                backfill_reportado = r.get("backfill_rows")
            if not r.get("success"):
                fallo_prov = "Falló el proveedor {}: {}".format(pid, r.get("message"))
                break
            paso("Proveedor {} OK.".format(pid))

        # 6) Verificación
        actual = leer_estado(cursor)
        ver = evaluar_verificacion(snap, actual, backfill_reportado)
        if fallo_prov:
            ver.ok = False
            ver.errores.insert(0, fallo_prov)
        rep["verificacion"] = ver.resumen()
        rep["diagnostico_post"] = diagnosticar(actual)
        rep["esquema_post"] = leer_esquema(cursor)
        if ver.ok:
            paso("Verificación OK.")
            rep["resultado"] = "MIGRACIÓN OK: {} renglón(es) completados por backfill.".format(len(ver.esperados))
            return rep

        # 7) Rollback de cantidades
        paso("Verificación FALLÓ: rollback de cantidades desde {}.".format(snap_pl))
        plan = plan_rollback(snap, actual, ver)
        rep["rollback"] = {
            "plan_restaurar": len(plan["restaurar"]),
            "revision_manual": plan["no_tocar_revision_manual"][:50],
        }
        if not plan["posible"]:
            rep["rollback"].update(
                {"ok": False, "detalle": "El snapshot no tenía las columnas de cantidad: restaurar desde el dump."}
            )
            rep["exit_code"] = EXIT_ROLLBACK_INCOMPLETO
        else:
            res = ejecutar_rollback(conn, snap_pl, plan["restaurar"], actual)
            rep["rollback"].update(res)
            post_rb = leer_estado(cursor)
            restantes = cambios_cantidades(snap, post_rb) - set(plan["no_tocar_revision_manual"])
            rep["rollback"]["diferencias_restantes"] = len(restantes)
            ok_rb = res["ok"] and not restantes and not plan["no_tocar_revision_manual"]
            rep["exit_code"] = EXIT_VERIFICACION_ROLLBACK_OK if ok_rb else EXIT_ROLLBACK_INCOMPLETO
            paso("Rollback {}: {} renglón(es) restaurados.".format("OK" if ok_rb else "INCOMPLETO", res["restaurados"]))
        rep["restaurar_esquema"] = instrucciones_restauracion(opciones.base, (rep.get("backup") or {}).get("path"))
        rep["resultado"] = "VERIFICACIÓN FALLIDA: " + "; ".join(ver.errores[:5])
        return rep
    except MigracionAbortada as e:
        rep["exit_code"] = EXIT_PRECHECK
        rep["resultado"] = "ABORTADO (sin cambios de datos): {}".format(e)
        return rep
    finally:
        try:
            if lock_tomado:
                cursor.execute("SELECT RELEASE_LOCK(%s)", (lock_key,))
                cursor.fetchall()
            if not opciones.apply:
                cursor.execute("SET SESSION TRANSACTION READ WRITE")
        except Exception:
            pass
        cursor.close()
        rep["fin"] = fmt_fecha(ahora())


def formatear_reporte(rep: Dict[str, Any]) -> str:
    L: List[str] = []
    L.append("=== MPR multi-línea — {} — base {} ===".format(rep.get("modo"), rep.get("base")))
    L.append("Inicio: {}   Fin: {}".format(rep.get("inicio"), rep.get("fin", "-")))
    d = rep.get("diagnostico_pre") or {}
    if d:
        L.append("")
        L.append("Diagnóstico previo:")
        L.append("  partes={partes} renglones={renglones}".format(**d))
        for k, v in (d.get("por_estado_origen") or {}).items():
            L.append("    {:<34} partes={:<6} renglones={}".format(k, v["partes"], v["renglones"]))
        L.append(
            "  UPDATE original tocaría={upd_original} | parchado tocaría={upd_parche} | "
            "en riesgo con el código viejo={en_riesgo_se_pondrian_en_0}".format(**d)
        )
        L.append(
            "  aprobados con aprobada NULL y declarada>0={aprobado_con_aprobada_null_revisar} | "
            "posible daño previo={posible_danio_previo}".format(**d)
        )
    pc = rep.get("precheck")
    if pc:
        L.append("")
        L.append("Precheck: {}".format("OK" if pc["ok"] else "FALLÓ"))
        for x in pc["codigo"]["detalle"]:
            L.append("  · " + x)
        L.append("  · Permisos faltantes: {}".format(", ".join(pc["privilegios_faltantes"]) or "ninguno"))
        L.append("  · mysqldump: {}".format(pc["mysqldump"] or "NO ENCONTRADO"))
        for x in pc["problemas"]:
            L.append("  ✗ " + x)
    pl = rep.get("plan")
    if pl:
        L.append("")
        L.append("Plan:")
        L.append("  backup: {}".format(pl["backup"]))
        L.append("  snapshot: {}".format(", ".join(pl["snapshot"])))
        L.append("  proveedores: {}".format(" → ".join(pl["proveedores"])))
        L.append("  backfill esperado: {} renglón(es)".format(pl["backfill_esperado"]))
    if rep.get("backup"):
        b = rep["backup"]
        L.append("Backup: {} ({} bytes, {} tablas)".format(b["path"], b["bytes"], len(b["tablas"])))
        if b.get("ssl_fallback"):
            L.append("  SSL: fallback sin SSL ({}) porque el servidor no soporta TLS/SSL.".format(b["ssl_fallback"]))
        else:
            L.append("  SSL: comportamiento normal del cliente (sin fallback).")
    for p in rep.get("proveedores") or []:
        L.append("  [{}] {}: {}".format("OK" if p["success"] else "FALLÓ", p["id"], p["message"]))
    v = rep.get("verificacion")
    if v:
        L.append("")
        L.append(
            "Verificación: {} | backfill esperado={} | cambiados={} | informado por el proveedor={}".format(
                "OK" if v["ok"] else "FALLÓ",
                v["backfill_esperado"],
                v["renglones_cambiados"],
                v["backfill_reportado_por_proveedor"],
            )
        )
        for e in v["errores"]:
            L.append("  ✗ " + e)
    rb = rep.get("rollback")
    if rb:
        L.append(
            "Rollback de cantidades: {} | restaurados={} | diferencias restantes={} | {}".format(
                "OK" if rb.get("ok") else "INCOMPLETO",
                rb.get("restaurados", 0),
                rb.get("diferencias_restantes", "-"),
                rb.get("detalle", ""),
            )
        )
        if rb.get("revision_manual"):
            L.append("  Renglones NO restaurados (parte cambiado en paralelo): {}".format(rb["revision_manual"]))
    for x in rep.get("restaurar_esquema") or []:
        L.append("  " + x)
    if rep.get("avisos"):
        L.append("")
        L.append("Avisos:")
        for a in rep["avisos"]:
            L.append("  ! " + a)
    L.append("")
    L.append("Pasos:")
    for p in rep.get("pasos") or []:
        L.append("  " + p)
    L.append("")
    L.append("Resultado: {} (exit {})".format(rep.get("resultado"), rep.get("exit_code")))
    return "\n".join(L)
