"""Casos de control del envío diferido y de la recepción con presentaciones."""

import json
from contextlib import contextmanager
from datetime import date
from decimal import Decimal
from unittest.mock import patch

from django.test import SimpleTestCase

from stock.services import transferencia_recepcion as svc


PRESENTACION = {
    "lote": False, "serie": False, "unidades_display": 6,
    "multiplicador_comp": 2, "displays_bulto": 2,
}


class CursorFalso:
    def __init__(self, row=None):
        self.row = row
        self.sql = []
        self.lastrowid = 47
        self.rowcount = 1

    def execute(self, sql, params=None):
        self.sql.append((sql, params or []))
        self.last_sql = sql

    def fetchone(self):
        if "FROM deposito WHERE CodDeposito" in getattr(self, "last_sql", ""):
            return {"CodDeposito": 2}
        if "FROM comp_ped WHERE CodigoMovimiento" in getattr(self, "last_sql", ""):
            return (123,)
        if "SELECT id FROM synap_transferencia_pendiente" in getattr(self, "last_sql", ""):
            return None
        return self.row


class ConexionFalsa:
    def __init__(self, cursor):
        self._cursor = cursor
        self.commits = 0
        self.rollbacks = 0

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def autocommit(self, value):
        self.autocommit_value = value

    def cursor(self, *_):
        return self._cursor

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1


class PoolFalso:
    def __init__(self, conn):
        self.conn = conn

    def get_connection(self, _):
        return self.conn


@contextmanager
def cursor_contexto(cursor):
    yield cursor


class TransferenciaRecepcionTests(SimpleTestCase):
    def test_busqueda_transferencias_filtra_antes_del_limite_y_muestra_depositos(self):
        class CursorLista:
            def execute(self, sql, params):
                self.sql = sql
                self.params = params

            def fetchall(self):
                return [{
                    "id": 12, "deposito_origen": 3, "deposito_destino": 4,
                    "nombre_origen": "Central", "nombre_destino": "Sucursal Norte",
                }]

        cursor = CursorLista()
        with patch.object(svc, "asegurar_esquema"), patch.object(
            svc, "_depositos_recepcion_permitidos", return_value={4}
        ), patch.object(
            svc, "mysql_cursor", return_value=cursor_contexto(cursor)
        ):
            resultado = svc.listar_transferencias(
                "db", 8, 5, puede_recibir=True,
                filtros={"numero": "#12", "usuario": "Ana", "deposito": "Norte",
                         "estado": "Pendiente", "desde": "2026-12-01", "hasta": "2026-12-17"},
            )
        self.assertEqual(resultado[0]["nombre_destino"], "Sucursal Norte")
        self.assertIn("d_origen.NombreDeposito", cursor.sql)
        self.assertIn("d_destino.NombreDeposito", cursor.sql)
        self.assertIn("(t.id_usuario_envio = %s OR t.deposito_destino IN (%s))", cursor.sql)
        self.assertLess(cursor.sql.index("t.id = %s"), cursor.sql.index("LIMIT 200"))
        self.assertEqual(
            cursor.params,
            [5, 4, 12, "%Ana%", "%Ana%", "%Norte%", "%Norte%",
             "Pendiente", date(2026, 12, 1), date(2026, 12, 18)],
        )

    def test_busqueda_sin_permiso_recepcion_consulta_solo_envios_propios(self):
        class CursorLista:
            def execute(self, sql, params):
                self.sql = sql
                self.params = params

            def fetchall(self):
                return []

        cursor = CursorLista()
        with patch.object(svc, "asegurar_esquema"), patch.object(
            svc, "_depositos_recepcion_permitidos"
        ) as depositos, patch.object(
            svc, "mysql_cursor", return_value=cursor_contexto(cursor)
        ):
            svc.listar_transferencias("db", 8, 5, puede_recibir=False)
        depositos.assert_not_called()
        self.assertIn("WHERE t.id_usuario_envio = %s", cursor.sql)
        self.assertNotIn("t.deposito_destino IN", cursor.sql)
        self.assertEqual(cursor.params, [5])

    def test_busqueda_deposito_admite_codigo_de_origen_o_destino(self):
        class CursorLista:
            def execute(self, sql, params):
                self.sql = sql
                self.params = params

            def fetchall(self):
                return []

        cursor = CursorLista()
        with patch.object(svc, "asegurar_esquema"), patch.object(
            svc, "mysql_cursor", return_value=cursor_contexto(cursor)
        ):
            svc.listar_transferencias(
                "db", 8, 5, puede_recibir=False, filtros={"deposito": "4"},
            )
        self.assertIn("t.deposito_origen = %s", cursor.sql)
        self.assertIn("t.deposito_destino = %s", cursor.sql)
        self.assertEqual(cursor.params, [5, "%4%", "%4%", 4, 4])

    def test_saldos_recepcion_lee_ambos_depositos_y_deja_cero_si_falta_fila(self):
        class CursorSaldos:
            def execute(self, sql, params):
                self.sql = sql
                self.params = params

            def fetchall(self):
                return [
                    {"id_articulo": 10, "id_deposito": 3, "saldo": Decimal("24.5")},
                    {"id_articulo": 10, "id_deposito": 4, "saldo": Decimal("7")},
                    {"id_articulo": 11, "id_deposito": 3, "saldo": Decimal("8")},
                ]

        cursor = CursorSaldos()
        with patch.object(svc, "mysql_cursor", return_value=cursor_contexto(cursor)):
            saldos = svc._saldos_actuales_transferencia(
                "db", [{"IDArt": 10}, {"IDArt": 11}, {"IDArt": 10}], 3, 4,
            )
        self.assertIn("FROM stock_deposito", cursor.sql)
        self.assertEqual(cursor.params, [10, 11, 3, 4])
        self.assertEqual(saldos[(10, 3)], Decimal("24.5"))
        self.assertEqual(saldos[(10, 4)], Decimal("7"))
        self.assertEqual(saldos.get((11, 4), Decimal(0)), Decimal(0))

    def test_no_impacta_dos_veces_una_transferencia_recibida(self):
        conn = ConexionFalsa(CursorFalso({"id": 47, "estado": "Recibida"}))
        with patch.object(svc, "asegurar_esquema"), patch.object(
            svc, "get_mysql_pool", return_value=PoolFalso(conn)
        ), patch.object(svc.stock, "alta_movimiento") as alta:
            ok, resultado = svc.recibir_transferencia("db", 47, 9, 10, "Receptor", [])
        self.assertFalse(ok)
        self.assertIn("ya fue recibida", resultado["error"])
        self.assertEqual(conn.commits, 0)
        alta.assert_not_called()

    def test_enviar_bulto_deja_pendiente_sin_movimiento_ni_pedi(self):
        cursor = CursorFalso()
        conn = ConexionFalsa(cursor)
        linea = {"IDArt": 10, "Orden": 1, "Cantidad": "2", "tipo_unidad": "Bulto",
                 "codmov_nro_pedi": 123, "id_stock": 456}
        with patch.object(svc.stock, "_validar_permisos_alta", return_value=None), patch.object(
            svc.stock, "get_depositos", return_value=[{"CodDeposito": 1}, {"CodDeposito": 2}]
        ), patch.object(svc, "datos_presentacion_articulo", return_value=PRESENTACION), patch.object(
            svc, "mysql_cursor", side_effect=lambda *args, **kwargs: cursor_contexto(cursor)
        ), patch.object(svc, "asegurar_esquema"), patch.object(
            svc, "get_mysql_pool", return_value=PoolFalso(conn)
        ), patch.object(svc.stock, "alta_movimiento") as alta:
            ok, result = svc.crear_pendiente("db", 5, 8, "Emisor", {
                "motivo_movimiento": 6, "deposito_origen": 1,
                "deposito_destino": 2, "nro_pedi": 123,
            }, [linea])
        self.assertTrue(ok, result)
        self.assertEqual(result["id"], 47)
        insert = next(params for sql, params in cursor.sql if "INSERT INTO synap_transferencia_pendiente" in sql)
        self.assertEqual(json.loads(insert[-1])[0]["unidades_enviadas"], "24")
        self.assertFalse(any("UPDATE stock" in sql or "INSERT INTO stock" in sql for sql, _ in cursor.sql))
        alta.assert_not_called()
        self.assertEqual(conn.commits, 1)

    def test_recepcion_mayor_convierte_display_y_registra_diferencia(self):
        linea = {"IDArt": 10, "Orden": 1, "Cantidad": "2", "tipo_unidad": "Bulto",
                 "factor_envio": "12", "unidades_enviadas": "24", "opciones": {"Unidad": "1"}}
        row = {"id": 47, "estado": "Pendiente", "deposito_destino": 2,
               "id_puesto_envio": 8, "cabecera_json": json.dumps({"motivo_movimiento": 6,
               "deposito_origen": 1, "deposito_destino": 2}),
               "renglones_json": json.dumps([linea])}
        cursor = CursorFalso(row)
        conn = ConexionFalsa(cursor)
        with patch.object(svc, "asegurar_esquema"), patch.object(
            svc, "get_mysql_pool", return_value=PoolFalso(conn)
        ), patch.object(svc, "_puede_recibir", return_value=True), patch.object(
            svc, "datos_presentacion_articulo", return_value=PRESENTACION
        ), patch.object(svc.stock, "alta_movimiento", return_value=(True, Decimal(31), "0001-00000031", None, None)) as alta:
            ok, result = svc.recibir_transferencia("db", 47, 9, 10, "Receptor", [
                {"orden": 1, "cantidad": "5", "tipo_unidad": "Display"}], "Llegaron más cajas")
        self.assertTrue(ok, result)
        self.assertEqual(result["recepcion"][0]["diferencia_unidades"], "6")
        self.assertEqual(alta.call_args.args[4][0]["Cantidad"], "5")
        self.assertFalse(alta.call_args.kwargs["procesar_temporales"])
        self.assertEqual(conn.commits, 1)

    def test_recepcion_con_diferencia_exige_observaciones_y_no_impacta(self):
        linea = {"IDArt": 10, "Orden": 1, "Cantidad": "2", "tipo_unidad": "Bulto",
                 "factor_envio": "12", "unidades_enviadas": "24"}
        row = {"id": 47, "estado": "Pendiente", "deposito_destino": 2,
               "cabecera_json": json.dumps({"motivo_movimiento": 6}),
               "renglones_json": json.dumps([linea])}
        conn = ConexionFalsa(CursorFalso(row))
        with patch.object(svc, "asegurar_esquema"), patch.object(
            svc, "get_mysql_pool", return_value=PoolFalso(conn)
        ), patch.object(svc, "_puede_recibir", return_value=True), patch.object(
            svc, "datos_presentacion_articulo", return_value=PRESENTACION
        ), patch.object(svc.stock, "alta_movimiento") as alta:
            ok, result = svc.recibir_transferencia("db", 47, 9, 10, "Receptor", [
                {"orden": 1, "cantidad": "1", "tipo_unidad": "Bulto"}])
        self.assertFalse(ok)
        self.assertIn("Explique", result["error"])
        self.assertEqual(conn.commits, 0)
        self.assertEqual(conn.rollbacks, 1)
        alta.assert_not_called()
