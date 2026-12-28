# Circuito móvil de compras — prueba Angelita

Flujo: **Presupuesto de compra → Orden de compra → Control de entrada → Remito de compra**. El presupuesto no altera stock. La OC registra el pendiente al proveedor. Las lecturas del control tampoco alteran stock. Confirmar el remito registra el comprobante, actualiza el pendiente y suma únicamente las unidades recibidas al depósito de la OC en una transacción.

## Acceso y permisos

- **Presupuestos y órdenes:** menú Compras, permiso `compras.ver`. Crear presupuesto requiere `compras.crear`; emitir OC requiere también `compras.ordenes`.
- **Control de entrada:** menú Stock, permiso `compras.contar_entrada` y depósito asignado. Se admiten código de sistema, código manual y EAN de unidad, display o bulto, mediante teclado, lector o cámara compatible.
- **Confirmar remito:** permiso separado `compras.confirmar_entrada` y depósito receptor asignado. Una recepción parcial exige observación. Las lecturas y sus anulaciones conservan usuario y fecha.
- **Transferencia con recepción:** la pantalla de recepción admite lector, código interno o cámara. El primer código inicia el conteo desde cero; cada lectura suma la presentación correspondiente. Confirmar sigue requiriendo el permiso y depósito receptor del circuito de transferencias.
- El formulario tradicional de remito requiere `compras.crear`. El usuario `supervisor` conserva acceso total según el esquema de permisos de Synap.

Los permisos nuevos se crean con `python manage.py crear_roles_base --solo-permisos`. Asignar `compras.confirmar_entrada` al puesto responsable desde la administración de usuarios. **No usar `--forzar`** en roles existentes: recrearía roles personalizados. Las definiciones de roles nuevos incluyen `compras.ordenes` para Comprador y `compras.contar_entrada` para Almacén; los roles existentes deben actualizarse en la interfaz de permisos.

## Preparación de la prueba

En `~/Synap` de Angelita, con la rama de prueba recibida y la copia de seguridad habitual hecha:

```bash
git pull --ff-only
docker compose up -d --build
docker exec Synap_app python manage.py check
docker exec Synap_app python manage.py crear_roles_base --solo-permisos
```

Las tablas `synap_control_entrada_compra` y `synap_control_entrada_lectura` se crean al abrir el control por primera vez para cada empresa. La cuenta MySQL de Synap debe poder crearlas. No se ejecutan movimientos al instalar.

## Casos de aceptación

1. Crear PRE de un artículo con presentación bulto. Verificar que el stock y la reserva no cambian.
2. Convertir el PRE en OC. Verificar la reserva pendiente al proveedor y stock físico sin cambios.
3. Leer algunas unidades con EAN o código interno y confirmar un remito parcial. Verificar observación, usuario, remito, stock y pendiente.
4. Abrir un segundo control de la misma OC y recibir el resto. Confirmar que no queda pendiente y que dos remitos apuntan a la misma OC.
5. Intentar un código ajeno, cantidad superior al pendiente, una segunda confirmación, depósito distinto y serie duplicada. Deben rechazarse sin nuevo remito ni impacto de stock.
6. Probar lote, vencimiento y serie, además de cantidades decimales permitidas por la presentación.

El control móvil rechaza sobrantes sobre la OC. La resolución de un sobrante requiere corregir o ampliar la orden por el circuito autorizado; no se convierte automáticamente en stock. Las OC que abarcan varios depósitos deben emitirse en remitos separados. Para la prueba móvil se usa una OC por depósito.

## Verificación técnica local

Se ejecutó una prueba de integración con MySQL 5.7 aislado y datos sintéticos: PRE → OC → dos recepciones parciales, saldos, lote/serie, depósito y reversión por serie duplicada. Pasaron cuatro pruebas unitarias de compra y 14 de transferencia/pedido interno; `manage.py check` no detectó problemas con Redis y MySQL aislados. Esto valida el circuito implementado; la prueba con datos de Angelita sigue siendo necesaria para confirmar la compatibilidad con su esquema administraNET 411.
