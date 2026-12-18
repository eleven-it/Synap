"""Permite HTTP en loopback sin desactivar HTTPS en el dominio público."""

from urllib.parse import urlsplit

from django.conf import settings
from django.http import HttpResponsePermanentRedirect


class LoopbackHttpMiddleware:
    LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1"})

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if not settings.SYNAP_LOOPBACK_HTTP:
            return self.get_response(request)

        host = request.get_host()
        hostname = (urlsplit("//" + host).hostname or "").lower()
        local_http = hostname in self.LOCAL_HOSTS and not request.is_secure()

        if not local_http and not request.is_secure():
            return HttpResponsePermanentRedirect("https://" + host + request.get_full_path())

        response = self.get_response(request)
        if local_http:
            # El puerto está publicado solo en 127.0.0.1. Estas dos cookies
            # deben funcionar en HTTP local; las del dominio público siguen Secure.
            for name in (settings.SESSION_COOKIE_NAME, settings.CSRF_COOKIE_NAME):
                if name in response.cookies:
                    response.cookies[name]["secure"] = ""
        return response
