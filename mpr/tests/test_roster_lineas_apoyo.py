"""Líneas principal y de apoyo en un único roster (operario, fecha, turno)."""
from contextlib import contextmanager
from datetime import date
from unittest.mock import MagicMock, patch

import MySQLdb
from django.test import SimpleTestCase

from core.services.legacy_mysql_schema import catalog
from mpr.repositories import turno_roster as repo
from mpr.services import operarios_roster_por_linea, set_linea_override_roster

EMPRESA = "EmpresaTest"
FECHA = date(2026, 8, 4)
FECHA_STR = "04/08/2026"
OPERARIO = 7
TURNO = 2


def _ids(*ids):
    return [{"id_mpr_linea": lid} for lid in ids]


class TestResolverLineas(SimpleTestCase):
    def test_principal_override_primera_y_apoyos_sin_repetirla(self):
        cursor = MagicMock()
        cursor.fetchone.return_value = {"id_mpr_roster_dia": 90, "id_mpr_linea": 4}
        cursor.fetchall.return_value = _ids(2, 4, 8)
        self.assertEqual(repo.lineas_roster_en_cursor(cursor, FECHA, OPERARIO, TURNO), [4, 2, 8])
        self.assertEqual(cursor.execute.call_args_list[0].args[1], [FECHA, OPERARIO, TURNO])
        self.assertIn("l.activo = 1", cursor.execute.call_args_list[1].args[0])

    def test_principal_habitual_y_bloqueo_atribuible_al_turno(self):
        cursor = MagicMock()
        cursor.fetchone.side_effect = [{"id_mpr_roster_dia": 90, "id_mpr_linea": None}, {"id_mpr_linea": 3}]
        cursor.fetchall.return_value = _ids(1, 9)
        self.assertEqual(
            repo.lineas_roster_en_cursor(cursor, FECHA, OPERARIO, TURNO, bloquear=True),
            [3, 1, 9],
        )
        self.assertIn("FOR UPDATE", cursor.execute.call_args_list[0].args[0])

    def test_sin_asignacion_no_autoriza_por_habitual(self):
        cursor = MagicMock()
        cursor.fetchone.return_value = None
        self.assertEqual(repo.lineas_roster_en_cursor(cursor, FECHA, OPERARIO, TURNO), [])
        cursor.execute.assert_called_once()

    def test_esquema_legacy_sin_detalle_conserva_principal(self):
        cursor = MagicMock()
        cursor.fetchone.return_value = {"id_mpr_roster_dia": 90, "id_mpr_linea": 4}

        def execute(sql, _params):
            if "mpr_roster_linea_apoyo" in sql:
                raise MySQLdb.ProgrammingError(1146, "Table 'test.mpr_roster_linea_apoyo' doesn't exist")

        cursor.execute.side_effect = execute
        self.assertEqual(repo.lineas_roster_en_cursor(cursor, FECHA, OPERARIO, TURNO), [4])


class TestEditorLineas(SimpleTestCase):
    def _cursor(self, apoyos=(), activas=(), *, principal=1, habitual=1, ledger=(), cc=None):
        cursor = MagicMock()
        cursor.fetchone.side_effect = [
            {"id_mpr_roster_dia": 90, "id_mpr_linea": principal},
            {"id_mpr_linea": habitual} if habitual else None,
            cc,
        ]
        cursor.fetchall.side_effect = [_ids(*apoyos), _ids(*activas), ledger]
        return cursor

    def _editar(self, cursor, principal, apoyos=None):
        with patch.object(repo, "mysql_cursor") as ctx:
            ctx.return_value.__enter__.return_value = cursor
            result = repo.actualizar_lineas_roster(EMPRESA, FECHA, OPERARIO, TURNO, principal, apoyos)
        ctx.assert_called_once_with(EMPRESA, dict_cursor=True)
        self.assertEqual(cursor.execute.call_args_list[0].args[0], "START TRANSACTION")
        self.assertIn("FOR UPDATE", cursor.execute.call_args_list[1].args[0])
        return result

    def _assert_no_escritura(self, cursor):
        for llamado in cursor.execute.call_args_list:
            self.assertFalse(llamado.args[0].lstrip().startswith(("UPDATE ", "DELETE ", "INSERT ")))
        cursor.executemany.assert_not_called()

    def test_reemplaza_principal_y_agrega_dos_apoyos_al_mismo_roster(self):
        cursor = self._cursor(apoyos=(4,), activas=(1, 2, 3))
        self.assertIsNone(self._editar(cursor, 2, [3, 1]))
        sql = [(inv.args[0].strip(), inv.args[1]) for inv in cursor.execute.call_args_list if len(inv.args) == 2]
        self.assertIn(("UPDATE mpr_roster_dia SET id_mpr_linea = %s WHERE id_mpr_roster_dia = %s", [2, 90]), sql)
        self.assertIn([90, 4], [args for stmt, args in sql if stmt.startswith("DELETE ")])
        self.assertEqual(cursor.executemany.call_args.args[1], [(90, 1), (90, 3)])

    def test_error_insert_restaura_tambien_la_principal(self):
        cursor = self._cursor(activas=(2, 3))
        cursor.executemany.side_effect = MySQLdb.IntegrityError("simulado")
        conexion = MagicMock()

        @contextmanager
        def contexto(_base):
            yield conexion

        conexion.cursor.return_value = cursor
        with patch("core.mysql_pool.get_connection", contexto), self.assertRaises(MySQLdb.IntegrityError):
            repo.actualizar_lineas_roster(EMPRESA, FECHA, OPERARIO, TURNO, 2, [3])
        conexion.rollback.assert_called_once_with()
        conexion.commit.assert_not_called()

    def test_no_borra_apoyo_si_perderia_cantidades_de_borrador(self):
        cursor = self._cursor(
            apoyos=(2, 3), activas=(1, 3),
            ledger=[{"estado": "borrador", "movimiento_fisico_ok": 0, "id_mpr_linea": 2}],
        )
        self.assertIn("parte borrador", self._editar(cursor, 1, [3]))
        self._assert_no_escritura(cursor)

    def test_borrador_de_otra_linea_no_bloquea_quitar_apoyo_sin_uso(self):
        cursor = self._cursor(
            apoyos=(2, 3), activas=(1, 2),
            ledger=[{"estado": "pendiente", "movimiento_fisico_ok": 0, "id_mpr_linea": 2}],
        )
        self.assertIsNone(self._editar(cursor, 1, [2]))
        self.assertTrue(cursor.execute.call_args.args[0].startswith("DELETE FROM mpr_roster_linea_apoyo"))
        self.assertEqual(cursor.execute.call_args.args[1], [90, 3])

    def test_no_cambia_interpretacion_de_borrador_legacy_al_reasignar_principal(self):
        cursor = self._cursor(
            activas=(1, 3), ledger=[{"estado": "borrador", "movimiento_fisico_ok": 0, "id_mpr_linea": None}],
        )
        self.assertIn("sin línea registrada", self._editar(cursor, 3, [1]))
        self._assert_no_escritura(cursor)

    def test_no_modifica_teniendo_control_de_calidad(self):
        cursor = self._cursor(activas=(1, 2), cc={"1": 1})
        self.assertIn("control de calidad", self._editar(cursor, 1, [2]))
        self._assert_no_escritura(cursor)

    def test_no_modifica_teniendo_parte_aprobado(self):
        cursor = self._cursor(activas=(1, 2), ledger=[{"estado": "aprobado", "movimiento_fisico_ok": 1}])
        self.assertIn("aprobado", self._editar(cursor, 1, [2]))
        self._assert_no_escritura(cursor)

    def test_apoyo_omitido_conserva_existentes(self):
        cursor = self._cursor(apoyos=(2, 3), activas=(2, 3, 5))
        self.assertIsNone(self._editar(cursor, 5))
        self.assertTrue(cursor.execute.call_args.args[0].startswith("UPDATE mpr_roster_dia"))
        cursor.executemany.assert_not_called()

    def test_rechaza_apoyos_duplicados_principal_e_inactivos(self):
        for apoyos, activas, mensaje in (([2, 2], (1, 2), "repetir"), ([1], (1,), "principal"), ([2], (1,), "activas")):
            with self.subTest(apoyos=apoyos):
                cursor = self._cursor(activas=activas)
                self.assertIn(mensaje, self._editar(cursor, 1, apoyos))
                self._assert_no_escritura(cursor)

    def test_edicion_sin_detalle_y_vaciado_tienen_distinta_semantica(self):
        with patch("mpr.services.obtener_operario", return_value={"id": OPERARIO}), patch.object(
            repo, "roster_turno_asignado", return_value=True,
        ), patch("mpr.services._motivo_bloqueo_roster_celda", return_value=None), patch.object(
            repo, "actualizar_lineas_roster", return_value=None,
        ) as actualizar:
            self.assertEqual(set_linea_override_roster(EMPRESA, FECHA_STR, OPERARIO, TURNO), (True, None))
            self.assertIsNone(actualizar.call_args.args[-1])
            self.assertEqual(
                set_linea_override_roster(EMPRESA, FECHA_STR, OPERARIO, TURNO, ids_linea_apoyo=[]),
                (True, None),
            )
            self.assertEqual(actualizar.call_args.args[-1], [])

    def test_borrador_concurrente_impide_quitar_turno(self):
        cursor = self._cursor()
        cursor.fetchone.side_effect = [{"id_mpr_roster_dia": 90}, None]
        cursor.fetchall.side_effect = [[{"estado": "borrador", "movimiento_fisico_ok": 0}]]
        with patch.object(repo, "mysql_cursor") as ctx:
            ctx.return_value.__enter__.return_value = cursor
            with self.assertRaisesMessage(repo.CambioRosterBloqueado, "parte borrador/pendiente"):
                repo.eliminar_roster_turno(EMPRESA, FECHA, OPERARIO, TURNO, validar=True)
        self._assert_no_escritura(cursor)


class TestRosterApoyosEnPlanilla(SimpleTestCase):
    def test_operario_aparece_en_su_principal_y_en_sus_apoyos_activos(self):
        filas = [{
            "id_operario": OPERARIO, "id_mpr_turno": TURNO, "nombre_turno": "Mañana",
            "id_mpr_linea": None, "lineas_apoyo": [
                {"id": 5, "activo": True}, {"id": 6, "activo": False},
            ],
        }]
        with patch.object(repo, "listar_roster_rango", return_value=filas), patch(
            "mpr.repositories.operario_linea.lineas_habituales_vigentes", return_value={OPERARIO: 3},
        ), patch("mpr.services.listar_turnos", return_value=[]), patch(
            "mpr.services.listar_empleados_operarios", return_value=[{"id": OPERARIO, "label": "Juana"}],
        ):
            resultado = operarios_roster_por_linea(EMPRESA, FECHA, [3, 5, 6])
        self.assertEqual([resultado[i]["manana"] for i in (3, 5, 6)], ["JUANA", "JUANA", ""])


class TestProveedorRosterApoyos(SimpleTestCase):
    def test_crea_solo_tabla_hija_idempotente_y_cascada_del_roster(self):
        conexion = MagicMock()
        with patch.object(catalog, "nombre_tabla_real", side_effect=lambda _cursor, table: table), patch.object(
            catalog, "columna_existe", return_value=True,
        ):
            result = catalog.run_mpr_roster_lineas_apoyo_mysql(conexion)
        self.assertTrue(result["success"], result)
        conexion.commit.assert_called_once_with()
        cursor = conexion.cursor.return_value
        cursor.execute.assert_called_once()
        sql = cursor.execute.call_args.args[0]
        self.assertIn("CREATE TABLE IF NOT EXISTS mpr_roster_linea_apoyo", sql)
        self.assertIn("PRIMARY KEY (id_mpr_roster_dia, id_mpr_linea)", sql)
        self.assertIn("ON DELETE CASCADE", sql)
        self.assertNotIn("ALTER TABLE", sql)
