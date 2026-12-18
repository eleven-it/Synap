"""Tests de Control de calidad: Semi desacoplado del parte, Semi adicional y 2da de días anteriores."""
from __future__ import annotations

import re
from html.parser import HTMLParser
from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest.mock import MagicMock, patch

from django.test import RequestFactory, SimpleTestCase

from mpr.services_cc_consolidado import (
    confirmar_cc_consolidado,
    construir_bloques_cc_articulo,
    listar_tejedores_partes_anteriores,
    parsear_post_cc_consolidado,
    validar_celda_parte_anterior,
)

EMPRESA = "bestsox_test"
FECHA_CC = date(2026, 12, 17)
FECHA_PARTE_ANT = date(2026, 12, 16)
ID_USUARIO = 7
ART = 1001
OP_TEJEDOR = 42
TURNO_M = 1
LINEA_1 = 3


def _fake_conn_ctx():
    cursor = MagicMock()
    conn = MagicMock()
    conn.cursor.return_value = cursor
    ctx = MagicMock()
    ctx.__enter__.return_value = conn
    ctx.__exit__.return_value = False
    return ctx, conn, cursor


class TestDesacoplarSemiBloqueoParte(SimpleTestCase):
    """Punto 1: Semi consolidado y 2da de días anteriores no bloquean el parte del día."""

    @patch("mpr.repositories.transicion_lote.mysql_cursor")
    def test_fecha_tiene_cc_excluye_semi_sin_operario_y_dias_anteriores(self, mock_ctx):
        from mpr.repositories.transicion_lote import fecha_tiene_control_calidad

        cur = MagicMock()
        cur.fetchone.return_value = None
        mock_ctx.return_value.__enter__.return_value = cur
        mock_ctx.return_value.__exit__.return_value = False

        self.assertFalse(fecha_tiene_control_calidad(EMPRESA, FECHA_CC))
        sql = cur.execute.call_args.args[0]
        self.assertIn("COALESCE(cantidad_extra, 0) < cantidad", sql)
        self.assertIn("tipo_destino IN ('2daSeleccion', 'Scrap')", sql)
        self.assertIn("tipo_destino = 'SemiElaborado' AND id_operario IS NOT NULL", sql)
        self.assertEqual(cur.execute.call_args.args[1], [FECHA_CC])

    @patch("mpr.repositories.transicion_lote.mysql_cursor")
    def test_turnos_y_operario_cc_excluyen_dias_anteriores(self, mock_ctx):
        from mpr.repositories.transicion_lote import (
            operario_tiene_control_calidad_fecha_turno,
            set_operarios_con_cc_en_rango,
            turnos_con_control_calidad,
        )

        cur = MagicMock()
        cur.fetchall.return_value = []
        cur.fetchone.return_value = None
        mock_ctx.return_value.__enter__.return_value = cur
        mock_ctx.return_value.__exit__.return_value = False

        self.assertEqual(turnos_con_control_calidad(EMPRESA, FECHA_CC), set())
        self.assertIn("COALESCE(cantidad_extra, 0) < cantidad", cur.execute.call_args.args[0])

        self.assertFalse(operario_tiene_control_calidad_fecha_turno(EMPRESA, FECHA_CC, OP_TEJEDOR, TURNO_M))
        self.assertIn("COALESCE(cantidad_extra, 0) < cantidad", cur.execute.call_args.args[0])

        self.assertEqual(set_operarios_con_cc_en_rango(EMPRESA, FECHA_PARTE_ANT, FECHA_CC), set())
        self.assertIn("COALESCE(cantidad_extra, 0) < cantidad", cur.execute.call_args.args[0])

    def test_parte_movil_excluye_cantidad_extra_del_bloqueo(self):
        src = (Path(__file__).resolve().parents[1] / "repositories" / "parte_movil.py").read_text(encoding="utf-8")
        self.assertIn("COALESCE(cantidad_extra, 0) < cantidad", src)


class TestSemiAdicionalMismoDia(SimpleTestCase):
    """Punto 2: Semi adicional (semi_extra_*) con trazabilidad y tope de saldo."""

    def test_parser_semi_extra_docenas_y_unidades(self):
        payload = parsear_post_cc_consolidado({
            f"semi_extra_{ART}_docenas": "2",
            f"semi_extra_{ART}_unidades": "5",
            f"semi_extra_{ART}_op_9_t_1_unidades": "99",
        })
        self.assertIn(ART, payload)
        self.assertEqual(payload[ART]["semi"], Decimal("29"))
        self.assertTrue(payload[ART]["es_semi_extra"])
        self.assertEqual(payload[ART]["lineas"], [])

    @patch("mpr.services_cc_consolidado.listar_tejedores_partes_anteriores", return_value={})
    @patch("mpr.repositories.clasificacion_borrador.tiene_borrador", return_value=False)
    @patch("mpr.repositories.clasificacion_borrador.listar_lineas_borrador_cc_consolidado", return_value=[])
    @patch("mpr.repositories.clasificacion_borrador.tiene_borrador_cc_consolidado", return_value=False)
    @patch("mpr.repositories.turno_roster.listar_turnos_dict", return_value=[])
    @patch("mpr.services._fetch_descripciones_articulo", return_value={ART: ("COD1", "Media clásica")})
    @patch("mpr.repositories.transicion_lote.semi_agregado_por_articulo_fecha", return_value={ART: Decimal("24")})
    @patch("mpr.repositories.transicion_lote.desglose_cc_confirmado_por_celda_fecha", return_value={})
    @patch("mpr.services_cc_consolidado._pivot_saldo_produccion", return_value={ART: {"Produccion": 36.0}})
    @patch("mpr.services_cc_consolidado.acumular_celdas_cc_por_linea", return_value={})
    def test_grilla_habilita_edicion_cuando_ya_hay_semi_y_queda_saldo(self, *_mocks):
        grilla = construir_bloques_cc_articulo(EMPRESA, FECHA_CC)
        self.assertTrue(grilla["hay_filas_editables"])
        bloque = grilla["bloques"][0]
        self.assertFalse(bloque["solo_lectura"])
        self.assertEqual(bloque["semi_mostrar"], 24)
        self.assertEqual(bloque["saldo_produccion"], 36)

    @patch("mpr.repositories.clasificacion_borrador.eliminar_borrador_cc_articulo")
    @patch("mpr.services_cc_consolidado._transferir_cc_en_cursor", return_value=(501, "0001-00000501"))
    @patch("mpr.services_cc_consolidado._saldo_produccion_articulo", return_value=Decimal("36"))
    @patch("mpr.services_cc_consolidado.get_connection")
    def test_confirmar_semi_adicional_registra_detalle_trazable(self, mock_conn, _mock_saldo, mock_tx, _mock_del):
        ctx, conn, _cur = _fake_conn_ctx()
        mock_conn.return_value = ctx

        res = confirmar_cc_consolidado(
            EMPRESA, ID_USUARIO, FECHA_CC,
            {ART: {"semi": Decimal("24"), "es_semi_extra": True, "lineas": []}},
        )
        self.assertEqual(res["ok"], [ART])
        self.assertEqual(res["errores"], [])
        self.assertIn("Semi adicional", mock_tx.call_args.kwargs.get("detalle_mov", ""))
        conn.commit.assert_called_once()

    @patch("mpr.services_cc_consolidado._transferir_cc_en_cursor")
    @patch("mpr.services_cc_consolidado._saldo_produccion_articulo", return_value=Decimal("10"))
    @patch("mpr.services_cc_consolidado.get_connection")
    def test_confirmar_semi_adicional_rechaza_si_supera_saldo(self, mock_conn, _mock_saldo, mock_tx):
        ctx, conn, _cur = _fake_conn_ctx()
        mock_conn.return_value = ctx

        res = confirmar_cc_consolidado(
            EMPRESA, ID_USUARIO, FECHA_CC,
            {ART: {"semi": Decimal("12"), "es_semi_extra": True, "lineas": []}},
        )
        self.assertEqual(res["ok"], [])
        self.assertEqual(len(res["errores"]), 1)
        self.assertIn("supera el saldo", res["errores"][0][1])
        mock_tx.assert_not_called()
        conn.rollback.assert_called_once()


class TestSegundaDiasAnteriores(SimpleTestCase):
    """Punto 3: 2da de tejedor de días anteriores, validación, trazabilidad y borrador."""

    def test_parser_seg2da_ant_con_y_sin_linea(self):
        payload = parsear_post_cc_consolidado({
            f"seg2da_ant_{ART}_op_{OP_TEJEDOR}_t_{TURNO_M}_l_{LINEA_1}_docenas": "1",
            f"seg2da_ant_{ART}_op_{OP_TEJEDOR}_t_{TURNO_M}_l_{LINEA_1}_unidades": "3",
            f"seg2da_ant_{ART}_op_55_t_2_unidades": "4",
        })
        self.assertEqual(payload[ART]["lineas"], [])
        self.assertEqual(
            payload[ART]["lineas_anteriores"],
            [
                (OP_TEJEDOR, TURNO_M, "2da", Decimal("15"), LINEA_1),
                (55, 2, "2da", Decimal("4")),
            ],
        )

    @patch("mpr.services_cc_consolidado.mysql_cursor")
    def test_listar_tejedores_partes_anteriores_deduplica_y_formatea_fecha_ar(self, mock_ctx):
        cur = MagicMock()
        cur.fetchall.return_value = [
            {
                "id_articulo": ART, "id_operario": OP_TEJEDOR, "id_mpr_turno": TURNO_M,
                "id_mpr_linea": LINEA_1, "fecha_produccion": FECHA_PARTE_ANT,
                "cantidad": Decimal("30"), "operario_nombre": "Pérez",
                "turno_nombre": "Mañana", "linea_nombre": "Línea 1",
            },
            # Parte más viejo del mismo tejedor+turno+línea debe deduplicarse
            {
                "id_articulo": ART, "id_operario": OP_TEJEDOR, "id_mpr_turno": TURNO_M,
                "id_mpr_linea": LINEA_1, "fecha_produccion": date(2026, 12, 14),
                "cantidad": Decimal("12"), "operario_nombre": "Pérez",
                "turno_nombre": "Mañana", "linea_nombre": "Línea 1",
            },
        ]
        mock_ctx.return_value.__enter__.return_value = cur
        mock_ctx.return_value.__exit__.return_value = False

        res = listar_tejedores_partes_anteriores(EMPRESA, FECHA_CC, [ART])
        self.assertEqual(len(res[ART]), 1)
        item = res[ART][0]
        self.assertEqual(item["fecha_parte_str"], "16/12/2026")
        self.assertEqual(item["cantidad_docenas"], 2)
        self.assertEqual(item["cantidad_pares"], 6)
        self.assertEqual(item["operario_nombre"], "Pérez")

    def test_validar_celda_parte_anterior_ok_y_none(self):
        cur = MagicMock()
        cur.fetchone.return_value = (FECHA_PARTE_ANT, "Pérez", "Mañana", "Línea 1", Decimal("24"))
        info = validar_celda_parte_anterior(EMPRESA, FECHA_CC, ART, OP_TEJEDOR, TURNO_M, LINEA_1, cursor=cur)
        self.assertIsNotNone(info)
        self.assertEqual(info["fecha_parte_str"], "16/12/2026")
        self.assertEqual(info["operario_nombre"], "Pérez")

        cur.fetchone.return_value = None
        self.assertIsNone(
            validar_celda_parte_anterior(EMPRESA, FECHA_CC, ART, 999, TURNO_M, LINEA_1, cursor=cur)
        )

    @patch("mpr.repositories.clasificacion_borrador.eliminar_borrador_cc_articulo")
    @patch("mpr.services_cc_consolidado._transferir_cc_en_cursor", return_value=(601, "0001-00000601"))
    @patch("mpr.services_cc_consolidado.validar_celda_parte_anterior")
    @patch("mpr.services_cc_consolidado._saldo_produccion_articulo", return_value=Decimal("50"))
    @patch("mpr.services_cc_consolidado.get_connection")
    def test_confirmar_2da_dias_anteriores_trazable(self, mock_conn, _mock_saldo, mock_val, mock_tx, _mock_del):
        ctx, conn, _cur = _fake_conn_ctx()
        mock_conn.return_value = ctx
        mock_val.return_value = {
            "fecha_parte": FECHA_PARTE_ANT,
            "fecha_parte_str": "16/12/2026",
            "operario_nombre": "Pérez",
            "turno_nombre": "Mañana",
            "linea_nombre": "Línea 1",
            "cantidad": Decimal("48"),
        }

        res = confirmar_cc_consolidado(
            EMPRESA, ID_USUARIO, FECHA_CC,
            {ART: {"semi": Decimal("0"), "lineas": [], "lineas_anteriores": [(OP_TEJEDOR, TURNO_M, "2da", Decimal("14"), LINEA_1)]}},
        )
        self.assertEqual(res["ok"], [ART])
        self.assertEqual(res["errores"], [])
        kw = mock_tx.call_args.kwargs
        self.assertEqual(kw["id_operario"], OP_TEJEDOR)
        self.assertEqual(kw["operario_nombre"], "Pérez")
        self.assertEqual(kw["id_mpr_turno"], TURNO_M)
        self.assertEqual(kw["id_mpr_linea"], LINEA_1)
        self.assertEqual(kw["cantidad"], Decimal("14"))
        self.assertEqual(kw["cantidad_extra"], Decimal("14"))
        self.assertIn("2da tejedor días ant.", kw["detalle_mov"])
        self.assertIn("Parte 16/12/2026", kw["detalle_mov"])
        conn.commit.assert_called_once()

    @patch("mpr.services_cc_consolidado._transferir_cc_en_cursor")
    @patch("mpr.services_cc_consolidado.validar_celda_parte_anterior", return_value=None)
    @patch("mpr.services_cc_consolidado._saldo_produccion_articulo", return_value=Decimal("50"))
    @patch("mpr.services_cc_consolidado.get_connection")
    def test_confirmar_2da_dias_anteriores_rechaza_tejedor_sin_parte_previo(self, mock_conn, _mock_saldo, _mock_val, mock_tx):
        ctx, conn, _cur = _fake_conn_ctx()
        mock_conn.return_value = ctx

        res = confirmar_cc_consolidado(
            EMPRESA, ID_USUARIO, FECHA_CC,
            {ART: {"semi": Decimal("0"), "lineas": [], "lineas_anteriores": [(999, TURNO_M, "2da", Decimal("6"), LINEA_1)]}},
        )
        self.assertEqual(res["ok"], [])
        self.assertEqual(len(res["errores"]), 1)
        self.assertIn("parte aprobado en días anteriores", res["errores"][0][1])
        mock_tx.assert_not_called()
        conn.rollback.assert_called_once()

    @patch("mpr.services_cc_consolidado._transferir_cc_en_cursor")
    @patch("mpr.services_cc_consolidado._saldo_produccion_articulo", return_value=Decimal("20"))
    @patch("mpr.services_cc_consolidado.get_connection")
    def test_confirmar_semi_mas_2da_anterior_rechaza_si_supera_saldo(self, mock_conn, _mock_saldo, mock_tx):
        ctx, conn, _cur = _fake_conn_ctx()
        mock_conn.return_value = ctx

        res = confirmar_cc_consolidado(
            EMPRESA, ID_USUARIO, FECHA_CC,
            {ART: {"semi": Decimal("12"), "lineas": [], "lineas_anteriores": [(OP_TEJEDOR, TURNO_M, "2da", Decimal("12"), LINEA_1)]}},
        )
        self.assertEqual(res["ok"], [])
        self.assertIn("supera el saldo", res["errores"][0][1])
        mock_tx.assert_not_called()
        conn.rollback.assert_called_once()

    def test_borrador_incluye_2da_dias_anteriores(self):
        from mpr.views import _lineas_borrador_desde_payload_cc

        payload = parsear_post_cc_consolidado({
            f"seg2da_ant_{ART}_op_{OP_TEJEDOR}_t_{TURNO_M}_l_{LINEA_1}_unidades": "7",
        })
        lineas = _lineas_borrador_desde_payload_cc(payload)
        self.assertEqual(len(lineas), 1)
        self.assertEqual(lineas[0]["id_operario"], OP_TEJEDOR)
        self.assertEqual(lineas[0]["id_mpr_linea"], LINEA_1)
        self.assertEqual(lineas[0]["cant_2da"], Decimal("7"))


class TestTrazabilidadReportesAuditoriaYUi(SimpleTestCase):
    """Trazabilidad en reporte por operario, auditoría pipeline y UI sin diálogos nativos."""

    @patch("mpr.repositories.transicion_lote.sumar_clasificado_rendimiento_operario")
    @patch("mpr.services.mysql_cursor")
    def test_reporte_operario_incluye_tejedor_solo_con_2da_en_periodo(self, mock_ctx, mock_clasif):
        from mpr.services import reporte_mpr_operario_parte

        cur = MagicMock()
        cur.fetchall.return_value = []
        mock_ctx.return_value.__enter__.return_value = cur
        mock_ctx.return_value.__exit__.return_value = False
        mock_clasif.return_value = {
            OP_TEJEDOR: {
                "operario_nombre": "Pérez",
                "semi": Decimal("0"),
                "segunda": Decimal("14"),
                "scrap": Decimal("0"),
            }
        }
        rep = reporte_mpr_operario_parte(EMPRESA, FECHA_CC, FECHA_CC)
        self.assertEqual(len(rep["filas"]), 1)
        self.assertEqual(rep["filas"][0]["id_operario"], OP_TEJEDOR)
        self.assertEqual(rep["filas"][0]["segunda"], 14)
        self.assertEqual(rep["filas"][0]["unidades"], 0)

    def test_auditoria_pipeline_separa_dias_anteriores_y_semi_consolidado(self):
        from mpr.auditoria_pipeline import auditar_cc_dia

        cur = MagicMock()
        cur.description = None
        # Secuencia de queries en auditar_cc_dia:
        # 1) totales (fetchone), 2) join_ms (fetchone), 3) fab (fetchall),
        # 4) cls (fetchall), 5) n_dups (fetchone), 6) dups (fetchall)
        cur.fetchone.side_effect = [
            {"n_rows": 2, "pares": 38, "qty_extra": 14, "semi": 24, "seg": 14, "scrap": 0, "ops": 1},
            {"sin_ms": 0, "fecha_diff": 0, "tipo_raro": 0, "ms_anulado": 0, "sin_cuerpostock": 0},
            {"n_grupos_dup": 0},
        ]
        cur.fetchall.side_effect = [
            [],  # Sin parte el 17/12
            [
                {"id_articulo": ART, "id_operario": None, "id_mpr_turno": None, "cls": 24, "extra": 0},
                {"id_articulo": ART, "id_operario": OP_TEJEDOR, "id_mpr_turno": TURNO_M, "cls": 14, "extra": 14},
            ],
            [],
        ]
        res = auditar_cc_dia(cur, FECHA_CC)
        self.assertEqual(res["cc_sin_parte_n"], 0)
        self.assertEqual(res["cc_dias_anteriores_n"], 1)
        self.assertEqual(res["cc_semi_consolidado_n"], 1)
        self.assertEqual(res["alertas"], [])

    def test_template_sin_dialogos_nativos_y_con_semi_extra_y_modal_2da_ant(self):
        tpl = (
            Path(__file__).resolve().parents[1]
            / "templates" / "mpr" / "clasificacion_produccion.html"
        ).read_text(encoding="utf-8")
        # Sin alert/confirm/prompt nativos
        self.assertIsNone(re.search(r"\b(?:window\.)?(?:alert|confirm|prompt)\s*\(", tpl))
        # Semi adicional + Modal Synap 2da días anteriores
        self.assertIn('prefix="semi_extra"', tpl)
        self.assertIn("+ Agregar Semi", tpl)
        self.assertIn("+ 2da días ant.", tpl)
        self.assertIn("seg2da_ant_", tpl)
        self.assertIn("no tiene parte aprobado el {{ fecha_str }}", tpl)


class _AncestrosModal2daAntParser(HTMLParser):
    """Recorre el HTML renderizado y registra si el modal 2da días ant. quedó dentro de la section Alpine."""

    VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.pila = []
        self.modal_encontrado = False
        self.modal_dentro_section = False
        self.modal_dentro_form = False
        self.boton_dentro_section = False

    def _revisar(self, tag, attrs):
        a = dict(attrs)
        if "data-btn-2da-ant" in a:
            self.boton_dentro_section = any(
                t == "section" and (x.get("x-data") or "").startswith("clasificacionProduccion(")
                for t, x in self.pila
            ) or (tag == "section")
        if a.get("aria-labelledby") == "titulo-modal-2da-ant":
            self.modal_encontrado = True
            self.modal_dentro_section = any(
                t == "section" and (x.get("x-data") or "").startswith("clasificacionProduccion(")
                for t, x in self.pila
            )
            self.modal_dentro_form = any(t == "form" for t, _ in self.pila)

    def handle_starttag(self, tag, attrs):
        self._revisar(tag, attrs)
        if tag not in self.VOID:
            self.pila.append((tag, dict(attrs)))

    def handle_startendtag(self, tag, attrs):
        self._revisar(tag, attrs)

    def handle_endtag(self, tag):
        for i in range(len(self.pila) - 1, -1, -1):
            if self.pila[i][0] == tag:
                del self.pila[i:]
                break


class TestModal2daDiasAnterioresDentroDeAlpine(SimpleTestCase):
    """El modal «+ 2da días ant.» debe ser descendiente de section[x-data="clasificacionProduccion()"].

    Si queda fuera (p. ej. por un </div> que cierra antes la section al renderizar la página completa
    con base_mpr/base_app), Alpine evalúa modal2daAnt fuera del componente y tira
    «ReferenceError: modal2daAnt is not defined», por lo que el botón no abre nada.
    """

    def _render(self):
        from django.contrib.sessions.backends.db import SessionStore
        from django.template.loader import render_to_string

        opcion = {
            "id_operario": OP_TEJEDOR, "operario_nombre": "Tejedor prueba",
            "id_mpr_turno": TURNO_M, "turno_nombre": "Mañana",
            "id_mpr_linea": LINEA_1, "linea_nombre": "Fila 1",
            "fecha_parte_str": "16/12/2026", "cantidad_parte": 54,
            "cantidad_docenas": 4, "cantidad_pares": 6,
        }
        bloque = {
            "id_articulo": ART, "codigo_manual": "A1", "descripcion": "Media prueba",
            "filas": [{
                "id_articulo": ART, "id_operario": None, "id_mpr_turno": None, "id_mpr_linea": None,
                "operario_nombre": "Sin operario en el parte", "turno_nombre": "—", "linea_nombre": "—",
                "fabricado": Decimal("0"), "huerfano": True, "editable_2da_scrap": False,
                "clasificado_segunda": 0, "clasificado_scrap": 0, "borrador_segunda": 0, "borrador_scrap": 0,
            }],
            "huerfano": True, "tiene_operarios": False, "solo_lectura": False,
            "saldo_produccion": 174.0, "saldo_produccion_docenas": 14, "saldo_produccion_pares": 6,
            "semi_mostrar": 0, "semi_mostrar_docenas": 0, "semi_mostrar_pares": 0, "ini_semi_input": 0,
            "borrador_2da_anteriores": [], "tejedores_anteriores": [opcion],
        }
        ctx = {
            "bloques": [bloque], "tejedores_anteriores_map": {str(ART): [opcion]},
            "filas_vacio": False, "hay_filas_editables": True, "requiere_fecha": False,
            "fecha_str": "17/12/2026", "fecha_hoy": "18/12/2026", "confirmadas_ocultas": 0,
            "bloqueos": [], "unidades_por_docena_clasificacion": 12, "clasificacion_feedback": None,
            "url_registrar": "#", "cc_solicitud": "x", "titulo_pantalla": "Control de calidad",
            "aviso_borrador": "",
        }
        req = RequestFactory().get("/mpr/tablero-produccion/clasificacion-produccion/?fecha=17/12/2026")
        req.session = SessionStore()
        req.session["user"] = {"id_usuario": ID_USUARIO, "nombre": "x", "usuario": "x"}
        req.user = {"email": "x", "nombre": "x", "is_authenticated": True}
        return render_to_string("mpr/clasificacion_produccion.html", ctx, request=req)

    def test_modal_2da_ant_es_descendiente_de_section_alpine(self):
        html = self._render()
        # Página completa con el layout base (el bug solo se manifiesta con la base renderizada).
        self.assertIn("<html", html.lower())
        self.assertIn('data-btn-2da-ant="%s"' % ART, html)
        p = _AncestrosModal2daAntParser()
        p.feed(html)
        self.assertTrue(p.modal_encontrado, "No se encontró el modal de 2da días anteriores")
        self.assertTrue(p.boton_dentro_section)
        self.assertTrue(
            p.modal_dentro_section,
            "El modal «+ 2da días ant.» quedó fuera de section[x-data=\"clasificacionProduccion()\"]",
        )
        self.assertFalse(p.modal_dentro_form, "El modal no debe quedar dentro del formulario de CC")
