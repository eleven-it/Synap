"""Pantallas móviles de presupuesto y orden de compra."""

import json

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from core.decorators import tiene_permiso
from core.services.administranet_compras import buscar_proveedores, get_depositos_remito
from compras import circuito_compra_movil_service as service
from compras.views import _permite_cambiar_deposito


def _sesion(request):
    user = request.session.get("user") or {}
    if not user.get("base_empresa") or not user.get("id_usuario"):
        raise ValueError("Iniciá sesión y elegí una empresa.")
    return user, user["base_empresa"], int(user["id_usuario"])


def _depositos(user, base, uid):
    return get_depositos_remito(
        base, uid, user.get("id_puesto"),
        cambia_deposito=_permite_cambiar_deposito(base, user.get("id_puesto")),
        id_deposito_usuario=user.get("id_deposito"),
    )


@require_GET
@tiene_permiso("compras.ver")
def bandeja(request):
    user, base, uid = _sesion(request)
    return render(request, "compras/circuito_compra_bandeja.html", {
        "presupuestos": service.listar_documentos(base, "PRE"),
        "ordenes": service.listar_documentos(base, "OC"),
        "depositos": _depositos(user, base, uid),
    })


@require_GET
@tiene_permiso("compras.crear")
def buscar(request):
    _, base, _ = _sesion(request)
    q = request.GET.get("q")
    if request.GET.get("tipo") == "proveedor":
        return JsonResponse({"resultados": buscar_proveedores(base, q)})
    return JsonResponse({"resultados": service.buscar_articulos(base, q)})


@require_http_methods(["GET", "POST"])
@tiene_permiso("compras.crear")
def nuevo(request):
    user, base, uid = _sesion(request)
    depositos = _depositos(user, base, uid)
    if request.method == "POST":
        try:
            deposito = int(request.POST.get("deposito") or 0)
            if deposito not in {int(d["CodDeposito"]) for d in depositos}:
                raise ValueError("No tenés acceso al depósito seleccionado.")
            tipo = request.POST.get("tipo")
            if tipo == "OC":
                usuario = request.user
                if not (getattr(usuario, "cod_usuario", "").lower() == "supervisor"
                        or (hasattr(usuario, "is_admin") and usuario.is_admin())
                        or (hasattr(usuario, "tiene_permiso") and usuario.tiene_permiso("compras.ordenes"))):
                    raise PermissionDenied("No tenés permiso para emitir órdenes de compra.")
            lineas = json.loads(request.POST.get("lineas") or "[]")
            codigo = service.crear_documento(
                base, tipo, request.POST.get("proveedor"), deposito,
                request.POST.get("nro_suc"), request.POST.get("nro"), lineas,
                uid, int(user.get("id_sucursal") or 1),
                detalle=request.POST.get("detalle"),
            )
            messages.success(request, f"{tipo} #{codigo} generado. El stock físico no cambió.")
            return redirect("compras:circuito_bandeja")
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            messages.error(request, str(exc))
    return render(request, "compras/circuito_compra_nuevo.html", {"depositos": depositos})


@require_POST
@tiene_permiso("compras.ordenes")
def convertir(request, codigo_presupuesto):
    user, base, uid = _sesion(request)
    depositos = _depositos(user, base, uid)
    try:
        deposito = int(request.POST.get("deposito") or 0)
        if deposito not in {int(d["CodDeposito"]) for d in depositos}:
            raise ValueError("No tenés acceso al depósito seleccionado.")
        codigo = service.crear_documento(
            base, "OC", request.POST.get("proveedor"), deposito,
            request.POST.get("nro_suc"), request.POST.get("nro"), [],
            uid, int(user.get("id_sucursal") or 1),
            codigo_presupuesto=codigo_presupuesto,
        )
        messages.success(request, f"OC #{codigo} generada desde el presupuesto.")
    except (ValueError, TypeError) as exc:
        messages.error(request, str(exc))
    return redirect("compras:circuito_bandeja")
