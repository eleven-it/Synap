from typing import Any, Dict, List

from django.shortcuts import render, redirect
from core.models import UsuarioExtendido
from core.utils import permisos_contextuales
from core.decorators import tiene_permiso, administranet_login_required
from django.views.generic import TemplateView


def pedidos_menu_desde_apps(apps_menu: List[Dict[str, Any]]) -> Dict[str, str]:
    """URLs de pedidos que ya pasaron los filtros de permisos y menú móvil."""
    urls: Dict[str, str] = {}
    ids = {
        "ecom_compra": "nuevo",
        "ventas_cb_nuevo_pedido": "nuevo",
        "ecom_pedidos": "listado",
        "ventas_cb_pedidos": "listado",
        "ecom_pedido_masivo": "masivo",
        "ventas_cb_pedido_masivo": "masivo",
    }
    for app in apps_menu:
        if app.get("id") not in ("ecom", "ventas"):
            continue
        for seccion in app.get("submenus") or []:
            for item in seccion.get("items") or []:
                clave = ids.get(item.get("menu_item_id"))
                if clave and item.get("url") and clave not in urls:
                    urls[clave] = item["url"]
    return urls


def resumen_diario_mpr_visible_en_pwa(apps_menu: List[Dict[str, Any]], show_mpr: bool) -> bool:
    """Card «Resumen diario» del inicio PWA.

    Visible para quien ve Tablero KPIs / Inventario (show_mpr: mpr.ver o admin)
    y también para quien tiene el ítem «Reportes MPR» en su menú efectivo
    (mpr.ver o mpr.reportes). Es el mismo criterio de permisos que exige la
    vista /mpr/reportes/ (mpr.ver OR mpr.reportes).
    """
    if show_mpr:
        return True
    for app in apps_menu or []:
        if app.get("id") != "mpr":
            continue
        for seccion in app.get("submenus") or []:
            for item in seccion.get("items") or []:
                if item.get("menu_item_id") in (
                    "mpr_rep_reportes",
                    "mpr_rep_resumen_diario",
                    "mpr_rep_compras_medias_semi",
                ):
                    return True
    return False


def get_dashboard_home_visibility(user, apps_menu: List[Dict[str, Any]]) -> Dict[str, bool]:
    """
    Tarjetas del inicio (/core/dashboard/) alineadas con permisos reales de Reports.
    Command Center: reports.view_managerial + ReportDefinition.is_visible (o usuario supervisor).
    Catálogo/workspace: app Reports visible en menú.
    MPR: hero Tablero KPIs + card Inventario si el usuario tiene mpr.ver (o es admin).
    """
    from reports.services.report_visibility import command_center_visible_for_user

    show_reports = any(app.get("id") == "reports" for app in apps_menu)
    empresa = getattr(user, "empresa_activa", None)
    empresa_id = empresa.id if empresa else None

    show_mpr = False
    if user and getattr(user, "is_authenticated", False):
        if hasattr(user, "is_admin") and user.is_admin():
            show_mpr = True
        elif hasattr(user, "tiene_permiso") and user.tiene_permiso("mpr.ver"):
            show_mpr = True

    return {
        "show_command_center": command_center_visible_for_user(user, empresa_id=empresa_id),
        "show_reports": show_reports,
        "show_workspace": show_reports,
        "show_mpr": show_mpr,
        "show_mpr_resumen_diario": resumen_diario_mpr_visible_en_pwa(apps_menu, show_mpr),
        "show_mpr_compras_medias_semi": resumen_diario_mpr_visible_en_pwa(apps_menu, show_mpr),
    }


@administranet_login_required
def dashboard_view(request):
    """
    Vista del dashboard principal
    Usa sesión personalizada de administraNET en lugar de Django auth
    """
    # Verificar que existe sesión de usuario
    session_user = request.session.get("user")
    if not session_user:
        return redirect("login:login")

    # Landing por rol: el operario "puro" (mpr.parte_operario sin mpr.ver) va
    # directo a su carga móvil, sin acceso al dashboard general.
    try:
        from mpr.landing import landing_url_para_usuario
        landing = landing_url_para_usuario(request.user)
        if landing:
            return redirect(landing)
    except Exception:
        pass

    # Obtener usuario extendido si existe, sino usar datos de sesión
    try:
        usuario = request.user
        if isinstance(usuario, UsuarioExtendido):
            print("🧠 Usuario:", usuario.email if hasattr(usuario, 'email') else session_user.get('cod_usuario'))
            print("🧠 UID:", usuario.uid if hasattr(usuario, 'uid') else session_user.get('id_usuario'))
            if hasattr(usuario, 'roles'):
                print("🧠 ROLES:", [r.nombre for r in usuario.roles.all()])
    except Exception as e:
        # Si no hay usuario extendido, usar datos de sesión directamente
        print(f"⚠️ Usuario extendido no disponible: {e}")
    
    # Obtener apps visibles para el usuario (ya filtradas por permisos)
    from core.utils import apps_visibles_para_usuario
    apps_menu = apps_visibles_para_usuario(request.user, request)
    
    context = permisos_contextuales(request, "*", debug=True)
    context["apps_menu"] = apps_menu
    context["pedidos_menu"] = pedidos_menu_desde_apps(apps_menu)
    context.update(get_dashboard_home_visibility(request.user, apps_menu))
    return render(request, "core/dashboard.html", context)

@tiene_permiso("usuarios.perfil")
def perfil_view(request):
    """Vista para que el usuario edite su perfil."""
    return render(request, "core/perfil.html")

@tiene_permiso("usuarios.historial")
def historial_view(request):
    """Vista para ver el historial de actividad."""
    return render(request, "core/historial.html")

class MenuExampleView(TemplateView):
    """Vista de ejemplo para mostrar la nueva arquitectura de menús."""
    template_name = 'core/menu_example.html'
    
    def dispatch(self, request, *args, **kwargs):
        # Verificar sesión personalizada
        if "user" not in request.session:
            return redirect("login:login")
        return super().dispatch(request, *args, **kwargs)
    
    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        # El context processor ya proporciona apps_menu y demás variables
        return context
