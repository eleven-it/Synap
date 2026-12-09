"""Ventas extendidas del tablero: una fila por stock.id_stock (RPT histórico)."""
from __future__ import annotations

from dataclasses import replace
from tempfile import SpooledTemporaryFile

from .base import DashboardFilters, build_paginated_response, round_money
from .comercial_v45 import _period, _stock_scope
from .resumen_v45 import _table_exists


def _cantidad_habilitada(cursor) -> bool:
    if any(not _table_exists(cursor, table) for table in
           ("configuracion", "unidmed", "articulo", "stock")):
        return False
    cursor.execute(
        "SELECT COUNT(*) FROM information_schema.columns "
        "WHERE table_schema=DATABASE() AND "
        "((table_name='stock' AND column_name='unidad_art_peso') OR "
        "(table_name='articulo' AND column_name IN "
        "('cantidad_promedio_bulto','id_unimed')) OR "
        "(table_name='unidmed' AND column_name IN "
        "('id_unimed','descrip_corta','nombre_unimed')) OR "
        "(table_name='configuracion' AND column_name='usa_multiplica_bulto_promedio'))"
    )
    if int((cursor.fetchone() or (0,))[0] or 0) != 7:
        return False
    cursor.execute(
        "SELECT COALESCE(MAX(CASE WHEN "
        "UPPER(TRIM(COALESCE(usa_multiplica_bulto_promedio,'No')))='SI' "
        "THEN 1 ELSE 0 END),0) FROM configuracion"
    )
    return int((cursor.fetchone() or (0,))[0] or 0) > 0


def list_ventas_extendidas(cursor, filters: DashboardFilters, *, order: str = "fecha_desc",
                           cantidad_modo: str = "unidad", include_totals: bool = True) -> dict:
    required = ("stock", "cuentacliente", "cliente", "articulo", "rubro",
                "contribuyentes", "provincia", "proveedor", "viajantes")
    missing = [table for table in required if not _table_exists(cursor, table)]
    if missing:
        return {"disponible": False, "motivo": "tablas_faltantes",
                "tablas_faltantes": missing, "filas": []}
    if cantidad_modo not in {"unidad", "peso"}:
        raise ValueError("Modo de cantidad inválido")
    selector_habilitado = _cantidad_habilitada(cursor)
    if cantidad_modo == "peso" and not selector_habilitado:
        raise ValueError("La vista Unidad/Peso no está habilitada para esta empresa")

    scope, scope_params = _stock_scope(filters)
    sign = "CASE WHEN s.TipoComp='Devol - Cliente' THEN -1 ELSE 1 END"
    sale = "COALESCE(s.PrecioNetoxR,0)"
    cost = "COALESCE(s.PrecioCostoxU,0)*COALESCE(s.Cantidad,0)"
    profit = (
        "CASE WHEN s.Comprobante IN ('NCA','NCB','NCC','NCE','NCM') "
        f"THEN -({sign})*(({sale})-({cost})) "
        f"ELSE ({sign})*(({sale})-({cost})) END"
    )
    client = (
        "COALESCE(NULLIF(TRIM(c.nombre_cliente),''),"
        "NULLIF(TRIM(cc.tpv_nombre_ocasional),''),'Sin cliente')"
    )
    seller = "COALESCE(NULLIF(s.CodViajante,0),NULLIF(cc.CodViajante,0),c.CodViajante)"
    if selector_habilitado:
        unit = ("UPPER(COALESCE(NULLIF(TRIM(um.descrip_corta),''),"
                "NULLIF(TRIM(um.nombre_unimed),''),'Unidad'))")
        weighted = f"({unit} LIKE 'KG%%' OR {unit} LIKE '%%KILO%%' OR {unit} LIKE '%%PESO%%')"
        quantity = (
            f"CASE WHEN {weighted} THEN ABS(COALESCE(s.Cantidad,0)) "
            "ELSE ABS(COALESCE(s.Cantidad,0))*GREATEST(COALESCE(a.cantidad_promedio_bulto,0),0) END"
            if cantidad_modo == "peso" else
            f"CASE WHEN {weighted} THEN ABS(COALESCE(s.unidad_art_peso,0)) "
            "ELSE ABS(COALESCE(s.Cantidad,0)) END"
        )
    else:
        quantity = "ABS(COALESCE(s.Cantidad,0))"
    where = (
        "s.CodigoMovimiento<>0 AND s.Fecha >= %s AND s.Fecha < %s "
        "AND UPPER(COALESCE(s.Anulado,'No'))<>'SI' "
        "AND UPPER(COALESCE(s.visualiza_ensamble,'No'))<>'SI' "
        "AND s.TipoComp IN ('Venta','Venta TPV','ND Anul NC','Devol - Cliente')"
        + scope
    )
    params = _period(filters) + scope_params
    if filters.busqueda:
        pattern = "%" + filters.busqueda.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        where += (
            " AND (COALESCE(a.NombreArticulo,'') LIKE %s OR COALESCE(s.CodigoArticulo,'') LIKE %s "
            "OR COALESCE(c.nombre_cliente,'') LIKE %s OR COALESCE(pr.Nombre,'') LIKE %s "
            "OR COALESCE(v.Nombre,'') LIKE %s OR COALESCE(s.Comprobante,'') LIKE %s)"
        )
        params += [pattern] * 6
    source = (
        "FROM stock s LEFT JOIN cuentacliente cc ON cc.id_cuentacliente=("
        "SELECT MAX(cc0.id_cuentacliente) FROM cuentacliente cc0 "
        "WHERE cc0.CodigoMovimiento=s.CodigoMovimiento AND cc0.Anulado='No') "
        "LEFT JOIN cliente c ON c.Codigo=cc.Codigo "
        "LEFT JOIN contribuyentes ci ON ci.IDIva=c.IDIva "
        "LEFT JOIN articulo a ON a.IDArt=s.IDArt "
        + ("LEFT JOIN unidmed um ON um.id_unimed=a.id_unimed " if selector_habilitado else "") +
        "LEFT JOIN rubro r ON r.CodigoRubro=a.CodigoRubro "
        "LEFT JOIN provincia p ON p.CodProvincia=c.CodProvincia "
        "LEFT JOIN proveedor pr ON pr.Codigo=a.CodigoProveedor "
        f"LEFT JOIN viajantes v ON v.CodViajante={seller} WHERE {where}"
    )
    if include_totals:
        cursor.execute(f"SELECT COUNT(*),COALESCE(SUM({profit}),0) {source}", params)
        total_count, total_profit = cursor.fetchone() or (0, 0)
    else:
        total_count, total_profit = 0, 0
    ordering = {
        "fecha_desc": "s.Fecha DESC,s.id_stock DESC",
        "fecha_asc": "s.Fecha ASC,s.id_stock ASC",
        "cliente": "cliente ASC,s.id_stock DESC",
        "importe_desc": "utilidad DESC,s.id_stock DESC",
        "importe_asc": "utilidad ASC,s.id_stock DESC",
    }.get(order, "s.Fecha DESC,s.id_stock DESC")
    cursor.execute(
        "SELECT s.id_stock,DATE_FORMAT(s.Fecha,'%%Y-%%m-%%d') fecha,"
        "COALESCE(NULLIF(TRIM(a.NombreArticulo),''),NULLIF(TRIM(s.Descripcion),''),'Sin artículo') articulo,"
        "COALESCE(NULLIF(TRIM(r.NombreRubro),''),'-') rubro,"
        f"{client} cliente,COALESCE(NULLIF(TRIM(ci.Abreviado),''),'-') categoria_iva,"
        f"({sign})*({quantity}) cantidad,"
        "COALESCE(NULLIF(TRIM(v.Nombre),''),'Sin vendedor') vendedor,"
        f"({sign})*({sale}) precio_venta,({sign})*({cost}) precio_costo,"
        "COALESCE(s.PorDesc,0) descuento_pct,"
        "COALESCE(NULLIF(TRIM(p.Provincia),''),'-') provincia,"
        "COALESCE(NULLIF(TRIM(pr.Nombre),''),'-') proveedor,"
        f"{profit} utilidad,s.CodigoMovimiento codigo_movimiento "
        f"{source} ORDER BY {ordering} LIMIT %s OFFSET %s",
        params + [filters.limit, filters.offset],
    )
    columns = [field[0] for field in cursor.description]
    rows = [dict(zip(columns, row)) for row in cursor.fetchall() or []]
    for row in rows:
        for field in ("cantidad", "precio_venta", "precio_costo", "descuento_pct", "utilidad"):
            row[field] = round_money(row[field])
    result = build_paginated_response(
        filters, rows, int(total_count or 0), total_profit,
        notas_semanticas=[
            "Una fila por renglón de stock. Venta, costo y cantidad de devoluciones tienen signo negativo.",
            "Utilidad reproduce la fórmula histórica de Ventas extendidas; puede diferir del KPI global conciliado.",
        ],
    )
    result["kpi"] = "ventas_extendidas"
    result["orden"] = order
    result["cantidad_modo"] = cantidad_modo
    result["cantidad_selector_disponible"] = selector_habilitado
    return result


def export_ventas_extendidas_xlsx(cursor, filters: DashboardFilters, *,
                                  order: str = "fecha_desc", cantidad_modo: str = "unidad"):
    """Exporta todo el conjunto filtrado, sin depender de la página visible."""
    from openpyxl import Workbook

    columns = (
        ("fecha", "Fecha"), ("articulo", "Artículo"), ("rubro", "Rubro"),
        ("cliente", "Cliente"), ("categoria_iva", "Cat. IVA"),
        ("cantidad", "Kg" if cantidad_modo == "peso" else "Unidades"),
        ("vendedor", "Vendedor"), ("precio_venta", "Precio venta"),
        ("precio_costo", "Precio costo"), ("descuento_pct", "% Desc"),
        ("provincia", "Provincia"), ("proveedor", "Proveedor"),
        ("utilidad", "Utilidad"),
    )
    page_filters = replace(filters, limit=500, offset=0)
    first = list_ventas_extendidas(cursor, page_filters, order=order, cantidad_modo=cantidad_modo)
    if first.get("disponible") is False:
        raise ValueError("Ventas extendidas no está disponible en esta empresa")
    workbook = Workbook(write_only=True)
    sheet = workbook.create_sheet("Ventas extendidas")
    sheet.append([label for _, label in columns])
    count = int(first["total_registros"])
    for offset in range(0, count, 500):
        page = first if offset == 0 else list_ventas_extendidas(
            cursor, replace(page_filters, offset=offset), order=order,
            cantidad_modo=cantidad_modo, include_totals=False,
        )
        for row in page["filas"]:
            cells = []
            for key, _ in columns:
                value = row.get(key)
                if isinstance(value, str) and value.startswith(("=", "+", "-", "@")):
                    value = "'" + value
                cells.append(value)
            sheet.append(cells)
    output = SpooledTemporaryFile(max_size=8 * 1024 * 1024)
    workbook.save(output)
    output.seek(0)
    return output
