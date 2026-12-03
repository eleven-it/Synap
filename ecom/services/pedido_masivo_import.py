"""Importación Excel de pedido masivo (matriz artículo × sucursal).

Formato plantilla v6: hoja ``Pedido`` con A=SuperArt, B=nombre, C oculta=IDArt,
D=precio unitario neto, E=marca, F=foto (enlace), G+=packs. Una fila por SKU.
v5 (sin marca/foto): D=precio y E+=packs.
v4 (sin precio): se importan solo cantidades y el precio sale de la lista.
v3 (sin columna IDArt): se desambigua por nombre / CodArtProv y se prioriza
``id_manual`` frente a colisión con ``IDArt``.
Hoja oculta ``_Synap`` identifica cliente y vendedor.

Modo: **reemplazo total** del borrador (se vacían celdas y queda solo el Excel).
Validación de territorio: cuaterna VCM vendedor → cliente → sucursal → marca.
"""

from __future__ import annotations

import io
import logging
import re
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple
from urllib.parse import unquote, urlsplit

from django.conf import settings
from django.db import transaction
from openpyxl import Workbook, load_workbook
from openpyxl.drawing.image import Image as ExcelImage
from openpyxl.drawing.spreadsheet_drawing import AnchorMarker, OneCellAnchor, XDRPositiveSize2D
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.utils.units import pixels_to_EMU
from openpyxl.worksheet.datavalidation import DataValidation
from PIL import Image as PILImage, ImageOps

from core.mysql_pool import get_mysql_pool
from core.utils.administranet_types import str_or_default, to_decimal_or_none, to_int_or_none
from ecom.models import EcomPedidoMasivoDraft, EcomPedidoMasivoDraftCelda
from ecom.services.catalogo_producto import (
    SQL_TIPOS_ARTICULO_VENDIBLES_PEDIDO,
    es_tipo_articulo_vendible_pedido,
    fotos_urls_articulos,
)
from ecom.services.multiplo_empaque import (
    cantidad_respeta_multiplo,
    mensaje_multiplo_invalido,
    multiplo_empaque_venta,
)
from ecom.services.pedido_masivo_matriz import (
    _clamp_pct,
    _clave_orden_nro_sucursal,
    _nombre_cliente,
    _lista_id_efectiva,
    _precio_real_articulo,
    asegurar_descuento_fila_articulo,
    asegurar_precio_fila_articulo,
    leer_contexto_cliente_masivo,
    listar_sucursales_cliente,
    marcas_asignadas_viajante_cliente,
)

logger = logging.getLogger(__name__)

HOJA_PEDIDO = "Pedido"
HOJA_SUCURSALES = "Sucursales"
HOJA_INSTRUCCIONES = "Instrucciones"
HOJA_META = "_Synap"
MARKER_CODIGO = "codigo_articulo"
PLANTILLA_VERSION = 6
MARKER_IDART = "id_articulo"
MARKER_PRECIO = "precio"
COL_PRECIO = 4
COL_MARCA = 5
COL_FOTO = 6
COL_PRIMERA_SUCURSAL_V6 = 7
COL_PRIMERA_SUCURSAL_V5 = 5
COL_PRIMERA_SUCURSAL_V4 = 4
MAX_BYTES = 8 * 1024 * 1024
MAX_ERRORES = 200
MAX_ARTICULOS_PLANTILLA = 5000  # límite de seguridad para la plantilla vendible

_FILL_ID = PatternFill("solid", fgColor="E2E8F0")
_FILL_HDR = PatternFill("solid", fgColor="0F172A")
_FILL_LOCK = PatternFill("solid", fgColor="F1F5F9")
_FILL_QTY = PatternFill("solid", fgColor="FFFBEB")
_FONT_HDR = Font(color="FFFFFF", bold=True, size=9)
_FONT_HDR_SUC = Font(color="FFFFFF", bold=True, size=8)
_FONT_ID = Font(color="64748B", size=8)
_FONT_ART = Font(size=10)


def _err(
    mensaje: str,
    *,
    code: str,
    fila: Optional[int] = None,
    columna: Optional[str] = None,
    codigo_articulo: str = "",
    nombre_articulo: str = "",
    sucursal: str = "",
) -> Dict[str, Any]:
    return {
        "fila": fila,
        "columna": columna or "",
        "codigo_articulo": codigo_articulo or "",
        "nombre_articulo": nombre_articulo or "",
        "sucursal": sucursal or "",
        "mensaje": mensaje,
        "code": code,
    }


def _aviso(
    mensaje: str,
    *,
    code: str,
    columna: str = "",
) -> Dict[str, Any]:
    return {
        "fila": None,
        "columna": columna,
        "codigo_articulo": "",
        "sucursal": "",
        "mensaje": mensaje,
        "code": code,
        "tipo": "aviso",
    }


def _celda_str(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, float) and val == int(val):
        return str(int(val))
    return str(val).strip()


def _qty_celda(val: Any) -> Tuple[Optional[Decimal], Optional[str]]:
    """Vacío → (None, None). Inválido → (None, mensaje)."""
    if val is None or val == "":
        return None, None
    if isinstance(val, str) and not val.strip():
        return None, None
    if isinstance(val, str):
        val = val.strip().replace(" ", "").replace(",", ".")
    qty = to_decimal_or_none(val)
    if qty is None:
        return None, "Cantidad inválida."
    if qty < 0:
        return None, "La cantidad no puede ser negativa."
    if qty == 0:
        return None, None
    return qty, None


def _codigo_prefijo_desde_nombre(nombre: str) -> str:
    """Primer token del nombre si parece ``id_manual`` (ej. ``906807-03``)."""
    tok = _celda_str(nombre).split(None, 1)[0] if nombre else ""
    if not tok or "-" not in tok:
        return ""
    if re.match(r"^[\w./-]+$", tok):
        return tok
    return ""


def _candidatos_desde_catalogo(
    catalogo: Dict[str, List[Dict[str, Any]]],
    codigo: str,
    nombre_excel: str = "",
) -> List[Dict[str, Any]]:
    """Une candidatos del código de columna A y del prefijo del nombre (SKU)."""
    arts: List[Dict[str, Any]] = []
    seen_ids: Set[int] = set()
    claves = [codigo]
    pref = _codigo_prefijo_desde_nombre(nombre_excel)
    if pref and pref != codigo:
        claves.append(pref)
    for clave in claves:
        for art in catalogo.get(clave) or []:
            aid = to_int_or_none(art.get("id_articulo"))
            if aid is None or aid in seen_ids:
                continue
            seen_ids.add(aid)
            arts.append(art)
    return arts


def _merge_candidatos(*listas: Sequence[Sequence[Dict[str, Any]]]) -> List[Dict[str, Any]]:
    """Une listas de artículos sin duplicar por ``IDArt``."""
    arts: List[Dict[str, Any]] = []
    seen_ids: Set[int] = set()
    for lista in listas:
        for art in lista or []:
            aid = to_int_or_none(art.get("id_articulo"))
            if aid is None or aid in seen_ids:
                continue
            seen_ids.add(aid)
            arts.append(art)
    return arts


def _candidatos_fila_import(
    catalogo: Dict[str, List[Dict[str, Any]]],
    codigo: str,
    nombre_excel: str,
    *,
    id_art_fila: Optional[int] = None,
    arts_por_id: Optional[Dict[int, Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    """Candidatos de una fila: catálogo (código + prefijo nombre) + IDArt columna C."""
    candidatos = _candidatos_desde_catalogo(catalogo, codigo, nombre_excel)
    if id_art_fila is not None and arts_por_id:
        art_id = arts_por_id.get(id_art_fila)
        if art_id:
            candidatos = _merge_candidatos([art_id], candidatos)
    return candidatos


def consultar_articulos_por_codigos(
    base_empresa: str, codigos: Sequence[str]
) -> Dict[str, List[Dict[str, Any]]]:
    """Resuelve códigos Excel → candidatos de ``articulo`` (exacto + SuperArt)."""
    out: Dict[str, List[Dict[str, Any]]] = {}
    unicos = []
    seen: Set[str] = set()
    for c in codigos:
        k = (c or "").strip()
        if not k or k in seen:
            continue
        seen.add(k)
        unicos.append(k)
    if not unicos:
        return out
    sql_base = """
        SELECT
            articulo.IDArt,
            COALESCE(articulo.id_manual, '') AS id_manual,
            COALESCE(articulo.NombreArticulo, '') AS nombre,
            articulo.CodigoMarca,
            COALESCE(articulo.CodArtProv, '') AS cod_art_prov,
            COALESCE(articulo.CodigoArticuloT, '') AS codigo_t,
            COALESCE(articulo.Discontinuo, 'No') AS discontinuo,
            COALESCE(articulo.ecommerce, 'No') AS ecommerce,
            COALESCE(TRIM(articulo.tipo_art_fab), '') AS tipo_art_fab,
            articulo.multiplo_cantidad_vta
        FROM articulo
        WHERE articulo.id_manual = %s
           OR CAST(articulo.IDArt AS CHAR) = %s
           OR articulo.CodigoArticuloT = %s
           OR articulo.NroCodBarra = %s
           OR articulo.NroCodBarraF = %s
           OR articulo.CodArtProv = %s
    """
    sql_superart = (
        sql_base
        + """
           OR articulo.id_manual LIKE %s
           OR articulo.CodArtProv LIKE %s
        LIMIT 80
    """
    )
    sql_exacto = sql_base + " LIMIT 40"
    try:
        pool = get_mysql_pool()
        with pool.get_connection(base_empresa.strip()) as conn:
            cursor = conn.cursor()
            try:
                for codigo in unicos:
                    if "-" not in codigo:
                        like_pref = f"{codigo}-%"
                        cursor.execute(sql_superart, [codigo] * 6 + [like_pref, like_pref])
                    else:
                        cursor.execute(sql_exacto, [codigo] * 6)
                    cols = [d[0] for d in cursor.description] if cursor.description else []
                    rows = [dict(zip(cols, r)) for r in cursor.fetchall()]
                    seen_ids: Set[int] = set()
                    arts: List[Dict[str, Any]] = []
                    for row in rows:
                        aid = to_int_or_none(row.get("IDArt"))
                        if aid is None or aid in seen_ids:
                            continue
                        seen_ids.add(aid)
                        arts.append(
                            {
                                "id_articulo": aid,
                                "id_manual": str_or_default(row.get("id_manual"), ""),
                                "nombre": str_or_default(row.get("nombre"), ""),
                                "codigo_marca": to_int_or_none(row.get("CodigoMarca")),
                                "cod_art_prov": str_or_default(row.get("cod_art_prov"), ""),
                                "codigo_t": str_or_default(row.get("codigo_t"), ""),
                                "discontinuo": str_or_default(row.get("discontinuo"), "No"),
                                "ecommerce": str_or_default(row.get("ecommerce"), "No"),
                                "tipo_art_fab": str_or_default(row.get("tipo_art_fab"), ""),
                                "multiplo_cantidad_vta": row.get("multiplo_cantidad_vta"),
                            }
                        )
                    out[codigo] = arts
            finally:
                cursor.close()
    except Exception as e:
        logger.warning("consultar_articulos_por_codigos: %s", e)
        for codigo in unicos:
            out.setdefault(codigo, [])
    return out


def _art_desde_row(row: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    aid = to_int_or_none(row.get("IDArt") or row.get("id_articulo"))
    if aid is None:
        return None
    return {
        "id_articulo": aid,
        "id_manual": str_or_default(row.get("id_manual"), ""),
        "nombre": str_or_default(row.get("nombre"), ""),
        "codigo_marca": to_int_or_none(row.get("CodigoMarca") or row.get("codigo_marca")),
        "cod_art_prov": str_or_default(row.get("cod_art_prov"), ""),
        "codigo_t": str_or_default(row.get("codigo_t"), ""),
        "discontinuo": str_or_default(row.get("discontinuo"), "No"),
        "ecommerce": str_or_default(row.get("ecommerce"), "No"),
        "tipo_art_fab": str_or_default(row.get("tipo_art_fab"), ""),
        "multiplo_cantidad_vta": row.get("multiplo_cantidad_vta"),
    }


def consultar_articulos_por_ids(
    base_empresa: str, ids: Sequence[int]
) -> Dict[int, Dict[str, Any]]:
    """Resuelve IDArt de plantilla → artículo."""
    out: Dict[int, Dict[str, Any]] = {}
    ids_ok = []
    seen: Set[int] = set()
    for i in ids:
        aid = to_int_or_none(i)
        if aid is None or aid in seen:
            continue
        seen.add(aid)
        ids_ok.append(aid)
    if not ids_ok:
        return out
    ph = ",".join(["%s"] * len(ids_ok))
    sql = f"""
        SELECT
            articulo.IDArt,
            COALESCE(articulo.id_manual, '') AS id_manual,
            COALESCE(articulo.NombreArticulo, '') AS nombre,
            articulo.CodigoMarca,
            COALESCE(articulo.CodArtProv, '') AS cod_art_prov,
            COALESCE(articulo.CodigoArticuloT, '') AS codigo_t,
            COALESCE(articulo.Discontinuo, 'No') AS discontinuo,
            COALESCE(articulo.ecommerce, 'No') AS ecommerce,
            COALESCE(TRIM(articulo.tipo_art_fab), '') AS tipo_art_fab,
            articulo.multiplo_cantidad_vta
        FROM articulo
        WHERE articulo.IDArt IN ({ph})
    """
    try:
        pool = get_mysql_pool()
        with pool.get_connection(base_empresa.strip()) as conn:
            cursor = conn.cursor()
            try:
                cursor.execute(sql, ids_ok)
                cols = [d[0] for d in cursor.description] if cursor.description else []
                for r in cursor.fetchall():
                    art = _art_desde_row(dict(zip(cols, r)))
                    if art:
                        out[int(art["id_articulo"])] = art
            finally:
                cursor.close()
    except Exception as e:
        logger.warning("consultar_articulos_por_ids: %s", e)
    return out


def _territorio(
    draft: EcomPedidoMasivoDraft,
) -> Tuple[List[Dict[str, Any]], Dict[int, Set[int]]]:
    sucursales = listar_sucursales_cliente(
        draft.base_empresa,
        draft.id_cliente,
        draft.cod_viajante,
    )
    sucursales = sorted(sucursales, key=_clave_orden_nro_sucursal)
    if draft.modo == EcomPedidoMasivoDraft.MODO_SIMPLE:
        fijo = to_int_or_none(draft.id_domicilio_fijo)
        if fijo:
            sucursales = [
                s
                for s in sucursales
                if to_int_or_none(s.get("id_cliente_domicilio")) == fijo
            ]
    marcas_map: Dict[int, Set[int]] = {}
    cv = to_int_or_none(draft.cod_viajante)
    for s in sucursales:
        idd = to_int_or_none(s.get("id_cliente_domicilio"))
        if idd is None:
            continue
        if cv is None:
            marcas_map[idd] = set()
            continue
        marcas_map[idd] = set(
            marcas_asignadas_viajante_cliente(
                draft.base_empresa,
                cv,
                draft.id_cliente,
                id_cliente_domicilio=idd,
            )
        )
    return sucursales, marcas_map


def marcas_plantilla_vcm(draft: EcomPedidoMasivoDraft) -> Set[int]:
    """Marcas permitidas por el territorio de las sucursales del borrador."""
    _sucursales, marcas_map = _territorio(draft)
    marcas: Set[int] = set()
    for ms in marcas_map.values():
        marcas.update(ms)
    return marcas


def listar_articulos_plantilla_vcm(
    draft: EcomPedidoMasivoDraft, *, marca_id: Optional[int] = None
) -> List[Dict[str, Any]]:
    """Artículos vendibles/ecommerce de las marcas VCM, opcionalmente una marca."""
    marcas = marcas_plantilla_vcm(draft)
    if marca_id is not None:
        marcas.intersection_update({marca_id})
    marcas_l = sorted(m for m in marcas if m is not None)
    if not marcas_l:
        return []
    ph = ",".join(["%s"] * len(marcas_l))
    sql = f"""
        SELECT
            articulo.IDArt,
            COALESCE(articulo.id_manual, '') AS id_manual,
            COALESCE(articulo.NombreArticulo, '') AS nombre,
            COALESCE(marca.NombreMarca, '') AS nombre_marca
        FROM articulo
        LEFT JOIN marca ON marca.CodMarca = articulo.CodigoMarca
        WHERE articulo.Discontinuo = 'No'
          AND articulo.ecommerce = 'Si'
          AND {SQL_TIPOS_ARTICULO_VENDIBLES_PEDIDO}
          AND articulo.CodigoMarca IN ({ph})
        ORDER BY articulo.NombreArticulo, articulo.IDArt
        LIMIT %s
    """
    out: List[Dict[str, Any]] = []
    seen_id: Set[int] = set()
    try:
        pool = get_mysql_pool()
        with pool.get_connection(draft.base_empresa.strip()) as conn:
            cursor = conn.cursor()
            try:
                cursor.execute(sql, [*marcas_l, MAX_ARTICULOS_PLANTILLA])
                for row in cursor.fetchall():
                    aid = to_int_or_none(row[0])
                    if aid is None or aid in seen_id:
                        continue
                    codigo = str_or_default(row[1], "") or str(aid)
                    seen_id.add(aid)
                    out.append(
                        {
                            "id_articulo": aid,
                            "id_manual": codigo,
                            "nombre": str_or_default(row[2], ""),
                            "nombre_marca": str_or_default(row[3], ""),
                        }
                    )
            finally:
                cursor.close()
    except Exception as e:
        logger.warning("listar_articulos_plantilla_vcm: %s", e)
        return []
    return out


def _etiqueta_suc(s: Dict[str, Any]) -> str:
    return str_or_default(s.get("etiqueta") or s.get("nombre") or s.get("calle"), "")


def _rotulo_columna_suc(s: Dict[str, Any]) -> str:
    """Rótulo corto de columna: nro + calle (legible con ajuste de texto)."""
    nro = str_or_default(s.get("nro"), "").strip()
    calle = str_or_default(s.get("calle"), "").strip()
    if not calle:
        calle = _etiqueta_suc(s)
    if len(calle) > 42:
        calle = calle[:40].rstrip() + "…"
    if nro and nro != "-":
        return f"{nro}\n{calle}"
    return calle


def _miniatura_foto_local(foto_url: str, site_url: str) -> Optional[bytes]:
    """Miniatura de una foto estática propia; nunca solicita URLs externas."""
    parsed = urlsplit(foto_url)
    site = urlsplit(site_url)
    if parsed.scheme or parsed.netloc:
        if parsed.scheme not in ("http", "https") or not site.netloc or parsed.netloc != site.netloc:
            return None
    static_prefix = urlsplit(str(settings.STATIC_URL)).path.rstrip("/") + "/"
    path = unquote(parsed.path)
    if not path.startswith(static_prefix):
        return None
    relative = path[len(static_prefix):]
    root = (Path(settings.BASE_DIR) / "ecom" / "static" / "ecom" / "img" / "bestsox_productos").resolve()
    source = (Path(settings.BASE_DIR) / "ecom" / "static" / relative).resolve()
    if not source.is_relative_to(root) or source.suffix.lower() not in (".png", ".jpg", ".jpeg", ".webp"):
        return None
    try:
        if source.stat().st_size > 8 * 1024 * 1024:
            return None
        with PILImage.open(source) as original:
            preview = ImageOps.exif_transpose(original)
            preview.thumbnail((88, 58))
            canvas = PILImage.new("RGB", preview.size, "white")
            if preview.mode == "RGBA":
                canvas.paste(preview, mask=preview.getchannel("A"))
            else:
                canvas.paste(preview.convert("RGB"))
            output = io.BytesIO()
            canvas.save(output, format="JPEG", quality=72, optimize=True)
            return output.getvalue()
    except (OSError, ValueError, PILImage.DecompressionBombError):
        return None


def generar_plantilla_excel(
    draft: EcomPedidoMasivoDraft,
    *,
    articulos: Optional[Sequence[Dict[str, Any]]] = None,
    marca_id: Optional[int] = None,
    site_url: str = "",
) -> bytes:
    """Plantilla VCM: artículo, marca, foto, precio y cantidades por sucursal."""
    sucursales, _marcas = _territorio(draft)
    if articulos is None:
        articulos = listar_articulos_plantilla_vcm(draft, marca_id=marca_id)
        fotos = fotos_urls_articulos(
            draft.base_empresa,
            [art.get("id_articulo") for art in articulos],
            max_ids=MAX_ARTICULOS_PLANTILLA,
            site_url=site_url,
        )
    else:
        fotos = {}
    nombre_cli = _nombre_cliente(draft.base_empresa, draft.id_cliente)
    id_cli = to_int_or_none(draft.id_cliente) or 0
    cv = to_int_or_none(draft.cod_viajante)
    ctx_cli = leer_contexto_cliente_masivo(draft.base_empresa, draft.id_cliente)
    lista_ef = _lista_id_efectiva(draft, draft.base_empresa, ctx_cli.get("lista_id"))
    desc_cli = _clamp_pct(ctx_cli.get("descRenglon"))
    precios_stored = draft.precios_fila if isinstance(draft.precios_fila, dict) else {}

    qty_map: Dict[Tuple[int, int], Decimal] = {}
    for cel in draft.celdas.all():
        aid = to_int_or_none(cel.id_articulo)
        idd = to_int_or_none(cel.id_cliente_domicilio)
        if aid is None or idd is None:
            continue
        qty_map[(aid, idd)] = cel.cantidad_packs

    wb = Workbook()

    ws_i = wb.active
    ws_i.title = HOJA_INSTRUCCIONES
    instrucciones = [
        "Plantilla de pedido masivo Synap — completá cantidades (packs) y, si corresponde, el precio.",
        "Columna D = precio unitario neto de la fila. E = marca. F = enlace a la foto. G+ = packs por sucursal.",
        "",
        f"Cliente: {id_cli} — {nombre_cli or '—'}",
        f"Vendedor: {cv if cv is not None else '—'}",
        f"Borrador: #{draft.pk}",
        "",
        "Al importar se reemplaza todo el borrador. Usá la plantilla de este mismo pedido.",
        "Hay una fila por color/SKU. No borres la columna oculta (identifica el artículo).",
        "La columna Foto muestra una miniatura de imágenes propias y conserva el enlace para abrirlas. Completá solo precio y cantidades.",
    ]
    for i, texto in enumerate(instrucciones, start=1):
        ws_i.cell(i, 1, texto)
    ws_i.column_dimensions["A"].width = 110
    ws_i.sheet_state = "hidden"

    ws_s = wb.create_sheet(HOJA_SUCURSALES)
    ws_s.append(["id_cliente_domicilio", "nro", "calle", "etiqueta"])
    for col in range(1, 5):
        c = ws_s.cell(1, col)
        c.fill = _FILL_HDR
        c.font = _FONT_HDR
    for s in sucursales:
        ws_s.append(
            [
                int(s["id_cliente_domicilio"]),
                str_or_default(s.get("nro"), ""),
                str_or_default(s.get("calle"), ""),
                _etiqueta_suc(s),
            ]
        )
    for col, w in enumerate((22, 14, 55, 55), start=1):
        ws_s.column_dimensions[get_column_letter(col)].width = w
    ws_s.sheet_state = "hidden"

    ws_m = wb.create_sheet(HOJA_META)
    ids_suc = [
        int(s["id_cliente_domicilio"])
        for s in sucursales
        if to_int_or_none(s.get("id_cliente_domicilio")) is not None
    ]
    ws_m.append(["id_cliente", id_cli])
    ws_m.append(["nombre_cliente", nombre_cli])
    ws_m.append(["cod_viajante", cv if cv is not None else ""])
    ws_m.append(["draft_id", draft.pk or 0])
    ws_m.append(["plantilla_version", PLANTILLA_VERSION])
    ws_m.append(["sucursal_ids", *ids_suc])
    ws_m.append(["col_primera_sucursal", COL_PRIMERA_SUCURSAL_V6])
    ws_m.sheet_state = "veryHidden"

    ws = wb.create_sheet(HOJA_PEDIDO, 0)
    miniaturas: Dict[str, Optional[bytes]] = {}
    n_suc = len(sucursales)
    ws.cell(1, 1, "Código")
    ws.cell(1, 2, "Artículo")
    ws.cell(1, 3, MARKER_IDART)
    ws.cell(1, COL_PRECIO, "Precio")
    ws.cell(1, COL_MARCA, "Marca")
    ws.cell(1, COL_FOTO, "Foto")
    for idx, s in enumerate(sucursales):
        col = COL_PRIMERA_SUCURSAL_V6 + idx
        ws.cell(1, col, _rotulo_columna_suc(s))
    for col in range(1, COL_PRIMERA_SUCURSAL_V6 + max(n_suc, 1)):
        c1 = ws.cell(1, col)
        c1.fill = _FILL_HDR
        c1.font = _FONT_HDR_SUC if col >= COL_PRIMERA_SUCURSAL_V6 else _FONT_HDR
        c1.alignment = Alignment(wrap_text=True, horizontal="center", vertical="center")

    for ridx, art in enumerate(articulos):
        fila = 2 + ridx
        aid = int(art["id_articulo"])
        codigo = str_or_default(art.get("id_manual"), "") or str(aid)
        ca = ws.cell(fila, 1, codigo)
        ca.fill = _FILL_LOCK
        ca.font = _FONT_ART
        ca.alignment = Alignment(vertical="center")
        cn = ws.cell(fila, 2, str_or_default(art.get("nombre"), ""))
        cn.fill = _FILL_LOCK
        foto_url = str_or_default(art.get("foto_url"), "") or fotos.get(aid, "")
        if foto_url.startswith(("https://", "http://")):
            cn.hyperlink = foto_url
            cn.font = Font(size=10, color="0876B9", underline="single")
        else:
            cn.font = _FONT_ART
        cn.alignment = Alignment(wrap_text=True, vertical="center")
        cid = ws.cell(fila, 3, aid)
        cid.fill = _FILL_LOCK
        cid.number_format = "0"
        raw_p = precios_stored.get(str(aid))
        if raw_p is not None:
            precio = to_decimal_or_none(raw_p)
        else:
            precio = _precio_real_articulo(
                draft.base_empresa,
                aid,
                lista_id=lista_ef,
                id_cliente=draft.id_cliente,
                descuento_cliente=desc_cli,
            )
        cp = ws.cell(fila, COL_PRECIO, float(precio) if precio is not None else None)
        cp.fill = _FILL_QTY
        cp.alignment = Alignment(horizontal="right", vertical="center")
        cp.number_format = "0.00"
        cm = ws.cell(fila, COL_MARCA, str_or_default(art.get("nombre_marca") or art.get("marca"), ""))
        cm.fill = _FILL_LOCK
        cm.font = _FONT_ART
        cm.alignment = Alignment(vertical="center")
        cf = ws.cell(fila, COL_FOTO, "Ver foto" if foto_url.startswith(("https://", "http://")) else None)
        cf.fill = _FILL_LOCK
        if cf.value:
            cf.hyperlink = foto_url
            cf.font = Font(size=10, color="0876B9", underline="single")
            if foto_url not in miniaturas:
                miniaturas[foto_url] = _miniatura_foto_local(foto_url, site_url)
            miniatura = miniaturas[foto_url]
            if miniatura:
                imagen = ExcelImage(io.BytesIO(miniatura))
                imagen.anchor = OneCellAnchor(
                    _from=AnchorMarker(
                        col=COL_FOTO - 1,
                        row=fila - 1,
                        colOff=pixels_to_EMU(4),
                        rowOff=pixels_to_EMU(23),
                    ),
                    ext=XDRPositiveSize2D(
                        cx=pixels_to_EMU(imagen.width),
                        cy=pixels_to_EMU(imagen.height),
                    ),
                )
                ws.add_image(imagen)
        ws.row_dimensions[fila].height = 74 if cf.value and miniaturas.get(foto_url) else 20
        for idx, s in enumerate(sucursales):
            col = COL_PRIMERA_SUCURSAL_V6 + idx
            idd = to_int_or_none(s.get("id_cliente_domicilio"))
            qty = qty_map.get((aid, idd)) if idd is not None else None
            cell = ws.cell(fila, col, qty if qty is not None else None)
            cell.fill = _FILL_QTY
            cell.alignment = Alignment(horizontal="center", vertical="center")
            cell.number_format = "0"

    n_arts = len(articulos)
    last_row = 1 + max(n_arts, 1)
    last_col = COL_FOTO + max(n_suc, 1)
    if n_arts == 0:
        ws.cell(2, COL_PRECIO).fill = _FILL_QTY
        for idx in range(n_suc):
            cell = ws.cell(2, COL_PRIMERA_SUCURSAL_V6 + idx)
            cell.fill = _FILL_QTY

    ws.row_dimensions[1].height = 56
    ws.column_dimensions["A"].width = 14
    ws.column_dimensions["B"].width = 52
    ws.column_dimensions["C"].hidden = True
    ws.column_dimensions["C"].width = 10
    ws.column_dimensions["D"].width = 12
    ws.column_dimensions["E"].width = 20
    ws.column_dimensions["F"].width = 15
    for idx in range(n_suc):
        ws.column_dimensions[get_column_letter(COL_PRIMERA_SUCURSAL_V6 + idx)].width = 16
    ws.freeze_panes = "G2"
    ws.sheet_view.showGridLines = True
    ws.sheet_view.zoomScale = 100
    if n_suc:
        ws.auto_filter.ref = f"A1:{get_column_letter(last_col)}{last_row}"
        dv = DataValidation(
            type="decimal",
            operator="greaterThanOrEqual",
            formula1="0",
            allow_blank=True,
            showErrorMessage=True,
            errorTitle="Cantidad",
            error="Solo números mayores o iguales a 0 (packs).",
        )
        dv.add(
            f"{get_column_letter(COL_PRIMERA_SUCURSAL_V6)}2:"
            f"{get_column_letter(last_col)}{max(last_row, 2)}"
        )
        ws.add_data_validation(dv)
        dv_p = DataValidation(
            type="decimal",
            operator="greaterThanOrEqual",
            formula1="0",
            allow_blank=True,
            showErrorMessage=True,
            errorTitle="Precio",
            error="El precio no puede ser negativo.",
        )
        dv_p.add(f"D2:D{max(last_row, 2)}")
        ws.add_data_validation(dv_p)

    bio = io.BytesIO()
    wb.save(bio)
    return bio.getvalue()


def _leer_workbook_import(raw: bytes) -> Tuple[List[Tuple[Any, ...]], Dict[str, Any]]:
    if len(raw) > MAX_BYTES:
        raise ValueError("El archivo supera el tamaño máximo (8 MB).")
    try:
        wb = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
    except Exception as e:
        raise ValueError(f"No se pudo leer el Excel: {e}") from e
    try:
        meta: Dict[str, Any] = {}
        if HOJA_META in wb.sheetnames:
            ws_m = wb[HOJA_META]
            for row in ws_m.iter_rows(min_row=1, values_only=True):
                if not row:
                    continue
                k = _celda_str(row[0]).strip().lower()
                if not k:
                    continue
                if k == "sucursal_ids":
                    meta[k] = [
                        i
                        for i in (to_int_or_none(x) for x in row[1:])
                        if i is not None
                    ]
                else:
                    meta[k] = row[1] if len(row) > 1 else None
        if HOJA_PEDIDO not in wb.sheetnames:
            raise ValueError(
                "El Excel no tiene la hoja Pedido. Descargá de nuevo la plantilla."
            )
        ws = wb[HOJA_PEDIDO]
        rows = [tuple(row) for row in ws.iter_rows(values_only=True)]
        return rows, meta
    finally:
        wb.close()


def _extraer_nro_sucursal_header(raw: Any) -> Optional[str]:
    """Número de sucursal (NroCalle) desde el encabezado de columna de la plantilla."""
    s = _celda_str(raw).strip()
    if not s:
        return None
    primera = s.split("\n", 1)[0].strip()
    if primera.isdigit():
        return primera
    m = re.match(r"^(\d+)", primera)
    if m:
        return m.group(1)
    m = re.match(r"^suc\s+(\d+)", primera, re.I)
    return m.group(1) if m else None


def _rotulo_sucursal_id(
    idd: int, by_id: Dict[int, Dict[str, Any]]
) -> str:
    s = by_id.get(idd)
    if not s:
        return f"id {idd}"
    nro = str_or_default(s.get("nro"), "").strip()
    if nro and nro != "-":
        return f"SUC {nro}"
    return _etiqueta_suc(s)


def _texto_match_sucursal(val: Any) -> str:
    return " ".join(str_or_default(val, "").replace("…", "").strip().lower().split())


def _calle_desde_encabezado_columna(etiqueta: str) -> str:
    lineas = _celda_str(etiqueta).split("\n")
    if len(lineas) < 2:
        return _texto_match_sucursal(etiqueta)
    segunda = re.sub(r"^\d+\s*-\s*", "", lineas[1].strip())
    return _texto_match_sucursal(segunda)


def _filtrar_candidatos_por_encabezado(
    candidatos: Sequence[int],
    etiqueta: str,
    by_id: Dict[int, Dict[str, Any]],
) -> List[int]:
    """Desambigua por rótulo completo o calle del encabezado (plantilla v4)."""
    if len(candidatos) <= 1:
        return list(candidatos)
    key = _texto_match_sucursal(etiqueta)
    key_plano = _texto_match_sucursal(etiqueta.replace("\n", " "))
    calle_hdr = _calle_desde_encabezado_columna(etiqueta)
    matched: List[int] = []
    for idd in candidatos:
        s = by_id.get(idd, {})
        rot = _texto_match_sucursal(_rotulo_columna_suc(s))
        calle = _texto_match_sucursal(str_or_default(s.get("calle"), ""))
        etiq = _texto_match_sucursal(_etiqueta_suc(s))
        if key == rot or key_plano == rot or key_plano in rot or rot in key_plano:
            matched.append(idd)
            continue
        if calle_hdr and (
            calle_hdr in calle
            or calle in calle_hdr
            or calle_hdr in etiq
            or calle_hdr in rot
        ):
            matched.append(idd)
    return matched


def _mensaje_sucursal_ambigua_nro(
    letra: str,
    nro_hdr: str,
    candidatos: Sequence[int],
    by_id: Dict[int, Dict[str, Any]],
    etiqueta: str,
) -> str:
    hdr_corto = _celda_str(etiqueta).replace("\n", " — ").strip()
    if len(hdr_corto) > 88:
        hdr_corto = hdr_corto[:86].rstrip() + "…"
    detalle = "; ".join(
        f"{_rotulo_sucursal_id(idd, by_id)} ({_etiqueta_suc(by_id.get(idd, {}))})"
        for idd in candidatos[:5]
    )
    if len(candidatos) > 5:
        detalle = f"{detalle}; y {len(candidatos) - 5} más"
    return (
        f"Columna {letra} («{hdr_corto}»): el número «{nro_hdr}» coincide con más de un "
        f"domicilio del cliente ({detalle}). No es una columna repetida en el Excel."
    )


def _resolver_candidatos_nro(
    candidatos: Sequence[int],
    etiqueta: str,
    by_id: Dict[int, Dict[str, Any]],
) -> List[int]:
    cand = list(candidatos)
    if len(cand) > 1:
        cand = _filtrar_candidatos_por_encabezado(cand, etiqueta, by_id)
    return cand


def _formato_packs_total(qty: Decimal) -> str:
    if qty == qty.to_integral_value():
        return str(int(qty))
    return format(qty.normalize(), "f")


def _avisos_cantidades_sin_sucursal(
    data_rows: Sequence[Sequence[Any]],
    cols: Sequence[Tuple[int, Optional[int], str]],
    headers_nom: Sequence[Any],
    *,
    col_primera: int,
) -> List[Dict[str, Any]]:
    """Cantidades en columnas sin sucursal válida: no se importan; se informa por columna."""
    avisos: List[Dict[str, Any]] = []
    cols_con_suc = {col for col, idd, _ in cols if idd is not None}
    cols_sin_suc = {col for col, idd, _ in cols if idd is None}
    etiqueta_por_col = {col: etiqueta for col, _idd, etiqueta in cols}
    max_col = max(
        len(headers_nom),
        max((len(row) for row in data_rows), default=0),
    )
    for col in range(col_primera, max_col + 1):
        if col in cols_con_suc:
            continue
        idx = col - 1
        letra = get_column_letter(col)
        header = _celda_str(headers_nom[idx] if idx < len(headers_nom) else "")
        total_qty = Decimal("0")
        filas_qty = 0
        for row in data_rows:
            if idx >= len(row):
                continue
            qty, _ = _qty_celda(row[idx])
            if qty is None:
                continue
            total_qty += qty
            filas_qty += 1
        if filas_qty == 0:
            continue
        packs_txt = _formato_packs_total(total_qty)
        filas_txt = "fila" if filas_qty == 1 else "filas"
        if not header:
            avisos.append(
                _aviso(
                    (
                        f"Columna {letra}: hay cantidades en {filas_qty} {filas_txt} "
                        f"(total {packs_txt} packs) pero no tiene encabezado de sucursal. "
                        "Esas cantidades no se importaron."
                    ),
                    code="columna_sin_encabezado",
                    columna=letra,
                )
            )
            continue
        if col in cols_sin_suc:
            hdr = header.replace("\n", " — ").strip()
            if len(hdr) > 72:
                hdr = hdr[:70].rstrip() + "…"
            avisos.append(
                _aviso(
                    (
                        f"Columna {letra} («{hdr}»): hay cantidades en {filas_qty} {filas_txt} "
                        f"(total {packs_txt} packs) pero la sucursal no pudo identificarse. "
                        "Esas cantidades no se importaron."
                    ),
                    code="columna_sucursal_no_importada",
                    columna=letra,
                )
            )
            continue
        hdr = etiqueta_por_col.get(col) or header
        hdr = _celda_str(hdr).replace("\n", " — ").strip()[:72]
        avisos.append(
            _aviso(
                (
                    f"Columna {letra}"
                    + (f" («{hdr}»)" if hdr else "")
                    + f": hay cantidades en {filas_qty} {filas_txt} "
                    f"(total {packs_txt} packs) sin sucursal válida. "
                    "Esas cantidades no se importaron."
                ),
                code="columna_sin_sucursal",
                columna=letra,
            )
        )
    return avisos


def _mapear_columnas_sucursal(
    headers_id: Sequence[Any],
    headers_nom: Sequence[Any],
    sucursales: Sequence[Dict[str, Any]],
    errores: List[Dict[str, Any]],
    *,
    col_primera: int = 3,
) -> List[Tuple[int, Optional[int], str]]:
    """Lista (col_1based, id_domicilio|None, etiqueta_header) desde ``col_primera``.

    La sucursal se resuelve por el encabezado visible (número/calle o id de
    domicilio en plantillas v2). El usuario puede eliminar o reordenar columnas;
    solo se rechaza sucursal desconocida, ambigua o duplicada.
    """
    by_id = {
        to_int_or_none(s.get("id_cliente_domicilio")): s
        for s in sucursales
        if to_int_or_none(s.get("id_cliente_domicilio")) is not None
    }
    by_nro: Dict[str, List[int]] = {}
    by_etiq: Dict[str, List[int]] = {}
    for s in sucursales:
        idd = to_int_or_none(s.get("id_cliente_domicilio"))
        if idd is None:
            continue
        nro = str_or_default(s.get("nro"), "").strip()
        calle = str_or_default(s.get("calle"), "").strip()
        if nro and nro != "-":
            by_nro.setdefault(nro, []).append(idd)
        keys = {
            _etiqueta_suc(s).strip().lower(),
            calle.lower(),
            nro.lower(),
            f"suc {nro}".strip().lower(),
        }
        if nro and calle:
            keys.add(f"{nro}\n{calle}".lower())
            keys.add(_rotulo_columna_suc(s).strip().lower())
        for k in keys:
            if k:
                by_etiq.setdefault(k, []).append(idd)

    n = max(len(headers_id), len(headers_nom))
    inicio = max(2, int(col_primera) - 1)
    out: List[Tuple[int, Optional[int], str]] = []
    sucursal_por_columna: Dict[int, str] = {}
    for i in range(inicio, n):
        col = i + 1
        raw_id = headers_id[i] if i < len(headers_id) else None
        raw_nom = headers_nom[i] if i < len(headers_nom) else None
        letra = get_column_letter(col)
        etiqueta = _celda_str(raw_nom) or _celda_str(raw_id)
        if not etiqueta:
            continue
        if "\n" in etiqueta:
            nro_hdr = _extraer_nro_sucursal_header(etiqueta)
            if nro_hdr:
                cand_nro = _resolver_candidatos_nro(
                    by_nro.get(nro_hdr) or [], etiqueta, by_id
                )
                if len(cand_nro) == 1:
                    out.append((col, cand_nro[0], etiqueta))
                    continue
                if len(cand_nro) > 1:
                    errores.append(
                        _err(
                            _mensaje_sucursal_ambigua_nro(
                                letra, nro_hdr, cand_nro, by_id, etiqueta
                            ),
                            code="sucursal_ambigua",
                            fila=1,
                            columna=letra,
                            sucursal=etiqueta,
                        )
                    )
                    out.append((col, None, etiqueta))
                    continue
                errores.append(
                    _err(
                        (
                            f"La sucursal «SUC {nro_hdr}» del encabezado no está en el territorio "
                            "del vendedor para este cliente."
                        ),
                        code="sucursal_fuera_territorio",
                        fila=1,
                        columna=letra,
                        sucursal=etiqueta,
                    )
                )
                out.append((col, None, etiqueta))
                continue
        idd = to_int_or_none(raw_id)
        if idd is not None and idd in by_id:
            out.append((col, idd, etiqueta or _etiqueta_suc(by_id[idd])))
            continue
        key = etiqueta.strip().lower()
        primera_linea = etiqueta.split("\n", 1)[0].strip().lower()
        candidatos = by_etiq.get(key) or by_etiq.get(primera_linea) or []
        if len(candidatos) == 1:
            out.append((col, candidatos[0], etiqueta))
            continue
        if len(candidatos) > 1:
            candidatos = _filtrar_candidatos_por_encabezado(candidatos, etiqueta, by_id)
        if len(candidatos) == 1:
            out.append((col, candidatos[0], etiqueta))
            continue
        if len(candidatos) > 1:
            hdr_corto = _celda_str(etiqueta).replace("\n", " — ").strip()[:88]
            errores.append(
                _err(
                    (
                        f"Columna {letra} («{hdr_corto}»): sucursal ambigua "
                        "(mismo nombre en más de un domicilio del cliente)."
                    ),
                    code="sucursal_ambigua",
                    fila=1,
                    columna=letra,
                    sucursal=etiqueta,
                )
            )
            out.append((col, None, etiqueta))
            continue
        nro_hdr = _extraer_nro_sucursal_header(etiqueta)
        if nro_hdr:
            cand_nro = _resolver_candidatos_nro(
                by_nro.get(nro_hdr) or [], etiqueta, by_id
            )
            if len(cand_nro) == 1:
                out.append((col, cand_nro[0], etiqueta))
                continue
            if len(cand_nro) > 1:
                errores.append(
                    _err(
                        _mensaje_sucursal_ambigua_nro(
                            letra, nro_hdr, cand_nro, by_id, etiqueta
                        ),
                        code="sucursal_ambigua",
                        fila=1,
                        columna=letra,
                        sucursal=etiqueta,
                    )
                )
                out.append((col, None, etiqueta))
                continue
            errores.append(
                _err(
                    (
                        f"La sucursal «SUC {nro_hdr}» del encabezado no está en el territorio "
                        "del vendedor para este cliente."
                    ),
                    code="sucursal_fuera_territorio",
                    fila=1,
                    columna=letra,
                    sucursal=etiqueta,
                )
            )
            out.append((col, None, etiqueta))
            continue
        if idd is not None:
            errores.append(
                _err(
                    "La sucursal no está en el territorio del vendedor para este cliente.",
                    code="sucursal_fuera_territorio",
                    fila=1,
                    columna=letra,
                    sucursal=etiqueta or str(idd),
                )
            )
            out.append((col, None, etiqueta))
            continue
        errores.append(
            _err(
                "Sucursal no reconocida en el encabezado de columna. Usá la plantilla descargada.",
                code="sucursal_desconocida",
                fila=1,
                columna=letra,
                sucursal=etiqueta,
            )
        )
        out.append((col, None, etiqueta))

    for col, idd, etiqueta in out:
        if idd is None:
            continue
        prev = sucursal_por_columna.get(idd)
        if prev:
            letra = get_column_letter(col)
            errores.append(
                _err(
                    (
                        f"Columna {letra}: la sucursal "
                        f"«{_rotulo_sucursal_id(idd, by_id)}» ya está en la columna {prev} "
                        "(columna duplicada en el archivo)."
                    ),
                    code="sucursal_duplicada",
                    fila=1,
                    columna=letra,
                    sucursal=etiqueta,
                )
            )
        else:
            sucursal_por_columna[idd] = get_column_letter(col)

    return out


def _norm_txt(val: Any) -> str:
    return " ".join(str_or_default(val, "").strip().lower().split())


def _articulo_vendible(art: Dict[str, Any]) -> bool:
    disc = str_or_default(art.get("discontinuo"), "No").strip().lower()
    ecom = str_or_default(art.get("ecommerce"), "No").strip().lower()
    return (
        disc in ("no", "")
        and ecom in ("si", "sí")
        and es_tipo_articulo_vendible_pedido(art.get("tipo_art_fab"))
    )


def _tokens_busqueda(val: str) -> Set[str]:
    raw = _norm_txt(val)
    if not raw:
        return set()
    return {t for t in re.split(r"[\s\-/]+", raw) if len(t) >= 2}


def _puntuar_candidato(codigo: str, art: Dict[str, Any], nombre_excel: str) -> int:
    """Mayor puntaje gana. IDArt solo suma 1: un SuperArt numérico no debe perder contra otro SKU."""
    codigo_n = (codigo or "").strip().lower()
    nombre_n = _norm_txt(nombre_excel)
    score = 0
    idm = str_or_default(art.get("id_manual"), "").strip().lower()
    cap = str_or_default(art.get("cod_art_prov"), "").strip().lower()
    ct = str_or_default(art.get("codigo_t"), "").strip().lower()
    aid = to_int_or_none(art.get("id_articulo"))
    if idm and idm == codigo_n:
        score += 8
    if cap and cap == codigo_n:
        score += 8
    if ct and ct == codigo_n:
        score += 8
    if aid is not None and str(aid) == (codigo or "").strip():
        score += 1
    nom = _norm_txt(art.get("nombre"))
    if nombre_n and nom and nombre_n == nom:
        score += 16
    if cap and nombre_n and (nombre_n == cap or nombre_n.startswith(cap + " ")):
        score += 12
    if idm and nombre_n and (nombre_n.startswith(idm) or f" {idm} " in f" {nombre_n} "):
        score += 10
    if nombre_n and nom:
        tok_excel = _tokens_busqueda(nombre_excel)
        tok_art = _tokens_busqueda(nom)
        if tok_excel:
            comunes = tok_excel & tok_art
            score += min(len(comunes) * 4, 24)
            solo_excel = tok_excel - tok_art
            solo_art = tok_art - tok_excel
            score -= min(len(solo_excel) * 8, 24)
            score -= min(len(solo_art) * 8, 24)
    return score


def _elegir_articulo(
    codigo: str,
    candidatos: Sequence[Dict[str, Any]],
    fila: int,
    errores: List[Dict[str, Any]],
    *,
    nombre_excel: str = "",
    candidatos_catalogo: Optional[Sequence[Dict[str, Any]]] = None,
) -> Optional[Dict[str, Any]]:
    if not candidatos:
        errores.append(
            _err(
                "Artículo no encontrado.",
                code="articulo_no_encontrado",
                fila=fila,
                columna="A",
                codigo_articulo=codigo,
                nombre_articulo=nombre_excel,
            )
        )
        return None
    vendibles = [a for a in candidatos if _articulo_vendible(a)]
    pool = vendibles or list(candidatos)
    pool_catalogo = [
        a for a in (candidatos_catalogo or []) if _articulo_vendible(a)
    ] or list(candidatos_catalogo or [])
    nombre_n = _norm_txt(nombre_excel)
    elegido: Optional[Dict[str, Any]] = None

    if nombre_n:
        busqueda_nombre = pool_catalogo if pool_catalogo else pool
        por_nombre = [
            a for a in busqueda_nombre if _norm_txt(a.get("nombre")) == nombre_n
        ]
        if por_nombre:
            if len(por_nombre) > 1:
                errores.append(
                    _err(
                        "Nombre de artículo ambiguo: coincide con más de un artículo.",
                        code="articulo_ambiguo",
                        fila=fila,
                        columna="B",
                        codigo_articulo=codigo,
                        nombre_articulo=nombre_excel,
                    )
                )
                return None
            elegido = por_nombre[0]
        elif pool_catalogo:
            errores.append(
                _err(
                    "El nombre no coincide con ningún artículo del código. "
                    "Copiá el texto exacto desde la plantilla Synap.",
                    code="articulo_nombre_no_coincide",
                    fila=fila,
                    columna="B",
                    codigo_articulo=codigo,
                    nombre_articulo=nombre_excel,
                )
            )
            return None
        elif len(pool) == 1:
            # Nombre distinto pero un solo candidato (p. ej. IDArt en plantilla v4).
            elegido = pool[0]
        else:
            errores.append(
                _err(
                    "El nombre no coincide con ningún artículo del código. "
                    "Copiá el texto exacto desde la plantilla Synap.",
                    code="articulo_nombre_no_coincide",
                    fila=fila,
                    columna="B",
                    codigo_articulo=codigo,
                    nombre_articulo=nombre_excel,
                )
            )
            return None
    elif len(pool) == 1:
        elegido = pool[0]
    else:
        ranked = sorted(
            vendibles,
            key=lambda a: _puntuar_candidato(codigo, a, nombre_excel),
            reverse=True,
        )
        if ranked:
            best = _puntuar_candidato(codigo, ranked[0], nombre_excel)
            winners = [
                a
                for a in ranked
                if _puntuar_candidato(codigo, a, nombre_excel) == best
            ]
            if len(winners) == 1 and best > 0:
                elegido = winners[0]
        if elegido is None:
            errores.append(
                _err(
                    "Código de artículo ambiguo: coincide con más de un artículo.",
                    code="articulo_ambiguo",
                    fila=fila,
                    columna="A",
                    codigo_articulo=codigo,
                    nombre_articulo=nombre_excel,
                )
            )
            return None
    if not _articulo_vendible(elegido):
        errores.append(
            _err(
                "El artículo no está activo para venta (Tercero o Terminado / ecommerce).",
                code="articulo_inactivo",
                fila=fila,
                columna="A",
                codigo_articulo=codigo,
                nombre_articulo=nombre_excel,
            )
        )
        return None
    return elegido


def importar_matriz_excel(
    draft: EcomPedidoMasivoDraft,
    archivo_bytes: bytes,
    *,
    consultar_arts=None,
    consultar_ids=None,
    aplicar_precios: bool = True,
) -> Dict[str, Any]:
    """Parsea, valida VCM y reemplaza celdas. All-or-nothing si hay errores."""
    if draft.estado not in (
        EcomPedidoMasivoDraft.ESTADO_BORRADOR,
        EcomPedidoMasivoDraft.ESTADO_CONFIRMANDO,
    ):
        return {
            "ok": False,
            "error": "El borrador no es editable.",
            "code": "draft_no_editable",
            "errores": [
                _err("El borrador no es editable.", code="draft_no_editable")
            ],
        }

    errores: List[Dict[str, Any]] = []
    try:
        rows, meta = _leer_workbook_import(archivo_bytes)
    except ValueError as e:
        return {
            "ok": False,
            "error": str(e),
            "code": "archivo_invalido",
            "errores": [_err(str(e), code="archivo_invalido")],
        }
    if len(rows) < 2:
        return {
            "ok": False,
            "error": "El Excel no tiene el formato de plantilla (faltan encabezados).",
            "code": "archivo_invalido",
            "errores": [
                _err(
                    "El Excel no tiene el formato de plantilla (faltan encabezados).",
                    code="archivo_invalido",
                )
            ],
        }

    sucursales, marcas_map = _territorio(draft)
    a1 = _celda_str(rows[0][0] if rows[0] else "").lower()
    c1 = _celda_str(rows[0][2] if rows[0] and len(rows[0]) > 2 else "").lower()
    es_plantilla_v2 = a1.replace(" ", "_") == MARKER_CODIGO
    es_v4 = c1.replace(" ", "_") == MARKER_IDART
    d1 = _celda_str(rows[0][3] if rows[0] and len(rows[0]) > 3 else "").lower()
    ver_meta = to_int_or_none(meta.get("plantilla_version")) or 0
    e1 = _celda_str(rows[0][4] if rows[0] and len(rows[0]) > 4 else "").lower()
    f1 = _celda_str(rows[0][5] if rows[0] and len(rows[0]) > 5 else "").lower()
    es_v6 = es_v4 and (ver_meta >= 6 or (e1 == "marca" and f1 == "foto"))
    es_v5 = es_v4 and (
        es_v6 or ver_meta >= 5 or d1.replace(" ", "_") in (MARKER_PRECIO, "precio_unitario")
    )
    ids_meta = meta.get("sucursal_ids") if isinstance(meta.get("sucursal_ids"), list) else []
    if es_v6:
        col_suc_default = COL_PRIMERA_SUCURSAL_V6
    elif es_v5:
        col_suc_default = COL_PRIMERA_SUCURSAL_V5
    elif es_v4:
        col_suc_default = COL_PRIMERA_SUCURSAL_V4
    else:
        col_suc_default = 3
    col_suc = to_int_or_none(meta.get("col_primera_sucursal")) or col_suc_default
    if es_plantilla_v2:
        headers_id = list(rows[0])
        headers_nom = list(rows[1]) if len(rows) > 1 else []
        data_rows = rows[2:]
        fila_base = 3
        col_suc = 3
    elif ids_meta:
        headers_id = list(rows[0])
        headers_nom = list(rows[0])
        data_rows = rows[1:]
        fila_base = 2
    else:
        headers_id = list(rows[0])
        headers_nom = list(rows[0])
        data_rows = rows[1:]
        fila_base = 2
        col_suc = col_suc_default

    id_cli_excel = to_int_or_none(meta.get("id_cliente"))
    if id_cli_excel is None and es_plantilla_v2 and rows and len(rows[0]) > 1:
        id_cli_excel = to_int_or_none(rows[0][1])
    id_cli_draft = to_int_or_none(draft.id_cliente)
    if id_cli_excel is None:
        errores.append(
            _err(
                "Falta la identificación del cliente. Descargá de nuevo la plantilla de este pedido.",
                code="plantilla_sin_cliente",
                fila=1,
            )
        )
    elif id_cli_draft is not None and id_cli_excel != id_cli_draft:
        nom = _nombre_cliente(draft.base_empresa, id_cli_draft) or str(id_cli_draft)
        errores.append(
            _err(
                (
                    f"Esta plantilla es del cliente {id_cli_excel} y el pedido abierto "
                    f"es {id_cli_draft} ({nom}). Descargá la plantilla de este cliente."
                ),
                code="cliente_no_coincide",
                fila=1,
            )
        )
    cv_excel = to_int_or_none(meta.get("cod_viajante"))
    cv_draft = to_int_or_none(draft.cod_viajante)
    if (
        cv_excel is not None
        and cv_draft is not None
        and cv_excel != cv_draft
    ):
        errores.append(
            _err(
                "Esta plantilla es de otro vendedor. Descargá la plantilla de este pedido.",
                code="vendedor_no_coincide",
                fila=1,
            )
        )

    cols = _mapear_columnas_sucursal(
        headers_id,
        headers_nom,
        sucursales,
        errores,
        col_primera=col_suc,
    )
    avisos_import: List[Dict[str, Any]] = _avisos_cantidades_sin_sucursal(
        data_rows,
        cols,
        headers_nom,
        col_primera=col_suc,
    )
    if not cols:
        errores.append(
            _err(
                "No hay columnas de sucursal. Descargá la plantilla del cliente.",
                code="sin_columnas_sucursal",
                fila=1,
            )
        )

    codigos_filas: List[Tuple[int, str, Any]] = []
    for offset, row in enumerate(data_rows):
        fila = fila_base + offset
        if not row:
            continue
        codigo = _celda_str(row[0] if len(row) > 0 else None)
        hay_qty = False
        for col, _idd, _et in cols:
            idx = col - 1
            if idx < len(row):
                qty, qerr = _qty_celda(row[idx])
                if qty is not None or qerr:
                    hay_qty = True
                    break
        if not codigo:
            if hay_qty:
                errores.append(
                    _err(
                        "Falta el código de artículo.",
                        code="articulo_sin_codigo",
                        fila=fila,
                        columna="A",
                    )
                )
            continue
        # Las plantillas incluyen todo el catálogo. Un artículo no pedido puede
        # haber cambiado desde la descarga y no debe bloquear los renglones cargados.
        if not hay_qty:
            continue
        codigos_filas.append((fila, codigo, row))

    lookup_fn = consultar_arts or consultar_articulos_por_codigos
    codigos_lookup: List[str] = []
    seen_codigos: Set[str] = set()
    for _f, codigo, row in codigos_filas:
        for clave in (codigo, _codigo_prefijo_desde_nombre(_celda_str(row[1]) if len(row) > 1 else "")):
            k = (clave or "").strip()
            if not k or k in seen_codigos:
                continue
            seen_codigos.add(k)
            codigos_lookup.append(k)
    catalogo = lookup_fn(draft.base_empresa, codigos_lookup)
    ids_filas = []
    if es_v4:
        for _f, _c, row in codigos_filas:
            if len(row) > 2:
                ida = to_int_or_none(row[2])
                if ida is not None:
                    ids_filas.append(ida)
    lookup_ids = consultar_ids or consultar_articulos_por_ids
    arts_por_id = lookup_ids(draft.base_empresa, ids_filas) if es_v4 else {}

    vistos_filas: Dict[int, int] = {}
    celdas_ok: List[Tuple[int, int, Decimal]] = []
    arts_ok: Dict[int, Dict[str, Any]] = {}
    precios_ok: Dict[int, Decimal] = {}
    ctx_cli_imp = leer_contexto_cliente_masivo(draft.base_empresa, draft.id_cliente)
    lista_imp = _lista_id_efectiva(draft, draft.base_empresa, ctx_cli_imp.get("lista_id"))

    for fila, codigo, row in codigos_filas:
        id_art_fila = to_int_or_none(row[2]) if es_v4 and len(row) > 2 else None
        nombre_excel = _celda_str(row[1]) if len(row) > 1 else ""
        candidatos_catalogo = _candidatos_desde_catalogo(catalogo, codigo, nombre_excel)
        candidatos = _candidatos_fila_import(
            catalogo,
            codigo,
            nombre_excel,
            id_art_fila=id_art_fila,
            arts_por_id=arts_por_id if es_v4 else None,
        )
        art = _elegir_articulo(
            codigo,
            candidatos,
            fila,
            errores,
            nombre_excel=nombre_excel,
            candidatos_catalogo=candidatos_catalogo,
        )
        if not art:
            continue
        aid = int(art["id_articulo"])
        prev = vistos_filas.get(aid)
        if prev:
            hay_qty_dup = False
            for col, _idd, _et in cols:
                idx = col - 1
                if idx < len(row):
                    qty, qerr = _qty_celda(row[idx])
                    if qty is not None or qerr:
                        hay_qty_dup = True
                        break
            if hay_qty_dup:
                errores.append(
                    _err(
                        f"Artículo repetido (ya aparece en la fila {prev}).",
                        code="articulo_duplicado",
                        fila=fila,
                        columna="A",
                        codigo_articulo=codigo,
                        nombre_articulo=nombre_excel,
                    )
                )
            continue
        vistos_filas[aid] = fila
        arts_ok[aid] = art
        marca = to_int_or_none(art.get("codigo_marca"))
        multiplo = multiplo_empaque_venta(art.get("multiplo_cantidad_vta"))
        precio_fila = None
        if es_v5 and aplicar_precios and len(row) > 3:
            raw_p = row[3]
            if raw_p is not None and str(raw_p).strip() != "":
                precio_fila = to_decimal_or_none(raw_p)
                if precio_fila is None:
                    errores.append(
                        _err(
                            "El precio no es válido.",
                            code="precio_invalido",
                            fila=fila,
                            columna="D",
                            codigo_articulo=codigo,
                        )
                    )
                elif precio_fila < 0:
                    errores.append(
                        _err(
                            "El precio no puede ser negativo.",
                            code="precio_invalido",
                            fila=fila,
                            columna="D",
                            codigo_articulo=codigo,
                        )
                    )
        qty_esta_fila = 0
        for col, idd, etiqueta in cols:
            letra = get_column_letter(col)
            idx = col - 1
            val = row[idx] if idx < len(row) else None
            qty, qerr = _qty_celda(val)
            if qerr:
                errores.append(
                    _err(
                        qerr,
                        code="cantidad_invalida",
                        fila=fila,
                        columna=letra,
                        codigo_articulo=codigo,
                        nombre_articulo=nombre_excel,
                        sucursal=etiqueta,
                    )
                )
                continue
            if qty is None:
                continue
            if idd is None:
                continue
            if not cantidad_respeta_multiplo(qty, multiplo):
                errores.append(
                    _err(
                        mensaje_multiplo_invalido(multiplo),
                        code="multiplo_empaque",
                        fila=fila,
                        columna=letra,
                        codigo_articulo=codigo,
                        nombre_articulo=nombre_excel,
                        sucursal=etiqueta,
                    )
                )
                continue
            permitidas = marcas_map.get(idd) or set()
            if marca is None or marca not in permitidas:
                errores.append(
                    _err(
                        "La marca del artículo no está asignada a esta sucursal para el vendedor.",
                        code="marca_fuera_territorio",
                        fila=fila,
                        columna=letra,
                        codigo_articulo=codigo,
                        nombre_articulo=nombre_excel,
                        sucursal=etiqueta,
                    )
                )
                continue
            celdas_ok.append((aid, idd, qty))
            qty_esta_fila += 1
        if qty_esta_fila and aplicar_precios and es_v5 and precio_fila is not None:
            if precio_fila <= 0:
                errores.append(
                    _err(
                        "El precio está en 0. Corregilo antes de importar.",
                        code="precio_cero",
                        fila=fila,
                        columna="D",
                        codigo_articulo=codigo,
                    )
                )
            else:
                precios_ok[aid] = precio_fila

    if errores:
        return {
            "ok": False,
            "error": f"La importación tiene {len(errores)} error(es). No se modificó el borrador.",
            "code": "validacion",
            "errores": errores[:MAX_ERRORES],
            "errores_total": len(errores),
        }

    if not celdas_ok:
        return {
            "ok": False,
            "error": "No hay cantidades para importar. Completá packs en la plantilla.",
            "code": "sin_cantidades",
            "errores": [
                _err(
                    "No hay cantidades para importar. Completá packs en la plantilla.",
                    code="sin_cantidades",
                )
            ],
        }

    if draft.estado == EcomPedidoMasivoDraft.ESTADO_CONFIRMANDO:
        draft.estado = EcomPedidoMasivoDraft.ESTADO_BORRADOR

    with transaction.atomic():
        EcomPedidoMasivoDraftCelda.objects.filter(draft=draft).delete()
        draft.descuentos_fila = {}
        draft.precios_fila = {}
        draft.ultimo_error = {}
        if celdas_ok:
            EcomPedidoMasivoDraftCelda.objects.bulk_create(
                [
                    EcomPedidoMasivoDraftCelda(
                        draft=draft,
                        id_articulo=aid,
                        id_cliente_domicilio=idd,
                        cantidad_packs=qty,
                    )
                    for aid, idd, qty in celdas_ok
                ],
                batch_size=500,
            )
        for aid in arts_ok:
            asegurar_descuento_fila_articulo(draft, aid, draft.base_empresa)
            if aid in precios_ok:
                stored = dict(draft.precios_fila or {})
                stored[str(aid)] = float(precios_ok[aid])
                draft.precios_fila = stored
            else:
                asegurar_precio_fila_articulo(
                    draft, aid, draft.base_empresa, lista_id=lista_imp
                )
        ctx_cli = leer_contexto_cliente_masivo(draft.base_empresa, draft.id_cliente)
        draft.descuento_pie_pct = _clamp_pct(ctx_cli.get("descPie"))
        draft.save(
            update_fields=[
                "estado",
                "descuentos_fila",
                "precios_fila",
                "descuento_pie_pct",
                "ultimo_error",
                "updated_at",
            ]
        )

    n_suc = len({idd for _a, idd, _q in celdas_ok})
    message = (
        f"Se importaron {len(celdas_ok)} cantidad(es) "
        f"en {len(arts_ok)} artículo(s) y {n_suc} sucursal(es)."
    )
    if avisos_import:
        message += (
            f" Hay {len(avisos_import)} columna(s) con cantidades que no se importaron."
        )
    return {
        "ok": True,
        "message": message,
        "celdas": len(celdas_ok),
        "articulos": len(arts_ok),
        "sucursales": n_suc,
        "errores": [],
        "avisos": avisos_import,
    }


def nombre_archivo_plantilla(draft: EcomPedidoMasivoDraft) -> str:
    cid = to_int_or_none(draft.id_cliente) or 0
    crudo = _nombre_cliente(draft.base_empresa, draft.id_cliente)
    slug = re.sub(r"[^A-Za-z0-9_-]+", "_", (crudo or "").strip())[:40].strip("_")
    if slug:
        return f"pedido_masivo_{cid}_{slug}.xlsx"
    return f"pedido_masivo_cliente_{cid}.xlsx"
