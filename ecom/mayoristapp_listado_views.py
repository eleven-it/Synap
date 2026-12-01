"""
Vista genérica de listados mayoristapp (F1/F2).
"""

from __future__ import annotations

import json
import csv
import re
from datetime import timedelta
from decimal import Decimal

from django.http import Http404, HttpResponse, HttpResponseForbidden
from django.core.paginator import Paginator
from django.urls import reverse
from django.views import View
from django.views.generic import TemplateView
from django.utils import timezone
from core.mysql_pool import mysql_cursor
from core.report_pdf import get_empresa_para_reporte

from ecom.mayoristapp_listado_config import (
    MAYORISTAPP_LISTADOS,
    PORTAL_CLIENTE_LISTADOS,
)
from ecom.mayoristapp_web_views import MayoristappWebSessionMixin
from ecom.services.cliente_relay import cliente_accesible_por_sesion
from ecom.services.mayoristapp_session import leer_cliente_seleccionado, leer_idcliente_mayoristapp
from ecom.services.viajantes_opciones import opciones_viajantes_para_filtro
from ecom.services.cartera_reportes_pdf import generar_pdf_cartera
from ecom.services.comprobantes_no_cancelados_relay import listar_no_cancelados_relay
from ecom.services.ctacte_relay import listar_movimientos_ctacte_relay
from ecom.services.cartera_saldos import listar_saldos_clientes
from ecom.services.comprobante_cliente_pdf import TIPOS_PDF, obtener_comprobante_cliente, generar_pdf_comprobante_cliente
from ecom.services.comprobantes_cartera import GRUPOS, listar_comprobantes_cartera, obtener_referencia_comprobante
from ecom.services.pedido_comprobante_pdf import generar_pedido_pdf, generar_presupuesto_pdf


class ListadoMayoristappView(MayoristappWebSessionMixin, TemplateView):
    """Shell reutilizable para listados POST/GET sobre relays existentes."""

    template_name = "ecom/listado_mayoristapp.html"
    listado_slug: str = ""

    def _config(self) -> dict:
        cfg = MAYORISTAPP_LISTADOS.get(self.listado_slug)
        if not cfg:
            raise Http404("Listado no configurado.")
        return cfg

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        cfg = self._config()
        sess_user = self.request.session.get("user") or {}
        base = str(sess_user.get("base_empresa") or "").strip()

        viajantes = {"opciones": [], "valor_por_defecto": "todos", "mostrar_opcion_todos": True}
        try:
            viajantes = opciones_viajantes_para_filtro(base, sess_user)
        except Exception:
            pass

        usa_manual = str(self.request.session.get("usa_id_manual") or "").strip().lower() in (
            "si",
            "sí",
            "1",
            "true",
        )

        api_path = reverse(cfg["api_url_name"])
        query = (cfg.get("api_query") or "").strip()
        api_url = f"{api_path}?{query}" if query else api_path

        sugerencias_url = ""
        sug_name = cfg.get("sugerencias_url_name")
        if sug_name:
            sug_path = reverse(sug_name)
            sug_query = (cfg.get("sugerencias_query") or "ajax=1").strip()
            sugerencias_url = f"{sug_path}?{sug_query}"

        context.update(
            {
                "page_title": cfg["title"],
                "listado_title": cfg["title"],
                "listado_subtitle": cfg.get("subtitle") or "",
                "listado_api_url": api_url,
                "listado_api_method": cfg.get("api_method") or "POST",
                "listado_payload_base": json.dumps(cfg.get("payload_base") or {}),
                "listado_results_key": cfg.get("results_key") or "filas",
                "listado_columns": json.dumps(cfg.get("columns") or []),
                "listado_slug": self.listado_slug,
                "listado_pdf_url": reverse("ecom:mayoristapp_cartera_pdf", args=[self.listado_slug])
                if cfg.get("portal_cliente") and self.listado_slug in ("cuenta-corriente", "no-cancelados") else "",
                "show_vendedor_filter": cfg.get("filter_mode") != "promociones"
                and not cfg.get("portal_cliente"),
                "show_comprobante_filters": cfg.get("filter_mode") != "promociones",
                "filter_mode": cfg.get("filter_mode") or "comprobantes",
                "busca_tipo_label": cfg.get("busca_tipo_label") or "Tipo",
                "viajantes_opciones": viajantes.get("opciones") or [],
                "filtra_vendedor_default": viajantes.get("valor_por_defecto") or "todos",
                "usa_id_manual_cliente": usa_manual,
                "sugerencias_api_url": sugerencias_url,
                "sugerencias_results_key": cfg.get("sugerencias_results_key") or "sugerencias",
                "pedidos_acciones": bool(cfg.get("pedidos_acciones")),
                "pedidos_urls_json": json.dumps(
                    {
                        "detalle_tpl": reverse("ecom:mayoristapp_venta") + "?cod_mov=0",
                        "preview_tpl": reverse(
                            "ecom:mayoristapp_carrito_desde_pedido_preview", args=[0]
                        ),
                        "cargar_desde_pedido": reverse("ecom:mayoristapp_carrito_desde_pedido"),
                        "compra": reverse("ecom:mayoristapp_venta"),
                    }
                )
                if cfg.get("pedidos_acciones")
                else "",
                "es_cliente_portal": bool(cfg.get("portal_cliente")),
                "detalle_comprobante": bool(
                    cfg.get("portal_cliente") and self.listado_slug in ("cuenta-corriente", "no-cancelados")
                ),
                "comprobante_pdf_url": reverse("ecom:mayoristapp_comprobante_cliente_pdf"),
            }
        )
        if cfg.get("portal_cliente") and self.listado_slug in ("cuenta-corriente", "no-cancelados"):
            try:
                empresa_reporte = get_empresa_para_reporte(base)
            except Exception:
                empresa_reporte = {}
            cliente_guardado = leer_cliente_seleccionado(self.request)
            cliente = cliente_guardado[0] if isinstance(cliente_guardado, list) and cliente_guardado else cliente_guardado
            cliente = cliente if isinstance(cliente, dict) else {}
            codigo = cliente.get("Codigo") or leer_idcliente_mayoristapp(self.request)
            nombre = cliente.get("cliente") or cliente.get("nombre_cliente") or "Cliente seleccionado"
            domicilios = (self.request.session.get("mayoristapp") or {}).get("domicilios_cliente") or []
            primer_domicilio = domicilios[0] if domicilios and isinstance(domicilios[0], dict) else {}
            domicilio_texto = " ".join(str(primer_domicilio.get(campo) or "") for campo in (
                "Calle", "NroCalle", "Dpto", "NombreDistrito", "Provincia"
            )).strip()
            reporte = "cobrar" if self.listado_slug == "no-cancelados" else "ctacte"
            context.update({
                "cliente_reporte_nombre": nombre,
                "cliente_reporte_codigo": codigo,
                "cliente_reporte_cuit": cliente.get("CUIT") or "",
                "cliente_reporte_domicilio": domicilio_texto,
                "empresa_reporte_nombre": empresa_reporte.get("razon_social") or "",
                "empresa_reporte_cuit": empresa_reporte.get("cuit_formateado") or "",
                "cliente_reporte_cambiar_url": f"{reverse('ecom:mayoristapp_cobranzas_cartera')}?reporte={reporte}",
                "cliente_reporte_buscar_api": f"{reverse('ecom:mayoristapp_clientes_buscar')}?cartera=1",
                "cliente_reporte_seleccionar_api": reverse('ecom:mayoristapp_clientes_seleccionar'),
                "cliente_reporte_seleccionado_api": reverse('ecom:mayoristapp_clientes_seleccionado'),
                "cliente_reporte_url": self.request.path,
                "listado_empty_message": (
                    "Este cliente no tiene comprobantes pendientes de cobro."
                    if reporte == "cobrar" else "Este cliente no tiene movimientos en cuenta corriente."
                ),
            })
        return context


class PortalClienteListadoView(ListadoMayoristappView):
    """Listados F2 con scope idcliente en sesión."""

    listado_slug: str = ""

    def _config(self) -> dict:
        cfg = PORTAL_CLIENTE_LISTADOS.get(self.listado_slug)
        if not cfg:
            raise Http404("Listado portal no configurado.")
        return cfg

    def dispatch(self, request, *args, **kwargs):
        sess = request.session.get("user") or {}
        bag = request.session.get("mayoristapp") or {}
        idc = sess.get("idcliente") or bag.get("idcliente")
        if not idc:
            from django.contrib import messages
            from django.shortcuts import redirect

            messages.warning(
                request,
                "Seleccione un cliente en el portal para acceder a esta pantalla.",
            )
            return redirect("ecom:mayoristapp_clientes")
        base = str(sess.get("base_empresa") or "").strip()
        if base and not cliente_accesible_por_sesion(base, idc, sess, solo_cartera=True):
            from django.contrib import messages
            from django.shortcuts import redirect
            from ecom.services.mayoristapp_session import limpiar_cliente_seleccion_mayoristapp

            limpiar_cliente_seleccion_mayoristapp(request)
            messages.warning(request, "El cliente ya no pertenece a tu cartera.")
            return redirect("ecom:mayoristapp_cobranzas_cartera")
        return super().dispatch(request, *args, **kwargs)


class ClientesMayoristappView(MayoristappWebSessionMixin, TemplateView):
    """Paridad ``listado-clientes.php`` — búsqueda y selección de cliente."""

    template_name = "ecom/clientes_mayoristapp.html"

    def get_context_data(self, **kwargs):
        from ecom.permissions import _user_has_perm
        context = super().get_context_data(**kwargs)
        sess_user = self.request.session.get("user") or {}
        es_cliente = str(sess_user.get("tipousuario") or "").strip().lower() == "cliente"
        vista = "lista"
        codigo = ""
        if type(self) is ClientesMayoristappView:
            vista = str(self.request.GET.get("vista") or "lista").strip().lower()
            if vista not in ("lista", "cliente", "sucursales", "sucursal"):
                raise Http404("Pantalla de clientes no disponible.")
            codigo = str(self.request.GET.get("cliente") or "").strip()
            if vista in ("sucursales", "sucursal") and not codigo.isdecimal():
                raise Http404("Seleccioná un cliente de la cartera.")
            if codigo and not codigo.isdecimal():
                raise Http404("Cliente inválido.")
            if codigo and not cliente_accesible_por_sesion(
                str(sess_user.get("base_empresa") or ""), int(codigo), sess_user, solo_cartera=True
            ):
                raise Http404("Cliente fuera de tu cartera.")
            if vista != "lista" and es_cliente:
                raise Http404("Pantalla no disponible.")
        context.update(
            {
                "page_title": "Listado de clientes",
                "clientes_buscar_api": reverse("ecom:mayoristapp_clientes_buscar"),
                "clientes_seleccionar_api": reverse("ecom:mayoristapp_clientes_seleccionar"),
                "clientes_seleccionado_api": reverse("ecom:mayoristapp_clientes_seleccionado"),
                "clientes_transporte_api": reverse("ecom:mayoristapp_clientes_transporte"),
                "clientes_rapido_api": reverse("ecom:mayoristapp_clientes_rapido"),
                "puede_crear_cliente": not es_cliente and _user_has_perm(self.request, "clientes.crear"),
                "puede_editar_cliente": not es_cliente and (_user_has_perm(self.request, "clientes.editar") or _user_has_perm(self.request, "ecom.clientes.editar")),
                "puede_editar_identidad_cliente": str(sess_user.get("permiso_alta_cliente") or "").strip().lower() in ("si", "sí", "1", "true"),
                "puede_editar_transporte": not es_cliente,
                "clientes_vista": vista,
                "cliente_edit_codigo": codigo,
                "cliente_domicilio_editar": str(self.request.GET.get("domicilio") or "").strip(),
            }
        )
        if vista == "cliente" and not codigo and not context["puede_crear_cliente"]:
            raise Http404("Sin permiso para crear clientes.")
        if vista == "cliente" and codigo and not context["puede_editar_cliente"]:
            raise Http404("Sin permiso para editar clientes.")
        if vista in ("sucursales", "sucursal") and not context["puede_editar_cliente"]:
            raise Http404("Sin permiso para gestionar sucursales.")
        if vista == "cliente":
            context["page_title"] = f"Editar cliente #{codigo}" if codigo else "Nuevo cliente"
        elif vista in ("sucursales", "sucursal"):
            context["page_title"] = f"Sucursales del cliente #{codigo}"
        if not es_cliente and type(self) is ClientesMayoristappView and vista == "lista":
            base = str(sess_user.get("base_empresa") or "").strip()
            cartera = listar_saldos_clientes(base, sess_user)
            codigo = str(self.request.GET.get("cliente") or "").strip()
            if codigo.isdecimal():
                cartera = [fila for fila in cartera if str(fila["codigo"]) == codigo]
            context["clientes_cartera_pagina"] = Paginator(cartera, 50).get_page(
                self.request.GET.get("pagina") or 1
            )
            context["clientes_cartera_codigo"] = codigo if codigo.isdecimal() else ""
            context["clientes_cartera_total"] = len(cartera)
        return context


class CobranzasCarteraMayoristappView(ClientesMayoristappView):
    """Selección de un cliente de la cartera para consultar saldos y comprobantes."""

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        reporte = self.request.GET.get("reporte", "")
        destinos = {
            "cobrar": ("Comprobantes a cobrar por cliente", "ecom:mayoristapp_portal_no_cancelados"),
            "ctacte": ("Cuenta corriente por cliente", "ecom:mayoristapp_portal_cuenta_corriente"),
        }
        context["page_title"] = destinos.get(reporte, ("Cobranzas de cartera", ""))[0]
        context["page_intro"] = "Elegí un cliente de tu cartera para consultar el reporte."
        context["reporte_destino"] = reporte if reporte in destinos else ""
        context["reporte_url"] = reverse(destinos[reporte][1]) if reporte in destinos else ""
        context["clientes_buscar_api"] = f"{context['clientes_buscar_api']}?cartera=1"
        return context


class SaldosClientesMayoristappView(MayoristappWebSessionMixin, TemplateView):
    """Listado de saldos actuales, limitado a la cartera visible del usuario."""

    template_name = "ecom/saldos_clientes_mayoristapp.html"

    def _filas(self):
        sess_user = self.request.session.get("user") or {}
        base = str(sess_user.get("base_empresa") or "").strip()
        filas = listar_saldos_clientes(base, sess_user)
        buscar = str(self.request.GET.get("q") or "").strip().casefold()
        if buscar:
            filas = [f for f in filas if buscar in f["nombre"].casefold()
                     or buscar in str(f["codigo"]) or buscar in f["cuit"].casefold()]
        return filas

    def get(self, request, *args, **kwargs):
        if request.GET.get("formato") == "csv":
            filas = self._filas()
            resp = HttpResponse(content_type="text/csv; charset=utf-8")
            resp["Content-Disposition"] = 'attachment; filename="saldos_clientes.csv"'
            resp.write("\ufeff")
            writer = csv.writer(resp, delimiter=";")
            writer.writerow(["Código", "Cliente", "CUIT", "Vendedor", "Saldo"])
            for fila in filas:
                writer.writerow([fila["codigo"], fila["nombre"], fila["cuit"],
                                 fila["vendedor"], f'{fila["saldo"]:.2f}'.replace(".", ",")])
            writer.writerow(["", "TOTAL GENERAL", "", "",
                             f'{sum((f["saldo"] for f in filas), Decimal("0")):.2f}'.replace(".", ",")])
            return resp
        return super().get(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        filas = self._filas()
        context.update({
            "page_title": "Saldos de clientes",
            "filas": filas,
            "buscar": str(self.request.GET.get("q") or "").strip(),
            "cantidad": len(filas),
            "saldo_total": sum((f["saldo"] for f in filas), Decimal("0")),
        })
        return context


class CarteraReportePDFView(MayoristappWebSessionMixin, View):
    """Entrega un PDF real limitado al cliente seleccionado y a la cartera del vendedor."""

    def get(self, request, slug):
        if slug not in ("cuenta-corriente", "no-cancelados"):
            raise Http404("Reporte no disponible.")
        sess = request.session.get("user") or {}
        base = str(sess.get("base_empresa") or "").strip()
        idc = leer_idcliente_mayoristapp(request)
        if not idc or not cliente_accesible_por_sesion(base, idc, sess, solo_cartera=True):
            return HttpResponseForbidden("Cliente fuera de tu cartera.")
        filtros = {clave: request.GET.get(clave, "") for clave in
                   ("campoBusca", "fechaDesde", "fechaHasta", "numeroComp")}
        if slug == "no-cancelados":
            filtros["solo_cobranzas"] = True
            resultado = listar_no_cancelados_relay(base, filtros, idc, limit=5000)
            filas = resultado["filas"]
            saldo = resultado["saldo_al_dia"]
        else:
            filtros["limit"] = 2000
            filas = listar_movimientos_ctacte_relay(base, filtros, idc, limit=2000)
            saldo = filas[0].get("saldo") if filas else 0
        cliente_guardado = leer_cliente_seleccionado(request)
        cliente_raw = cliente_guardado[0] if isinstance(cliente_guardado, list) and cliente_guardado else cliente_guardado
        cliente_raw = cliente_raw if isinstance(cliente_raw, dict) else {}
        domicilios = (request.session.get("mayoristapp") or {}).get("domicilios_cliente") or []
        domicilio = domicilios[0] if domicilios and isinstance(domicilios[0], dict) else {}
        cliente = {
            "nombre": cliente_raw.get("cliente") or cliente_raw.get("nombre_cliente") or "Cliente seleccionado",
            "codigo": cliente_raw.get("Codigo") or idc,
            "cuit": cliente_raw.get("CUIT") or "",
            "domicilio": " ".join(str(domicilio.get(c) or "") for c in
                                   ("Calle", "NroCalle", "Dpto", "NombreDistrito", "Provincia")).strip(),
        }
        pdf = generar_pdf_cartera(slug, filas, get_empresa_para_reporte(base), cliente, filtros, saldo)
        respuesta = HttpResponse(pdf, content_type="application/pdf")
        respuesta["Content-Disposition"] = f'inline; filename="{slug}-{idc}.pdf"'
        return respuesta


class ComprobanteClientePDFView(MayoristappWebSessionMixin, View):
    """Descarga el comprobante real del cliente activo dentro de la cartera."""

    def get(self, request):
        tipo = str(request.GET.get("tipo") or "").strip().upper()
        numero = str(request.GET.get("numero") or "").strip()
        if tipo not in TIPOS_PDF or not re.fullmatch(r"[A-Za-z0-9-]{1,60}", numero):
            raise Http404("Comprobante no disponible.")
        sess = request.session.get("user") or {}
        base = str(sess.get("base_empresa") or "").strip()
        idc = leer_idcliente_mayoristapp(request)
        if not base or not idc or not cliente_accesible_por_sesion(base, idc, sess, solo_cartera=True):
            return HttpResponseForbidden("Cliente fuera de tu cartera.")
        datos = obtener_comprobante_cliente(base, idc, tipo, numero)
        if not datos:
            raise Http404("Comprobante no encontrado.")
        cliente_guardado = leer_cliente_seleccionado(request)
        raw = cliente_guardado[0] if isinstance(cliente_guardado, list) and cliente_guardado else cliente_guardado
        raw = raw if isinstance(raw, dict) else {}
        domicilios = (request.session.get("mayoristapp") or {}).get("domicilios_cliente") or []
        domicilio = domicilios[0] if domicilios and isinstance(domicilios[0], dict) else {}
        cliente = {
            "nombre": raw.get("cliente") or raw.get("nombre_cliente") or "Cliente seleccionado",
            "codigo": raw.get("Codigo") or idc,
            "cuit": raw.get("CUIT") or "",
            "domicilio": " ".join(str(domicilio.get(c) or "") for c in
                                   ("Calle", "NroCalle", "Dpto", "NombreDistrito", "Provincia")).strip(),
        }
        pdf = generar_pdf_comprobante_cliente(tipo, numero, datos, get_empresa_para_reporte(base), cliente)
        resp = HttpResponse(pdf, content_type="application/pdf")
        resp["Content-Disposition"] = f'inline; filename="{tipo}-{numero}.pdf"'
        return resp


def _puede_ver_comprobantes(request):
    from ecom.permissions import _user_has_perm
    return any(_user_has_perm(request, permiso) for permiso in
               ("ecom.comprobantes.ver", "ecom.pedidos.ver", "ecom.ctacte.ver"))


class ComprobantesCarteraView(MayoristappWebSessionMixin, TemplateView):
    """Documentos comerciales y fiscales de clientes de la cartera."""

    template_name = "ecom/comprobantes_cartera.html"

    def dispatch(self, request, *args, **kwargs):
        if getattr(request.user, "is_authenticated", False) and not _puede_ver_comprobantes(request):
            return HttpResponseForbidden("Sin permiso para consultar comprobantes.")
        return super().dispatch(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        sess = self.request.session.get("user") or {}
        filtros = {key: str(self.request.GET.get(key) or "").strip() for key in
                   ("tipo", "desde", "hasta", "cliente", "numero")}
        if "desde" not in self.request.GET and "hasta" not in self.request.GET:
            hoy = timezone.localdate()
            filtros["desde"] = (hoy - timedelta(days=92)).isoformat()
            filtros["hasta"] = hoy.isoformat()
        pagina_raw = str(self.request.GET.get("pagina") or "1")
        pagina = max(1, min(int(pagina_raw), 1000)) if pagina_raw.isdecimal() else 1
        try:
            filas, siguiente = listar_comprobantes_cartera(
                str(sess.get("base_empresa") or ""), sess, filtros, pagina=pagina
            )
            error = ""
        except (ValueError, TypeError) as exc:
            filas, siguiente, error = [], False, str(exc)
        context.update({
            "page_title": "Comprobantes",
            "filtros": filtros,
            "grupos": ((key, label) for key, label in (
                ("todos", "Todos"), ("presupuestos", "Presupuestos"), ("pedidos", "Pedidos"),
                ("facturas", "Facturas"), ("notas-credito", "Notas de crédito"),
                ("recibos", "Recibos"), ("notas-debito", "Notas de débito"))),
            "filas": filas, "pagina": pagina,
            "siguiente": siguiente, "error": error,
        })
        return context


class ComprobanteCarteraPDFView(MayoristappWebSessionMixin, View):
    """PDF de un documento exacto, comprobando la cartera en cada descarga."""

    def get(self, request, origen, referencia):
        if not _puede_ver_comprobantes(request):
            return HttpResponseForbidden("Sin permiso para consultar comprobantes.")
        sess = request.session.get("user") or {}
        base = str(sess.get("base_empresa") or "")
        doc = obtener_referencia_comprobante(base, origen, referencia)
        if not doc:
            raise Http404("Comprobante no disponible.")
        cliente_id = doc["cliente_id"]
        if not cliente_accesible_por_sesion(base, cliente_id, sess, solo_cartera=True):
            return HttpResponseForbidden("Cliente fuera de tu cartera.")
        tipo, numero = str(doc["tipo"]), str(doc["numero"] or "")
        if origen == "comp_ped":
            usa_manual = str(request.session.get("usa_id_manual") or "").lower() in ("si", "sí", "true", "1")
            generar = generar_presupuesto_pdf if tipo == "PRE" else generar_pedido_pdf
            ok, error, pdf = generar(base, referencia, usa_id_manual=usa_manual)
            if not ok or not pdf:
                raise Http404(error or "PDF no disponible.")
        else:
            datos = obtener_comprobante_cliente(base, cliente_id, tipo, numero)
            if not datos:
                raise Http404("Comprobante no disponible.")
            with mysql_cursor(base, dict_cursor=True) as cursor:
                cursor.execute(
                    """SELECT c.nombre_cliente AS nombre, c.CUIT AS cuit,
                              CONCAT_WS(' ', d.Calle, d.NroCalle, d.Dpto) AS domicilio
                       FROM cliente c LEFT JOIN cliente_domicilio d
                         ON d.id_cliente = c.Codigo AND d.anulado = 'No'
                       WHERE c.Codigo = %s ORDER BY d.id_cliente_domicilio LIMIT 1""",
                    [cliente_id],
                )
                cliente = dict(cursor.fetchone() or {})
            cliente["codigo"] = cliente_id
            pdf = generar_pdf_comprobante_cliente(
                tipo, numero, datos, get_empresa_para_reporte(base), cliente
            )
        response = HttpResponse(pdf, content_type="application/pdf")
        response["Content-Disposition"] = f'inline; filename="{tipo}-{numero}.pdf"'
        return response


def listado_view_factory(slug: str, portal: bool = False):
    """Genera clase de vista para un slug de listado."""

    if portal:
        return type(
            f"Portal{slug.replace('-', '_').title()}View",
            (PortalClienteListadoView,),
            {"listado_slug": slug},
        )
    return type(
        f"Listado{slug.replace('-', '_').title()}View",
        (ListadoMayoristappView,),
        {"listado_slug": slug},
    )
