"""El PDF individual sólo usa el movimiento del cliente autorizado."""

from contextlib import contextmanager
from unittest.mock import patch

from django.test import SimpleTestCase

from ecom.mayoristapp_listado_urls import mayoristapp_listado_urlpatterns
from ecom.mayoristapp_listado_views import ComprobanteClientePDFView
from ecom.services.comprobante_cliente_pdf import (
    generar_pdf_comprobante_cliente,
    obtener_comprobante_cliente,
)


class _Cursor:
    def __init__(self, cabecera):
        self.cabecera = cabecera
        self.calls = []

    def execute(self, sql, params):
        self.calls.append((sql, params))

    def fetchone(self):
        return self.cabecera

    def fetchall(self):
        return []


class ComprobanteClientePDFTests(SimpleTestCase):
    def test_ruta_individual_precede_ruta_generica(self):
        patterns = mayoristapp_listado_urlpatterns()
        self.assertIs(patterns[1].callback.view_class, ComprobanteClientePDFView)

    def test_busca_por_cliente_tipo_y_numero(self):
        cursor = _Cursor({"CodigoMovimiento": 123, "Fecha": "2026-12-01"})

        @contextmanager
        def fake_cursor(*args, **kwargs):
            yield cursor

        with patch("ecom.services.comprobante_cliente_pdf.mysql_cursor", fake_cursor):
            datos = obtener_comprobante_cliente("prueba", 550, "FA", "0008-00001240")
        self.assertIsNotNone(datos)
        self.assertIn("cc.Codigo = %s", cursor.calls[0][0])
        self.assertEqual(cursor.calls[0][1], [550, "FA", "0008-00001240"])
        self.assertEqual(cursor.calls[1][1], [123])

    def test_tipo_no_permitido_no_consulta_db(self):
        with patch("ecom.services.comprobante_cliente_pdf.mysql_cursor") as cursor:
            self.assertIsNone(obtener_comprobante_cliente("prueba", 550, "PED", "1"))
        cursor.assert_not_called()

    def test_genera_pdf_valido_para_recibo(self):
        with patch("ecom.services.comprobante_cliente_pdf.finders.find", return_value=None):
            pdf = generar_pdf_comprobante_cliente(
                "REC", "0008-00000346",
                {"cabecera": {"Fecha": "2026-12-01", "ImporteCobro": 1234,
                              "TotalEfectivoP": 1234}, "renglones": []},
                {"razon_social": "BEST SOX", "domicilio": "Buenos Aires",
                 "cuit_formateado": "30-12345678-9"},
                {"nombre": "Cliente", "codigo": 1, "cuit": "", "domicilio": ""},
            )
        self.assertTrue(pdf.startswith(b"%PDF"))

