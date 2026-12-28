import io
from contextlib import contextmanager
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase
from PIL import Image

from stock.services import articulo_actualizacion_rapida as servicio
from stock.services import inventario_fisico as inventario
from stock.services.inventario_fisico import serializar_articulo_catalogo_ciego


class FichaRapidaTests(SimpleTestCase):
    def test_busqueda_incluye_todas_las_presentaciones(self):
        class Cursor:
            sql = ""
            def execute(self, sql, params):
                self.sql = sql
                self.params = params
            def fetchall(self): return []
        cur = Cursor()
        @contextmanager
        def cursor_falso(*_args, **_kwargs):
            yield cur
        with patch.object(servicio, "mysql_cursor", cursor_falso):
            self.assertEqual(servicio.buscar_articulos("prueba", "779", 10), [])
        for col in servicio.CODIGOS.values():
            self.assertIn(col, cur.sql)
        self.assertIn("NombreArticulo LIKE", cur.sql)

    @patch.object(servicio, "asegurar_tablas")
    def test_codigo_repetido_entre_presentaciones_se_rechaza(self, _tablas):
        with self.assertRaisesRegex(ValueError, "dos presentaciones"):
            servicio.guardar_articulo("prueba", 1, 7, {
                "barra_unidad": "123", "barra_display": "123",
            })

    def test_foto_se_convierte_a_jpeg_sin_metadatos(self):
        data = io.BytesIO()
        Image.new("RGB", (80, 40), "red").save(data, "PNG")
        archivo = SimpleUploadedFile("prueba.png", data.getvalue(), content_type="image/png")
        salida = servicio._preparar_foto(archivo)
        img = Image.open(io.BytesIO(salida))
        self.assertEqual(img.format, "JPEG")
        self.assertEqual(img.size, (80, 40))

    def test_catalogo_ciego_incluye_cuatro_ean_y_factores(self):
        row = serializar_articulo_catalogo_ciego({
            "id_articulo": 3, "codigo": "INT-3", "nombre": "Ejemplo",
            "ean": ["u", "f", "d", "b"], "ean_display": "d", "ean_bulto": "b",
            "unidades_display": "12", "unidades_bulto": "72",
        })
        self.assertEqual(len(row["ean"]), 4)
        self.assertEqual(row["unidades_display"], "12")
        self.assertEqual(row["unidades_bulto"], "72")

    def test_prefetch_con_ean_y_equivalencias_angelita(self):
        class Cursor:
            sql = ""
            queries = []
            def execute(self, sql, _params):
                self.sql = sql
                self.queries.append(sql)
            def fetchall(self):
                if "FROM articulo_prov" in self.sql:
                    return [{"IDArt": 3, "cantidad_unidad_display": 12,
                             "multiplicador_comp": 6, "cantidad_display_bulto": 6,
                             "lote": "No", "serie": "No"}]
                return [{"id_articulo": 3, "codigo": "INT-3", "nombre": "Ejemplo",
                         "ean1": "u", "ean2": "f", "ean_display": "d", "ean_bulto": "b"}]
        cur = Cursor()
        @contextmanager
        def cursor_falso(*_args, **_kwargs):
            yield cur
        campana = {"estado": inventario.ESTADO_EN_CONTEO,
                   "depositos": [1], "catalogo_version": "v1"}
        with patch.object(inventario, "obtener_campana", return_value=campana), \
             patch.object(inventario, "usuario_asignado_a_campana", return_value=True), \
             patch.object(inventario, "_nombre_tabla", return_value="articulo"), \
             patch.object(inventario, "_fetch_deposito", return_value={"tipo_mpr": "Terminado"}), \
             patch.object(inventario, "mysql_cursor", cursor_falso):
            ok, resultado = inventario.prefetch_catalogo_ciego("prueba", 2, 1, 9)
        self.assertTrue(ok, resultado)
        articulo = resultado["articulos"][0]
        self.assertEqual(articulo["ean"], ["u", "f", "d", "b"])
        self.assertEqual(articulo["unidades_display"], "12")
        self.assertEqual(articulo["unidades_bulto"], "72")
        self.assertNotIn("saldo", articulo)
        self.assertEqual(len(cur.queries), 2)
