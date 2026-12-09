"""Aperturas documentales de Compras V45, con la misma base que sus KPI."""
from __future__ import annotations

from .base import DashboardFilters, build_paginated_response, round_money
from .compras_v45 import _dates, _has, _scope
from .cantidad_fisica import cantidad_habilitada, expresion_cantidad, validar_modo


COMPRAS_V45_VIEWS = frozenset({
    "comprobantes", "proveedores", "ordenes", "ordenes_abiertas", "remitos",
})


def _source(filters: DashboardFilters, view: str, *, cantidad_modo: str = "unidad",
            stock_disponible: bool = False, selector_habilitado: bool = False
            ) -> tuple[str, list, tuple[str, ...], str]:
    scope, scope_params = _scope("cp", filters)
    period = view != "ordenes_abiertas"
    dates = _dates(filters) if period else []
    where_date = "cp.Fecha >= %s AND cp.Fecha < %s AND " if period else ""
    kinds = {
        "comprobantes": "'FA','FB','FC','FE','FM','NC','ND'",
        "proveedores": "'FA','FB','FC','FE','FM','NC','ND'",
        "ordenes": "'OC'",
        "ordenes_abiertas": "'OC'",
        "remitos": "'REM'",
    }[view]
    state = (
        " AND UPPER(COALESCE(cp.Estado,'')) IN ('PENDIENTE','PARCIAL','EN REMITO')"
        if view == "ordenes_abiertas" else ""
    )
    physical_view = view in {"comprobantes", "proveedores"}
    physical_join = ""
    physical_params = []
    if physical_view and stock_disponible:
        quantity = expresion_cantidad(cantidad_modo, selector_habilitado)
        unit_join = ("LEFT JOIN articulo a ON a.IDArt=s.IDArt "
                     "LEFT JOIN unidmed um ON um.id_unimed=a.id_unimed "
                     if selector_habilitado else "")
        physical_join = (
            "LEFT JOIN (SELECT s.CodigoMovimiento,SUM(" + quantity + ") cantidad_fisica "
            "FROM stock s " + unit_join +
            "WHERE s.Fecha >= %s AND s.Fecha < %s AND s.CodigoMovimiento<>0 "
            "AND s.Anulado='No' AND COALESCE(s.visualiza_ensamble,'No')<>'Si' "
            "AND s.TipoComp IN ('Compra','Devol - Proveedor','ND Anul NC','Anul NC Devol') "
            "GROUP BY s.CodigoMovimiento) fis ON fis.CodigoMovimiento=cp.CodigoMovimiento "
        )
        physical_params = _dates(filters)
    physical = ("CASE WHEN cp.TipoComprobante='NC' THEN -COALESCE(fis.cantidad_fisica,0) "
                "ELSE COALESCE(fis.cantidad_fisica,0) END" if physical_join else "0")
    base = (
        " FROM cuentaproveedor cp LEFT JOIN proveedor p ON p.Codigo=cp.Codigo "
        + physical_join +
        f"WHERE {where_date}cp.CodigoMovimiento<>0 AND cp.Anulado='No' "
        f"AND cp.TipoComprobante IN ({kinds}){state}{scope}"
    )
    net = (
        "CASE WHEN cp.TipoComprobante='NC' THEN -COALESCE(cp.SubtotalDesc,0) "
        "ELSE COALESCE(cp.SubtotalDesc,0) END"
    )
    if view == "proveedores":
        query = (
            "SELECT cp.Codigo codigo_proveedor,COALESCE(p.Nombre,'') proveedor,"
            f"COUNT(*) comprobantes,COALESCE(SUM({net}),0) importe_neto,"
            f"COALESCE(SUM({physical}),0) cantidad_fisica"
            + base + " GROUP BY cp.Codigo,p.Nombre"
        )
        search = ("q.proveedor", "q.codigo_proveedor")
        order = "ABS(q.importe_neto) DESC,q.proveedor"
    else:
        query = (
            "SELECT DATE_FORMAT(cp.Fecha,'%%Y-%%m-%%d') fecha,"
            "cp.CodigoMovimiento movimiento,cp.TipoComprobante tipo,"
            "COALESCE(cp.NroComprobante,'') comprobante,"
            "cp.Codigo codigo_proveedor,COALESCE(p.Nombre,'') proveedor,"
            "cp.CodSucursal sucursal,COALESCE(cp.Estado,'') estado,"
            "DATE_FORMAT(cp.fecha_entrega_oc,'%%Y-%%m-%%d') entrega_oc,"
            f"{net} importe_neto"
            + (f",{physical} cantidad_fisica" if view == "comprobantes" else "")
            + base
        )
        search = ("q.comprobante", "q.proveedor", "q.movimiento", "q.estado")
        order = "q.fecha DESC,q.movimiento DESC"
    return query, physical_params + dates + scope_params, search, order


def list_compras_v45_detail(cursor, filters: DashboardFilters, *, view: str,
                            cantidad_modo: str = "unidad") -> dict:
    if view not in COMPRAS_V45_VIEWS:
        raise ValueError("Vista de compras inválida")
    if not _has(cursor, "cuentaproveedor") or not _has(cursor, "proveedor"):
        payload = build_paginated_response(filters, [], 0)
        payload["vista"] = view
        payload["disponible"] = False
        return payload
    physical_view = view in {"comprobantes", "proveedores"}
    stock_disponible = physical_view and _has(cursor, "stock")
    selector_habilitado = cantidad_habilitada(cursor) if stock_disponible else False
    validar_modo(cantidad_modo, selector_habilitado if physical_view else False)
    source, params, columns, order = _source(
        filters, view, cantidad_modo=cantidad_modo,
        stock_disponible=stock_disponible, selector_habilitado=selector_habilitado,
    )
    search = ""
    if filters.busqueda:
        search = " WHERE (" + " OR ".join(
            f"CAST({column} AS CHAR) LIKE %s" for column in columns
        ) + ")"
        params += [f"%{filters.busqueda}%"] * len(columns)
    cursor.execute(
        f"SELECT COUNT(*),COALESCE(SUM(q.importe_neto),0)"
        + (",COALESCE(SUM(q.cantidad_fisica),0)" if physical_view else "")
        + (",COALESCE(SUM(q.comprobantes),0)" if view == "proveedores" else "")
        + f" FROM ({source}) q{search}",
        params,
    )
    aggregate = cursor.fetchone() or ((0, 0, 0) if physical_view else (0, 0))
    count, amount = aggregate[:2]
    cursor.execute(
        f"SELECT * FROM ({source}) q{search} ORDER BY {order} LIMIT %s OFFSET %s",
        params + [filters.limit, filters.offset],
    )
    columns = [field[0] for field in cursor.description]
    rows = [dict(zip(columns, row)) for row in cursor.fetchall() or []]
    payload = build_paginated_response(filters, rows, int(count or 0), round_money(amount))
    payload["vista"] = view
    if physical_view:
        payload["total_comprobantes"] = int(aggregate[3] or 0) if view == "proveedores" else int(count or 0)
        payload["total_cantidad"] = round_money(aggregate[2])
        payload["cantidad_modo"] = cantidad_modo
        payload["cantidad_selector_disponible"] = selector_habilitado
        payload["cantidad_fisica_disponible"] = stock_disponible
    payload.setdefault("meta", {})["alcance"] = (
        "Todas las OC abiertas" if view == "ordenes_abiertas" else "Período seleccionado"
    )
    return payload
