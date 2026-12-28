"""El alta de renglones de remito acepta los mismos códigos que el buscador."""

from unittest import TestCase
from unittest.mock import patch


class _Cursor:
    def __init__(self):
        self.sql = []

    def execute(self, sql, params=None):
        self.sql.append((sql, params))

    def fetchall(self):
        return [(name,) for name in (
            "IDArt", "CodigoArticulo", "CodigoArticuloT", "id_manual",
            "NombreArticulo", "NroCodBarra", "NroCodBarraF",
        )]

    def fetchone(self):
        return (12, "120", "Producto")

    def close(self):
        pass


class _Conexion:
    def __init__(self):
        self.cur = _Cursor()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def cursor(self):
        return self.cur


class RemitoBusquedaCodigosTest(TestCase):
    def test_ean_y_codigo_interno_participan_en_busqueda(self):
        from core.services.administranet_compras import get_id_art_por_codigo

        conexion = _Conexion()
        with patch("core.services.administranet_compras.get_connection", return_value=conexion):
            result = get_id_art_por_codigo("empresa_test", "7791234567890")

        self.assertEqual(result["IDArt"], 12)
        sql, params = conexion.cur.sql[-1]
        self.assertIn("NroCodBarraF", sql)
        self.assertIn("CodigoArticuloT", sql)
        self.assertIn("IDArt", sql)
        self.assertNotIn("anulado", sql)
        self.assertEqual(set(params), {"7791234567890"})

    def test_seleccion_por_idart_no_depende_del_codigo_mostrado(self):
        from core.services.administranet_compras import get_id_art_por_codigo

        conexion = _Conexion()
        with patch("core.services.administranet_compras.get_connection", return_value=conexion):
            result = get_id_art_por_codigo("empresa_test", "Nombre visible", id_art=12)

        self.assertEqual(result["IDArt"], 12)
        sql, params = conexion.cur.sql[-1]
        self.assertIn("IDArt = %s", sql)
        self.assertEqual(params, [12])
