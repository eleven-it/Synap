"""Edición acotada de códigos de barras y fotos, con registro por usuario."""
from __future__ import annotations

import io
import json
import re
import uuid
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path

from django.conf import settings
from PIL import Image, UnidentifiedImageError
from MySQLdb.cursors import DictCursor

from core.mysql_pool import get_mysql_pool, mysql_cursor

CODIGOS = {
    "barra_unidad": "NroCodBarra",
    "barra_fabrica": "NroCodBarraF",
    "barra_display": "nro_cod_barra_display",
    "barra_bulto": "nro_cod_barra_bulto",
}
MAX_CODIGO = {"NroCodBarra": 255, "NroCodBarraF": 255,
              "nro_cod_barra_display": 70, "nro_cod_barra_bulto": 70}
MAX_FOTO_BYTES = 8 * 1024 * 1024


@contextmanager
def _transaction_cursor(base_empresa):
    """La ficha y su auditoría se confirman o revierten juntas."""
    with get_mysql_pool().get_connection(base_empresa) as conn:
        conn.autocommit(False)
        cur = conn.cursor(DictCursor)
        try:
            yield cur
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            cur.close()
            conn.autocommit(True)


def _base_segura(base_empresa):
    if not re.fullmatch(r"[A-Za-z0-9_]+", str(base_empresa or "")):
        raise ValueError("Empresa inválida.")
    return base_empresa


@lru_cache(maxsize=128)
def asegurar_tablas(base_empresa):
    _base_segura(base_empresa)
    with mysql_cursor(base_empresa) as cur:
        cur.execute("""CREATE TABLE IF NOT EXISTS synap_articulo_foto (
            id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,
            id_articulo BIGINT NOT NULL,
            ruta VARCHAR(300) NOT NULL,
            id_usuario BIGINT NOT NULL,
            fecha DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            INDEX idx_articulo (id_articulo, id)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""")
        cur.execute("""CREATE TABLE IF NOT EXISTS synap_articulo_cambio (
            id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,
            id_articulo BIGINT NOT NULL,
            id_usuario BIGINT NOT NULL,
            fecha DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            antes_json TEXT NOT NULL,
            despues_json TEXT NOT NULL,
            foto_ruta VARCHAR(300) NULL,
            INDEX idx_articulo (id_articulo, id)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""")


def _row_articulo(cur, id_articulo, lock=False):
    cur.execute("""SELECT IDArt, NombreArticulo, id_manual,
        NroCodBarra, NroCodBarraF, nro_cod_barra_display, nro_cod_barra_bulto
        FROM articulo WHERE IDArt=%s""" + (" FOR UPDATE" if lock else ""), [id_articulo])
    return cur.fetchone()


def buscar_articulos(base_empresa, consulta, limite=25):
    q = str(consulta or "").strip()[:100]
    if not q:
        return []
    like = "%" + q.replace("%", "\\%").replace("_", "\\_") + "%"
    with mysql_cursor(base_empresa, dict_cursor=True) as cur:
        cur.execute("""SELECT IDArt, NombreArticulo, id_manual,
            NroCodBarra, NroCodBarraF, nro_cod_barra_display, nro_cod_barra_bulto
            FROM articulo WHERE CAST(IDArt AS CHAR)=%s OR id_manual=%s
            OR NroCodBarra=%s OR NroCodBarraF=%s
            OR nro_cod_barra_display=%s OR nro_cod_barra_bulto=%s
            OR NombreArticulo LIKE %s OR id_manual LIKE %s
            ORDER BY CASE WHEN CAST(IDArt AS CHAR)=%s OR id_manual=%s
                OR NroCodBarra=%s OR NroCodBarraF=%s
                OR nro_cod_barra_display=%s OR nro_cod_barra_bulto=%s THEN 0 ELSE 1 END,
                NombreArticulo LIMIT %s""",
            [q] * 6 + [like, like] + [q] * 6 + [min(max(int(limite), 1), 50)])
        return [dict(r) for r in cur.fetchall()]


def obtener_articulo(base_empresa, id_articulo):
    asegurar_tablas(base_empresa)
    with mysql_cursor(base_empresa, dict_cursor=True) as cur:
        row = _row_articulo(cur, id_articulo)
        if not row:
            return None
        cur.execute("""SELECT id, fecha FROM synap_articulo_foto
            WHERE id_articulo=%s ORDER BY id DESC LIMIT 20""", [id_articulo])
        fotos = [{"url": f"/stock/articulos/foto/{r['id']}/", "fecha": str(r["fecha"])}
                 for r in cur.fetchall()]
        item = dict(row)
        item["fotos"] = fotos
        return item


def _preparar_foto(archivo):
    if not archivo:
        return None
    if archivo.size > MAX_FOTO_BYTES:
        raise ValueError("La foto supera 8 MB.")
    if archivo.content_type not in ("image/jpeg", "image/png", "image/webp"):
        raise ValueError("Elegí una foto JPG, PNG o WebP.")
    try:
        img = Image.open(archivo)
        img.verify()
        archivo.seek(0)
        img = Image.open(archivo)
        if img.width * img.height > 30_000_000:
            raise ValueError("La foto es demasiado grande.")
        img.thumbnail((1600, 1600))
        salida = io.BytesIO()
        img.convert("RGB").save(salida, "JPEG", quality=85, optimize=True)
        return salida.getvalue()
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise ValueError("La foto no es una imagen válida o es demasiado grande.") from exc


def guardar_articulo(base_empresa, id_articulo, id_usuario, valores, archivo=None):
    """Actualiza sólo cuatro códigos. Foto y cambios quedan asociados al usuario."""
    asegurar_tablas(base_empresa)
    nuevos = {col: str(valores.get(campo, "") or "").strip()
              for campo, col in CODIGOS.items()}
    for columna, valor in nuevos.items():
        if len(valor) > MAX_CODIGO[columna] or any(ord(c) < 32 for c in valor):
            raise ValueError(f"Código de barras inválido en {columna} (máximo {MAX_CODIGO[columna]} caracteres).")
    no_vacios = [v for v in nuevos.values() if v]
    if len(no_vacios) != len(set(no_vacios)):
        raise ValueError("Un mismo código no puede representar dos presentaciones del artículo.")
    foto_bytes = _preparar_foto(archivo)
    ruta = None
    destino = None
    if foto_bytes:
        base = _base_segura(base_empresa)
        ruta = f"articulos/{base}/{int(id_articulo)}/{uuid.uuid4().hex}.jpg"
        destino = Path(settings.MEDIA_ROOT) / ruta
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_bytes(foto_bytes)
    try:
        with _transaction_cursor(base_empresa) as cur:
            anterior = _row_articulo(cur, id_articulo, lock=True)
            if not anterior:
                raise ValueError("Artículo inexistente.")
            for col, valor in nuevos.items():
                if not valor:
                    continue
                cur.execute("""SELECT IDArt FROM articulo WHERE IDArt<>%s AND
                    (NroCodBarra=%s OR NroCodBarraF=%s OR
                     nro_cod_barra_display=%s OR nro_cod_barra_bulto=%s)
                    LIMIT 1""", [id_articulo, valor, valor, valor, valor])
                if cur.fetchone():
                    raise ValueError(f"El código {valor} ya pertenece a otro artículo.")
            cambios = any(str(anterior.get(col) or "").strip() != nuevos[col] for col in CODIGOS.values())
            if not cambios and not ruta:
                return False
            cur.execute("""UPDATE articulo SET NroCodBarra=%s, NroCodBarraF=%s,
                nro_cod_barra_display=%s, nro_cod_barra_bulto=%s WHERE IDArt=%s""",
                [nuevos[c] or None for c in CODIGOS.values()] + [id_articulo])
            if ruta:
                cur.execute("""INSERT INTO synap_articulo_foto
                    (id_articulo,ruta,id_usuario) VALUES (%s,%s,%s)""",
                    [id_articulo, ruta, id_usuario])
            cur.execute("""INSERT INTO synap_articulo_cambio
                (id_articulo,id_usuario,antes_json,despues_json,foto_ruta)
                VALUES (%s,%s,%s,%s,%s)""",
                [id_articulo, id_usuario,
                 json.dumps({c: anterior.get(c) for c in CODIGOS.values()}, default=str),
                 json.dumps(nuevos), ruta])
        return True
    except Exception:
        if destino:
            destino.unlink(missing_ok=True)
        raise


def obtener_foto(base_empresa, id_foto):
    asegurar_tablas(base_empresa)
    with mysql_cursor(base_empresa, dict_cursor=True) as cur:
        cur.execute("SELECT ruta FROM synap_articulo_foto WHERE id=%s", [id_foto])
        row = cur.fetchone()
    if not row:
        return None
    base = _base_segura(base_empresa)
    ruta = str(row["ruta"])
    if not ruta.startswith(f"articulos/{base}/"):
        return None
    raiz = Path(settings.MEDIA_ROOT).resolve()
    archivo = (raiz / ruta).resolve()
    if raiz not in archivo.parents or not archivo.is_file():
        return None
    return archivo
