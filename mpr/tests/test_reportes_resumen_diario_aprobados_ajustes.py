"""Resumen diario MPR: solo partes aprobados + ajustes, subtotal anual y CSV coherente."""

import re
from datetime import date
from unittest.mock import MagicMock, patch

from django.template.loader import render_to_string
from django.test import RequestFactory, SimpleTestCase

from mpr.services import reporte_mpr_resumen_diario
from mpr.views import (
    ReportesMPRView,
    _agrupar_resumen_por_anio,
    _agrupar_resumen_por_mes,
)


def _cursor_mock(mock_cursor_ctx, parte_rows):
    cur = MagicMock()
    mock_cursor_ctx.return_value.__enter__ = MagicMock(return_value=cur)
    mock_cursor_ctx.return_value.__exit__ = MagicMock(return_value=False)
    cur.fetchall.side_effect = [[], parte_rows, []]
    return cur


def _norm(sql):
    return re.sub(r"\s+", " ", sql).strip()


class TestResumenDiarioSql(SimpleTestCase):
    @patch("mpr.services.mysql_cursor")
    def test_sql_solo_aprobados_y_suma_ajustes(self, mock_ctx):
        cur = _cursor_mock(mock_ctx, [])
        reporte_mpr_resumen_diario("administranet", "2026-01-01", "2026-12-31")
        sqls = [_norm(c.args[0]) for c in cur.execute.call_args_list]
        parte_sql = [s for s in sqls if "mpr_parte_linea" in s]
        self.assertEqual(len(parte_sql), 1)
        sql = parte_sql[0]
        self.assertIn("mpr_parte_ajuste", sql)
        self.assertIn("UNION ALL", sql)
        self.assertIn("a.delta", sql)
        # Ambas ramas (líneas y ajustes) filtran partes aprobados y fechan por el parte.
        self.assertEqual(sql.count("p.estado = 'aprobado'"), 2)
        self.assertEqual(sql.count("p.fecha_produccion BETWEEN %s AND %s"), 2)
        params = [c.args[1] for c in cur.execute.call_args_list if "mpr_parte_linea" in c.args[0]][0]
        self.assertEqual(len(params), 4)

    @patch("mpr.services.mysql_cursor")
    def test_ajustes_positivos_y_negativos_por_dia(self, mock_ctx):
        # El motor ya devuelve SUM(cantidad aprobada) + SUM(delta) por día.
        _cursor_mock(
            mock_ctx,
            [
                {"d": date(2026, 7, 1), "total": 130},   # 120 + ajuste +10
                {"d": date(2026, 7, 2), "total": 96},    # 120 + ajuste -24
            ],
        )
        r = reporte_mpr_resumen_diario("administranet", "2026-07-01", "2026-07-03")
        por_fecha = {d["fecha"]: d["parte"] for d in r["dias"]}
        self.assertEqual(por_fecha[date(2026, 7, 1)], 130)
        self.assertEqual(por_fecha[date(2026, 7, 2)], 96)
        self.assertEqual(por_fecha[date(2026, 7, 3)], 0)
        self.assertEqual(r["totales"]["parte"], 226)
        self.assertEqual(r["kpis"]["parte"], 226)


def _dia(f, parte):
    return {"fecha": f, "fecha_display": f.strftime("%d/%m/%Y"), "parte": parte}


class TestAgrupacionAnual(SimpleTestCase):
    def test_un_anio_sin_subtotal_anual(self):
        dias = [_dia(date(2026, 1, 5), 120), _dia(date(2026, 2, 3), 60), _dia(date(2026, 2, 4), 0)]
        meses = _agrupar_resumen_por_mes(dias, "unidades")
        anios = _agrupar_resumen_por_anio(meses, "unidades")
        self.assertEqual([m["mes_label"] for m in meses], ["Enero 2026", "Febrero 2026"])
        self.assertEqual([m["subtotal"] for m in meses], [120, 60])
        self.assertEqual(len(anios), 1)
        self.assertEqual(anios[0]["subtotal"], 180)

    def test_varios_anios_subtotal_anual(self):
        dias = [
            _dia(date(2025, 12, 30), 100),
            _dia(date(2025, 12, 31), 50),
            _dia(date(2026, 1, 2), 70),
        ]
        meses = _agrupar_resumen_por_mes(dias, "docenas")
        anios = _agrupar_resumen_por_anio(meses, "docenas")
        self.assertEqual([a["anio"] for a in anios], [2025, 2026])
        self.assertEqual([a["subtotal"] for a in anios], [150, 70])
        self.assertEqual(anios[0]["subtotal_display"], "12 docenas · 6 pares")
        self.assertEqual(anios[1]["subtotal_display"], "5 docenas · 10 pares")
        self.assertEqual(sum(a["subtotal"] for a in anios), 220)


def _payload(dias_spec):
    dias = []
    tot = 0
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


MULTI = [
    (date(2025, 12, 30), 100),
    (date(2025, 12, 31), 0),
    (date(2026, 1, 2), 70),
]
UNO = [(date(2026, 7, 1), 130), (date(2026, 7, 2), 96), (date(2026, 7, 3), 0)]


class TestResumenDiarioVistaCsv(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def _ctx(self, params, payload):
        request = self.factory.get("/mpr/reportes/", params)
        request.session = {"user": {"base_empresa": "administranet"}}
        view = ReportesMPRView()
        view.setup(request)
        with patch("mpr.views._get_base_empresa", return_value="administranet"), \
                patch("mpr.views.reporte_mpr_resumen_diario", return_value=payload):
            return view.get_context_data()

    def _csv(self, params, payload):
        request = self.factory.get("/mpr/reportes/", dict(params, format="csv"))
        request.session = {"user": {"base_empresa": "administranet"}}
        view = ReportesMPRView()
        view.setup(request)
        with patch("mpr.views._get_base_empresa", return_value="administranet"), \
                patch("mpr.views.reporte_mpr_resumen_diario", return_value=payload):
            resp = view.get(request)
        self.assertEqual(resp.status_code, 200)
        return resp.content.decode("utf-8-sig")

    def test_contexto_varios_anios(self):
        ctx = self._ctx(
            {"grupo": "produccion", "reporte": "resumen_diario", "presentacion": "unidades",
             "desde": "2025-12-01", "hasta": "2026-01-31"},
            _payload(MULTI),
        )
        self.assertTrue(ctx["resumen_varios_anios"])
        self.assertEqual([a["subtotal"] for a in ctx["anios_resumen"]], [100, 70])
        html = render_to_string("mpr/reportes/partials/resumen_diario.html", ctx)
        self.assertIn("Subtotal Año 2025", html)
        self.assertIn("Subtotal Año 2026", html)
        self.assertIn("Total general", html)

    def test_contexto_un_anio_sin_ruido(self):
        ctx = self._ctx(
            {"grupo": "produccion", "reporte": "resumen_diario", "presentacion": "unidades",
             "desde": "2026-07-01", "hasta": "2026-07-31"},
            _payload(UNO),
        )
        self.assertFalse(ctx["resumen_varios_anios"])
        html = render_to_string("mpr/reportes/partials/resumen_diario.html", ctx)
        self.assertNotIn("Subtotal Año", html)
        self.assertIn("Julio 2026", html)
        self.assertIn("Total general", html)

    def test_docenas_en_dias_subtotales_y_total(self):
        ctx = self._ctx(
            {"grupo": "produccion", "reporte": "resumen_diario", "presentacion": "docenas",
             "desde": "2026-07-01", "hasta": "2026-07-31"},
            _payload(UNO),
        )
        self.assertEqual(ctx["modo_presentacion"], "docenas")
        mes = ctx["meses_resumen"][0]
        self.assertEqual(mes["dias"][0]["parte_display"], "10 docenas · 10 pares")
        self.assertEqual(mes["subtotal_display"], "18 docenas · 10 pares")
        self.assertEqual(ctx["totales"]["parte_display"], "18 docenas · 10 pares")

    def test_csv_unidades_un_anio_igual_a_la_vista(self):
        csv_txt = self._csv(
            {"grupo": "produccion", "reporte": "resumen_diario", "presentacion": "unidades",
             "desde": "2026-07-01", "hasta": "2026-07-31"},
            _payload(UNO),
        )
        lineas = [l for l in csv_txt.splitlines() if l]
        self.assertEqual(lineas[0], "Día,Producción registrada")
        self.assertEqual(lineas[1:], [
            "01/07/2026,130",
            "02/07/2026,96",
            "Subtotal Julio 2026,226",
            "Total general,226",
        ])

    def test_csv_docenas_varios_anios(self):
        csv_txt = self._csv(
            {"grupo": "produccion", "reporte": "resumen_diario", "presentacion": "docenas",
             "desde": "2025-12-01", "hasta": "2026-01-31"},
            _payload(MULTI),
        )
        lineas = [l for l in csv_txt.splitlines() if l]
        self.assertEqual(lineas[1:], [
            "30/12/2025,8 docenas · 4 pares",
            "Subtotal Diciembre 2025,8 docenas · 4 pares",
            "Subtotal Año 2025,8 docenas · 4 pares",
            "02/01/2026,5 docenas · 10 pares",
            "Subtotal Enero 2026,5 docenas · 10 pares",
            "Subtotal Año 2026,5 docenas · 10 pares",
            "Total general,14 docenas · 2 pares",
        ])

    def test_csv_sin_datos_solo_encabezado(self):
        csv_txt = self._csv(
            {"grupo": "produccion", "reporte": "resumen_diario", "presentacion": "unidades"},
            _payload([]),
        )
        self.assertEqual([l for l in csv_txt.splitlines() if l], ["Día,Producción registrada"])
