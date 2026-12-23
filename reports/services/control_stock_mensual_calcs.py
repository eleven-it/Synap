# -*- coding: utf-8 -*-
"""Cálculos puros (sin BD) para el informe Control de Stock mensual."""
from __future__ import annotations

import calendar
import re
from collections import defaultdict
from datetime import date
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from mpr.services_fabricados_superart import (
    etiqueta_mes,
    mes_actual_yyyy_mm,
    meses_en_rango,
    superart_desde_articulo,
)

CONTROL_STOCK_MENSUAL_SLUG = "control-stock-mensual"

DEPOSITO_TERMINADO = 6
MARCAS_COMPRAS_UNIVERSO = ("LB", "PUS", "PUW", "RW")
AJUSTE_DETALLES_EXCLUIDOS = ("conteo. No fue", "cutover", "Correccion error")

VENTAS_FACTURA_TIPOS = ("FA", "FB", "FC", "FE", "FM")
VENTAS_NC_TIPOS = ("NCA", "NCB", "NCC", "NCE", "NCM")
VENTAS_ALL_COMPROBANTES = VENTAS_FACTURA_TIPOS + VENTAS_NC_TIPOS
VENTAS_STOCK_TIPOS = ("Venta", "Venta TPV", "Devol - Cliente", "ND Anul NC")

FACTORES_UNIMED_VENTAS = {
    "P1": 1,
    "P2": 2,
    "P3": 3,
    "P6": 6,
}

_RE_YM = re.compile(r"^(\d{4})-(\d{2})$")
_RE_COMPRAS_UNIDADES = re.compile(r"(\d+)\s*[Uu]\b")
_RE_VENTAS_UNIDADES_FINAL = re.compile(r"(\d+)\s*(?:U|P|Par|Pares)\s*$", re.IGNORECASE)

MAX_MESES_RANGO = 36


def _parse_ym(raw: Any) -> Optional[Tuple[int, int]]:
    if raw is None:
        return None
    s = str(raw).strip()
    if len(s) >= 7 and _RE_YM.match(s[:7]):
        m = _RE_YM.match(s[:7])
        assert m is not None
        year, month = int(m.group(1)), int(m.group(2))
        if 2000 <= year <= 2100 and 1 <= month <= 12:
            return year, month
    return None


def rango_fechas_desde_meses(meses: Sequence[str]) -> Tuple[date, date, date]:
    """
    Devuelve (desde_inclusive, hasta_inclusive, hasta_exclusivo) para una lista
    ordenada de meses YYYY-MM.
    """
    if not meses:
        hoy = date.today()
        y, m = hoy.year, hoy.month
        last_day = calendar.monthrange(y, m)[1]
        desde = date(y, m, 1)
        hasta_inc = date(y, m, last_day)
        hasta_exc = date(y + 1, 1, 1) if m == 12 else date(y, m + 1, 1)
        return desde, hasta_inc, hasta_exc

    first = _parse_ym(meses[0])
    last = _parse_ym(meses[-1])
    assert first is not None and last is not None
    y0, m0 = first
    y1, m1 = last
    desde = date(y0, m0, 1)
    hasta_inc = date(y1, m1, calendar.monthrange(y1, m1)[1])
    hasta_exc = date(y1 + 1, 1, 1) if m1 == 12 else date(y1, m1 + 1, 1)
    return desde, hasta_inc, hasta_exc


def formato_fecha_ar(d: date) -> str:
    """Formato argentino dd/mm/aaaa."""
    return d.strftime("%d/%m/%Y")


def _parse_int_list(raw: Any) -> List[int]:
    if raw is None:
        return []
    if isinstance(raw, (int, float)):
        return [int(raw)]
    if isinstance(raw, str):
        items = [x.strip() for x in raw.split(",") if x.strip()]
    elif isinstance(raw, (list, tuple, set)):
        items = list(raw)
    else:
        items = []
    out: List[int] = []
    seen = set()
    for item in items:
        try:
            val = int(str(item).strip())
        except (ValueError, TypeError):
            continue
        if val not in seen:
            seen.add(val)
            out.append(val)
    return out


def parse_filters_from_payload(
    filters: Optional[Dict[str, Any]],
    *,
    hoy: Optional[date] = None,
) -> Dict[str, Any]:
    """
    Parsea mes_desde / mes_hasta (con fallback a fecha_inicio / fecha_fin)
    y marcas_incluidos opcionales.
    """
    f = filters or {}
    ref = hoy or date.today()

    ym_desde = _parse_ym(f.get("mes_desde")) or _parse_ym(f.get("fecha_inicio"))
    ym_hasta = _parse_ym(f.get("mes_hasta")) or _parse_ym(f.get("fecha_fin"))

    if ym_desde is None and ym_hasta is None:
        ym_desde = (ref.year, 1)
        ym_hasta = (ref.year, ref.month)
    elif ym_desde is None:
        ym_desde = ym_hasta
    elif ym_hasta is None:
        ym_hasta = ym_desde

    assert ym_desde is not None and ym_hasta is not None
    if ym_desde > ym_hasta:
        ym_desde, ym_hasta = ym_hasta, ym_desde

    desde_d = date(ym_desde[0], ym_desde[1], 1)
    hasta_d = date(ym_hasta[0], ym_hasta[1], calendar.monthrange(ym_hasta[0], ym_hasta[1])[1])
    meses = meses_en_rango(desde_d, hasta_d)
    if len(meses) > MAX_MESES_RANGO:
        meses = meses[-MAX_MESES_RANGO:]

    desde_inc, hasta_inc, hasta_exc = rango_fechas_desde_meses(meses)
    marcas_incluidos = _parse_int_list(f.get("marcas_incluidos"))

    return {
        "mes_desde": meses[0],
        "mes_hasta": meses[-1],
        "meses": meses,
        "meses_columnas": [{"ym": ym, "label": etiqueta_mes(ym)} for ym in meses],
        "desde_iso": desde_inc.isoformat(),
        "hasta_iso": hasta_inc.isoformat(),
        "hasta_excl_iso": hasta_exc.isoformat(),
        "desde_ar": formato_fecha_ar(desde_inc),
        "hasta_ar": formato_fecha_ar(hasta_inc),
        "marcas_incluidos": marcas_incluidos,
        "mes_actual": mes_actual_yyyy_mm(ref),
    }


def factor_unidades_compras(nombre_articulo: Optional[str]) -> int:
    """
    Extrae el multiplicador de unidades por pack en Compras (regla validada 125/125):
    regex (\d+)\s*[Uu]\b sobre NombreArticulo; 1 si no matchea.
    """
    m = _RE_COMPRAS_UNIDADES.search(nombre_articulo or "")
    if not m:
        return 1
    val = int(m.group(1))
    return val if val > 0 else 1


def incluir_movimiento_compras(
    tipo_comp: Optional[str],
    cod_deposito: Any,
    detalle: Optional[str],
    nombre_marca: Optional[str],
) -> bool:
    """Regla validada 125/125 para ingresos de Compras en depósito 6."""
    try:
        dep = int(cod_deposito)
    except (TypeError, ValueError):
        return False
    if dep != DEPOSITO_TERMINADO:
        return False
    marca = (nombre_marca or "").strip().upper()
    if marca not in MARCAS_COMPRAS_UNIVERSO:
        return False
    tc = (tipo_comp or "").strip()
    if tc == "Ajuste":
        det = (detalle or "").strip()
        return not any(excl in det for excl in AJUSTE_DETALLES_EXCLUIDOS)
    return tc in ("Remito Entrada", "Mov. Interno Entrada")


def factor_unidades_ventas(
    nombre_articulo: Optional[str],
    nombre_unimed: Optional[str],
) -> int:
    """
    Factor de prendas por unidad facturada en Ventas (regla validada Synap):
    P1/P2/P3/P6 por unidad de medida; fallback regex (\d+)\s*(U|P|Par|Pares)$ en nombre.
    """
    um = (nombre_unimed or "").strip().upper()
    if um in FACTORES_UNIMED_VENTAS:
        return FACTORES_UNIMED_VENTAS[um]
    m = _RE_VENTAS_UNIDADES_FINAL.search((nombre_articulo or "").strip())
    if m:
        val = int(m.group(1))
        if val > 0:
            return val
    return 1


def signo_comprobante_ventas(tipo_comprobante: Optional[str]) -> int:
    tc = (tipo_comprobante or "").strip().upper()
    if tc in VENTAS_FACTURA_TIPOS:
        return 1
    if tc in VENTAS_NC_TIPOS:
        return -1
    return 0


def _round_doc(val: float) -> float:
    return round(float(val), 4)


def construir_tabla_mensual(
    movimientos: Iterable[Dict[str, Any]],
    meses: Sequence[str],
) -> Dict[str, Any]:
    """
    Agrupa movimientos ya convertidos a docenas por artículo y mes.
    Cada elemento de movimientos debe tener:
      id_articulo, id_manual, marca, articulo, ym, docenas
    Devuelve:
      {
        "filas": [
          {
            "id_articulo": int,
            "codigo_art": str,
            "marca": str,
            "superart": str,
            "articulo": str,
            "por_mes": {ym: float},
            "total_doc": float,
          },
          ...
        ],
        "totales_mes": {ym: float},
        "total_doc": float,
        "cantidad_articulos": int,
      }
    """
    por_art: Dict[int, Dict[str, float]] = defaultdict(lambda: defaultdict(float))
    meta_art: Dict[int, Dict[str, str]] = {}
    meses_set = set(meses)

    for mov in movimientos:
        ym = str(mov.get("ym") or "").strip()
        if ym not in meses_set:
            continue
        doc = float(mov.get("docenas") or 0.0)
        if abs(doc) < 1e-12:
            continue
        aid = int(mov["id_articulo"])
        por_art[aid][ym] += doc
        if aid not in meta_art:
            id_manual = str(mov.get("id_manual") or "").strip()
            articulo = str(mov.get("articulo") or "").strip()
            marca = str(mov.get("marca") or "").strip() or "(sin marca)"
            sa_res = superart_desde_articulo(id_manual, articulo)
            superart = str(sa_res[0] if isinstance(sa_res, tuple) else sa_res or '').strip()
            meta_art[aid] = {
                "codigo_art": id_manual or str(aid),
                "marca": marca,
                "superart": superart,
                "articulo": articulo,
            }

    totales_mes_raw: Dict[str, float] = {ym: 0.0 for ym in meses}
    filas: List[Dict[str, Any]] = []

    for aid, mes_map in por_art.items():
        total_raw = sum(mes_map.get(ym, 0.0) for ym in meses)
        if abs(total_raw) < 1e-9 and all(abs(mes_map.get(ym, 0.0)) < 1e-9 for ym in meses):
            continue
        info = meta_art[aid]
        por_mes_out: Dict[str, float] = {}
        for ym in meses:
            v = mes_map.get(ym, 0.0)
            totales_mes_raw[ym] += v
            por_mes_out[ym] = _round_doc(v)
        filas.append(
            {
                "id_articulo": aid,
                "codigo_art": info["codigo_art"],
                "marca": info["marca"],
                "superart": info["superart"],
                "articulo": info["articulo"],
                "por_mes": por_mes_out,
                "total_doc": _round_doc(total_raw),
            }
        )

    filas.sort(key=lambda r: (r["marca"].upper(), r["superart"].upper(), r["articulo"].upper(), r["id_articulo"]))
    totales_mes = {ym: _round_doc(totales_mes_raw[ym]) for ym in meses}
    total_doc = _round_doc(sum(totales_mes_raw.values()))
    return {
        "filas": filas,
        "totales_mes": totales_mes,
        "total_doc": total_doc,
        "cantidad_articulos": len(filas),
    }


def construir_stock_teorico(
    producido: Dict[str, Any],
    compras: Dict[str, Any],
    ventas: Dict[str, Any],
    consignacion: Dict[str, Any],
) -> Dict[str, Any]:
    """
    Consolida los 4 movimientos por artículo:
      Neto Período = Producido + Compras - Ventas - Consignacion (en docenas).
    """
    consolidado: Dict[int, Dict[str, Any]] = {}

    def _accumulate(tabla: Dict[str, Any], key: str) -> None:
        for row in tabla.get("filas") or []:
            aid = int(row["id_articulo"])
            entry = consolidado.get(aid)
            if entry is None:
                entry = {
                    "id_articulo": aid,
                    "codigo_art": row.get("codigo_art") or str(aid),
                    "marca": row.get("marca") or "(sin marca)",
                    "superart": row.get("superart") or "",
                    "articulo": row.get("articulo") or "",
                    "producido": 0.0,
                    "compras": 0.0,
                    "ventas": 0.0,
                    "consignacion": 0.0,
                }
                consolidado[aid] = entry
            entry[key] += float(row.get("total_doc") or 0.0)

    _accumulate(producido, "producido")
    _accumulate(compras, "compras")
    _accumulate(ventas, "ventas")
    _accumulate(consignacion, "consignacion")

    filas: List[Dict[str, Any]] = []
    tot_prod = 0.0
    tot_comp = 0.0
    tot_vent = 0.0
    tot_cons = 0.0
    tot_neto = 0.0

    for entry in consolidado.values():
        p = entry["producido"]
        c = entry["compras"]
        v = entry["ventas"]
        g = entry["consignacion"]
        neto = p + c - v - g
        tot_prod += p
        tot_comp += c
        tot_vent += v
        tot_cons += g
        tot_neto += neto
        filas.append(
            {
                "id_articulo": entry["id_articulo"],
                "codigo_art": entry["codigo_art"],
                "marca": entry["marca"],
                "superart": entry["superart"],
                "articulo": entry["articulo"],
                "producido": _round_doc(p),
                "compras": _round_doc(c),
                "ventas": _round_doc(v),
                "consignacion": _round_doc(g),
                "neto_periodo": _round_doc(neto),
            }
        )

    filas.sort(key=lambda r: (r["marca"].upper(), r["articulo"].upper(), r["codigo_art"].upper()))
    return {
        "filas": filas,
        "totales": {
            "producido": _round_doc(tot_prod),
            "compras": _round_doc(tot_comp),
            "ventas": _round_doc(tot_vent),
            "consignacion": _round_doc(tot_cons),
            "neto_periodo": _round_doc(tot_neto),
        },
        "cantidad_articulos": len(filas),
    }


def build_totals_planos(ctx: Dict[str, Any]) -> Dict[str, Any]:
    st_tot = (ctx.get("stock_teorico") or {}).get("totales") or {}
    return {
        "total_producido_doc": float(st_tot.get("producido") or 0.0),
        "total_compras_doc": float(st_tot.get("compras") or 0.0),
        "total_ventas_doc": float(st_tot.get("ventas") or 0.0),
        "total_consignacion_doc": float(st_tot.get("consignacion") or 0.0),
        "total_neto_periodo_doc": float(st_tot.get("neto_periodo") or 0.0),
        "cantidad_articulos": int((ctx.get("stock_teorico") or {}).get("cantidad_articulos") or 0),
        "articulos_producido": int((ctx.get("producido") or {}).get("cantidad_articulos") or 0),
        "articulos_compras": int((ctx.get("compras") or {}).get("cantidad_articulos") or 0),
        "articulos_ventas": int((ctx.get("ventas") or {}).get("cantidad_articulos") or 0),
        "articulos_consignacion": int((ctx.get("consignacion") or {}).get("cantidad_articulos") or 0),
    }
