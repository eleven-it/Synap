from contextlib import nullcontext
from datetime import date
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from mpr.repositories.parte_movil import crear_o_actualizar_parte_movil


class ParteMovilMultiLineaTest(SimpleTestCase):
    def setUp(self):
        self.conn = MagicMock()
        self.cursor = self.conn.cursor.return_value
        self.patch_conn = patch("mpr.repositories.parte_movil.get_mysql_connection", return_value=nullcontext(self.conn))
        self.patch_roster = patch("mpr.repositories.turno_roster.lineas_roster_en_cursor", return_value=[1, 3])
        self.patch_conn.start()
        self.patch_roster.start()
        self.addCleanup(self.patch_conn.stop)
        self.addCleanup(self.patch_roster.stop)

    def guardar(self, cantidad):
        return crear_o_actualizar_parte_movil(
            "test_multilinea", date(2026, 12, 8), 2, 11, 20, "Julia",
            [{"id_articulo": 35, "id_mpr_maquina": 23, "cantidad_declarada": cantidad}],
        )

    def test_guardado_parcial_solo_actualiza_la_maquina_enviada(self):
        self.cursor.fetchone.side_effect = [
            {"id_mpr_parte": 10, "uuid_parte": "part", "estado": "borrador", "movimiento_fisico_ok": 0},
            None, {"id_mpr_linea": 3, "nombre": "M23"}, (1,), (1,),
        ]
        self.cursor.fetchall.return_value = [{"id_mpr_linea": 3}]
        self.assertEqual(self.guardar(56), (10, "part"))
        deletes = [c.args for c in self.cursor.execute.call_args_list if "DELETE FROM mpr_parte_linea" in c.args[0]]
        self.assertEqual(len(deletes), 1)
        self.assertEqual(deletes[0][1], [10, 23, 35])
        inserts = [c.args[1] for c in self.cursor.execute.call_args_list if "INSERT INTO mpr_parte_linea" in c.args[0]]
        self.assertEqual(inserts[0][-2:], [3, 56])
        self.conn.commit.assert_called_once()

    def test_no_persiste_maquina_de_una_linea_no_asignada(self):
        self.cursor.fetchone.side_effect = [
            {"id_mpr_parte": 10, "uuid_parte": "part", "estado": "borrador", "movimiento_fisico_ok": 0},
            None, {"id_mpr_linea": 9, "nombre": "M23"},
        ]
        with self.assertRaisesRegex(ValueError, "no pertenece"):
            self.guardar(56)
        self.conn.commit.assert_not_called()
        self.conn.rollback.assert_called_once()

    def test_no_reatribuye_un_registro_existente_si_cambio_la_maquina(self):
        self.cursor.fetchone.side_effect = [
            {"id_mpr_parte": 10, "uuid_parte": "part", "estado": "borrador", "movimiento_fisico_ok": 0},
            None, {"id_mpr_linea": 3, "nombre": "M23"}, (1,),
        ]
        self.cursor.fetchall.return_value = [{"id_mpr_linea": 1}]
        with self.assertRaisesRegex(ValueError, "cambió de línea"):
            self.guardar(56)
        self.conn.commit.assert_not_called()
        self.conn.rollback.assert_called_once()
