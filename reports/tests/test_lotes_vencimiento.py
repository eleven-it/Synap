from datetime import date
from unittest import TestCase
from unittest.mock import patch

from reports.services.executive_dashboard.base import DashboardFilters
from reports.services.executive_dashboard.lotes_vencimiento import list_lotes_vencimiento


class Cursor:
    def __init__(self):
        self.calls = []
        self.description = [(key,) for key in (
            "id_lote", "deposito_id", "vencimiento", "dias_al_vencimiento",
            "articulo", "lote", "deposito", "proveedor_origen", "compra_ingreso",
            "fecha_ingreso", "stock_lote",
        )]

    def execute(self, sql, params):
        self.calls.append((sql, params))

    def fetchone(self):
        return (501, 1234)

    def fetchall(self):
        return [(1, 4, "2026-12-08", -1, "Art", "L1", "Dep", "Proveedor",
                 "FA 12", "2026-11-01", 5)]


class LotesVencimientoTest(TestCase):
    @patch("reports.services.executive_dashboard.lotes_vencimiento._table_exists", return_value=True)
    def test_saldo_al_corte_y_paginacion_completa(self, _table):
        cursor = Cursor()
        filters = DashboardFilters(
            base_empresa="administranet", fecha_referencia=date(2026, 12, 9),
            fecha_inicio=date(2026, 12, 1), fecha_fin=date(2026, 12, 9),
            depositos_filtro=(4,), limit=100, offset=100,
        )
        result = list_lotes_vencimiento(cursor, filters)
        self.assertEqual(result["total_registros"], 501)
        self.assertEqual(result["total_monto"], 1234)
        self.assertEqual(result["filas"][0]["estado"], "Vencido hace 1 día")
        count_sql, count_params = cursor.calls[0]
        page_sql, page_params = cursor.calls[1]
        self.assertIn("HAVING saldo>0", count_sql)
        self.assertIn("lote l STRAIGHT_JOIN stock s", count_sql)
        self.assertIn("s.CodDeposito IN (%s)", count_sql)
        self.assertEqual(count_params, ["2027-03-10", "2026-12-10", 4])
        self.assertIn("ORDER BY q.fecha_vto_lote", page_sql)
        self.assertEqual(page_params[-2:], [100, 100])
