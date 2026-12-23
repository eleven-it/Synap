# -*- coding: utf-8 -*-
"""Tests unitarios para el informe Control de Stock mensual."""
from __future__ import annotations

import os
import tempfile
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import openpyxl
from django.test import RequestFactory, SimpleTestCase

from reports.control_stock_mensual_api_views import ControlStockMensualMarcasBuscarAPIView
from reports.permissions import (
    CONTROL_STOCK_MENSUAL_SLUG,
    user_can_access_control_stock_mensual,
)
from reports.services import catalog_service
from reports.services.control_stock_mensual_calcs import (
    build_totals_planos,
    construir_stock_teorico,
    construir_tabla_mensual,
    factor_unidades_compras,
    factor_unidades_ventas,
    incluir_movimiento_compras,
    parse_filters_from_payload,
    signo_comprobante_ventas,
)
from reports.services.control_stock_mensual_query import (
    fetch_consignacion_mensual,
    fetch_producido_mensual,
)
from reports.services.control_stock_mensual_runner import run_control_stock_mensual
from reports.services.export_service import ExportService
from reports.services.query_runner import QueryResult


class _FakeUser:
    def __init__(self, *, is_authenticated=True, is_superuser=False, is_staff=False, perms=None, base_empresa="administranet"):
        self.is_authenticated = is_authenticated
        self.is_superuser = is_superuser
        self.is_staff = is_staff
        self._perms = set(perms or [])
        self.base_empresa = base_empresa

    def has_perm(self, perm: str) -> bool:
        return perm in self._perms


class TestControlStockMensualCalcs(SimpleTestCase):
    def test_parse_filters_rango_explicito_y_formato_ar(self):
        f = parse_filters_from_payload(
            {"mes_desde": "2026-07", "mes_hasta": "2026-11", "marcas_incluidos": ["12", "15", "12"]},
            hoy=date(2026, 12, 23),
        )
        self.assertEqual(f["mes_desde"], "2026-07")
        self.assertEqual(f["mes_hasta"], "2026-11")
        self.assertEqual(f["meses"], ["2026-07", "2026-08", "2026-09", "2026-10", "2026-11"])
        self.assertEqual(f["desde_iso"], "2026-07-01")
        self.assertEqual(f["hasta_iso"], "2026-11-30")
        self.assertEqual(f["hasta_excl_iso"], "2026-12-01")
        self.assertEqual(f["desde_ar"], "01/07/2026")
        self.assertEqual(f["hasta_ar"], "30/11/2026")
        self.assertEqual(f["marcas_incluidos"], [12, 15])

    def test_parse_filters_rango_invertido_y_default(self):
        f_inv = parse_filters_from_payload({"mes_desde": "2026-12", "mes_hasta": "2026-10"})
        self.assertEqual(f_inv["meses"], ["2026-10", "2026-11", "2026-12"])

        f_def = parse_filters_from_payload({}, hoy=date(2026, 3, 15))
        self.assertEqual(f_def["meses"], ["2026-01", "2026-02", "2026-03"])

    def test_compras_regla_inclusion_y_factor_unidades(self):
        self.assertTrue(incluir_movimiento_compras("Remito Entrada", 6, "", "LB"))
        self.assertTrue(incluir_movimiento_compras("Mov. Interno Entrada", 6, "", "PUS"))
        self.assertTrue(incluir_movimiento_compras("Ajuste", 6, "Ingreso normal", "RW"))
        self.assertFalse(incluir_movimiento_compras("Ajuste", 6, "Diferencia conteo. No fue físico", "RW"))
        self.assertFalse(incluir_movimiento_compras("Ajuste", 6, "Ajuste cutover inicial", "PUW"))
        self.assertFalse(incluir_movimiento_compras("Ajuste", 6, "Correccion error carga", "LB"))
        self.assertFalse(incluir_movimiento_compras("Remito Entrada", 3, "", "LB"))
        self.assertFalse(incluir_movimiento_compras("Remito Entrada", 6, "", "TOPPER"))
        self.assertFalse(incluir_movimiento_compras("Compra", 6, "", "LB"))

        self.assertEqual(factor_unidades_compras("MEDIA LB PACK 3U NEGRO"), 3)
        self.assertEqual(factor_unidades_compras("MEDIA PUS 6u BLANCO"), 6)
        self.assertEqual(factor_unidades_compras("MEDIA RW SIN SUFIJO"), 1)

    def test_ventas_signo_y_factor_unidades(self):
        for tc in ("FA", "FB", "FC", "FE", "FM"):
            self.assertEqual(signo_comprobante_ventas(tc), 1)
        for tc in ("NCA", "NCB", "NCC", "NCE", "NCM"):
            self.assertEqual(signo_comprobante_ventas(tc), -1)
        self.assertEqual(signo_comprobante_ventas("REM"), 0)

        self.assertEqual(factor_unidades_ventas("ART X", "P3"), 3)
        self.assertEqual(factor_unidades_ventas("ART X", "p6"), 6)
        self.assertEqual(factor_unidades_ventas("MEDIA TOPPER 3P", ""), 3)
        self.assertEqual(factor_unidades_ventas("MEDIA PACK 2 Pares", "UN"), 2)
        self.assertEqual(factor_unidades_ventas("MEDIA UNITARIA", ""), 1)

    def test_tabla_mensual_y_stock_teorico_neto(self):
        meses = ["2026-10", "2026-11"]
        prod = construir_tabla_mensual(
            [
                {"id_articulo": 1, "id_manual": "4A100", "marca": "TOPPER", "articulo": "SOQ A100", "ym": "2026-10", "docenas": 10.0},
                {"id_articulo": 1, "id_manual": "4A100", "marca": "TOPPER", "articulo": "SOQ A100", "ym": "2026-11", "docenas": 5.5},
            ],
            meses,
        )
        comp = construir_tabla_mensual(
            [
                {"id_articulo": 2, "id_manual": "4LB01", "marca": "LB", "articulo": "MEDIA LB 3U", "ym": "2026-11", "docenas": 4.25},
            ],
            meses,
        )
        vent = construir_tabla_mensual(
            [
                {"id_articulo": 1, "id_manual": "4A100", "marca": "TOPPER", "articulo": "SOQ A100", "ym": "2026-11", "docenas": 8.0},
                {"id_articulo": 2, "id_manual": "4LB01", "marca": "LB", "articulo": "MEDIA LB 3U", "ym": "2026-11", "docenas": 2.25},
            ],
            meses,
        )
        cons = construir_tabla_mensual(
            [
                {"id_articulo": 1, "id_manual": "4A100", "marca": "TOPPER", "articulo": "SOQ A100", "ym": "2026-11", "docenas": 1.5},
            ],
            meses,
        )
        st = construir_stock_teorico(prod, comp, vent, cons)
        self.assertEqual(st["cantidad_articulos"], 2)
        by_id = {r["id_articulo"]: r for r in st["filas"]}
        # Art 1: 15.5 + 0 - 8.0 - 1.5 = 6.0
        self.assertAlmostEqual(by_id[1]["neto_periodo"], 6.0, places=4)
        # Art 2: 0 + 4.25 - 2.25 - 0 = 2.0
        self.assertAlmostEqual(by_id[2]["neto_periodo"], 2.0, places=4)
        self.assertAlmostEqual(st["totales"]["neto_periodo"], 8.0, places=4)

        totals = build_totals_planos(
            {"producido": prod, "compras": comp, "ventas": vent, "consignacion": cons, "stock_teorico": st}
        )
        self.assertAlmostEqual(totals["total_producido_doc"], 15.5, places=4)
        self.assertAlmostEqual(totals["total_compras_doc"], 4.25, places=4)
        self.assertAlmostEqual(totals["total_ventas_doc"], 10.25, places=4)
        self.assertAlmostEqual(totals["total_consignacion_doc"], 1.5, places=4)
        self.assertAlmostEqual(totals["total_neto_periodo_doc"], 8.0, places=4)


class TestControlStockMensualQueries(SimpleTestCase):
    @patch("reports.services.control_stock_mensual_query._fetch_articulos_meta")
    @patch("reports.services.control_stock_mensual_query.fetch_fason_tejeduria_por_articulo_mes")
    @patch("reports.services.control_stock_mensual_query.fetch_fabricado_primera_por_articulo_mes")
    def test_fetch_producido_combina_primera_y_fason_en_docenas(self, mock_fab, mock_fason, mock_meta):
        mock_fab.return_value = [{"id_articulo": 10, "id_manual": "4T10", "ym": "2026-11", "cantidad": 24}]
        mock_fason.return_value = [{"id_articulo": 10, "id_manual": "4T10", "ym": "2026-11", "cantidad": 12}]
        mock_meta.return_value = {10: {"id_manual": "4T10", "articulo": "MED T10", "marca": "TOPPER"}}

        res = fetch_producido_mensual(MagicMock(), ["2026-11"])
        self.assertEqual(res["cantidad_articulos"], 1)
        self.assertAlmostEqual(res["total_doc"], 3.0, places=4)

    def test_fetch_consignacion_remito_menos_devolucion(self):
        cur = MagicMock()
        cur.description = [
            ("id_articulo",), ("id_manual",), ("articulo",), ("marca",),
            ("ym",), ("tipo_comp",), ("salida",), ("entrada",), ("mod_remito",), ("mod_devol",),
        ]
        cur.fetchall.return_value = [
            (99, "4C99", "MED CONS", "BS", "2026-11", "Remito Salida", 36, 0, "Consignacion", None),
            (99, "4C99", "MED CONS", "BS", "2026-11", "Devol - Cliente", 0, 12, None, "Consignacion"),
            (99, "4C99", "MED CONS", "BS", "2026-11", "Remito Salida", 120, 0, "Venta", None),
        ]
        res = fetch_consignacion_mensual(
            cur, ["2026-11"], desde_iso="2026-11-01", hasta_excl_iso="2026-12-01"
        )
        self.assertEqual(res["cantidad_articulos"], 1)
        self.assertAlmostEqual(res["total_doc"], 2.0, places=4)


class TestControlStockMensualRunnerAndExport(SimpleTestCase):
    def _sample_raw(self):
        meses = ["2026-10", "2026-11"]
        prod = construir_tabla_mensual(
            [{"id_articulo": 1, "id_manual": "4A1", "marca": "BS", "articulo": "ART 1", "ym": "2026-11", "docenas": 12.5}],
            meses,
        )
        comp = construir_tabla_mensual(
            [{"id_articulo": 2, "id_manual": "4LB2", "marca": "LB", "articulo": "ART 2 3U", "ym": "2026-11", "docenas": 3.0}],
            meses,
        )
        vent = construir_tabla_mensual(
            [{"id_articulo": 1, "id_manual": "4A1", "marca": "BS", "articulo": "ART 1", "ym": "2026-11", "docenas": 5.0}],
            meses,
        )
        cons = construir_tabla_mensual(
            [{"id_articulo": 1, "id_manual": "4A1", "marca": "BS", "articulo": "ART 1", "ym": "2026-11", "docenas": 0.5}],
            meses,
        )
        st = construir_stock_teorico(prod, comp, vent, cons)
        return {
            "meses": meses,
            "desde_iso": "2026-10-01",
            "hasta_iso": "2026-11-30",
            "producido": prod,
            "compras": comp,
            "ventas": vent,
            "consignacion": cons,
            "stock_teorico": st,
        }

    @patch("reports.services.control_stock_mensual_runner.reporte_control_stock_mensual")
    def test_runner_y_export_excel_cinco_solapas(self, mock_rep):
        mock_rep.return_value = self._sample_raw()
        report = SimpleNamespace(
            slug=CONTROL_STOCK_MENSUAL_SLUG,
            name="Control de Stock mensual",
            category="operational",
            version=1,
        )
        user = _FakeUser(is_superuser=True)
        qr = run_control_stock_mensual(
            report,
            {"filters": {"mes_desde": "2026-10", "mes_hasta": "2026-11"}},
            user,
        )
        self.assertIsInstance(qr, QueryResult)
        self.assertAlmostEqual(qr.totals["total_producido_doc"], 12.5, places=4)
        self.assertAlmostEqual(qr.totals["total_neto_periodo_doc"], 10.0, places=4)
        self.assertTrue(any("01/10/2026 al 30/11/2026" in n for n in qr.notes))

        svc = ExportService(user=user)
        with tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False) as tmp:
            out_path = tmp.name
        try:
            svc._generate_excel_control_stock_mensual(out_path, report, qr, {})
            wb = openpyxl.load_workbook(out_path)
            self.assertEqual(
                wb.sheetnames,
                ["Stock Teorico", "Producido", "Compras", "Ventas", "Consignacion"],
            )
            ws_st = wb["Stock Teorico"]
            self.assertEqual(ws_st["A1"].value, "Código Art.")
            self.assertEqual(ws_st["H1"].value, "Neto Período")
            self.assertEqual(ws_st["A1"].fill.start_color.rgb[-6:], "366092")
            self.assertEqual(ws_st.cell(row=ws_st.max_row, column=1).value, "TOTAL")
            self.assertAlmostEqual(ws_st.cell(row=ws_st.max_row, column=8).value, 10.0, places=4)

            ws_p = wb["Producido"]
            self.assertEqual(ws_p["A1"].value, "Marca")
            self.assertEqual(ws_p["B1"].value, "SuperArtículo")
            self.assertEqual(ws_p["C1"].value, "Artículo")
            self.assertEqual(ws_p.cell(row=1, column=ws_p.max_column).value, "TotalDoc")
            self.assertAlmostEqual(ws_p.cell(row=ws_p.max_row, column=ws_p.max_column).value, 12.5, places=4)
        finally:
            if os.path.exists(out_path):
                os.remove(out_path)


class TestControlStockMensualPermissionsAndWiring(SimpleTestCase):
    def setUp(self):
        self.rf = RequestFactory()

    def test_permisos(self):
        self.assertFalse(user_can_access_control_stock_mensual(None))
        self.assertFalse(user_can_access_control_stock_mensual(_FakeUser(is_authenticated=False)))
        self.assertFalse(user_can_access_control_stock_mensual(_FakeUser(perms=[])))
        self.assertTrue(user_can_access_control_stock_mensual(_FakeUser(perms=["reports.view_operational"])))
        self.assertTrue(user_can_access_control_stock_mensual(_FakeUser(is_staff=True)))
        self.assertTrue(user_can_access_control_stock_mensual(_FakeUser(is_superuser=True)))

    @patch("reports.services.control_stock_mensual_query.buscar_marcas_control_stock_predictivo")
    def test_api_marcas_buscar(self, mock_buscar):
        mock_buscar.return_value = [{"id": 1, "nombre": "TOPPER"}]
        view = ControlStockMensualMarcasBuscarAPIView.as_view()

        req_403 = self.rf.get("/api/reports/control-stock-mensual/marcas/buscar/?q=top")
        req_403.user = _FakeUser(perms=[])
        req_403.session = {}
        self.assertEqual(view(req_403).status_code, 403)

        req_200 = self.rf.get("/api/reports/control-stock-mensual/marcas/buscar/?q=top")
        req_200.user = _FakeUser(perms=["reports.view_operational"])
        req_200.session = {"user": {"base_empresa": "administranet"}}
        resp = view(req_200)
        self.assertEqual(resp.status_code, 200)
        self.assertIn(b"TOPPER", resp.content)

    def test_wiring_catalogo_js_sin_dialogos_nativos(self):
        cat_src = (Path(__file__).resolve().parents[1] / "services" / "catalog_service.py").read_text(encoding="utf-8")
        self.assertIn(f'"{CONTROL_STOCK_MENSUAL_SLUG}"', cat_src)
        base = Path(__file__).resolve().parents[1]
        djs = (base / "static" / "reports" / "js" / "dashboard.js").read_text(encoding="utf-8")
        self.assertIn('"control-stock-mensual"', djs)

        csm_js = (base / "static" / "reports" / "js" / "control_stock_mensual.js").read_text(encoding="utf-8")
        for forbidden in ("alert(", "confirm(", "prompt(", "window.alert", "window.confirm", "window.prompt"):
            self.assertNotIn(forbidden, csm_js)
