from contextlib import nullcontext
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.core.exceptions import ValidationError
from django.test import RequestFactory, SimpleTestCase

from mpr.repositories import parte as repo_parte
from mpr.services import agregar_ajuste_parte
from mpr.views import AjusteParteView


def _cursor(*resultados):
    cur = MagicMock()
    cur.fetchall.side_effect = list(resultados)
    return cur, patch.object(repo_parte, "mysql_cursor", return_value=nullcontext(cur))


class CantidadesAjustePorLineaTest(SimpleTestCase):
    def test_ajuste_con_linea_suma_en_su_linea(self):
        cur, p = _cursor(
            [{"id_mpr_linea": 1, "total": Decimal("10")}, {"id_mpr_linea": 3, "total": Decimal("5")}],
            [{"id_mpr_linea": 3, "total": Decimal("-2")}],
        )
        with p:
            res = repo_parte.cantidades_ajuste_por_linea("t", 1, 2, 3)
        self.assertEqual(res, {1: Decimal("10"), 3: Decimal("3")})

    def test_ajuste_historico_sin_linea_con_un_solo_renglon_se_atribuye(self):
        cur, p = _cursor(
            [{"id_mpr_linea": 1, "total": Decimal("10")}],
            [{"id_mpr_linea": None, "total": Decimal("4")}],
        )
        with p:
            res = repo_parte.cantidades_ajuste_por_linea("t", 1, 2, 3)
        self.assertEqual(res, {1: Decimal("14")})

    def test_ajuste_historico_sin_linea_con_varias_lineas_es_ambiguo(self):
        cur, p = _cursor(
            [{"id_mpr_linea": 1, "total": Decimal("10")}, {"id_mpr_linea": 3, "total": Decimal("5")}],
            [{"id_mpr_linea": None, "total": Decimal("4")}],
        )
        with p, self.assertRaisesMessage(ValueError, "sin atribución inequívoca"):
            repo_parte.cantidades_ajuste_por_linea("t", 1, 2, 3)

    def test_renglon_historico_sin_linea_y_ajuste_sin_linea(self):
        cur, p = _cursor(
            [{"id_mpr_linea": None, "total": Decimal("10")}],
            [{"id_mpr_linea": None, "total": Decimal("-3")}],
        )
        with p:
            res = repo_parte.cantidades_ajuste_por_linea("t", 1, 2, 3)
        self.assertEqual(res, {None: Decimal("7")})


class OpcionesLineaAjusteTest(SimpleTestCase):
    def test_opciones_salen_de_las_lineas_del_parte_con_cantidad_efectiva(self):
        cur, p = _cursor(
            [{"id_mpr_linea": 1, "nombre": "L1", "total": Decimal("10")},
             {"id_mpr_linea": 3, "nombre": "L3", "total": Decimal("5")}],
            [{"id_mpr_linea": 3, "total": Decimal("-2")}],
        )
        with p:
            res = repo_parte.opciones_linea_ajuste("t", 1, 2, 3)
        self.assertEqual([(o["id"], o["cantidad_efectiva"]) for o in res["opciones"]],
                         [(1, Decimal("10")), (3, Decimal("3"))])
        self.assertEqual(res["sin_linea"], Decimal("0"))

    def test_ajuste_sin_linea_ambiguo_se_informa_y_no_se_atribuye(self):
        cur, p = _cursor(
            [{"id_mpr_linea": 1, "nombre": "L1", "total": Decimal("10")},
             {"id_mpr_linea": 3, "nombre": "L3", "total": Decimal("5")}],
            [{"id_mpr_linea": None, "total": Decimal("4")}],
        )
        with p:
            res = repo_parte.opciones_linea_ajuste("t", 1, 2, 3)
        self.assertEqual(res["sin_linea"], Decimal("4"))
        self.assertEqual([o["cantidad_efectiva"] for o in res["opciones"]], [Decimal("10"), Decimal("5")])


class AgregarAjusteParteLineaTest(SimpleTestCase):
    def llamar(self, cantidades, *, id_mpr_linea=None, delta="5", error_cantidades=None):
        parte = MagicMock(id_mpr_parte=77, fecha_produccion=None, id_mpr_turno=None)
        crear = MagicMock()
        stock = MagicMock()
        kw = {"side_effect": error_cantidades} if error_cantidades else {"return_value": cantidades}
        with patch("mpr.repositories.parte.obtener_parte_por_pk", return_value=parte), \
             patch("mpr.repositories.parte.cantidades_ajuste_por_linea", **kw), \
             patch("mpr.repositories.parte.crear_ajuste", crear), \
             patch("mpr.services.get_deposito_produccion_mpr", return_value=None), \
             patch("mpr.services._registrar_delta_stock_ajuste", stock):
            agregar_ajuste_parte("t", "77", 2, 3, delta, "motivo", 9, id_mpr_linea=id_mpr_linea)
        return crear

    def test_una_sola_linea_no_exige_elegirla(self):
        crear = self.llamar({3: Decimal("10")})
        self.assertEqual(crear.call_args.kwargs["id_mpr_linea"], 3)

    def test_varias_lineas_sin_elegir_se_rechaza_y_no_escribe(self):
        with self.assertRaisesMessage(ValidationError, "Elegí la línea"):
            self.llamar({1: Decimal("10"), 3: Decimal("5")})

    def test_linea_que_no_figura_en_el_parte_se_rechaza(self):
        with self.assertRaisesMessage(ValidationError, "no figura en el parte"):
            self.llamar({1: Decimal("10"), 3: Decimal("5")}, id_mpr_linea=9)

    def test_delta_que_deja_negativa_la_linea_elegida_se_rechaza(self):
        with self.assertRaisesMessage(ValidationError, "negativo"):
            self.llamar({1: Decimal("10"), 3: Decimal("5")}, id_mpr_linea=3, delta="-6")

    def test_delta_se_valida_solo_contra_la_linea_elegida(self):
        crear = self.llamar({1: Decimal("10"), 3: Decimal("5")}, id_mpr_linea=1, delta="-6")
        self.assertEqual(crear.call_args.kwargs["id_mpr_linea"], 1)

    def test_ajuste_historico_ambiguo_se_rechaza_con_mensaje(self):
        with self.assertRaisesMessage(ValidationError, "sin atribución inequívoca"):
            self.llamar(None, error_cantidades=ValueError("Hay ajustes históricos sin atribución inequívoca. Revisá el parte."))

    def test_renglon_historico_sin_linea_se_ajusta_con_linea_none(self):
        crear = self.llamar({None: Decimal("10")})
        self.assertIsNone(crear.call_args.kwargs["id_mpr_linea"])


class AjusteParteViewTest(SimpleTestCase):
    def test_volver_al_detalle_solo_si_viene_del_detalle(self):
        rf = RequestFactory()
        r1 = AjusteParteView._volver(rf.post("/x", {"volver": "detalle"}), "12")
        self.assertIn("/partes-pendientes/12/", r1.url)
        r2 = AjusteParteView._volver(rf.post("/x", {}), "12")
        self.assertNotIn("/partes-pendientes/", r2.url)
        r3 = AjusteParteView._volver(rf.post("/x", {"volver": "detalle"}), "abc-uuid")
        self.assertNotIn("/partes-pendientes/", r3.url)


class PlantillaAjusteParteTest(SimpleTestCase):
    def render(self, grupos):
        from django.template.loader import render_to_string

        return render_to_string(
            "mpr/includes/ajuste_parte_form.html",
            {"detalle": {"cabecera": {"id_parte": 12}, "ajuste_grupos": grupos}},
        )

    def grupo(self, opciones, requiere, sin_linea=Decimal("0")):
        return {"id_articulo": 2, "id_operario": 3, "codigo": "A1", "descripcion": "Media", "operario_nombre": "Julia",
                "opciones": opciones, "requiere_linea": requiere, "sin_linea": sin_linea}

    def test_con_varias_lineas_el_selector_es_obligatorio_y_lista_cada_linea(self):
        html = self.render([self.grupo([
            {"id": 1, "nombre": "L1", "cantidad_efectiva": Decimal("10")},
            {"id": 3, "nombre": "L3", "cantidad_efectiva": Decimal("5")},
        ], True)])
        self.assertIn('name="id_mpr_linea" required', html)
        self.assertIn('value="1"', html)
        self.assertIn('value="3"', html)
        self.assertIn("Elegí la línea", html)
        self.assertIn("/parte-produccion/12/ajuste/", html)
        self.assertIn('name="volver" value="detalle"', html)

    def test_con_una_linea_no_obliga_y_historico_envia_vacio(self):
        html = self.render([self.grupo([{"id": None, "nombre": "Sin línea registrada", "cantidad_efectiva": Decimal("7")}], False)])
        self.assertNotIn("required>", html.split("id_mpr_linea")[1].split(">")[0] + ">")
        self.assertIn('<option value="">Sin línea registrada', html)

    def test_aviso_de_ajustes_historicos_sin_atribucion(self):
        html = self.render([self.grupo([
            {"id": 1, "nombre": "L1", "cantidad_efectiva": Decimal("10")},
            {"id": 3, "nombre": "L3", "cantidad_efectiva": Decimal("5")},
        ], True, Decimal("4"))])
        self.assertIn("ajustes históricos sin línea", html)

    def test_sin_grupos_no_dibuja_nada(self):
        self.assertEqual(self.render([]).strip(), "")


class ReasignarAjusteHistoricoTest(SimpleTestCase):
    def llamar(self, errores_cc=None, error_repo=None):
        from datetime import date

        from mpr.services import reasignar_ajuste_historico_sin_linea

        cur = MagicMock()
        cur.fetchone.return_value = {"fecha_produccion": date(2026, 12, 1), "id_mpr_turno": 1}
        repo = MagicMock(side_effect=error_repo) if error_repo else MagicMock(return_value=True)
        with patch("mpr.db.mysql_cursor", return_value=nullcontext(cur)), \
             patch("mpr.services._validar_turnos_parte_sin_control_calidad", return_value=errores_cc or []), \
             patch("mpr.repositories.parte.reasignar_ajuste_sin_linea", repo):
            return reasignar_ajuste_historico_sin_linea("t", 5, 2, 9), repo

    def test_reasigna_cuando_el_turno_no_tiene_control_de_calidad(self):
        ok, repo = self.llamar()
        self.assertTrue(ok)
        repo.assert_called_once_with("t", 5, 2, 9)

    def test_rechaza_si_el_turno_ya_tiene_control_de_calidad(self):
        from mpr.services import reasignar_ajuste_historico_sin_linea  # noqa: F401

        with self.assertRaisesMessage(ValidationError, "control de calidad"):
            self.llamar(errores_cc=["El turno ya tiene control de calidad."])

    def test_errores_del_repositorio_salen_como_validation_error(self):
        with self.assertRaisesMessage(ValidationError, "no figura en el parte"):
            self.llamar(error_repo=ValueError("La línea elegida no figura en el parte para ese artículo y operario."))


class ExcepcionSemanaApoyosInactivosTest(SimpleTestCase):
    def test_apoyo_inactivo_no_cuenta_como_excepcion(self):
        from mpr.services import _operario_tiene_excepcion_semana

        dia = {"2026-12-01": [{"lineas_apoyo": [{"id": 2, "activo": False}]}]}
        self.assertFalse(_operario_tiene_excepcion_semana(dia))
        dia = {"2026-12-01": [{"lineas_apoyo": [{"id": 2, "activo": True}]}]}
        self.assertTrue(_operario_tiene_excepcion_semana(dia))
