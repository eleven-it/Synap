from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase

from core.services.legacy_mysql_schema import catalog
from mpr import services_migracion_multilinea as svc

D = Decimal


def _estado(renglones, partes, tiene_estado=True, tiene_cols=True):
    st = svc.EstadoDatos(
        existe_pl=True,
        existe_p=True,
        tiene_estado=tiene_estado,
        tiene_origen=tiene_estado,
        tiene_declarada=tiene_cols,
        tiene_aprobada=tiene_cols,
    )
    for i, parte, cant, decl, aprob in renglones:
        st.renglones[i] = svc.Renglon(
            id=i,
            id_parte=parte,
            id_articulo=100,
            id_operario=7,
            cantidad=D(cant),
            declarada=None if decl is None else D(decl),
            aprobada=None if aprob is None else D(aprob),
            id_maquina=1,
        )
    st.partes = {k: (v, "movil_operario") for k, v in partes.items()}
    return st


# Caso real del PR #108: legacy aprobados sin backfill + móviles/planilla con cantidad=0.
PARTES = {1: "aprobado", 2: "aprobado", 3: "borrador", 4: "pendiente", 5: "borrador", 6: "aprobado", 7: "pendiente"}
RENGLONES = [
    (1, 1, 120, 0, None),
    (2, 1, 48, 0, None),
    (3, 2, 50, 50, 50),
    (4, 3, 0, 36, None),
    (5, 4, 0, 24, None),
    (6, 4, 0, 12, None),
    (7, 5, 0, 18, None),
    (8, 6, 30, 36, 30),
    (9, 7, 0, 0, 0),
]


def _snap():
    return _estado(RENGLONES, PARTES)


def _post_ok():
    rs = [(i, p, c, (c if i in (1, 2) else d), (c if i in (1, 2) else a)) for i, p, c, d, a in RENGLONES]
    return _estado(rs, PARTES)


class DiagnosticoTest(SimpleTestCase):
    def test_caso_pr108(self):
        d = svc.diagnosticar(_snap())
        self.assertEqual(d["upd_original"], 6)
        self.assertEqual(d["upd_parche"], 2)
        self.assertEqual(d["en_riesgo_se_pondrian_en_0"], 4)
        self.assertEqual(d["en_riesgo_ids"], [4, 5, 6, 7])
        self.assertEqual(d["posible_danio_previo"], 1)
        self.assertEqual(d["aprobado_con_aprobada_null_revisar"], 0)
        self.assertEqual(svc.renglones_backfill_esperado(_snap()), {1, 2})

    def test_base_legacy_sin_columnas_completa_todo(self):
        st = _estado([(1, 1, 120, None, None), (2, 2, 0, None, None)], {1: None, 2: None}, False, False)
        d = svc.diagnosticar(st)
        self.assertEqual(d["upd_parche"], 2)
        self.assertEqual(d["en_riesgo_se_pondrian_en_0"], 0)
        self.assertEqual(svc.renglones_backfill_esperado(st), {1, 2})

    def test_aprobado_con_aprobada_null_y_declarada_se_avisa(self):
        st = _estado([(1, 1, 10, 12, None)], {1: "aprobado"})
        self.assertEqual(svc.diagnosticar(st)["aprobado_con_aprobada_null_revisar"], 1)
        self.assertEqual(svc.renglones_backfill_esperado(st), set())


class VerificacionTest(SimpleTestCase):
    def test_ok_solo_backfill_esperado(self):
        v = svc.evaluar_verificacion(_snap(), _post_ok(), 2)
        self.assertTrue(v.ok, v.errores)
        self.assertEqual(v.cambiados, {1, 2})

    def test_update_sin_filtro_falla_y_planifica_rollback_de_todo(self):
        rs = [(i, p, c, c if a is None else d, c if a is None else a) for i, p, c, d, a in RENGLONES]
        post = _estado(rs, PARTES)
        v = svc.evaluar_verificacion(_snap(), post, 2)
        self.assertFalse(v.ok)
        self.assertEqual(v.inesperados, {4, 5, 6, 7})
        plan = svc.plan_rollback(_snap(), post, v)
        self.assertTrue(plan["posible"])
        self.assertEqual(plan["restaurar"], [1, 2, 4, 5, 6, 7])

    def test_conteo_del_proveedor_distinto_falla(self):
        v = svc.evaluar_verificacion(_snap(), _post_ok(), 3)
        self.assertFalse(v.ok)
        self.assertTrue(any("informa 3" in e for e in v.errores))

    def test_sin_backfill_rows_falla(self):
        self.assertFalse(svc.evaluar_verificacion(_snap(), _post_ok(), None).ok)

    def test_renglon_nuevo_en_paralelo_falla(self):
        post = _post_ok()
        post.renglones[10] = svc.Renglon(10, 3, 555, 9, D(0), D(40), None)
        v = svc.evaluar_verificacion(_snap(), post, 2)
        self.assertFalse(v.ok)
        self.assertTrue(any("Renglones nuevos" in e for e in v.errores))

    def test_parte_aprobado_en_paralelo_no_se_revierte(self):
        post = _post_ok()
        post.partes[4] = ("aprobado", "movil_operario")
        post.renglones[5] = svc.Renglon(5, 4, 100, 7, D(0), D(24), D(24))
        v = svc.evaluar_verificacion(_snap(), post, 2)
        self.assertFalse(v.ok)
        self.assertEqual(v.concurrentes, {5})
        plan = svc.plan_rollback(_snap(), post, v)
        self.assertEqual(plan["restaurar"], [1, 2])
        self.assertEqual(plan["no_tocar_revision_manual"], [5])

    def test_cantidad_editada_falla(self):
        post = _post_ok()
        post.renglones[3] = svc.Renglon(3, 2, 100, 7, D(51), D(50), D(50), 1)
        self.assertFalse(svc.evaluar_verificacion(_snap(), post, 2).ok)

    def test_snapshot_legacy_sin_columnas_no_permite_rollback_por_valor(self):
        snap = _estado([(1, 1, 120, None, None)], {1: None}, False, False)
        post = _estado([(1, 1, 120, 0, 0)], {1: "aprobado"})
        v = svc.evaluar_verificacion(snap, post, 1)
        self.assertFalse(v.ok)
        self.assertFalse(svc.plan_rollback(snap, post, v)["posible"])

    def test_reejecucion_sin_cambios_ok(self):
        self.assertTrue(svc.evaluar_verificacion(_post_ok(), _post_ok(), 0).ok)


class PermisosTest(SimpleTestCase):
    def test_all_privileges_global(self):
        g = ["GRANT ALL PRIVILEGES ON *.* TO 'root'@'localhost' WITH GRANT OPTION"]
        self.assertEqual(svc.privilegios_faltantes(g, "administranet92"), [])

    def test_falta_alter(self):
        g = [
            "GRANT USAGE ON *.* TO 'mig'@'%'",
            "GRANT SELECT, INSERT, UPDATE, CREATE, INDEX, CREATE TEMPORARY TABLES ON `administranet92`.* TO 'mig'@'%'",
        ]
        self.assertEqual(svc.privilegios_faltantes(g, "administranet92"), ["ALTER"])

    def test_grant_de_otra_base_o_de_tabla_no_cuenta(self):
        g = [
            "GRANT ALL PRIVILEGES ON `otra`.* TO 'x'@'%'",
            "GRANT ALTER ON `administranet92`.`mpr_parte` TO 'x'@'%'",
        ]
        self.assertEqual(len(svc.privilegios_faltantes(g, "administranet92")), len(svc.PRIVILEGIOS_REQUERIDOS))

    def test_comodin_like(self):
        g = ["GRANT ALL PRIVILEGES ON `administranet%`.* TO 'x'@'%'"]
        self.assertEqual(svc.privilegios_faltantes(g, "administranet92"), [])
        g2 = ["GRANT ALL PRIVILEGES ON `admin\\_x`.* TO 'x'@'%'"]
        self.assertTrue(svc.privilegios_faltantes(g2, "adminyx"))


class CodigoProveedorTest(SimpleTestCase):
    def test_backfill_filtra_por_estado_aprobado(self):
        cur = MagicMock()
        cur.rowcount = 2
        n = catalog.backfill_cantidades_parte_linea(cur, "mpr_parte_linea", "mpr_parte")
        sql, params = cur.execute.call_args[0]
        self.assertEqual(n, 2)
        self.assertEqual(tuple(params), ("aprobado",))
        self.assertIn("p.estado IN (%s)", sql)
        self.assertIn("pl.cantidad_declarada = 0", sql)

    def test_proveedor_actual_usa_backfill_acotado(self):
        reg = {p["id"]: p["run"] for p in catalog.PROVIDER_REGISTRY}
        self.assertIn("backfill_cantidades_parte_linea", reg["mpr_maquina_linea_trazabilidad"].__code__.co_names)

    def test_proveedor_sin_backfill_acotado_falla_precheck(self):
        def viejo(conn):  # simula el proveedor con el UPDATE sin filtro
            return {"success": True}

        reg = [dict(p) for p in catalog.PROVIDER_REGISTRY]
        for p in reg:
            if p["id"] == "mpr_maquina_linea_trazabilidad":
                p["run"] = viejo
        with patch.object(catalog, "PROVIDER_REGISTRY", reg):
            res = svc.verificar_codigo_proveedor(MagicMock())
        self.assertFalse(res["ok"])
        self.assertIn("no llama", res["detalle"][0])

    def test_sin_funcion_backfill_falla(self):
        with patch.object(catalog, "backfill_cantidades_parte_linea", None):
            self.assertFalse(svc.verificar_codigo_proveedor(MagicMock())["ok"])


class DumpTest(SimpleTestCase):
    def _cfg(self):
        return {"HOST": "db", "PORT": 3306, "USER": "u", "PASSWORD": "s3cr3t"}

    def test_dump_falla_aborta(self):
        runner = MagicMock(return_value=SimpleNamespace(returncode=2, stderr="Access denied"))
        with self.assertRaises(svc.MigracionAbortada):
            svc.hacer_dump(self._cfg(), "b", ["mpr_parte"], "/tmp/no_existe_mprcmd.sql", "mysqldump", runner)
        cmd = runner.call_args[0][0]
        self.assertNotIn("s3cr3t", " ".join(cmd))
        self.assertTrue(cmd[1].startswith("--defaults-extra-file="))

    def test_dump_ok_y_borra_credenciales(self):
        import os
        import tempfile

        out = os.path.join(tempfile.mkdtemp(), "d.sql")

        def runner(cmd, **kw):
            defaults = cmd[1].split("=", 1)[1]
            self.assertEqual(os.stat(defaults).st_mode & 0o777, 0o600)
            runner.defaults = defaults
            with open(out, "w") as f:
                f.write("-- dump\n-- Dump completed on 2026-12-16\n")
            return SimpleNamespace(returncode=0, stderr="")

        res = svc.hacer_dump(self._cfg(), "b", ["mpr_parte"], out, "mysqldump", runner)
        self.assertTrue(res["ok"])
        self.assertFalse(os.path.exists(runner.defaults))
        self.assertEqual(os.stat(out).st_mode & 0o777, 0o600)

    def test_dump_incompleto_aborta(self):
        import os
        import tempfile

        out = os.path.join(tempfile.mkdtemp(), "d.sql")

        def runner(cmd, **kw):
            with open(out, "w") as f:
                f.write("-- dump cortado\n")
            return SimpleNamespace(returncode=0, stderr="")

        with self.assertRaises(svc.MigracionAbortada):
            svc.hacer_dump(self._cfg(), "b", ["mpr_parte"], out, "mysqldump", runner)


class ComandoTest(SimpleTestCase):
    def test_apply_sin_confirmo_ventana_no_se_conecta(self):
        with patch("mpr.management.commands.mpr_migrar_multilinea.get_connection") as gc:
            with self.assertRaises(CommandError) as cm:
                call_command("mpr_migrar_multilinea", "administranet92", "--apply")
        gc.assert_not_called()
        self.assertEqual(cm.exception.returncode, svc.EXIT_PRECHECK)

    def test_exit_code_del_reporte(self):
        rep = {"modo": "apply", "base": "b", "exit_code": 2, "resultado": "VERIFICACIÓN FALLIDA", "pasos": []}
        with patch("mpr.management.commands.mpr_migrar_multilinea.get_connection"), patch.object(
            svc, "ejecutar_migracion", return_value=rep
        ):
            with self.assertRaises(CommandError) as cm:
                call_command("mpr_migrar_multilinea", "b", "--apply", "--confirmo-ventana", "--json")
        self.assertEqual(cm.exception.returncode, 2)
