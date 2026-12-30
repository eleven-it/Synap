"""Armado 2da con composición libre desde el tablero (pares sueltos → packs de 2da)."""
import json
from contextlib import contextmanager
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.contrib.messages.storage.fallback import FallbackStorage
from django.test import RequestFactory, SimpleTestCase

from mpr import services
from mpr.services import (
    es_pack_armado_2da,
    presentacion_pares_pack,
    validar_composicion_libre_2da,
)
from mpr.views import ArmadoSurtidoView


class ElegibilidadPack2daTest(SimpleTestCase):
    def test_fabricado_2da_siempre_elegible(self):
        self.assertTrue(es_pack_armado_2da("Fabricado 2da", "Pack sin sufijo"))

    def test_terminado_2da_elegible(self):
        self.assertTrue(es_pack_armado_2da("Terminado", "947220-00 T5 Puma Rib Logo Crew 3P 2da"))

    def test_tercero_2da_elegible(self):
        self.assertTrue(es_pack_armado_2da("Tercero", "37453-M001 L Levis BW Boxer Negro 2U 2da"))

    def test_terminado_primera_no_elegible(self):
        self.assertFalse(es_pack_armado_2da("Terminado", "947220-00 T5 Puma Rib Logo Crew 3P"))

    def test_fabricado_suelto_no_es_pack(self):
        self.assertFalse(es_pack_armado_2da("Fabricado", "7220 T5 Puma Blanco/Bordo 1Par"))

    def test_2da_en_medio_del_nombre_no_alcanza(self):
        self.assertFalse(es_pack_armado_2da("Terminado", "Pack 2da calidad surtido 3P"))


class PresentacionPackTest(SimpleTestCase):
    def test_2p(self):
        self.assertEqual(presentacion_pares_pack("906800-00 T4 Puma Cushioned Sneaker Su/Su 2P 2da"), 2)

    def test_3p(self):
        self.assertEqual(presentacion_pares_pack("906978-00 T4 Puma Quarter Plain Su/Su/Su 3P 2da"), 3)

    def test_1p_surtido(self):
        self.assertEqual(presentacion_pares_pack("950056-00 T5 Puma Traction Crew Sock Surtido 1P 2da"), 1)

    def test_2u_boxer(self):
        self.assertEqual(presentacion_pares_pack("37453-M001 L Levis BW Men Solid Bsaic Boxer Negro 2U 2da"), 2)

    def test_sin_presentacion(self):
        self.assertIsNone(presentacion_pares_pack("Levis Sobrantes Surtido 2da"))

    def test_talles_y_codigos_no_cuentan(self):
        self.assertIsNone(presentacion_pares_pack("907940-00 Puma Crew Sock Light 2da"))


def _cursor_articulos(filas):
    cursor = MagicMock()
    cursor.fetchall.return_value = filas

    @contextmanager
    def _ctx(*_a, **_k):
        yield cursor

    return _ctx, cursor


class ValidarComposicionLibre2daTest(SimpleTestCase):
    def _validar(self, armados, filas):
        ctx, _ = _cursor_articulos(filas)
        with patch("mpr.services.mysql_cursor", side_effect=ctx), \
             patch("mpr.services._nombre_tabla", return_value="articulo"):
            return validar_composicion_libre_2da("emp", armados)

    def test_suma_igual_presentacion_ok(self):
        filas = [
            {"IDArt": 2380, "nombre": "947220-00 T5 Puma Rib Logo Crew 3P 2da", "tipo": "Terminado"},
            {"IDArt": 2195, "nombre": "7220 T5 Puma Blanco/Aero 1Par", "tipo": "Fabricado"},
            {"IDArt": 2194, "nombre": "7220 T5 Puma Blanco/Bordo 1Par", "tipo": "Fabricado"},
        ]
        ok, err = self._validar([{
            "id_articulo_pack": 2380, "cantidad_packs": 2,
            "lineas": [{"id_articulo": 2195, "cantidad_por_pack": 2}, {"id_articulo": 2194, "cantidad_por_pack": 1}],
        }], filas)
        self.assertTrue(ok, err)

    def test_suma_distinta_presentacion_rechaza(self):
        filas = [
            {"IDArt": 2380, "nombre": "947220-00 T5 Puma Rib Logo Crew 3P 2da", "tipo": "Terminado"},
            {"IDArt": 2195, "nombre": "7220 T5 Puma Blanco/Aero 1Par", "tipo": "Fabricado"},
        ]
        ok, err = self._validar([{
            "id_articulo_pack": 2380, "cantidad_packs": 1,
            "lineas": [{"id_articulo": 2195, "cantidad_por_pack": 2}],
        }], filas)
        self.assertFalse(ok)
        self.assertIn("3", err)

    def test_sin_presentacion_no_bloquea(self):
        filas = [
            {"IDArt": 5000, "nombre": "Sobrantes surtidos 2da", "tipo": "Terminado"},
            {"IDArt": 2195, "nombre": "7220 T5 Puma Blanco/Aero 1Par", "tipo": "Fabricado"},
        ]
        ok, err = self._validar([{
            "id_articulo_pack": 5000, "cantidad_packs": 1,
            "lineas": [{"id_articulo": 2195, "cantidad_por_pack": 4}],
        }], filas)
        self.assertTrue(ok, err)

    def test_componente_no_fabricado_rechaza(self):
        filas = [
            {"IDArt": 2380, "nombre": "947220-00 T5 Puma Rib Logo Crew 3P 2da", "tipo": "Terminado"},
            {"IDArt": 295, "nombre": "950056-01 T5 Puma Traction Crew Sock Blanco 1P", "tipo": "Terminado"},
        ]
        ok, err = self._validar([{
            "id_articulo_pack": 2380, "cantidad_packs": 1,
            "lineas": [{"id_articulo": 295, "cantidad_por_pack": 3}],
        }], filas)
        self.assertFalse(ok)
        self.assertIn("Fabricado", err)


class ReglasLote2daTest(SimpleTestCase):
    @patch("mpr.services.validar_composicion_libre_2da", return_value=(False, "composición inválida"))
    @patch("mpr.services.articulo_habilitado_armado_surtido", return_value=True)
    def test_2da_aplica_validacion_libre(self, *_m):
        ok, err = services.validar_reglas_lote_armado(
            [{"id_articulo_pack": 1, "cantidad_packs": 1, "lineas": [{"id_articulo": 2, "cantidad_por_pack": 1}]}],
            modo="2da", deposito_origen=4, deposito_destino=6, base_empresa="emp",
        )
        self.assertFalse(ok)
        self.assertEqual(err, "composición inválida")

    @patch("mpr.services.validar_composicion_libre_2da")
    @patch("mpr.services.validar_composicion_bom_1ra", return_value=(True, None))
    @patch("mpr.services.articulo_habilitado_armado_1ra", return_value=True)
    @patch("mpr.services.get_deposito_semi_elaborado_mpr", return_value=3)
    def test_1ra_no_aplica_validacion_libre(self, _semi, _hab, _bom, mock_libre):
        ok, err = services.validar_reglas_lote_armado(
            [{"id_articulo_pack": 1, "cantidad_packs": 1, "lineas": [{"id_articulo": 2, "cantidad_por_pack": 1}]}],
            modo="1ra", deposito_origen=3, deposito_destino=6, base_empresa="emp",
        )
        self.assertTrue(ok, err)
        mock_libre.assert_not_called()


class Tablero2daTerminadoTest(SimpleTestCase):
    @patch("mpr.services._fetch_codigo_marca_articulo", return_value={})
    @patch("mpr.services._stock_deposito_por_articulos", return_value={})
    @patch("mpr.services._max_packs_armado_1ra_bulk", return_value={})
    @patch("mpr.services.lineas_bom_pack_1ra", return_value=[])
    @patch("mpr.services._hay_stock_tipo_en_deposito", return_value=True)
    @patch("mpr.services.get_deposito_terminado_mpr", return_value=6)
    @patch("mpr.services.get_deposito_2da_seleccion_mpr", return_value=4)
    @patch("mpr.services.listar_packs_armado_surtido", return_value=[
        {"id_articulo": 2380, "codigo_articulo": "x", "descripcion_articulo": "947220-00 T5 Puma Rib 3P 2da", "tipo_art_fab": "Terminado"},
        {"id_articulo": 1371, "codigo_articulo": "y", "descripcion_articulo": "883340-00 T3 Puma Kids 2P 2da", "tipo_art_fab": "Fabricado 2da"},
    ])
    def test_terminado_2da_aparece_con_presentacion(self, *_m):
        filas = services.listar_tablero_armado("emp", modo="2da", solo_resta=True)
        por_id = {f["id_articulo"]: f for f in filas}
        self.assertIn(2380, por_id)
        self.assertEqual(por_id[2380]["tipo_art_fab"], "Terminado")
        self.assertEqual(por_id[2380]["presentacion_pares"], 3)
        self.assertEqual(por_id[1371]["presentacion_pares"], 2)


class VistaPost2daLibreTest(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def _post(self, data):
        request = self.factory.post("/mpr/armado/?modo=2da", data)
        request.session = {"user": {"id_usuario": 5}}
        request._messages = FallbackStorage(request)
        return request

    @patch("mpr.views.get_deposito_terminado_mpr", return_value=6)
    @patch("mpr.views.get_deposito_2da_seleccion_mpr", return_value=4)
    @patch("mpr.views.ejecutar_lote_armado", return_value={"exitosos": [{"id_articulo_pack": 2380}], "fallidos": []})
    @patch("mpr.views.validar_reglas_lote_armado", return_value=(True, None))
    @patch("mpr.views._get_base_empresa", return_value="emp")
    def test_post_libre_fija_depositos_4_a_6(self, _be, _reglas, ejecutar, *_m):
        lote = {"armados": [{"id_articulo_pack": 2380, "cantidad_packs": 3, "lineas": [
            {"id_articulo": 2195, "cantidad_por_pack": 2}, {"id_articulo": 2194, "cantidad_por_pack": 1}]}]}
        request = self._post({
            "modo": "2da", "vista": "tablero", "composicion_libre_2da": "1",
            "lote_json": json.dumps(lote),
            "deposito_origen": "99", "deposito_destino": "98",
        })
        response = ArmadoSurtidoView().post(request)
        self.assertEqual(response.status_code, 302)
        ejecutar.assert_called_once()
        cabecera = ejecutar.call_args[0][2]
        armados = ejecutar.call_args[0][3]
        self.assertEqual(cabecera["deposito_origen"], 4)
        self.assertEqual(cabecera["deposito_destino"], 6)
        self.assertEqual(cabecera["modo"], "2da")
        self.assertEqual(armados[0]["cantidad_packs"], 3)
        self.assertEqual(len(armados[0]["lineas"]), 2)


class _FakeStockCursor:
    """Cursor mínimo en memoria para _ejecutar_armado_surtido_tx (sin lotes)."""

    TABLAS = ["articulo", "codmov", "talonarios", "movimiento_stock", "stock", "stock_deposito"]

    def __init__(self, saldos, articulos):
        self.saldos = dict(saldos)  # (id_art, dep) -> saldo
        self.articulos = articulos
        self._res = []
        self.updates = []
        self.renglones = []
        self.bloqueos = []

    def execute(self, sql, params=None):
        s = " ".join(sql.split())
        params = list(params or [])
        self._res = []
        if s.startswith("SELECT DATABASE()"):
            self._res = [("emp",)]
        elif s.startswith("SHOW TABLES"):
            self._res = [(t,) for t in self.TABLAS]
        elif "information_schema.COLUMNS" in s:
            self._res = []
        elif "FROM articulo" in s and "Lote" in s:
            self._res = []
        elif "FROM articulo" in s:
            self._res = [
                (i, "", f"C{i}", self.articulos[i], Decimal(0)) for i in params if i in self.articulos
            ]
        elif "FROM stock_deposito" in s and s.startswith("SELECT saldo"):
            key = (int(params[0]), int(params[1]))
            self._res = [(self.saldos[key],)] if key in self.saldos else []
        elif "FROM stock_deposito" in s and "id_stock_deposito, saldo" in s:
            if "FOR UPDATE" in s:
                self.bloqueos.append((int(params[0]), int(params[1])))
            key = (int(params[0]), int(params[1]))
            self._res = [(key[0] * 100 + key[1], self.saldos[key])] if key in self.saldos else []
        elif "FROM codmov" in s:
            self._res = [(500,)]
        elif "FROM talonarios" in s:
            self._res = [(1, 77)]
        elif s.startswith("UPDATE stock_deposito"):
            self.updates.append((params[1], params[0]))
        elif s.startswith("INSERT INTO stock_deposito"):
            self.saldos[(int(params[0]), int(params[1]))] = params[2]
        elif s.startswith("INSERT INTO stock ") or s.startswith("INSERT INTO stock("):
            self.renglones.append(params)

    def fetchone(self):
        return self._res[0] if self._res else None

    def fetchall(self):
        return list(self._res)


class ArmadoSurtidoTxStockTest(SimpleTestCase):
    def _run(self, saldos, packs=2):
        arts = {2380: "947220-00 T5 Puma Rib 3P 2da", 2195: "7220 T5 Aero 1Par", 2194: "7220 T5 Bordo 1Par"}
        cur = _FakeStockCursor(saldos, arts)
        with patch("mpr.services._tabla_cache", {}), \
             patch("mpr.services.columna_existe", return_value=False), \
             patch("mpr.services._mpr_insert_renglon_stock_armado"), \
             patch("mpr.services._guardar_historial_armado_surtido"):
            res = services._ejecutar_armado_surtido_tx(
                cur, None,
                id_usuario=1, id_articulo_pack=2380, cantidad_packs=packs,
                deposito_origen=4, deposito_destino=6,
                lineas_composicion=[
                    {"id_articulo": 2195, "cantidad_por_pack": 2},
                    {"id_articulo": 2194, "cantidad_por_pack": 1},
                ],
            )
        return res, cur

    def test_descuenta_dep4_y_suma_pack_en_destino(self):
        res, cur = self._run({(2195, 4): Decimal(10), (2194, 4): Decimal(5), (2380, 6): Decimal(0)}, packs=2)
        self.assertTrue(res[0], res[3])
        # saldo final por id_stock_deposito = id_art*100 + dep
        finales = dict(cur.updates)
        self.assertEqual(finales[2195 * 100 + 4], Decimal(6))   # 10 - 2*2
        self.assertEqual(finales[2194 * 100 + 4], Decimal(3))   # 5 - 1*2
        self.assertEqual(finales[2380 * 100 + 6], Decimal(2))   # 0 + 2 packs
        self.assertIn((2195, 4), cur.bloqueos)
        self.assertIn((2194, 4), cur.bloqueos)

    def test_saldo_insuficiente_rechaza(self):
        res, cur = self._run({(2195, 4): Decimal(3), (2194, 4): Decimal(5)}, packs=2)
        self.assertFalse(res[0])
        self.assertIn("insuficiente", res[3])
        self.assertEqual(cur.updates, [])

    def test_revalida_saldo_con_fila_bloqueada(self):
        # Simula que otra transacción consumió stock entre el control previo y el bloqueo.
        arts = {2380: "pack", 2195: "a"}
        cur = _FakeStockCursor({(2195, 4): Decimal(1)}, arts)
        orden, err = services._mpr_consumir_salida_componente_surtido(
            cur, "stock", "stock_deposito", None, None, False, False,
            1, 2195, "a", "a", "2026-12-30", Decimal(3), 4, 1, 0, 1, "0001-1", None,
        )
        self.assertIsNotNone(err)
        self.assertIn("insuficiente", err)
        self.assertEqual(cur.updates, [])
