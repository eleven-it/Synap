# -*- coding: utf-8 -*-
"""Seed del informe Control de Stock mensual."""
from __future__ import annotations

from typing import Optional, Type

from django.db import connection
from django.utils import timezone

CONTROL_STOCK_MENSUAL_SLUG = "control-stock-mensual"


def _report_defaults():
    now = timezone.now()
    return {
        "name": "Control de Stock mensual",
        "description": (
            "Movimientos mensuales en docenas (Producido, Compras, Ventas y Consignación) "
            "filtrables por rango mes/año, más resumen Stock Teórico consolidado por artículo."
        ),
        "category": "operational",
        "config": {
            "metrics": [],
            "dimensions": ["marca", "superart", "articulo", "mes"],
            "tags": ["stock", "control-stock", "producido", "compras", "ventas", "consignacion", "listados"],
            "catalog_legacy_section": "listados",
            "filters": {
                "mes_desde": {"type": "month", "required": False, "label": "Mes/Año desde"},
                "mes_hasta": {"type": "month", "required": False, "label": "Mes/Año hasta"},
                "marcas_incluidos": {"type": "multi_select", "required": False, "label": "Marcas"},
            },
        },
        "metadata": {
            "created_by": "system",
            "seeded_at": now.isoformat(),
            "catalog_legacy_section": "listados",
        },
        "refresh_interval": "daily",
        "is_active": True,
        "is_visible": True,
    }


def seed_control_stock_mensual_report(
    ReportDefinition: Type,
    ReportWidget: Type,
) -> object:
    defaults = _report_defaults()
    try:
        report_def, _ = ReportDefinition.objects.update_or_create(
            slug=CONTROL_STOCK_MENSUAL_SLUG,
            empresa=None,
            defaults=defaults,
        )
    except Exception:
        defaults.pop("is_visible", None)
        report_def, _ = ReportDefinition.objects.update_or_create(
            slug=CONTROL_STOCK_MENSUAL_SLUG,
            empresa=None,
            defaults=defaults,
        )

    cfg = dict(report_def.config or {})
    cfg["metrics"] = []
    report_def.config = cfg
    report_def.save(update_fields=["config"])

    cursor = connection.cursor()
    try:
        cursor.execute(
            """
            UPDATE reports_reportdefinition
            SET show_in_catalog = TRUE
            WHERE slug = %s AND empresa_id IS NULL
            """,
            [CONTROL_STOCK_MENSUAL_SLUG],
        )
    except Exception:
        pass
    finally:
        cursor.close()

    ReportWidget.objects.filter(report=report_def).delete()
    ReportWidget.objects.create(
        report=report_def,
        name="Control de Stock mensual",
        widget_type="table",
        order=1,
        layout={"w": 12, "h": 10},
        configuration={"view": "control_stock_mensual"},
    )
    return report_def


def ensure_control_stock_mensual_report() -> Optional[object]:
    """Asegura que el informe exista en el catálogo global (empresa=None)."""
    from reports.models import ReportDefinition, ReportWidget

    existing = ReportDefinition.objects.filter(
        slug=CONTROL_STOCK_MENSUAL_SLUG,
        empresa=None,
    ).first()
    if existing is not None:
        return existing
    return seed_control_stock_mensual_report(ReportDefinition, ReportWidget)
