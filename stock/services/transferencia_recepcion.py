"""Transferencias diferidas: la recepción y el MSTOCK se confirman juntos en MySQL."""

import json
import logging
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional, Tuple

from MySQLdb.cursors import DictCursor

from core.mysql_pool import get_mysql_pool, mysql_cursor
from core.services import administranet_stock as stock
from core.services.stock_presentaciones import (
    PresentacionInvalida, datos_presentacion_articulo, factor_presentacion,
)

logger = logging.getLogger(__name__)

TABLA = "synap_transferencia_pendiente"


def asegurar_esquema(base_empresa: str) -> None:
    """Tabla propia, idempotente y separada de los movimientos legacy."""
    with get_mysql_pool().get_connection(base_empresa) as conn:
        cursor = conn.cursor()
        cursor.execute(
            """CREATE TABLE IF NOT EXISTS synap_transferencia_pendiente (
                 id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
                 estado VARCHAR(24) NOT NULL DEFAULT 'Pendiente',
                 fecha_creacion DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                 fecha_recepcion DATETIME NULL,
                 id_usuario_envio INT NOT NULL,
                 id_puesto_envio INT NULL,
                 usuario_envio VARCHAR(120) NOT NULL,
                 id_usuario_recepcion INT NULL,
                 usuario_recepcion VARCHAR(120) NULL,
                 deposito_origen INT NOT NULL,
                 deposito_destino INT NOT NULL,
                 codigo_pedi BIGINT NULL,
                 cabecera_json LONGTEXT NOT NULL,
                 renglones_json LONGTEXT NOT NULL,
                 recepcion_json LONGTEXT NULL,
                 observaciones TEXT NULL,
                 codigo_movimiento BIGINT NULL,
                 nro_comprobante VARCHAR(40) NULL,
                 INDEX ix_synap_transferencia_destino (estado, deposito_destino, fecha_creacion),
                 INDEX ix_synap_transferencia_pedi (codigo_pedi, estado),
                 INDEX ix_synap_transferencia_envio (id_usuario_envio, fecha_creacion)
               ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4"""
        )
        conn.commit()


def _numero(valor: Any, *, permite_cero: bool = False) -> Decimal:
    try:
        numero = Decimal(str(valor))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError("Cantidad inválida.") from exc
    if not numero.is_finite() or numero < 0 or (not permite_cero and numero == 0):
        raise ValueError("La cantidad debe ser mayor a cero." if not permite_cero else
                         "La cantidad no puede ser negativa.")
    if numero.as_tuple().exponent < -6:
        raise ValueError("La cantidad admite hasta seis decimales.")
    return numero


def _puede_recibir(base_empresa: str, id_puesto: Optional[int], destino: int) -> bool:
    """El permiso Synap se complementa con el depósito asignado al puesto."""
    return destino in _depositos_recepcion_permitidos(base_empresa, id_puesto)


def _depositos_recepcion_permitidos(base_empresa: str, id_puesto: Optional[int]) -> set[int]:
    if not id_puesto:
        return set()
    permisos = stock._get_permisos_puesto(base_empresa, id_puesto)
    if (permisos.get("cambia_deposito") or "").strip() == "Si":
        return {int(d["CodDeposito"]) for d in stock.get_depositos(base_empresa, id_puesto)}
    asignado = permisos.get("deposito_usr") or permisos.get("CodDeposito")
    try:
        return {int(asignado)}
    except (TypeError, ValueError):
        return set()


def crear_pendiente(base_empresa: str, id_usuario: int, id_puesto: Optional[int],
                   usuario: str, cabecera: Dict[str, Any],
                   renglones: List[Dict[str, Any]]) -> Tuple[bool, Dict[str, Any]]:
    """Congela cantidades y presentación sin tocar stock, codmov ni PEDI."""
    try:
        if int(cabecera.get("motivo_movimiento") or 0) != 6:
            raise ValueError("Solo se puede diferir una transferencia.")
        origen = int(cabecera.get("deposito_origen") or 0)
        destino = int(cabecera.get("deposito_destino") or 0)
        if not origen or not destino or origen == destino:
            raise ValueError("Seleccione depósitos de origen y destino diferentes.")
        if not isinstance(renglones, list) or not 1 <= len(renglones) <= 200:
            raise ValueError("Agregue entre 1 y 200 artículos.")
        # El remitente necesita acceso al origen; el receptor acreditará el destino.
        cabecera_origen = dict(cabecera)
        cabecera_origen.pop("deposito_destino", None)
        error = stock._validar_permisos_alta(base_empresa, id_puesto, cabecera_origen)
        if error:
            raise ValueError(error)
        permitidos = {int(d["CodDeposito"]) for d in stock.get_depositos(base_empresa, id_puesto)}
        if origen not in permitidos:
            raise ValueError("No tiene acceso al depósito origen.")
        with mysql_cursor(base_empresa, dict_cursor=True) as cursor:
            cursor.execute(
                "SELECT CodDeposito FROM deposito WHERE CodDeposito=%s "
                "AND COALESCE(anulado,'No')='No'", [destino],
            )
            if not cursor.fetchone():
                raise ValueError("El depósito destino no existe o está anulado.")

        cabecera_guardada = {clave: cabecera.get(clave) for clave in (
            "fecha", "deposito_origen", "deposito_destino", "detalle", "id_ref_movstock",
            "id_proyecto", "id_cliente", "id_vendedor", "id_pv", "nro_pedi",
            "CodSucursal", "id_sucursal", "cod_sucursal",
        ) if cabecera.get(clave) is not None}
        cabecera_guardada["motivo_movimiento"] = 6
        cabecera_guardada["deposito_origen"] = origen
        cabecera_guardada["deposito_destino"] = destino
        codigo_pedi = int(cabecera.get("nro_pedi") or 0) or None
        lineas = []
        with mysql_cursor(base_empresa) as cursor:
            for indice, renglon in enumerate(renglones, 1):
                id_articulo = int(renglon.get("IDArt") or 0)
                if id_articulo <= 0:
                    raise ValueError(f"Renglón {indice}: artículo inválido.")
                presentacion = datos_presentacion_articulo(cursor, id_articulo)
                if presentacion["serie"]:
                    raise ValueError(
                        f"Renglón {indice}: los artículos seriados requieren un flujo de series; "
                        "no se pueden dejar pendientes."
                    )
                tipo = str(renglon.get("tipo_unidad") or "Unidad").strip().title()
                factor = factor_presentacion(
                    tipo, presentacion["unidades_display"], presentacion["multiplicador_comp"],
                    presentacion["displays_bulto"], usa_lote=presentacion["lote"],
                    usa_serie=presentacion["serie"],
                )
                cantidad = _numero(renglon.get("Cantidad"))
                opciones = {}
                for opcion in ("Unidad", "Display", "Bulto"):
                    try:
                        opciones[opcion] = str(factor_presentacion(
                            opcion, presentacion["unidades_display"],
                            presentacion["multiplicador_comp"],
                            presentacion["displays_bulto"], usa_lote=presentacion["lote"],
                            usa_serie=presentacion["serie"],
                        ))
                    except PresentacionInvalida:
                        pass
                orden = int(renglon.get("Orden") or indice)
                if any(linea["Orden"] == orden for linea in lineas):
                    raise ValueError("Hay órdenes de renglón repetidos.")
                linea = {clave: renglon.get(clave) for clave in (
                    "CodigoArticulo", "Descripcion", "id_manual", "id_lote", "cod_lote",
                    "vto_lote", "id_stock", "codmov_nro_pedi", "nro_pedi",
                    "CodViajante", "PrecioCostoxU", "PrecioCosto", "TipoIVA", "Alicuota",
                    "CodLaboratorio",
                ) if renglon.get(clave) is not None}
                linea.update({
                    "Orden": orden, "IDArt": id_articulo, "Cantidad": str(cantidad),
                    "tipo_unidad": tipo, "ES": "S", "factor_envio": str(factor),
                    "unidades_enviadas": str(cantidad * factor), "opciones": opciones,
                })
                lineas.append(linea)

        asegurar_esquema(base_empresa)
        with get_mysql_pool().get_connection(base_empresa) as conn:
            conn.autocommit(False)
            cursor = conn.cursor()
            try:
                if codigo_pedi:
                    cursor.execute(
                        "SELECT CodigoMovimiento FROM comp_ped WHERE CodigoMovimiento=%s "
                        "AND TipoComprobante='PEDI' FOR UPDATE", [codigo_pedi],
                    )
                    if not cursor.fetchone():
                        raise ValueError("El pedido interno ya no existe.")
                    cursor.execute(
                        "SELECT id FROM synap_transferencia_pendiente "
                        "WHERE codigo_pedi=%s AND estado='Pendiente' LIMIT 1", [codigo_pedi],
                    )
                    if cursor.fetchone():
                        raise ValueError("Este pedido interno ya tiene una transferencia pendiente de recepción.")
                cursor.execute(
                    """INSERT INTO synap_transferencia_pendiente
                       (id_usuario_envio,id_puesto_envio,usuario_envio,deposito_origen,
                        deposito_destino,codigo_pedi,cabecera_json,renglones_json)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
                    [id_usuario, id_puesto, str(usuario or id_usuario)[:120], origen, destino,
                     codigo_pedi,
                     json.dumps(cabecera_guardada, default=str, ensure_ascii=False),
                     json.dumps(lineas, default=str, ensure_ascii=False)],
                )
                id_pendiente = int(cursor.lastrowid)
                cursor.execute(
                    "DELETE FROM cuerpostock_mstock WHERE CodUsuario=%s AND COALESCE(visualiza,'No')='No'",
                    [id_usuario],
                )
                cursor.execute(
                    "DELETE FROM serie_entrada_temp WHERE id_usuario=%s AND tipo_comprobante='Mstock'",
                    [id_usuario],
                )
                cursor.execute(
                    "DELETE FROM serie_salida_temp WHERE id_usuario=%s AND tipo_comprobante='Mstock'",
                    [id_usuario],
                )
                conn.commit()
                return True, {"id": id_pendiente, "estado": "Pendiente"}
            except Exception:
                conn.rollback()
                raise
    except (ValueError, TypeError, InvalidOperation, PresentacionInvalida) as exc:
        return False, {"error": str(exc)}
    except Exception:
        logger.exception("Error al crear transferencia pendiente")
        return False, {"error": "No se pudo guardar la transferencia pendiente."}


def listar_transferencias(base_empresa: str, id_puesto: Optional[int],
                         id_usuario: int, *, puede_recibir: bool,
                         filtros: Optional[Dict[str, str]] = None) -> List[Dict[str, Any]]:
    """Busca las últimas 200 transferencias accesibles, aplicando filtros antes del límite."""
    asegurar_esquema(base_empresa)
    filtros = filtros or {}
    destinos = sorted(_depositos_recepcion_permitidos(base_empresa, id_puesto)) if puede_recibir else []
    condiciones = []
    params: List[Any] = [id_usuario]
    if destinos:
        placeholders = ",".join(["%s"] * len(destinos))
        condiciones.append(f"(t.id_usuario_envio = %s OR t.deposito_destino IN ({placeholders}))")
        params.extend(destinos)
    else:
        condiciones.append("t.id_usuario_envio = %s")

    numero = str(filtros.get("numero") or "").strip().lstrip("#")
    if numero:
        if not numero.isascii() or not numero.isdigit() or len(numero) > 20:
            return []
        condiciones.append("t.id = %s")
        params.append(int(numero))
    usuario = str(filtros.get("usuario") or "").strip()[:120]
    if usuario:
        condiciones.append("(t.usuario_envio LIKE %s OR t.usuario_recepcion LIKE %s)")
        params.extend([f"%{usuario}%", f"%{usuario}%"])
    deposito = str(filtros.get("deposito") or "").strip()[:120]
    if deposito:
        partes = ["d_origen.NombreDeposito LIKE %s", "d_destino.NombreDeposito LIKE %s"]
        params.extend([f"%{deposito}%", f"%{deposito}%"])
        if deposito.isascii() and deposito.isdigit() and len(deposito) <= 20:
            partes.extend(["t.deposito_origen = %s", "t.deposito_destino = %s"])
            params.extend([int(deposito), int(deposito)])
        condiciones.append("(" + " OR ".join(partes) + ")")
    estado = str(filtros.get("estado") or "").strip()
    if estado:
        if estado not in ("Pendiente", "Recibida", "Sin entrega"):
            return []
        condiciones.append("t.estado = %s")
        params.append(estado)
    for clave, operador in (("desde", ">="), ("hasta", "<")):
        valor = str(filtros.get(clave) or "").strip()
        if valor:
            try:
                dia = date.fromisoformat(valor)
            except ValueError:
                return []
            if clave == "hasta":
                try:
                    dia += timedelta(days=1)
                except OverflowError:
                    return []
            condiciones.append(f"t.fecha_creacion {operador} %s")
            params.append(dia)

    where = " AND ".join(condiciones)
    with mysql_cursor(base_empresa, dict_cursor=True) as cursor:
        cursor.execute(
            """SELECT t.id,t.estado,t.fecha_creacion,t.fecha_recepcion,t.id_usuario_envio,
                      t.usuario_envio,t.usuario_recepcion,t.deposito_origen,t.deposito_destino,
                      t.codigo_movimiento,t.nro_comprobante,
                      COALESCE(NULLIF(TRIM(d_origen.NombreDeposito), ''), CONCAT('Depósito ', t.deposito_origen)) AS nombre_origen,
                      COALESCE(NULLIF(TRIM(d_destino.NombreDeposito), ''), CONCAT('Depósito ', t.deposito_destino)) AS nombre_destino
               FROM synap_transferencia_pendiente t
               LEFT JOIN deposito d_origen ON d_origen.CodDeposito = t.deposito_origen
               LEFT JOIN deposito d_destino ON d_destino.CodDeposito = t.deposito_destino
               WHERE """ + where + " ORDER BY t.id DESC LIMIT 200",
            params,
        )
        return [dict(row) for row in cursor.fetchall()]


def obtener_transferencia(base_empresa: str, id_pendiente: int,
                         id_usuario: int, id_puesto: Optional[int],
                         *, puede_recibir: bool) -> Optional[Dict[str, Any]]:
    asegurar_esquema(base_empresa)
    with mysql_cursor(base_empresa, dict_cursor=True) as cursor:
        cursor.execute(
            """SELECT t.*,
                      COALESCE(NULLIF(TRIM(d_origen.NombreDeposito), ''), CONCAT('Depósito ', t.deposito_origen)) AS nombre_origen,
                      COALESCE(NULLIF(TRIM(d_destino.NombreDeposito), ''), CONCAT('Depósito ', t.deposito_destino)) AS nombre_destino
               FROM synap_transferencia_pendiente t
               LEFT JOIN deposito d_origen ON d_origen.CodDeposito = t.deposito_origen
               LEFT JOIN deposito d_destino ON d_destino.CodDeposito = t.deposito_destino
               WHERE t.id=%s""",
            [id_pendiente],
        )
        row = cursor.fetchone()
    if not row:
        return None
    row = dict(row)
    row["puede_recibir"] = bool(puede_recibir and _puede_recibir(
        base_empresa, id_puesto, int(row["deposito_destino"])))
    if row["id_usuario_envio"] != id_usuario and not row["puede_recibir"]:
        return None
    row["cabecera"] = json.loads(row["cabecera_json"])
    row["renglones"] = json.loads(row["renglones_json"])
    row["recepcion"] = json.loads(row["recepcion_json"] or "[]")
    if row["estado"] == "Pendiente":
        ids_articulo = sorted({int(linea["IDArt"]) for linea in row["renglones"]})
        codigos = {}
        if ids_articulo:
            with mysql_cursor(base_empresa, dict_cursor=True) as cursor:
                cursor.execute("""SELECT IDArt,id_manual,NroCodBarra,NroCodBarraF,
                                         nro_cod_barra_display,nro_cod_barra_bulto
                                  FROM articulo WHERE IDArt IN (""" +
                               ",".join(["%s"] * len(ids_articulo)) + ")", ids_articulo)
                codigos = {int(art["IDArt"]): dict(art) for art in cursor.fetchall()}
        saldos = _saldos_actuales_transferencia(
            base_empresa, row["renglones"],
            int(row["deposito_origen"]), int(row["deposito_destino"]),
        )
        for linea in row["renglones"]:
            id_articulo = int(linea["IDArt"])
            linea["codigos_escaneo"] = codigos.get(id_articulo, {})
            linea["stock_origen_actual"] = saldos.get((id_articulo, int(row["deposito_origen"])), Decimal(0))
            linea["stock_destino_actual"] = saldos.get((id_articulo, int(row["deposito_destino"])), Decimal(0))
    return row


def _saldos_actuales_transferencia(base_empresa: str, lineas: List[Dict[str, Any]],
                                  origen: int, destino: int) -> Dict[Tuple[int, int], Decimal]:
    """Consulta los saldos de ambos depósitos en una sola lectura por transferencia."""
    ids_articulo = sorted({int(linea["IDArt"]) for linea in lineas})
    if not ids_articulo:
        return {}
    placeholders = ",".join(["%s"] * len(ids_articulo))
    with mysql_cursor(base_empresa, dict_cursor=True) as cursor:
        cursor.execute(
            f"SELECT id_articulo, id_deposito, COALESCE(saldo, 0) AS saldo "
            f"FROM stock_deposito WHERE id_articulo IN ({placeholders}) "
            "AND id_deposito IN (%s, %s) ORDER BY id_stock_deposito",
            [*ids_articulo, origen, destino],
        )
        rows = cursor.fetchall()
    saldos = {}
    for row in rows:
        # La validación del movimiento lee la primera fila del par artículo/depósito.
        saldos.setdefault(
            (int(row["id_articulo"]), int(row["id_deposito"])),
            Decimal(str(row["saldo"])),
        )
    return saldos


def recibir_transferencia(base_empresa: str, id_pendiente: int, id_usuario: int,
                         id_puesto: Optional[int], usuario: str,
                         cantidades: List[Dict[str, Any]], observaciones: str = "") -> Tuple[bool, Dict[str, Any]]:
    """Bloquea la solicitud y registra recepción, stock y PEDI en un solo COMMIT."""
    try:
        asegurar_esquema(base_empresa)
        with get_mysql_pool().get_connection(base_empresa) as conn:
            conn.autocommit(False)
            cursor = conn.cursor(DictCursor)
            try:
                cursor.execute(
                    "SELECT * FROM synap_transferencia_pendiente WHERE id=%s FOR UPDATE",
                    [id_pendiente],
                )
                row = cursor.fetchone()
                if not row or row["estado"] != "Pendiente":
                    raise ValueError("La transferencia ya fue recibida o no existe.")
                destino = int(row["deposito_destino"])
                if not _puede_recibir(base_empresa, id_puesto, destino):
                    raise PermissionError("No es responsable del depósito receptor.")
                cabecera = json.loads(row["cabecera_json"])
                lineas = json.loads(row["renglones_json"])
                if not isinstance(cantidades, list) or len(cantidades) != len(lineas):
                    raise ValueError("Debe validar cada renglón de la transferencia.")
                respuestas = {}
                for item in cantidades:
                    orden = int(item.get("orden") or 0)
                    if orden in respuestas or orden <= 0:
                        raise ValueError("Hay renglones repetidos o inválidos.")
                    respuestas[orden] = item
                detalle = []
                efectivos = []
                for linea in lineas:
                    orden = int(linea["Orden"])
                    if orden not in respuestas:
                        raise ValueError("Falta validar un renglón.")
                    respuesta = respuestas[orden]
                    tipo = str(respuesta.get("tipo_unidad") or linea["tipo_unidad"]).strip().title()
                    cantidad = _numero(respuesta.get("cantidad"), permite_cero=True)
                    cursor_articulo = conn.cursor()
                    presentacion = datos_presentacion_articulo(cursor_articulo, int(linea["IDArt"]))
                    factor_actual = factor_presentacion(
                        linea["tipo_unidad"], presentacion["unidades_display"],
                        presentacion["multiplicador_comp"], presentacion["displays_bulto"],
                        usa_lote=presentacion["lote"], usa_serie=presentacion["serie"],
                    )
                    if factor_actual != Decimal(linea["factor_envio"]):
                        raise ValueError(
                            f"Renglón {orden}: cambió la presentación del artículo desde el envío."
                        )
                    factor_recepcion = factor_presentacion(
                        tipo, presentacion["unidades_display"], presentacion["multiplicador_comp"],
                        presentacion["displays_bulto"], usa_lote=presentacion["lote"],
                        usa_serie=presentacion["serie"],
                    )
                    unidades = cantidad * factor_recepcion
                    enviadas = Decimal(linea["unidades_enviadas"])
                    detalle.append({
                        "orden": orden, "id_articulo": int(linea["IDArt"]),
                        "codigo_articulo": linea.get("CodigoArticulo") or "",
                        "descripcion": linea.get("Descripcion") or "",
                        "cantidad_enviada": linea["Cantidad"],
                        "tipo_unidad_enviada": linea["tipo_unidad"],
                        "unidades_enviadas": str(enviadas),
                        "cantidad_recibida": str(cantidad), "tipo_unidad_recibida": tipo,
                        "unidades_recibidas": str(unidades),
                        "diferencia_unidades": str(unidades - enviadas),
                    })
                    if unidades > 0:
                        efectivo = dict(linea)
                        efectivo.update({"Cantidad": str(cantidad), "tipo_unidad": tipo,
                                         "ES": "S", "entrada": 0, "salida": str(cantidad)})
                        efectivos.append(efectivo)

                if any(Decimal(item["diferencia_unidades"]) != 0 for item in detalle) and not str(observaciones or "").strip():
                    raise ValueError("Explique la diferencia entre cantidades enviadas y recibidas.")

                codigo_mov = None
                nro_comprobante = None
                if efectivos:
                    cabecera["detalle"] = (
                        (str(cabecera.get("detalle") or "").strip() + " | ")
                        + f"Recepción Synap #{id_pendiente}"
                    )[:2000]
                    ok, codigo_mov, nro_comprobante, error, _schema = stock.alta_movimiento(
                        base_empresa, id_usuario, row["id_puesto_envio"], cabecera, efectivos,
                        permitir_transferencia_directa=True, conexion_externa=conn,
                        procesar_temporales=False, validar_permisos=False,
                    )
                    if not ok:
                        raise ValueError(error or "No se pudo registrar el movimiento de stock.")
                estado = "Recibida" if efectivos else "Sin entrega"
                cursor.execute(
                    """UPDATE synap_transferencia_pendiente SET estado=%s,
                       fecha_recepcion=NOW(),id_usuario_recepcion=%s,usuario_recepcion=%s,
                       recepcion_json=%s,observaciones=%s,codigo_movimiento=%s,
                       nro_comprobante=%s WHERE id=%s AND estado='Pendiente'""",
                    [estado, id_usuario, str(usuario or id_usuario)[:120],
                     json.dumps(detalle, ensure_ascii=False), str(observaciones or "")[:2000],
                     int(codigo_mov) if codigo_mov is not None else None,
                     nro_comprobante, id_pendiente],
                )
                if cursor.rowcount != 1:
                    raise ValueError("La transferencia ya fue recibida.")
                conn.commit()
                return True, {"estado": estado, "codigo_movimiento": codigo_mov,
                              "nro_comprobante": nro_comprobante, "recepcion": detalle}
            except Exception:
                conn.rollback()
                raise
    except (ValueError, TypeError, InvalidOperation, PresentacionInvalida, PermissionError) as exc:
        return False, {"error": str(exc)}
    except Exception:
        logger.exception("Error al recibir transferencia %s", id_pendiente)
        return False, {"error": "No se pudo registrar la recepción."}
