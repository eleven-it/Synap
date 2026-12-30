# -*- coding: utf-8 -*-
"""Tests inventario físico en depósito 2da selección (segunda en pares sueltos)."""
import datetime
import json
import sqlite3
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

from stock.services import inventario_fisico as svc


def _sqlite_desde_mysql(sql: str) -> str:
    return sql.replace("%s", "?")


class _BaseSqlite(SimpleTestCase):
    """Evalúa los fragmentos SQL reales del servicio sobre datos en memoria."""

    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.db.executescript(
            """
            CREATE TABLE deposito (CodDeposito INTEGER PRIMARY KEY, tipo_mpr TEXT,
                                   suma_stock TEXT DEFAULT 'Si', anulado TEXT DEFAULT 'No');
            CREATE TABLE articulo (IDArt INTEGER PRIMARY KEY, id_manual TEXT,
                                   NombreArticulo TEXT, NroCodBarra TEXT, NroCodBarraF TEXT,
                                   tipo_art_fab TEXT, CodigoMarca INTEGER);
            CREATE TABLE stock_deposito (id_articulo INTEGER, id_deposito INTEGER, saldo REAL);
            CREATE TABLE inv_fisico_linea (id_linea INTEGER PRIMARY KEY AUTOINCREMENT,
                                   id_campana INTEGER, id_articulo INTEGER, id_deposito INTEGER,
                                   saldo_snapshot REAL, cantidad_contada REAL, diferencia REAL,
                                   diferencia_real REAL, ajuste_sistema REAL, ajuste_manual REAL,
                                   saldo_actual_ref REAL, id_contador INTEGER,
                                   estado_linea TEXT DEFAULT 'Pendiente', updated_at TEXT);
            CREATE TABLE inv_fisico_campana (id_campana INTEGER PRIMARY KEY, id_movimiento_mstock INTEGER);
            CREATE TABLE inv_fisico_evento (client_event_id TEXT PRIMARY KEY, id_campana INTEGER,
                                   id_articulo INTEGER, id_deposito INTEGER, id_contador INTEGER,
                                   cantidad REAL, client_ts TEXT, resultado TEXT, motivo TEXT);
            CREATE TABLE inv_fisico_ajuste_auditoria (id_campana INTEGER, id_linea INTEGER,
                                   id_articulo INTEGER, id_deposito INTEGER, accion TEXT,
                                   ajuste_sistema REAL, ajuste_anterior REAL, ajuste_nuevo REAL,
                                   diferencia_real REAL, codigo_movimiento INTEGER, id_usuario INTEGER);
            INSERT INTO deposito VALUES (1, 'Produccion', 'Si', 'No');
            INSERT INTO deposito VALUES (3, 'SemiElaborado', 'Si', 'No');
            INSERT INTO deposito VALUES (4, '2daSeleccion', 'Si', 'No');
            INSERT INTO deposito VALUES (6, 'Terminado', 'Si', 'No');
            """
        )
        # (IDArt, tipo) — escenario tipo BestSox
        articulos = [
            (10, "Fabricado"),      # segunda con saldo en dep 4
            (11, "Fabricado"),      # segunda con saldo 0 en dep 4 (encontrada en conteo)
            (12, "Terminado"),      # Terminado con saldo en dep 4 (stock inicial)
            (13, "Terminado"),      # Terminado sin saldo en dep 4
            (14, "Tercero"),        # Tercero sin saldo en dep 4
            (15, "Tercero"),        # Tercero con saldo en dep 6
            (16, "Fabricado 2da"),  # pack de 2da, sin saldo
            (17, "Insumo"),         # sin saldo
        ]
        for id_art, tipo in articulos:
            self.db.execute(
                "INSERT INTO articulo VALUES (?, ?, ?, '', '', ?, 1)",
                [id_art, f"C{id_art}", f"Articulo {id_art}", tipo],
            )
        saldos = {
            4: {10: 120, 11: 0, 12: 49, 13: 0, 14: 0, 15: 0, 16: 0, 17: 0},
            6: {10: 5, 11: 0, 12: 0, 13: 30, 14: 0, 15: 8, 16: 0, 17: 0},
            1: {10: 7, 11: 3, 12: 0, 13: 0, 14: 0, 15: 0, 16: 0, 17: 0},
            3: {10: 0, 11: 9, 12: 0, 13: 0, 14: 0, 15: 0, 16: 0, 17: 0},
        }
        for dep, por_art in saldos.items():
            for id_art, saldo in por_art.items():
                self.db.execute(
                    "INSERT INTO stock_deposito VALUES (?, ?, ?)", [id_art, dep, saldo]
                )
        self.campanas = {}

    def tearDown(self):
        self.db.close()

    # --- cursor falso que ejecuta contra SQLite ---
    def _cursor(self):
        db = self.db
        outer = self

        class Cur:
            def __init__(self):
                self._rows = []
                self.lastrowid = None
                self.rowcount = 0

            def execute(self, sql, params=None):
                params = [
                    v.isoformat() if isinstance(v, (datetime.date, datetime.datetime))
                    else str(v) if isinstance(v, Decimal) else v
                    for v in (params or [])
                ]
                s = " ".join(sql.split())
                low = s.lower()
                if low.startswith("show tables"):
                    self._rows = [
                        {"Tables_in_x": r[0]}
                        for r in db.execute(
                            "SELECT name FROM sqlite_master WHERE type='table'"
                        ).fetchall()
                    ]
                    return
                if low.startswith("insert into inv_fisico_campana"):
                    self.campana_seq = getattr(outer, "_camp_seq", 100) + 1
                    outer._camp_seq = self.campana_seq
                    self.lastrowid = self.campana_seq
                    outer.campanas[self.campana_seq] = {
                        "depositos": json.loads(params[2]),
                        "catalogo_version": params[3],
                    }
                    return
                s = s.replace("NOW()", "CURRENT_TIMESTAMP")
                low = s.lower()
                if "on duplicate key update" in low:
                    s = s[: low.index("on duplicate key update")]
                    low = s.lower()
                cur = db.execute(_sqlite_desde_mysql(s), params)
                self.rowcount = cur.rowcount
                self._rows = [dict(r) for r in cur.fetchall()] if cur.description else []

            def fetchall(self):
                return list(self._rows)

            def fetchone(self):
                return self._rows[0] if self._rows else None

        return Cur()

    def _patch_cursor(self):
        cur = self._cursor()
        ctx = MagicMock()
        ctx.__enter__ = MagicMock(return_value=cur)
        ctx.__exit__ = MagicMock(return_value=False)
        return patch("stock.services.inventario_fisico.mysql_cursor", return_value=ctx)

    def _crear(self, depositos):
        with self._patch_cursor():
            ok, res = svc.crear_campana(
                "emp", fecha="2027-01-04", depositos_ids=depositos, id_usuario_alta=1
            )
        self.assertTrue(ok, res)
        return res["id_campana"]

    def _lineas(self, id_campana, deposito=None):
        sql = "SELECT id_articulo, id_deposito, saldo_snapshot FROM inv_fisico_linea WHERE id_campana = ?"
        params = [id_campana]
        if deposito is not None:
            sql += " AND id_deposito = ?"
            params.append(deposito)
        return {
            (r["id_articulo"], r["id_deposito"]): Decimal(str(r["saldo_snapshot"]))
            for r in self.db.execute(sql, params).fetchall()
        }

    def _campana_dict(self, id_campana, estado=svc.ESTADO_EN_CONTEO):
        return {
            "id_campana": id_campana,
            "estado": estado,
            "depositos": self.campanas[id_campana]["depositos"],
            "contadores_json": json.dumps([10]),
            "catalogo_version": self.campanas[id_campana]["catalogo_version"],
            "fecha": "2027-01-04",
        }


class FiltroSqlSegundaSeleccionTest(SimpleTestCase):
    def test_2da_incluye_fabricado_o_saldo_distinto_de_cero(self):
        sql, params = svc._sql_filtro_articulos_deposito_inventario(
            "2daSeleccion", "a", "sd.saldo"
        )
        self.assertIn("tipo_art_fab", sql)
        self.assertIn("sd.saldo", sql)
        self.assertIn("<> 0", sql)
        self.assertEqual(params, ["Fabricado"])

    def test_otros_depositos_sin_cambios(self):
        for tipo, esperado in (
            ("Terminado", {"Terminado", "Tercero", "Fabricado 2da"}),
            ("Produccion", {"Fabricado"}),
            ("SemiElaborado", {"Fabricado"}),
        ):
            sql, params = svc._sql_filtro_articulos_deposito_inventario(tipo, "a", "sd.saldo")
            self.assertEqual(set(params), esperado, tipo)
            self.assertNotIn("saldo", sql)

    def test_analizador_separa_2da_de_terminado(self):
        sql, params = svc._sql_filtro_art_por_ambito_deposito("a", "dep")
        self.assertIn("l.saldo_snapshot", sql)
        self.assertIn("2daSeleccion", params)
        self.assertEqual(params.count("Terminado"), 2)  # depósito Terminado + tipo artículo


class CampanaSegundaSeleccionTest(_BaseSqlite):
    def test_campana_2da_incluye_fabricado_con_saldo_y_con_cero(self):
        cid = self._crear([4])
        lineas = self._lineas(cid, 4)
        self.assertIn((10, 4), lineas)
        self.assertEqual(lineas[(10, 4)], Decimal("120"))
        # Fabricado con saldo 0: se incluye para poder contar segunda encontrada
        self.assertIn((11, 4), lineas)

    def test_campana_2da_mantiene_terminado_con_saldo(self):
        cid = self._crear([4])
        lineas = self._lineas(cid, 4)
        self.assertIn((12, 4), lineas)
        self.assertEqual(lineas[(12, 4)], Decimal("49"))

    def test_campana_2da_no_se_infla_con_terminado_tercero_sin_saldo(self):
        cid = self._crear([4])
        arts = {a for a, _ in self._lineas(cid, 4)}
        self.assertNotIn(13, arts)
        self.assertNotIn(14, arts)
        self.assertNotIn(15, arts)
        self.assertNotIn(16, arts)
        self.assertNotIn(17, arts)
        self.assertEqual(arts, {10, 11, 12})

    def test_deposito_terminado_sin_cambios(self):
        cid = self._crear([6])
        arts = {a for a, _ in self._lineas(cid, 6)}
        self.assertEqual(arts, {12, 13, 14, 15, 16})

    def test_depositos_produccion_y_semi_sin_cambios(self):
        cid = self._crear([1, 3])
        self.assertEqual({a for a, _ in self._lineas(cid, 1)}, {10, 11})
        self.assertEqual({a for a, _ in self._lineas(cid, 3)}, {10, 11})

    def test_catalogo_contador_acepta_fabricado_de_2da(self):
        cid = self._crear([4])
        campana = self._campana_dict(cid)
        with self._patch_cursor(), patch(
            "stock.services.inventario_fisico.obtener_campana", return_value=campana
        ):
            ok, data = svc.prefetch_catalogo_ciego("emp", cid, 4, 10)
            ok2, reg = svc.listar_conteos_registrados_ciego("emp", cid, 4, 10)
        self.assertTrue(ok, data)
        ids = {a["id_articulo"] for a in data["articulos"]}
        self.assertEqual(ids, {10, 11, 12})
        self.assertTrue(ok2, reg)

    def test_catalogo_contador_terminado_sin_cambios(self):
        cid = self._crear([6])
        campana = self._campana_dict(cid)
        with self._patch_cursor(), patch(
            "stock.services.inventario_fisico.obtener_campana", return_value=campana
        ):
            ok, data = svc.prefetch_catalogo_ciego("emp", cid, 6, 10)
        self.assertTrue(ok, data)
        self.assertEqual({a["id_articulo"] for a in data["articulos"]}, {12, 13, 14, 15, 16})

    def test_conteo_pares_sueltos_2da_y_autorizacion_en_pares_deposito_4(self):
        """Requisito: contar pares sueltos (Fabricado) en dep 4; la cantidad es en pares
        y el Sobrante/Faltante autorizado sale en pares en el depósito 4."""
        cid = self._crear([4])
        campana = self._campana_dict(cid)

        # El contador carga 7 pares sueltos del Fabricado 11 (saldo 0) y 113 pares del 10 (saldo 120)
        eventos = [
            {"client_event_id": "ev-11", "id_articulo": 11, "id_deposito": 4,
             "cantidad": "7", "client_ts": "2027-01-04 10:00:00"},
            {"client_event_id": "ev-10", "id_articulo": 10, "id_deposito": 4,
             "cantidad": "113", "client_ts": "2027-01-04 10:01:00"},
            {"client_event_id": "ev-12", "id_articulo": 12, "id_deposito": 4,
             "cantidad": "49", "client_ts": "2027-01-04 10:02:00"},
        ]
        with self._patch_cursor(), patch(
            "stock.services.inventario_fisico.obtener_campana", return_value=campana
        ):
            resp = svc.sync_eventos("emp", cid, eventos, id_usuario=10)
        self.assertEqual(resp["rechazados"], [])
        self.assertEqual(len(resp["aceptados"]), 3)
        contado = {
            r["id_articulo"]: Decimal(str(r["cantidad_contada"]))
            for r in self.db.execute(
                "SELECT id_articulo, cantidad_contada FROM inv_fisico_linea "
                "WHERE id_campana = ? AND cantidad_contada IS NOT NULL",
                [cid],
            )
        }
        # Se guarda tal cual, en pares (sin convertir a docenas)
        self.assertEqual(contado[11], Decimal("7"))
        self.assertEqual(contado[10], Decimal("113"))

        # Artículo fuera de la campaña (Terminado sin saldo) sigue rechazado
        with self._patch_cursor(), patch(
            "stock.services.inventario_fisico.obtener_campana", return_value=campana
        ):
            resp = svc.sync_eventos(
                "emp", cid,
                [{"client_event_id": "ev-13", "id_articulo": 13, "id_deposito": 4,
                  "cantidad": "1", "client_ts": "2027-01-04 10:03:00"}],
                id_usuario=10,
            )
        self.assertEqual(len(resp["rechazados"]), 1)
        self.assertIn("no pertenece", resp["rechazados"][0]["motivo"])

        # Analizador muestra los Fabricado de 2da
        with self._patch_cursor():
            lineas = svc._query_lineas_analizador(self._cursor(), cid)
        por_art = {l["id_articulo"]: l for l in lineas}
        self.assertEqual(set(por_art), {10, 11, 12})
        self.assertEqual(por_art[10]["diferencia"], Decimal("-7"))
        self.assertEqual(por_art[11]["diferencia"], Decimal("7"))

        # Autorización: Sobrante/Faltante en pares, depósito 4
        revision = self._campana_dict(cid, estado=svc.ESTADO_EN_REVISION)
        alta = MagicMock(return_value=(True, Decimal("9001"), "00012345", None, None))
        with self._patch_cursor(), patch(
            "stock.services.inventario_fisico.obtener_campana", return_value=revision
        ), patch(
            "stock.services.inventario_fisico.contar_conflictos_sync", return_value=0
        ), patch(
            "stock.services.inventario_fisico.recalcular_ajuste_post_snapshot",
            return_value=(True, {}),
        ), patch(
            "stock.services.inventario_fisico.transicionar_campana",
            return_value=(True, {}),
        ), patch("core.services.administranet_stock.alta_movimiento", alta):
            ok, res = svc.autorizar_y_aplicar_campana(
                "emp", cid, id_usuario=9, id_puesto=1, pendientes_cliente=0
            )
        self.assertTrue(ok, res)
        self.assertEqual(res["lineas_ajustadas"], 2)
        movs = {}
        for call in alta.call_args_list:
            cab = call.kwargs["cabecera"]
            self.assertEqual(cab["deposito_origen"], 4)
            self.assertEqual(cab["deposito_destino"], 4)
            movs[cab["motivo_movimiento"]] = call.kwargs["renglones"]
        self.assertEqual(set(movs), {svc.MOTIVO_FALTANTE, svc.MOTIVO_SOBRANTE})
        faltante = movs[svc.MOTIVO_FALTANTE]
        sobrante = movs[svc.MOTIVO_SOBRANTE]
        self.assertEqual(len(faltante), 1)
        self.assertEqual(faltante[0]["IDArt"], 10)
        self.assertEqual(faltante[0]["CodDeposito"], 4)
        self.assertEqual(Decimal(str(faltante[0]["salida"])), Decimal("7"))
        self.assertEqual(len(sobrante), 1)
        self.assertEqual(sobrante[0]["IDArt"], 11)
        self.assertEqual(sobrante[0]["CodDeposito"], 4)
        self.assertEqual(Decimal(str(sobrante[0]["entrada"])), Decimal("7"))

    def test_analizador_terminado_sin_cambios(self):
        cid = self._crear([6])
        lineas = svc._query_lineas_analizador(self._cursor(), cid)
        self.assertEqual({l["id_articulo"] for l in lineas}, {12, 13, 14, 15, 16})


class PacksSegundaSeleccionTest(_BaseSqlite):
    """Los packs de 2da se cuentan en Terminado (6); los pares sueltos en 2da (4)."""

    def setUp(self):
        super().setUp()
        adicionales = [
            (20, "Fabricado 2da", "883765-00 T5 Puma Lifestyle 3P 2da"),
            (21, "Terminado", "938020-00 T4 Puma Women Heart 2P 2da"),
            (22, "Tercero", "37453-M001 L Levis BW Boxer Negro 2U 2da"),
            (23, "Terminado", "906978-13 T4 Puma Unisex Quarter Plain 3P"),
            (24, "Terminado", "3120-00 T4 Reef Invisible Sneaker 3P 2DA  "),
            (25, "Terminado", "Puma 2daOpción 3P"),
            (26, "Terminado", "Puma 3P2da"),
            (27, "Terminado", None),
            (28, "Insumo", "Bolsa de empaque 2da"),
            (29, "Terminado", "Puma 2da referencia intermedia 3P"),
        ]
        for id_art, tipo, nombre in adicionales:
            self.db.execute(
                "INSERT INTO articulo VALUES (?, ?, ?, '', '', ?, 1)",
                [id_art, f"C{id_art}", nombre, tipo],
            )
            for dep in (1, 3, 4, 6):
                self.db.execute(
                    "INSERT INTO stock_deposito VALUES (?, ?, 0)", [id_art, dep]
                )

    def _catalogos(self, cid, dep):
        campana = self._campana_dict(cid)
        with self._patch_cursor(), patch(
            "stock.services.inventario_fisico.obtener_campana", return_value=campana
        ):
            ok, data = svc.prefetch_catalogo_ciego("emp", cid, dep, 10)
            ok2, reg = svc.listar_conteos_registrados_ciego("emp", cid, dep, 10)
        self.assertTrue(ok, data)
        self.assertTrue(ok2, reg)
        return (
            {a["id_articulo"] for a in data["articulos"]},
            {c["id_articulo"] for c in reg["contados"]},
        )

    def _evento(self, cid_evento, id_art, dep, cantidad):
        return {
            "client_event_id": cid_evento,
            "id_articulo": id_art,
            "id_deposito": dep,
            "cantidad": cantidad,
            "client_ts": "2027-01-04 10:00:00",
        }

    def _sincronizar(self, cid, eventos):
        with self._patch_cursor(), patch(
            "stock.services.inventario_fisico.obtener_campana",
            return_value=self._campana_dict(cid),
        ):
            return svc.sync_eventos("emp", cid, eventos, id_usuario=10)

    def _autorizar(self, cid):
        alta = MagicMock(return_value=(True, Decimal("9002"), "00012346", None, None))
        with self._patch_cursor(), patch(
            "stock.services.inventario_fisico.obtener_campana",
            return_value=self._campana_dict(cid, estado=svc.ESTADO_EN_REVISION),
        ), patch(
            "stock.services.inventario_fisico.contar_conflictos_sync", return_value=0
        ), patch(
            "stock.services.inventario_fisico.recalcular_ajuste_post_snapshot",
            return_value=(True, {}),
        ), patch(
            "stock.services.inventario_fisico.transicionar_campana",
            return_value=(True, {}),
        ), patch("core.services.administranet_stock.alta_movimiento", alta):
            ok, res = svc.autorizar_y_aplicar_campana(
                "emp", cid, id_usuario=9, id_puesto=1, pendientes_cliente=0
            )
        self.assertTrue(ok, res)
        movimientos = []
        for call in alta.call_args_list:
            cab = call.kwargs["cabecera"]
            for rng in call.kwargs["renglones"]:
                self.assertNotIn("tipo_unidad", rng)
                self.assertEqual(cab["deposito_origen"], cab["deposito_destino"])
                self.assertEqual(cab["deposito_destino"], rng["CodDeposito"])
                cantidad = Decimal(str(rng["Cantidad"]))
                if cab["motivo_movimiento"] == svc.MOTIVO_FALTANTE:
                    self.assertEqual(Decimal(str(rng["salida"])), cantidad)
                    cantidad = -cantidad
                else:
                    self.assertEqual(cab["motivo_movimiento"], svc.MOTIVO_SOBRANTE)
                    self.assertEqual(Decimal(str(rng["entrada"])), cantidad)
                movimientos.append((rng["IDArt"], rng["CodDeposito"], cantidad))
        return sorted(movimientos)

    def test_packs_2da_sin_saldo_no_entran_en_deposito_4(self):
        cid = self._crear([4])
        packs = (16, 20, 21, 22, 24)
        self.assertEqual({a for a, _ in self._lineas(cid, 4)}, {10, 11, 12})
        catalogo, _ = self._catalogos(cid, 4)
        self.assertEqual(catalogo, {10, 11, 12})
        analizador = svc._query_lineas_analizador(self._cursor(), cid)
        self.assertEqual({l["id_articulo"] for l in analizador}, {10, 11, 12})
        resp = self._sincronizar(
            cid, [self._evento(f"dep4-{a}", a, 4, "1") for a in packs]
        )
        self.assertEqual(resp["aceptados"], [])
        self.assertEqual(len(resp["rechazados"]), len(packs))
        for rechazado in resp["rechazados"]:
            self.assertIn("no pertenece", rechazado["motivo"])

    def test_packs_2da_con_saldo_cero_entran_en_terminado(self):
        cid = self._crear([6])
        esperado = {12, 13, 14, 15, 16, 20, 21, 22, 23, 24, 25, 26, 27, 29}
        lineas = self._lineas(cid, 6)
        self.assertEqual({a for a, _ in lineas}, esperado)
        for a in (16, 20, 21, 22, 24):
            self.assertEqual(lineas[(a, 6)], Decimal("0"))
        # No se agregan Fabricado (pares sueltos) ni Insumos a Terminado
        for a in (10, 11, 17, 28):
            self.assertNotIn((a, 6), lineas)
        catalogo, _ = self._catalogos(cid, 6)
        self.assertEqual(catalogo, esperado)
        analizador = svc._query_lineas_analizador(self._cursor(), cid)
        self.assertEqual({l["id_articulo"] for l in analizador}, esperado)

    def test_fabricado_2da_sin_saldo_se_cuenta_y_autoriza_en_terminado(self):
        cid = self._crear([6])
        catalogo, _ = self._catalogos(cid, 6)
        self.assertIn(20, catalogo)
        resp = self._sincronizar(cid, [self._evento("f2da-20", 20, 6, "5")])
        self.assertEqual(resp["rechazados"], [])
        self.assertEqual(len(resp["aceptados"]), 1)
        _, registrados = self._catalogos(cid, 6)
        self.assertEqual(registrados, {20})
        # 5 packs de 3P quedan como 5 packs en el depósito 6
        self.assertEqual(self._autorizar(cid), [(20, 6, Decimal("5"))])

    def test_conteo_packs_en_6_y_pares_sueltos_en_4_conserva_unidades(self):
        self.db.execute(
            "UPDATE stock_deposito SET saldo = 8 WHERE id_articulo = 21 AND id_deposito = 6"
        )
        cid = self._crear([4, 6])
        eventos = [
            self._evento("p6-20", 20, 6, "5"),
            self._evento("p6-21", 21, 6, "3"),
            self._evento("p6-22", 22, 6, "2"),
            self._evento("s4-11", 11, 4, "7"),
            self._evento("s4-10", 10, 4, "113"),
            self._evento("fuera-10", 10, 6, "1"),
        ]
        resp = self._sincronizar(cid, eventos)
        self.assertEqual(len(resp["aceptados"]), 5)
        self.assertEqual(
            [r["client_event_id"] for r in resp["rechazados"]], ["fuera-10"]
        )
        _, reg6 = self._catalogos(cid, 6)
        _, reg4 = self._catalogos(cid, 4)
        self.assertEqual(reg6, {20, 21, 22})
        self.assertEqual(reg4, {10, 11})
        self.assertEqual(
            self._autorizar(cid),
            sorted([
                (20, 6, Decimal("5")),
                (21, 6, Decimal("-5")),
                (22, 6, Decimal("2")),
                (11, 4, Decimal("7")),
                (10, 4, Decimal("-7")),
            ]),
        )

    def test_packs_2da_no_cambian_produccion_y_semi(self):
        cid = self._crear([1, 3])
        for dep in (1, 3):
            self.assertEqual({a for a, _ in self._lineas(cid, dep)}, {10, 11})
            catalogo, _ = self._catalogos(cid, dep)
            self.assertEqual(catalogo, {10, 11})
        analizador = svc._query_lineas_analizador(self._cursor(), cid)
        self.assertEqual({l["id_articulo"] for l in analizador}, {10, 11})

    def test_campana_mixta_terminado_y_2da_aplica_filtro_por_deposito(self):
        cid = self._crear([4, 6])
        analizador = svc._query_lineas_analizador(self._cursor(), cid)
        dep4 = {l["id_articulo"] for l in analizador if l["id_deposito"] == 4}
        dep6 = {l["id_articulo"] for l in analizador if l["id_deposito"] == 6}
        self.assertEqual(dep4, {10, 11, 12})
        self.assertEqual(dep6, {12, 13, 14, 15, 16, 20, 21, 22, 23, 24, 25, 26, 27, 29})
