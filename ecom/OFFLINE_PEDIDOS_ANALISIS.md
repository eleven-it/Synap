# Pedidos de Best Sox sin conexión: análisis

Fecha: 29/11/2026. Estado: propuesta; el modo sin conexión para pedidos todavía no está implementado.

## Situación actual

- La plantilla Excel se puede descargar por marca, completar y volver a importar en un borrador de pedido. Desde la versión 6 muestra código, artículo, precio, marca y un enlace a la foto si existe. El importador acepta también las versiones anteriores. Esta es una alternativa manual si el archivo se descargó antes de perder la conexión, pero la importación exige volver a estar en línea.
- El service worker de Synap (`theme/static/sw.js`) conserva recursos estáticos y páginas visitadas, y muestra `/offline/` cuando falla una navegación. No conserva operaciones de pedido ni la base de clientes y artículos. Una página que abre sin conexión no significa que pueda guardar o confirmar pedidos.
- El conteo de inventario físico ya usa IndexedDB y una cola de sincronización (`theme/static/js/inv_fisico_offline.js`); sirve como referencia técnica, aunque sus reglas de negocio son distintas.

## Flujo propuesto para vendedores

1. Antes de salir, el vendedor abre Synap con Internet y descarga la cartera autorizada, las marcas y artículos vendibles, los precios vigentes, la configuración de pedido y, opcionalmente, miniaturas. La interfaz muestra cuándo se actualizaron esos datos y cuánto espacio ocupa la descarga. No se debe precargar indiscriminadamente el catálogo de otras carteras.
2. Sin Internet, el vendedor puede buscar entre esos clientes y artículos, crear o editar un **borrador local** y ver sus cantidades y subtotales estimados. Cada borrador muestra “Pendiente de sincronización”; no se le asigna número PED ni estado confirmado.
3. Al volver la conexión, Synap envía cada borrador con un identificador único de operación y la revisión del borrador de origen. El servidor vuelve a validar permisos de cartera y marca, cliente, artículo, precios, descuentos, múltiplos, stock y condiciones comerciales. Si cambió algún dato, presenta la diferencia para que el vendedor la revise antes de confirmar.
4. La confirmación y la generación de un PED ocurren solamente después de recibir la respuesta del servidor. Los reintentos de red con el mismo identificador no deben duplicar pedidos.

## Diseño técnico mínimo

- Guardar borradores y catálogos autorizados en IndexedDB, separados por base (Prueba/Producción), empresa y usuario. Asociar fecha de descarga, versión del catálogo y revisión del borrador. Evitar guardar contraseñas o tokens permanentes.
- Crear un endpoint de sincronización idempotente para pedidos, con clave de operación única por usuario y base, y respuesta explícita de éxito, conflicto o rechazo. Un conflicto no debe sobrescribir silenciosamente un pedido modificado en otro dispositivo.
- Mantener la cola local hasta recibir confirmación del servidor. Mostrar pendientes y errores, permitir reintento manual y bloquear confirmaciones repetidas mientras se sincroniza.
- Al cerrar sesión, cambiar de usuario/base o revocar permisos, limpiar los datos locales de esa identidad. Aplicar caducidad al catálogo y exigir actualización al recuperar Internet. Evaluar el riesgo de datos comerciales en dispositivos compartidos antes de habilitar almacenamiento local.
- Definir el alcance inicial en **pedido simple**. La matriz masiva y su Excel pueden permanecer como flujo de archivo hasta validar la sincronización del pedido simple.

## Pruebas de aceptación antes de habilitarlo

- Crear y editar un borrador local sin red; cerrar y reabrir el navegador; conservar el borrador sin crear un PED en servidor.
- Recuperar la red, sincronizar una vez y obtener exactamente un borrador remoto. Repetir la petición con la misma clave y comprobar que no duplica el pedido.
- Cambiar precio, cartera o artículo en servidor durante el corte y verificar que el vendedor vea el conflicto y que no se confirme automáticamente.
- Cambiar entre Prueba y Producción o entre usuarios y comprobar que no aparecen los datos de la otra identidad.
- Probar pérdida de red durante el envío, poco almacenamiento, expiración de sesión y uso en Android móvil.

La primera etapa recomendable es un prototipo de borrador local en Prueba, con sincronización y resolución de conflictos; después se evalúa habilitarlo a vendedores. Hasta entonces, la plantilla Excel previamente descargada sirve para capturar cantidades durante un corte, pero requiere conexión para importarlas.
