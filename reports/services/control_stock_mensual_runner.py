# -*- coding: utf-8 -*-
"""Runner informe Control de Stock mensual (reports app)."""
from __future__ import annotations

import logging
from typing import Dict

from django.conf import settings

from reports.services.control_stock_mensual_calcs import (
    build_totals_planos,
    parse_filters_from_payload,
)
from reports.services.control_stock_mensual_query import reporte_control_stock_mensual
from reports.services.query_runner import QueryResult

logger = logging.getLogger(__name__)


def run_control_stock_mensual(report, payload: Dict, user) -> QueryResult:
    meta_base = {
        "slug": report.slug,
        "name": report.name,
        "category": report.category,
        "version": report.version,
    }
    filters = payload.get("filters") or {}
    base_empresa = filters.get("base_empresa") or getattr(user, "base_empresa", None)
    if not base_empresa:
        base_empresa = getattr(settings, "DEFAULT_BASE_EMPRESA", None)
    if not base_empresa:
        return QueryResult(
            meta=meta_base,
            data=[],
            totals={},
            notes=["No se pudo determinar la base de datos de la empresa."],
        )

    filtros = parse_filters_from_payload(filters)

    try:
        raw = reporte_control_stock_mensual(
            base_empresa,
            meses=filtros["meses"],
            marcas_ids=filtros["marcas_incluidos"] or None,
        )
    except Exception as exc:
        logger.warning("run_control_stock_mensual %s: %s", base_empresa, exc, exc_info=True)
        return QueryResult(
            meta=meta_base,
            data=[],
            totals={},
            notes=[f"Error al consultar Control de Stock mensual: {exc}"],
        )

    ctx = {
        **raw,
        "meses_columnas": filtros["meses_columnas"],
        "desde_ar": filtros["desde_ar"],
        "hasta_ar": filtros["hasta_ar"],
        "mes_desde": filtros["mes_desde"],
        "mes_hasta": filtros["mes_hasta"],
    }
    totals = build_totals_planos(ctx)
    data = list((ctx.get("stock_teorico") or {}).get("filas") or [])

    notes = [
        f"Período consultado: {filtros['desde_ar']} al {filtros['hasta_ar']} ({len(filtros['meses'])} meses).",
        "Todas las cantidades se expresan en docenas decimales.",
        "Stock Teórico (Neto Período) = Producido + Compras − Ventas − Consignación (sin Stock Inicial ni Costos en esta etapa).",
    ]

    return QueryResult(
        meta={
            **meta_base,
            "extra": {
                "control_stock_mensual": ctx,
                "filtros_control_stock_mensual": filtros,
            },
            "filters_applied": {
                "mes_desde": filtros["mes_desde"],
                "mes_hasta": filtros["mes_hasta"],
                "desde": filtros["desde_iso"],
                "hasta": filtros["hasta_iso"],
                "marcas_incluidos": filtros["marcas_incluidos"],
            },
        },
        data=data,
        totals=totals,
        notes=notes,
    )
