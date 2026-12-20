from datetime import date
from unittest import TestCase
from unittest.mock import patch

from reports.services.executive_dashboard.base import DashboardFilters
from reports.services.executive_dashboard.ventas_extendidas_v45 import list_ventas_extendidas


class Cursor:
    def __init__(self):
        self.calls = []
        self.description = [(key,) for key in (
            "id_stock", "fecha", "articulo", "rubro", "cliente", "categoria_iva",
            "cantidad", "vendedor", "precio_venta", "precio_costo", "descuento_pct",
            "provincia", "proveedor", "utilidad", "codigo_movimiento",
        )]

    def execute(self, sql, params):
        self.calls.append((sql, params))

    def fetchone(self):
        return (10, 120, 24)

    def fetchall(self):
        return [(1, "2026-12-08", "Artículo", "Rubro", "Cliente", "RI", -2,
                 "Vendedor", -100, -60, 0, "Tucumán", "Proveedor", -40, 123)]


class VentasExtendidasTest(TestCase):
    @patch("reports.services.executive_dashboard.ventas_extendidas_v45._table_exists", return_value=True)
    @patch("reports.services.executive_dashboard.ventas_extendidas_v45._cantidad_habilitada", return_value=False)
    def test_busqueda_y_totales_antes_de_paginar(self, _cantidad, _table):
        cursor = Cursor()
        filters = DashboardFilters(
            base_empresa="administranet", fecha_referencia=date(2026, 12, 8),
            fecha_inicio=date(2026, 12, 1), fecha_fin=date(2026, 12, 8),
            busqueda="Puma", puntos_venta=(2,), sucursales_filtro=(1,),
            limit=25, offset=25,
        )
        result = list_ventas_extendidas(cursor, filters, order="importe_desc")
        self.assertEqual(result["total_registros"], 10)
        self.assertEqual(result["total_monto"], 120)
        self.assertEqual(result["total_cantidad"], 24)
        self.assertEqual(result["filas"][0]["cantidad"], -2)
        count_sql, count_params = cursor.calls[0]
        page_sql, page_params = cursor.calls[1]
        self.assertIn("COUNT(*)", count_sql)
        self.assertNotIn("LIMIT %s", count_sql)
        self.assertIn("origin.id_pv IN (%s)", count_sql)
        self.assertIn("origin.CodSucursal IN (%s)", count_sql)
        self.assertIn("a.NombreArticulo", count_sql)
        self.assertIn("ORDER BY utilidad DESC", page_sql)
        self.assertEqual(page_params[-2:], [25, 25])
        self.assertEqual(count_params[-6:], ["%Puma%"] * 6)

    @patch("reports.services.executive_dashboard.ventas_extendidas_v45._table_exists", return_value=True)
    @patch("reports.services.executive_dashboard.ventas_extendidas_v45._cantidad_habilitada", return_value=True)
    def test_modo_peso_solo_cambia_cantidad_fisica(self, _cantidad, _table):
        cursor = Cursor()
        filters = DashboardFilters(
            base_empresa="administranet", fecha_referencia=date(2026, 12, 8),
            fecha_inicio=date(2026, 12, 1), fecha_fin=date(2026, 12, 8),
        )
        result = list_ventas_extendidas(cursor, filters, cantidad_modo="peso")
        self.assertTrue(result["cantidad_selector_disponible"])
        self.assertEqual(result["cantidad_modo"], "peso")
        page_sql = cursor.calls[1][0]
        self.assertIn("a.cantidad_promedio_bulto", page_sql)
        self.assertIn("LEFT JOIN unidmed um", page_sql)
        self.assertIn("s.PrecioNetoxR", page_sql)
        self.assertIn("LIKE 'KG%'", page_sql % tuple(cursor.calls[1][1]))
