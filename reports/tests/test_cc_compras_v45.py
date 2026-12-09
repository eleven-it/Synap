"""Contrato de alcance de Compras V45."""
from datetime import date

from django.test import SimpleTestCase

from reports.services.executive_dashboard.base import DashboardFilters
from reports.services.executive_dashboard.compras_v45 import _scope
from reports.services.executive_dashboard.compras_v45_detail import _source


class ComprasV45ScopeTests(SimpleTestCase):
    def test_proveedor_separa_documentos_y_cantidad_fisica(self):
        filters = DashboardFilters(
            "best_sox", date(2026, 10, 12), date(2026, 10, 1),
            date(2026, 10, 12), sucursales_filtro=(3,),
        )
        sql, params, _, _ = _source(
            filters, "proveedores", cantidad_modo="peso",
            stock_disponible=True, selector_habilitado=True,
        )
        self.assertIn("COUNT(*) comprobantes", sql)
        self.assertIn("cantidad_fisica", sql)
        self.assertIn("cantidad_promedio_bulto", sql)
        self.assertIn("cp.TipoComprobante='NC' THEN -COALESCE(fis.cantidad_fisica,0)", sql)
        self.assertEqual(params[-1], 3)
        self.assertEqual(len(params), 5)
        sql, _, _, _ = _source(filters, "ordenes", stock_disponible=True)
        self.assertNotIn("cantidad_fisica", sql)

    def test_filtro_de_compras_usa_sucursal_sin_pv(self):
        filters = DashboardFilters(
            "best_sox", date(2026, 10, 12), date(2026, 10, 1),
            date(2026, 10, 12), sucursales_filtro=(3,), puntos_venta=(9,),
        )
        clause, params = _scope("cp", filters)
        self.assertIn("cp.CodSucursal IN (%s)", clause)
        self.assertNotIn("id_pv", clause)
        self.assertEqual(params, [3])
