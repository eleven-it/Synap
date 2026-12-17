"""Atribución exacta de Segunda/Scrap, límites, histórico y reenvío parcial."""
from datetime import date
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

from mpr.repositories.clasificacion_borrador import _lineas_cc_consolidado_validas
from mpr.repositories.transicion_lote import (
    crear_transicion_lote_en_cursor,
    desglose_cc_confirmado_por_celda_fecha,
)
from mpr.services_cc_consolidado import (
    acumular_celdas_cc_por_linea,
    confirmar_cc_consolidado,
    construir_bloques_cc_articulo,
    parsear_post_cc_consolidado,
)

FECHA = date(2026, 12, 8)
SOLICITUD = "ca00bb1e-8d52-430c-b68a-15f2e89290ee"
EMPRESA = "empresa"
CELDA_A = (11, 20, 1, 101)
CELDA_B = (11, 20, 1, 102)
CELDA_HISTORICA = (11, 20, 1, None)


class CcProduccionPorLineaTest(SimpleTestCase):
    def test_colapsa_maquinas_dentro_de_cada_linea_y_respeta_historico(self):
        cursor = MagicMock()
        cursor.fetchall.return_value = [
            (1, 11, 20, 1, 101, 6, "Ana", "Tarde", "A", 0),
            (1, 11, 20, 1, 101, 4, "Ana", "Tarde", "A", 0),
            (1, 11, 20, 1, 102, 20, "Ana", "Tarde", "B", 0),
            (1, 11, 20, 1, 102, -2, None, "Tarde", "B", 1),
            (2, 11, 20, 1, None, 7, "Ana", "Tarde", None, 0),
            (2, 11, 20, 1, None, -2, None, "Tarde", None, 1),
            (3, 11, 20, 1, 102, 9, "Ana", "Tarde", "B", 0),
            (3, 11, 20, 1, None, -4, None, "Tarde", None, 1),
        ]
        celdas = acumular_celdas_cc_por_linea(EMPRESA, FECHA, id_articulo=11, cursor=cursor)
        self.assertEqual({clave: c["cantidad"] for clave, c in celdas.items()}, {
            CELDA_A: Decimal(10),
            CELDA_B: Decimal(23),
            CELDA_HISTORICA: Decimal(5),
        })
        sql, parametros = cursor.execute.call_args.args
        self.assertEqual(parametros, [FECHA, 11, FECHA, 11])
        self.assertEqual(sql.count("p.estado = 'aprobado'"), 2)
        self.assertNotIn("mpr_maquina_linea", sql)

    def test_no_atribuye_ajuste_ambiguo_a_una_linea_arbitraria(self):
        cursor = MagicMock()
        cursor.fetchall.return_value = [
            (1, 11, 20, 1, 101, 10, "Ana", "Tarde", "A", 0),
            (1, 11, 20, 1, 102, 20, "Ana", "Tarde", "B", 0),
            (1, 11, 20, 1, None, -4, None, "Tarde", None, 1),
        ]
        celdas = acumular_celdas_cc_por_linea(EMPRESA, FECHA, cursor=cursor)
        self.assertEqual(set(celdas), {CELDA_A, CELDA_B})
        self.assertTrue(all(c["ajuste_sin_linea"] for c in celdas.values()))

    def test_parser_y_borrador_preservan_dos_lineas_mismo_operario_turno(self):
        payload = parsear_post_cc_consolidado({
            "semi_11_unidades": "20",
            "seg2da_11_op_20_t_1_l_101_docenas": "1",
            "seg2da_11_op_20_t_1_l_101_unidades": "2",
            "scrap_11_op_20_t_1_l_102_unidades": "3",
            "scrap_11_op_20_t_1_unidades": "1",
        })
        self.assertEqual(payload[11], {
            "semi": Decimal(20),
            "lineas": [
                (20, 1, "scrap", Decimal(1)),
                (20, 1, "2da", Decimal(14), 101),
                (20, 1, "scrap", Decimal(3), 102),
            ],
        })
        from mpr.views import _lineas_borrador_desde_payload_cc

        filas = _lineas_cc_consolidado_validas(_lineas_borrador_desde_payload_cc(payload))
        self.assertEqual(
            {(f["id_operario"], f["id_mpr_linea"]): (f["cant_semi"], f["cant_2da"], f["cant_scrap"])
             for f in filas},
            {(0, 0): (20, 0, 0), (20, 0): (0, 0, 1), (20, 101): (0, 14, 0), (20, 102): (0, 0, 3)},
        )

    def test_ledger_expone_historico_y_no_confunde_lineas(self):
        cursor = MagicMock()
        cursor.fetchall.return_value = [
            (*CELDA_A, "2daSeleccion", "Ana", "A", 5),
            (*CELDA_B, "Scrap", "Ana", "B", 3),
            (*CELDA_HISTORICA, "2daSeleccion", "Ana", None, 2),
        ]
        resultado = desglose_cc_confirmado_por_celda_fecha(EMPRESA, FECHA, [11], cursor=cursor)
        self.assertEqual({k: (v["segunda"], v["scrap"]) for k, v in resultado.items()}, {
            CELDA_A: (5, 0),
            CELDA_B: (0, 3),
            CELDA_HISTORICA: (2, 0),
        })

    @patch("mpr.repositories.clasificacion_borrador.tiene_borrador", return_value=False)
    @patch("mpr.repositories.clasificacion_borrador.tiene_borrador_cc_consolidado", return_value=True)
    @patch("mpr.repositories.clasificacion_borrador.listar_lineas_borrador_cc_consolidado", return_value=[
        {"id_articulo": 11, "id_operario": 20, "id_mpr_turno": 1, "id_mpr_linea": 102, "cant_scrap": 2},
    ])
    @patch("mpr.repositories.transicion_lote.desglose_cc_confirmado_por_celda_fecha", return_value={
        CELDA_A: {"segunda": Decimal(4)},
        CELDA_HISTORICA: {"segunda": Decimal(3), "operario_nombre": "Ana"},
    })
    @patch("mpr.repositories.transicion_lote.semi_agregado_por_articulo_fecha", return_value={11: Decimal(40)})
    @patch("mpr.services._fetch_descripciones_articulo", return_value={11: ("11", "Artículo")})
    @patch("mpr.services_cc_consolidado._nombres_turno", return_value={1: "Tarde"})
    @patch("mpr.services_cc_consolidado._pivot_saldo_produccion", return_value={11: {"Produccion": 50}})
    @patch("mpr.services_cc_consolidado.acumular_celdas_cc_por_linea", return_value={
        CELDA_A: {"cantidad": Decimal(10), "linea_nombre": "A", "turno_nombre": "Tarde"},
        CELDA_B: {"cantidad": Decimal(12), "linea_nombre": "B", "turno_nombre": "Tarde"},
    })
    def test_grilla_conserva_parcial_draft_e_historico_por_linea(self, *_mocks):
        bloque = construir_bloques_cc_articulo(EMPRESA, FECHA)["bloques"][0]
        filas = {f["id_mpr_linea"]: f for f in bloque["filas"]}
        self.assertEqual(bloque["semi_mostrar"], 40)
        self.assertEqual(filas[101]["clasificado_segunda"], 4)
        self.assertEqual(filas[101]["remanente_2da_scrap"], Decimal(6))
        self.assertTrue(filas[101]["editable_2da_scrap"])
        self.assertEqual(filas[102]["borrador_scrap"], Decimal(2))
        self.assertEqual(filas[None]["clasificado_segunda"], 3)
        self.assertFalse(filas[None]["editable_2da_scrap"])
        pendiente = construir_bloques_cc_articulo(EMPRESA, FECHA, solo_pendiente=True)
        self.assertEqual({f["id_mpr_linea"] for f in pendiente["bloques"][0]["filas"]}, {101, 102})


class CcConfirmacionPorLineaTest(SimpleTestCase):
    def setUp(self):
        self.conn = MagicMock()
        self.cursor = self.conn.cursor.return_value
        self.celdas = {
            CELDA_A: {"cantidad": Decimal(10), "operario_nombre": "Ana"},
            CELDA_B: {"cantidad": Decimal(20), "operario_nombre": "Ana"},
        }
        self.patches = {
            "get_connection": patch("mpr.services_cc_consolidado.get_connection"),
            "saldo": patch("mpr.services_cc_consolidado._saldo_produccion_articulo", return_value=Decimal(50)),
            "parte": patch("mpr.services_cc_consolidado.acumular_celdas_cc_por_linea", return_value=self.celdas),
            "previo": patch("mpr.repositories.transicion_lote.clasificado_segunda_scrap_por_celda_fecha", return_value={}),
            "reenvio": patch("mpr.repositories.transicion_lote.cc_solicitud_confirmada_en_cursor", return_value=False),
            "transferir": patch("mpr.services_cc_consolidado._transferir_cc_en_cursor", return_value=(123, "M-123")),
            "borrar": patch("mpr.repositories.clasificacion_borrador.eliminar_borrador_cc_articulo"),
        }
        for nombre, parche in self.patches.items():
            setattr(self, nombre, parche.start())
            self.addCleanup(parche.stop)
        self.get_connection.return_value.__enter__.return_value = self.conn

    def _confirmar(self, *lineas, semi=0, solicitud=SOLICITUD):
        return confirmar_cc_consolidado(EMPRESA, 4, FECHA, {
            11: {"semi": semi, "lineas": lineas},
        }, id_solicitud_cc=solicitud)

    def test_no_permite_combinar_cupos_de_dos_lineas(self):
        self.previo.return_value = {CELDA_A: Decimal(4)}
        resultado = self._confirmar((20, 1, "2da", 4, 101), (20, 1, "scrap", 3, 101))
        self.assertEqual(resultado["ok"], [])
        self.assertIn("quedan 6 pares", resultado["errores"][0][1])
        self.transferir.assert_not_called()
        self.borrar.assert_not_called()

    def test_no_admite_linea_ajena_ni_formulario_sin_linea_para_parte_nuevo(self):
        for linea in ((20, 1, "2da", 1, 903), (20, 1, "2da", 1)):
            with self.subTest(linea=linea):
                resultado = self._confirmar(linea)
                self.assertEqual(resultado["ok"], [])
                self.assertIn("línea registrados", resultado["errores"][0][1])
        self.transferir.assert_not_called()

    def test_validacion_global_comparte_saldo_con_semi(self):
        self.saldo.return_value = Decimal(11)
        resultado = self._confirmar((20, 1, "2da", 4, 101), (20, 1, "scrap", 4, 102), semi=4)
        self.assertIn("supera el saldo Producción", resultado["errores"][0][1])
        self.transferir.assert_not_called()

    def test_guarda_linea_para_cada_destino_y_semi_sin_atribucion(self):
        resultado = self._confirmar((20, 1, "2da", 4, 101), (20, 1, "scrap", 5, 102), semi=6)
        self.assertEqual(resultado["ok"], [11])
        self.assertEqual([c.kwargs["id_mpr_linea"] for c in self.transferir.call_args_list], [101, 102, None])
        self.assertEqual([c.kwargs["id_operario"] for c in self.transferir.call_args_list], [20, 20, None])
        self.assertEqual([c.kwargs["id_solicitud_cc"] for c in self.transferir.call_args_list], [SOLICITUD] * 3)
        self.borrar.assert_called_once_with(EMPRESA, FECHA, 11, cursor=self.cursor)
        self.conn.commit.assert_called_once()
        self.assertIs(self.parte.call_args.kwargs["cursor"], self.cursor)
        self.assertIs(self.previo.call_args.kwargs["cursor"], self.cursor)

    def test_fallo_segundo_movimiento_no_reporta_comprobante_ni_consumo(self):
        self.transferir.side_effect = [(123, "M-123"), RuntimeError("fallo inyectado")]
        resultado = self._confirmar((20, 1, "2da", 4, 101), (20, 1, "scrap", 5, 102))
        self.assertEqual(resultado["comprobantes"], [])
        self.conn.rollback.assert_called_once()
        self.conn.commit.assert_not_called()
        self.borrar.assert_not_called()

    def test_reenvio_parcial_no_duplica_articulo_ya_confirmado(self):
        self.reenvio.side_effect = [True, False]
        self.saldo.side_effect = [Decimal(0), Decimal(6)]
        resultado = confirmar_cc_consolidado(EMPRESA, 4, FECHA, {
            11: {"semi": 4, "lineas": []},
            12: {"semi": 6, "lineas": []},
        }, id_solicitud_cc=SOLICITUD)
        self.assertEqual(resultado["ok"], [11, 12])
        self.transferir.assert_called_once()
        self.assertEqual(self.transferir.call_args.kwargs["id_articulo"], 12)
        self.borrar.assert_called_once_with(EMPRESA, FECHA, 12, cursor=self.cursor)

    def test_insert_ledger_conserva_atribucion_y_solicitud(self):
        self.cursor.lastrowid = 12
        self.assertEqual(crear_transicion_lote_en_cursor(
            self.cursor, 11, "Produccion", "Scrap", Decimal(4), 123, 4,
            id_operario=20, id_mpr_turno=1, id_mpr_linea=102,
            fecha_produccion=FECHA, id_solicitud_cc=SOLICITUD,
        ), 12)
        self.assertEqual(self.cursor.execute.call_args.args[1][-2:], [102, SOLICITUD])
