"""Tests completos del reporte «Compras de medias a Semi» (web, CSV, PWA mobile)."""
from __future__ import annotations

import csv
import io
import re
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from unittest.mock import MagicMock, patch

from django.template.loader import render_to_string
from django.test import RequestFactory, SimpleTestCase

from core.pwa_nivel_a import (
    MPR_MENU_ITEM_COMPRAS_MEDIAS_SEMI_PWA,
    MPR_MENU_ITEM_RESUMEN_DIARIO_PWA,
    filtrar_apps_menu_para_pwa_movil,
    filtrar_submenus_mpr_para_pwa_movil,
)
from core.views.views_general import (
    get_dashboard_home_visibility,
    resumen_diario_mpr_visible_en_pwa,
)
from mpr.reportes_charts import build_charts_produccion
from mpr.reportes_hub import (
    CSV_COLUMNAS,
    GRUPOS_REPORTES,
    PARTIALS,
    columnas_csv_para_modo,
    resolver_grupo_reporte,
    titulo_reporte,
)
from mpr.services import reporte_mpr_compras_medias_semi
from mpr.views import (
    ReportesMPRView,
    _agrupar_compras_semi_por_mes,
    _agrupar_resumen_por_anio,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


def _fake_mysql_cursor(respuestas_fetchall):
    """Cursor falso en memoria que registra SQL/params y devuelve filas en orden."""
    calls = []
    idx = {"i": 0}

    class _Cur:
        def execute(self, sql, params=None):
            calls.append((sql, list(params or [])))

        def fetchall(self):
            i = idx["i"]
            idx["i"] += 1
            return respuestas_fetchall[i] if i < len(respuestas_fetchall) else []

        def fetchone(self):
            rows = self.fetchall()
            return rows[0] if rows else None

    @contextmanager
    def _ctx(base_empresa, dict_cursor=True):
        yield _Cur()

    return _ctx, calls


def _mock_user(*permisos, admin=False):
    user = MagicMock()
    user.is_authenticated = True
    user.is_admin.return_value = admin
    user.tiene_permiso.side_effect = lambda p: admin or (p in permisos)
    user.empresa_activa = MagicMock(id=1, base_empresa="administranet")
    return user


def _menu_mpr(*, con_kpis=True, con_reportes=True):
    items_prod = []
    if con_kpis:
        items_prod.extend([
            {"label": "Tablero KPIs", "url": "/mpr/", "menu_item_id": "mpr_prod_kpis"},
            {"label": "Inventario", "url": "/mpr/inventario/", "menu_item_id": "mpr_prod_inventario"},
        ])
    submenus = []
    if items_prod:
        submenus.append({"seccion": "Producción", "items": items_prod})
    if con_reportes:
        submenus.append({
            "seccion": "Reportes",
            "items": [
                {"label": "Reportes MPR", "url": "/mpr/reportes/", "menu_item_id": "mpr_rep_reportes"},
            ],
        })
    return [{"id": "mpr", "name": "MPR", "submenus": submenus}]


def _req(path, params=None, *, mobile=False, user=None):
    req = RequestFactory().get(path, params or {})
    req.is_mobile = mobile
    req.user = user or _mock_user("mpr.ver")
    req.session = {}
    return req


class TestServicioComprasMediasSemi(SimpleTestCase):
    def test_base_vacia_retorna_estructura_vacia(self):
        r = reporte_mpr_compras_medias_semi("")
        self.assertEqual(r["kpis"]["pares_compra"], 0)
        self.assertEqual(r["kpis"]["dias_con_ingresos"], 0)
        self.assertEqual(r["dias"], [])
        self.assertIsNone(r["deposito_semi"])

    def test_sin_deposito_semi_configurado_retorna_vacio(self):
        ctx, calls = _fake_mysql_cursor([[]])
        with patch("mpr.services.mysql_cursor", ctx), patch(
            "mpr.services._get_deposito_por_tipo_mpr", return_value=None
        ):
            r = reporte_mpr_compras_medias_semi("administranet", "2026-10-01", "2026-12-18")
        self.assertEqual(r["kpis"]["pares_compra"], 0)
        self.assertEqual(r["dias"], [])
        self.assertIsNone(r["deposito_semi"])
        self.assertEqual(calls, [])

    def test_combina_remitos_proveedor_y_fason_sin_ajustes(self):
        remitos = [
            {
                "d": date(2026, 11, 4),
                "nro_comprobante": "0001-00001794",
                "codigo_movimiento": 33670,
                "origen": "OLIVA MARIA DEL CARMEN",
                "total": 7000.0,
            },
            {
                "d": date(2026, 11, 16),
                "nro_comprobante": "0001-00001796",
                "codigo_movimiento": 36333,
                "origen": "OLIVA MARIA DEL CARMEN",
                "total": 1735.0,
            },
        ]
        fason = [
            {
                "d": date(2026, 10, 9),
                "nro_comprobante": "0001-00019395",
                "codigo_movimiento": 27078,
                "origen": "INGRESO DE LA FABRICA S Y M",
                "total": 4901.0,
            },
            {
                "d": date(2026, 10, 15),
                "nro_comprobante": "0001-00020326",
                "codigo_movimiento": 28638,
                "origen": "INGRESO DE TEJEDURIA SYM",
                "total": 7687.0,
            },
            {
                "d": date(2026, 10, 22),
                "nro_comprobante": "0001-00020752",
                "codigo_movimiento": 29301,
                "origen": "INGRESO DE TEJEDURIA SYM",
                "total": 5470.0,
            },
        ]
        ctx, calls = _fake_mysql_cursor([remitos, fason])
        with patch("mpr.services.mysql_cursor", ctx), patch(
            "mpr.services._get_deposito_por_tipo_mpr", return_value=3
        ):
            r = reporte_mpr_compras_medias_semi("administranet", "2026-10-01", "2026-12-18")

        self.assertEqual(r["deposito_semi"], 3)
        self.assertEqual(r["kpis"]["pares_compra"], 26793)
        self.assertEqual(r["kpis"]["pares_fason"], 18058)
        self.assertEqual(r["kpis"]["pares_remito"], 8735)
        self.assertEqual(r["kpis"]["dias_con_ingresos"], 5)
        self.assertEqual(r["kpis"]["comprobantes"], 5)
        self.assertEqual([d["fecha_display"] for d in r["dias"]], [
            "09/10/2026", "15/10/2026", "22/10/2026", "04/11/2026", "16/11/2026"
        ])
        self.assertEqual(r["dias"][0]["comprobante_display"], "Mov. Interno 0001-00019395")
        self.assertEqual(r["dias"][3]["origen_display"], "OLIVA MARIA DEL CARMEN")
        self.assertEqual(r["dias"][3]["comprobante_display"], "Remito 0001-00001794")

        # Verificamos filtros SQL de solo lectura y exclusión de anulados / ajustes
        self.assertEqual(len(calls), 2)
        sql_rem, params_rem = calls[0]
        self.assertIn("s.Tipo = 'Proveedor'", sql_rem)
        self.assertIn("s.TipoComp = 'Remito Entrada'", sql_rem)
        self.assertIn("s.CodDeposito = %s", sql_rem)
        self.assertIn("COALESCE(s.Anulado, 'No') <> 'Si'", sql_rem)
        # Filtro estricto al depósito SemiElaborado (3): nunca mezcla ingresos a Terminado (p. ej. Underwear M&S)
        self.assertEqual(params_rem[0], 3)

        sql_fas, params_fas = calls[1]
        self.assertIn("ms.detalle LIKE %s", sql_fas)
        self.assertIn("INGRESO%", params_fas)
        self.assertEqual(params_fas[1], 3)
        self.assertEqual(params_fas[3], 3)

    def test_mismo_dia_combina_multiples_comprobantes(self):
        remitos = [
            {
                "d": date(2026, 11, 4),
                "nro_comprobante": "0001-00001794",
                "codigo_movimiento": 33670,
                "origen": "OLIVA MARIA DEL CARMEN",
                "total": 120.0,
            },
        ]
        fason = [
            {
                "d": date(2026, 11, 4),
                "nro_comprobante": "0001-00020999",
                "codigo_movimiento": 33671,
                "origen": "INGRESO DE TEJEDURIA SYM",
                "total": 24.0,
            },
        ]
        ctx, _ = _fake_mysql_cursor([remitos, fason])
        with patch("mpr.services.mysql_cursor", ctx), patch(
            "mpr.services._get_deposito_por_tipo_mpr", return_value=3
        ):
            r = reporte_mpr_compras_medias_semi("administranet", "2026-11-01", "2026-11-30")
        self.assertEqual(len(r["dias"]), 1)
        d = r["dias"][0]
        self.assertEqual(d["pares_compra"], 144)
        self.assertEqual(d["comprobantes"], 2)
        self.assertIn("OLIVA MARIA DEL CARMEN", d["origen_display"])
        self.assertIn("INGRESO DE TEJEDURIA SYM", d["origen_display"])
        self.assertIn("Remito 0001-00001794", d["comprobante_display"])
        self.assertIn("Mov. Interno 0001-00020999", d["comprobante_display"])


class TestHubChartsYAgrupacionComprasSemi(SimpleTestCase):
    def test_hub_registra_reporte_partial_y_csv(self):
        self.assertIn("compras_medias_semi", GRUPOS_REPORTES["produccion"]["reportes"])
        self.assertEqual(
            resolver_grupo_reporte({"grupo": "produccion", "reporte": "compras_medias_semi"}),
            ("produccion", "compras_medias_semi"),
        )
        self.assertEqual(
            titulo_reporte("produccion", "compras_medias_semi"),
            "Compras / Fasón a Semi",
        )
        self.assertEqual(
            PARTIALS[("produccion", "compras_medias_semi")],
            "mpr/reportes/partials/compras_medias_semi.html",
        )
        self.assertIn(("produccion", "compras_medias_semi"), CSV_COLUMNAS)
        cols_doc = columnas_csv_para_modo("produccion", "compras_medias_semi", "docenas")
        self.assertIn(("pares_compra_display", "Ingresos a Semi"), cols_doc)
        cols_u = columnas_csv_para_modo("produccion", "compras_medias_semi", "unidades")
        self.assertIn(("pares_compra", "Ingresos a Semi"), cols_u)

    def test_agrupacion_mensual_y_anual(self):
        dias = [
            {"fecha": date(2025, 12, 10), "fecha_display": "10/12/2025", "pares_compra": 120},
            {"fecha": date(2026, 10, 9), "fecha_display": "09/10/2026", "pares_compra": 18058},
            {"fecha": date(2026, 11, 4), "fecha_display": "04/11/2026", "pares_compra": 8735},
        ]
        meses = _agrupar_compras_semi_por_mes(dias, "docenas")
        self.assertEqual(len(meses), 3)
        self.assertEqual(meses[1]["mes_label"], "Octubre 2026")
        self.assertEqual(meses[1]["subtotal"], 18058)
        self.assertEqual(meses[1]["subtotal_display"], "1504 docenas · 10 pares")
        self.assertEqual(meses[2]["subtotal_display"], "727 docenas · 11 pares")

        anios = _agrupar_resumen_por_anio(meses, "docenas")
        self.assertEqual(len(anios), 2)
        self.assertEqual(anios[1]["anio_label"], "Año 2026")
        self.assertEqual(anios[1]["subtotal"], 26793)
        self.assertEqual(anios[1]["subtotal_display"], "2232 docenas · 9 pares")

    def test_charts_compras_medias_semi(self):
        self.assertIsNone(build_charts_produccion("compras_medias_semi", {"dias": []}))
        ch = build_charts_produccion(
            "compras_medias_semi",
            {"dias": [{"fecha_display": "04/11/2026", "pares_compra": 7000}]},
        )
        self.assertIsNotNone(ch)
        self.assertEqual(ch["reporte"], "compras_medias_semi")
        self.assertEqual(ch["blocks"][0]["values"], [7000])


class TestVistaWebCsvYPwaMobileComprasSemi(SimpleTestCase):
    def _payload(self, *, multi_anio=False):
        dias = []
        if multi_anio:
            dias.append({
                "fecha": date(2025, 12, 20),
                "fecha_iso": "2025-12-20",
                "fecha_display": "20/12/2025",
                "pares_compra": 240,
                "pares_remito": 240,
                "pares_fason": 0,
                "origen_display": "PROVEEDOR 2025",
                "comprobante_display": "Remito 0001-00001000",
                "comprobantes": 1,
            })
        dias.extend([
            {
                "fecha": date(2026, 10, 9),
                "fecha_iso": "2026-10-09",
                "fecha_display": "09/10/2026",
                "pares_compra": 18058,
                "pares_remito": 0,
                "pares_fason": 18058,
                "origen_display": "INGRESO DE TEJEDURIA SYM",
                "comprobante_display": "Mov. Interno 0001-00019395",
                "comprobantes": 1,
            },
            {
                "fecha": date(2026, 11, 4),
                "fecha_iso": "2026-11-04",
                "fecha_display": "04/11/2026",
                "pares_compra": 8735,
                "pares_remito": 8735,
                "pares_fason": 0,
                "origen_display": "OLIVA MARIA DEL CARMEN",
                "comprobante_display": "Remito 0001-00001794",
                "comprobantes": 1,
            },
        ])
        tot = sum(d["pares_compra"] for d in dias)
        return {
            "kpis": {
                "pares_compra": tot,
                "dias_con_ingresos": len(dias),
                "comprobantes": len(dias),
                "pares_remito": sum(d["pares_remito"] for d in dias),
                "pares_fason": sum(d["pares_fason"] for d in dias),
            },
            "dias": dias,
            "totales": {"pares_compra": tot, "comprobantes": len(dias)},
            "deposito_semi": 3,
        }

    def test_vista_desktop_y_csv_con_subtotales_y_fechas_ar(self):
        payload = self._payload(multi_anio=True)
        req = _req(
            "/mpr/reportes/",
            {
                "grupo": "produccion",
                "reporte": "compras_medias_semi",
                "desde": "2025-12-01",
                "hasta": "2026-11-30",
                "presentacion": "docenas",
                "format": "csv",
            },
            mobile=False,
        )
        with patch("mpr.views._get_base_empresa", return_value="administranet"), patch(
            "mpr.views.reporte_mpr_compras_medias_semi", return_value=payload
        ):
            view = ReportesMPRView()
            view.setup(req)
            self.assertEqual(view.get_template_names(), ["mpr/reportes.html"])
            resp = view.get(req)

        self.assertEqual(resp.status_code, 200)
        text = resp.content.decode("utf-8").lstrip("\ufeff")
        rows = list(csv.reader(io.StringIO(text)))
        self.assertEqual(rows[0], ["Día", "Origen / Proveedor", "Comprobante", "Ingresos a Semi"])
        etiquetas = [r[0] for r in rows[1:]]
        self.assertIn("20/12/2025", etiquetas)
        self.assertIn("Subtotal Diciembre 2025", etiquetas)
        self.assertIn("Subtotal Año 2025", etiquetas)
        self.assertIn("09/10/2026", etiquetas)
        self.assertIn("Subtotal Octubre 2026", etiquetas)
        self.assertIn("Subtotal Noviembre 2026", etiquetas)
        self.assertIn("Subtotal Año 2026", etiquetas)
        self.assertEqual(rows[-1][0], "Total general")
        self.assertEqual(rows[-1][3], "2252 docenas · 9 pares")

    def test_vista_mobile_usa_template_dedicado_y_renderiza(self):
        payload = self._payload(multi_anio=False)
        req = _req(
            "/mpr/reportes/",
            {
                "grupo": "produccion",
                "reporte": "compras_medias_semi",
                "desde": "2026-10-01",
                "hasta": "2026-11-30",
                "presentacion": "docenas",
            },
            mobile=True,
        )
        with patch("mpr.views._get_base_empresa", return_value="administranet"), patch(
            "mpr.views.reporte_mpr_compras_medias_semi", return_value=payload
        ):
            view = ReportesMPRView()
            view.setup(req)
            self.assertEqual(view.get_template_names(), ["mpr/mobile/compras_medias_semi.html"])
            ctx = view.get_context_data()

        self.assertEqual(len(ctx["meses_resumen"]), 2)
        self.assertFalse(ctx["resumen_varios_anios"])
        html = render_to_string("mpr/reportes/partials/compras_medias_semi.html", ctx, request=req)
        self.assertIn("09/10/2026", html)
        self.assertIn("OLIVA MARIA DEL CARMEN", html)
        self.assertIn("1504 docenas · 10 pares", html)
        self.assertIn("727 docenas · 11 pares", html)
        self.assertIn("2232 docenas · 9 pares", html)

    def test_vista_vacia_sin_ingresos(self):
        vacio = {
            "kpis": {"pares_compra": 0, "dias_con_ingresos": 0, "comprobantes": 0, "pares_remito": 0, "pares_fason": 0},
            "dias": [],
            "totales": {"pares_compra": 0, "comprobantes": 0},
            "deposito_semi": 3,
        }
        req = _req(
            "/mpr/reportes/",
            {"grupo": "produccion", "reporte": "compras_medias_semi", "desde": "2026-12-01", "hasta": "2026-12-18"},
            mobile=True,
        )
        with patch("mpr.views._get_base_empresa", return_value="administranet"), patch(
            "mpr.views.reporte_mpr_compras_medias_semi", return_value=vacio
        ):
            view = ReportesMPRView()
            view.setup(req)
            ctx = view.get_context_data()
        self.assertEqual(ctx["meses_resumen"], [])
        html = render_to_string("mpr/reportes/partials/compras_medias_semi.html", ctx, request=req)
        self.assertIn("No hay compras de medias a Semi en este período", html)

    def test_pwa_hamburguesa_y_card_home_respetan_permisos(self):
        out = filtrar_submenus_mpr_para_pwa_movil(_menu_mpr()[0]["submenus"])
        ids = {i["menu_item_id"] for s in out for i in s["items"]}
        self.assertIn(MPR_MENU_ITEM_RESUMEN_DIARIO_PWA, ids)
        self.assertIn(MPR_MENU_ITEM_COMPRAS_MEDIAS_SEMI_PWA, ids)
        item = next(
            i for s in out for i in s["items"]
            if i["menu_item_id"] == MPR_MENU_ITEM_COMPRAS_MEDIAS_SEMI_PWA
        )
        self.assertEqual(item["label"], "Compras / Fasón a Semi")
        self.assertEqual(item["url"], "/mpr/reportes/?grupo=produccion&reporte=compras_medias_semi")

        # Sin permiso de reportes no aparece
        out_sin = filtrar_submenus_mpr_para_pwa_movil(_menu_mpr(con_reportes=False)[0]["submenus"])
        ids_sin = {i["menu_item_id"] for s in out_sin for i in s["items"]}
        self.assertNotIn(MPR_MENU_ITEM_COMPRAS_MEDIAS_SEMI_PWA, ids_sin)

        # Visibilidad en inicio PWA
        with patch("reports.services.report_visibility.command_center_visible_for_user", return_value=False):
            vis_ver = get_dashboard_home_visibility(_mock_user("mpr.ver"), _menu_mpr())
            vis_rep = get_dashboard_home_visibility(_mock_user("mpr.reportes"), _menu_mpr(con_kpis=False))
            vis_none = get_dashboard_home_visibility(_mock_user(), [])
        self.assertTrue(vis_ver["show_mpr_compras_medias_semi"])
        self.assertTrue(vis_rep["show_mpr_compras_medias_semi"])
        self.assertFalse(vis_none["show_mpr_compras_medias_semi"])
        self.assertFalse(resumen_diario_mpr_visible_en_pwa([], False))

        # Menú móvil completo
        with patch("core.pwa_nivel_a.usuario_tiene_mpr_en_menu", return_value=True), patch(
            "core.pwa_nivel_a.usuario_tiene_ecom_en_menu", return_value=False
        ), patch("core.pwa_nivel_a.usuario_tiene_tpv_en_menu", return_value=False):
            apps_m = filtrar_apps_menu_para_pwa_movil(_menu_mpr(), _req("/core/dashboard/", mobile=True))
        ids_m = {
            i["menu_item_id"]
            for a in apps_m if a.get("id") == "mpr"
            for s in a.get("submenus") or []
            for i in s.get("items") or []
        }
        self.assertIn(MPR_MENU_ITEM_COMPRAS_MEDIAS_SEMI_PWA, ids_m)

    def test_templates_sin_dialogos_nativos(self):
        pat = re.compile(r"\b(alert|confirm|prompt)\s*\(")
        for rel in (
            "mpr/templates/mpr/reportes/partials/compras_medias_semi.html",
            "mpr/templates/mpr/mobile/compras_medias_semi.html",
            "mpr/templates/mpr/mobile/resumen_diario.html",
            "mpr/templates/mpr/includes/mobile_nav_mpr.html",
        ):
            src = (REPO_ROOT / rel).read_text(encoding="utf-8")
            self.assertIsNone(pat.search(src), f"Diálogo nativo encontrado en {rel}")
