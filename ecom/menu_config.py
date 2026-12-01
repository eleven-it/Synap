"""Configuración del menú lateral — portal mayoristapp (paridad cards PHP)."""

MENU_CONFIG = [
    {
        "name": "ecom",
        "label": "E-commerce",
        "icon": "shopping_cart",
        "module": "ecom",
        "permission": "ecom.ver",
        "children": [
            {
                "name": "ecom_hub",
                "label": "Portal mayorista",
                "url": "ecom:mayoristapp_hub",
                "permission": "ecom.ver",
            },
            {
                "name": "ecom_compra",
                "label": "Nuevo pedido",
                "url": "ecom:mayoristapp_pedido_masivo_sucursales",
                "permission": "ecom.pedidos.crear",
                "nivel_a": True,
                "deep_link": "/ecom/mayoristapp/pedido-masivo-sucursales/?modo=simple",
            },
            {
                "name": "ecom_pedidos",
                "label": "Pedidos",
                "url": "ecom:mayoristapp_pedidos_hub",
                "permission": "ecom.pedidos.ver",
                "nivel_a": True,
                "deep_link": "/ecom/mayoristapp/pedidos/",
            },
            {
                "name": "ecom_comprobantes_cartera",
                "label": "Comprobantes",
                "url": "ecom:mayoristapp_comprobantes_cartera",
                "permission": "ecom.comprobantes.ver",
            },
            {
                "name": "ecom_pedido_masivo",
                "label": "Pedido masivo",
                "url": "ecom:mayoristapp_pedido_masivo_sucursales",
                "permission": "ecom.pedido_masivo.usar",
                "nivel_a": True,
                "deep_link": "/ecom/mayoristapp/pedido-masivo-sucursales/",
            },
            {
                "name": "ecom_presupuestos",
                "label": "Presupuestos vendedor",
                "url": "ecom:mayoristapp_presupuestos_vendedor",
                "permission": "ecom.comprobantes.ver",
            },
            {
                "name": "ecom_remitos",
                "label": "Remitos",
                "url": "ecom:mayoristapp_listado_remitos",
                "permission": "ecom.comprobantes.ver",
            },
            {
                "name": "ecom_promociones",
                "label": "Promociones",
                "url": "ecom:mayoristapp_listado_promociones",
                "permission": "ecom.catalogo.ver",
            },
            {
                "name": "ecom_clientes",
                "label": "Clientes",
                "url": "ecom:mayoristapp_clientes",
                "permission": "ecom.clientes.ver",
                "nivel_a": True,
                "deep_link": "/ecom/mayoristapp/clientes/",
            },
            {
                "name": "ecom_cobranzas_cartera",
                "label": "Cobranzas de cartera",
                "url": "ecom:mayoristapp_cobranzas_cartera",
                "permission": "ecom.ctacte.ver",
            },
            {
                "name": "ecom_estado_pedidos",
                "label": "Preparación de pedidos",
                "url": "ecom:mayoristapp_estado_pedidos_preparacion",
                "permission": "ecom.logistica.ver",
            },
            {
                "name": "ecom_logistica_entregas",
                "label": "Entregas en ruta",
                "url": "logistica:entregas",
                "permission": "ecom.logistica.ver",
            },
            {
                "name": "ecom_credito_cola",
                "label": "Cola crédito Finanzas",
                "url": "ecom:credito_cola",
                "permission": "finance.credito.aprobar",
            },
            {
                "name": "ecom_credito_politicas",
                "label": "Políticas de crédito",
                "url": "ecom:credito_politicas",
                "permission": "finance.credito.configurar",
            },
            {
                "name": "ecom_credito_plantillas",
                "label": "Plantillas aviso crédito",
                "url": "ecom:credito_plantillas",
                "permission": "finance.credito.configurar",
            },
        ],
    },
]

