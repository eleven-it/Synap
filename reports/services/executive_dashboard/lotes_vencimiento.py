"""Lotes próximos a vencer: saldo histórico al corte, paginado en MySQL."""
from __future__ import annotations

from datetime import timedelta

from .base import DashboardFilters, build_paginated_response
from .resumen_v45 import _table_exists
from .stock_v45 import _deposit_scope


def list_lotes_vencimiento(cursor, filters: DashboardFilters) -> dict:
    required = ("lote", "stock", "deposito", "articulo", "cuentaproveedor", "proveedor")
    missing = [name for name in required if not _table_exists(cursor, name)]
    if missing:
        return {"disponible": False, "motivo": "tablas_faltantes",
                "tablas_faltantes": missing, "filas": []}
    deposit_scope, deposits = _deposit_scope("s", filters)
    next_day = (filters.fecha_fin + timedelta(days=1)).isoformat()
    horizon = (filters.fecha_fin + timedelta(days=91)).isoformat()
    grouped = (
        "SELECT l.id_lote,l.id_articulo,l.cod_lote,l.fecha_vto_lote,l.id_proveedor,"
        "l.cod_movimiento_entrada,s.CodDeposito,MAX(d.NombreDeposito) deposito,"
        "SUM(COALESCE(s.Entrada,0)-COALESCE(s.Salida,0)) saldo,"
        "MIN(CASE WHEN COALESCE(s.Entrada,0)>0 THEN s.id_stock ELSE NULL END) id_stock_entrada "
        "FROM lote l STRAIGHT_JOIN stock s ON s.id_lote=l.id_lote "
        "STRAIGHT_JOIN deposito d ON d.CodDeposito=s.CodDeposito "
        "WHERE UPPER(COALESCE(l.anulado,'No'))<>'SI' "
        "AND UPPER(COALESCE(l.devuelto,'No'))<>'SI' "
        "AND l.fecha_vto_lote IS NOT NULL AND l.fecha_vto_lote < %s "
        "AND s.Fecha < %s AND UPPER(COALESCE(s.Anulado,'No'))<>'SI' "
        "AND UPPER(COALESCE(s.tipo_art,'ARTICULO')) NOT IN ('GASTO','SERVICIO') "
        "AND UPPER(COALESCE(s.Comprobante,'')) NOT IN ('PED','PRE','OC') "
        "AND (COALESCE(s.Entrada,0)<>0 OR COALESCE(s.Salida,0)<>0) "
        "AND UPPER(COALESCE(d.anulado,'No'))<>'SI' "
        "AND UPPER(TRIM(COALESCE(d.suma_stock,'No')))='SI'"
        + deposit_scope + " GROUP BY l.id_lote,l.id_articulo,l.cod_lote,"
        "l.fecha_vto_lote,l.id_proveedor,l.cod_movimiento_entrada,s.CodDeposito "
        "HAVING saldo>0"
    )
    origin = "COALESCE(NULLIF(q.cod_movimiento_entrada,0),NULLIF(se.CodigoMovimiento,0),0)"
    source = (
        f"FROM ({grouped}) q LEFT JOIN articulo a ON a.IDArt=q.id_articulo "
        "LEFT JOIN stock se ON se.id_stock=q.id_stock_entrada "
        "LEFT JOIN (SELECT CodigoMovimiento,MAX(id_cuentaproveedor) id_documento "
        "FROM cuentaproveedor WHERE CodigoMovimiento<>0 AND "
        "UPPER(COALESCE(Anulado,'No'))<>'SI' GROUP BY CodigoMovimiento) cps "
        f"ON cps.CodigoMovimiento={origin} "
        "LEFT JOIN cuentaproveedor cp ON cp.id_cuentaproveedor=cps.id_documento "
        "LEFT JOIN proveedor p ON p.Codigo=COALESCE(NULLIF(q.id_proveedor,0),NULLIF(cp.Codigo,0))"
    )
    params = [horizon, next_day] + deposits
    search = ""
    if filters.busqueda:
        pattern = "%" + filters.busqueda.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        search = (" WHERE (COALESCE(a.NombreArticulo,'') LIKE %s OR COALESCE(q.cod_lote,'') LIKE %s "
                  "OR COALESCE(q.deposito,'') LIKE %s OR COALESCE(p.Nombre,'') LIKE %s)")
        params += [pattern] * 4
    cursor.execute(f"SELECT COUNT(*),COALESCE(SUM(q.saldo),0) {source}{search}", params)
    count, total_stock = cursor.fetchone() or (0, 0)
    cursor.execute(
        "SELECT q.id_lote,q.CodDeposito deposito_id,"
        "DATE_FORMAT(q.fecha_vto_lote,'%%Y-%%m-%%d') vencimiento,"
        "DATEDIFF(q.fecha_vto_lote,%s) dias_al_vencimiento,"
        "COALESCE(NULLIF(TRIM(a.NombreArticulo),''),'Sin artículo') articulo,"
        "COALESCE(NULLIF(TRIM(q.cod_lote),''),'Sin lote') lote,"
        "COALESCE(NULLIF(TRIM(q.deposito),''),'Sin depósito') deposito,"
        "COALESCE(NULLIF(TRIM(p.Nombre),''),'Ingreso interno / sin proveedor') proveedor_origen,"
        "COALESCE(NULLIF(TRIM(CONCAT(COALESCE(cp.TipoComprobante,''),' ',"
        "COALESCE(cp.NroComprobante,''))),''),"
        "NULLIF(TRIM(CONCAT(COALESCE(se.Comprobante,''),' ',COALESCE(se.NroComprobante,''))),''),"
        "'Sin comprobante') compra_ingreso,"
        "DATE_FORMAT(COALESCE(cp.Fecha,se.Fecha),'%%Y-%%m-%%d') fecha_ingreso,"
        "q.saldo stock_lote "
        f"{source}{search} "
        "ORDER BY q.fecha_vto_lote,a.NombreArticulo,q.cod_lote,q.CodDeposito,q.id_lote "
        "LIMIT %s OFFSET %s",
        [filters.fecha_fin_str] + params + [filters.limit, filters.offset],
    )
    columns = [field[0] for field in cursor.description]
    rows = [dict(zip(columns, row)) for row in cursor.fetchall() or []]
    for row in rows:
        days = int(row["dias_al_vencimiento"])
        row["estado"] = (f"Vencido hace {abs(days)} {'día' if days == -1 else 'días'}" if days < 0 else
                         "Vence hoy" if days == 0 else f"Vence en {days} {'día' if days == 1 else 'días'}")
        row["stock_lote"] = float(row["stock_lote"] or 0)
    result = build_paginated_response(
        filters, rows, int(count or 0), float(total_stock or 0),
        notas_semanticas=["Saldo por lote y depósito al corte, incluidos vencidos y próximos 90 días.",
                          "El proveedor corresponde al origen del lote."],
    )
    result["kpi"] = "lotes_proximos_vencer"
    return result
