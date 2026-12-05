"""La asignación automática nunca deja altas parciales ni toma marcas de otro vendedor."""

from unittest import TestCase
from unittest.mock import patch

from ecom.services.cliente_asignacion_automatica import (
    SinMarcasHabituales, marcas_habituales_vendedor, marcas_cliente_vendedor,
)
from ecom.services.cliente_rapido_escritura import alta_cliente_rapido
from ecom.services.cliente_domicilio_relay import alta_domicilio_relay


class Cursor:
    def __init__(self, rows=None):
        self.rows = rows or []
        self.calls = []
        self.lastrowid = 0

    def execute(self, sql, params):
        self.calls.append((sql, params))
        if "INSERT INTO cliente_domicilio" in sql:
            self.lastrowid = 200
        elif "INSERT INTO cliente " in sql:
            self.lastrowid = 100

    def fetchall(self):
        return self.rows

    def fetchone(self):
        return (1,)


class Conn:
    def __init__(self, cursor):
        self.cursor_obj = cursor
        self.commits = 0
        self.rollbacks = 0

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        pass

    def cursor(self):
        return self.cursor_obj

    def autocommit(self, _value):
        pass

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1


class Pool:
    def __init__(self, conn):
        self.conn = conn

    def get_connection(self, _base):
        return self.conn


class AsignacionAutomaticaTests(TestCase):
    def test_marcas_mayoritarias_y_desempate(self):
        cursor = Cursor([(1, 5), (2, 5), (3, 5), (1, 9), (2, 9), (3, 11), (4, 11)])
        self.assertEqual(marcas_habituales_vendedor(cursor, 7), [5])
        self.assertEqual(cursor.calls[0][1], [7])
        cursor.rows = [(1, 5), (2, 9)]
        self.assertEqual(marcas_habituales_vendedor(cursor, 7), [5, 9])
        cursor.rows = []
        with self.assertRaises(SinMarcasHabituales):
            marcas_habituales_vendedor(cursor, 7)

    def test_alta_cliente_asigna_cartera_y_marca_en_misma_transaccion(self):
        conn = Conn(Cursor([(1, 5), (2, 5)]))
        with patch("ecom.services.cliente_rapido_escritura.valida_cliente_existe", return_value=[]), patch(
            "ecom.services.cliente_rapido_escritura.trae_cuenta_contable_defecto", return_value=13
        ), patch("ecom.services.cliente_rapido_escritura.vcm_ternas_disponible", return_value=True), patch(
            "ecom.services.cliente_rapido_escritura.fuente_vendedor_asignacion", return_value="tabla"
        ), patch("ecom.services.cliente_rapido_escritura.get_mysql_pool", return_value=Pool(conn)):
            result = alta_cliente_rapido("bestsox", {"nombreCliente": "Nuevo"}, {"id_vendedor_usr": 7})
        self.assertEqual(result, 100)
        self.assertEqual(conn.commits, 1)
        inserts = [(sql, params) for sql, params in conn.cursor_obj.calls if "INSERT INTO" in sql]
        self.assertTrue(any("vendedores_clientes_asignacion" in sql and params[:2] == [7, 100]
                            for sql, params in inserts))
        self.assertTrue(any("ecom_vendedor_cliente_marca" in sql and params[:4] == [7, 100, 200, 5]
                            for sql, params in inserts))

    def test_sin_marcas_no_crea_cliente(self):
        conn = Conn(Cursor())
        with patch("ecom.services.cliente_rapido_escritura.valida_cliente_existe", return_value=[]), patch(
            "ecom.services.cliente_rapido_escritura.trae_cuenta_contable_defecto", return_value=13
        ), patch("ecom.services.cliente_rapido_escritura.vcm_ternas_disponible", return_value=True), patch(
            "ecom.services.cliente_rapido_escritura.fuente_vendedor_asignacion", return_value="legacy"
        ), patch("ecom.services.cliente_rapido_escritura.get_mysql_pool", return_value=Pool(conn)):
            result = alta_cliente_rapido("bestsox", {"nombreCliente": "Nuevo"}, {"id_vendedor_usr": 7})
        self.assertEqual(result["estado"], "error")
        self.assertEqual(conn.commits, 0)
        self.assertFalse(any("INSERT INTO cliente " in sql for sql, _ in conn.cursor_obj.calls))

    def test_vendedor_nuevo_usa_marcas_generales_asignadas(self):
        class CursorConMarcaGeneral(Cursor):
            def fetchall(self):
                return [(5,)] if "vendedores_marcas_asignacion" in self.calls[-1][0] else []

        conn = Conn(CursorConMarcaGeneral())
        with patch("ecom.services.cliente_rapido_escritura.valida_cliente_existe", return_value=[]), patch(
            "ecom.services.cliente_rapido_escritura.trae_cuenta_contable_defecto", return_value=13
        ), patch("ecom.services.cliente_rapido_escritura.vcm_ternas_disponible", return_value=True), patch(
            "ecom.services.cliente_rapido_escritura.fuente_vendedor_asignacion", return_value="tabla"
        ), patch("ecom.services.cliente_rapido_escritura.get_mysql_pool", return_value=Pool(conn)):
            result = alta_cliente_rapido("bestsox", {"nombreCliente": "Nuevo"}, {"id_vendedor_usr": 7})
        self.assertEqual(result, 100)
        self.assertEqual(conn.commits, 1)
        self.assertTrue(any("ecom_vendedor_cliente_marca" in sql and params[:4] == [7, 100, 200, 5]
                            for sql, params in conn.cursor_obj.calls))

    def test_falla_asignacion_revierte_cliente_y_domicilio(self):
        conn = Conn(Cursor([(1, 5)]))
        with patch("ecom.services.cliente_rapido_escritura.valida_cliente_existe", return_value=[]), patch(
            "ecom.services.cliente_rapido_escritura.trae_cuenta_contable_defecto", return_value=13
        ), patch("ecom.services.cliente_rapido_escritura.vcm_ternas_disponible", return_value=True), patch(
            "ecom.services.cliente_rapido_escritura.fuente_vendedor_asignacion", return_value="legacy"
        ), patch("ecom.services.cliente_rapido_escritura.get_mysql_pool", return_value=Pool(conn)), patch(
            "ecom.services.cliente_rapido_escritura.asignar_marcas_domicilio", side_effect=RuntimeError("sql")
        ):
            with self.assertRaises(RuntimeError):
                alta_cliente_rapido("bestsox", {"nombreCliente": "Nuevo"}, {"id_vendedor_usr": 7})
        self.assertEqual(conn.commits, 0)
        self.assertEqual(conn.rollbacks, 1)

    def test_sucursal_hereda_marcas_del_mismo_cliente(self):
        conn = Conn(Cursor([(5,), (9,)]))
        with patch("ecom.services.cliente_domicilio_relay.vcm_ternas_disponible", return_value=True), patch(
            "ecom.services.cliente_domicilio_relay.get_mysql_pool", return_value=Pool(conn)
        ):
            result, err = alta_domicilio_relay("bestsox", {"idCliente": 100}, cod_viajante=7)
        self.assertIsNone(err)
        self.assertEqual(result["estado"], "ok")
        self.assertEqual(conn.commits, 1)
        self.assertEqual(conn.cursor_obj.calls[0][1], [7, 100])
        inserts = [params for sql, params in conn.cursor_obj.calls if "INSERT INTO ecom_vendedor_cliente_marca" in sql]
        self.assertEqual([row[:4] for row in inserts], [[7, 100, 200, 5], [7, 100, 200, 9]])

    def test_sucursal_sin_marcas_no_se_crea(self):
        conn = Conn(Cursor())
        with patch("ecom.services.cliente_domicilio_relay.vcm_ternas_disponible", return_value=True), patch(
            "ecom.services.cliente_domicilio_relay.get_mysql_pool", return_value=Pool(conn)
        ):
            result, err = alta_domicilio_relay("bestsox", {"idCliente": 100}, cod_viajante=7)
        self.assertEqual(result, {})
        self.assertIn("marcas", err)
        self.assertEqual(conn.commits, 0)
        self.assertFalse(any("INSERT INTO" in sql for sql, _ in conn.cursor_obj.calls))
