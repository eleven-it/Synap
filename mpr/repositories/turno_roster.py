"""Turnos y roster MPR (principal en el roster y líneas de apoyo en tabla hija)."""
from __future__ import annotations

from datetime import date, datetime
from typing import Any, Dict, List, Optional, Tuple

import MySQLdb

from core.utils.administranet_types import to_date_or_none, to_int_or_none

from mpr.db import mysql_cursor
from mpr.repositories.records import TurnoRecord, _coerce_time


class CambioRosterBloqueado(ValueError):
    """Una edición no es compatible con la asignación o el ledger vigente."""


def _row_to_turno(base_empresa: str, row: Dict[str, Any]) -> TurnoRecord:
    return TurnoRecord(
        id_mpr_turno=int(row["id_mpr_turno"]),
        nombre=str(row.get("nombre") or ""),
        hora_inicio=row.get("hora_inicio"),
        hora_fin=row.get("hora_fin"),
        activo=bool(row.get("activo", 1)),
        base_empresa=base_empresa,
    )


def listar_turnos_dict(
    base_empresa: str,
    solo_activos: bool = True,
) -> List[Dict[str, Any]]:
    base = (base_empresa or "").strip()
    if not base:
        return []
    sql = """
        SELECT id_mpr_turno, nombre, hora_inicio, hora_fin, activo
        FROM mpr_turno
    """
    params: List[Any] = []
    if solo_activos:
        sql += " WHERE activo = 1"
    sql += " ORDER BY nombre"
    with mysql_cursor(base, dict_cursor=True) as cursor:
        cursor.execute(sql, params)
        out: List[Dict[str, Any]] = []
        for row in cursor.fetchall() or []:
            tid = to_int_or_none(row.get("id_mpr_turno"))
            if tid is None:
                continue
            hi = _coerce_time(row.get("hora_inicio"))
            hf = _coerce_time(row.get("hora_fin"))
            out.append({
                "id": tid,
                "nombre": str(row.get("nombre") or ""),
                "hora_inicio": hi.strftime("%H:%M"),
                "hora_fin": hf.strftime("%H:%M"),
                "activo": bool(row.get("activo", 1)),
            })
        return out


def obtener_turno_record(
    base_empresa: str,
    id_turno: int,
) -> Optional[TurnoRecord]:
    base = (base_empresa or "").strip()
    tid = to_int_or_none(id_turno)
    if not base or tid is None:
        return None
    with mysql_cursor(base, dict_cursor=True) as cursor:
        cursor.execute(
            """
            SELECT id_mpr_turno, nombre, hora_inicio, hora_fin, activo
            FROM mpr_turno WHERE id_mpr_turno = %s
            """,
            [tid],
        )
        row = cursor.fetchone()
        if not row:
            return None
        return _row_to_turno(base, row)


def crear_turno_mysql(
    base_empresa: str,
    nombre: str,
    hora_inicio: Any,
    hora_fin: Any,
) -> int:
    base = (base_empresa or "").strip()
    hi = _coerce_time(hora_inicio)
    hf = _coerce_time(hora_fin)
    with mysql_cursor(base) as cursor:
        cursor.execute(
            """
            INSERT INTO mpr_turno (nombre, hora_inicio, hora_fin, activo)
            VALUES (%s, %s, %s, 1)
            """,
            [nombre.strip(), hi, hf],
        )
        return int(cursor.lastrowid)


def guardar_turno_record(
    base_empresa: str,
    turno: TurnoRecord,
    update_fields=None,
) -> None:
    base = (base_empresa or "").strip()
    fields = set(update_fields or ["nombre", "hora_inicio", "hora_fin", "activo"])
    sets: List[str] = []
    params: List[Any] = []
    if "nombre" in fields:
        sets.append("nombre = %s")
        params.append(turno.nombre)
    if "hora_inicio" in fields:
        sets.append("hora_inicio = %s")
        params.append(turno.hora_inicio)
    if "hora_fin" in fields:
        sets.append("hora_fin = %s")
        params.append(turno.hora_fin)
    if "activo" in fields:
        sets.append("activo = %s")
        params.append(1 if turno.activo else 0)
    if not sets:
        return
    params.append(turno.id_mpr_turno)
    with mysql_cursor(base) as cursor:
        cursor.execute(
            f"UPDATE mpr_turno SET {', '.join(sets)} WHERE id_mpr_turno = %s",
            params,
        )


def toggle_turno_activo_mysql(
    base_empresa: str,
    id_turno: int,
    activo: bool,
) -> None:
    base = (base_empresa or "").strip()
    with mysql_cursor(base) as cursor:
        cursor.execute(
            "UPDATE mpr_turno SET activo = %s WHERE id_mpr_turno = %s",
            [1 if activo else 0, int(id_turno)],
        )


def _tabla_apoyos_ausente(error: Exception) -> bool:
    # MySQL devuelve 1146 como ProgrammingError según la versión de mysqlclient.
    return (
        isinstance(error, MySQLdb.Error)
        and error.args
        and error.args[0] == 1146
        and "mpr_roster_linea_apoyo" in str(error).lower()
    )


def listar_roster_rango(
    base_empresa: str,
    fecha_desde: date,
    fecha_hasta: date,
) -> List[Dict[str, Any]]:
    base = (base_empresa or "").strip()
    with mysql_cursor(base, dict_cursor=True) as cursor:
        cursor.execute(
            """
            SELECT r.id_mpr_roster_dia, r.fecha, r.id_operario, r.id_mpr_turno,
                   t.nombre AS nombre_turno, r.id_mpr_linea, l.nombre AS nombre_linea,
                   h.id_mpr_linea AS id_linea_habitual, lh.nombre AS nombre_linea_habitual
            FROM mpr_roster_dia r
            INNER JOIN mpr_turno t ON t.id_mpr_turno = r.id_mpr_turno
            LEFT JOIN mpr_linea l ON l.id_mpr_linea = r.id_mpr_linea
            LEFT JOIN mpr_operario_linea h ON h.id_mpr_operario_linea = (
                SELECT oh.id_mpr_operario_linea FROM mpr_operario_linea oh
                WHERE oh.id_operario = r.id_operario AND oh.vigencia_desde <= r.fecha
                  AND (oh.vigencia_hasta IS NULL OR oh.vigencia_hasta > r.fecha)
                ORDER BY oh.vigencia_desde DESC, oh.id_mpr_operario_linea DESC
                LIMIT 1
            )
            LEFT JOIN mpr_linea lh ON lh.id_mpr_linea = h.id_mpr_linea
            WHERE r.fecha >= %s AND r.fecha <= %s
            ORDER BY r.fecha, r.id_operario
            """,
            [fecha_desde, fecha_hasta],
        )
        filas = list(cursor.fetchall() or [])
        if not filas:
            return filas
        try:
            cursor.execute(
                """
                SELECT a.id_mpr_roster_dia, l.id_mpr_linea, l.nombre, l.activo
                FROM mpr_roster_dia r
                INNER JOIN mpr_roster_linea_apoyo a USING (id_mpr_roster_dia)
                INNER JOIN mpr_linea l ON l.id_mpr_linea = a.id_mpr_linea
                WHERE r.fecha BETWEEN %s AND %s
                ORDER BY a.id_mpr_roster_dia, a.id_mpr_linea
                """,
                [fecha_desde, fecha_hasta],
            )
            por_roster: Dict[int, List[Dict[str, Any]]] = {}
            for apoyo in cursor.fetchall() or []:
                por_roster.setdefault(int(apoyo["id_mpr_roster_dia"]), []).append({
                    "id": int(apoyo["id_mpr_linea"]),
                    "nombre": str(apoyo.get("nombre") or ""),
                    "activo": bool(apoyo["activo"]),
                })
            for fila in filas:
                fila["lineas_apoyo"] = por_roster.get(int(fila["id_mpr_roster_dia"]), [])
        except MySQLdb.Error as e:
            if not _tabla_apoyos_ausente(e):
                raise
        return filas


def listar_operarios_roster_dia_turno(
    base_empresa: str,
    fecha: date,
    id_mpr_turno: int,
) -> List[int]:
    base = (base_empresa or "").strip()
    with mysql_cursor(base, dict_cursor=True) as cursor:
        cursor.execute(
            """
            SELECT id_operario FROM mpr_roster_dia
            WHERE fecha = %s AND id_mpr_turno = %s
            ORDER BY id_operario
            """,
            [fecha, int(id_mpr_turno)],
        )
        return [
            int(r["id_operario"])
            for r in (cursor.fetchall() or [])
            if r.get("id_operario") is not None
        ]


def upsert_roster(
    base_empresa: str,
    fecha: date,
    id_operario: int,
    id_mpr_turno: int,
    id_mpr_linea: Optional[int] = None,
) -> None:
    """Alta/actualización de la asignación diaria por (fecha, operario, turno).

    Un valor NULL conserva la principal y los apoyos en un turno ya asignado.
    Un override explícito pasa por las mismas validaciones que el editor.
    """
    base = (base_empresa or "").strip()
    linea = to_int_or_none(id_mpr_linea)
    with mysql_cursor(base, dict_cursor=True) as cursor:
        if linea is not None:
            cursor.execute("START TRANSACTION")
            roster = _roster_en_cursor(cursor, fecha, id_operario, id_mpr_turno, bloquear=True)
            if roster:
                motivo = _actualizar_lineas_roster_en_cursor(
                    cursor, roster, fecha, id_operario, id_mpr_turno, linea, None,
                )
                if motivo:
                    raise CambioRosterBloqueado(motivo)
                return
            cursor.execute(
                "SELECT id_mpr_linea FROM mpr_linea WHERE id_mpr_linea = %s AND activo = 1 FOR UPDATE",
                [linea],
            )
            if not cursor.fetchone():
                raise CambioRosterBloqueado("La línea principal no existe o está inactiva.")
        cursor.execute(
            """
            INSERT INTO mpr_roster_dia (fecha, id_operario, id_mpr_turno, id_mpr_linea)
            VALUES (%s, %s, %s, %s)
            ON DUPLICATE KEY UPDATE id_mpr_linea = id_mpr_linea
            """,
            [fecha, int(id_operario), int(id_mpr_turno), linea],
        )
        if linea is not None and cursor.rowcount != 1:
            roster = _roster_en_cursor(cursor, fecha, id_operario, id_mpr_turno, bloquear=True)
            if not roster:
                raise CambioRosterBloqueado("No se pudo asignar el turno solicitado.")
            motivo = _actualizar_lineas_roster_en_cursor(
                cursor, roster, fecha, id_operario, id_mpr_turno, linea, None,
            )
            if motivo:
                raise CambioRosterBloqueado(motivo)


def turnos_del_operario_dia(
    base_empresa: str,
    id_operario: int,
    fecha: date,
) -> List[int]:
    """Lista de ``id_mpr_turno`` asignados al operario en ``fecha`` (orden estable)."""
    base = (base_empresa or "").strip()
    oid = to_int_or_none(id_operario)
    if not base or oid is None:
        return []
    with mysql_cursor(base, dict_cursor=True) as cursor:
        cursor.execute(
            """
            SELECT id_mpr_turno FROM mpr_roster_dia
            WHERE fecha = %s AND id_operario = %s
            ORDER BY id_mpr_turno
            """,
            [fecha, oid],
        )
        out: List[int] = []
        for row in cursor.fetchall() or []:
            tid = to_int_or_none(row.get("id_mpr_turno"))
            if tid is not None:
                out.append(tid)
        return out


def turno_del_operario_dia(
    base_empresa: str,
    id_operario: int,
    fecha: date,
) -> Optional[int]:
    """Compat transitoria: primer turno del día o None. Preferir ``turnos_del_operario_dia``."""
    turnos = turnos_del_operario_dia(base_empresa, id_operario, fecha)
    return turnos[0] if turnos else None


def roster_turno_asignado(
    base_empresa: str,
    fecha: date,
    id_operario: int,
    id_mpr_turno: int,
) -> bool:
    """Indica si el operario tiene ese turno asignado en la fecha."""
    tid = to_int_or_none(id_mpr_turno)
    if tid is None:
        return False
    return tid in turnos_del_operario_dia(base_empresa, id_operario, fecha)


def override_linea_roster(
    base_empresa: str,
    fecha: date,
    id_operario: int,
    id_mpr_turno: Optional[int] = None,
) -> Optional[int]:
    """Override de línea del roster para fecha+operario (+ turno si se indica).

    Con ``id_mpr_turno=None`` mantiene comportamiento legacy (LIMIT 1) para
    callers que aún no pasan turno.
    """
    base = (base_empresa or "").strip()
    oid = to_int_or_none(id_operario)
    tid = to_int_or_none(id_mpr_turno)
    if not base or oid is None:
        return None
    sql = """
        SELECT id_mpr_linea FROM mpr_roster_dia
        WHERE fecha = %s AND id_operario = %s
    """
    params: List[Any] = [fecha, oid]
    if tid is not None:
        sql += " AND id_mpr_turno = %s"
        params.append(tid)
    sql += " LIMIT 1"
    with mysql_cursor(base, dict_cursor=True) as cursor:
        cursor.execute(sql, params)
        row = cursor.fetchone()
        return to_int_or_none(row.get("id_mpr_linea")) if row else None


def update_roster_linea(
    base_empresa: str,
    fecha: date,
    id_operario: int,
    id_mpr_turno: int,
    id_mpr_linea: Optional[int],
) -> int:
    """Actualiza el override explícito sin sobrescribir apoyos."""
    motivo = actualizar_lineas_roster(
        base_empresa, fecha, id_operario, id_mpr_turno, id_mpr_linea,
    )
    if motivo:
        raise CambioRosterBloqueado(motivo)
    return 1


def eliminar_roster_turno(
    base_empresa: str,
    fecha: date,
    id_operario: int,
    id_turno: int,
    *,
    validar: bool = False,
) -> int:
    """Elimina la asignación de un turno concreto (fecha + operario + turno)."""
    base = (base_empresa or "").strip()
    with mysql_cursor(base, dict_cursor=validar) as cursor:
        if validar:
            cursor.execute("START TRANSACTION")
            if not _roster_en_cursor(cursor, fecha, id_operario, id_turno, bloquear=True):
                return 0
            motivo, borradores = _estado_edicion_roster_en_cursor(
                cursor, fecha, id_operario, id_turno, leer_atribucion=False,
            )
            if motivo:
                raise CambioRosterBloqueado(motivo)
            if borradores:
                raise CambioRosterBloqueado(
                    "No se puede quitar el turno: hay datos en parte borrador/pendiente."
                )
        cursor.execute(
            """
            DELETE FROM mpr_roster_dia
            WHERE fecha = %s AND id_operario = %s AND id_mpr_turno = %s
            """,
            [fecha, int(id_operario), int(id_turno)],
        )
        return int(cursor.rowcount or 0)


def eliminar_roster(
    base_empresa: str,
    fecha: date,
    id_operario: int,
) -> int:
    """Elimina **todos** los turnos del operario en esa fecha. Preferir ``eliminar_roster_turno``."""
    base = (base_empresa or "").strip()
    with mysql_cursor(base) as cursor:
        cursor.execute(
            """
            DELETE FROM mpr_roster_dia
            WHERE fecha = %s AND id_operario = %s
            """,
            [fecha, int(id_operario)],
        )
        return int(cursor.rowcount or 0)


def _habitual_en_cursor(cursor, fecha: date, id_operario: int) -> Optional[int]:
    cursor.execute(
        """
        SELECT id_mpr_linea FROM mpr_operario_linea
        WHERE id_operario = %s AND vigencia_desde <= %s
          AND (vigencia_hasta IS NULL OR vigencia_hasta > %s)
        ORDER BY vigencia_desde DESC
        LIMIT 1
        """,
        [id_operario, fecha, fecha],
    )
    row = cursor.fetchone()
    return to_int_or_none(row.get("id_mpr_linea")) if row else None


def _roster_en_cursor(cursor, fecha: date, id_operario: int, id_turno: int, bloquear: bool):
    sql = """
        SELECT id_mpr_roster_dia, id_mpr_linea FROM mpr_roster_dia
        WHERE fecha = %s AND id_operario = %s AND id_mpr_turno = %s
    """
    cursor.execute(sql + (" FOR UPDATE" if bloquear else ""), [fecha, id_operario, id_turno])
    return cursor.fetchone()


def _apoyos_en_cursor(cursor, id_roster: int, *, solo_activas: bool = False) -> List[int]:
    sql = """
        SELECT a.id_mpr_linea FROM mpr_roster_linea_apoyo a
        INNER JOIN mpr_linea l ON l.id_mpr_linea = a.id_mpr_linea
        WHERE a.id_mpr_roster_dia = %s
    """
    if solo_activas:
        sql += " AND l.activo = 1"
    cursor.execute(sql + " ORDER BY a.id_mpr_linea", [id_roster])
    return [int(row["id_mpr_linea"]) for row in cursor.fetchall() or []]


def lineas_roster_en_cursor(
    cursor, fecha: date, id_operario: int, id_turno: int, *, bloquear: bool = False,
) -> List[int]:
    """Principal efectiva y apoyos activos de un turno asignado.

    El llamador puede bloquear la fila de roster dentro de su transacción para
    serializar una carga del parte con la edición de líneas por el supervisor.
    """
    roster = _roster_en_cursor(cursor, fecha, id_operario, id_turno, bloquear)
    if not roster:
        return []
    principal = to_int_or_none(roster.get("id_mpr_linea"))
    if principal is None:
        principal = _habitual_en_cursor(cursor, fecha, id_operario)
    if principal is None:
        return []
    try:
        apoyos = _apoyos_en_cursor(cursor, int(roster["id_mpr_roster_dia"]), solo_activas=True)
    except MySQLdb.Error as e:
        if not _tabla_apoyos_ausente(e):
            raise
        apoyos = []
    return [principal, *(lid for lid in apoyos if lid != principal)]


def lineas_roster_turno(
    base_empresa: str, fecha: date, id_operario: int, id_turno: int,
) -> List[int]:
    with mysql_cursor((base_empresa or "").strip(), dict_cursor=True) as cursor:
        return lineas_roster_en_cursor(cursor, fecha, id_operario, id_turno)


def _estado_edicion_roster_en_cursor(
    cursor, fecha: date, id_operario: int, id_turno: int, *, leer_atribucion: bool,
) -> Tuple[Optional[str], List[Optional[int]]]:
    select = """
        SELECT LOWER(COALESCE(p.estado, '')) AS estado,
               COALESCE(p.movimiento_fisico_ok, 0) AS movimiento_fisico_ok,
               {atribucion} AS id_mpr_linea
        FROM mpr_parte p
        INNER JOIN mpr_parte_linea pl ON pl.id_mpr_parte = p.id_mpr_parte
        WHERE p.fecha_produccion = %s AND p.id_mpr_turno = %s AND pl.id_operario = %s
        FOR UPDATE
    """
    cursor.execute(
        select.format(atribucion="pl.id_mpr_linea" if leer_atribucion else "NULL"),
        [fecha, id_turno, id_operario],
    )
    borradores: List[Optional[int]] = []
    for fila in cursor.fetchall() or []:
        if fila["estado"] not in ("borrador", "pendiente") or fila["movimiento_fisico_ok"]:
            return (
                "No se puede modificar: el operario tiene un parte aprobado o con movimiento físico "
                "en esa fecha y turno.",
                [],
            )
        borradores.append(to_int_or_none(fila.get("id_mpr_linea")))
    cursor.execute(
        """
        SELECT 1 FROM mpr_transicion_lote
        WHERE fecha_produccion = %s AND id_mpr_turno = %s AND id_operario = %s
        LIMIT 1 FOR UPDATE
        """,
        [fecha, id_turno, id_operario],
    )
    if cursor.fetchone() is not None:
        return (
            "No se puede modificar: el operario ya tiene control de calidad registrado "
            "en esa fecha y turno.",
            [],
        )
    return None, borradores


def actualizar_lineas_roster(
    base_empresa: str,
    fecha: date,
    id_operario: int,
    id_turno: int,
    id_linea: Optional[int],
    ids_linea_apoyo: Optional[List[int]] = None,
) -> Optional[str]:
    """Actualiza principal y apoyos en una transacción; None en caso de éxito.

    Los apoyos omitidos se conservan; una lista vacía pide quitarlos. No se
    abre un segundo cursor del repositorio dentro de esta transacción porque
    el pool de la aplicación reutiliza la conexión de la solicitud.
    """
    base = (base_empresa or "").strip()
    with mysql_cursor(base, dict_cursor=True) as cursor:
        cursor.execute("START TRANSACTION")
        roster = _roster_en_cursor(cursor, fecha, id_operario, id_turno, bloquear=True)
        if not roster:
            return "El operario no tiene ese turno asignado en esa fecha."
        return _actualizar_lineas_roster_en_cursor(
            cursor, roster, fecha, id_operario, id_turno, id_linea, ids_linea_apoyo,
        )


def _actualizar_lineas_roster_en_cursor(
    cursor, roster, fecha: date, id_operario: int, id_turno: int,
    id_linea: Optional[int], ids_linea_apoyo: Optional[List[int]],
) -> Optional[str]:
    id_roster = int(roster["id_mpr_roster_dia"])
    habitual = _habitual_en_cursor(cursor, fecha, id_operario)
    override_actual = to_int_or_none(roster.get("id_mpr_linea"))
    principal_actual = override_actual or habitual
    principal_nueva = id_linea or habitual
    try:
        apoyos_actuales = set(_apoyos_en_cursor(cursor, id_roster))
        tiene_detalle = True
    except MySQLdb.Error as e:
        if not _tabla_apoyos_ausente(e):
            raise
        if ids_linea_apoyo:
            return "La base todavía no tiene habilitadas las líneas de apoyo."
        tiene_detalle = False
        apoyos_actuales = set()
    apoyos_nuevos = apoyos_actuales if ids_linea_apoyo is None else set(ids_linea_apoyo)
    if ids_linea_apoyo is not None and len(apoyos_nuevos) != len(ids_linea_apoyo):
        return "No se puede repetir una línea de apoyo."
    if apoyos_nuevos and principal_nueva is None:
        return "Asigná una línea principal antes de agregar apoyos."
    if principal_nueva in apoyos_nuevos:
        return "La línea principal no puede repetirse como apoyo."
    ids_validar = sorted(apoyos_nuevos | ({principal_nueva} if principal_nueva is not None else set()))
    if ids_validar:
        cursor.execute(
            "SELECT id_mpr_linea FROM mpr_linea WHERE activo = 1 AND id_mpr_linea IN ("
            + ", ".join(["%s"] * len(ids_validar)) + ") FOR UPDATE",
            ids_validar,
        )
        if {int(fila["id_mpr_linea"]) for fila in cursor.fetchall() or []} != set(ids_validar):
            return "Seleccioná únicamente líneas activas y existentes."
    if override_actual == id_linea and apoyos_actuales == apoyos_nuevos:
        return None

    motivo, borradores = _estado_edicion_roster_en_cursor(
        cursor, fecha, id_operario, id_turno, leer_atribucion=tiene_detalle,
    )
    if motivo:
        return motivo
    permitidas = apoyos_nuevos | ({principal_nueva} if principal_nueva is not None else set())
    for entrada in borradores:
        # Sin atribución persistida, cambiar la principal reinterpretaría
        # los renglones históricos aunque la anterior quedara como apoyo.
        if entrada is None and principal_actual != principal_nueva:
            return "No se puede cambiar la línea principal: hay un parte borrador o pendiente sin línea registrada."
        if entrada is not None and entrada not in permitidas:
            return "No se puede quitar la línea: tiene cantidades en un parte borrador o pendiente."
    if override_actual != id_linea:
        cursor.execute(
            "UPDATE mpr_roster_dia SET id_mpr_linea = %s WHERE id_mpr_roster_dia = %s",
            [id_linea, id_roster],
        )
    retirados = sorted(apoyos_actuales - apoyos_nuevos)
    if retirados:
        cursor.execute(
            "DELETE FROM mpr_roster_linea_apoyo WHERE id_mpr_roster_dia = %s AND id_mpr_linea IN ("
            + ", ".join(["%s"] * len(retirados)) + ")",
            [id_roster, *retirados],
        )
    nuevos = sorted(apoyos_nuevos - apoyos_actuales)
    if nuevos:
        cursor.executemany(
            "INSERT INTO mpr_roster_linea_apoyo (id_mpr_roster_dia, id_mpr_linea) VALUES (%s, %s)",
            [(id_roster, lid) for lid in nuevos],
        )
    return None
