from __future__ import annotations

from django.contrib.auth.mixins import LoginRequiredMixin
from django.db.models import Q
from django.http import Http404
from django.urls import reverse
from django.shortcuts import redirect
# Función dummy para mantener compatibilidad - no se usa internacionalización
def _(s): return s
from django.views.generic import TemplateView

from core.utils.permissions import user_has_full_access, user_has_permission
from .domain import build_catalog_for_user
from .models import ReportDefinition, ReportWorkspace
from .permissions import (
    OperationalReportsPermission,
    ManagerialReportsPermission,
    BuilderReportsPermission,
    DabraConsolidadoRemitosPermission,
    INVENTARIO_DEPOSITO_SLUG,
    FABRICADOS_SUPERART_SLUG,
    COMPRAS_MARCA_SUPERART_SLUG,
    CONTROL_STOCK_MENSUAL_SLUG,
    SALIDAS_MARCA_SUPERART_SLUG,
    PEDIDOS_PENDIENTES_PRODUCCION_SLUG,
    user_can_access_compras_marca_superart,
    user_can_access_control_stock_mensual,
    user_can_access_salidas_marca_superart,
    user_can_access_fabricados_superart,
    user_can_access_inventario_deposito,
    user_can_access_pedidos_pendientes_produccion,
)

# Reportes con UI/dashboard propio (runner legacy por slug) que deben listarse también bajo «Declarativos»
# en el Builder, sin marcar config como declarative-v1 (evita que QueryRunner delegue al motor declarativo).
BUILDER_HYBRID_SLUGS = frozenset(
    {
        "ventas-objetivos-vs-bo",
        "ventas-por-vendedor",
        "ventas-por-articulo",
        "ventas-marcas-mensual",
        "ventas-marca-superart",
        "ventas-bom-docenas",
        "bo-stock-facturacion",
        "pedidos-pendientes-produccion",
        "fabricados-superart",
        "compras-marca-superart",
        "control-stock-mensual",
        "salidas-marca-superart",
        "stock-existencias",
    }
)

# Informes de ventas BO con filtro Punto de venta visible en UI (excluye bo-stock-facturacion).
SLUGS_VENTAS_CON_PUNTO_VENTA = frozenset(
    {
        "ventas-objetivos-vs-bo",
        "ventas-por-vendedor",
        "ventas-por-articulo",
        "ventas-marca-superart",
        "ventas-bom-docenas",
        "ventas-marcas-mensual",
        PEDIDOS_PENDIENTES_PRODUCCION_SLUG,
    }
)


class ReportsLoginRequiredMixin(LoginRequiredMixin):
    """
    Mixin personalizado para Reports que funciona con AdministraNETUser.
    Verifica sesión de administraNET en lugar de solo is_authenticated.
    """
    def dispatch(self, request, *args, **kwargs):
        import logging
        logger = logging.getLogger(__name__)
        logger.info(f"🔍 ReportsLoginRequiredMixin: Path={request.path}, User={getattr(request.user, 'cod_usuario', 'unknown')}")
        
        # Verificar sesión de administraNET primero
        if "user" not in request.session:
            logger.warning(f"❌ ReportsLoginRequiredMixin: No hay sesión de usuario, redirigiendo a login")
            return redirect("login:login")
        
        # Verificar is_authenticated (para compatibilidad con LoginRequiredMixin)
        is_authenticated = getattr(request.user, 'is_authenticated', False)
        logger.info(f"🔍 ReportsLoginRequiredMixin: is_authenticated={is_authenticated}, user_type={type(request.user).__name__}")
        
        if not is_authenticated:
            logger.warning(f"❌ ReportsLoginRequiredMixin: Usuario no autenticado, redirigiendo a login")
            return redirect("login:login")
        
        logger.info(f"✅ ReportsLoginRequiredMixin: Usuario autenticado, continuando...")
        return super().dispatch(request, *args, **kwargs)


def get_user_for_foreignkey(user):
    """
    Helper para obtener un usuario válido para ForeignKeys.
    Si es AdministraNETUser, retorna None (no se puede usar en ForeignKeys).
    Si es UsuarioExtendido, retorna el usuario directamente.
    """
    from core.models import UsuarioExtendido
    if isinstance(user, UsuarioExtendido):
        return user
    # Para AdministraNETUser, retornar None ya que no es un modelo de Django
    return None


def get_workspace_for_user(user, empresa):
    """
    Helper para obtener el workspace de un usuario.
    Maneja tanto UsuarioExtendido como AdministraNETUser.
    """
    from core.models import UsuarioExtendido
    
    # Para AdministraNETUser, no podemos usar ForeignKey directamente
    # Retornar None ya que no podemos guardar AdministraNETUser en ForeignKey
    # En el futuro se podría implementar almacenamiento en sesión o cache
    if not isinstance(user, UsuarioExtendido):
        return None
    
    # Para UsuarioExtendido, usar el ForeignKey normalmente
    workspace = ReportWorkspace.objects.filter(owner=user, empresa=empresa).first()
    return workspace


class ReportsCatalogView(ReportsLoginRequiredMixin, TemplateView):
    """Vista principal del catálogo de reportes."""

    template_name = "reports/catalog.html"

    def get_workspace_items(self):
        user = self.request.user
        empresa = getattr(user, "empresa_activa", None)
        workspace = get_workspace_for_user(user, empresa)
        if not workspace:
            return []
        return list(workspace.items or [])

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        empresa = getattr(self.request.user, "empresa_activa", None)
        empresa_id = empresa.id if empresa else None
        catalog = build_catalog_for_user(self.request.user, empresa_id)

        is_supervisor_user = user_has_full_access(self.request.user)

        context.update(
            {
                "page_title": _("Reports catalog"),
                "catalog": catalog,
                "can_operational": OperationalReportsPermission().has_permission(self.request, self),
                "can_managerial": ManagerialReportsPermission().has_permission(self.request, self),
                "can_builder": BuilderReportsPermission().has_permission(self.request, self),
                "workspace_api_url": reverse("reports-api:reports-workspace"),
                "workspace_view_url": reverse("reports:workspace"),
                "workspace_count": len(self.get_workspace_items()),
                "is_supervisor_user": is_supervisor_user,
            }
        )
        return context


class DashboardDetailView(ReportsLoginRequiredMixin, TemplateView):
    """Detalle de un dashboard específico."""

    template_name = "reports/dashboard_detail.html"
    EXECUTIVE_SLUG = "resumen-ejecutivo-ventas"
    COMMAND_CENTER_SLUG = "command-center-gerencial"
    CLIENTES_SIN_VENTAS_SLUG = "clientes-sin-ventas-vendedor"
    COBRANZAS_VENDEDOR_SLUG = "cobranzas-por-vendedor"
    DABRA_CONSOLIDADO_REMITOS_SLUG = "dabra-consolidado-remitos"
    UTILIDAD_GERENCIAL_SLUG = "utilidad-gerencial"

    def get_template_names(self):
        slug = self.kwargs.get("slug")
        if slug == self.EXECUTIVE_SLUG:
            return ["reports/executive_summary.html"]
        if slug == self.COMMAND_CENTER_SLUG:
            return ["reports/command_center.html"]
        if slug == self.CLIENTES_SIN_VENTAS_SLUG:
            return ["reports/dashboard_clientes_sin_ventas_vendedor.html"]
        if slug == self.COBRANZAS_VENDEDOR_SLUG:
            return ["reports/dashboard_cobranzas_por_vendedor.html"]
        if slug == self.DABRA_CONSOLIDADO_REMITOS_SLUG:
            return ["reports/dashboard_dabra_consolidado_remitos.html"]
        if slug == self.UTILIDAD_GERENCIAL_SLUG:
            return ["reports/dashboard_utilidad_gerencial.html"]
        return [self.template_name]

    def get_report(self) -> ReportDefinition:
        slug = self.kwargs.get("slug")
        empresa = getattr(self.request.user, "empresa_activa", None)
        filters = Q(slug=slug, is_active=True)
        if empresa:
            filters &= Q(empresa__isnull=True) | Q(empresa=empresa)
        else:
            filters &= Q(empresa__isnull=True)
        report = ReportDefinition.objects.filter(filters).first()
        if not report and slug == "ventas-marcas-mensual":
            # Staging/local sin migrate 0033: seed runtime (enlace desde Command Center).
            from reports.services.ventas_marcas_mensual_seed import (
                ensure_ventas_marcas_mensual_report,
            )

            ensure_ventas_marcas_mensual_report()
            report = ReportDefinition.objects.filter(filters).first()
        if not report and slug == "ventas-mensuales-licenciatarios":
            from reports.services.ventas_mensuales_licenciatarios_seed import (
                ensure_ventas_mensuales_licenciatarios_report,
            )

            ensure_ventas_mensuales_licenciatarios_report()
            report = ReportDefinition.objects.filter(filters).first()
        if not report and slug == "ventas-marca-superart":
            from reports.services.ventas_marca_superart_seed import ensure_ventas_marca_superart_report

            ensure_ventas_marca_superart_report()
            report = ReportDefinition.objects.filter(filters).first()
        if not report and slug == "ventas-bom-docenas":
            from reports.services.ventas_bom_docenas_seed import ensure_ventas_bom_docenas_report

            ensure_ventas_bom_docenas_report()
            report = ReportDefinition.objects.filter(filters).first()
        if not report and slug == INVENTARIO_DEPOSITO_SLUG:
            from reports.services.inventario_deposito_seed import (
                ensure_inventario_deposito_report,
            )

            ensure_inventario_deposito_report()
            report = ReportDefinition.objects.filter(filters).first()
        if not report and slug == PEDIDOS_PENDIENTES_PRODUCCION_SLUG:
            from reports.services.pedidos_pendientes_produccion_seed import (
                ensure_pedidos_pendientes_produccion_report,
            )

            ensure_pedidos_pendientes_produccion_report()
            report = ReportDefinition.objects.filter(filters).first()
        if not report and slug == FABRICADOS_SUPERART_SLUG:
            from reports.services.fabricados_superart_seed import ensure_fabricados_superart_report

            ensure_fabricados_superart_report()
            report = ReportDefinition.objects.filter(filters).first()
        if not report and slug == COMPRAS_MARCA_SUPERART_SLUG:
            from reports.services.compras_marca_superart_seed import ensure_compras_marca_superart_report
            from reports.services.control_stock_mensual_seed import ensure_control_stock_mensual_report

            ensure_compras_marca_superart_report()
            ensure_control_stock_mensual_report()
            report = ReportDefinition.objects.filter(filters).first()
        if not report and slug == SALIDAS_MARCA_SUPERART_SLUG:
            from reports.services.salidas_marca_superart_seed import ensure_salidas_marca_superart_report

            ensure_salidas_marca_superart_report()
            report = ReportDefinition.objects.filter(filters).first()
        if not report:
            raise Http404("Report not found")
        if report.slug == self.DABRA_CONSOLIDADO_REMITOS_SLUG:
            if not DabraConsolidadoRemitosPermission().has_permission(self.request, self):
                raise Http404("Not authorized for DABRA consolidated report")
        elif report.slug == INVENTARIO_DEPOSITO_SLUG:
            if not user_can_access_inventario_deposito(self.request.user):
                raise Http404("Not authorized for inventario por depósito")
        elif report.slug == PEDIDOS_PENDIENTES_PRODUCCION_SLUG:
            if not user_can_access_pedidos_pendientes_produccion(self.request.user):
                raise Http404("Not authorized for pedidos pendientes producción")
        elif report.slug == FABRICADOS_SUPERART_SLUG:
            if not user_can_access_fabricados_superart(self.request.user):
                raise Http404("Not authorized for fabricados por superartículo")
        elif report.slug == COMPRAS_MARCA_SUPERART_SLUG:
            if not user_can_access_compras_marca_superart(self.request.user):
                raise Http404("Not authorized for compras por marca y SuperArtículo")
        elif report.slug == CONTROL_STOCK_MENSUAL_SLUG:
            if not user_can_access_control_stock_mensual(self.request.user):
                raise Http404("Not authorized for Control de Stock mensual")
        elif report.slug == SALIDAS_MARCA_SUPERART_SLUG:
            if not user_can_access_salidas_marca_superart(self.request.user):
                raise Http404("Not authorized for salidas por marca y SuperArtículo")
        elif report.slug == self.COMMAND_CENTER_SLUG:
            from reports.services.report_visibility import command_center_visible_for_user

            if not command_center_visible_for_user(
                self.request.user, empresa_id=empresa.id if empresa else None
            ):
                raise Http404("Not authorized for Command Center")
        elif report.is_operational() and not OperationalReportsPermission().has_permission(self.request, self):
            raise Http404("Not authorized for operational reports")
        elif report.is_managerial() and not ManagerialReportsPermission().has_permission(self.request, self):
            raise Http404("Not authorized for managerial reports")
        from reports.services.report_visibility import report_visible_for_user

        if not report_visible_for_user(report, self.request.user):
            raise Http404("Report not visible")
        return report

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        report = self.get_report()
        config = report.config or {}
        is_declarative = config.get("version") == "declarative-v1"
        context.update(
            {
                "page_title": report.name,
                "report": report,
                "widgets": report.widgets.all(),
                "dashboard_api_url": reverse("reports-api:reports-query"),
                "workspace_api_url": reverse("reports-api:reports-workspace"),
                "schema_api_url": reverse("reports-api:reports-schema", kwargs={"slug": report.slug}),
                "is_declarative": is_declarative,
                "can_builder": BuilderReportsPermission().has_permission(self.request, self),
                "report_config_for_script": config if isinstance(config, dict) else {},
                "mostrar_filtro_punto_venta": report.slug in SLUGS_VENTAS_CON_PUNTO_VENTA,
            }
        )
        if report.slug == self.CLIENTES_SIN_VENTAS_SLUG:
            es_gerencial = ManagerialReportsPermission().has_permission(self.request, self)
            context["clientes_sin_ventas_api_url"] = reverse(
                "reports-api:reports-clientes-sin-ventas-relay-gerencia"
                if es_gerencial
                else "reports-api:reports-clientes-sin-ventas-relay"
            )
            context["clientes_sin_ventas_scope"] = "gerencia" if es_gerencial else "operativo"
        if report.slug == self.COBRANZAS_VENDEDOR_SLUG:
            es_gerencial = ManagerialReportsPermission().has_permission(self.request, self)
            context["cobranzas_api_url"] = reverse(
                "reports-api:reports-cobranzas-vendedor-relay-gerencia"
                if es_gerencial
                else "reports-api:reports-cobranzas-vendedor-relay"
            )
            context["cobranzas_scope"] = "gerencia" if es_gerencial else "operativo"
        if report.slug == self.DABRA_CONSOLIDADO_REMITOS_SLUG:
            context["dabra_api_url"] = reverse("reports-api:reports-dabra-consolidado-remitos-relay")
            context["dabra_export_url"] = reverse("reports-api:reports-dabra-consolidado-remitos-relay-export")
        if report.slug == self.UTILIDAD_GERENCIAL_SLUG:
            es_gerencial = ManagerialReportsPermission().has_permission(self.request, self)
            context["utilidad_api_url"] = reverse(
                "reports-api:reports-utilidad-gerencial-relay-gerencia"
                if es_gerencial
                else "reports-api:reports-utilidad-gerencial-relay"
            )
            context["utilidad_scope"] = "gerencia" if es_gerencial else "operativo"
        if report.slug == self.EXECUTIVE_SLUG:
            context["executive_summary_api_url"] = reverse("reports-api:reports-executive-summary")
            context["sucursal_canal_api_url"] = reverse(
                "reports-api:reports-sucursal-canal-ejecutivo"
            )
            context["pv_canal_api_url"] = context["sucursal_canal_api_url"]
        if report.slug == self.COMMAND_CENTER_SLUG:
            from reports.services.executive_dashboard.area_visibility import (
                CC_AREA_LABELS,
                DETAIL_KEY_TO_AREA,
                filter_urls_by_areas,
                read_cc_areas_config,
                resolve_cc_areas_for_user,
            )
            from reports.services.executive_dashboard.base import mpr_modulo_activo

            mpr_active = mpr_modulo_activo()
            cc_areas = resolve_cc_areas_for_user(self.request.user, mpr_active=mpr_active)
            cc_areas_config = read_cc_areas_config()
            can_edit_cc_areas = user_has_full_access(self.request.user)

            context["command_center_api_url"] = reverse("reports-api:reports-executive-dashboard")
            context["command_center_areas_api_url"] = reverse(
                "reports-api:reports-executive-dashboard-areas"
            )
            context["command_center_filter_options_api_url"] = reverse(
                "reports-api:reports-executive-dashboard-filter-options"
            )
            context["executive_summary_api_url"] = (
                reverse("reports-api:reports-executive-summary")
                if cc_areas.get("ventas") and user_has_permission(self.request.user, "reports.view_managerial")
                else ""
            )
            context["executive_sales_page_url"] = reverse(
                "reports:dashboard_detail", kwargs={"slug": self.EXECUTIVE_SLUG}
            )
            context["cash_flow_waterfall_url"] = reverse(
                "reports:dashboard_detail", kwargs={"slug": "cash_flow_waterfall"}
            )
            context["mpr_module_active"] = mpr_active
            context["mpr_tablero_url"] = reverse("mpr:tablero") if mpr_active else ""
            context["cc_areas"] = cc_areas
            context["cc_areas_config"] = cc_areas_config
            context["cc_area_labels"] = CC_AREA_LABELS
            context["cc_tablero_options"] = [
                {"key": key, "label": CC_AREA_LABELS[key]}
                for key, enabled in cc_areas.items() if enabled
            ]
            context["can_edit_cc_areas"] = can_edit_cc_areas

            area_urls = {
                "resumen_general": reverse(
                    "reports-api:reports-executive-dashboard-resumen-v45"
                ),
                "ventas": reverse("reports-api:reports-executive-dashboard-comercial-ventas-v45"),
                "preparacion_pedidos": reverse(
                    "reports-api:reports-executive-dashboard-preparacion-v45"
                ),
                "inventario": reverse(
                    "reports-api:reports-executive-dashboard-stock-v45"
                ),
                "compras": reverse("reports-api:reports-executive-dashboard-compras-resumen"),
                "financiero": reverse(
                    "reports-api:reports-executive-dashboard-financiero-v45"
                ),
                "gestion_contable": reverse(
                    "reports-api:reports-executive-dashboard-gestion-contable-v45"
                ),
                "impositivo": reverse(
                    "reports-api:reports-executive-dashboard-impositivo-v45"
                ),
                "libros_contables": reverse(
                    "reports-api:reports-executive-dashboard-libros-v45"
                ),
                "logistica": reverse(
                    "reports-api:reports-executive-dashboard-logistica-v45"
                ),
                "gastos": reverse(
                    "reports-api:reports-executive-dashboard-gastos-v45"
                ),
                "cruzados": reverse(
                    "reports-api:reports-executive-dashboard-cruzados-resumen"
                ),
                "tesoreria": reverse(
                    "reports-api:reports-executive-dashboard-tesoreria-resumen"
                ),
                "ventas_cobros": reverse(
                    "reports-api:reports-executive-dashboard-ventas-cobros-resumen"
                ),
            }
            if mpr_active and cc_areas.get("manufactura"):
                area_urls["manufactura"] = reverse(
                    "reports-api:reports-executive-dashboard-manufactura-resumen"
                )
            context["area_urls"] = filter_urls_by_areas(area_urls, cc_areas)
            context["tesoreria_banco_api_url"] = (
                reverse("reports-api:reports-executive-dashboard-tesoreria-banco-resumen")
                if cc_areas.get("tesoreria")
                else ""
            )
            detail_urls = {
                "resumen_v45": reverse(
                    "reports-api:reports-executive-dashboard-resumen-v45-detail"
                ),
                "comercial_v45": reverse(
                    "reports-api:reports-executive-dashboard-comercial-ventas-v45-detalle"
                ),
                "stock_v45": reverse(
                    "reports-api:reports-executive-dashboard-stock-v45-detalle"
                ),
                "preparacion_v45": reverse(
                    "reports-api:reports-executive-dashboard-preparacion-v45-detail"
                ),
                "compras_v45": reverse(
                    "reports-api:reports-executive-dashboard-compras-v45-detail"
                ),
                "financiero_v45": reverse(
                    "reports-api:reports-executive-dashboard-financiero-v45-detail"
                ),
                "libros_v45": reverse(
                    "reports-api:reports-executive-dashboard-libros-v45-detail"
                ),
                "gastos_v45": reverse(
                    "reports-api:reports-executive-dashboard-gastos-v45-detail"
                ),
                "contable_v45": reverse(
                    "reports-api:reports-executive-dashboard-gestion-contable-v45-detail"
                ),
                "impositivo_v45": reverse(
                    "reports-api:reports-executive-dashboard-impositivo-v45-detail"
                ),
                "logistica_v45": reverse(
                    "reports-api:reports-executive-dashboard-logistica-v45-detail"
                ),
                "pedidos_pendientes": reverse(
                    "reports-api:reports-executive-dashboard-ventas-pedidos-pendientes"
                ),
                "remitos_nf": reverse(
                    "reports-api:reports-executive-dashboard-ventas-remitos-nf"
                ),
                "backorder": reverse(
                    "reports-api:reports-executive-dashboard-cruzados-backorder"
                ),
                "existencias": reverse(
                    "reports-api:reports-executive-dashboard-inventario-existencias"
                ),
                "cobros_detalle": reverse(
                    "reports-api:reports-executive-dashboard-ventas-cobros-detalle"
                ),
                "movimientos_caja": reverse(
                    "reports-api:reports-executive-dashboard-tesoreria-movimientos-caja"
                ),
                "ventas_marcas_mensual": reverse(
                    "reports:dashboard_detail", kwargs={"slug": "ventas-marcas-mensual"}
                ),
            }
            context["detail_urls"] = filter_urls_by_areas(
                detail_urls, cc_areas, key_to_area=DETAIL_KEY_TO_AREA
            )
        if report.slug == "ventas-marcas-mensual":
            context["can_edit_vmm_preset"] = user_has_full_access(self.request.user)
            context["vmm_preset_hombre_api_url"] = reverse(
                "reports-api:reports-vmm-preset-hombre"
            )
        if report.slug == "ventas-mensuales-licenciatarios":
            context["can_edit_licenciatarios_match"] = user_has_full_access(
                self.request.user
            )
            context["can_edit_licenciatarios_superart"] = user_has_permission(
                self.request.user,
                "reports.licenciatarios_clasificar_superart",
            )
            context["licenciatarios_matches_api_url"] = reverse(
                "reports-api:reports-licenciatarios-client-matches"
            )
            context["licenciatarios_anet_clients_api_url"] = reverse(
                "reports-api:reports-licenciatarios-anet-clients"
            )
            context["licenciatarios_superart_qa_api_url"] = reverse(
                "reports-api:reports-licenciatarios-superart-qa"
            )
        if report.slug == INVENTARIO_DEPOSITO_SLUG:
            from datetime import date

            context["dashboard_api_url"] = reverse("reports-api:reports-query")
            context["export_api_url"] = reverse("reports-api:reports-export")
            context["filters_api_url"] = reverse("reports-api:reports-filters")
            context["fecha_corte_iso"] = date.today().isoformat()
            context["fecha_corte_display"] = date.today().strftime("%d/%m/%Y")
        if report.slug == CONTROL_STOCK_MENSUAL_SLUG:
            from datetime import date as _date
            from mpr.services_fabricados_superart import opciones_meses_selector

            _hoy = _date.today()
            context["csm_opciones_meses"] = opciones_meses_selector(cantidad=36, hoy=_hoy)
            context["csm_default_mes_desde"] = f"{_hoy.year:04d}-01"
            context["csm_default_mes_hasta"] = f"{_hoy.year:04d}-{_hoy.month:02d}"
        return context


class ReportsWorkspaceView(ReportsLoginRequiredMixin, TemplateView):
    """Dashboard en formato workspace con múltiples reportes guardados."""

    template_name = "reports/workspace.html"

    def get_workspace_items(self):
        user = self.request.user
        empresa = getattr(user, "empresa_activa", None)
        workspace = get_workspace_for_user(user, empresa)
        if not workspace:
            return []
        return list(workspace.items or [])

    def _is_mobile(self) -> bool:
        user_agent = (self.request.META.get("HTTP_USER_AGENT") or "").lower()
        mobile_tokens = ("iphone", "android", "ipad", "mobile", "opera mini", "mobile safari")
        return any(token in user_agent for token in mobile_tokens)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(
            {
                "page_title": _("Workspace de reportes"),
                "dashboard_api_url": reverse("reports-api:reports-query"),
                "workspace_api_url": reverse("reports-api:reports-workspace"),
                "workspace_count": len(self.get_workspace_items()),
                "workspace_is_mobile": self._is_mobile(),
            }
        )
        return context


class ReportBuilderListView(ReportsLoginRequiredMixin, TemplateView):
    """Lista de reportes editables en el Builder."""

    template_name = "reports/builder_list.html"

    def dispatch(self, request, *args, **kwargs):
        # Verificar permiso de builder
        if not BuilderReportsPermission().has_permission(request, self):
            from django.http import HttpResponseForbidden
            return HttpResponseForbidden("No tiene permiso para acceder al Report Builder.")
        return super().dispatch(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        empresa = getattr(self.request.user, "empresa_activa", None)
        empresa_id = empresa.id if empresa else None
        
        # Obtener todos los reportes (declarativos y legacy)
        from django.db.models import Q
        filters = Q(is_active=True)
        if empresa_id:
            filters &= Q(empresa__isnull=True) | Q(empresa_id=empresa_id)
        else:
            filters &= Q(empresa__isnull=True)
        
        all_reports = ReportDefinition.objects.filter(filters).order_by("name")
        
        # Separar declarativos y legacy
        declarative_reports = [r for r in all_reports if r.config and r.config.get("version") == "declarative-v1"]
        legacy_reports = [r for r in all_reports if not (r.config and r.config.get("version") == "declarative-v1")]
        builder_hybrid_count = sum(1 for r in all_reports if r.slug in BUILDER_HYBRID_SLUGS)
        declarative_tab_count = len(declarative_reports) + builder_hybrid_count

        context.update(
            {
                "page_title": _("Report Builder"),
                "reports": all_reports,  # Todos los reportes para mostrar en la tabla
                "declarative_reports": declarative_reports,
                "legacy_reports": legacy_reports,
                "builder_hybrid_slugs": BUILDER_HYBRID_SLUGS,
                "declarative_tab_count": declarative_tab_count,
                "builder_api_url": reverse("reports-api:reports-builder-config", kwargs={"slug": "placeholder"}).replace("placeholder", ""),
                "builder_templates_api_url": reverse("reports-api:reports-builder-templates"),
            }
        )
        return context


class DataMapView(ReportsLoginRequiredMixin, TemplateView):
    """Vista del mapa visual de datos de la base de datos."""

    template_name = "reports/data_map.html"

    def dispatch(self, request, *args, **kwargs):
        # Verificar permiso de builder
        if not BuilderReportsPermission().has_permission(request, self):
            from django.http import HttpResponseForbidden
            return HttpResponseForbidden("No tiene permiso para acceder al Mapa de Datos.")
        return super().dispatch(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(
            {
                "page_title": _("Mapa de Datos"),
                "data_map_api_url": reverse("reports-api:reports-data-map"),
            }
        )
        return context


class ReportBuilderDetailView(ReportsLoginRequiredMixin, TemplateView):
    """Vista de edición de un reporte en el Builder."""

    template_name = "reports/builder_detail.html"

    def dispatch(self, request, *args, **kwargs):
        # Verificar permiso de builder
        if not BuilderReportsPermission().has_permission(request, self):
            from django.http import HttpResponseForbidden
            return HttpResponseForbidden("No tiene permiso para acceder al Report Builder.")
        return super().dispatch(request, *args, **kwargs)

    def get_report(self) -> ReportDefinition:
        slug = self.kwargs.get("slug")
        
        # IMPORTANTE: Solo crear nuevo reporte si el slug es exactamente "new"
        # No confundir con slugs como "nuevo_reporte" que son reportes existentes
        if slug == "new":
            empresa = getattr(self.request.user, "empresa_activa", None)
            # Crear un nuevo reporte con valores por defecto
            report = ReportDefinition(
                name="Nuevo Reporte",
                slug="nuevo-reporte",  # Slug temporal, se actualizará cuando se guarde
                category="operational",
                config={
                    "version": "declarative-v1",
                    "metrics": [],
                    "dimensions": [],
                    "datasource": "",
                },
                refresh_interval="daily",
                is_active=True,
                empresa=empresa,
            )
            # No guardar aún, se guardará cuando el usuario guarde en el builder
            return report
        
        # Buscar reporte existente
        empresa = getattr(self.request.user, "empresa_activa", None)
        filters = Q(slug=slug, is_active=True)
        if empresa:
            filters &= Q(empresa__isnull=True) | Q(empresa=empresa)
        else:
            filters &= Q(empresa__isnull=True)
        
        report = ReportDefinition.objects.filter(filters).first()
        if not report:
            # Log para depuración
            import logging
            logger = logging.getLogger(__name__)
            logger.warning(f"Reporte no encontrado: slug='{slug}', empresa={empresa.id if empresa else None}")
            # Intentar búsqueda sin filtro de empresa para debug
            report_fallback = ReportDefinition.objects.filter(slug=slug, is_active=True).first()
            if report_fallback:
                logger.warning(f"Reporte encontrado sin filtro de empresa: slug='{slug}', empresa_db={report_fallback.empresa.id if report_fallback.empresa else None}")
            # Intentar buscar por slug alternativo (con guiones en lugar de guiones bajos o viceversa)
            # Esto ayuda cuando el slug cambió pero la URL sigue usando el antiguo
            slug_alt = slug.replace('_', '-') if '_' in slug else slug.replace('-', '_')
            if slug_alt != slug:
                report_alt = ReportDefinition.objects.filter(filters & Q(slug=slug_alt)).first()
                if report_alt:
                    logger.info(f"Reporte encontrado con slug alternativo: '{slug}' -> '{slug_alt}'")
                    # Redirigir al slug correcto sería ideal, pero por ahora retornamos el reporte
                    # para que la página funcione
                    return report_alt
            raise Http404(f"Report not found with slug: {slug}")
        return report

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        slug = self.kwargs.get("slug")
        
        # IMPORTANTE: Determinar si es nuevo ANTES de llamar a get_report()
        # para evitar confusión con slugs como "nuevo_reporte"
        is_new = slug == "new"
        
        report = self.get_report()
        config = report.config or {}
        is_declarative = config.get("version") == "declarative-v1"
        
        # Para reportes nuevos, usar "new" como slug en las URLs de la API
        api_slug = "new" if is_new else report.slug
        
        context.update(
            {
                "page_title": f"Builder: {report.name}" if not is_new else "Builder: Nuevo Reporte",
                "report": report,
                "is_declarative": is_declarative,
                "is_new": is_new,
                "builder_config_api_url": reverse("reports-api:reports-builder-config", kwargs={"slug": api_slug}),
                "builder_preview_api_url": reverse("reports-api:reports-builder-preview", kwargs={"slug": api_slug}),
                "builder_widgets_api_url": reverse("reports-api:reports-builder-widgets", kwargs={"slug": api_slug}),
                "schema_api_url": reverse("reports-api:reports-schema", kwargs={"slug": api_slug}) if not is_new else None,
                "builder_datasources_api_url": reverse("reports-api:reports-builder-datasources"),
            }
        )
        return context



def manual_usuario_view(request):
    """Manual de usuario Informes/Reports (HTML estático). Solo requiere sesión activa."""
    from pathlib import Path

    from django.http import FileResponse, Http404

    if "user" not in request.session or not request.session.get("user"):
        return redirect("login:login")
    manual_path = (
        Path(__file__).resolve().parent
        / "static"
        / "reports"
        / "manuales"
        / "manual_usuario_reportes.html"
    )
    if not manual_path.is_file():
        raise Http404("Manual de usuario Informes no encontrado.")
    return FileResponse(
        manual_path.open("rb"),
        content_type="text/html; charset=utf-8",
    )
