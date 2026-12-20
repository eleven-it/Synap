"""Regresión del doble descuento de NC con artículos en rentabilidad V45."""
from datetime import date
from unittest import TestCase
from unittest.mock import patch

from reports.services.executive_dashboard.base import DashboardFilters
from reports.services.executive_dashboard.comercial_v45 import _profit, list_comercial_v45_detail


class CursorPicking:
    def __init__(self):
        self.queries = []

    def execute(self, sql, params):
        self.queries.append((sql, params))

    def fetchone(self):
        if len(self.queries) == 1:
            return (455262208.26, 391460106.34)
        return (-366343.69, 0, 0)


class DetailCursorPicking(CursorPicking):
    description = [(name,) for name in (
        "CodigoMovimiento", "Fecha", "TipoComp", "CodigoArticulo", "NombreArticulo",
        "Cantidad", "venta", "costo", "rentabilidad",
    )]

    def fetchone(self):
        if len(self.queries) == 1:
            return (500, 63802101.92, 455262208.26, 391460106.34, 1250)
        if len(self.queries) == 3:
            return (454819690.74, 400, 366343.69, 0)
        if len(self.queries) == 4:
            return (-366343.69, 0, 0)
        raise AssertionError(len(self.queries))

    def fetchall(self):
        return []


class ConciliacionTableroTest(TestCase):
    def test_picking_nc_con_articulos_no_se_descuenta_dos_veces(self):
        cursor = CursorPicking()
        filters = DashboardFilters(
            base_empresa="administranet", fecha_referencia=date(2026, 12, 8),
            fecha_inicio=date(2026, 12, 1), fecha_fin=date(2026, 12, 8),
            puntos_venta=(1, 2), sucursales_filtro=(1,),
        )
        result = _profit(cursor, filters, gross=False, venta_cabecera=454819690.74)
        self.assertAlmostEqual(result["rentabilidad"], 63359584.4, places=2)
        self.assertAlmostEqual(result["margen_porcentaje"], 63359584.4 / 454819690.74 * 100)
        self.assertAlmostEqual(result["rentabilidad_porcentaje"], 16.18545, places=3)
        conc = result["conciliacion_rentabilidad"]
        self.assertEqual(conc["venta_articulos"], 455262208.26)
        self.assertEqual(conc["nc_sin_articulos"], -366343.69)
        self.assertEqual(conc["descuentos_ajustes_pie"], -76173.83)
        self.assertEqual(conc["venta_conciliada"], 454819690.74)
        stock_sql, stock_params = cursor.queries[0]
        notes_sql, notes_params = cursor.queries[1]
        self.assertIn("s.CodigoMovimiento<>0", stock_sql)
        self.assertIn("origin.id_pv IN (%s,%s)", stock_sql)
        self.assertIn("AND NOT EXISTS", notes_sql)
        self.assertIn("sx.CodigoMovimiento=cc.CodigoMovimiento", notes_sql)
        self.assertIn("cc.id_pv IN (%s,%s)", notes_sql)
        self.assertEqual(notes_params[-2:], ["2026-12-01", "2026-12-09"])

    def test_detalle_distingue_subtotal_de_renglones_y_utilidad_conciliada(self):
        cursor = DetailCursorPicking()
        filters = DashboardFilters(
            base_empresa="administranet", fecha_referencia=date(2026, 12, 8),
            fecha_inicio=date(2026, 12, 1), fecha_fin=date(2026, 12, 8),
        )
        with patch("reports.services.executive_dashboard.cantidad_fisica.cantidad_habilitada", return_value=False):
            result = list_comercial_v45_detail(
                cursor, filters, kpi="rentabilidad", allow_cost=True,
            )
        self.assertEqual(result["subtotal_renglones"], 63802101.92)
        self.assertEqual(result["total_monto"], 63359584.4)
        self.assertEqual(result["total_cantidad"], 1250)
        self.assertEqual(result["conciliacion"]["descuentos_ajustes_pie"], -76173.83)
