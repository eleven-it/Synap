"""
Constantes y helpers para la UI móvil / PWA (Nivel A).

Debe mantenerse alineado con `MobileLevelAOnlyMiddleware`: solo rutas y módulos
explicitamente soportados en dispositivos móviles.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from django.http import HttpRequest

# IDs de `APPS_MENU` (`app["id"]`) que pueden mostrarse en el menú principal en móvil/PWA.
PWA_MENU_APP_IDS = frozenset({"self_checkout", "ecom", "ventas", "stock", "mpr", "contabilidad"})

# El vendedor puede tener Ventas y permisos de pedidos o cobranzas sin ecom.ver.
PWA_VENTAS_PEDIDOS_MENU_ITEM_IDS = frozenset(
    {
        "ventas_cb_pedidos", "ventas_cb_nuevo_pedido", "ventas_cb_pedido_masivo",
        "ventas_cb_clientes",
        "ventas_rep_comprobantes_cobrar", "ventas_rep_cuenta_corriente",
    }
)

# Submenús contabilidad accesibles en Nivel A (cotización dólar).
PWA_CONTABILIDAD_MENU_ITEM_IDS = frozenset({"contabilidad_cotizacion_dolar"})

# Deep links PWA contabilidad cotización.
PWA_CONTABILIDAD_DEEP_LINKS = (
    "/contabilidad/cotizacion-dolar/",
)

# Submenús stock accesibles en Nivel A.
PWA_STOCK_MENU_ITEM_IDS = frozenset({"stock_inv_fisico_conteo", "stock_prep_cajas"})

# Deep links PWA stock conteo.
PWA_STOCK_CONTEO_DEEP_LINKS = (
    "/stock/conteo/",
)

# Submenús e-com accesibles en Nivel A (`menu_item_id` en APPS_MENU / menu_config).
PWA_ECOM_MENU_ITEM_IDS = frozenset(
    {
        "ecom_compra",  # Pedido simple → /mayoristapp/pedido-masivo-sucursales/?modo=simple
        "ecom_pedidos",  # Hub pedidos → /mayoristapp/pedidos/
        "ecom_pedido_masivo",  # Pedido masivo → /mayoristapp/pedido-masivo-sucursales/
        "ecom_clientes",  # Gestión de clientes → /mayoristapp/clientes/
    }
)

# Deep links PWA e-com (rutas HTML Nivel A).
PWA_ECOM_DEEP_LINKS = (
    "/ecom/mayoristapp/pedidos/",
    "/ecom/mayoristapp/pedidos/pdf/",
    "/ecom/mayoristapp/pedidos/exportar/",
    "/ecom/mayoristapp/pedido-masivo-sucursales/",
    "/ecom/mayoristapp/clientes/",
    "/ecom/mayoristapp/venta/",  # redirect legacy → masivo ?modo=simple
    "/ecom/mayoristapp/compra/",  # alias redirect legacy
    "/ecom/mayoristapp/cobranzas-cartera/",
    "/ecom/mayoristapp/portal/no-cancelados/",
    "/ecom/mayoristapp/portal/cuenta-corriente/",
)

# Submenús MPR accesibles en Nivel A (tablero KPIs e inventario móvil).
PWA_MPR_MENU_ITEM_IDS = frozenset({"mpr_prod_kpis", "mpr_prod_inventario"})

# Ítem de menú del hub de reportes MPR (permiso mpr.ver o mpr.reportes).
MPR_MENU_ITEM_REPORTES = "mpr_rep_reportes"
# Ítems sintéticos solo móvil: Resumen diario y Compras de medias a Semi.
MPR_MENU_ITEM_RESUMEN_DIARIO_PWA = "mpr_rep_resumen_diario"
MPR_MENU_ITEM_COMPRAS_MEDIAS_SEMI_PWA = "mpr_rep_compras_medias_semi"

# Deep links PWA MPR.
PWA_MPR_DEEP_LINKS = (
    "/mpr/",
    "/mpr/inventario/",
    "/mpr/reportes/",
)


def usuario_tiene_tpv_en_menu(user, request: Optional[HttpRequest] = None) -> bool:
    """
    True si Self-Checkout / TPV figuraría en el menú de escritorio.

    Mismas reglas que `apps_visibles_sin_filtro_pwa`: permisos, navbar granular,
    submenús visibles y ocultación global del menú.
    """
    if not user or not getattr(user, "is_authenticated", False) or not user.is_authenticated:
        return False
    from core.utils.utils import apps_visibles_sin_filtro_pwa

    return any(a.get("id") == "self_checkout" for a in apps_visibles_sin_filtro_pwa(user, request))


def usuario_tiene_ecom_en_menu(user, request: Optional[HttpRequest] = None) -> bool:
    """True si E-commerce mayorista figuraría en el menú de escritorio."""
    if not user or not getattr(user, "is_authenticated", False) or not user.is_authenticated:
        return False
    from core.utils.utils import apps_visibles_sin_filtro_pwa

    return any(a.get("id") == "ecom" for a in apps_visibles_sin_filtro_pwa(user, request))


def usuario_tiene_pedidos_ventas_en_menu(user, request: Optional[HttpRequest] = None) -> bool:
    """El menú Ventas habilita los accesos de pedidos ya permitidos en escritorio."""
    if not user or not getattr(user, "is_authenticated", False):
        return False
    from core.utils.utils import apps_visibles_sin_filtro_pwa

    for app in apps_visibles_sin_filtro_pwa(user, request):
        if app.get("id") != "ventas":
            continue
        return any(
            item.get("menu_item_id") in PWA_VENTAS_PEDIDOS_MENU_ITEM_IDS
            for section in app.get("submenus") or []
            for item in section.get("items") or []
        )
    return False


def tpv_visible_en_movil(user, request: Optional[HttpRequest] = None) -> bool:
    """TPV accesible en móvil: el usuario tiene el módulo activo en menú (no solo PWA)."""
    return usuario_tiene_tpv_en_menu(user, request)


def ecom_visible_en_movil(user, request: Optional[HttpRequest] = None) -> bool:
    """Pedidos accesibles desde E-commerce o desde Ventas, según el menú efectivo."""
    return usuario_tiene_ecom_en_menu(user, request) or usuario_tiene_pedidos_ventas_en_menu(user, request)


def usuario_tiene_mpr_en_menu(user, request: Optional[HttpRequest] = None) -> bool:
    """True si Producción (MPR) figuraría en el menú de escritorio."""
    if not user or not getattr(user, "is_authenticated", False) or not user.is_authenticated:
        return False
    from core.utils.utils import apps_visibles_sin_filtro_pwa

    return any(a.get("id") == "mpr" for a in apps_visibles_sin_filtro_pwa(user, request))


def mpr_visible_en_movil(user, request: Optional[HttpRequest] = None) -> bool:
    """MPR tablero/inventario accesible en móvil si el módulo está en menú de escritorio."""
    return usuario_tiene_mpr_en_menu(user, request)


def usuario_tiene_conteo_en_menu(user, request: Optional[HttpRequest] = None) -> bool:
    """True si el usuario puede contar inventario físico desde PWA."""
    if not user or not getattr(user, "is_authenticated", False) or not user.is_authenticated:
        return False
    if hasattr(user, "is_admin") and user.is_admin():
        return True
    if hasattr(user, "tiene_permiso"):
        return user.tiene_permiso("stock.inventario_fisico.contar")
    return False


def conteo_visible_en_movil(user, request: Optional[HttpRequest] = None) -> bool:
    """Conteo inventario físico accesible en móvil con permiso contar."""
    return usuario_tiene_conteo_en_menu(user, request)


def usuario_tiene_stock_movil(user, request: Optional[HttpRequest] = None) -> bool:
    if usuario_tiene_conteo_en_menu(user, request):
        return True
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if hasattr(user, "is_admin") and user.is_admin():
        return True
    return bool(hasattr(user, "tiene_permiso") and user.tiene_permiso("stock.preparacion_cajas"))


def usuario_tiene_contabilidad_cotizacion_en_menu(user, request: Optional[HttpRequest] = None) -> bool:
    """True si el usuario puede ver cotización dólar en PWA."""
    if not user or not getattr(user, "is_authenticated", False) or not user.is_authenticated:
        return False
    if hasattr(user, "is_admin") and user.is_admin():
        return True
    if (getattr(user, "cod_usuario", "") or "").lower() == "supervisor":
        return True
    if hasattr(user, "tiene_permiso"):
        return user.tiene_permiso("contabilidad.cotizacion.ver")
    return False


def contabilidad_cotizacion_visible_en_movil(user, request: Optional[HttpRequest] = None) -> bool:
    return usuario_tiene_contabilidad_cotizacion_en_menu(user, request)


def filtrar_submenus_contabilidad_para_pwa_movil(
    submenus: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Deja solo cotización dólar del sidebar contabilidad en móvil."""
    resultado: List[Dict[str, Any]] = []
    for seccion in submenus or []:
        items = [
            item
            for item in seccion.get("items") or []
            if item.get("menu_item_id") in PWA_CONTABILIDAD_MENU_ITEM_IDS
        ]
        if items:
            copia = dict(seccion)
            copia["items"] = items
            resultado.append(copia)
    return resultado


def filtrar_submenus_stock_para_pwa_movil(
    submenus: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Deja conteo y armado de cajas del sidebar Stock en móvil."""
    resultado: List[Dict[str, Any]] = []
    for seccion in submenus or []:
        items = [
            item
            for item in seccion.get("items") or []
            if item.get("menu_item_id") in PWA_STOCK_MENU_ITEM_IDS
        ]
        if items:
            copia = dict(seccion)
            copia["items"] = items
            resultado.append(copia)
    return resultado


def filtrar_submenus_ecom_para_pwa_movil(
    submenus: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Deja pedidos y clientes del sidebar e-com en móvil."""
    resultado: List[Dict[str, Any]] = []
    for seccion in submenus or []:
        items = [
            item
            for item in seccion.get("items") or []
            if item.get("menu_item_id") in PWA_ECOM_MENU_ITEM_IDS
        ]
        if items:
            copia = dict(seccion)
            copia["items"] = items
            resultado.append(copia)
    return resultado


def filtrar_submenus_ventas_pedidos_para_pwa_movil(
    submenus: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """En móvil, Ventas expone pedidos, clientes y cobranzas habilitados."""
    resultado: List[Dict[str, Any]] = []
    for seccion in submenus or []:
        items = [
            item for item in seccion.get("items") or []
            if item.get("menu_item_id") in PWA_VENTAS_PEDIDOS_MENU_ITEM_IDS
        ]
        if items:
            copia = dict(seccion)
            copia["items"] = items
            resultado.append(copia)
    return resultado


def filtrar_submenus_mpr_para_pwa_movil(
    submenus: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Deja solo tablero KPIs e inventario del sidebar MPR en móvil.

    Además agrega «Resumen diario» (pantalla mobile del reporte de producción)
    únicamente si el menú efectivo del usuario ya incluye «Reportes MPR», es
    decir, si tiene mpr.ver o mpr.reportes (mismos permisos que exige la vista
    /mpr/reportes/).
    """
    resultado: List[Dict[str, Any]] = []
    url_reportes: Optional[str] = None
    for seccion in submenus or []:
        for item in seccion.get("items") or []:
            if item.get("menu_item_id") == MPR_MENU_ITEM_REPORTES and item.get("url"):
                url_reportes = item["url"]
        items = [
            item
            for item in seccion.get("items") or []
            if item.get("menu_item_id") in PWA_MPR_MENU_ITEM_IDS
        ]
        if items:
            copia = dict(seccion)
            copia["items"] = items
            resultado.append(copia)
    if url_reportes:
        sep = "&" if "?" in url_reportes else "?"
        resultado.append(
            {
                "seccion": "Reportes",
                "items": [
                    {
                        "label": "Resumen diario",
                        "url": f"{url_reportes}{sep}grupo=produccion&reporte=resumen_diario",
                        "icon": "calendar_month",
                        "menu_item_id": MPR_MENU_ITEM_RESUMEN_DIARIO_PWA,
                    },
                    {
                        "label": "Compras / Fasón a Semi",
                        "url": f"{url_reportes}{sep}grupo=produccion&reporte=compras_medias_semi",
                        "icon": "local_shipping",
                        "menu_item_id": MPR_MENU_ITEM_COMPRAS_MEDIAS_SEMI_PWA,
                    },
                ],
            }
        )
    return resultado


def filtrar_apps_menu_para_pwa_movil(
    apps_menu: List[Dict[str, Any]],
    request: Optional[HttpRequest],
    user=None,
) -> List[Dict[str, Any]]:
    """
    Deja solo las apps permitidas en navbar cuando el cliente es móvil (PWA).

    Los permisos por ítem ya debieron aplicarse en `apps_visibles_sin_filtro_pwa`;
    aquí solo se restringe el conjunto de módulos a los previstos para Nivel A y
    se excluye TPV/e-com si el usuario no los tiene habilitados en menú.
    """
    if not request or not getattr(request, "is_mobile", False):
        return apps_menu
    usuario = user or getattr(request, "user", None)
    resultado: List[Dict[str, Any]] = []
    for app in apps_menu:
        app_id = app.get("id")
        if app_id not in PWA_MENU_APP_IDS:
            continue
        if app_id == "self_checkout" and not usuario_tiene_tpv_en_menu(usuario, request):
            continue
        if app_id == "ecom" and not usuario_tiene_ecom_en_menu(usuario, request):
            continue
        if app_id == "stock" and not usuario_tiene_stock_movil(usuario, request):
            continue
        if app_id == "mpr" and not usuario_tiene_mpr_en_menu(usuario, request):
            continue
        if app_id == "contabilidad" and not usuario_tiene_contabilidad_cotizacion_en_menu(usuario, request):
            continue
        app_copy = dict(app)
        if app_id == "ventas":
            app_copy["submenus"] = filtrar_submenus_ventas_pedidos_para_pwa_movil(
                app_copy.get("submenus") or []
            )
            if not app_copy["submenus"]:
                continue
            app_copy["url"] = app_copy["submenus"][0]["items"][0]["url"]
        if app_id == "ecom" and app_copy.get("submenus"):
            app_copy["submenus"] = filtrar_submenus_ecom_para_pwa_movil(app_copy["submenus"])
        if app_id == "stock" and app_copy.get("submenus"):
            app_copy["submenus"] = filtrar_submenus_stock_para_pwa_movil(app_copy["submenus"])
            # La URL de escritorio lleva a Ingreso Mov. Stock, que Nivel A bloquea.
            # En PWA la tarjeta Stock debe abrir una pantalla permitida por el puesto.
            if not app_copy["submenus"]:
                continue
            app_copy["url"] = app_copy["submenus"][0]["items"][0]["url"]
        if app_id == "mpr" and app_copy.get("submenus"):
            app_copy["submenus"] = filtrar_submenus_mpr_para_pwa_movil(app_copy["submenus"])
        if app_id == "contabilidad" and app_copy.get("submenus"):
            app_copy["submenus"] = filtrar_submenus_contabilidad_para_pwa_movil(app_copy["submenus"])
        resultado.append(app_copy)
    return resultado


def sidebar_visible_en_pwa(
    current_app_id: Optional[str],
    request: Optional[HttpRequest] = None,
    user=None,
) -> bool:
    """True si el sidebar contextual puede mostrarse en móvil para esta app."""
    if not current_app_id or current_app_id not in PWA_MENU_APP_IDS:
        return False
    if current_app_id == "self_checkout":
        usuario = user or (getattr(request, "user", None) if request else None)
        return usuario_tiene_tpv_en_menu(usuario, request)
    if current_app_id == "ecom":
        usuario = user or (getattr(request, "user", None) if request else None)
        return ecom_visible_en_movil(usuario, request)
    if current_app_id == "ventas":
        usuario = user or (getattr(request, "user", None) if request else None)
        return usuario_tiene_pedidos_ventas_en_menu(usuario, request)
    if current_app_id == "stock":
        usuario = user or (getattr(request, "user", None) if request else None)
        return usuario_tiene_stock_movil(usuario, request)
    if current_app_id == "mpr":
        usuario = user or (getattr(request, "user", None) if request else None)
        return usuario_tiene_mpr_en_menu(usuario, request)
    if current_app_id == "contabilidad":
        usuario = user or (getattr(request, "user", None) if request else None)
        return usuario_tiene_contabilidad_cotizacion_en_menu(usuario, request)
    return True
