"""Lecturas móviles de órdenes de compra; no generan stock."""

from datetime import date
from decimal import Decimal

from MySQLdb.cursors import DictCursor

from core.mysql_pool import get_mysql_pool
from core.services.stock_presentaciones import datos_presentacion_articulo, factor_presentacion


def _conn(base):
    return get_mysql_pool().get_connection(base)


def asegurar_esquema(base):
    with _conn(base) as conn:
        cur = conn.cursor()
        cur.execute("""CREATE TABLE IF NOT EXISTS synap_control_entrada_compra (
            id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
            codigo_oc BIGINT NOT NULL,
            id_usuario INT NOT NULL,
            fecha_creacion DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            estado VARCHAR(20) NOT NULL DEFAULT 'En proceso',
            codigo_remito BIGINT NULL,
            fecha_confirmacion DATETIME NULL,
            id_usuario_confirma INT NULL,
            resultado VARCHAR(20) NULL,
            observaciones TEXT NULL,
            KEY ix_control_oc_estado (codigo_oc, estado)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""")
        cur.execute("""CREATE TABLE IF NOT EXISTS synap_control_entrada_lectura (
            id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
            id_control BIGINT UNSIGNED NOT NULL,
            id_stock BIGINT NOT NULL,
            codigo VARCHAR(120) NOT NULL,
            presentacion VARCHAR(20) NOT NULL,
            unidades DECIMAL(18,4) NOT NULL,
            id_usuario INT NOT NULL,
            fecha DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            cod_lote VARCHAR(100) NULL,
            vto_lote DATE NULL,
            nro_serie VARCHAR(120) NULL,
            vto_serie DATE NULL,
            anulada TINYINT(1) NOT NULL DEFAULT 0,
            id_usuario_anula INT NULL,
            fecha_anula DATETIME NULL,
            KEY ix_control_stock (id_control, id_stock, anulada)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""")
        conn.commit()


def listar_oc(base, q="", desde="", hasta="", deposito=None,
              depositos_permitidos=None):
    filtros = ["cp.TipoComprobante='OC'", "COALESCE(cp.Anulado,'No')='No'",
               "cp.Estado IN ('Pendiente','Parcial')"]
    params = []
    q = str(q or "").strip()
    if q:
        filtros.append("(cp.NroComprobante LIKE %s OR p.Nombre LIKE %s OR CAST(cp.CodigoMovimiento AS CHAR)=%s)")
        params.extend([f"%{q}%", f"%{q}%", q])
    if desde:
        try:
            date.fromisoformat(str(desde))
        except ValueError as exc:
            raise ValueError("Fecha desde inválida.") from exc
        filtros.append("cp.Fecha >= %s")
        params.append(desde)
    if hasta:
        try:
            date.fromisoformat(str(hasta))
        except ValueError as exc:
            raise ValueError("Fecha hasta inválida.") from exc
        filtros.append("cp.Fecha <= %s")
        params.append(hasta)
    if deposito:
        filtros.append("EXISTS (SELECT 1 FROM stockp sp WHERE sp.CodigoMovimiento=cp.CodigoMovimiento AND sp.CodDeposito=%s)")
        params.append(int(deposito))
    if depositos_permitidos is not None:
        ids = sorted({int(x) for x in depositos_permitidos})
        if not ids:
            return []
        filtros.append("EXISTS (SELECT 1 FROM stockp sp WHERE sp.CodigoMovimiento=cp.CodigoMovimiento AND sp.CodDeposito IN (" + ",".join(["%s"] * len(ids)) + "))")
        params.extend(ids)
    with _conn(base) as conn:
        cur = conn.cursor(DictCursor)
        cur.execute("""SELECT cp.CodigoMovimiento,cp.NroComprobante,cp.Fecha,
                              cp.Codigo,p.nombre AS proveedor,cp.Estado
                       FROM cuentaproveedor cp
                       LEFT JOIN proveedor p ON p.Codigo=cp.Codigo
                       WHERE """ + " AND ".join(filtros) + """
                       ORDER BY cp.Fecha DESC,cp.CodigoMovimiento DESC LIMIT 100""", params)
        return cur.fetchall()


def listar_controles(base, depositos_permitidos=None):
    """Historial reciente con usuario de conteo, receptor y remito aplicado."""
    filtros = []
    params = []
    if depositos_permitidos is not None:
        ids = sorted({int(x) for x in depositos_permitidos})
        if not ids:
            return []
        filtros.append("EXISTS (SELECT 1 FROM stockp s WHERE s.CodigoMovimiento=c.codigo_oc AND s.CodDeposito IN (" +
                       ",".join(["%s"] * len(ids)) + "))")
        params.extend(ids)
    with _conn(base) as conn:
        cur = conn.cursor(DictCursor)
        cur.execute("""SELECT c.id,c.codigo_oc,c.id_usuario,c.fecha_creacion,
                              c.estado,c.resultado,c.codigo_remito,
                              c.id_usuario_confirma,c.fecha_confirmacion,
                              cp.NroComprobante,p.Nombre AS proveedor
                       FROM synap_control_entrada_compra c
                       JOIN cuentaproveedor cp ON cp.CodigoMovimiento=c.codigo_oc
                       LEFT JOIN proveedor p ON p.Codigo=cp.Codigo
                       """ + ("WHERE " + " AND ".join(filtros) if filtros else "") +
                    " ORDER BY c.id DESC LIMIT 50", params)
        return cur.fetchall()


def depositos_recepcion(base, id_usuario, deposito_principal=None, *, supervisor=False):
    """El receptor común solo puede impactar su depósito asignado."""
    with _conn(base) as conn:
        cur = conn.cursor(DictCursor)
        if supervisor:
            cur.execute("""SELECT CodDeposito,NombreDeposito FROM deposito
                           WHERE COALESCE(anulado,'No')='No' ORDER BY NombreDeposito""")
            return cur.fetchall()
        cur.execute("""SELECT DISTINCT d.CodDeposito,d.NombreDeposito
                       FROM deposito d JOIN deposito_usr du
                         ON du.id_deposito=d.CodDeposito
                       WHERE du.id_usuario=%s AND COALESCE(d.anulado,'No')='No'
                       ORDER BY d.NombreDeposito""", [id_usuario])
        rows = cur.fetchall()
        if rows:
            return rows
        if deposito_principal:
            cur.execute("""SELECT CodDeposito,NombreDeposito FROM deposito
                           WHERE CodDeposito=%s AND COALESCE(anulado,'No')='No'""",
                        [deposito_principal])
            return cur.fetchall()
        return []


def verificar_acceso_control(base, id_control, depositos_permitidos):
    ids = sorted({int(x) for x in depositos_permitidos})
    if not ids:
        raise ValueError("No tenés acceso a depósitos de recepción.")
    with _conn(base) as conn:
        cur = conn.cursor()
        cur.execute("""SELECT DISTINCT s.CodDeposito FROM synap_control_entrada_compra c
                       JOIN stockp s ON s.CodigoMovimiento=c.codigo_oc
                       WHERE c.id=%s AND COALESCE(s.Anulado,'No')='No'""", [id_control])
        depositos_oc = {int(row[0]) for row in cur.fetchall()}
        if not depositos_oc or not depositos_oc.issubset(ids):
            raise ValueError("El control no pertenece a tus depósitos asignados.")
        if len(depositos_oc) != 1:
            raise ValueError("La OC abarca varios depósitos; debe emitirse un remito por depósito.")


def iniciar(base, codigo_oc, id_usuario, depositos_permitidos=None):
    asegurar_esquema(base)
    with _conn(base) as conn:
        conn.autocommit(False)
        cur = conn.cursor(DictCursor)
        try:
            cur.execute("""SELECT CodigoMovimiento FROM cuentaproveedor
                           WHERE CodigoMovimiento=%s AND TipoComprobante='OC'
                             AND COALESCE(Anulado,'No')='No'
                             AND Estado IN ('Pendiente','Parcial') FOR UPDATE""", [codigo_oc])
            if not cur.fetchone():
                raise ValueError("La orden no está pendiente o parcial.")
            cur.execute("""SELECT DISTINCT CodDeposito FROM stockp
                           WHERE CodigoMovimiento=%s AND COALESCE(Anulado,'No')='No'
                             AND COALESCE(cantidad_pendiente,Cantidad)>0""", [codigo_oc])
            depositos_oc = {int(row["CodDeposito"]) for row in cur.fetchall()}
            if not depositos_oc:
                raise ValueError("La OC no tiene cantidades pendientes.")
            if len(depositos_oc) != 1:
                raise ValueError("La OC abarca varios depósitos; debe emitirse un remito por depósito.")
            if depositos_permitidos is not None and not depositos_oc.issubset(
                    {int(x) for x in depositos_permitidos}):
                raise ValueError("La OC no pertenece a tus depósitos asignados.")
            cur.execute("""SELECT id FROM synap_control_entrada_compra
                           WHERE codigo_oc=%s AND estado='En proceso' FOR UPDATE""", [codigo_oc])
            row = cur.fetchone()
            if row:
                result = int(row["id"])
            else:
                cur.execute("""INSERT INTO synap_control_entrada_compra(codigo_oc,id_usuario)
                               VALUES (%s,%s)""", [codigo_oc, id_usuario])
                result = int(cur.lastrowid)
            conn.commit()
            return result
        except Exception:
            conn.rollback()
            raise


def detalle(base, id_control):
    with _conn(base) as conn:
        cur = conn.cursor(DictCursor)
        cur.execute("""SELECT c.*, cp.NroComprobante,cp.Estado AS estado_oc,
                              (SELECT MIN(CodDeposito) FROM stockp
                               WHERE CodigoMovimiento=c.codigo_oc) AS deposito_oc,
                              p.nombre AS proveedor
                       FROM synap_control_entrada_compra c
                       JOIN cuentaproveedor cp ON cp.CodigoMovimiento=c.codigo_oc
                       LEFT JOIN proveedor p ON p.Codigo=cp.Codigo
                       WHERE c.id=%s""", [id_control])
        control = cur.fetchone()
        if not control:
            raise ValueError("Control inexistente.")
        cur.execute("""SELECT s.id_stock,s.IDArt,a.id_manual,a.NombreArticulo,
                              a.lote,a.serie,
                              a.NroCodBarra,a.NroCodBarraF,
                              a.nro_cod_barra_display,a.nro_cod_barra_bulto,
                              COALESCE(s.cantidad_pendiente,s.Cantidad) AS pendiente,
                              COALESCE(SUM(CASE WHEN l.anulada=0 THEN l.unidades ELSE 0 END),0) AS leido
                       FROM stockp s JOIN articulo a ON a.IDArt=s.IDArt
                       LEFT JOIN synap_control_entrada_lectura l
                         ON l.id_control=%s AND l.id_stock=s.id_stock
                       WHERE s.CodigoMovimiento=%s
                         AND COALESCE(s.Anulado,'No')='No'
                         AND UPPER(TRIM(COALESCE(s.remitido_facturado,'No'))) <> 'SI'
                         AND COALESCE(s.cantidad_pendiente,s.Cantidad)>0
                       GROUP BY s.id_stock,s.IDArt,a.id_manual,a.NombreArticulo,
                                a.lote,a.serie,
                                a.NroCodBarra,a.NroCodBarraF,
                                a.nro_cod_barra_display,a.nro_cod_barra_bulto,
                                s.cantidad_pendiente,s.Cantidad
                       ORDER BY s.id_stock""", [id_control, control["codigo_oc"]])
        lines = cur.fetchall()
        for line in lines:
            line["faltante"] = Decimal(str(line["pendiente"])) - Decimal(str(line["leido"]))
        cur.execute("""SELECT l.id,l.id_stock,l.codigo,l.presentacion,l.unidades,l.fecha,
                              l.id_usuario,l.cod_lote,l.nro_serie
                       FROM synap_control_entrada_lectura l
                       WHERE l.id_control=%s AND l.anulada=0 ORDER BY l.id DESC LIMIT 30""",
                    [id_control])
        return control, lines, cur.fetchall()


def registrar(base, id_control, codigo, id_usuario, cantidad="1",
             cod_lote="", vto_lote="", nro_serie="", vto_serie=""):
    codigo = str(codigo or "").strip()
    if not codigo or len(codigo) > 120:
        raise ValueError("Ingresá un código válido.")
    asegurar_esquema(base)
    with _conn(base) as conn:
        conn.autocommit(False)
        cur = conn.cursor(DictCursor)
        try:
            cur.execute("""SELECT * FROM synap_control_entrada_compra
                           WHERE id=%s AND estado='En proceso' FOR UPDATE""", [id_control])
            control = cur.fetchone()
            if not control:
                raise ValueError("El control no está abierto.")
            cur.execute("""SELECT s.id_stock,s.IDArt,
                                  COALESCE(s.cantidad_pendiente,s.Cantidad) AS pendiente,
                                  a.id_manual,a.NroCodBarra,a.NroCodBarraF,
                                  a.nro_cod_barra_display,a.nro_cod_barra_bulto,
                                  a.lote,a.serie
                           FROM stockp s JOIN articulo a ON a.IDArt=s.IDArt
                           WHERE s.CodigoMovimiento=%s
                             AND COALESCE(s.Anulado,'No')='No'
                             AND UPPER(TRIM(COALESCE(s.remitido_facturado,'No'))) <> 'SI'
                             AND COALESCE(s.cantidad_pendiente,s.Cantidad)>0
                           FOR UPDATE""", [control["codigo_oc"]])
            matches = []
            for row in cur.fetchall():
                codes = [str(row[k] or "").strip() for k in
                         ("IDArt", "id_manual", "NroCodBarra", "NroCodBarraF",
                          "nro_cod_barra_display", "nro_cod_barra_bulto")]
                if any(v and v.casefold() == codigo.casefold() for v in codes):
                    matches.append(row)
            if not matches:
                raise ValueError("El código no pertenece a los renglones pendientes de esta OC.")
            selected = None
            for row in matches:
                cur.execute("""SELECT COALESCE(SUM(unidades),0) AS total
                               FROM synap_control_entrada_lectura
                               WHERE id_control=%s AND id_stock=%s AND anulada=0""",
                            [id_control, row["id_stock"]])
                read = Decimal(str(cur.fetchone()["total"]))
                if read < Decimal(str(row["pendiente"])):
                    selected = (row, read)
                    break
            if not selected:
                raise ValueError("Todos los renglones de este código están completos.")
            row, read = selected
            try:
                cantidad_num = Decimal(str(cantidad))
            except Exception as exc:
                raise ValueError("Cantidad inválida.") from exc
            if not cantidad_num.is_finite() or cantidad_num <= 0:
                raise ValueError("La cantidad debe ser mayor que cero.")
            presentacion_cursor = conn.cursor()
            datos = datos_presentacion_articulo(presentacion_cursor, int(row["IDArt"]))
            if codigo.casefold() == str(row["nro_cod_barra_bulto"] or "").strip().casefold() and row["nro_cod_barra_bulto"]:
                presentacion = "Bulto"
            elif codigo.casefold() == str(row["nro_cod_barra_display"] or "").strip().casefold() and row["nro_cod_barra_display"]:
                presentacion = "Display"
            else:
                presentacion = "Unidad"
            factor = factor_presentacion(
                presentacion, datos["unidades_display"], datos["multiplicador_comp"],
                datos["displays_bulto"], usa_lote=datos["lote"], usa_serie=datos["serie"],
            )
            unidades = factor * cantidad_num
            if unidades != unidades.quantize(Decimal("0.001")):
                raise ValueError("La cantidad debe equivaler a milésimas de unidad como máximo.")
            usa_lote = str(row["lote"] or "No").strip().upper() == "SI"
            usa_serie = str(row["serie"] or "No").strip().upper() == "SI"
            cod_lote = str(cod_lote or "").strip()
            nro_serie = str(nro_serie or "").strip()
            if usa_lote:
                if not cod_lote or len(cod_lote) > 100 or not vto_lote:
                    raise ValueError("Este artículo requiere lote y fecha de vencimiento.")
                try:
                    date.fromisoformat(str(vto_lote))
                except ValueError as exc:
                    raise ValueError("Vencimiento del lote inválido.") from exc
            elif cod_lote or vto_lote:
                raise ValueError("Este artículo no usa lote.")
            if usa_serie:
                if unidades != 1 or not nro_serie or len(nro_serie) > 120:
                    raise ValueError("Este artículo requiere una serie por unidad.")
                if vto_serie:
                    try:
                        date.fromisoformat(str(vto_serie))
                    except ValueError as exc:
                        raise ValueError("Vencimiento de la serie inválido.") from exc
                cur.execute("""SELECT id FROM synap_control_entrada_lectura
                               WHERE id_control=%s AND id_stock=%s AND nro_serie=%s
                                 AND anulada=0 LIMIT 1""",
                            [id_control,row["id_stock"],nro_serie])
                if cur.fetchone():
                    raise ValueError("La serie ya fue leída en este control.")
            elif nro_serie or vto_serie:
                raise ValueError("Este artículo no usa serie.")
            if read + unidades > Decimal(str(row["pendiente"])):
                raise ValueError("La lectura supera el faltante de la OC.")
            cur.execute("""INSERT INTO synap_control_entrada_lectura
                           (id_control,id_stock,codigo,presentacion,unidades,id_usuario,
                            cod_lote,vto_lote,nro_serie,vto_serie)
                           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                        [id_control,row["id_stock"],codigo,presentacion,unidades,id_usuario,
                         cod_lote or None,vto_lote or None,nro_serie or None,vto_serie or None])
            result = {"id": int(cur.lastrowid), "articulo": row["IDArt"],
                      "presentacion": presentacion, "unidades": str(unidades),
                      "leido": str(read + unidades)}
            conn.commit()
            return result
        except Exception:
            conn.rollback()
            raise


def deshacer(base, id_control, id_lectura, id_usuario):
    with _conn(base) as conn:
        conn.autocommit(False)
        cur = conn.cursor()
        try:
            cur.execute("""SELECT id FROM synap_control_entrada_compra
                           WHERE id=%s AND estado='En proceso' FOR UPDATE""", [id_control])
            if not cur.fetchone():
                raise ValueError("El control no está abierto.")
            cur.execute("""UPDATE synap_control_entrada_lectura
                           SET anulada=1,id_usuario_anula=%s,fecha_anula=NOW()
                           WHERE id=%s AND id_control=%s AND anulada=0""",
                        [id_usuario,id_lectura,id_control])
            if cur.rowcount != 1:
                raise ValueError("Lectura inexistente o ya anulada.")
            conn.commit()
        except Exception:
            conn.rollback()
            raise


def confirmar(base, id_control, id_usuario, cod_sucursal, nro_suc, nro,
              id_deposito, observaciones=""):
    """Genera el remito y el movimiento desde las lecturas, en una transacción.

    El servicio de remitos bloquea de nuevo el control y la OC: este armado no
    decide las cantidades definitivas; solo prepara el comprobante.
    """
    from datetime import date
    from core.services.administranet_compras import guardar_remito_compra

    with _conn(base) as conn:
        cur = conn.cursor(DictCursor)
        cur.execute("""SELECT c.estado,c.codigo_oc,cp.Codigo AS proveedor,
                              cp.NroComprobante AS nro_oc
                       FROM synap_control_entrada_compra c
                       JOIN cuentaproveedor cp ON cp.CodigoMovimiento=c.codigo_oc
                       WHERE c.id=%s AND cp.TipoComprobante='OC'
                         AND COALESCE(cp.Anulado,'No')='No'""", [id_control])
        control = cur.fetchone()
        if not control or control["estado"] != "En proceso":
            raise ValueError("El control ya fue confirmado o no existe.")
        cur.execute("""SELECT s.id_stock,s.IDArt,s.CodigoArticulo,s.Descripcion,
                              s.CodDeposito,
                              s.PrecioCostoxU,s.TipoIVA,s.Alicuota,
                              a.lote,a.serie,
                              COALESCE(s.cantidad_dividir,s.multiplicador_comp,1) AS factor,
                              l.cod_lote,l.vto_lote,l.nro_serie,l.vto_serie,
                              SUM(l.unidades) AS cantidad_base
                       FROM synap_control_entrada_lectura l
                       JOIN stockp s ON s.id_stock=l.id_stock
                         AND s.CodigoMovimiento=%s
                       JOIN articulo a ON a.IDArt=s.IDArt
                       WHERE l.id_control=%s AND l.anulada=0
                       GROUP BY s.id_stock,s.IDArt,s.CodigoArticulo,s.Descripcion,
                                s.CodDeposito,
                                s.PrecioCostoxU,s.TipoIVA,s.Alicuota,
                                a.lote,a.serie,
                                s.cantidad_dividir,s.multiplicador_comp,
                                l.cod_lote,l.vto_lote,l.nro_serie,l.vto_serie""",
                    [control["codigo_oc"], id_control])
        rows = cur.fetchall()
    if not rows:
        raise ValueError("No hay cantidades leídas para recibir.")
    renglones = []
    total = Decimal(0)
    for row in rows:
        if int(row["CodDeposito"]) != int(id_deposito):
            raise ValueError("El depósito de recepción debe coincidir con el de la OC.")
        factor = Decimal(str(row["factor"] or 1))
        if factor <= 0:
            raise ValueError("Factor de presentación inválido en la OC.")
        cantidad_base = Decimal(str(row["cantidad_base"]))
        precio_base = Decimal(str(row["PrecioCostoxU"] or 0)) / factor
        total += cantidad_base * precio_base
        renglones.append({
            "id_stock": int(row["id_stock"]), "IDArt": row["IDArt"],
            "CodigoArticulo": row["CodigoArticulo"], "Descripcion": row["Descripcion"],
            "Cantidad": cantidad_base, "cantidad_base": cantidad_base,
            "multiplicador_comp": Decimal(1), "PrecioCostoxU": precio_base,
            "PrecioCostoxR": precio_base * cantidad_base,
            "TipoIVA": row["TipoIVA"], "Alicuota": row["Alicuota"],
            "CodDeposito": id_deposito, "nro_oc": control["nro_oc"],
            "codmov_oc": control["codigo_oc"],
            "cod_lote": row["cod_lote"], "vto_lote": row["vto_lote"],
            "nro_serie": row["nro_serie"], "vto_serie": row["vto_serie"],
            "usa_lote": str(row["lote"] or "No").strip().upper() == "SI",
            "usa_serie": str(row["serie"] or "No").strip().upper() == "SI",
        })
    cabecera = {
        "nro": nro, "nro_suc": nro_suc,
        "fecha": date.today(), "fecha_registro": date.today(),
        "detalle": f"Control de entrada #{id_control} - OC {control['nro_oc']}",
        "observaciones_control": str(observaciones or "").strip(),
        "codigo_proveedor": control["proveedor"],
        "importe_total": total, "subtotal1": total,
    }
    cod_mov, error = guardar_remito_compra(
        base, id_usuario, cod_sucursal, cabecera, renglones,
        id_deposito, id_control=id_control,
    )
    if error:
        raise ValueError(error)
    return cod_mov
