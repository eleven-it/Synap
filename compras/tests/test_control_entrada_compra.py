from contextlib import contextmanager
from decimal import Decimal
from unittest import TestCase
from unittest.mock import patch

from core.services import administranet_compras as compras


class Cursor:
    def __init__(self, *, estado="En proceso", pendiente=Decimal("12"), deposito=3):
        self.estado = estado
        self.pendiente = pendiente
        self.deposito = deposito
        self.sql = []
        self.last = ""
        self.rowcount = 1

    def execute(self, sql, params=None):
        assert sql.count("%s") == len(params or []), (sql, params)
        self.last = " ".join(sql.split())
        self.sql.append((self.last, params))

    def fetchone(self):
        s = self.last
        if "FROM synap_control_entrada_compra" in s:
            return (200, self.estado)
        if "SELECT 1 FROM cuentaproveedor" in s:
            return None
        if "FROM codmov" in s:
            return (100,)
        if "FROM stockp WHERE id_stock=" in s:
            return (self.pendiente, 7, Decimal("12"), self.deposito)
        if "SELECT lote,serie FROM articulo" in s:
            return ("No", "No")
        if "FROM stock_deposito" in s:
            return (7, 3, Decimal("5"), Decimal("12"))
        if "SELECT COUNT(*) FROM stockp" in s:
            return (0,)
        raise AssertionError(s)

    def fetchall(self):
        if "FROM synap_control_entrada_lectura" in self.last:
            return [(77, Decimal("12"))]
        if "FROM serie_entrada_temp" in self.last:
            return []
        raise AssertionError(self.last)

    def close(self):
        pass


class Connection:
    def __init__(self, cursor):
        self.cur = cursor
        self.commits = 0
        self.rollbacks = 0

    def autocommit(self, value):
        assert value is False

    def cursor(self):
        return self.cur

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1


@contextmanager
def connected(conn):
    yield conn


class RemitoControlTest(TestCase):
    def _guardar(self, conn):
        cabecera = {
            "nro": "1", "nro_suc": "1", "importe_total": Decimal("10"),
            "codigo_proveedor": 9, "fecha": "2026-12-23",
        }
        lineas = [{
            "id_stock": 77, "IDArt": 7, "Cantidad": Decimal("12"),
            "cantidad_base": Decimal("12"), "multiplicador_comp": 1,
            "CodDeposito": 3, "codmov_oc": Decimal("200"),
        }]
        with patch.object(compras, "get_connection", return_value=connected(conn)):
            return compras.guardar_remito_compra("prueba", 11, 1, cabecera, lineas, 3,
                                                id_control=4)

    def test_impacta_unidades_base_y_cierra_control_juntos(self):
        conn = Connection(Cursor())
        codigo, error = self._guardar(conn)
        self.assertIsNone(error)
        self.assertEqual(codigo, Decimal("101"))
        self.assertEqual(conn.commits, 1)
        self.assertEqual(conn.rollbacks, 0)
        stock = next(params for sql, params in conn.cur.sql if "INSERT INTO stock (" in sql)
        self.assertEqual(stock[6], Decimal("12"))
        saldo = next(params for sql, params in conn.cur.sql if "UPDATE stock_deposito SET saldo" in sql)
        self.assertEqual(saldo[:2], [Decimal("17"), Decimal("0")])
        self.assertTrue(any("UPDATE synap_control_entrada_compra" in sql for sql, _ in conn.cur.sql))

    def test_reintento_no_genera_remito_ni_stock(self):
        conn = Connection(Cursor(estado="Confirmado"))
        codigo, error = self._guardar(conn)
        self.assertIsNone(codigo)
        self.assertIn("ya fue confirmado", error)
        self.assertEqual(conn.commits, 0)
        self.assertEqual(conn.rollbacks, 1)
        self.assertFalse(any("INSERT INTO stock (" in sql for sql, _ in conn.cur.sql))

    def test_exceso_revierte_numero_y_stock(self):
        conn = Connection(Cursor(pendiente=Decimal("11")))
        codigo, error = self._guardar(conn)
        self.assertIsNone(codigo)
        self.assertIn("supera el pendiente", error)
        self.assertEqual(conn.commits, 0)
        self.assertEqual(conn.rollbacks, 1)
        self.assertFalse(any("INSERT INTO stock (" in sql for sql, _ in conn.cur.sql))

    def test_deposito_distinto_revierte_sin_impactar(self):
        conn = Connection(Cursor(deposito=4))
        codigo, error = self._guardar(conn)
        self.assertIsNone(codigo)
        self.assertIn("debe coincidir", error)
        self.assertEqual(conn.commits, 0)
        self.assertEqual(conn.rollbacks, 1)
        self.assertFalse(any("INSERT INTO stock (" in sql for sql, _ in conn.cur.sql))
