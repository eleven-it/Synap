"""Copia PDF de consulta de facturas, notas de crédito y recibos de un cliente."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from html import escape
from io import BytesIO
from pathlib import Path

from core.mysql_pool import mysql_cursor
from django.contrib.staticfiles import finders
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.utils import ImageReader
from reportlab.platypus import LongTable, Paragraph, SimpleDocTemplate, Spacer, TableStyle


TIPOS_PDF = frozenset(("FA", "FB", "FC", "FM", "FE", "NCA", "NCB", "NCC", "NCM", "NCE", "REC"))
AZUL = colors.HexColor("#08336d")


def obtener_comprobante_cliente(base: str, cliente_id: int, tipo: str, numero: str):
    """Busca por cliente, tipo y número; jamás acepta un movimiento de otro cliente."""
    if tipo not in TIPOS_PDF or not numero or len(numero) > 60:
        return None
    with mysql_cursor(base, dict_cursor=True) as cursor:
        cursor.execute(
            """SELECT cc.* FROM cuentacliente cc
               WHERE cc.Codigo = %s AND cc.TipoComprobante = %s
                 AND cc.NroComprobante = %s AND COALESCE(cc.Anulado, 'No') <> 'Si'
               ORDER BY cc.Fecha DESC, cc.CodigoMovimiento DESC LIMIT 1""",
            [cliente_id, tipo, numero],
        )
        cabecera = cursor.fetchone()
        if not cabecera:
            return None
        cabecera = dict(cabecera)
        renglones = []
        if tipo != "REC" and cabecera.get("CodigoMovimiento"):
            cursor.execute(
                "SELECT * FROM stock WHERE CodigoMovimiento = %s ORDER BY Orden",
                [cabecera["CodigoMovimiento"]],
            )
            renglones = [dict(row) for row in cursor.fetchall() or []]
    return {"cabecera": cabecera, "renglones": renglones}


def _money(value):
    try:
        amount = Decimal(str(value or 0))
    except (ValueError, TypeError):
        amount = Decimal("0")
    return "$ " + f"{amount:,.2f}".replace(",", "_").replace(".", ",").replace("_", ".")


def _fecha(value):
    if isinstance(value, (date, datetime)):
        return value.strftime("%d/%m/%Y")
    return str(value or "—")


def _p(value, style):
    return Paragraph(escape(str(value if value is not None else "—")), style)


def generar_pdf_comprobante_cliente(tipo: str, numero: str, datos: dict, empresa: dict, cliente: dict) -> bytes:
    """Diseño de consulta basado en comprobantes administraNET, sin inventar datos fiscales."""
    cab = datos["cabecera"]
    rows = datos["renglones"]
    titulo = "RECIBO" if tipo == "REC" else "NOTA DE CRÉDITO" if tipo.startswith("NC") else "FACTURA"
    salida = BytesIO()
    doc = SimpleDocTemplate(salida, pagesize=A4, leftMargin=31, rightMargin=31,
                            topMargin=118, bottomMargin=50, title=f"{titulo} {numero}")
    ancho = A4[0] - 62
    normal = ParagraphStyle("normal", fontName="Helvetica", fontSize=8, leading=11, textColor=AZUL)
    bold = ParagraphStyle("bold", parent=normal, fontName="Helvetica-Bold")
    mini = ParagraphStyle("mini", parent=normal, fontSize=7, leading=9)
    white = ParagraphStyle("white", parent=mini, fontName="Helvetica-Bold", textColor=colors.white)
    story = [
        _p("DATOS DEL CLIENTE", bold), Spacer(1, 5),
        _p(f"Cliente: {cliente.get('nombre') or '—'}  ·  Código: {cliente.get('codigo') or '—'}  ·  CUIT: {cliente.get('cuit') or '—'}", normal),
        _p(f"Domicilio: {cliente.get('domicilio') or '—'}", normal),
        _p(f"Condición de venta: {cab.get('CondVenta') or '—'}", normal),
        Spacer(1, 14),
    ]
    if tipo == "REC":
        story.extend([_p("MEDIOS DE COBRO", bold), Spacer(1, 5)])
        medios = [
            ("Efectivo", "TotalEfectivoP"), ("Dólares", "TotalEfectivoD"),
            ("Cheques", "TotalCheque"), ("Transferencias", "total_trans"),
            ("Tarjetas", "Total_Tarjeta"), ("Retenciones", "TotalRetencion"),
            ("Descuentos", "TotalDescRec"),
        ]
        medios_visibles = [(label, cab.get(key)) for label, key in medios if cab.get(key)]
        tabla_datos = [[_p("Medio", white), _p("Importe", white)]]
        tabla_datos += [[_p(label, normal), _p(_money(importe), normal)] for label, importe in medios_visibles]
        if not medios_visibles:
            tabla_datos.append([_p("Sin desglose de medios disponible", normal), ""])
        widths = [ancho * .7, ancho * .3]
    else:
        story.extend([_p("DETALLE DEL COMPROBANTE", bold), Spacer(1, 5)])
        tabla_datos = [[_p(x, white) for x in ("Código", "Descripción", "Cantidad", "Precio unitario", "Total")]]
        for r in rows:
            cantidad = r.get("Cantidad") or r.get("Salida") or r.get("Entrada") or 0
            precio = r.get("PrecioNetoxU") or r.get("PrecioVentaxU") or r.get("PrecioxU") or 0
            total = r.get("PrecioNetoxR") or r.get("PrecioVentaxR") or (Decimal(str(cantidad)) * Decimal(str(precio)))
            tabla_datos.append([
                _p(r.get("CodigoArticulo") or r.get("IDArt") or "—", mini),
                _p(r.get("Descripcion") or "—", mini),
                _p(cantidad, mini), _p(_money(precio), mini), _p(_money(total), mini),
            ])
        if not rows:
            tabla_datos.append([_p("Sin renglones de artículos registrados", mini), "", "", "", ""])
        widths = [ancho * .17, ancho * .39, ancho * .1, ancho * .16, ancho * .18]
    tabla = LongTable(tabla_datos, colWidths=widths, repeatRows=1)
    tabla.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), AZUL),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f1f6fa")]),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ]))
    story += [tabla, Spacer(1, 16)]
    for label, value in (("Neto", cab.get("SubTotalDesc")),
                         ("IVA", (Decimal(str(cab.get("IVA1") or 0)) + Decimal(str(cab.get("IVA2") or 0))))):
        if tipo != "REC" and value is not None:
            story.append(_p(f"{label}: {_money(value)}", normal))
    total = cab.get("ImporteCobro") if tipo == "REC" else cab.get("ImporteVenta") or cab.get("ImporteCobro")
    story.append(_p(f"TOTAL {titulo}: {_money(total)}", bold))
    if cab.get("Detalle"):
        story += [Spacer(1, 10), _p(f"Detalle: {cab['Detalle']}", normal)]

    logo = empresa.get("logo_path")
    if not logo or not Path(logo).is_file():
        logo = finders.find("ecom/img/best_sox_logo.jpg") if "best sox" in str(empresa.get("razon_social") or "").lower() else None
    analytics = finders.find("ecom/img/nl_analytics.png")

    def pagina(canvas, doc_obj):
        canvas.saveState()
        w, h = A4
        if logo:
            image = ImageReader(logo)
            iw, ih = image.getSize()
            canvas.drawImage(image, 31, h - 65, width=min(104, 50 * iw / ih), height=50,
                             preserveAspectRatio=True, mask="auto")
        canvas.setFillColor(AZUL)
        canvas.setFont("Helvetica-Bold", 15)
        canvas.drawRightString(w - 31, h - 30, titulo)
        canvas.setFont("Helvetica-Bold", 10)
        canvas.drawRightString(w - 31, h - 46, numero)
        canvas.setFont("Helvetica", 8)
        canvas.drawRightString(w - 31, h - 60, f"Fecha: {_fecha(cab.get('Fecha'))}")
        canvas.setFont("Helvetica-Bold", 10)
        canvas.drawString(31, h - 78, str(empresa.get("razon_social") or "—")[:72])
        canvas.setFont("Helvetica", 8)
        canvas.drawString(31, h - 91, str(empresa.get("domicilio") or "—")[:108])
        canvas.drawString(31, h - 102, f"CUIT: {empresa.get('cuit_formateado') or '—'}")
        canvas.setStrokeColor(AZUL)
        canvas.line(31, h - 108, w - 31, h - 108)
        canvas.line(31, 37, w - 31, 37)
        canvas.setFont("Helvetica", 7)
        canvas.drawString(31, 25, "Copia de consulta · Synap")
        if analytics:
            image = ImageReader(analytics)
            iw, ih = image.getSize()
            aw = min(35, 18 * iw / ih)
            canvas.drawImage(image, (w - aw) / 2, 16, width=aw, height=aw * ih / iw, mask="auto")
        canvas.drawRightString(w - 31, 25, f"Página {doc_obj.page}")
        canvas.restoreState()

    doc.build(story, onFirstPage=pagina, onLaterPages=pagina)
    return salida.getvalue()

