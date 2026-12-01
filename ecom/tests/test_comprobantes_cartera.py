"""Alcance y filtros del listado unificado de comprobantes."""

from unittest.mock import patch
from datetime import date

from django.test import RequestFactory, SimpleTestCase

from ecom.mayoristapp_listado_views import ComprobantesCarteraView
from ecom.services.comprobantes_cartera import listar_comprobantes_cartera, obtener_referencia_comprobante


class ComprobantesCarteraTests(SimpleTestCase):
    @patch("ecom.services.comprobantes_cartera._sesion_para_cartera", return_value={"vendedor": 7})
    @patch("ecom.services.comprobantes_cartera.where_vendedor_cliente", return_value=(" AND cliente.Codigo = %s", [833]))
    @patch("ecom.services.comprobantes_cartera.mysql_cursor")
    def test_union_filtra_cartera_y_tipo_de_documento(self, mysql, _where, _sesion):
        cursor = mysql.return_value.__enter__.return_value
        cursor.fetchall.return_value = []
        filas, siguiente = listar_comprobantes_cartera("bestsox", {}, {
            "tipo": "todos", "desde": "2026-11-01", "hasta": "2026-11-30",
            "cliente": "Antonio", "numero": "0008-",
        })
        self.assertEqual(filas, [])
        self.assertFalse(siguiente)
        sql, params = cursor.execute.call_args.args
        self.assertIn("FROM comp_ped AS cp", sql)
        self.assertIn("FROM cuentacliente AS cc", sql)
        self.assertIn("LEFT(cc.TipoComprobante, 2) = 'NC'", sql)
        self.assertNotIn("NC%", sql)
        sql % tuple(params)  # MySQLdb aplica este formato aun dentro de literales SQL.
        self.assertEqual(sql.count("AND cliente.Codigo = %s"), 2)
        self.assertEqual(params.count(833), 2)
        self.assertIn("NDA", params)
        self.assertIn("PRE", params)

    @patch("ecom.services.comprobantes_cartera._sesion_para_cartera", return_value={})
    @patch("ecom.services.comprobantes_cartera.where_vendedor_cliente", return_value=(" AND cliente.Codigo = %s", [833]))
    @patch("ecom.services.comprobantes_cartera.mysql_cursor")
    def test_notas_debito_no_consultan_otras_tablas(self, mysql, _where, _sesion):
        cursor = mysql.return_value.__enter__.return_value
        cursor.fetchall.return_value = []
        listar_comprobantes_cartera("bestsox", {}, {"tipo": "notas-debito"})
        sql, params = cursor.execute.call_args.args
        self.assertNotIn("FROM comp_ped", sql)
        self.assertIn("NDA", params)
        self.assertNotIn("FA", params)

    @patch("ecom.services.comprobantes_cartera.mysql_cursor")
    def test_referencia_solo_admite_tablas_conocidas(self, mysql):
        self.assertIsNone(obtener_referencia_comprobante("bestsox", "usuarios", 1))
        mysql.assert_not_called()

    @patch("ecom.mayoristapp_listado_views.timezone.localdate", return_value=date(2026, 12, 1))
    @patch("ecom.mayoristapp_listado_views.listar_comprobantes_cartera", return_value=([], False))
    def test_intervalo_inicial_cubre_tres_meses(self, listar, _fecha):
        vista = ComprobantesCarteraView()
        vista.request = RequestFactory().get("/ecom/mayoristapp/comprobantes/")
        vista.request.session = {"user": {"base_empresa": "bestsox"}}
        contexto = vista.get_context_data()
        filtros = listar.call_args.args[2]
        self.assertEqual(filtros["hasta"], "2026-12-01")
        self.assertLessEqual(date.fromisoformat(filtros["desde"]), date(2026, 9, 1))
        self.assertEqual(contexto["filtros"], filtros)
