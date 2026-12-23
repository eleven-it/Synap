from django.urls import path

from . import views, control_entrada_movil_views, circuito_compra_movil_views

app_name = "compras"

urlpatterns = [
    path("circuito/", circuito_compra_movil_views.bandeja, name="circuito_bandeja"),
    path("circuito/nuevo/", circuito_compra_movil_views.nuevo, name="circuito_nuevo"),
    path("circuito/buscar/", circuito_compra_movil_views.buscar, name="circuito_buscar"),
    path("circuito/presupuesto/<int:codigo_presupuesto>/emitir-oc/", circuito_compra_movil_views.convertir, name="circuito_convertir"),
    path("control-entrada/", control_entrada_movil_views.controles, name="control_entrada_lista"),
    path("control-entrada/<int:id_control>/", control_entrada_movil_views.control_detalle, name="control_entrada_detalle"),
    path("control-entrada/<int:id_control>/confirmar/", control_entrada_movil_views.confirmar_control, name="control_entrada_confirmar"),
    path("facturacion/", views.factura_compra, name="factura_compra"),
    path("remito-compra/", views.remito_compra_form, name="remito_compra_form"),
    path("remito-compra/eliminar-renglon/", views.eliminar_renglon, name="eliminar_renglon"),
    path("remito-compra/añadir-renglon/", views.añadir_renglon, name="añadir_renglon"),
    path("remito-compra/lista-comp/", views.lista_comp_remito, name="lista_comp_remito"),
    # Hub comprobantes de compra (CargaComprobantesP.frm) — bajo menú Stock
    path("comprobantes-proveedor/", views.hub_comprobantes_proveedor, name="hub_comprobantes"),
    path("comprobantes-proveedor/factura/<int:codigo_proveedor>/", views.factura_compra_form, name="factura_compra_form"),
    path("comprobantes-proveedor/orden-pago/<int:codigo_proveedor>/<str:tipo>/", views.orden_pago_form, name="orden_pago_form"),
    path("comprobantes-proveedor/nota-credito/<int:codigo_proveedor>/<str:tipo>/", views.nota_credito_form, name="nota_credito_form"),
    path("comprobantes-proveedor/nota-debito/<int:codigo_proveedor>/", views.nota_debito_form, name="nota_debito_form"),
    path("comprobantes-proveedor/ctacte/<int:codigo_proveedor>/", views.ctacte_proveedor, name="ctacte_proveedor"),
    path("comprobantes-proveedor/imputacion/<int:codigo_proveedor>/", views.imputacion_form, name="imputacion_form"),
    path("comprobantes-proveedor/desimputacion/<int:codigo_proveedor>/", views.desimputacion_form, name="desimputacion_form"),
]
