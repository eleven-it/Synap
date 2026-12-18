"""Resumen diario de producción en la PWA móvil: acceso (home + hamburguesa) y vista mobile."""

import re
from datetime import date
from pathlib import Path
from unittest.mock import MagicMock, patch

from django.core.exceptions import PermissionDenied
from django.template.loader import render_to_string
from django.test import RequestFactory, SimpleTestCase
from django.urls import reverse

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
from mpr.views import ReportesMPRView

MOBILE_UA = "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X)"
RAIZ = Path(__file__).resolve().parents[2]


def _mock_user(*permisos: str, admin: bool = False):
    user = MagicMock(is_authenticated=True)
    user.is_admin.return_value = admin
    user.is_superuser = False
    user.cod_usuario = "directivo"
    user.roles.all.return_value = []
    perm_set = set(permisos)
    user.tiene_permiso.side_effect = lambda p: p in perm_set
    user.get_permisos_totales.return_value = perm_set
    user.empresa_activa = None
    return user


def _req_mobile(path="/mpr/reportes/"):
    request = RequestFactory().get(path, HTTP_USER_AGENT=MOBILE_UA)
    request.is_mobile = True
    return request


def _menu_mpr(con_kpis=True, con_reportes=True):
    diaria = []
    if con_kpis:
        diaria += [
            {"label": "Tablero KPIs", "menu_item_id": "mpr_prod_kpis", "url": "/mpr/"},
            {"label": "Inventario", "menu_item_id": "mpr_prod_inventario", "url": "/mpr/inventario/"},
        ]
    diaria.append({"label": "Parte", "menu_item_id": "mpr_prod_parte", "url": "/mpr/parte/"})
    subs = [{"seccion": "Producción diaria", "items": diaria}]
    if con_reportes:
        subs.append({"seccion": "Reportes", "items": [
            {"label": "Reportes MPR", "menu_item_id": "mpr_rep_reportes", "url": "/mpr/reportes/"},
        ]})
    return [{"id": "mpr", "submenus": subs}]


def _ids(apps):
    return {
        i["menu_item_id"]
        for a in apps if a.get("id") == "mpr"
        for s in a.get("submenus") or []
        for i in s.get("items") or []
    }


class TestMenuHamburguesaPwa(SimpleTestCase):
    def test_resumen_diario_si_menu_tiene_reportes(self):
        out = filtrar_submenus_mpr_para_pwa_movil(_menu_mpr()[0]["submenus"])
        ids = {i["menu_item_id"] for s in out for i in s["items"]}
        self.assertEqual(ids, {"mpr_prod_kpis", "mpr_prod_inventario", MPR_MENU_ITEM_RESUMEN_DIARIO_PWA, MPR_MENU_ITEM_COMPRAS_MEDIAS_SEMI_PWA})
        item = next(i for s in out for i in s["items"] if i["menu_item_id"] == MPR_MENU_ITEM_RESUMEN_DIARIO_PWA)
        self.assertEqual(item["label"], "Resumen diario")
        self.assertEqual(item["url"], "/mpr/reportes/?grupo=produccion&reporte=resumen_diario")

    def test_sin_resumen_si_menu_no_tiene_reportes(self):
        out = filtrar_submenus_mpr_para_pwa_movil(_menu_mpr(con_reportes=False)[0]["submenus"])
        ids = {i["menu_item_id"] for s in out for i in s["items"]}
        self.assertEqual(ids, {"mpr_prod_kpis", "mpr_prod_inventario"})

    def test_solo_reportes_ve_resumen_en_hamburguesa(self):
        out = filtrar_submenus_mpr_para_pwa_movil(_menu_mpr(con_kpis=False)[0]["submenus"])
        ids = {i["menu_item_id"] for s in out for i in s["items"]}
        self.assertEqual(ids, {MPR_MENU_ITEM_RESUMEN_DIARIO_PWA, MPR_MENU_ITEM_COMPRAS_MEDIAS_SEMI_PWA})

    @patch("core.pwa_nivel_a.usuario_tiene_mpr_en_menu", return_value=True)
    @patch("core.pwa_nivel_a.usuario_tiene_ecom_en_menu", return_value=False)
    @patch("core.pwa_nivel_a.usuario_tiene_tpv_en_menu", return_value=False)
    def test_apps_menu_movil_incluye_resumen(self, *_m):
        out = filtrar_apps_menu_para_pwa_movil(_menu_mpr(), _req_mobile("/core/dashboard/"))
        self.assertIn(MPR_MENU_ITEM_RESUMEN_DIARIO_PWA, _ids(out))
        self.assertNotIn("mpr_prod_parte", _ids(out))
        self.assertNotIn("mpr_rep_reportes", _ids(out))

    def test_menu_escritorio_no_cambia(self):
        request = RequestFactory().get("/core/dashboard/")
        request.is_mobile = False
        apps = _menu_mpr()
        out = filtrar_apps_menu_para_pwa_movil(apps, request)
        self.assertIs(out, apps)
        self.assertNotIn(MPR_MENU_ITEM_RESUMEN_DIARIO_PWA, _ids(out))


class TestCardHomePwa(SimpleTestCase):
    def _vis(self, user, apps):
        with patch("reports.services.report_visibility.command_center_visible_for_user", return_value=False):
            return get_dashboard_home_visibility(user, apps)

    def test_directivo_con_mpr_ver_ve_card(self):
        # Perfil como Arturo: ve Tablero KPIs + Inventario (mpr.ver).
        vis = self._vis(_mock_user("mpr.ver"), _menu_mpr())
        self.assertTrue(vis["show_mpr"])
        self.assertTrue(vis["show_mpr_resumen_diario"])

    def test_admin_ve_card(self):
        self.assertTrue(self._vis(_mock_user(admin=True), [])["show_mpr_resumen_diario"])

    def test_solo_mpr_reportes_ve_card(self):
        apps = filtrar_apps_menu_para_pwa_movil(_menu_mpr(con_kpis=False), None)
        vis = self._vis(_mock_user("mpr.reportes"), _menu_mpr(con_kpis=False))
        self.assertFalse(vis["show_mpr"])
        self.assertTrue(vis["show_mpr_resumen_diario"])
        self.assertEqual(len(apps), 1)

    def test_sin_permiso_reportes_no_ve_card(self):
        vis = self._vis(_mock_user("mpr.tablero_ver"), _menu_mpr(con_kpis=False, con_reportes=False))
        self.assertFalse(vis["show_mpr_resumen_diario"])
        self.assertFalse(resumen_diario_mpr_visible_en_pwa([], False))

    def _render_home(self, is_mobile, show_resumen):
        req = _req_mobile("/core/dashboard/") if is_mobile else RequestFactory().get("/core/dashboard/")
        req.user = _mock_user("mpr.ver")
        req.session = {"user": {"id_usuario": 1, "nombre_completo": "Directivo", "nombre_empresa": "BestSox"}}
        return render_to_string("core/dashboard.html", {
            "request": req,
            "show_mpr": True,
            "show_mpr_resumen_diario": show_resumen,
            "apps_menu": [],
        }, request=req)

    def test_home_mobile_muestra_card_con_estilo_inventario(self):
        html = self._render_home(True, True)
        self.assertIn("Ver resumen diario", html)
        self.assertIn('href="/mpr/reportes/?grupo=produccion&amp;reporte=resumen_diario"', html)
        self.assertIn("Abrir Tablero KPIs", html)
        self.assertIn("Ver inventario", html)
        # Mismo estilo de card que Inventario.
        bloque = html[html.index("Resumen diario de producción MPR"):]
        self.assertIn("action-card card-mpr", bloque[:400])

    def test_home_mobile_sin_permiso_no_muestra_card(self):
        self.assertNotIn("Ver resumen diario", self._render_home(True, False))

    def test_home_escritorio_no_muestra_card(self):
        self.assertNotIn("Ver resumen diario", self._render_home(False, True))


def _payload(dias_spec):
    dias, tot = [], 0
    for f, parte in dias_spec:
        dias.append({
            "fecha": f, "fecha_display": f.strftime("%d/%m/%Y"),
            "enviado": 0, "parte": parte, "clasificado": 0, "scrap": 0,
            "scrap_pct": 0.0, "gap_envio_parte": 0,
        })
        tot += parte
    return {
        "kpis": {"enviado": 0, "parte": tot, "clasificado": 0, "scrap_pct": 0.0},
        "dias": dias,
        "totales": {"enviado": 0, "parte": tot, "clasificado": 0, "scrap": 0, "gap_envio_parte": 0},
    }


MULTI = [(date(2025, 12, 30), 100), (date(2025, 12, 31), 0), (date(2026, 1, 2), 70)]
UNO = [(date(2026, 7, 1), 130), (date(2026, 7, 2), 96), (date(2026, 7, 3), 0)]


class TestVistaMobileResumenDiario(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def _request(self, params, mobile=True, permisos=("mpr.ver",)):
        request = self.factory.get(reverse("mpr:reportes"), params)
        request.is_mobile = mobile
        request.session = {"user": {"id_usuario": 1, "base_empresa": "administranet", "nombre_empresa": "BestSox"}}
        request.user = _mock_user(*permisos)
        return request

    def _get(self, params, payload, mobile=True, permisos=("mpr.ver",)):
        request = self._request(params, mobile, permisos)
        with patch("mpr.views._get_base_empresa", return_value="administranet"), \
                patch("mpr.views.reporte_mpr_resumen_diario", return_value=payload) as svc:
            resp = ReportesMPRView.as_view()(request)
        return resp, svc

    def test_url_reportes(self):
        self.assertEqual(reverse("mpr:reportes"), "/mpr/reportes/")

    def test_mobile_usa_template_mobile(self):
        view = ReportesMPRView()
        view.setup(self._request({}))
        self.assertEqual(view.get_template_names(), ["mpr/mobile/resumen_diario.html"])

    def test_escritorio_conserva_template_hub(self):
        view = ReportesMPRView()
        view.setup(self._request({}, mobile=False))
        self.assertEqual(view.get_template_names(), ["mpr/reportes.html"])

    def test_mobile_otro_reporte_conserva_hub(self):
        view = ReportesMPRView()
        view.setup(self._request({"grupo": "produccion", "reporte": "operario"}))
        self.assertEqual(view.get_template_names(), ["mpr/reportes.html"])

    def test_permisos_iguales_al_hub(self):
        for perm in ("mpr.ver", "mpr.reportes"):
            resp, _ = self._get({}, _payload(UNO), permisos=(perm,))
            self.assertEqual(resp.status_code, 200, perm)
        with self.assertRaises(PermissionDenied):
            self._get({}, _payload(UNO), permisos=("mpr.tablero_ver",))
        with self.assertRaises(PermissionDenied):
            self._get({}, _payload(UNO), permisos=())

    def test_mobile_reutiliza_servicio_corregido(self):
        resp, svc = self._get(
            {"grupo": "produccion", "reporte": "resumen_diario", "desde": "2026-07-01", "hasta": "2026-07-31"},
            _payload(UNO),
        )
        self.assertEqual(resp.status_code, 200)
        svc.assert_called_once_with("administranet", "2026-07-01", "2026-07-31")
        self.assertEqual(resp.template_name, ["mpr/mobile/resumen_diario.html"])

    def test_render_un_anio_subtotales_mensuales_y_total(self):
        resp, _ = self._get(
            {"presentacion": "docenas", "desde": "2026-07-01", "hasta": "2026-07-31"}, _payload(UNO)
        )
        resp.render()
        html = resp.content.decode()
        self.assertIn("Resumen diario de producción", html)
        self.assertIn("Julio 2026", html)
        self.assertIn("01/07/2026", html)
        self.assertIn("02/07/2026", html)
        self.assertNotIn("03/07/2026", html)  # día sin producción no se lista
        self.assertIn("18 docenas · 10 pares", html)
        self.assertNotIn("Subtotal Año", html)
        self.assertIn("Total general", html)
        self.assertIn("01/07/2026 al 31/07/2026", html)
        # Selector Desde/Hasta y CSV
        self.assertIn('name="desde"', html)
        self.assertIn('name="hasta"', html)
        self.assertIn("format=csv", html)
        self.assertIn("Descargar CSV", html)
        # Navegación de vuelta a la home PWA
        self.assertIn('href="/core/dashboard/"', html)

    def test_render_varios_anios_subtotal_anual(self):
        resp, _ = self._get(
            {"presentacion": "unidades", "desde": "2025-12-01", "hasta": "2026-01-31"}, _payload(MULTI)
        )
        resp.render()
        html = resp.content.decode()
        self.assertIn("Diciembre 2025", html)
        self.assertIn("Subtotal Año 2025", html)
        self.assertIn("Subtotal Año 2026", html)
        self.assertIn("30/12/2025", html)
        self.assertIn("02/01/2026", html)
        self.assertIn("Total general", html)

    def test_render_sin_datos(self):
        resp, _ = self._get({}, _payload([]))
        self.assertContains(resp, "No hay producción registrada en este período")

    def test_csv_desde_mobile_misma_estructura(self):
        resp, _ = self._get(
            {"presentacion": "docenas", "desde": "2025-12-01", "hasta": "2026-01-31", "format": "csv"},
            _payload(MULTI),
        )
        self.assertEqual(resp.status_code, 200)
        self.assertIn("text/csv", resp["Content-Type"])
        lineas = [l for l in resp.content.decode("utf-8-sig").splitlines() if l]
        self.assertEqual(lineas[1:], [
            "30/12/2025,8 docenas · 4 pares",
            "Subtotal Diciembre 2025,8 docenas · 4 pares",
            "Subtotal Año 2025,8 docenas · 4 pares",
            "02/01/2026,5 docenas · 10 pares",
            "Subtotal Enero 2026,5 docenas · 10 pares",
            "Subtotal Año 2026,5 docenas · 10 pares",
            "Total general,14 docenas · 2 pares",
        ])

    def test_sin_dialogos_nativos(self):
        patron = re.compile(r"(?<![\w.])(window\.)?(alert|confirm|prompt)\s*\(")
        for rel in (
            "mpr/templates/mpr/mobile/resumen_diario.html",
            "mpr/templates/mpr/includes/mobile_nav_mpr.html",
            "core/templates/core/dashboard.html",
        ):
            texto = (RAIZ / rel).read_text(encoding="utf-8")
            self.assertIsNone(patron.search(texto), rel)

    def test_ruta_permitida_en_middleware_movil(self):
        from core.middleware.mobile_level_a_middleware import mobile_path_allowed_for_level_a

        self.assertTrue(mobile_path_allowed_for_level_a("/mpr/reportes/"))
        self.assertTrue(mobile_path_allowed_for_level_a("/core/dashboard/"))
