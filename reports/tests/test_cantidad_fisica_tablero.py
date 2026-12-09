"""Cantidad física separada del conteo documental en las aperturas de ventas."""
from datetime import date
from unittest import TestCase
from unittest.mock import patch

from reports.services.executive_dashboard.base import DashboardFilters
from reports.services.executive_dashboard.cantidad_fisica import expresion_cantidad, validar_modo
from reports.services.executive_dashboard.resumen_v45_detail import _ranking_source


class CantidadFisicaTableroTest(TestCase):
    def setUp(self):
        self.filters = DashboardFilters(
            "administranet", date(2026, 12, 9),
            date(2026, 12, 1), date(2026, 12, 8),
            puntos_venta=(1,), sucursales_filtro=(2,),
        )

    def test_conversion_y_devolucion_no_alteran_importes(self):
        unidades = expresion_cantidad("unidad", True, absoluta=False)
        peso = expresion_cantidad("peso", True, absoluta=False)
        self.assertIn("s.unidad_art_peso", unidades)
        self.assertIn("a.cantidad_promedio_bulto", peso)
        self.assertIn("s.TipoComp='Devol - Cliente'", unidades)
        self.assertIn("s.TipoComp='Devol - Cliente'", peso)
        self.assertIn("LIKE 'KG%'", peso % ())
        with self.assertRaises(ValueError):
            validar_modo("peso", False)

    def test_rankings_vendedor_y_cliente_separan_documentos_y_cantidad(self):
        for dimension in ("vendedor", "entidad"):
            with self.subTest(dimension=dimension):
                sql, params, tables, _ = _ranking_source(
                    None, self.filters, "ventas", False, dimension,
                    cantidad_modo="peso", selector_habilitado=True,
                )
                self.assertIn("1 cantidad", sql)
                self.assertIn("cantidad_fisica", sql)
                self.assertIn("GROUP BY s.CodigoMovimiento", sql)
                self.assertIn("a.cantidad_promedio_bulto", sql)
                self.assertIn("cc.id_pv IN (%s)", sql)
                self.assertIn("cc.CodSucursal IN (%s)", sql)
                self.assertEqual(params, ["2026-12-01", "2026-12-09",
                                          "2026-12-01", "2026-12-09", 1, 2])
                self.assertIn("stock", tables)

    def test_cantidad_por_defecto_usa_unidades_sin_esquema_peso(self):
        sql, _, _, _ = _ranking_source(None, self.filters, "ventas", False, "entidad")
        self.assertIn("ABS(COALESCE(s.Cantidad,0))", sql)
        self.assertNotIn("unidmed", sql)
