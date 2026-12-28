"""Contratos de búsqueda por código y ajuste por saldo contado."""

from contextlib import contextmanager
from decimal import Decimal
from unittest.mock import patch

from django.test import SimpleTestCase

from core.services import administranet_stock as svc


class CursorBusqueda:
    def __init__(self):
        self.consultas = []
        self.sql = ""

    def execute(self, sql, params=None):
        self.sql = sql
        self.consultas.append((sql, params))

    def fetchall(self):
        if "SHOW COLUMNS" in self.sql:
            return [{"Field": nombre} for nombre in (
                "IDArt", "id_manual", "NroCodBarraF", "CodArtProv", "lote", "serie"
            )]
        return [{
            "IDArt": 42, "CodigoArticulo": "SYS-42", "Descripcion": "Artículo",
            "id_manual": "MAN-42", "lote_articulo": "No", "serie_articulo": "No",
        }]

    def fetchone(self):
        return {
            "IDArt": 42, "CodigoArticulo": "SYS-42", "Descripcion": "Artículo",
            "id_manual": "MAN-42", "lote_articulo": "No", "serie_articulo": "No",
        }


class BusquedaStockTests(SimpleTestCase):
    def test_busqueda_predictiva_incluye_codigos_y_ean(self):
        cursor = CursorBusqueda()

        @contextmanager
        def conexion(*_args, **_kwargs):
            yield cursor

        with patch.object(svc, "mysql_cursor", conexion), patch.object(
            svc, "_bulk_stock_y_lotes", return_value=({}, {})
        ):
            encontrados = svc.buscar_articulos_para_movimiento("empresa", "779123", limit=15)

        sql, params = cursor.consultas[-1]
        for campo in ("IDArt", "id_manual", "NroCodBarra", "NroCodBarraF", "CodArtProv"):
            self.assertIn(campo, sql)
        self.assertEqual(params[-4:], ["779123", "779123", "779123", 15])
        self.assertEqual(encontrados[0]["CodigoArticulo"], "SYS-42")
        self.assertEqual(encontrados[0]["IDArt"], 42)

    def test_ajuste_usa_diferencia_con_decimales_y_cero(self):
        self.assertEqual(
            svc.calcular_diferencia_ajuste(Decimal("12.5"), Decimal("10")),
            ("E", Decimal("2.5")),
        )
        self.assertEqual(
            svc.calcular_diferencia_ajuste(Decimal("0"), Decimal("10")),
            ("S", Decimal("10")),
        )
        self.assertEqual(
            svc.calcular_diferencia_ajuste(Decimal("10"), Decimal("10")),
            ("S", Decimal("0")),
        )

    def test_lectura_ean_exacto_tiene_prioridad_y_detalle(self):
        cursor = CursorBusqueda()

        @contextmanager
        def conexion(*_args, **_kwargs):
            yield cursor

        with patch.object(svc, "mysql_cursor", conexion), patch.object(
            svc, "get_stock_por_deposito", return_value=[]
        ), patch.object(svc, "get_stock_por_lote", return_value=[]):
            articulo = svc.buscar_articulo_por_codigo_exacto("empresa", "779123")

        sql, params = cursor.consultas[-1]
        self.assertIn("WHEN a.NroCodBarra = %s OR a.NroCodBarraF = %s THEN 0", sql)
        self.assertEqual(params, ["779123"] * 10)
        self.assertEqual(articulo["CodigoArticulo"], "SYS-42")
        self.assertEqual(articulo["lote_articulo"], "No")
