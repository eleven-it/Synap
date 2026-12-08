"""Servicio de control de calidad consolidado por artículo."""
from __future__ import annotations

import re
from collections import defaultdict
from datetime import date
from decimal import Decimal
from typing import Any, Dict, Iterable, List, Optional, Tuple
from uuid import UUID

from core.utils.administranet_types import (
    str_or_default,
    to_date_or_none,
    to_decimal_or_none,
    to_int_or_none,
)
from mpr.db import get_mysql_connection as get_connection
from mpr.db import mysql_cursor
from mpr.repositories.transicion_lote import ClaveCeldaCC
from mpr.services import (
    TIPO_MPR_2DA_SELECCION,
    TIPO_MPR_PRODUCCION,
    TIPO_MPR_SCRAP,
    TIPO_MPR_SEMI_ELABORADO,
)

_CERO = Decimal("0")
_UNIDADES_POR_DOCENA = 12
_RE_SEMI = re.compile(r"^semi_(\d+)(?:_(docenas|unidades))?$")
_RE_LINEA = re.compile(
    r"^(seg2da|scrap)_(\d+)_op_(\d+)_t_(\d+)(?:_l_([1-9]\d*))?(?:_(docenas|unidades))?$"
)


def _cantidad_post(valor: Any, componente: Optional[str], unidades_por_docena: int) -> Decimal:
    cantidad = to_decimal_or_none(valor)
    if cantidad is None or not cantidad.is_finite():
        return _CERO
    if componente == "docenas":
        return cantidad * Decimal(int(unidades_por_docena))
    return cantidad


def _enteros_docenas_pares(cantidad: Any) -> Tuple[int, int, int]:
    """Pares enteros → (total, docenas, pares sueltos). Sin decimales."""
    total = int(to_decimal_or_none(cantidad) or 0)
    if total < 0:
        total = 0
    docenas, pares = divmod(total, _UNIDADES_POR_DOCENA)
    return total, docenas, pares


def parsear_post_cc_consolidado(
    post,
    *,
    unidades_por_docena: int = 12,
) -> Dict[int, Dict[str, Any]]:
    """Normaliza el POST canónico; las claves Semi por operario se ignoran."""
    acumulado: Dict[int, Dict[str, Any]] = defaultdict(
        lambda: {"semi": _CERO, "_lineas": defaultdict(Decimal)}
    )
    for clave, valor in post.items():
        nombre = str(clave)
        match_semi = _RE_SEMI.fullmatch(nombre)
        if match_semi:
            aid = to_int_or_none(match_semi.group(1))
            if aid is not None:
                acumulado[aid]["semi"] += _cantidad_post(
                    valor, match_semi.group(2), unidades_por_docena
                )
            continue
        # C6: cualquier variante semi_{art}_op_{...} queda fuera.
        if nombre.startswith("semi_") and "_op_" in nombre:
            continue
        match_linea = _RE_LINEA.fullmatch(nombre)
        if not match_linea:
            continue
        destino_raw, art_raw, op_raw, turno_raw, linea_raw, componente = match_linea.groups()
        aid = to_int_or_none(art_raw)
        oid = to_int_or_none(op_raw)
        tid = to_int_or_none(turno_raw)
        if aid is None or oid is None or tid is None:
            continue
        destino = "2da" if destino_raw == "seg2da" else "scrap"
        acumulado[aid]["_lineas"][(oid, tid, to_int_or_none(linea_raw) or 0, destino)] += _cantidad_post(
            valor, componente, unidades_por_docena
        )

    salida: Dict[int, Dict[str, Any]] = {}
    for aid, datos in acumulado.items():
        lineas = [
            (oid, tid, destino, cantidad, lid) if lid else (oid, tid, destino, cantidad)
            for (oid, tid, lid, destino), cantidad in sorted(datos["_lineas"].items())
            if cantidad != 0
        ]
        salida[aid] = {"semi": datos["semi"], "lineas": lineas}
    return salida


def acumular_celdas_cc_por_linea(
    base_empresa: str,
    fecha: date,
    *,
    id_articulo: Optional[int] = None,
    cursor=None,
) -> Dict[ClaveCeldaCC, Dict[str, Any]]:
    """Producción aprobada por artículo/operario/turno/línea, leída del parte.

    El maestro solo aporta el nombre del identificador registrado en el parte.
    Un ajuste legado sin línea conserva el bucket histórico; si el único
    bucket de ese parte identifica una línea inequívoca, se aplica allí.
    """
    if not (base_empresa or "").strip() or fecha is None:
        return {}
    params: List[Any] = [fecha]
    filtro = ""
    if id_articulo is not None:
        filtro = " AND x.id_articulo = %s"
        params.append(int(id_articulo))

    def _leer(cur) -> Dict[ClaveCeldaCC, Dict[str, Any]]:
        cur.execute(
            f"""
            SELECT p.id_mpr_parte, x.id_articulo, x.id_operario,
                   p.id_mpr_turno, x.id_mpr_linea, x.cantidad, x.operario_nombre,
                   t.nombre AS turno_nombre, ln.nombre AS linea_nombre, 0 AS es_ajuste
            FROM mpr_parte p
            JOIN mpr_parte_linea x ON x.id_mpr_parte = p.id_mpr_parte
            JOIN mpr_turno t ON t.id_mpr_turno = p.id_mpr_turno
            LEFT JOIN mpr_linea ln ON ln.id_mpr_linea = x.id_mpr_linea
            WHERE p.fecha_produccion = %s AND p.estado = 'aprobado'{filtro}
            UNION ALL
            SELECT p.id_mpr_parte, x.id_articulo, x.id_operario,
                   p.id_mpr_turno, x.id_mpr_linea, x.delta, NULL,
                   t.nombre, ln.nombre, 1
            FROM mpr_parte p
            JOIN mpr_parte_ajuste x ON x.id_mpr_parte = p.id_mpr_parte
            JOIN mpr_turno t ON t.id_mpr_turno = p.id_mpr_turno
            LEFT JOIN mpr_linea ln ON ln.id_mpr_linea = x.id_mpr_linea
            WHERE p.fecha_produccion = %s AND p.estado = 'aprobado'{filtro}
            """,
            params * 2,
        )
        columnas = (
            "id_mpr_parte", "id_articulo", "id_operario", "id_mpr_turno", "id_mpr_linea",
            "cantidad", "operario_nombre", "turno_nombre", "linea_nombre", "es_ajuste",
        )
        filas = [
            r if isinstance(r, dict) else dict(zip(columnas, r))
            for r in cur.fetchall() or []
        ]
        celdas: Dict[ClaveCeldaCC, Dict[str, Any]] = {}
        lineas_por_parte = defaultdict(set)
        ambiguos = set()

        def _sumar(clave: ClaveCeldaCC, fila: Dict[str, Any]) -> None:
            celda = celdas.setdefault(clave, {
                "cantidad": _CERO,
                "operario_nombre": "-",
                "turno_nombre": str_or_default(fila.get("turno_nombre"), "-"),
                "linea_nombre": "",
            })
            celda["cantidad"] += to_decimal_or_none(fila.get("cantidad")) or _CERO
            if fila.get("operario_nombre") and fila["operario_nombre"] != "-":
                celda["operario_nombre"] = fila["operario_nombre"]
            if fila.get("linea_nombre"):
                celda["linea_nombre"] = fila["linea_nombre"]

        ajustes = []
        for fila in filas:
            aid = to_int_or_none(fila.get("id_articulo"))
            oid = to_int_or_none(fila.get("id_operario"))
            tid = to_int_or_none(fila.get("id_mpr_turno"))
            lid = to_int_or_none(fila.get("id_mpr_linea")) or None
            if aid is None or oid is None or tid is None:
                continue
            grupo = (aid, oid, tid)
            clave = (*grupo, lid)
            clave_parte = (fila.get("id_mpr_parte"), *grupo)
            if fila.get("es_ajuste"):
                ajustes.append((clave, clave_parte, fila))
            else:
                lineas_por_parte[clave_parte].add(lid)
                _sumar(clave, fila)

        for (aid, oid, tid, lid), clave_parte, fila in ajustes:
            if not (to_decimal_or_none(fila.get("cantidad")) or _CERO):
                continue
            if lid is None:
                candidatas = lineas_por_parte[clave_parte]
                if None not in candidatas and len(candidatas) == 1:
                    lid = next(iter(candidatas))
                elif None not in candidatas and len(candidatas) > 1:
                    ambiguos.add((aid, oid, tid))
                    continue
            _sumar((aid, oid, tid, lid), fila)
        for clave, celda in celdas.items():
            celda["ajuste_sin_linea"] = clave[:3] in ambiguos
        return {clave: celda for clave, celda in celdas.items() if celda["cantidad"] != 0}

    if cursor is not None:
        return _leer(cursor)
    with mysql_cursor(base_empresa, dict_cursor=True) as propio_cursor:
        return _leer(propio_cursor)


def _pivot_saldo_produccion(
    base_empresa: str,
    id_articulos: Optional[Iterable[int]] = None,
) -> Dict[int, Dict[str, float]]:
    """Lee el saldo vivo de todos los depósitos Producción."""
    ids = [x for x in (to_int_or_none(v) for v in (id_articulos or [])) if x is not None]
    params: List[Any] = [TIPO_MPR_PRODUCCION]
    filtro = ""
    if ids:
        filtro = f" AND sd.id_articulo IN ({','.join(['%s'] * len(ids))})"
        params.extend(ids)
    resultado: Dict[int, Dict[str, float]] = {}
    with get_connection(base_empresa) as conn:
        cursor = conn.cursor()
        cursor.execute(
            f"""
            SELECT sd.id_articulo, COALESCE(SUM(sd.saldo), 0) AS saldo
            FROM stock_deposito sd
            INNER JOIN deposito d ON d.CodDeposito = sd.id_deposito
            WHERE d.tipo_mpr = %s
              AND COALESCE(d.anulado, 'No') = 'No'
              {filtro}
            GROUP BY sd.id_articulo
            """,
            params,
        )
        for row in cursor.fetchall() or []:
            aid = to_int_or_none(row.get("id_articulo") if isinstance(row, dict) else row[0])
            saldo = row.get("saldo") if isinstance(row, dict) else row[1]
            if aid is not None:
                resultado[aid] = {
                    TIPO_MPR_PRODUCCION: float(to_decimal_or_none(saldo) or _CERO)
                }
    return resultado


def _nombres_turno(base_empresa: str) -> Dict[int, str]:
    from mpr.repositories.turno_roster import listar_turnos_dict

    try:
        return {
            int(t["id"]): str_or_default(t.get("nombre"), "-")
            for t in listar_turnos_dict(base_empresa, solo_activos=False)
            if to_int_or_none(t.get("id")) is not None
        }
    except Exception:
        return {}


def _anotar_enteros_cantidad(destino: Dict[str, Any], campo: str, cantidad: Any) -> None:
    total, docenas, pares = _enteros_docenas_pares(cantidad)
    destino[campo] = total
    destino[f"{campo}_docenas"] = docenas
    destino[f"{campo}_pares"] = pares


def _enriquecer_fila_operario(
    fila: Dict[str, Any],
    *,
    aid: int,
    desglose_confirmado: Dict[ClaveCeldaCC, Dict[str, Any]],
    borrador_celdas: Dict[ClaveCeldaCC, Dict[str, Decimal]],
) -> None:
    clave = (aid, fila["id_operario"], fila["id_mpr_turno"], fila["id_mpr_linea"])
    conf = desglose_confirmado.get(clave, {})
    segunda = to_decimal_or_none(conf.get("segunda")) or _CERO
    scrap = to_decimal_or_none(conf.get("scrap")) or _CERO
    clasificado = segunda + scrap
    fila["clasificado_2da_scrap"] = clasificado
    fila["borrador_segunda"] = (borrador_celdas.get(clave) or {}).get("segunda", _CERO)
    fila["borrador_scrap"] = (borrador_celdas.get(clave) or {}).get("scrap", _CERO)
    remanente = max(_CERO, fila["fabricado"] - clasificado)
    fila["remanente_2da_scrap"] = remanente
    fila["editable_2da_scrap"] = bool(
        fila.get("desde_parte") and remanente > 0 and not fila.get("ajuste_sin_linea")
    )
    _anotar_enteros_cantidad(fila, "clasificado_segunda", segunda)
    _anotar_enteros_cantidad(fila, "clasificado_scrap", scrap)
    _anotar_enteros_cantidad(fila, "clasificado_semi_op", conf.get("semi") or _CERO)


def _nombre_linea(id_mpr_linea: Optional[int], nombre: Any = None) -> str:
    if id_mpr_linea is None:
        return "Sin línea registrada"
    return str_or_default(nombre, f"Línea {id_mpr_linea}")

def construir_bloques_cc_articulo(
    base_empresa: str,
    fecha: date,
    *,
    solo_pendiente: bool = False,
    marcas_incluidos: Optional[Iterable[int]] = None,
    modo_roster: Optional[bool] = None,
) -> Dict[str, Any]:
    """Construye un bloque por artículo usando parte ∪ saldo ∪ ledger del día."""
    from mpr.repositories.clasificacion_borrador import (
        listar_lineas_borrador_cc_consolidado,
        eliminar_borrador_legacy_fecha,
        tiene_borrador,
        tiene_borrador_cc_consolidado,
    )
    from mpr.repositories.transicion_lote import (
        desglose_cc_confirmado_por_celda_fecha,
        semi_agregado_por_articulo_fecha,
    )
    from mpr.services import _fetch_descripciones_articulo, _filtrar_ids_por_marcas

    if not (base_empresa or "").strip() or to_date_or_none(fecha) is None:
        return {
            "bloques": [],
            "filas": [],
            "filas_vacio": True,
            "hay_filas_editables": False,
            "requiere_fecha": fecha is None,
            "requiere_fecha_turno": False,
            "tiene_borrador": False,
            "borrador_incompatible": False,
            "aviso_borrador": "",
        }
    if modo_roster is not None:
        solo_pendiente = not bool(modo_roster)

    celdas = acumular_celdas_cc_por_linea(base_empresa, fecha)
    parte_por_fila: Dict[ClaveCeldaCC, Dict[str, Any]] = {}
    for clave, datos in celdas.items():
        aid, oid, tid, lid = clave
        parte_por_fila[clave] = {
            "id_articulo": aid,
            "id_operario": oid,
            "id_mpr_turno": tid,
            "id_mpr_linea": lid,
            "operario_nombre": str_or_default(datos.get("operario_nombre"), "-"),
            "turno_nombre": str_or_default(datos.get("turno_nombre"), "-"),
            "linea_nombre": _nombre_linea(lid, datos.get("linea_nombre")),
            "fabricado": to_decimal_or_none(datos.get("cantidad")) or _CERO,
            "desde_parte": True,
            "ajuste_sin_linea": bool(datos.get("ajuste_sin_linea")),
        }

    ids_parte = {clave[0] for clave in parte_por_fila}
    stock = _pivot_saldo_produccion(base_empresa)
    ids_saldo = {
        int(aid)
        for aid, por_tipo in stock.items()
        if (to_decimal_or_none(por_tipo.get(TIPO_MPR_PRODUCCION)) or _CERO) > 0
    }
    try:
        desglose_confirmado = desglose_cc_confirmado_por_celda_fecha(
            base_empresa, fecha, None
        )
    except Exception:
        desglose_confirmado = {}
    ids_ledger = {clave[0] for clave in desglose_confirmado}
    semi = semi_agregado_por_articulo_fecha(
        base_empresa, fecha, sorted(ids_parte | set(stock) | ids_ledger)
    )
    universo = ids_parte | ids_saldo | set(semi) | ids_ledger
    if marcas_incluidos:
        universo &= _filtrar_ids_por_marcas(
            base_empresa, sorted(universo), list(marcas_incluidos)
        )
    descripciones = _fetch_descripciones_articulo(base_empresa, sorted(universo))
    nombres_turno = _nombres_turno(base_empresa)
    try:
        borrador_nuevo = tiene_borrador_cc_consolidado(base_empresa, fecha)
        lineas_borrador = (
            listar_lineas_borrador_cc_consolidado(base_empresa, fecha)
            if borrador_nuevo
            else []
        )
    except Exception:
        borrador_nuevo = False
        lineas_borrador = []
    try:
        borrador_viejo = tiene_borrador(base_empresa, fecha, None)
    except Exception:
        borrador_viejo = False
    # Shape viejo (fecha+turno) no se migra: se descarta para no mostrar aviso
    # ni precargar cantidades incompatibles con la grilla consolidada.
    if borrador_viejo:
        try:
            eliminar_borrador_legacy_fecha(base_empresa, fecha)
        except Exception:
            pass
    borrador_incompatible = False
    borrador_semi: Dict[int, Decimal] = {}
    borrador_celdas: Dict[ClaveCeldaCC, Dict[str, Decimal]] = {}
    for linea in lineas_borrador:
        aid_b = to_int_or_none(linea.get("id_articulo"))
        oid_b = to_int_or_none(linea.get("id_operario"))
        tid_b = to_int_or_none(linea.get("id_mpr_turno"))
        lid_b = to_int_or_none(linea.get("id_mpr_linea")) or None
        if aid_b is None:
            continue
        if oid_b is None or tid_b is None:
            borrador_semi[aid_b] = (
                borrador_semi.get(aid_b, _CERO)
                + (to_decimal_or_none(linea.get("cant_semi")) or _CERO)
            )
            continue
        borrador_celdas[(aid_b, oid_b, tid_b, lid_b)] = {
            "segunda": to_decimal_or_none(linea.get("cant_2da")) or _CERO,
            "scrap": to_decimal_or_none(linea.get("cant_scrap")) or _CERO,
        }

    bloques: List[Dict[str, Any]] = []
    confirmadas_ocultas = 0
    for aid in sorted(universo):
        saldo = to_decimal_or_none(
            stock.get(aid, {}).get(TIPO_MPR_PRODUCCION)
        ) or _CERO
        if solo_pendiente and saldo <= 0:
            continue
        filas = [
            dict(datos)
            for (art, _op, _turno, _linea), datos in parte_por_fila.items()
            if art == aid
        ]
        tenia_parte = bool(filas)
        for clave, conf in desglose_confirmado.items():
            art, oid, tid, lid = clave
            if art != aid or clave in parte_por_fila:
                continue
            filas.append({
                "id_articulo": aid,
                "id_operario": oid,
                "id_mpr_turno": tid,
                "id_mpr_linea": lid,
                "operario_nombre": str_or_default(conf.get("operario_nombre"), "-"),
                "turno_nombre": nombres_turno.get(tid, "—"),
                "linea_nombre": _nombre_linea(lid, conf.get("linea_nombre")),
                "fabricado": _CERO,
                "desde_parte": False,
                "huerfano": False,
            })
        for fila in filas:
            if fila.get("turno_nombre") in (None, "", "-") and fila.get("id_mpr_turno"):
                fila["turno_nombre"] = nombres_turno.get(int(fila["id_mpr_turno"]), "—")
            _enriquecer_fila_operario(
                fila,
                aid=aid,
                desglose_confirmado=desglose_confirmado,
                borrador_celdas=borrador_celdas,
            )
        filas.sort(
            key=lambda f: (
                str(f.get("turno_nombre") or ""),
                str(f.get("operario_nombre") or ""),
                f.get("id_mpr_linea") is None,
                str(f.get("linea_nombre") or ""),
                f.get("id_mpr_linea") or 0,
            )
        )
        if solo_pendiente:
            filas_pendientes = [
                fila for fila in filas
                if not fila["clasificado_2da_scrap"]
                or fila["remanente_2da_scrap"] > 0
            ]
            confirmadas_ocultas += len(filas) - len(filas_pendientes)
            filas = filas_pendientes
        huerfano = not tenia_parte
        if not filas:
            filas = [{
                "id_articulo": aid,
                "id_operario": None,
                "id_mpr_turno": None,
                "id_mpr_linea": None,
                "linea_nombre": "—",
                "operario_nombre": (
                    "Sin operario en el parte" if huerfano else "—"
                ),
                "turno_nombre": "—",
                "fabricado": _CERO,
                "huerfano": huerfano,
                "editable_2da_scrap": False,
                "borrador_segunda": _CERO,
                "borrador_scrap": _CERO,
                "clasificado_segunda": 0,
                "clasificado_segunda_docenas": 0,
                "clasificado_segunda_pares": 0,
                "clasificado_scrap": 0,
                "clasificado_scrap_docenas": 0,
                "clasificado_scrap_pares": 0,
            }]
        codigo, descripcion = descripciones.get(aid, ("-", "-"))
        semi_dia = semi.get(aid, _CERO)
        solo_lectura = saldo <= 0
        bloque: Dict[str, Any] = {
            "id_articulo": aid,
            "codigo_manual": str_or_default(codigo, "-"),
            "descripcion": str_or_default(descripcion, "-"),
            "tope_confirmacion": saldo,
            "borrador_semi": borrador_semi.get(aid, _CERO),
            "solo_lectura": solo_lectura,
            "huerfano": huerfano,
            "tiene_operarios": any(
                to_int_or_none(f.get("id_operario")) is not None
                for f in filas
            ),
            "filas": filas,
            "ini_semi_input": _enteros_docenas_pares(
                _CERO if semi_dia else borrador_semi.get(aid, _CERO)
            )[0],
        }
        _anotar_enteros_cantidad(bloque, "saldo_produccion", saldo)
        _anotar_enteros_cantidad(bloque, "semi_mostrar", semi_dia)
        bloques.append(bloque)

    bloques.sort(
        key=lambda b: (
            0 if b.get("tiene_operarios") else 1,
            str(b.get("codigo_manual") or "").lower(),
            str(b.get("descripcion") or "").lower(),
            int(b.get("id_articulo") or 0),
        )
    )
    filas_legacy: List[Dict[str, Any]] = []
    for bloque in bloques:
        for indice, fila in enumerate(bloque["filas"]):
            legacy = dict(fila)
            legacy.update({
                "codigo_manual": bloque["codigo_manual"],
                "descripcion": bloque["descripcion"],
                "saldo_produccion": bloque["saldo_produccion"],
                "max_clasificable": float(bloque["saldo_produccion"]),
                "base_clasificable": float(bloque["saldo_produccion"]),
                "disponible": float(bloque["saldo_produccion"]),
                "solo_lectura": bloque["solo_lectura"],
                "show_articulo": indice == 0,
                "rowspan_articulo": len(bloque["filas"]) if indice == 0 else 1,
            })
            filas_legacy.append(legacy)

    return {
        "bloques": bloques,
        "filas": filas_legacy,
        "filas_vacio": not bloques,
        "hay_filas_editables": any(
            not b["solo_lectura"] and (
                not b["semi_mostrar"] or any(f["editable_2da_scrap"] for f in b["filas"])
            ) for b in bloques
        ),
        "confirmadas_ocultas": confirmadas_ocultas,
        "bloqueos": [],
        "requiere_fecha": False,
        "requiere_fecha_turno": False,
        "componentes": [],
        "componentes_vacio": not bloques,
        "tiene_borrador": borrador_nuevo,
        "borrador_incompatible": borrador_incompatible,
        "aviso_borrador": (
            "El borrador anterior no es compatible; volvé a cargar."
            if borrador_incompatible
            else ""
        ),
    }


def _saldo_produccion_articulo(
    id_articulo: int, base_empresa: str, *, cursor, for_update: bool = True,
) -> Decimal:
    """Bloquea las filas de stock reales antes de leer/confirmar el artículo."""
    bloqueo = " FOR UPDATE" if for_update else ""
    cursor.execute(
        f"""
        SELECT sd.saldo
        FROM stock_deposito sd
        INNER JOIN deposito d ON d.CodDeposito = sd.id_deposito
        WHERE sd.id_articulo = %s
          AND d.tipo_mpr = %s
          AND COALESCE(d.anulado, 'No') = 'No'
        ORDER BY sd.id_deposito{bloqueo}
        """,
        [int(id_articulo), TIPO_MPR_PRODUCCION],
    )
    return sum((
        to_decimal_or_none(row.get("saldo") if isinstance(row, dict) else row[0]) or _CERO
        for row in cursor.fetchall() or []
    ), _CERO)


def _transferir_cc_en_cursor(
    *,
    cursor,
    base_empresa: str,
    id_usuario: int,
    id_articulo: int,
    tipo_destino: str,
    cantidad: Decimal,
    fecha: date,
    id_operario: Optional[int],
    operario_nombre: Optional[str],
    id_mpr_turno: Optional[int],
    id_mpr_linea: Optional[int] = None,
    id_solicitud_cc: Optional[str] = None,
) -> Tuple[int, str]:
    """Mueve stock y registra ledger dentro de la misma transacción CC."""
    from mpr.repositories.transicion_lote import crear_transicion_lote_en_cursor
    from mpr.services import _transferir_etapa_en_cursor

    ok, codigo, comprobante, error = _transferir_etapa_en_cursor(
        cursor,
        base_empresa=base_empresa,
        id_usuario=id_usuario,
        id_articulo=id_articulo,
        tipo_origen=TIPO_MPR_PRODUCCION,
        tipo_destino=tipo_destino,
        cantidad=cantidad,
        fecha=fecha,
    )
    if not ok or codigo is None:
        raise RuntimeError(error or "No se pudo transferir el stock del artículo.")
    crear_transicion_lote_en_cursor(
        cursor,
        id_articulo,
        TIPO_MPR_PRODUCCION,
        tipo_destino,
        cantidad,
        codigo,
        id_usuario,
        id_operario=id_operario,
        operario_nombre=operario_nombre,
        fecha_produccion=fecha,
        id_mpr_turno=id_mpr_turno,
        id_mpr_linea=id_mpr_linea,
        id_solicitud_cc=id_solicitud_cc,
        cantidad_extra=_CERO,
    )
    return codigo, comprobante or ""


def confirmar_cc_consolidado(
    base_empresa: str,
    id_usuario: int,
    fecha: date,
    payload: Dict[int, Dict[str, Any]],
    *,
    id_solicitud_cc: Optional[str] = None,
) -> Dict[str, Any]:
    """Confirma cada artículo en una transacción MySQL y deduplica reenvíos."""
    from mpr.repositories.clasificacion_borrador import eliminar_borrador_cc_articulo
    from mpr.repositories.transicion_lote import (
        cc_solicitud_confirmada_en_cursor,
        clasificado_segunda_scrap_por_celda_fecha,
    )

    resultado: Dict[str, Any] = {"ok": [], "errores": [], "comprobantes": []}
    if id_solicitud_cc:
        try:
            id_solicitud_cc = str(UUID(str(id_solicitud_cc)))
        except (TypeError, ValueError):
            resultado["errores"] = [
                (aid, "La identificación del intento es inválida. Recargá la pantalla.")
                for aid in (payload or {})
            ]
            return resultado

    for id_articulo_raw, datos in (payload or {}).items():
        aid = to_int_or_none(id_articulo_raw)
        if not aid or aid <= 0:
            resultado["errores"].append((id_articulo_raw, "Artículo inválido."))
            continue
        semi = to_decimal_or_none((datos or {}).get("semi")) or _CERO
        lineas_validas: List[Tuple[int, int, Optional[int], str, Decimal]] = []
        error_validacion: Optional[str] = None
        if not semi.is_finite() or semi < 0:
            error_validacion = "La cantidad de Semi debe ser válida y no negativa."
        for linea in (datos or {}).get("lineas", []):
            if len(linea) not in (4, 5):
                error_validacion = "La línea de clasificación es inválida."
                break
            oid = to_int_or_none(linea[0])
            tid = to_int_or_none(linea[1])
            destino = str(linea[2])
            cantidad = to_decimal_or_none(linea[3])
            lid = to_int_or_none(linea[4]) if len(linea) == 5 else None
            if len(linea) == 5 and (lid is None or lid <= 0):
                error_validacion = "La línea de producción es inválida."
                break
            if not oid or oid <= 0 or not tid or tid <= 0 or destino not in {"2da", "scrap"}:
                error_validacion = "Falta operario o turno válido para 2da/desperdicio."
                break
            if cantidad is None or not cantidad.is_finite() or cantidad < 0:
                error_validacion = "Las cantidades deben ser válidas y no negativas."
                break
            if cantidad > 0:
                lineas_validas.append((oid, tid, lid, destino, cantidad))
        if error_validacion:
            resultado["errores"].append((aid, error_validacion))
            continue

        total = semi + sum((linea[4] for linea in lineas_validas), _CERO)
        if total <= 0:
            continue
        comprobantes = []
        try:
            with get_connection(base_empresa) as conn:
                conn.autocommit(False)
                cursor = conn.cursor()
                try:
                    saldo = _saldo_produccion_articulo(
                        aid, base_empresa, cursor=cursor, for_update=True
                    )
                    if id_solicitud_cc and cc_solicitud_confirmada_en_cursor(
                        cursor, id_solicitud_cc, aid, fecha, int(id_usuario)
                    ):
                        conn.commit()
                        resultado["ok"].append(aid)
                        continue
                    if total > saldo:
                        raise ValueError(
                            f"La cantidad total ({total}) supera el saldo Producción disponible ({saldo})."
                        )

                    celdas: Dict[ClaveCeldaCC, Dict[str, Any]] = {}
                    if lineas_validas:
                        celdas = acumular_celdas_cc_por_linea(
                            base_empresa, fecha, id_articulo=aid, cursor=cursor
                        )
                        if not celdas:
                            raise ValueError(
                                "El artículo no tiene parte aprobado del día; solo permite clasificar Semi."
                            )
                        clasificadas = clasificado_segunda_scrap_por_celda_fecha(
                            base_empresa, fecha, [aid], cursor=cursor
                        )
                        pedidos: Dict[ClaveCeldaCC, Decimal] = defaultdict(Decimal)
                        for oid, tid, lid, _destino, cantidad in lineas_validas:
                            pedidos[(aid, oid, tid, lid)] += cantidad
                        for clave, cantidad_post in pedidos.items():
                            celda = celdas.get(clave)
                            if not celda:
                                raise ValueError(
                                    "La 2da/desperdicio no corresponde al operario, turno y línea "
                                    "registrados en el parte."
                                )
                            if celda.get("ajuste_sin_linea"):
                                raise ValueError(
                                    "Hay un ajuste histórico sin línea que impide conocer lo fabricado "
                                    "en cada línea del operario."
                                )
                            fabricado = to_decimal_or_none(celda.get("cantidad")) or _CERO
                            disponible = max(_CERO, fabricado - clasificadas.get(clave, _CERO))
                            if cantidad_post > disponible:
                                nombre_linea = _nombre_linea(clave[3], celda.get("linea_nombre"))
                                raise ValueError(
                                    f"La 2da/desperdicio supera lo fabricado por el operario en el "
                                    f"parte de {nombre_linea} (quedan {disponible} pares)."
                                )

                    # Segunda y Scrap primero. Si cualquier movimiento falla,
                    # se revierten todos los movimientos y el borrador del artículo.
                    movimientos = [
                        (
                            TIPO_MPR_2DA_SELECCION if destino == "2da" else TIPO_MPR_SCRAP,
                            cantidad, oid, tid, lid,
                            str_or_default(celdas[(aid, oid, tid, lid)].get("operario_nombre"), "-"),
                        )
                        for oid, tid, lid, destino, cantidad in lineas_validas
                    ]
                    if semi > 0:
                        movimientos.append((TIPO_MPR_SEMI_ELABORADO, semi, None, None, None, None))
                    for destino, cantidad, oid, tid, lid, nombre_op in movimientos:
                        transferencia = _transferir_cc_en_cursor(
                            cursor=cursor,
                            base_empresa=base_empresa,
                            id_usuario=int(id_usuario),
                            id_articulo=aid,
                            tipo_destino=destino,
                            cantidad=cantidad,
                            fecha=fecha,
                            id_operario=oid,
                            operario_nombre=nombre_op,
                            id_mpr_turno=tid,
                            id_mpr_linea=lid,
                            id_solicitud_cc=id_solicitud_cc,
                        )
                        if isinstance(transferencia, tuple) and transferencia[1]:
                            comprobantes.append(transferencia[1])
                    eliminar_borrador_cc_articulo(base_empresa, fecha, aid, cursor=cursor)
                    conn.commit()
                except Exception:
                    conn.rollback()
                    raise
                finally:
                    cursor.close()
                    conn.autocommit(True)
            resultado["ok"].append(aid)
            resultado["comprobantes"].extend(comprobantes)
        except Exception as exc:
            resultado["errores"].append((aid, str(exc)))
    return resultado
