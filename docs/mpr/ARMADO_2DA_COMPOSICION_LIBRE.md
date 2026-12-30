# Armado 2da con composición libre (tablero)

Fecha: 30/12/2026. Pantalla: `/mpr/armado/?modo=2da&vista=tablero`.

## Contexto

En BestSox la segunda que sale de Control de calidad entra al depósito 4 «Segunda selección»
como pares sueltos (`tipo_art_fab = Fabricado`). Al 30/12/2026 hay 29.834 pares en 389 artículos
y nunca se registró un Armado 2da (`mpr_armado_lote` solo tiene modo `1ra`). Los packs de segunda
que existen físicamente se armaron a mano.

La composición libre existía en la vista POS/carrito (`armado_surtido.html`). El 31/07/2026
(`96622d2a`, «deprecar Armado POS; solo vista tablero») esa vista se dejó de servir y la
composición libre quedó «pendiente en tablero»: las filas sin BOM mostraban «Libre» sin campo
de cantidad. No se deprecó por un defecto de la composición libre, sino por unificar la UI en la
grilla. Esta implementación la trae **dentro del tablero**, sin reactivar el POS ni el carrito.

## Qué cambia

- En la grilla de Armado 2da cada pack tiene el botón **Componer**, que abre un modal Synap
  (sin `alert`/`confirm`/`prompt`).
- En el modal se indica la cantidad de packs y se agregan los pares sueltos (artículos
  `Fabricado` con saldo > 0 en el depósito 4) con los pares por pack.
- El modal muestra el total de pares por pack y los pares sueltos a descontar, y avisa si falta
  saldo o si la suma no coincide con la presentación.
- Packs elegibles: `tipo_art_fab = 'Fabricado 2da'` **o** `Terminado`/`Tercero` cuyo nombre
  termina en «2da». En BestSox ese sufijo lo tienen exactamente los 76 packs de segunda
  (20 Fabricado 2da, 42 Terminado, 14 Tercero) y ningún otro artículo.
- Origen y destino quedan fijos en el servidor: depósito 4 → depósito Terminado (6), igual que
  antes. El POST del modal manda `composicion_libre_2da=1` y el servidor ignora depósitos enviados.

## Validaciones (servidor)

1. Reglas comunes del lote (packs únicos, componentes no repetidos, origen ≠ destino).
2. El pack debe ser elegible para Armado 2da (criterio de arriba).
3. Cada componente debe ser `Fabricado` (par suelto).
4. Si la presentación se deduce del nombre del pack (`1P`, `2P`, `3P`, `2U`…), la suma de pares
   por pack debe ser igual a esa presentación. Si no se puede deducir, no se bloquea; el modal
   igual muestra el total.
5. Saldo suficiente en el depósito de origen. La salida del componente bloquea la fila
   (`SELECT … FOR UPDATE`) y ahora vuelve a controlar el saldo con la fila bloqueada, para que
   dos armados simultáneos no dejen saldo negativo. Este control está en el núcleo compartido
   con Armado 1ra: solo rechaza cuando el saldo bloqueado ya es insuficiente.

## Trazabilidad

Se reutiliza `ejecutar_lote_armado`: lote en `mpr_armado_lote` (modo `2da`), movimiento MSTOCK
«Armado» con `movimiento_stock.detalle`, salidas de componentes del depósito 4, entrada del pack
en el destino, y composición guardada en `mpr_armado_surtido_movimiento` / `_linea`.
La anulación de lote existente sigue disponible por backend.

## Pendiente de decisión

El destino sigue siendo el depósito Terminado (6). Físicamente los packs de segunda quedan en el
sector de segunda selección. Si deben quedar en el depósito 4, hay que decidirlo antes de usar la
pantalla en forma masiva: hoy el armado exige origen ≠ destino, así que dejarlos en el 4
requeriría un cambio adicional.

## Limitación de datos

Hay 200 artículos del depósito 4 (5.404 pares) sin pack de 2da en Synap, y 2 más (164 pares)
cuyo pack existe solo en otro talle. Para armarlos hace falta crear el artículo de pack de 2da;
este cambio no crea artículos.
