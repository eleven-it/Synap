"""Ficha rápida de artículo para operadores de stock."""
from __future__ import annotations

from django.contrib import messages
from django.http import FileResponse, Http404, JsonResponse
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods

from core.decorators import tiene_permiso
from stock.services import articulo_actualizacion_rapida as servicio


def _base(request):
    return (request.session.get("user") or {}).get("base_empresa")


@tiene_permiso("stock.articulos.actualizar")
@require_http_methods(["GET"])
def pagina(request):
    if not _base(request):
        return redirect("login:login")
    return render(request, "stock/articulo_actualizacion_rapida.html")


@tiene_permiso("stock.articulos.actualizar")
@require_http_methods(["GET"])
def buscar(request):
    if not _base(request):
        return JsonResponse({"error": "Sesión inválida."}, status=401)
    try:
        items = servicio.buscar_articulos(_base(request), request.GET.get("q"))
        return JsonResponse({"articulos": items})
    except Exception:
        return JsonResponse({"error": "No se pudo consultar el catálogo."}, status=500)


@tiene_permiso("stock.articulos.actualizar")
@require_http_methods(["GET", "POST"])
def ficha(request, id_articulo):
    base = _base(request)
    if not base:
        return redirect("login:login")
    if request.method == "POST":
        sesion = request.session.get("user") or {}
        try:
            cambiado = servicio.guardar_articulo(
                base, id_articulo, int(sesion["id_usuario"]), request.POST,
                request.FILES.get("foto"),
            )
        except ValueError as exc:
            messages.error(request, str(exc))
        except Exception:
            messages.error(request, "No se pudo guardar. Verificá permisos de base y almacenamiento.")
        else:
            messages.success(request, "Ficha actualizada." if cambiado else "Sin cambios.")
            return redirect("stock:articulo_actualizacion_ficha", id_articulo=id_articulo)
    try:
        articulo = servicio.obtener_articulo(base, id_articulo)
    except Exception:
        messages.error(request, "No se pudo abrir la ficha rápida.")
        return redirect("stock:articulo_actualizacion")
    if not articulo:
        raise Http404("Artículo inexistente")
    return render(request, "stock/articulo_actualizacion_rapida.html", {"articulo": articulo})


@require_http_methods(["GET"])
def foto(request, id_foto):
    base = _base(request)
    if not base:
        raise Http404
    archivo = servicio.obtener_foto(base, id_foto)
    if not archivo:
        raise Http404
    return FileResponse(archivo.open("rb"), content_type="image/jpeg")
