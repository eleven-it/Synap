from datetime import date
from unittest import TestCase
from unittest.mock import patch

from reports.services.executive_dashboard.base import DashboardFilters
from reports.services.executive_dashboard.rentabilidad_agrupada import list_rentabilidad_agrupada


class Cursor:
    def __init__(self):
        self.calls = []

    def execute(self, sql, params):
        self.calls.append((sql, params))

    def fetchone(self):
        return (2, 455262208.26, 391460106.34, 6)

    def fetchall(self):
        return [(1, "PUM", 5, 100, 80, 20), (2, "Sin marca", 1, 20, 20, 0)]


class RentabilidadAgrupadaTest(TestCase):
    @patch("reports.services.executive_dashboard.rentabilidad_agrupada._table_exists", return_value=True)
    @patch("reports.services.executive_dashboard.rentabilidad_agrupada._sales",
           return_value={"ventas_netas": 454819690.74})
    @patch("reports.services.executive_dashboard.rentabilidad_agrupada.conciliar_ventas",
           return_value={"venta_articulos": 455262208.26})
    @patch("reports.services.executive_dashboard.rentabilidad_agrupada.cantidad_habilitada", return_value=False)
    def test_agrupacion_y_total_conciliado(self, _cantidad, conciliacion, _sales, _table):
        cursor = Cursor()
        filters = DashboardFilters(
            base_empresa="administranet", fecha_referencia=date(2026, 12, 8),
            fecha_inicio=date(2026, 12, 1), fecha_fin=date(2026, 12, 8),
            puntos_venta=(2,), limit=25,
        )
        result = list_rentabilidad_agrupada(cursor, filters, dimension="marca")
        self.assertEqual(result["total_registros"], 2)
        self.assertAlmostEqual(result["subtotal_renglones"], 63802101.92)
        self.assertAlmostEqual(result["total_monto"], 63359584.40)
        self.assertEqual(result["filas"][1]["rentabilidad"], 0)
        self.assertEqual(result["total_cantidad"], 6)
        self.assertIn("GROUP BY a.CodigoMarca", cursor.calls[0][0])
        self.assertIn("origin.id_pv IN (%s)", cursor.calls[0][0])
        self.assertNotIn("LIMIT %s", cursor.calls[0][0])
        self.assertEqual(cursor.calls[1][1][-2:], [25, 0])
        conciliacion.assert_called_once()
