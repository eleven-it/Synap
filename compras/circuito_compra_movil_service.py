"""Presupuestos y órdenes de compra móviles sobre las tablas de administraNET.

PRE/OC no alteran stock físico. La OC solo incrementa el saldo pedido al
proveedor; el control móvil y el remito hacen la entrada efectiva.
"""

from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from MySQLdb.cursors import DictCursor

from core.mysql_pool import get_connection
from core.services.stock_presentaciones import datos_presentacion_articulo, factor_presentacion


CENT = Decimal("0.01")
MILESIMO = Decimal("0.001")


def _decimal(value, label, *, positivo=False):
    try:
        result = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError(f"{label} inválido.") from exc
    if not result.is_finite() or (positivo and result <= 0) or result < 0:
        raise ValueError(f"{label} inválido.")
    return result


def _numero(sucursal, numero):
    try:
        pv, nro = int(sucursal), int(numero)
    except (ValueError, TypeError) as exc:
        raise ValueError("Ingresá punto de venta y número de comprobante.") from exc
    if pv < 0 or pv > 9999 or nro <= 0 or nro > 99999999:
        raise ValueError("Número de comprobante fuera de rango.")
    return f"{pv:04d}-{nro:08d}", nro


def buscar_articulos(base, q):
    q = str(q or "").strip()
    if len(q) < 2:
        return []
    with get_connection(base) as conn:
        cur = conn.cursor(DictCursor)
        cur.execute("""SELECT IDArt,CodigoArticulo,id_manual,NombreArticulo,
                              NroCodBarra,NroCodBarraF,nro_cod_barra_display,
                              nro_cod_barra_bulto,PrecioCosto,Alicuota
                       FROM articulo WHERE CAST(IDArt AS CHAR)=%s
                          OR CAST(CodigoArticulo AS CHAR)=%s OR id_manual=%s
                          OR NroCodBarra=%s OR NroCodBarraF=%s
                          OR nro_cod_barra_display=%s OR nro_cod_barra_bulto=%s
                          OR NombreArticulo LIKE %s
                       ORDER BY CASE WHEN CAST(IDArt AS CHAR)=%s OR id_manual=%s
                                      OR NroCodBarra=%s OR NroCodBarraF=%s
                                      THEN 0 ELSE 1 END, NombreArticulo LIMIT 20""",
                    [q,q,q,q,q,q,q,f"%{q}%",q,q,q,q])
        return cur.fetchall()


def listar_documentos(base, tipo):
    if tipo not in ("PRE", "OC"):
        raise ValueError("Tipo de compra inválido.")
    with get_connection(base) as conn:
        cur = conn.cursor(DictCursor)
        cur.execute("""SELECT cp.CodigoMovimiento,cp.NroComprobante,cp.Fecha,
                              cp.Estado,cp.ImporteCompra,cp.Codigo,p.Nombre AS proveedor
                       FROM cuentaproveedor cp
                       LEFT JOIN proveedor p ON p.Codigo=cp.Codigo
                       WHERE cp.TipoComprobante=%s AND COALESCE(cp.Anulado,'No')='No'
                       ORDER BY cp.Fecha DESC,cp.CodigoMovimiento DESC LIMIT 100""", [tipo])
        return cur.fetchall()


def _linea(cur, dato, deposito):
    try:
        id_art = int(dato["id_art"])
    except (ValueError, TypeError, KeyError) as exc:
        raise ValueError("Seleccioná un artículo válido.") from exc
    cur.execute("""SELECT IDArt,CodigoArticulo,NombreArticulo,TipoIVA,Alicuota
                   FROM articulo WHERE IDArt=%s""", [id_art])
    art = cur.fetchone()
    if not art:
        raise ValueError(f"El artículo #{id_art} no existe.")
    cantidad = _decimal(dato.get("cantidad"), "Cantidad", positivo=True)
    costo = _decimal(dato.get("costo"), "Costo")
    presentacion = str(dato.get("presentacion") or "Unidad").strip()
    # El helper toma un cursor de tuplas, no DictCursor.
    presentacion_cur = cur.connection.cursor()
    try:
        datos = datos_presentacion_articulo(presentacion_cur, id_art)
    finally:
        presentacion_cur.close()
    factor = factor_presentacion(
        presentacion, datos["unidades_display"], datos["multiplicador_comp"],
        datos["displays_bulto"], usa_lote=datos["lote"], usa_serie=datos["serie"],
    )
    if dato.get("factor_esperado") is not None and factor != Decimal(str(dato["factor_esperado"])):
        raise ValueError("Cambió la presentación de un artículo del presupuesto. Revisá el presupuesto antes de emitir la OC.")
    base_qty = cantidad * factor
    if base_qty != base_qty.quantize(MILESIMO):
        raise ValueError("La cantidad excede tres decimales en unidades de stock.")
    neto = (cantidad * costo).quantize(CENT, rounding=ROUND_HALF_UP)
    alicuota = _decimal(art["Alicuota"] or 0, "Alícuota")
    iva = (neto * alicuota / Decimal(100)).quantize(CENT, rounding=ROUND_HALF_UP)
    return {
        "IDArt": id_art, "CodigoArticulo": art["CodigoArticulo"],
        "Descripcion": art["NombreArticulo"], "TipoIVA": art["TipoIVA"],
        "Alicuota": alicuota, "cantidad": cantidad, "base": base_qty,
        "presentacion": presentacion, "factor": factor, "costo": costo,
        "neto": neto, "iva": iva, "deposito": deposito,
        "unidades_display": datos["unidades_display"] or 1,
        "multiplicador_comp": datos["multiplicador_comp"] or 1,
    }


def _lineas_desde_presupuesto(cur, codigo_presupuesto, proveedor):
    cur.execute("""SELECT CodigoMovimiento,NroComprobante,Estado,Codigo
                   FROM cuentaproveedor WHERE CodigoMovimiento=%s
                     AND TipoComprobante='PRE' AND COALESCE(Anulado,'No')='No'
                   FOR UPDATE""", [codigo_presupuesto])
    cab = cur.fetchone()
    if not cab or int(cab["Codigo"]) != proveedor or cab["Estado"] != "Pendiente":
        raise ValueError("El presupuesto no está disponible para este proveedor.")
    cur.execute("""SELECT 1 FROM oc_presup WHERE codigo_movimiento_presup=%s
                   AND COALESCE(anulado,'No')='No' LIMIT 1""", [codigo_presupuesto])
    if cur.fetchone():
        raise ValueError("El presupuesto ya está vinculado a una OC.")
    cur.execute("""SELECT IDArt,cantidad_pendiente,Cantidad,
                          COALESCE(cantidad_dividir,multiplicador_comp,1) AS factor,
                          PrecioCostoxU,TipoIVA,Alicuota,CodDeposito,tipo_unidad
                   FROM stockp WHERE CodigoMovimiento=%s
                     AND COALESCE(Anulado,'No')='No' ORDER BY Orden,id_stock
                   FOR UPDATE""", [codigo_presupuesto])
    rows = cur.fetchall()
    if not rows:
        raise ValueError("El presupuesto no tiene artículos.")
    lineas = []
    for row in rows:
        factor = _decimal(row["factor"] or 1, "Factor", positivo=True)
        unidades = _decimal(row["cantidad_pendiente"] if row["cantidad_pendiente"] is not None
                            else Decimal(str(row["Cantidad"])) * factor,
                            "Cantidad", positivo=True)
        cantidad = unidades / factor
        if cantidad != cantidad.quantize(MILESIMO):
            raise ValueError("Un renglón del presupuesto no puede expresarse en su presentación.")
        lineas.append({"id_art": row["IDArt"], "cantidad": str(cantidad),
                       "costo": str(row["PrecioCostoxU"] or 0),
                       "presentacion": row["tipo_unidad"] or "Unidad",
                       "factor_esperado": str(factor),
                       "deposito": row["CodDeposito"]})
    return cab, lineas


def crear_documento(base, tipo, proveedor, deposito, nro_suc, nro,
                    datos_lineas, id_usuario, cod_sucursal,
                    codigo_presupuesto=None, detalle=""):
    """Guarda PRE u OC; el stock físico permanece intacto.

    El bloqueo del contador serializa numeración, vínculo presupuesto y saldo
    pedido en una sola transacción. No se confirman documentos sin renglones.
    """
    if tipo not in ("PRE", "OC"):
        raise ValueError("Tipo de compra inválido.")
    numero, numero_busq = _numero(nro_suc, nro)
    try:
        proveedor, deposito = int(proveedor), int(deposito)
    except (ValueError, TypeError) as exc:
        raise ValueError("Proveedor o depósito inválido.") from exc
    if proveedor <= 0 or deposito <= 0:
        raise ValueError("Proveedor o depósito inválido.")
    if codigo_presupuesto and tipo != "OC":
        raise ValueError("Solo una OC puede derivarse de un presupuesto.")
    with get_connection(base) as conn:
        conn.autocommit(False)
        cur = conn.cursor(DictCursor)
        try:
            cur.execute("SELECT CodigoMovimiento FROM codmov WHERE codigo=1 FOR UPDATE")
            contador_row = cur.fetchone()
            if not contador_row:
                raise ValueError("No se encontró el contador de movimientos.")
            contador = Decimal(str(contador_row["CodigoMovimiento"])) + 1
            cur.execute("""SELECT Codigo FROM proveedor WHERE Codigo=%s
                           AND COALESCE(estado,'')<>'Anulado'""", [proveedor])
            if not cur.fetchone():
                raise ValueError("Proveedor inexistente o anulado.")
            cur.execute("""SELECT CodDeposito FROM deposito WHERE CodDeposito=%s
                           AND COALESCE(anulado,'No')='No'""", [deposito])
            if not cur.fetchone():
                raise ValueError("Depósito inexistente o anulado.")
            cur.execute("""SELECT 1 FROM cuentaproveedor WHERE TipoComprobante=%s
                           AND Codigo=%s AND NroComprobante=%s
                           AND COALESCE(Anulado,'No')='No' LIMIT 1""",
                        [tipo,proveedor,numero])
            if cur.fetchone():
                raise ValueError("Ese proveedor ya tiene un comprobante con el mismo número.")
            presup = None
            if codigo_presupuesto:
                presup, datos_lineas = _lineas_desde_presupuesto(
                    cur, int(codigo_presupuesto), proveedor)
            if not isinstance(datos_lineas, list) or not datos_lineas:
                raise ValueError("Agregá al menos un artículo.")
            if len(datos_lineas) > 200:
                raise ValueError("La compra supera 200 renglones.")
            lineas = [_linea(cur, d, deposito) for d in datos_lineas]
            neto = sum((l["neto"] for l in lineas), Decimal(0))
            iva = sum((l["iva"] for l in lineas), Decimal(0))
            total = neto + iva
            if total <= 0:
                raise ValueError("El total debe ser mayor que cero.")
            cur.execute("UPDATE codmov SET CodigoMovimiento=%s WHERE codigo=1", [contador])
            cur.execute("""INSERT INTO cuentaproveedor
                           (Fecha,FechaRegistro,TipoComprobante,NroComprobante,
                            NroCompBusq,Codigo,CodBanco,CodigoMovimiento,
                            ImporteCompra,Iva1,Subtotal1,Estado,Anulado,
                            TipoFactura,IdUsuario,CodSucursal,Detalle)
                           VALUES (%s,%s,%s,%s,%s,%s,2,%s,%s,%s,%s,
                                   'Pendiente','No','Factura',%s,%s,%s)""",
                        [date.today(),date.today(),tipo,numero,numero_busq,
                         proveedor,contador,total,iva,neto,id_usuario,cod_sucursal,
                         str(detalle or "").strip()])
            for orden, line in enumerate(lineas, 1):
                cantidad_stockp = line["base"] if tipo == "OC" else line["cantidad"]
                cur.execute("""INSERT INTO stockp
                               (Fecha,CodigoArticulo,Descripcion,PrecioCostoxU,
                                PrecioCostoxR,PrecioNetoxR,Alicuota,TipoIVA,
                                Entrada,Cantidad,CodigoMovimiento,CodigoCP,Tipo,
                                Comprobante,TipoComp,NroComprobante,Anulado,
                                CodDeposito,IdUsuario,CodSucursal,IDArt,Orden,
                                remitido_facturado,multiplicador_comp,cantidad_uni,
                                cantidad_entregada,cantidad_pendiente,tipo_unidad,
                                cantidad_unidad_display,cantidad_dividir,
                                NroPresupuesto,codmov_presupuesto)
                               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,
                                       'Proveedor',%s,'Compra',%s,'No',%s,%s,%s,
                                       %s,%s,'No',%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                            [date.today(),line["CodigoArticulo"],line["Descripcion"],
                             line["costo"],line["neto"],line["neto"],
                             line["Alicuota"],line["TipoIVA"],cantidad_stockp,
                             cantidad_stockp,contador,proveedor,tipo,numero,
                             line["deposito"],id_usuario,cod_sucursal,line["IDArt"],orden,
                             line["multiplicador_comp"],line["base"],Decimal(0),
                             line["base"],line["presentacion"],line["unidades_display"],
                             line["factor"],presup["NroComprobante"] if presup else None,
                             codigo_presupuesto])
                if tipo == "OC":
                    cur.execute("""SELECT saldo_pedido_proveedor FROM stock_deposito
                                   WHERE id_articulo=%s AND id_deposito=%s FOR UPDATE""",
                                [line["IDArt"],line["deposito"]])
                    saldo = cur.fetchone()
                    if saldo:
                        cur.execute("""UPDATE stock_deposito
                                       SET saldo_pedido_proveedor=COALESCE(saldo_pedido_proveedor,0)+%s
                                       WHERE id_articulo=%s AND id_deposito=%s""",
                                    [line["base"],line["IDArt"],line["deposito"]])
                    else:
                        cur.execute("""INSERT INTO stock_deposito
                                       (id_articulo,id_deposito,saldo,saldo_pedido_proveedor)
                                       VALUES (%s,%s,0,%s)""",
                                    [line["IDArt"],line["deposito"],line["base"]])
            if presup:
                cur.execute("""INSERT INTO oc_presup
                               (codigo_movimiento_oc,codigo_movimiento_presup,anulado)
                               VALUES (%s,%s,'No')""", [contador,codigo_presupuesto])
                cur.execute("""UPDATE cuentaproveedor SET Estado='En OC'
                               WHERE CodigoMovimiento=%s AND TipoComprobante='PRE'""",
                            [codigo_presupuesto])
            conn.commit()
            return contador
        except Exception:
            conn.rollback()
            raise
        finally:
            cur.close()
