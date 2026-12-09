"""Ventas por marca: renglones firmados y conciliación global de cabeceras."""
from __future__ import annotations

from decimal import Decimal

from .base import DashboardFilters, comparison_filters, round_money
from .comercial_v45 import _period, _scope, _stock_scope
from .conciliacion_ventas import conciliar_ventas
from .cantidad_fisica import cantidad_habilitada, expresion_cantidad, validar_modo
from .resumen_v45 import _CREDIT_TYPES, _DEBIT_TYPES, _sales_amount, _table_exists

PRODUCT_GROUPS = {
    "marca": ("a.CodigoMarca", "m.NombreMarca", "LEFT JOIN marca m ON m.CodMarca=a.CodigoMarca ", ("marca",)),
    "articulo": ("a.IDArt", "a.NombreArticulo", "", ()),
    "rubro": ("a.CodigoRubro", "r.NombreRubro", "LEFT JOIN rubro r ON r.CodigoRubro=a.CodigoRubro ", ("rubro",)),
    "subrubro": ("a.IDSubRubro", "sr.NombreSubRubro", "LEFT JOIN subrubro sr ON sr.IDSubRubro=a.IDSubRubro ", ("subrubro",)),
    "categoria": ("r.id_categoria", "rc.nombre_categoria", "LEFT JOIN rubro r ON r.CodigoRubro=a.CodigoRubro LEFT JOIN rubro_categoria rc ON rc.id_categoria=r.id_categoria ", ("rubro", "rubro_categoria")),
    "proveedor": ("a.CodigoProveedor", "p.Nombre", "LEFT JOIN proveedor p ON p.Codigo=a.CodigoProveedor ", ("proveedor",)),
}


def _money(value) -> Decimal:
    return Decimal(str(value or 0))


def _period_rows(cursor, filters: DashboardFilters, gross: bool,
                 dimension: str = "marca", cantidad_modo: str = "unidad",
                 selector_habilitado: bool = False) -> dict:
    period = _period(filters)
    stock_scope, stock_scope_params = _stock_scope(filters)
    group_id, group_name, group_join, _ = PRODUCT_GROUPS[dimension]
    line = (
        "COALESCE(st.PrecioNetoxR,0)+COALESCE(st.PrecioIVAxR,0)+"
        "COALESCE(st.ImpIB,0)+COALESCE(st.impuesto_interno_subtotal,0)"
        if gross else "COALESCE(st.PrecioNetoxR,0)"
    )
    quantity = expresion_cantidad(cantidad_modo, selector_habilitado, stock="st")
    unit_join = "LEFT JOIN unidmed um ON um.id_unimed=a.id_unimed " if selector_habilitado else ""
    cursor.execute(
        f"SELECT COALESCE({group_id},0),COALESCE(MAX({group_name}),''),"
        f"COALESCE(SUM(CASE WHEN st.TipoComp='Devol - Cliente' THEN -({line}) "
        f"ELSE ({line}) END),0),COALESCE(SUM({quantity}),0) "
        "FROM stock st LEFT JOIN articulo a ON a.IDArt=st.IDArt " + unit_join +
        group_join +
        "WHERE st.Fecha >= %s AND st.Fecha < %s AND st.CodigoMovimiento<>0 "
        "AND st.Anulado='No' AND COALESCE(st.visualiza_ensamble,'No')<>'Si' "
        "AND st.TipoComp IN ('Venta','Venta TPV','Devol - Cliente','ND Anul NC')"
        + stock_scope.replace("s.CodigoMovimiento", "st.CodigoMovimiento")
        + f" GROUP BY {group_id}",
        period + stock_scope_params,
    )
    brands = []
    subtotal_raw = Decimal(0)
    for brand, name, net, quantity in cursor.fetchall() or []:
        brand = int(brand or 0)
        if not net and not quantity:
            continue
        subtotal_raw += _money(net)
        brands.append({
            "etiqueta": name or (f"Sin {dimension}" if not brand else f"{dimension.title()} {brand}"),
            "id_marca": brand if dimension == "marca" else None,
            "id_grupo": brand, "neto": round_money(net), "nc": 0, "nd": 0,
            "importe": round_money(net), "cantidad": float(quantity or 0),
            "tipo_fila": dimension,
        })
    brands.sort(key=lambda row: (-row["importe"], row["etiqueta"], row["id_grupo"]))
    group_count = len(brands)
    subtotal = _money(round_money(subtotal_raw))
    visible_subtotal = sum((_money(row["importe"]) for row in brands), Decimal(0))
    group_rounding = round_money(subtotal - visible_subtotal)

    cc_scope, cc_scope_params = _scope("cc", filters)
    cursor.execute(
        f"SELECT COALESCE(SUM({_sales_amount(gross)}),0) "
        "FROM cuentacliente cc WHERE cc.Fecha >= %s AND cc.Fecha < %s "
        "AND cc.CodigoMovimiento<>0 AND cc.Anulado='No' "
        f"AND cc.TipoComprobante IN ({_CREDIT_TYPES},{_DEBIT_TYPES}){cc_scope}",
        period + cc_scope_params,
    )
    kpi = _money((cursor.fetchone() or (0,))[0])
    conciliacion = conciliar_ventas(
        cursor, filters, gross=gross, venta_stock=subtotal, venta_cabecera=kpi,
    )
    adjustments = (
        ("Redondeo de grupos", group_rounding),
        ("NC sin artículos", conciliacion["nc_sin_articulos"]),
        ("ND sin artículos", conciliacion["nd_sin_articulos"]),
        ("Facturas sin artículos", conciliacion["facturas_sin_articulos"]),
        ("Descuentos / ajustes al pie", conciliacion["descuentos_ajustes_pie"]),
    )
    for label, amount in adjustments:
        brands.append({"etiqueta": label, "importe": amount,
                       "cantidad": 0, "tipo_fila": "conciliacion"})
    return {
        "filas": brands, "kpi": round_money(kpi),
        "subtotal_marcas": round_money(subtotal),
        "subtotal_articulos": round_money(subtotal),
        "cantidad_marcas": group_count,
        "redondeo_grupos": group_rounding,
        **conciliacion,
    }


def list_ventas_marca_conciliada(cursor, filters: DashboardFilters, *, gross=False,
                                  compare=False, dimension="marca",
                                  cantidad_modo="unidad") -> dict:
    if dimension not in PRODUCT_GROUPS:
        raise ValueError("Agrupación de productos inválida")
    required = ("stock", "cuentacliente", "articulo") + PRODUCT_GROUPS[dimension][3]
    missing = [name for name in required if not _table_exists(cursor, name)]
    if missing:
        return {"disponible": False, "motivo": "tablas_faltantes",
                "tablas_faltantes": missing, "filas": []}
    selector_habilitado = cantidad_habilitada(cursor)
    validar_modo(cantidad_modo, selector_habilitado)
    current = _period_rows(cursor, filters, gross, dimension, cantidad_modo, selector_habilitado)
    prior_filters = comparison_filters(filters) if compare else None
    previous = _period_rows(cursor, prior_filters, gross, dimension, cantidad_modo, selector_habilitado) if prior_filters else None

    def key(row):
        return (row["tipo_fila"], row.get("id_grupo", row.get("id_marca", row["etiqueta"])))

    previous_by_key = {key(row): row for row in previous["filas"]} if previous else {}
    rows = []
    current_keys = {key(row) for row in current["filas"]}
    for row in current["filas"] + ([r for r in previous["filas"] if key(r) not in current_keys]
                                    if previous else []):
        is_current = key(row) in current_keys
        actual = row["importe"] if is_current else 0
        prev = previous_by_key.get(key(row), {}).get("importe", 0)
        visible = row if is_current else {**row, "neto": 0, "nc": 0, "nd": 0,
                                          "cantidad": 0}
        rows.append({**visible, "importe": actual, "anterior": prev,
                     "variacion": round_money(actual - prev),
                     "variacion_pct": round((actual - prev) / abs(prev) * 100, 2) if prev else None})
    total = round_money(sum((_money(row["importe"]) for row in rows), Decimal(0)))
    if abs(total - current["kpi"]) > 0.01:
        raise ValueError("La conciliación por productos no coincide con el KPI de ventas netas")
    return {
        "indicador": "ventas", "dimension": dimension, "filas": rows,
        "total_importe": current["kpi"],
        "total_anterior": previous["kpi"] if previous else 0,
        "total_cantidad": sum(row.get("cantidad", 0) for row in current["filas"]
                              if row.get("tipo_fila") == dimension),
        "periodo": {"inicio": filters.fecha_inicio_str, "fin": filters.fecha_fin_str},
        "comparacion": ({"inicio": prior_filters.fecha_inicio_str,
                         "fin": prior_filters.fecha_fin_str} if prior_filters else None),
        "conciliacion": {name: value for name, value in current.items() if name != "filas"},
        "nota": "Grupos de artículos. El pie concilia documentos sin artículos y descuentos con Ventas netas.",
        "cantidad_modo": cantidad_modo,
        "cantidad_selector_disponible": selector_habilitado,
        "truncado": False,
    }
