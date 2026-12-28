from django.urls import path

from . import views
from . import api_views
from . import mobile_views
from . import prep_cajas_views
from . import articulo_actualizacion_views

app_name = "stock"

urlpatterns = [
    path("articulos/actualizacion-rapida/", articulo_actualizacion_views.pagina, name="articulo_actualizacion"),
    path("articulos/actualizacion-rapida/buscar/", articulo_actualizacion_views.buscar, name="articulo_actualizacion_buscar"),
    path("articulos/actualizacion-rapida/<int:id_articulo>/", articulo_actualizacion_views.ficha, name="articulo_actualizacion_ficha"),
    path("articulos/foto/<int:id_foto>/", articulo_actualizacion_views.foto, name="articulo_actualizacion_foto"),
    path("preparacion-cajas/", prep_cajas_views.pagina, name="prep_cajas"),
    path("api/preparacion-cajas/buscar/", prep_cajas_views.buscar, name="prep_cajas_buscar"),
    path("api/preparacion-cajas/<int:codigo_prep>/", prep_cajas_views.estado, name="prep_cajas_estado"),
    path("api/preparacion-cajas/<int:codigo_prep>/abrir/", prep_cajas_views.abrir, name="prep_cajas_abrir"),
    path("api/preparacion-cajas/<int:codigo_prep>/lectura/", prep_cajas_views.lectura, name="prep_cajas_lectura"),
    path("api/preparacion-cajas/<int:codigo_prep>/accion/", prep_cajas_views.accion, name="prep_cajas_accion"),
    path("api/preparacion-cajas/<int:codigo_prep>/reserva/", prep_cajas_views.reserva, name="prep_cajas_reserva"),
    path("manual/", views.manual_usuario_view, name="manual_usuario"),
    path("ingreso-movimiento/", views.alta_movimiento_view, name="alta_movimiento"),
    path("transferencias/", views.transferencias_pendientes_view, name="transferencias_pendientes"),
    path("transferencias/<int:id_transferencia>/", views.transferencia_recepcion_view, name="transferencia_recepcion"),
    path("pedido-interno/", views.pedido_interno_lista_view, name="pedido_interno_lista"),
    path("pedido-interno/nuevo/", views.pedido_interno_nuevo_view, name="pedido_interno_nuevo"),
    path("api/pedido-interno/crear/", api_views.api_pedido_interno_crear, name="api_pedido_interno_crear"),
    path("api/pedido-interno/presentacion/", api_views.api_pedido_interno_presentacion, name="api_pedido_interno_presentacion"),
    path("movimientos/", views.visualiza_movimientos_view, name="visualiza_movimientos"),
    path("movimientos/<int:codigo_movimiento>/", views.detalle_movimiento_view, name="detalle_movimiento"),
    path("movimientos/<int:codigo_movimiento>/pdf/", views.movimiento_pdf_view, name="movimiento_pdf"),
    path("referencias/", views.ref_movstock_list_view, name="ref_movstock_list"),
    path("referencias/nueva/", views.ref_movstock_create_view, name="ref_movstock_create"),
    path("referencias/<int:pk>/editar/", views.ref_movstock_edit_view, name="ref_movstock_edit"),
    path("inventario/", views.inventario_view, name="inventario"),
    path("inventario-fisico/", views.inventario_fisico_list_view, name="inventario_fisico_list"),
    path("inventario-fisico/nueva/", views.inventario_fisico_crear_view, name="inventario_fisico_crear"),
    path(
        "inventario-fisico/<int:id_campana>/monitor/",
        views.inventario_fisico_monitor_view,
        name="inventario_fisico_monitor",
    ),
    path(
        "inventario-fisico/<int:id_campana>/analizador/",
        views.inventario_fisico_analizador_view,
        name="inventario_fisico_analizador",
    ),
    path(
        "inventario-fisico/<int:id_campana>/exportar/",
        views.inventario_fisico_export_xlsx_view,
        name="inventario_fisico_export_xlsx",
    ),
    path(
        "inventario-fisico/<int:id_campana>/linea/<int:id_linea>/",
        views.inventario_fisico_linea_view,
        name="inventario_fisico_linea",
    ),
    path("conteo/", mobile_views.conteo_mis_view, name="conteo_mis"),
    path("conteo/<int:id_campana>/", mobile_views.conteo_campana_view, name="conteo_campana"),
    path("consulta-avanzada/", views.consulta_avanzada_view, name="consulta_avanzada"),
    # API para formulario Ingreso Mov. Stock
    path("api/inventario/articulos/", api_views.api_inventario_articulos, name="api_inventario_articulos"),
    path("api/ingreso/datos-iniciales/", api_views.api_ingreso_datos_iniciales, name="api_ingreso_datos"),
    path("api/ingreso/articulos/", api_views.api_ingreso_articulos, name="api_ingreso_articulos"),
    path("api/ingreso/articulos-por-codigo/", api_views.api_ingreso_articulos_por_codigo, name="api_ingreso_articulos_por_codigo"),
    path("api/ingreso/lotes-articulo/", api_views.api_ingreso_lotes_articulo, name="api_ingreso_lotes_articulo"),
    path("api/ingreso/saldo/", api_views.api_ingreso_saldo, name="api_ingreso_saldo"),
    path("api/ingreso/renglones/", api_views.api_ingreso_renglones, name="api_ingreso_renglones"),
    path("api/ingreso/renglones/add/", api_views.api_ingreso_renglon_add, name="api_ingreso_renglon_add"),
    path(
        "api/ingreso/renglones/sincronizar-depositos/",
        api_views.api_ingreso_renglones_sincronizar_depositos,
        name="api_ingreso_renglones_sincronizar_depositos",
    ),
    path("api/ingreso/renglones/<int:orden>/remove/", api_views.api_ingreso_renglon_remove, name="api_ingreso_renglon_remove"),
    path("api/ingreso/renglones/<int:orden>/", api_views.api_ingreso_renglon_update, name="api_ingreso_renglon_update"),
    path("api/ingreso/pedidos-pendientes/", api_views.api_ingreso_pedidos_pendientes, name="api_ingreso_pedidos_pendientes"),
    path("api/ingreso/importar-pedi/", api_views.api_ingreso_importar_pedi, name="api_ingreso_importar_pedi"),
    path("api/ingreso/proyectos/", api_views.api_ingreso_proyectos, name="api_ingreso_proyectos"),
    path("api/ingreso/series-renglon/", api_views.api_ingreso_series_renglon, name="api_ingreso_series_renglon"),
    path("api/ingreso/series-disponibles/", api_views.api_ingreso_series_disponibles, name="api_ingreso_series_disponibles"),
    path("api/ingreso/serie-add/", api_views.api_ingreso_serie_add, name="api_ingreso_serie_add"),
    path("api/ingreso/serie-remove/", api_views.api_ingreso_serie_remove, name="api_ingreso_serie_remove"),
    path("api/ingreso/confirmar/", api_views.api_ingreso_confirmar, name="api_ingreso_confirmar"),
    path("api/ingreso/limpiar-temporales/", api_views.api_ingreso_limpiar_temporales, name="api_ingreso_limpiar_temporales"),
    # API inventario físico / conteo (stubs Fase 1)
    path("api/conteo/prefetch/", api_views.api_conteo_prefetch, name="api_conteo_prefetch"),
    path("api/conteo/registrados/", api_views.api_conteo_registrados, name="api_conteo_registrados"),
    path("api/conteo/sync/", api_views.api_conteo_sync, name="api_conteo_sync"),
    path("api/campana/<int:id_campana>/autorizar/", api_views.api_campana_autorizar, name="api_campana_autorizar"),
    path(
        "api/campana/<int:id_campana>/ajuste/recalcular/",
        api_views.api_campana_ajuste_recalcular,
        name="api_campana_ajuste_recalcular",
    ),
    path(
        "api/campana/<int:id_campana>/linea/<int:id_linea>/ajuste/",
        api_views.api_campana_linea_ajuste,
        name="api_campana_linea_ajuste",
    ),
    path(
        "api/campana/<int:id_campana>/marcar-no-contados-cero/",
        api_views.api_campana_marcar_no_contados_cero,
        name="api_campana_marcar_no_contados_cero",
    ),
    path(
        "api/campana/<int:id_campana>/linea/<int:id_linea>/movimientos/",
        api_views.api_campana_linea_movimientos,
        name="api_campana_linea_movimientos",
    ),
]
