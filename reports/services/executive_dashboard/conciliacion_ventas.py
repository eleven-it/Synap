"""Conciliación de venta de artículos con el neto oficial de comprobantes.

Los renglones de NC con artículos ya tienen signo negativo en stock. Sólo las
cabeceras sin renglones elegibles se muestran como ajuste separado.
"""
from __future__ import annotations

from decimal import Decimal

from .base import DashboardFilters, round_money


_NC = "'NCA','NCB','NCC','NCE','NCM'"
_ND = "'NDA','NDB','NDC','NDE','NDM'"
_FA = "'FA','FB','FC','FE','FM'"
_STOCK_TYPES = "'Venta','Venta TPV','Devol - Cliente','ND Anul NC'"


def conciliar_ventas(cursor, filters: DashboardFilters, *, gross: bool,
                     venta_stock, venta_cabecera) -> dict:
    """Explica una sola vez la diferencia cabecera − stock bajo el mismo alcance."""
    from .comercial_v45 import _period, _scope

    scope, scope_params = _scope("cc", filters)
    periodo = _period(filters)
    existe_stock = (
        "EXISTS (SELECT 1 FROM stock sx "
        "WHERE sx.CodigoMovimiento=cc.CodigoMovimiento "
        "AND sx.CodigoMovimiento<>0 AND sx.Fecha >= %s AND sx.Fecha < %s "
        "AND sx.Anulado='No' AND COALESCE(sx.visualiza_ensamble,'No')<>'Si' "
        f"AND sx.TipoComp IN ({_STOCK_TYPES}))"
    )
    credito = "COALESCE(cc.ImporteCobro,0)" if gross else "COALESCE(cc.SubtotalDesc,0)"
    debito = "COALESCE(cc.ImporteVenta,0)" if gross else "COALESCE(cc.SubtotalDesc,0)"
    cursor.execute(
        "SELECT "
        f"COALESCE(SUM(CASE WHEN cc.TipoComprobante IN ({_NC}) THEN -({credito}) ELSE 0 END),0), "
        f"COALESCE(SUM(CASE WHEN cc.TipoComprobante IN ({_ND}) THEN {debito} ELSE 0 END),0), "
        f"COALESCE(SUM(CASE WHEN cc.TipoComprobante IN ({_FA}) THEN {debito} ELSE 0 END),0) "
        "FROM cuentacliente cc WHERE cc.Fecha >= %s AND cc.Fecha < %s "
        "AND cc.CodigoMovimiento<>0 AND cc.Anulado='No' "
        f"AND cc.TipoComprobante IN ({_NC},{_ND},{_FA}){scope} "
        f"AND NOT {existe_stock}",
        periodo + scope_params + periodo,
    )
    nc, nd, facturas = (Decimal(str(value or 0)) for value in (cursor.fetchone() or (0, 0, 0)))
    stock = Decimal(str(venta_stock or 0))
    cabecera = Decimal(str(venta_cabecera or 0))
    residual = cabecera - stock - nc - nd - facturas
    return {
        "venta_articulos": round_money(stock),
        "nc_sin_articulos": round_money(nc),
        "nd_sin_articulos": round_money(nd),
        "facturas_sin_articulos": round_money(facturas),
        "descuentos_ajustes_pie": round_money(residual),
        "venta_conciliada": round_money(cabecera),
    }
