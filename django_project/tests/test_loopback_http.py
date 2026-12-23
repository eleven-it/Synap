"""HTTP local y HTTPS público deben convivir sin degradar las cookies públicas."""

from django.http import HttpResponse
from django.test import RequestFactory, SimpleTestCase, override_settings

from django_project.loopback_http import LoopbackHttpMiddleware


def respuesta_con_cookies(_request):
    response = HttpResponse("OK")
    response.set_cookie("sessionid", "session-test", secure=True)
    response.set_cookie("csrftoken", "csrf-test", secure=True)
    return response


@override_settings(SYNAP_LOOPBACK_HTTP=True)
class LoopbackHttpTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.middleware = LoopbackHttpMiddleware(respuesta_con_cookies)

    def test_localhost_responde_http_y_sus_cookies_son_locales(self):
        request = self.factory.get("/login/", HTTP_HOST="127.0.0.1:8000")
        response = self.middleware(request)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.cookies["sessionid"]["secure"])
        self.assertFalse(response.cookies["csrftoken"]["secure"])

    def test_dominio_publico_http_redirige_a_https(self):
        request = self.factory.get(
            "/login/?next=/stock/", HTTP_HOST="synap.angelitagolosinas.com.ar"
        )
        response = self.middleware(request)
        self.assertEqual(response.status_code, 301)
        self.assertEqual(
            response["Location"], "https://synap.angelitagolosinas.com.ar/login/?next=/stock/"
        )

    def test_dominio_publico_https_mantiene_cookies_secure(self):
        request = self.factory.get(
            "/login/", secure=True, HTTP_HOST="synap.angelitagolosinas.com.ar"
        )
        response = self.middleware(request)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.cookies["sessionid"]["secure"])
        self.assertTrue(response.cookies["csrftoken"]["secure"])
