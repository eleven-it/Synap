# APIs JSON para el formulario de Ingreso Mov. Stock.
# Requieren sesión y permiso stock.crear_movimiento (salvo datos iniciales/consulta).
import json
import logging
from datetime import date
from django.http import JsonResponse
from django.views.decorators.http import require_http_methods

from core.decorators import tiene_permiso
from core.mysql_pool import mysql_cursor
from core.services import administranet_stock as svc

logger = logging.getLogger(__name__)


def _session_base_empresa(request):
    base_empresa = (request.session.get("user", {}) or {}).get("base_empresa")
    if not base_empresa:
        return None, JsonResponse({"error": "Sesión inválida o sin empresa."}, status=400)
    return base_empresa, None


@tiene_permiso("stock.consultas")
@require_http_methods(["GET"])
def api_inventario_articulos(request):
    """GET ?q=: búsqueda predictiva inventario (universo completo, sin paginación de tabla)."""
    base_empresa, err = _session_base_empresa(request)
    if err:
        return err
    from stock.services.inventario_tabla import buscar_articulos_inventario

    q = request.GET.get("q", "").strip()
    limit = min(int(request.GET.get("limit", 15) or 15), 50)
    marcas = []
    for m in request.GET.getlist("marcas_incluidos"):
        try:
            marcas.append(int(str(m).strip()))
        except (TypeError, ValueError):
            continue
    incluir_ceros = str(request.GET.get("incluir_ceros") or "").strip().lower() in (
        "1",
        "true",
        "yes",
        "si",
        "sí",
    )
    filtro_stock = (request.GET.get("filtro_stock") or "").strip() or None
    if not filtro_stock and "incluir_ceros" in request.GET:
        filtro_stock = "todos" if incluir_ceros else "con_stock"
    ambito = (request.GET.get("ambito") or "terminados").strip().lower()
    items = buscar_articulos_inventario(
        base_empresa,
        q,
        marcas_incluidos=marcas,
        filtro_stock=filtro_stock,
        ambito=ambito,
        limit=limit,
    )
    return JsonResponse({"articulos": items})


def _session_context(request):
    """Obtiene base_empresa, id_usuario, id_puesto, id_punto_venta desde sesión. Devuelve (ctx, error_response)."""
    session_user = request.session.get("user", {})
    base_empresa = session_user.get("base_empresa")
    id_usuario = session_user.get("id_usuario")
    id_puesto = session_user.get("id_puesto")
    id_punto_venta = session_user.get("id_punto_venta")
    if not base_empresa or not id_usuario:
        return None, JsonResponse({"error": "Sesión inválida o sin empresa."}, status=400)
    return {
        "base_empresa": base_empresa,
        "id_usuario": int(id_usuario),
        "id_puesto": int(id_puesto) if id_puesto else None,
        "id_punto_venta": int(id_punto_venta) if id_punto_venta is not None else None,
    }, None


def _tiene_permiso_usuario(request, codigo):
    user = getattr(request, "user", None)
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if (hasattr(user, "is_admin") and user.is_admin()) or str(
        getattr(user, "cod_usuario", "") or ""
    ).strip().lower() == "supervisor":
        return True
    return bool(hasattr(user, "tiene_permiso") and user.tiene_permiso(codigo))


@tiene_permiso("stock.crear_movimiento")
@require_http_methods(["GET"])
def api_ingreso_datos_iniciales(request):
    """GET: depósitos, referencias de movimiento, motivos permitidos, viajantes, clientes, config."""
    ctx, err = _session_context(request)
    if err:
        return err
    datos = svc.get_datos_iniciales_ingreso_stock(
        ctx["base_empresa"], ctx["id_puesto"], incluir_pedidos_produccion=False,
    )
    try:
        with mysql_cursor(ctx["base_empresa"], dict_cursor=True) as cursor:
            cursor.execute(
                "SELECT CodDeposito, COALESCE(NombreDeposito,'') AS NombreDeposito "
                "FROM deposito WHERE COALESCE(anulado,'No')='No' ORDER BY NombreDeposito"
            )
            datos["depositos_destino"] = [dict(row) for row in cursor.fetchall()]
    except Exception:
        logger.exception("No se pudieron cargar depósitos destino")
        datos["depositos_destino"] = datos.get("depositos", [])
    return JsonResponse(datos)


@tiene_permiso("stock.crear_movimiento")
@require_http_methods(["GET"])
def api_ingreso_articulos(request):
    """GET ?q=: búsqueda de artículos (autocompletado). ?detalle=1: incluye precios, stock. ?solo_ensamblados=1: solo artículos con fórmula (Armado/Desarmado). Si q=* y solo_ensamblados, lista todos los ensamblados. ?id_deposito= opcional."""
    ctx, err = _session_context(request)
    if err:
        return err
    q = request.GET.get("q", "").strip()
    limit = min(int(request.GET.get("limit", 20)), 50)
    detalle = request.GET.get("detalle", "").strip() in ("1", "true", "yes")
    solo_ensamblados = request.GET.get("solo_ensamblados", "").strip() in ("1", "true", "yes")
    id_deposito = None
    if request.GET.get("id_deposito"):
        try:
            id_deposito = int(request.GET.get("id_deposito", 0)) or None
        except (ValueError, TypeError):
            pass
    if solo_ensamblados:
        limit_ens = min(limit, 100)
        try:
            if detalle:
                items = svc.buscar_articulos_ensamblados_para_movimiento(
                    ctx["base_empresa"], q, limit=limit_ens, id_deposito=id_deposito
                )
            else:
                items = svc._buscar_articulos_ensamblados_con_precios(
                    ctx["base_empresa"], q, limit=limit_ens
                )
        except Exception as e:
            logger.warning("Búsqueda ensamblados fallida: %s", e)
            items = []
        if request.GET.get("fotos") == "1" and items:
            try:
                from ecom.services.catalogo_producto import fotos_urls_articulos
                fotos = fotos_urls_articulos(
                    ctx["base_empresa"], [item.get("IDArt") for item in items],
                    max_ids=50, site_url=request.build_absolute_uri("/").rstrip("/"),
                )
            except Exception:
                fotos = {}
            for item in items:
                item["foto_url"] = fotos.get(int(item.get("IDArt") or 0), "")
        return JsonResponse({"articulos": items, "solo_ensamblados": True})
    if detalle:
        limit_detalle = min(limit, 15)
        try:
            items = svc.buscar_articulos_para_movimiento(
                ctx["base_empresa"], q, limit=limit_detalle, id_deposito=id_deposito
            )
        except Exception as e:
            logger.warning("Búsqueda con detalle fallida, usando búsqueda simple: %s", e)
            items = svc.buscar_articulos(ctx["base_empresa"], q, limit=limit)
    else:
        items = svc.buscar_articulos(ctx["base_empresa"], q, limit=limit)
    if request.GET.get("fotos") == "1" and items:
        try:
            from ecom.services.catalogo_producto import fotos_urls_articulos
            fotos = fotos_urls_articulos(
                ctx["base_empresa"], [item.get("IDArt") for item in items],
                max_ids=50, site_url=request.build_absolute_uri("/").rstrip("/"),
            )
        except Exception:
            fotos = {}
        for item in items:
            item["foto_url"] = fotos.get(int(item.get("IDArt") or 0), "")
    return JsonResponse({"articulos": items})


@tiene_permiso("stock.crear_movimiento")
@require_http_methods(["GET"])
def api_ingreso_articulos_por_codigo(request):
    """GET ?codigo=: búsqueda exacta por código de barras / id_manual / IDArt (misma lógica que TPV). Devuelve un único artículo con detalle (stock_depositos, stock_lotes) o articulos: [] si no existe."""
    ctx, err = _session_context(request)
    if err:
        return err
    codigo = request.GET.get("codigo", "").strip()
    if not codigo:
        return JsonResponse({"articulos": []})
    id_deposito = None
    if request.GET.get("id_deposito"):
        try:
            id_deposito = int(request.GET.get("id_deposito", 0)) or None
        except (ValueError, TypeError):
            pass
    item = svc.buscar_articulo_por_codigo_exacto(
        ctx["base_empresa"], codigo, id_deposito=id_deposito
    )
    if not item:
        return JsonResponse({"articulos": []})
    if request.GET.get("presentacion") == "1":
        from core.services.pedido_interno_stock import obtener_presentaciones_pedido_interno
        try:
            item["presentacion"] = obtener_presentaciones_pedido_interno(
                ctx["base_empresa"], int(item["IDArt"]),
            )
        except Exception:
            logger.exception("No se pudo consultar la presentación del artículo %s", item["IDArt"])
            return JsonResponse({"error": "No se pudo consultar la presentación del artículo."}, status=503)
    return JsonResponse({"articulos": [item]})


@tiene_permiso("stock.crear_movimiento")
@require_http_methods(["GET"])
def api_pedido_interno_presentacion(request):
    """Factores de Display y Bulto para mostrar unidades antes de crear el PEDI."""
    ctx, err = _session_context(request)
    if err:
        return err
    try:
        id_articulo = int(request.GET.get("id_articulo", ""))
        if id_articulo <= 0:
            raise ValueError
    except (TypeError, ValueError):
        return JsonResponse({"error": "Artículo inválido."}, status=400)
    from core.services.pedido_interno_stock import obtener_presentaciones_pedido_interno
    try:
        presentacion = obtener_presentaciones_pedido_interno(ctx["base_empresa"], id_articulo)
    except Exception:
        logger.exception("No se pudo consultar la presentación del artículo %s", id_articulo)
        return JsonResponse({"error": "No se pudo consultar la presentación del artículo."}, status=503)
    return JsonResponse({"presentacion": presentacion})


@tiene_permiso("stock.crear_movimiento")
@require_http_methods(["GET"])
def api_ingreso_lotes_articulo(request):
    """GET ?id_articulo=&id_deposito=: lista de lotes del artículo en el depósito con stock > 0 (id_lote, cod_lote, vto_lote, stock_lote)."""
    ctx, err = _session_context(request)
    if err:
        return err
    try:
        id_articulo = int(request.GET.get("id_articulo", 0))
        id_deposito = int(request.GET.get("id_deposito", 0))
    except (ValueError, TypeError):
        return JsonResponse({"lotes": []})
    if not id_articulo or not id_deposito:
        return JsonResponse({"lotes": []})
    lotes = svc.get_stock_por_lote(
        ctx["base_empresa"], id_articulo, id_deposito=id_deposito
    )
    out = []
    for lt in lotes:
        out.append({
            "id_lote": lt.get("id_lote"),
            "cod_lote": lt.get("cod_lote"),
            "vto_lote": lt.get("vto_lote"),
            "fecha_vto_lote": str(lt.get("fecha_vto_lote")) if lt.get("fecha_vto_lote") else None,
            "stock_lote": str(lt.get("stock_lote")) if lt.get("stock_lote") is not None else "0",
        })
    return JsonResponse({"lotes": out})


@tiene_permiso("stock.crear_movimiento")
@require_http_methods(["GET"])
def api_ingreso_saldo(request):
    """GET ?id_articulo=&id_deposito=: saldo disponible."""
    ctx, err = _session_context(request)
    if err:
        return err
    try:
        id_articulo = int(request.GET.get("id_articulo", 0))
        id_deposito = int(request.GET.get("id_deposito", 0))
    except (ValueError, TypeError):
        return JsonResponse({"saldo": 0})
    saldo = svc.get_saldo_articulo_deposito(ctx["base_empresa"], id_articulo, id_deposito)
    return JsonResponse({"saldo": str(saldo)})


@tiene_permiso("stock.crear_movimiento")
@require_http_methods(["GET"])
def api_ingreso_renglones(request):
    """GET: renglones temporales del usuario."""
    ctx, err = _session_context(request)
    if err:
        return err
    renglones = svc.listar_renglones_temporales(ctx["base_empresa"], ctx["id_usuario"])
    return JsonResponse({"renglones": renglones})


@tiene_permiso("stock.crear_movimiento")
@require_http_methods(["POST"])
def api_ingreso_renglon_add(request):
    """POST: agrega un renglón temporal. Body: IDArt, CodigoArticulo, Descripcion, Cantidad, ES, CodDeposito, cod_deposito_destino (opc)."""
    ctx, err = _session_context(request)
    if err:
        return err
    try:
        data = json.loads(request.body) if request.body else {}
    except json.JSONDecodeError:
        return JsonResponse({"error": "JSON inválido."}, status=400)
    es = (data.get("ES") or "E").strip().upper()
    try:
        cantidad = float(1 if data.get("Cantidad") is None else data["Cantidad"])
    except (TypeError, ValueError):
        return JsonResponse({"error": "Cantidad inválida."}, status=400)
    datos = {
        "IDArt": data.get("IDArt"),
        "CodigoArticulo": data.get("CodigoArticulo", ""),
        "Descripcion": data.get("Descripcion", ""),
        "Cantidad": cantidad,
        "ES": es,
        "entrada": cantidad if es == "E" else 0,
        "salida": cantidad if es == "S" else 0,
        "CodDeposito": data.get("CodDeposito"),
        "cod_deposito_destino": data.get("cod_deposito_destino"),
        "id_manual": data.get("id_manual"),
        "nro_pedi": data.get("nro_pedi"),
        "codmov_nro_pedi": data.get("codmov_nro_pedi"),
        "id_lote": data.get("id_lote"),
        "cod_lote": data.get("cod_lote"),
        "vto_lote": data.get("vto_lote"),
        "marca": data.get("marca"),
        "multiplicador_vta": data.get("multiplicador_vta"),
        "cantidad_uni": data.get("cantidad_uni"),
        "tipo_unidad": data.get("tipo_unidad"),
        "unidad_art_peso": data.get("unidad_art_peso"),
    }
    if not datos["IDArt"]:
        return JsonResponse({"error": "Artículo obligatorio."}, status=400)
    if not datos["CodDeposito"] and datos["CodDeposito"] != 0:
        return JsonResponse({"error": "Depósito obligatorio."}, status=400)
    resultado = svc.agregar_renglon_temporal(ctx["base_empresa"], ctx["id_usuario"], datos)
    if resultado:
        return JsonResponse({"error": resultado.get("error", "Error al agregar.")}, status=400)
    renglones = svc.listar_renglones_temporales(ctx["base_empresa"], ctx["id_usuario"])
    return JsonResponse({"ok": True, "renglones": renglones})


@tiene_permiso("stock.crear_movimiento")
@require_http_methods(["POST", "DELETE"])
def api_ingreso_renglon_remove(request, orden):
    """POST/DELETE: quita el renglón con Orden."""
    ctx, err = _session_context(request)
    if err:
        return err
    try:
        orden = int(orden)
    except (ValueError, TypeError):
        return JsonResponse({"error": "Orden inválido."}, status=400)
    resultado = svc.quitar_renglon_temporal(ctx["base_empresa"], ctx["id_usuario"], orden)
    if resultado:
        return JsonResponse({"error": resultado.get("error", "Error al quitar.")}, status=400)
    renglones = svc.listar_renglones_temporales(ctx["base_empresa"], ctx["id_usuario"])
    return JsonResponse({"ok": True, "renglones": renglones})


@tiene_permiso("stock.crear_movimiento")
@require_http_methods(["PUT", "PATCH"])
def api_ingreso_renglon_update(request, orden):
    """PUT/PATCH: actualiza el renglón con Orden. Body: IDArt, CodigoArticulo, Descripcion, Cantidad, ES, CodDeposito, cod_deposito_destino (opc)."""
    ctx, err = _session_context(request)
    if err:
        return err
    try:
        orden = int(orden)
    except (ValueError, TypeError):
        return JsonResponse({"error": "Orden inválido."}, status=400)
    try:
        data = json.loads(request.body) if request.body else {}
    except json.JSONDecodeError:
        return JsonResponse({"error": "JSON inválido."}, status=400)
    es = (data.get("ES") or "E").strip().upper()
    try:
        cantidad = float(1 if data.get("Cantidad") is None else data["Cantidad"])
    except (TypeError, ValueError):
        return JsonResponse({"error": "Cantidad inválida."}, status=400)
    datos = {
        "IDArt": data.get("IDArt"),
        "CodigoArticulo": data.get("CodigoArticulo", ""),
        "Descripcion": data.get("Descripcion", ""),
        "Cantidad": cantidad,
        "ES": es,
        "entrada": cantidad if es == "E" else 0,
        "salida": cantidad if es == "S" else 0,
        "CodDeposito": data.get("CodDeposito"),
        "cod_deposito_destino": data.get("cod_deposito_destino"),
        "id_manual": data.get("id_manual"),
        "nro_pedi": data.get("nro_pedi"),
        "codmov_nro_pedi": data.get("codmov_nro_pedi"),
        "marca": data.get("marca"),
        "multiplicador_vta": data.get("multiplicador_vta"),
        "cantidad_uni": data.get("cantidad_uni"),
        "tipo_unidad": data.get("tipo_unidad"),
        "unidad_art_peso": data.get("unidad_art_peso"),
    }
    if not datos["IDArt"]:
        return JsonResponse({"error": "Artículo obligatorio."}, status=400)
    if not datos["CodDeposito"] and datos["CodDeposito"] != 0:
        return JsonResponse({"error": "Depósito obligatorio."}, status=400)
    resultado = svc.actualizar_renglon_temporal(ctx["base_empresa"], ctx["id_usuario"], orden, datos)
    if resultado:
        return JsonResponse({"error": resultado.get("error", "Error al actualizar.")}, status=400)
    renglones = svc.listar_renglones_temporales(ctx["base_empresa"], ctx["id_usuario"])
    return JsonResponse({"ok": True, "renglones": renglones})


@tiene_permiso("stock.crear_movimiento")
@require_http_methods(["POST"])
def api_ingreso_renglones_sincronizar_depositos(request):
    """POST: alinea CodDeposito de todos los renglones temporales con la cabecera.

    Body: CodDeposito (origen), cod_deposito_destino (opc, transferencia).
    Limpia lotes de los renglones (el lote es por depósito).
    """
    ctx, err = _session_context(request)
    if err:
        return err
    try:
        data = json.loads(request.body) if request.body else {}
    except json.JSONDecodeError:
        return JsonResponse({"error": "JSON inválido."}, status=400)
    cod_dep = data.get("CodDeposito")
    if cod_dep is None or cod_dep == "":
        return JsonResponse({"error": "Depósito origen obligatorio."}, status=400)
    resultado, afectadas = svc.sincronizar_depositos_renglones_temporales(
        ctx["base_empresa"],
        ctx["id_usuario"],
        cod_dep,
        data.get("cod_deposito_destino"),
        limpiar_lotes=True,
    )
    if resultado:
        return JsonResponse({"error": resultado.get("error", "Error al sincronizar depósitos.")}, status=400)
    renglones = svc.listar_renglones_temporales(ctx["base_empresa"], ctx["id_usuario"])
    return JsonResponse({"ok": True, "actualizados": afectadas, "renglones": renglones})


@tiene_permiso("stock.crear_movimiento")
@require_http_methods(["GET"])
def api_ingreso_proyectos(request):
    """GET: lista proyectos (Ninguno + En curso) para el modal Lista_Proyecto."""
    ctx, err = _session_context(request)
    if err:
        return err
    items = svc.listar_proyectos(ctx["base_empresa"])
    out = []
    for it in items:
        row = {}
        for k, v in it.items():
            if hasattr(v, "__float__") and not isinstance(v, (bool, int)):
                try:
                    row[k] = int(v) if float(v) == int(float(v)) else float(v)
                except (ValueError, TypeError):
                    row[k] = str(v) if v is not None else None
            else:
                row[k] = v
        out.append(row)
    return JsonResponse({"proyectos": out})


@tiene_permiso("stock.crear_movimiento")
@require_http_methods(["GET"])
def api_ingreso_pedidos_pendientes(request):
    """GET ?motivo=6|11|12&deposito_destino= (obligatorio si motivo=6). Lista PEDI o PED pendientes para el modal Busca_PEDI."""
    ctx, err = _session_context(request)
    if err:
        return err
    try:
        motivo = int(request.GET.get("motivo", 0))
    except (ValueError, TypeError):
        return JsonResponse({"error": "Parámetro motivo inválido."}, status=400)
    if motivo not in (6, 11, 12):
        return JsonResponse({"error": "Motivo debe ser 6, 11 o 12."}, status=400)
    deposito_destino = None
    if motivo == 6:
        dep = request.GET.get("deposito_destino", "").strip()
        if not dep:
            return JsonResponse({"error": "Para Transferencia debe indicar depósito destino."}, status=400)
        try:
            deposito_destino = int(dep)
        except (ValueError, TypeError):
            return JsonResponse({"error": "deposito_destino inválido."}, status=400)
    items = svc.listar_pedidos_pendientes(ctx["base_empresa"], motivo, deposito_destino)
    # Normalizar tipos para JSON (Decimal -> int/str)
    out = []
    for it in items:
        row = {}
        for k, v in it.items():
            if hasattr(v, "__float__") and not isinstance(v, (bool, int)):
                try:
                    row[k] = int(v) if float(v) == int(float(v)) else float(v)
                except (ValueError, TypeError):
                    row[k] = str(v) if v is not None else None
            else:
                row[k] = v
        out.append(row)
    return JsonResponse({"pedidos": out})


@tiene_permiso("stock.crear_movimiento")
@require_http_methods(["POST"])
def api_ingreso_importar_pedi(request):
    """Importa al temporal las unidades pendientes de un PEDI de depósito."""
    ctx, err = _session_context(request)
    if err:
        return err
    try:
        data = json.loads(request.body) if request.body else {}
        codigo = int(data.get("codigo_pedi"))
        origen = int(data.get("deposito_origen"))
        destino = int(data.get("deposito_destino"))
    except (ValueError, TypeError, json.JSONDecodeError):
        return JsonResponse({"error": "Pedido o depósitos inválidos."}, status=400)
    error = svc.importar_pedi_temporal(ctx["base_empresa"], ctx["id_usuario"],
                                       codigo, origen, destino, ctx["id_puesto"])
    if error:
        return JsonResponse({"error": error}, status=400)
    return JsonResponse({"ok": True, "renglones": svc.listar_renglones_temporales(
        ctx["base_empresa"], ctx["id_usuario"])})


@tiene_permiso("stock.crear_movimiento")
@require_http_methods(["POST"])
def api_pedido_interno_crear(request):
    from core.services.pedido_interno_stock import crear_pedido_interno
    ctx, err = _session_context(request)
    if err:
        return err
    try:
        data = json.loads(request.body) if request.body else {}
    except json.JSONDecodeError:
        return JsonResponse({"error": "JSON inválido."}, status=400)
    ok, resultado = crear_pedido_interno(
        ctx["base_empresa"], ctx["id_usuario"], ctx["id_puesto"],
        ctx["id_punto_venta"] or 1, data)
    return JsonResponse({"ok": ok, **resultado}, status=200 if ok else 400)


@tiene_permiso("stock.crear_movimiento")
@require_http_methods(["GET"])
def api_ingreso_series_renglon(request):
    """GET ?orden=&id_articulo=&es_entrada=0|1: lista números de serie en temp para el renglón."""
    ctx, err = _session_context(request)
    if err:
        return err
    orden = request.GET.get("orden")
    id_articulo = request.GET.get("id_articulo")
    es_entrada = request.GET.get("es_entrada", "1") == "1"
    if not orden or not id_articulo:
        return JsonResponse({"error": "Faltan orden o id_articulo."}, status=400)
    try:
        orden = int(orden)
        id_articulo = int(id_articulo)
    except (ValueError, TypeError):
        return JsonResponse({"error": "orden e id_articulo deben ser numéricos."}, status=400)
    series = svc.listar_series_renglon(
        ctx["base_empresa"],
        ctx["id_usuario"],
        orden,
        id_articulo,
        es_entrada,
    )
    return JsonResponse({"series": series})


@tiene_permiso("stock.crear_movimiento")
@require_http_methods(["GET"])
def api_ingreso_series_disponibles(request):
    """GET ?id_articulo=&id_deposito=: series disponibles en depósito (para salida)."""
    ctx, err = _session_context(request)
    if err:
        return err
    id_articulo = request.GET.get("id_articulo")
    id_deposito = request.GET.get("id_deposito")
    if not id_articulo or not id_deposito:
        return JsonResponse({"error": "Faltan id_articulo o id_deposito."}, status=400)
    try:
        id_articulo = int(id_articulo)
        id_deposito = int(id_deposito)
    except (ValueError, TypeError):
        return JsonResponse({"error": "id_articulo e id_deposito deben ser numéricos."}, status=400)
    series = svc.listar_series_disponibles_deposito(ctx["base_empresa"], id_articulo, id_deposito)
    return JsonResponse({"series": series})


@tiene_permiso("stock.crear_movimiento")
@require_http_methods(["POST"])
def api_ingreso_serie_add(request):
    """POST: agrega un número de serie al renglón. Body: orden, id_articulo, id_deposito, es_entrada, nro_serie?, vto_serie? (entrada) o id_serie_entrada (salida)."""
    ctx, err = _session_context(request)
    if err:
        return err
    try:
        data = json.loads(request.body) if request.body else {}
    except json.JSONDecodeError:
        return JsonResponse({"error": "JSON inválido."}, status=400)
    orden = data.get("orden")
    id_articulo = data.get("id_articulo")
    id_deposito = data.get("id_deposito")
    es_entrada = data.get("es_entrada") is True or data.get("es_entrada") == "true" or data.get("es_entrada") == 1
    if orden is None or id_articulo is None or id_deposito is None:
        return JsonResponse({"error": "Faltan orden, id_articulo o id_deposito."}, status=400)
    try:
        orden = int(orden)
        id_articulo = int(id_articulo)
        id_deposito = int(id_deposito)
    except (ValueError, TypeError):
        return JsonResponse({"error": "orden, id_articulo e id_deposito deben ser numéricos."}, status=400)
    if es_entrada:
        nro_serie = (data.get("nro_serie") or "").strip()
        if not nro_serie:
            return JsonResponse({"error": "Para entrada debe indicar nro_serie."}, status=400)
        err = svc.agregar_serie_entrada_temp(
            ctx["base_empresa"],
            ctx["id_usuario"],
            orden,
            id_articulo,
            id_deposito,
            nro_serie,
            data.get("vto_serie"),
        )
    else:
        id_serie_entrada = data.get("id_serie_entrada")
        if id_serie_entrada is None:
            return JsonResponse({"error": "Para salida debe indicar id_serie_entrada."}, status=400)
        try:
            id_serie_entrada = int(id_serie_entrada)
        except (ValueError, TypeError):
            return JsonResponse({"error": "id_serie_entrada inválido."}, status=400)
        err = svc.agregar_serie_salida_temp(
            ctx["base_empresa"],
            ctx["id_usuario"],
            orden,
            id_articulo,
            id_deposito,
            id_serie_entrada,
        )
    if err:
        return JsonResponse(err, status=400)
    series = svc.listar_series_renglon(ctx["base_empresa"], ctx["id_usuario"], orden, id_articulo, es_entrada)
    return JsonResponse({"ok": True, "series": series})


@tiene_permiso("stock.crear_movimiento")
@require_http_methods(["POST"])
def api_ingreso_serie_remove(request):
    """POST: quita un número de serie del renglón. Body: tipo ('entrada'|'salida'), id_temp."""
    ctx, err = _session_context(request)
    if err:
        return err
    try:
        data = json.loads(request.body) if request.body else {}
    except json.JSONDecodeError:
        return JsonResponse({"error": "JSON inválido."}, status=400)
    tipo = (data.get("tipo") or "").strip().lower()
    id_temp = data.get("id_temp")
    if tipo not in ("entrada", "salida") or id_temp is None:
        return JsonResponse({"error": "Debe indicar tipo (entrada|salida) e id_temp."}, status=400)
    try:
        id_temp = int(id_temp)
    except (ValueError, TypeError):
        return JsonResponse({"error": "id_temp debe ser numérico."}, status=400)
    if tipo == "entrada":
        err = svc.quitar_serie_entrada_temp(ctx["base_empresa"], ctx["id_usuario"], id_temp)
    else:
        err = svc.quitar_serie_salida_temp(ctx["base_empresa"], ctx["id_usuario"], id_temp)
    if err:
        return JsonResponse(err, status=400)
    return JsonResponse({"ok": True})


@tiene_permiso("stock.crear_movimiento")
@require_http_methods(["POST"])
def api_ingreso_confirmar(request):
    """POST: confirma el movimiento. Body: cabecera (motivo_movimiento, fecha, deposito_origen, deposito_destino, detalle, id_ref_movstock, id_pv). Renglones se toman del temporal."""
    ctx, err = _session_context(request)
    if err:
        return err
    try:
        data = json.loads(request.body) if request.body else {}
    except json.JSONDecodeError:
        return JsonResponse({"error": "JSON inválido."}, status=400)
    cabecera = data.get("cabecera") or {}
    fecha = cabecera.get("fecha") or str(date.today())
    cabecera.setdefault("fecha", fecha)
    # Punto de venta: como en AdministraNET, el PV del movimiento es el del usuario logueado (Modificar usuario → Punto de Venta).
    # Si el front no envía id_pv/id_punto_venta, usamos el de la sesión; si no hay, 1.
    if "id_pv" not in cabecera and "id_punto_venta" not in cabecera:
        cabecera["id_pv"] = ctx.get("id_punto_venta") or 1
    renglones = svc.listar_renglones_temporales(ctx["base_empresa"], ctx["id_usuario"])
    # Si el temporal está vacío pero el front envía renglones (p. ej. desincronización por sesión/base), usarlos.
    if not renglones and isinstance(data.get("renglones"), list) and len(data["renglones"]) > 0:
        renglones = data["renglones"]
    if not renglones:
        return JsonResponse({"error": "Debe agregar al menos un ítem a la lista."}, status=400)
    if str(cabecera.get("motivo_movimiento") or "") == "6":
        modo = str(data.get("modo_transferencia") or "pendiente").strip().lower()
        if modo not in ("pendiente", "directa"):
            return JsonResponse({"error": "Modo de transferencia inválido."}, status=400)
        if modo == "pendiente":
            from stock.services.transferencia_recepcion import crear_pendiente
            ok, resultado = crear_pendiente(
                ctx["base_empresa"], ctx["id_usuario"], ctx["id_puesto"],
                getattr(request.user, "cod_usuario", "") or str(request.user),
                cabecera, renglones,
            )
            if not ok:
                return JsonResponse(resultado, status=400)
            return JsonResponse({
                "ok": True, "pendiente": True, "id_transferencia": resultado["id"],
                "mensaje": f"Transferencia #{resultado['id']} pendiente de recepción. El stock aún no cambió.",
            })
        if not _tiene_permiso_usuario(request, "stock.transferencia.directa"):
            return JsonResponse({"error": "No tiene permiso para impactar transferencias directamente."}, status=403)
    else:
        modo = None
    ok, codigo_mov, nro_comp, mensaje, schema_errores = svc.alta_movimiento(
        base_empresa=ctx["base_empresa"],
        id_usuario=ctx["id_usuario"],
        id_puesto=ctx["id_puesto"],
        cabecera=cabecera,
        renglones=renglones,
        permitir_transferencia_directa=modo == "directa",
    )
    if not ok:
        payload = {"error": mensaje or "Error al grabar el movimiento."}
        if schema_errores is not None:
            payload["schema_error"] = True
            payload["detalle"] = [
                {"tabla": e.get("tabla"), "campo": e.get("campo"), "mensaje": e.get("mensaje", "")}
                for e in schema_errores
            ]
        return JsonResponse(payload, status=400)
    return JsonResponse({
        "ok": True,
        "codigo_movimiento": int(codigo_mov),
        "nro_comprobante": nro_comp,
        "mensaje": f"Comprobante MSTOCK-{nro_comp} generado.",
    })


@tiene_permiso("stock.crear_movimiento")
@require_http_methods(["POST"])
def api_ingreso_limpiar_temporales(request):
    """POST: limpia renglones temporales y series temp del usuario (Fase 15: Cancelar / salir sin confirmar)."""
    ctx, err = _session_context(request)
    if err:
        return err
    try:
        svc.limpiar_temporales_usuario(ctx["base_empresa"], ctx["id_usuario"])
    except Exception as e:
        logger.warning("Error al limpiar temporales: %s", e)
    return JsonResponse({"ok": True})


@tiene_permiso("stock.inventario_fisico.contar")
@require_http_methods(["GET"])
def api_conteo_prefetch(request):
    """GET: catálogo ciego para conteo offline."""
    ctx, err = _session_context(request)
    if err:
        return err
    try:
        id_campana = int(request.GET.get("id_campana", 0))
        id_deposito = int(request.GET.get("id_deposito", 0))
    except (TypeError, ValueError):
        return JsonResponse({"error": "Parámetros id_campana e id_deposito obligatorios."}, status=400)
    if not id_campana or not id_deposito:
        return JsonResponse({"error": "Parámetros id_campana e id_deposito obligatorios."}, status=400)

    from stock.services.inventario_fisico import prefetch_catalogo_ciego

    ok, payload = prefetch_catalogo_ciego(
        ctx["base_empresa"],
        id_campana,
        id_deposito,
        ctx["id_usuario"],
    )
    if not ok:
        return JsonResponse({"error": payload.get("error", "Prefetch no disponible.")}, status=400)
    return JsonResponse(payload)


@tiene_permiso("stock.inventario_fisico.contar")
@require_http_methods(["GET"])
def api_conteo_registrados(request):
    """GET: artículos ya contados del depósito (ciego, para control del operario)."""
    ctx, err = _session_context(request)
    if err:
        return err
    try:
        id_campana = int(request.GET.get("id_campana", 0))
        id_deposito = int(request.GET.get("id_deposito", 0))
    except (TypeError, ValueError):
        return JsonResponse({"error": "Parámetros id_campana e id_deposito obligatorios."}, status=400)
    if not id_campana or not id_deposito:
        return JsonResponse({"error": "Parámetros id_campana e id_deposito obligatorios."}, status=400)

    from stock.services.inventario_fisico import listar_conteos_registrados_ciego

    ok, payload = listar_conteos_registrados_ciego(
        ctx["base_empresa"],
        id_campana,
        id_deposito,
        ctx["id_usuario"],
    )
    if not ok:
        return JsonResponse({"error": payload.get("error", "Registro no disponible.")}, status=400)
    return JsonResponse(payload)


@tiene_permiso("stock.inventario_fisico.contar")
@require_http_methods(["POST"])
def api_conteo_sync(request):
    """POST: sync batch de eventos de conteo."""
    ctx, err = _session_context(request)
    if err:
        return err
    try:
        data = json.loads(request.body) if request.body else {}
    except json.JSONDecodeError:
        return JsonResponse({"error": "JSON inválido."}, status=400)

    try:
        id_campana = int(data.get("id_campana", 0))
    except (TypeError, ValueError):
        return JsonResponse({"error": "id_campana inválido."}, status=400)
    if not id_campana:
        return JsonResponse({"error": "id_campana obligatorio."}, status=400)

    eventos = data.get("eventos") or data.get("events") or []
    if not isinstance(eventos, list):
        return JsonResponse({"error": "eventos debe ser una lista."}, status=400)

    from stock.services.inventario_fisico import sync_eventos

    resp = sync_eventos(ctx["base_empresa"], id_campana, eventos, ctx["id_usuario"])
    return JsonResponse(resp)


@tiene_permiso("stock.inventario_fisico.autorizar")
@require_http_methods(["POST"])
def api_campana_autorizar(request, id_campana):
    """POST: autorizar campaña, aplicar MSTOCK y transicionar a Aplicado."""
    ctx, err = _session_context(request)
    if err:
        return err
    try:
        data = json.loads(request.body) if request.body else {}
    except json.JSONDecodeError:
        return JsonResponse({"error": "JSON inválido."}, status=400)

    pendientes = data.get("pendientes_cliente") or data.get("cola_pendiente_cliente") or 0
    try:
        pendientes_cliente = max(int(pendientes), 0)
    except (TypeError, ValueError):
        return JsonResponse({"error": "pendientes_cliente inválido."}, status=400)

    from stock.services.inventario_fisico import autorizar_y_aplicar_campana

    ok, result = autorizar_y_aplicar_campana(
        ctx["base_empresa"],
        id_campana,
        id_usuario=ctx["id_usuario"],
        id_puesto=ctx.get("id_puesto"),
        pendientes_cliente=pendientes_cliente,
        id_punto_venta=ctx.get("id_punto_venta") or 1,
    )
    if not ok:
        status = 409 if result.get("bloqueado") else 400
        return JsonResponse(result, status=status)
    return JsonResponse({
        "ok": True,
        "id_campana": id_campana,
        "estado": result.get("estado"),
        "movimientos_mstock": result.get("movimientos_mstock", 0),
        "lineas_ajustadas": result.get("lineas_ajustadas", 0),
        "codigo_movimiento": result.get("codigo_movimiento"),
        "mensaje": "Campaña aplicada. Ajustes MSTOCK generados.",
    })


@tiene_permiso("stock.inventario_fisico.gestionar")
@require_http_methods(["POST"])
def api_campana_ajuste_recalcular(request, id_campana):
    """POST: recalcular ajustes post-snapshot. Body opcional: {pisar_overrides: bool}."""
    ctx, err = _session_context(request)
    if err:
        return err
    try:
        data = json.loads(request.body) if request.body else {}
    except json.JSONDecodeError:
        return JsonResponse({"error": "JSON inválido."}, status=400)

    pisar = data.get("pisar_overrides") is True or data.get("pisar_overrides") == "true"

    from stock.services.inventario_fisico import recalcular_ajuste_post_snapshot

    ok, result = recalcular_ajuste_post_snapshot(
        ctx["base_empresa"],
        id_campana,
        id_usuario=ctx["id_usuario"],
        pisar_overrides=pisar,
    )
    if not ok:
        return JsonResponse({"error": result.get("error", "No se pudo recalcular.")}, status=400)
    if result.get("omitido"):
        return JsonResponse({
            "ok": True,
            "omitido": True,
            "mensaje": "La campaña está en estado final; no se recalculó.",
        })
    return JsonResponse({
        "ok": True,
        "lineas_actualizadas": result.get("lineas_actualizadas", 0),
        "overrides_pisados": result.get("overrides_pisados", 0),
        "mensaje": "Ajustes post-snapshot actualizados.",
    })


@tiene_permiso("stock.inventario_fisico.gestionar")
@require_http_methods(["POST", "DELETE"])
def api_campana_linea_ajuste(request, id_campana, id_linea):
    """POST: guardar override manual. DELETE: quitar override."""
    ctx, err = _session_context(request)
    if err:
        return err

    from stock.services.inventario_fisico import guardar_override_ajuste, quitar_override_ajuste

    if request.method == "DELETE":
        ok, result = quitar_override_ajuste(
            ctx["base_empresa"],
            id_campana,
            id_linea,
            ctx["id_usuario"],
        )
    else:
        try:
            data = json.loads(request.body) if request.body else {}
        except json.JSONDecodeError:
            return JsonResponse({"error": "JSON inválido."}, status=400)
        valor = data.get("ajuste_manual")
        if valor is None:
            return JsonResponse({"error": "Debe indicar ajuste_manual."}, status=400)
        ok, result = guardar_override_ajuste(
            ctx["base_empresa"],
            id_campana,
            id_linea,
            valor,
            ctx["id_usuario"],
        )

    if not ok:
        return JsonResponse({"error": result.get("error", "Operación no disponible.")}, status=400)

    def _dec(val):
        if val is None:
            return None
        return str(val)

    payload = {"ok": True, "id_linea": result.get("id_linea", id_linea)}
    if "ajuste_manual" in result:
        payload["ajuste_manual"] = _dec(result.get("ajuste_manual"))
    if "diferencia_real" in result:
        payload["diferencia_real"] = _dec(result.get("diferencia_real"))
    if result.get("sin_override"):
        payload["sin_override"] = True
    payload["mensaje"] = "Override guardado." if request.method == "POST" else "Override quitado."
    return JsonResponse(payload)


@tiene_permiso("stock.inventario_fisico.gestionar")
@require_http_methods(["POST"])
def api_campana_marcar_no_contados_cero(request, id_campana):
    """POST: marcar masivamente Contado=0 en líneas sin contar (toda la campaña)."""
    ctx, err = _session_context(request)
    if err:
        return err

    from stock.services.inventario_fisico import marcar_no_contados_como_cero

    ok, result = marcar_no_contados_como_cero(
        ctx["base_empresa"],
        id_campana,
        ctx["id_usuario"],
    )
    if not ok:
        return JsonResponse(
            {"error": result.get("error", "No se pudo marcar contado cero.")},
            status=400,
        )
    return JsonResponse(
        {
            "ok": True,
            "lineas_marcadas": result.get("lineas_marcadas", 0),
            "lineas_con_snap_ne0": result.get("lineas_con_snap_ne0", 0),
            "lineas_con_mov_post": result.get("lineas_con_mov_post", 0),
            "mensaje": result.get("mensaje", ""),
            "advertencia": result.get("advertencia"),
        }
    )


@tiene_permiso("stock.inventario_fisico.gestionar")
@require_http_methods(["GET"])
def api_campana_linea_movimientos(request, id_campana, id_linea):
    """GET: desglose de movimientos post-snapshot para una línea."""
    ctx, err = _session_context(request)
    if err:
        return err

    from stock.services.inventario_fisico import obtener_linea_analizador, obtener_desglose_movimientos_linea

    linea = obtener_linea_analizador(ctx["base_empresa"], id_campana, id_linea)
    if not linea:
        return JsonResponse({"error": "Línea no encontrada en la campaña."}, status=404)

    desglose = obtener_desglose_movimientos_linea(
        ctx["base_empresa"],
        id_campana,
        linea["id_articulo"],
        linea["id_deposito"],
        linea.get("cantidad_contada"),
    )

    def _mov_json(m):
        return {
            "fecha_control": m.get("fecha_control"),
            "comprobante": m.get("comprobante"),
            "que_hizo": m.get("que_hizo"),
            "entrada": str(m.get("entrada", 0)),
            "salida": str(m.get("salida", 0)),
            "neto": str(m.get("neto", 0)),
            "motivo": m.get("motivo"),
            "nro": m.get("nro"),
            "detalle": m.get("detalle"),
            "fase": m.get("fase"),
        }

    escenario = desglose.get("escenario") or {}

    return JsonResponse({
        "ok": True,
        "id_linea": id_linea,
        "t_conteo": desglose.get("t_conteo_fmt") or "",
        "neto_hasta_conteo": str(desglose.get("neto_hasta_conteo", 0)),
        "neto_post_conteo": str(desglose.get("neto_post_conteo", 0)),
        "movimientos_post_conteo_omitidos": desglose.get("movimientos_post_conteo_omitidos", 0),
        "mstock_cierre_omitidos": desglose.get("mstock_cierre_omitidos", 0),
        "escenario_antes": escenario.get("escenario_antes"),
        "escenario_despues": escenario.get("escenario_despues"),
        "escenario_antes_etiqueta": escenario.get("escenario_antes_etiqueta"),
        "escenario_despues_etiqueta": escenario.get("escenario_despues_etiqueta"),
        "movimientos": [_mov_json(m) for m in desglose.get("movimientos_hasta_conteo", [])],
    })
