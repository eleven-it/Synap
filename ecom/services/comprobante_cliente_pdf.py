"""Copia PDF de consulta de facturas, notas de crédito y recibos de un cliente."""

from __future__ import annotations

import base64
import json
import re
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
from reportlab.graphics.barcode.qr import QrCodeWidget
from reportlab.graphics.shapes import Drawing
from reportlab.graphics import renderPDF
from reportlab.platypus import LongTable, Paragraph, SimpleDocTemplate, Spacer, TableStyle


TIPOS_PDF = frozenset(("FA", "FB", "FC", "FM", "FE", "NCA", "NCB", "NCC", "NCM", "NCE",
                      "NDA", "NDB", "NDC", "NDM", "NDE", "REC"))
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
        imputaciones = []
        cheques = []
        if tipo == "REC" and cabecera.get("CodigoMovimiento"):
            cursor.execute(
                """SELECT fecha_fac_nd, tipo_comp_fac_nd, nro_comp_fac_nd,
                          importe_fac_nd, importe_cancelado_fac_nd, importe_saldo_fac_nd,
                          estado_fac_nd
                   FROM imputacion WHERE id_cliente = %s AND codmov_nc_rec = %s
                   ORDER BY fecha_fac_nd, nro_comp_fac_nd""",
                [cliente_id, cabecera["CodigoMovimiento"]],
            )
            imputaciones = [dict(row) for row in cursor.fetchall() or []]
            cursor.execute(
                """SELECT ch.NroCheque, ch.Librador, ch.fechaEmision, ch.fechaCobro,
                          ch.Importe, ch.tipo_cheque, COALESCE(b.Nombre, '') AS banco
                   FROM chequeterc_rec AS ch
                   LEFT JOIN banco AS b ON b.CodBanco = ch.CodBanco
                   WHERE ch.CodCliente = %s AND ch.CodigoMovimientoREC = %s
                     AND COALESCE(ch.anulado, 'No') <> 'Si'
                   ORDER BY ch.fechaCobro, ch.NroCheque""",
                [cliente_id, cabecera["CodigoMovimiento"]],
            )
            cheques = [dict(row) for row in cursor.fetchall() or []]
    return {"cabecera": cabecera, "renglones": renglones,
            "imputaciones": imputaciones, "cheques": cheques}


def _money(value):
    try:
        amount = Decimal(str(value or 0))
    except (ValueError, TypeError):
        amount = Decimal("0")
    return "$ " + f"{amount:,.2f}".replace(",", "_").replace(".", ",").replace("_", ".")


def _fecha(value):
    if isinstance(value, (date, datetime)):
        return value.strftime("%d/%m/%Y")
    if isinstance(value, str) and re.match(r"^\d{4}-\d{2}-\d{2}", value):
        try:
            return datetime.fromisoformat(value[:10]).strftime("%d/%m/%Y")
        except ValueError:
            pass
    return str(value or "—")


def _p(value, style):
    return Paragraph(escape(str(value if value is not None else "—")), style)


_TIPO_ARCA = {"FA": 1, "FB": 6, "FC": 11, "FM": 51,
              "NCA": 3, "NCB": 8, "NCC": 13, "NCM": 53,
              "NDA": 2, "NDB": 7, "NDC": 12, "NDM": 52}


def _qr_fiscal(tipo: str, numero: str, cab: dict, empresa: dict, cliente: dict):
    """URL QR versión 1 de ARCA; sólo con autorización y datos completos reales."""
    if tipo not in _TIPO_ARCA or str(cab.get("fe_comp") or "").strip().lower() != "si":
        return None
    cae = re.sub(r"\D", "", str(cab.get("fe_cae") or ""))
    cuit = re.sub(r"\D", "", str(empresa.get("cuit_formateado") or ""))
    partes = re.fullmatch(r"(\d{1,5})-(\d{1,8})", numero)
    fecha_raw = cab.get("Fecha")
    if isinstance(fecha_raw, (date, datetime)):
        fecha = fecha_raw.isoformat()[:10]
    else:
        fecha = str(fecha_raw or "")[:10]
    if not (len(cae) == 14 and len(cuit) == 11 and partes and re.fullmatch(r"\d{4}-\d{2}-\d{2}", fecha)):
        return None
    importe = cab.get("ImporteVenta") or cab.get("ImporteCobro")
    try:
        importe = float(Decimal(str(importe)))
    except (ValueError, TypeError):
        return None
    moneda = str(cab.get("Moneda") or "PES").upper().strip()
    if moneda != "PES":
        return None  # No asumir cotización para comprobantes en moneda extranjera.
    regimen = str(cab.get("fe_regimen_tipo") or "CAE").strip().upper()
    if regimen not in ("CAE", "CAEA"):
        return None
    payload = {
        "ver": 1, "fecha": fecha, "cuit": int(cuit),
        "ptoVta": int(partes.group(1)), "tipoCmp": _TIPO_ARCA[tipo],
        "nroCmp": int(partes.group(2)), "importe": importe,
        "moneda": moneda, "ctz": 1,
    }
    receptor = re.sub(r"\D", "", str(cliente.get("cuit") or ""))
    if len(receptor) == 11:
        payload["tipoDocRec"] = 80
        payload["nroDocRec"] = int(receptor)
    payload["tipoCodAut"] = "A" if regimen == "CAEA" else "E"
    payload["codAut"] = int(cae)
    codificado = base64.b64encode(json.dumps(payload, separators=(",", ":"), ensure_ascii=True).encode()).decode()
    return "https://www.arca.gob.ar/fe/qr/?p=" + codificado


def generar_pdf_comprobante_cliente(tipo: str, numero: str, datos: dict, empresa: dict, cliente: dict) -> bytes:
    """Diseño de consulta basado en comprobantes administraNET, sin inventar datos fiscales."""
    cab = datos["cabecera"]
    rows = datos["renglones"]
    titulo = ("RECIBO" if tipo == "REC" else "NOTA DE CRÉDITO" if tipo.startswith("NC")
              else "NOTA DE DÉBITO" if tipo.startswith("ND") else "FACTURA")
    qr_url = _qr_fiscal(tipo, numero, cab, empresa, cliente)
    salida = BytesIO()
    doc = SimpleDocTemplate(salida, pagesize=A4, leftMargin=31, rightMargin=31,
                            topMargin=153, bottomMargin=125 if qr_url else 54,
                            title=f"{titulo} {numero}")
    ancho = A4[0] - 62
    normal = ParagraphStyle("normal", fontName="Helvetica", fontSize=8, leading=11, textColor=AZUL)
    bold = ParagraphStyle("bold", parent=normal, fontName="Helvetica-Bold")
    mini = ParagraphStyle("mini", parent=normal, fontSize=7, leading=9)
    white = ParagraphStyle("white", parent=mini, fontName="Helvetica-Bold", textColor=colors.white)
    story = [_p("DATOS DEL CLIENTE", bold), Spacer(1, 5)]
    cliente_tabla = LongTable([
        [_p("Cliente", bold), _p(f"{cliente.get('nombre') or '—'} (Cod: {cliente.get('codigo') or '—'})", normal),
         _p("CUIT", bold), _p(cliente.get("cuit") or "—", normal)],
        [_p("Domicilio", bold), _p(cliente.get("domicilio") or "—", normal),
         _p("Cond. venta", bold), _p(cab.get("CondVenta") or "—", normal)],
    ], colWidths=[ancho * .12, ancho * .45, ancho * .14, ancho * .29])
    cliente_tabla.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f1f6fa")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ]))
    story += [cliente_tabla, Spacer(1, 14)]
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
    if tipo == "REC":
        cheques = datos.get("cheques") or []
        if cheques:
            story += [_p("CHEQUES DE TERCEROS", bold), Spacer(1, 5)]
            cheque_rows = [[_p(x, white) for x in ("Nro. cheque", "Banco", "Emisión", "Cobro", "Librador", "Importe")]]
            for ch in cheques:
                cheque_rows.append([_p(ch.get("NroCheque"), mini), _p(ch.get("banco"), mini),
                                    _p(_fecha(ch.get("fechaEmision")), mini), _p(_fecha(ch.get("fechaCobro")), mini),
                                    _p(ch.get("Librador"), mini), _p(_money(ch.get("Importe")), mini)])
            cheque_tabla = LongTable(cheque_rows, colWidths=[ancho*x for x in (.14,.25,.12,.12,.2,.17)], repeatRows=1)
            cheque_tabla.setStyle(TableStyle([("BACKGROUND",(0,0),(-1,0),AZUL),
                                             ("VALIGN",(0,0),(-1,-1),"TOP"),
                                             ("TOPPADDING",(0,0),(-1,-1),4),
                                             ("BOTTOMPADDING",(0,0),(-1,-1),4)]))
            story += [cheque_tabla, Spacer(1, 14)]
        imputaciones = datos.get("imputaciones") or []
        story += [_p("IMPUTACIÓN DE COMPROBANTES", bold), Spacer(1, 5)]
        imp_rows = [[_p(x, white) for x in ("Fecha", "Comp.", "Número", "Importe", "Cancelado", "Saldo")]]
        for imp in imputaciones:
            imp_rows.append([_p(_fecha(imp.get("fecha_fac_nd")), mini),
                             _p(imp.get("tipo_comp_fac_nd"), mini), _p(imp.get("nro_comp_fac_nd"), mini),
                             _p(_money(imp.get("importe_fac_nd")), mini),
                             _p(_money(imp.get("importe_cancelado_fac_nd")), mini),
                             _p(_money(imp.get("importe_saldo_fac_nd")), mini)])
        if not imputaciones:
            imp_rows.append([_p("Recibo a favor del cliente / sin imputaciones", mini), "", "", "", "", ""])
        imp_tabla = LongTable(imp_rows, colWidths=[ancho*x for x in (.13,.09,.21,.19,.19,.19)], repeatRows=1)
        imp_tabla.setStyle(TableStyle([("BACKGROUND",(0,0),(-1,0),AZUL),
                                      ("VALIGN",(0,0),(-1,-1),"TOP"),
                                      ("TOPPADDING",(0,0),(-1,-1),4),
                                      ("BOTTOMPADDING",(0,0),(-1,-1),4)]))
        story += [imp_tabla, Spacer(1, 16)]
    else:
        if cab.get("NroFactura"):
            story += [_p(f"Comprobante asociado: {cab['NroFactura']}", normal), Spacer(1, 8)]
        resumen = [("Neto", cab.get("SubTotalDesc")), ("Exento", cab.get("Exento")),
                   ("IVA 21 %", cab.get("IVA1")), ("IVA 10,5 %", cab.get("IVA2"))]
        totales = [[_p(label, bold), _p(_money(value), normal)] for label, value in resumen if value is not None]
        if totales:
            total_tabla = LongTable(totales, colWidths=[ancho*.72, ancho*.28])
            total_tabla.setStyle(TableStyle([("LINEBELOW",(0,0),(-1,-1),.3,colors.HexColor("#cbd5e1")),
                                             ("TOPPADDING",(0,0),(-1,-1),4),
                                             ("BOTTOMPADDING",(0,0),(-1,-1),4)]))
            story += [total_tabla, Spacer(1, 8)]
    total = cab.get("ImporteCobro") if tipo == "REC" else cab.get("ImporteVenta") or cab.get("ImporteCobro")
    story.append(_p(f"TOTAL {titulo}: {_money(total)}", bold))
    if tipo != "REC" and cab.get("fe_cae") and not qr_url:
        story += [Spacer(1, 6), _p(f"{str(cab.get('fe_regimen_tipo') or 'CAE').upper()}: {cab['fe_cae']}  ·  Vencimiento: {_fecha(cab.get('fe_vto_cae'))}", normal)]
    if tipo == "REC":
        story += [Spacer(1, 18), _p("Firma cliente: _______________________     Firma responsable: _______________________", normal)]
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
        letra = tipo[-1] if tipo != "REC" else "REC"
        cod_fiscal = _TIPO_ARCA.get(tipo)
        canvas.setStrokeColor(AZUL)
        canvas.roundRect(w / 2 - 24, h - 68, 48, 48, 4, stroke=1, fill=0)
        canvas.setFont("Helvetica-Bold", 23 if tipo != "REC" else 15)
        canvas.drawCentredString(w / 2, h - 47, letra)
        canvas.setFont("Helvetica", 7)
        canvas.drawCentredString(w / 2, h - 58, f"Cod. {cod_fiscal:02d}" if cod_fiscal is not None else "REC")
        canvas.setFont("Helvetica-Bold", 15)
        canvas.drawRightString(w - 31, h - 30, titulo)
        canvas.setFont("Helvetica-Bold", 10)
        canvas.drawRightString(w - 31, h - 46, numero)
        canvas.setFont("Helvetica", 8)
        canvas.drawRightString(w - 31, h - 60, f"Fecha: {_fecha(cab.get('Fecha'))}")
        canvas.setFont("Helvetica", 7)
        canvas.drawCentredString(w / 2, h - 77, "Documento no válido como factura" if tipo == "REC"
                                 else "Comprobante electrónico" if str(cab.get("fe_comp") or "").strip().lower() == "si"
                                 else "Copia de comprobante")
        canvas.setFont("Helvetica-Bold", 10)
        canvas.drawString(31, h - 88, str(empresa.get("razon_social") or "—")[:72])
        canvas.setFont("Helvetica", 8)
        canvas.drawString(31, h - 101, ("Dom. fiscal: " + str(empresa.get("domicilio") or "—"))[:108])
        canvas.drawString(31, h - 113, f"CUIT: {empresa.get('cuit_formateado') or '—'}")
        extras = "   ".join(x for x in (
            f"Ing. Brutos: {empresa['ingresos_brutos']}" if empresa.get("ingresos_brutos") else "",
            f"Inic. act.: {_fecha(empresa['inicio_actividades'])}" if empresa.get("inicio_actividades") else "",
            f"Tel.: {empresa['telefono']}" if empresa.get("telefono") else "",
        ) if x)
        canvas.setFont("Helvetica", 7)
        canvas.drawString(31, h - 124, extras[:120])
        contacto = "   ".join(x for x in (empresa.get("email"), empresa.get("sitio_web")) if x)
        canvas.drawString(31, h - 135, contacto[:120])
        canvas.setStrokeColor(AZUL)
        canvas.line(31, h - 142, w - 31, h - 142)
        canvas.line(31, 33, w - 31, 33)
        canvas.setFont("Helvetica", 7)
        canvas.drawString(31, 21, "Copia de consulta · Synap")
        if qr_url:
            qr = QrCodeWidget(qr_url)
            x0, y0, x1, y1 = qr.getBounds()
            qr_size = 70
            drawing = Drawing(qr_size, qr_size, transform=[qr_size / (x1 - x0), 0, 0,
                                                             qr_size / (y1 - y0), 0, 0])
            drawing.add(qr)
            renderPDF.draw(drawing, canvas, 31, 45)
            canvas.setFont("Helvetica-Bold", 8)
            regimen = str(cab.get("fe_regimen_tipo") or "CAE").upper()
            canvas.drawString(112, 98, f"{regimen}: {cab.get('fe_cae') or ''}")
            canvas.setFont("Helvetica", 8)
            canvas.drawString(112, 84, f"Vto. {regimen}: {_fecha(cab.get('fe_vto_cae'))}")
            canvas.setFont("Helvetica", 7)
            canvas.drawString(112, 70, "Escaneá el QR para consultar el comprobante en ARCA")
        if analytics:
            image = ImageReader(analytics)
            iw, ih = image.getSize()
            aw = min(35, 18 * iw / ih)
            canvas.drawImage(image, (w - aw) / 2, 12, width=aw, height=aw * ih / iw, mask="auto")
        canvas.drawRightString(w - 31, 21, f"Página {doc_obj.page}")
        canvas.restoreState()

    doc.build(story, onFirstPage=pagina, onLaterPages=pagina)
    return salida.getvalue()

