"""Rentabilidad por producto con un único ajuste global de cabeceras."""
from __future__ import annotations

from decimal import Decimal

from .base import DashboardFilters, build_paginated_response, round_money
from .comercial_v45 import _period, _sales, _stock_scope
from .conciliacion_ventas import conciliar_ventas
from .cantidad_fisica import cantidad_habilitada, expresion_cantidad, validar_modo
from .resumen_v45 import _table_exists
from .ventas_marca_conciliacion import PRODUCT_GROUPS


def list_rentabilidad_agrupada(cursor, filters: DashboardFilters, *, dimension: str,
                               gross: bool = False, order: str = "importe_desc",
                               cantidad_modo: str = "unidad") -> dict:
    if dimension not in PRODUCT_GROUPS:
        raise ValueError("Agrupación de productos inválida")
    group_id, group_name, group_join, group_tables = PRODUCT_GROUPS[dimension]
    required = ("stock", "cuentacliente", "articulo") + group_tables
    missing = [table for table in required if not _table_exists(cursor, table)]
    if missing:
        return {"disponible": False, "motivo": "tablas_faltantes",
                "tablas_faltantes": missing, "filas": []}
    selector_habilitado = cantidad_habilitada(cursor)
    validar_modo(cantidad_modo, selector_habilitado)
    scope, scope_params = _stock_scope(filters)
    sale = ("COALESCE(s.PrecioNetoxR,0)+COALESCE(s.PrecioIVAxR,0)+"
            "COALESCE(s.ImpIB,0)+COALESCE(s.impuesto_interno_subtotal,0)"
            if gross else "COALESCE(s.PrecioNetoxR,0)")
    cost = ("COALESCE(s.PrecioCostoxR,0)*(1+(COALESCE((SELECT MAX(iv.Alicuota) "
            "FROM iva iv WHERE iv.ID=CAST(COALESCE(s.Alicuota,0) AS UNSIGNED)),0)/100))"
            if gross else "COALESCE(s.PrecioCostoxR,0)")
    sign = "CASE WHEN s.TipoComp='Devol - Cliente' THEN -1 ELSE 1 END"
    source = (
        "FROM stock s LEFT JOIN articulo a ON a.IDArt=s.IDArt " +
        ("LEFT JOIN unidmed um ON um.id_unimed=a.id_unimed " if selector_habilitado else "") +
        group_join +
        "WHERE s.Fecha >= %s AND s.Fecha < %s AND s.CodigoMovimiento<>0 "
        "AND s.Anulado='No' AND COALESCE(s.visualiza_ensamble,'No')<>'Si' "
        "AND s.TipoComp IN ('Venta','Venta TPV','Devol - Cliente','ND Anul NC')" +
        scope
    )
    params = _period(filters) + scope_params
    grouped = (
        f"SELECT COALESCE({group_id},0) id_grupo,"
        f"COALESCE(MAX(NULLIF(TRIM({group_name}),'')),'Sin {dimension}') etiqueta,"
        f"SUM(({sign})*({sale})) venta,SUM(({sign})*({cost})) costo,"
        f"SUM({expresion_cantidad(cantidad_modo, selector_habilitado)}) cantidad " + source +
        f" GROUP BY {group_id} HAVING venta<>0 OR costo<>0"
    )
    search = ""
    if filters.busqueda:
        search = " WHERE g.etiqueta LIKE %s"
        params += ["%" + filters.busqueda.replace("\\", "\\\\")
                   .replace("%", "\\%").replace("_", "\\_") + "%"]
    cursor.execute(
        f"SELECT COUNT(*),COALESCE(SUM(g.venta),0),COALESCE(SUM(g.costo),0),"
        "COALESCE(SUM(g.cantidad),0) "
        f"FROM ({grouped}) g{search}", params,
    )
    count, stock_sale, stock_cost, total_quantity = cursor.fetchone() or (0, 0, 0, 0)
    ordering = {
        "cliente": "g.etiqueta ASC,g.id_grupo ASC",
        "importe_asc": "rentabilidad ASC,g.etiqueta ASC",
        "importe_desc": "rentabilidad DESC,g.etiqueta ASC",
    }.get(order, "rentabilidad DESC,g.etiqueta ASC")
    cursor.execute(
        "SELECT g.id_grupo,g.etiqueta,g.cantidad,g.venta,g.costo,"
        f"g.venta-g.costo rentabilidad FROM ({grouped}) g{search} "
        f"ORDER BY {ordering} LIMIT %s OFFSET %s",
        params + [filters.limit, filters.offset],
    )
    rows = [dict(zip(("id_grupo", "etiqueta", "cantidad", "venta", "costo", "rentabilidad"), row))
            for row in cursor.fetchall() or []]
    for row in rows:
        for field in ("cantidad", "venta", "costo", "rentabilidad"):
            row[field] = round_money(row[field])
    subtotal = round_money(Decimal(str(stock_sale or 0)) - Decimal(str(stock_cost or 0)))
    result = build_paginated_response(filters, rows, int(count or 0), subtotal)
    result["subtotal_renglones"] = subtotal
    result["agrupacion"] = dimension
    result["kpi"] = "rentabilidad"
    result["cantidad_modo"] = cantidad_modo
    result["cantidad_selector_disponible"] = selector_habilitado
    result["total_cantidad"] = round_money(total_quantity)
    if not filters.busqueda:
        header_sale = _sales(cursor, filters, gross=gross)["ventas_netas"]
        result["conciliacion"] = conciliar_ventas(
            cursor, filters, gross=gross, venta_stock=stock_sale,
            venta_cabecera=header_sale,
        )
        result["total_monto"] = round_money(Decimal(str(header_sale)) - Decimal(str(stock_cost or 0)))
    return result
