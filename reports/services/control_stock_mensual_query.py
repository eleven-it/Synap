# -*- coding: utf-8 -*-
"""Consultas read-only MySQL para el informe Control de Stock mensual."""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Sequence

from mpr.reportes_transicion_lote_sql import (
    fetch_fabricado_primera_por_articulo_mes,
    fetch_fason_tejeduria_por_articulo_mes,
)
from reports.services.connection_pool import get_mysql_pool
from reports.services.control_stock_mensual_calcs import (
    DEPOSITO_TERMINADO,
    MARCAS_COMPRAS_UNIVERSO,
    VENTAS_ALL_COMPROBANTES,
    VENTAS_STOCK_TIPOS,
    construir_stock_teorico,
    construir_tabla_mensual,
    factor_unidades_compras,
    factor_unidades_ventas,
    incluir_movimiento_compras,
    rango_fechas_desde_meses,
    signo_comprobante_ventas,
)

logger = logging.getLogger(__name__)


def _rows_dicts(cursor) -> List[Dict[str, Any]]:
    rows = cursor.fetchall() or []
    if rows and not isinstance(rows[0], dict):
        cols = [d[0] for d in cursor.description] if cursor.description else []
        return [dict(zip(cols, r)) for r in rows]
    return list(rows)


def _fetch_articulos_meta(cursor, art_ids: Sequence[int]) -> Dict[int, Dict[str, str]]:
    ids = sorted({int(x) for x in art_ids if x is not None})
    if not ids:
        return {}
    out: Dict[int, Dict[str, str]] = {}
    chunk_size = 500
    for i in range(0, len(ids), chunk_size):
        chunk = ids[i : i + chunk_size]
        ph = ",".join(["%s"] * len(chunk))
        cursor.execute(
            f"""
            SELECT a.IDArt AS id_articulo,
                   COALESCE(a.id_manual, '') AS id_manual,
                   COALESCE(a.NombreArticulo, '') AS articulo,
                   COALESCE(m.NombreMarca, '(sin marca)') AS marca
            FROM articulo a
            LEFT JOIN marca m ON m.CodMarca = a.CodigoMarca
            WHERE a.IDArt IN ({ph})
            """,
            chunk,
        )
        for row in _rows_dicts(cursor):
            aid = int(row["id_articulo"])
            out[aid] = {
                "id_manual": str(row.get("id_manual") or "").strip(),
                "articulo": str(row.get("articulo") or "").strip(),
                "marca": str(row.get("marca") or "").strip() or "(sin marca)",
            }
    return out


def fetch_producido_mensual(
    cursor,
    meses: Sequence[str],
    *,
    marcas_ids: Optional[Sequence[int]] = None,
) -> Dict[str, Any]:
    """
    Producido (1ra selección + fasón de tejeduría) en docenas decimales.
    Reutiliza fetch_fabricado_primera_por_articulo_mes y fetch_fason_tejeduria_por_articulo_mes.
    """
    rows_fab = fetch_fabricado_primera_por_articulo_mes(
        cursor,
        meses,
        marcas_ids=marcas_ids,
    )
    rows_fason = fetch_fason_tejeduria_por_articulo_mes(
        cursor,
        meses,
        marcas_ids=marcas_ids,
    )
    all_rows = list(rows_fab) + list(rows_fason)
    art_ids = [int(r["id_articulo"]) for r in all_rows if r.get("id_articulo") is not None]
    meta = _fetch_articulos_meta(cursor, art_ids)

    movimientos: List[Dict[str, Any]] = []
    for r in all_rows:
        aid = int(r["id_articulo"])
        info = meta.get(aid) or {}
        pares = float(r.get("cantidad") or 0.0)
        if abs(pares) < 1e-12:
            continue
        movimientos.append(
            {
                "id_articulo": aid,
                "id_manual": info.get("id_manual") or str(r.get("id_manual") or ""),
                "marca": info.get("marca") or "(sin marca)",
                "articulo": info.get("articulo") or "",
                "ym": r.get("ym"),
                "docenas": pares / 12.0,
            }
        )
    return construir_tabla_mensual(movimientos, meses)


def fetch_compras_mensual(
    cursor,
    meses: Sequence[str],
    *,
    desde_iso: str,
    hasta_excl_iso: str,
    marcas_ids: Optional[Sequence[int]] = None,
) -> Dict[str, Any]:
    """
    Compras en docenas decimales (regla validada 125/125):
    depósito 6, marcas LB/PUS/PUW/RW, Remito Entrada + Mov. Interno Entrada + Ajuste
    excluyendo ajustes de conteo/cutover/corrección de error, multiplicador nU / 12.
    """
    ph_marcas_univ = ",".join(["%s"] * len(MARCAS_COMPRAS_UNIVERSO))
    params: List[Any] = [
        DEPOSITO_TERMINADO,
        desde_iso,
        hasta_excl_iso,
        *MARCAS_COMPRAS_UNIVERSO,
    ]
    marca_extra = ""
    if marcas_ids:
        ph = ",".join(["%s"] * len(marcas_ids))
        marca_extra = f" AND a.CodigoMarca IN ({ph})"
        params.extend(list(marcas_ids))

    cursor.execute(
        f"""
        SELECT s.IDArt AS id_articulo,
               COALESCE(a.id_manual, '') AS id_manual,
               COALESCE(a.NombreArticulo, '') AS articulo,
               COALESCE(m.NombreMarca, '') AS marca,
               DATE_FORMAT(s.Fecha, '%%Y-%%m') AS ym,
               s.TipoComp AS tipo_comp,
               s.CodDeposito AS cod_deposito,
               COALESCE(ms.detalle, '') AS detalle,
               SUM(COALESCE(s.Entrada, 0)) AS entrada
        FROM stock s
        INNER JOIN articulo a ON a.IDArt = s.IDArt
        LEFT JOIN marca m ON m.CodMarca = a.CodigoMarca
        LEFT JOIN movimiento_stock ms ON ms.codigo_movimiento = s.CodigoMovimiento
        WHERE s.CodDeposito = %s
          AND s.Fecha >= %s
          AND s.Fecha < %s
          AND s.Entrada > 0
          AND COALESCE(s.Anulado, 'No') = 'No'
          AND s.TipoComp IN ('Remito Entrada', 'Mov. Interno Entrada', 'Ajuste')
          AND UPPER(TRIM(COALESCE(m.NombreMarca, ''))) IN ({ph_marcas_univ})
          {marca_extra}
        GROUP BY s.IDArt, a.id_manual, a.NombreArticulo, m.NombreMarca,
                 DATE_FORMAT(s.Fecha, '%%Y-%%m'), s.TipoComp, s.CodDeposito, COALESCE(ms.detalle, '')
        """,
        params,
    )

    movimientos: List[Dict[str, Any]] = []
    for r in _rows_dicts(cursor):
        if not incluir_movimiento_compras(
            r.get("tipo_comp"),
            r.get("cod_deposito"),
            r.get("detalle"),
            r.get("marca"),
        ):
            continue
        entrada = float(r.get("entrada") or 0.0)
        if abs(entrada) < 1e-12:
            continue
        articulo = str(r.get("articulo") or "")
        unidades = factor_unidades_compras(articulo)
        movimientos.append(
            {
                "id_articulo": int(r["id_articulo"]),
                "id_manual": str(r.get("id_manual") or ""),
                "marca": str(r.get("marca") or "").strip() or "(sin marca)",
                "articulo": articulo,
                "ym": r.get("ym"),
                "docenas": (entrada * unidades) / 12.0,
            }
        )
    return construir_tabla_mensual(movimientos, meses)


def fetch_ventas_mensual(
    cursor,
    meses: Sequence[str],
    *,
    desde_iso: str,
    hasta_excl_iso: str,
    marcas_ids: Optional[Sequence[int]] = None,
) -> Dict[str, Any]:
    """
    Ventas netas mes a mes en docenas decimales (regla Synap ventas-marca-superart):
    FA/FB/FC/FE/FM menos NCA/NCB/NCC/NCE/NCM, factor P1/P2/P3/P6 o sufijo en nombre.
    """
    ph_cc = ",".join(["%s"] * len(VENTAS_ALL_COMPROBANTES))
    ph_st = ",".join(["%s"] * len(VENTAS_STOCK_TIPOS))
    params: List[Any] = [
        desde_iso,
        hasta_excl_iso,
        *VENTAS_ALL_COMPROBANTES,
        *VENTAS_STOCK_TIPOS,
    ]
    marca_extra = ""
    if marcas_ids:
        ph = ",".join(["%s"] * len(marcas_ids))
        marca_extra = f" AND art.CodigoMarca IN ({ph})"
        params.extend(list(marcas_ids))

    cursor.execute(
        f"""
        SELECT st.IDArt AS id_articulo,
               COALESCE(art.id_manual, '') AS id_manual,
               COALESCE(art.NombreArticulo, '') AS articulo,
               COALESCE(m.NombreMarca, '(sin marca)') AS marca,
               COALESCE(um.nombre_unimed, '') AS nombre_unimed,
               DATE_FORMAT(cc.Fecha, '%%Y-%%m') AS ym,
               cc.TipoComprobante AS tipo_comprobante,
               SUM(COALESCE(st.Cantidad, 0)) AS cantidad
        FROM stock st
        INNER JOIN cuentacliente cc ON cc.CodigoMovimiento = st.CodigoMovimiento
        LEFT JOIN articulo art ON art.IDArt = st.IDArt
        LEFT JOIN rubro ru ON ru.CodigoRubro = art.CodigoRubro
        LEFT JOIN marca m ON m.CodMarca = art.CodigoMarca
        LEFT JOIN unidmed um ON um.id_unimed = art.id_unimed
        WHERE cc.Anulado = 'No'
          AND cc.CodigoMovimiento <> 0
          AND cc.Fecha >= %s
          AND cc.Fecha < %s
          AND cc.TipoComprobante IN ({ph_cc})
          AND st.Anulado = 'No'
          AND st.TipoComp IN ({ph_st})
          AND (ru.CodigoRubro IS NULL OR ru.anulado = 'No')
          AND (art.IDArt IS NULL OR art.tipo_art IS NULL OR art.tipo_art <> 'Gasto')
          {marca_extra}
        GROUP BY st.IDArt, art.id_manual, art.NombreArticulo, m.NombreMarca,
                 um.nombre_unimed, DATE_FORMAT(cc.Fecha, '%%Y-%%m'), cc.TipoComprobante
        """,
        params,
    )

    movimientos: List[Dict[str, Any]] = []
    for r in _rows_dicts(cursor):
        if r.get("id_articulo") is None:
            continue
        signo = signo_comprobante_ventas(r.get("tipo_comprobante"))
        if signo == 0:
            continue
        cant = float(r.get("cantidad") or 0.0)
        if abs(cant) < 1e-12:
            continue
        articulo = str(r.get("articulo") or "")
        factor = factor_unidades_ventas(articulo, r.get("nombre_unimed"))
        movimientos.append(
            {
                "id_articulo": int(r["id_articulo"]),
                "id_manual": str(r.get("id_manual") or ""),
                "marca": str(r.get("marca") or "").strip() or "(sin marca)",
                "articulo": articulo,
                "ym": r.get("ym"),
                "docenas": (signo * cant * factor) / 12.0,
            }
        )
    return construir_tabla_mensual(movimientos, meses)


def fetch_consignacion_mensual(
    cursor,
    meses: Sequence[str],
    *,
    desde_iso: str,
    hasta_excl_iso: str,
    marcas_ids: Optional[Sequence[int]] = None,
) -> Dict[str, Any]:
    """
    Consignación neta en docenas decimales (regla validada 106/106):
    depósito 6, Tipo='Cliente', Remito Salida modalidad 'Consignacion' menos
    Devol - Cliente cuyo codmov_remito corresponde a un remito de consignación.
    """
    params: List[Any] = [DEPOSITO_TERMINADO, desde_iso, hasta_excl_iso]
    marca_extra = ""
    if marcas_ids:
        ph = ",".join(["%s"] * len(marcas_ids))
        marca_extra = f" AND a.CodigoMarca IN ({ph})"
        params.extend(list(marcas_ids))

    cursor.execute(
        f"""
        SELECT s.IDArt AS id_articulo,
               COALESCE(a.id_manual, '') AS id_manual,
               COALESCE(a.NombreArticulo, '') AS articulo,
               COALESCE(m.NombreMarca, '(sin marca)') AS marca,
               DATE_FORMAT(s.Fecha, '%%Y-%%m') AS ym,
               s.TipoComp AS tipo_comp,
               COALESCE(s.Salida, 0) AS salida,
               COALESCE(s.Entrada, 0) AS entrada,
               cp.modalidad_remit AS mod_remito,
               cpr.modalidad_remit AS mod_devol
        FROM stock s
        LEFT JOIN comp_ped cp
               ON cp.CodigoMovimiento = s.CodigoMovimiento
              AND s.TipoComp = 'Remito Salida'
        LEFT JOIN comp_ped cpr
               ON cpr.CodigoMovimiento = s.codmov_remito
              AND cpr.TipoComprobante = 'REM'
        LEFT JOIN articulo a ON a.IDArt = s.IDArt
        LEFT JOIN marca m ON m.CodMarca = a.CodigoMarca
        WHERE s.CodDeposito = %s
          AND s.Tipo = 'Cliente'
          AND s.Fecha >= %s
          AND s.Fecha < %s
          AND s.TipoComp IN ('Remito Salida', 'Devol - Cliente')
          AND COALESCE(s.Anulado, 'No') = 'No'
          {marca_extra}
        """,
        params,
    )

    movimientos: List[Dict[str, Any]] = []
    for r in _rows_dicts(cursor):
        if r.get("id_articulo") is None:
            continue
        tc = r.get("tipo_comp")
        pares = 0.0
        if tc == "Remito Salida" and r.get("mod_remito") == "Consignacion":
            pares = float(r.get("salida") or 0.0)
        elif tc == "Devol - Cliente" and r.get("mod_devol") == "Consignacion":
            pares = -float(r.get("entrada") or 0.0)
        else:
            continue
        if abs(pares) < 1e-12:
            continue
        movimientos.append(
            {
                "id_articulo": int(r["id_articulo"]),
                "id_manual": str(r.get("id_manual") or ""),
                "marca": str(r.get("marca") or "").strip() or "(sin marca)",
                "articulo": str(r.get("articulo") or ""),
                "ym": r.get("ym"),
                "docenas": pares / 12.0,
            }
        )
    return construir_tabla_mensual(movimientos, meses)


def reporte_control_stock_mensual_desde_cursor(
    cursor,
    meses: Sequence[str],
    *,
    marcas_ids: Optional[Sequence[int]] = None,
) -> Dict[str, Any]:
    """Ejecuta las 4 consultas en solo lectura sobre un cursor ya abierto."""
    desde_inc, hasta_inc, hasta_exc = rango_fechas_desde_meses(meses)
    desde_iso = desde_inc.isoformat()
    hasta_excl_iso = hasta_exc.isoformat()

    producido = fetch_producido_mensual(cursor, meses, marcas_ids=marcas_ids)
    compras = fetch_compras_mensual(
        cursor,
        meses,
        desde_iso=desde_iso,
        hasta_excl_iso=hasta_excl_iso,
        marcas_ids=marcas_ids,
    )
    ventas = fetch_ventas_mensual(
        cursor,
        meses,
        desde_iso=desde_iso,
        hasta_excl_iso=hasta_excl_iso,
        marcas_ids=marcas_ids,
    )
    consignacion = fetch_consignacion_mensual(
        cursor,
        meses,
        desde_iso=desde_iso,
        hasta_excl_iso=hasta_excl_iso,
        marcas_ids=marcas_ids,
    )
    stock_teorico = construir_stock_teorico(producido, compras, ventas, consignacion)

    return {
        "meses": list(meses),
        "desde_iso": desde_iso,
        "hasta_iso": hasta_inc.isoformat(),
        "producido": producido,
        "compras": compras,
        "ventas": ventas,
        "consignacion": consignacion,
        "stock_teorico": stock_teorico,
    }


def reporte_control_stock_mensual(
    base_empresa: str,
    *,
    meses: Sequence[str],
    marcas_ids: Optional[Sequence[int]] = None,
) -> Dict[str, Any]:
    """Punto de entrada principal usando el pool MySQL de Synap (solo lectura)."""
    pool = get_mysql_pool(base_empresa)
    with pool.get_connection() as conn:
        cursor = conn.cursor()
        try:
            try:
                cursor.execute("SET SESSION TRANSACTION READ ONLY")
            except Exception:
                pass
            return reporte_control_stock_mensual_desde_cursor(
                cursor,
                meses,
                marcas_ids=marcas_ids,
            )
        finally:
            cursor.close()


def buscar_marcas_control_stock_predictivo(
    base_empresa: str,
    q: str = "",
    *,
    limit: int = 25,
) -> List[Dict[str, Any]]:
    """Autocompletado de marcas para el filtro opcional de Control de Stock mensual."""
    lim = max(1, min(int(limit or 25), 100))
    term = (q or "").strip()
    pool = get_mysql_pool(base_empresa)
    with pool.get_connection() as conn:
        cursor = conn.cursor()
        try:
            try:
                cursor.execute("SET SESSION TRANSACTION READ ONLY")
            except Exception:
                pass
            if term:
                cursor.execute(
                    """
                    SELECT CodMarca AS id, TRIM(NombreMarca) AS nombre
                    FROM marca
                    WHERE COALESCE(anulado, 'No') = 'No'
                      AND TRIM(COALESCE(NombreMarca, '')) <> ''
                      AND NombreMarca LIKE %s
                    ORDER BY NombreMarca ASC
                    LIMIT %s
                    """,
                    [f"%{term}%", lim],
                )
            else:
                cursor.execute(
                    """
                    SELECT CodMarca AS id, TRIM(NombreMarca) AS nombre
                    FROM marca
                    WHERE COALESCE(anulado, 'No') = 'No'
                      AND TRIM(COALESCE(NombreMarca, '')) <> ''
                    ORDER BY NombreMarca ASC
                    LIMIT %s
                    """,
                    [lim],
                )
            return [
                {"id": int(r["id"]), "nombre": str(r["nombre"])}
                for r in _rows_dicts(cursor)
                if r.get("id") is not None
            ]
        finally:
            cursor.close()
