"""Alta y edición de sucursales como domicilios de entrega del cliente."""

from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from rest_framework.test import APIRequestFactory, force_authenticate

from ecom.cliente_relay_views import ClienteDomicilioRelayAPIView
from ecom.services.cliente_domicilio_relay import alta_domicilio_relay, edita_domicilio_relay


class DomiciliosVendedorTests(SimpleTestCase):
    def test_alta_guarda_codigo_zona_y_transporte_en_mismo_domicilio(self):
        pool = MagicMock()
        cursor = pool.get_connection.return_value.__enter__.return_value.cursor.return_value
        with patch("ecom.services.cliente_domicilio_relay.get_mysql_pool", return_value=pool):
            respuesta, error = alta_domicilio_relay("bestsox", {
                "idCliente": 833, "calleCliente": "MUÑECAS 133", "numeroCliente": "133",
                "provinciaCliente": 14, "departamentoCliente": 8, "distritoCliente": 10,
                "zonaCliente": 3, "idTransporte": 5,
            })
        self.assertIsNone(error)
        self.assertEqual(respuesta["estado"], "ok")
        sql, valores = cursor.execute.call_args.args
        self.assertIn("id_transporte", sql)
        self.assertEqual(valores[0:2], ["MUÑECAS 133", "133"])
        self.assertEqual(valores[6:9], [3, 833, 5])

    def test_edicion_no_borra_horarios_de_visita(self):
        pool = MagicMock()
        cursor = pool.get_connection.return_value.__enter__.return_value.cursor.return_value
        with patch("ecom.services.cliente_domicilio_relay.get_mysql_pool", return_value=pool):
            _, error = edita_domicilio_relay("bestsox", {
                "idClienteDom": 42, "calleClienteEd": "Sucursal Norte",
                "numeroClienteEd": "7", "provinciaClienteEd": 14,
                "departamentoClienteEd": 8, "distritoClienteEd": 10,
                "zonaClienteEd": 3, "idTransporteEd": 5,
            })
        self.assertIsNone(error)
        sql, valores = cursor.execute.call_args.args
        self.assertIn("id_transporte = %s", sql)
        self.assertNotIn("hora_desde", sql)
        self.assertEqual(valores[-2:], [5, 42])

    @patch("ecom.cliente_relay_views._session_user", return_value={"tipousuario": "vendedor"})
    @patch("ecom.cliente_relay_views._user_has_perm", return_value=False)
    @patch("ecom.cliente_relay_views.alta_domicilio_relay")
    def test_sin_permiso_no_agrega_sucursal(self, alta, _permiso, _sesion):
        req = APIRequestFactory().post(
            "/ecom/api/mayoristapp/clientes/domicilio/?ajax=1",
            {"accion": "alta", "idCliente": 833}, format="json",
        )
        req.session = {"user": {"base_empresa": "bestsox"}}
        force_authenticate(req, user=MagicMock(is_authenticated=True, is_superuser=False))
        response = ClienteDomicilioRelayAPIView.as_view()(req)
        self.assertEqual(response.status_code, 403)
        alta.assert_not_called()

