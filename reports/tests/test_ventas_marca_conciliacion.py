"""Los grupos de marca suman stock; el pie explica cabeceras sin artículos."""
from datetime import date
from unittest import TestCase
from unittest.mock import patch

from reports.services.executive_dashboard.base import DashboardFilters
from reports.services.executive_dashboard.ventas_marca_conciliacion import (
    list_ventas_marca_conciliada,
)


class SalesCursor:
    def __init__(self):
        self.calls = []
        self.kind = None

    def execute(self, sql, params=None):
        self.calls.append((sql, list(params or [])))
        if "AND NOT EXISTS" in sql:
            self.kind = "without_stock"
        elif "FROM stock st" in sql:
            self.kind = "stock"
        elif "SELECT COALESCE(SUM(" in sql:
            self.kind = "header"
        else:
            raise AssertionError(sql)

    def fetchall(self):
        if self.kind == "stock":
            return [(1, "PUM", 1000, 20), (2, "PUS", 300, 5)]
        raise AssertionError(self.kind)

    def fetchone(self):
        if self.kind == "header":
            return (1080,)
        if self.kind == "without_stock":
            return (-50, 10, 5)
        raise AssertionError(self.kind)


class MarcaConciliacionTest(TestCase):
    def setUp(self):
        self._cantidad_patch = patch("reports.services.executive_dashboard.ventas_marca_conciliacion.cantidad_habilitada", return_value=False)
        self._cantidad_patch.start()
        self.addCleanup(self._cantidad_patch.stop)

    def filters(self):
        return DashboardFilters(
            base_empresa="administranet", fecha_referencia=date(2026, 10, 31),
            fecha_inicio=date(2026, 10, 1), fecha_fin=date(2026, 10, 31),
            sucursales_filtro=(1,), puntos_venta=(2,),
        )

    @patch("reports.services.executive_dashboard.ventas_marca_conciliacion._table_exists", return_value=True)
    def test_marcas_suman_stock_y_el_pie_concilia_cabeceras(self, _tables):
        cursor = SalesCursor()
        result = list_ventas_marca_conciliada(cursor, self.filters())
        rows = {row["etiqueta"]: row for row in result["filas"]}
        self.assertEqual(result["total_importe"], 1080)
        self.assertEqual(sum(row["importe"] for row in result["filas"]), 1080)
        self.assertEqual(result["conciliacion"]["subtotal_marcas"], 1300)
        self.assertEqual(rows["PUM"]["importe"], 1000)
        self.assertEqual(rows["PUS"]["importe"], 300)
        self.assertEqual(rows["NC sin artículos"]["importe"], -50)
        self.assertEqual(rows["ND sin artículos"]["importe"], 10)
        self.assertEqual(rows["Facturas sin artículos"]["importe"], 5)
        self.assertEqual(rows["Descuentos / ajustes al pie"]["importe"], -185)
        self.assertEqual(result["total_cantidad"], 25)
        stock, header, without_stock = cursor.calls
        self.assertIn("origin.id_pv IN (%s)", stock[0])
        self.assertIn("origin.CodSucursal IN (%s)", stock[0])
        self.assertIn("cc.id_pv IN (%s)", header[0])
        self.assertIn("AND NOT EXISTS", without_stock[0])
        self.assertEqual(without_stock[1][-2:], ["2026-10-01", "2026-11-01"])

    @patch("reports.services.executive_dashboard.ventas_marca_conciliacion._table_exists", return_value=False)
    def test_tablas_faltantes_no_devuelven_datos_inventados(self, _tables):
        cursor = SalesCursor()
        result = list_ventas_marca_conciliada(cursor, self.filters())
        self.assertFalse(result["disponible"])
        self.assertEqual(cursor.calls, [])

    @patch("reports.services.executive_dashboard.ventas_marca_conciliacion._table_exists", return_value=True)
    def test_agrupaciones_productos_comparten_conciliacion(self, _tables):
        expected = {
            "articulo": "GROUP BY a.IDArt",
            "rubro": "GROUP BY a.CodigoRubro",
            "subrubro": "GROUP BY a.IDSubRubro",
            "categoria": "GROUP BY r.id_categoria",
            "proveedor": "GROUP BY a.CodigoProveedor",
        }
        for dimension, sql_fragment in expected.items():
            with self.subTest(dimension=dimension):
                cursor = SalesCursor()
                result = list_ventas_marca_conciliada(cursor, self.filters(),
                                                       dimension=dimension)
                self.assertEqual(result["dimension"], dimension)
                self.assertEqual(result["total_importe"], 1080)
                self.assertEqual(result["conciliacion"]["subtotal_articulos"], 1300)
                self.assertIn(sql_fragment, cursor.calls[0][0])

    @patch("reports.services.executive_dashboard.ventas_marca_conciliacion._period_rows")
    @patch("reports.services.executive_dashboard.ventas_marca_conciliacion._table_exists", return_value=True)
    def test_marca_solo_del_periodo_anterior_muestra_actual_cero(self, _tables, period_rows):
        current = {"filas": [{"tipo_fila": "marca", "id_marca": 1,
                              "etiqueta": "PUM", "importe": 100, "cantidad": 2}], "kpi": 100}
        previous = {"filas": [{"tipo_fila": "marca", "id_marca": 2,
                               "etiqueta": "PUS", "importe": 50, "neto": 50,
                               "cantidad": 3}], "kpi": 50}
        period_rows.side_effect = [current, previous]
        result = list_ventas_marca_conciliada(SalesCursor(), self.filters(), compare=True)
        old_brand = next(row for row in result["filas"] if row["id_marca"] == 2)
        self.assertEqual(old_brand["importe"], 0)
        self.assertEqual(old_brand["anterior"], 50)
        self.assertEqual(old_brand["cantidad"], 0)
