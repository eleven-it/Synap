"""Contrato de búsqueda opcional con fotos para los flujos de stock."""

import json
from unittest.mock import MagicMock, patch

from django.http import HttpRequest
from django.test import SimpleTestCase


def request_articulos(query):
    request = HttpRequest()
    request.method = "GET"
    request.GET = query
    request.session = {"user": {"base_empresa": "empresa_test", "id_usuario": 1}}
    request.user = MagicMock(is_authenticated=True)
    request.user.tiene_permiso.return_value = True
    request.user.is_admin.return_value = True
    request.META["HTTP_HOST"] = "localhost:8000"
    return request


class BusquedaArticulosGaleriaTest(SimpleTestCase):
    @patch("ecom.services.catalogo_producto.fotos_urls_articulos")
    @patch("stock.api_views.svc.buscar_articulos_para_movimiento")
    def test_stock_solo_consulta_fotos_en_galeria(self, buscar, fotos):
        from stock.api_views import api_ingreso_articulos

        buscar.return_value = [{"IDArt": 9, "CodigoArticulo": "ABC", "Descripcion": "Artículo"}]
        fotos.return_value = {9: "https://example.test/9.jpg"}
        lista = api_ingreso_articulos(request_articulos({"q": "ABC", "detalle": "1"}))
        self.assertEqual(lista.status_code, 200)
        fotos.assert_not_called()
        galeria = api_ingreso_articulos(request_articulos({"q": "ABC", "detalle": "1", "fotos": "1"}))
        self.assertEqual(json.loads(galeria.content)["articulos"][0]["foto_url"], "https://example.test/9.jpg")

    @patch("core.services.administranet_stock.buscar_articulo_por_codigo_exacto")
    def test_busqueda_core_exacta_resuelve_ean(self, exacto):
        from core.api.views import articulo_search_api

        exacto.return_value = {"IDArt": 5, "CodigoArticulo": "S5", "Descripcion": "Producto"}
        response = articulo_search_api(request_articulos({"q": "7791234567890", "exacto": "1"}))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(json.loads(response.content)["results"][0]["IDArt"], 5)
        exacto.assert_called_once_with("empresa_test", "7791234567890")

    @patch("core.services.administranet_compras.get_id_art_por_codigo")
    @patch("core.services.administranet_stock.buscar_articulo_por_codigo_exacto")
    def test_busqueda_core_exacta_acepta_codigo_de_sistema(self, exacto, compras):
        from core.api.views import articulo_search_api

        exacto.return_value = None
        compras.return_value = {"IDArt": 7, "CodigoArticulo": "700", "Descripcion": "Artículo"}
        response = articulo_search_api(request_articulos({"q": "700", "exacto": "1"}))
        self.assertEqual(json.loads(response.content)["results"][0]["IDArt"], 7)
        compras.assert_called_once_with("empresa_test", "700")
