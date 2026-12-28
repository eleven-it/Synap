"""Pantalla táctil para contar una OC por código o escáner."""

from django.contrib import messages
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods, require_POST
from core.decorators import tiene_permiso

from compras import control_entrada_movil_service as service


def _sesion(request):
    user = request.session.get("user") or {}
    base = user.get("base_empresa")
    uid = user.get("id_usuario")
    if not base or not uid:
        raise PermissionError("Iniciá sesión y elegí una empresa.")
    return base, int(uid)


def _depositos(request, base, uid):
    user = request.session.get("user") or {}
    cuenta = request.user
    supervisor = (getattr(cuenta, "cod_usuario", "").lower() == "supervisor"
                  or (hasattr(cuenta, "is_admin") and cuenta.is_admin()))
    return service.depositos_recepcion(
        base, uid, user.get("id_deposito"), supervisor=supervisor,
    )


def _puede_confirmar(request):
    user = request.user
    return (bool(getattr(user, "is_admin", lambda: False)())
            or str(getattr(user, "cod_usuario", "") or "").lower() == "supervisor"
            or bool(getattr(user, "tiene_permiso", lambda _: False)(
                "compras.confirmar_entrada")))


@require_http_methods(["GET", "POST"])
@tiene_permiso("compras.contar_entrada")
def controles(request):
    try:
        base, uid = _sesion(request)
        depositos = _depositos(request, base, uid)
        ids_deposito = [int(d["CodDeposito"]) for d in depositos]
        if request.method == "POST":
            control_id = service.iniciar(base, int(request.POST["codigo_oc"]), uid,
                                        ids_deposito)
            return redirect("compras:control_entrada_detalle", id_control=control_id)
        service.asegurar_esquema(base)
        deposito = request.GET.get("deposito") or None
        if deposito and int(deposito) not in {int(d["CodDeposito"]) for d in depositos}:
            raise ValueError("No tenés acceso al depósito seleccionado.")
        return render(request, "compras/control_entrada_lista.html",
                      {"ordenes": service.listar_oc(
                          base, request.GET.get("q"), request.GET.get("desde"),
                          request.GET.get("hasta"), deposito, ids_deposito,
                      ), "controles": service.listar_controles(base, ids_deposito),
                       "depositos": depositos, "filtros": request.GET})
    except (PermissionError, ValueError, KeyError) as exc:
        return render(request, "compras/control_entrada_lista.html",
                      {"ordenes": [], "error": str(exc)}, status=400)


@require_http_methods(["GET", "POST"])
@tiene_permiso("compras.contar_entrada")
def control_detalle(request, id_control):
    try:
        base, uid = _sesion(request)
        depositos = _depositos(request, base, uid)
        service.verificar_acceso_control(base, id_control,
            [d["CodDeposito"] for d in depositos])
        if request.method == "POST":
            accion = request.POST.get("accion")
            if accion == "leer":
                result = service.registrar(base, id_control, request.POST.get("codigo"),
                                           uid, request.POST.get("cantidad") or "1",
                                           request.POST.get("cod_lote"),
                                           request.POST.get("vto_lote"),
                                           request.POST.get("nro_serie"),
                                           request.POST.get("vto_serie"))
            elif accion == "deshacer":
                service.deshacer(base, id_control, int(request.POST["id_lectura"]), uid)
                result = {"anulada": True}
            else:
                raise ValueError("Acción inválida.")
            return JsonResponse({"ok": True, **result})
        control, lineas, lecturas = service.detalle(base, id_control)
        try:
            from ecom.services.catalogo_producto import fotos_urls_articulos
            fotos = fotos_urls_articulos(
                base, [linea.get("IDArt") for linea in lineas], max_ids=50,
                site_url=request.build_absolute_uri("/").rstrip("/"),
            )
        except Exception:
            fotos = {}
        for linea in lineas:
            linea["foto_url"] = fotos.get(int(linea.get("IDArt") or 0), "")
        return render(request, "compras/control_entrada_movil.html",
                      {"control": control, "lineas": lineas,
                       "lecturas": lecturas, "depositos": depositos,
                       "puede_confirmar": _puede_confirmar(request)})
    except (PermissionError, ValueError, KeyError) as exc:
        if request.method == "POST":
            return JsonResponse({"ok": False, "error": str(exc)}, status=400)
        return render(request, "compras/control_entrada_movil.html",
                      {"error": str(exc)}, status=400)


@require_POST
@tiene_permiso("compras.confirmar_entrada")
def confirmar_control(request, id_control):
    base, uid = _sesion(request)
    user = request.session.get("user") or {}
    depositos = _depositos(request, base, uid)
    try:
        service.verificar_acceso_control(base, id_control,
            [d["CodDeposito"] for d in depositos])
        deposito = int(request.POST.get("id_deposito") or 0)
        if deposito not in {int(d["CodDeposito"]) for d in depositos}:
            raise ValueError("No tenés acceso al depósito de recepción.")
        codigo = service.confirmar(
            base, id_control, uid, int(user.get("id_sucursal") or 1),
            request.POST.get("nro_suc"), request.POST.get("nro"), deposito,
            request.POST.get("observaciones"),
        )
        messages.success(request, f"Remito #{codigo} confirmado. Stock y OC actualizados.")
    except (ValueError, TypeError) as exc:
        messages.error(request, str(exc))
    return redirect("compras:control_entrada_detalle", id_control=id_control)
