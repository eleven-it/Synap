import test from 'node:test';
import assert from 'node:assert/strict';

let crearApp;
globalThis.window = {
  Alpine: { data(nombre, factory) { if (nombre === 'pedidoMasivoApp') crearApp = factory; } },
};
globalThis.document = { addEventListener() {}, querySelector() { return null; } };
await import('../static/ecom/js/pedido_masivo_app.mjs');

function appMasivo() {
  const app = crearApp();
  app.modoSimple = false;
  app.draftId = 17;
  app.draftEstado = 'borrador';
  app.idCliente = 88;
  app.sucursales = [{ id_cliente_domicilio: 10 }, { id_cliente_domicilio: 20 }];
  app.urls = { articulos: '/articulos', celda: '/celda', confirmar: '/confirmar' };
  app.$nextTick = (fn) => fn?.();
  app.mostrarAviso = () => {};
  return app;
}

test('pedido masivo abre catálogo acotado y agrega selección a la matriz', async () => {
  const app = appMasivo();
  let consulta;
  app._fetchArticulos = async (args) => { consulta = args; };
  await app.abrirCatalogoMasivo();
  assert.equal(app.catalogoMasivoAbierto, true);
  assert.deepEqual(consulta, { q: '', todos: true, tam: 24 });
  assert.deepEqual(app.articulos, []);

  app.articulosBusqueda = [
    { id_articulo: 1, nombre: 'Media', precio_unitario_neto: 100, alicuota_iva: 21 },
    { id_articulo: 2, nombre: 'Boxer', precio_unitario_neto: 200, alicuota_iva: 21 },
  ];
  app.toggleSeleccionArticulo(app.articulosBusqueda[0]);
  app.toggleSeleccionArticulo(app.articulosBusqueda[1]);
  app.focusPrimeraCantidad = () => {};
  app.cerrarPanelArt = () => {};
  await app.agregarSeleccionados();
  assert.deepEqual(app.articulos.map((a) => a.id_articulo), [1, 2]);
  assert.equal(app.catalogoMasivoAbierto, false);
  assert.equal(app.cantidadSeleccionados, 0);
});

test('volver sin agregar descarta los tildados del buscador masivo', () => {
  const app = appMasivo();
  app.catalogoMasivoAbierto = true;
  app.cerrarPanelArt = () => {};
  app.toggleSeleccionArticulo({ id_articulo: 7, nombre: 'Media roja' });
  assert.equal(app.cantidadSeleccionados, 1);
  app.cerrarCatalogoMasivo();
  assert.equal(app.catalogoMasivoAbierto, false);
  assert.equal(app.cantidadSeleccionados, 0);
  assert.deepEqual(app.articulos, []);
});

test('los tildados en el buscador de escritorio se agregan aunque el desplegable se cierre', async () => {
  const app = appMasivo();
  app.panelArt = true;
  app.articulosBusqueda = [
    { id_articulo: 11, nombre: 'Media azul', precio_unitario_neto: 100 },
    { id_articulo: 12, nombre: 'Media negra', precio_unitario_neto: 100 },
  ];
  app.focusPrimeraCantidad = () => {};
  app.cerrarPanelArt = () => { app.panelArt = false; };
  app.toggleSeleccionArticulo(app.articulosBusqueda[0]);
  app.toggleSeleccionArticulo(app.articulosBusqueda[1]);
  app.cerrarPanelArt();
  assert.equal(app.cantidadSeleccionados, 2);
  await app.agregarSeleccionados();
  assert.deepEqual(app.articulos.map((art) => art.id_articulo), [11, 12]);
  assert.equal(app.cantidadSeleccionados, 0);
});

test('todas las sucursales se ven por defecto y ocultar una con carga no borra cantidades', () => {
  const app = appMasivo();
  assert.deepEqual(app.sucursalesVisibles.map((s) => s.id_cliente_domicilio), [10, 20]);
  assert.equal(app.cambiarSucursalVisible(20, false), true);
  assert.deepEqual(app.sucursalesVisibles.map((s) => s.id_cliente_domicilio), [10]);
  app.mostrarTodasSucursales();
  app.celdas = { '1:20': '3' };
  assert.equal(app.cambiarSucursalVisible(20, false), true);
  assert.deepEqual(app.sucursalesVisibles.map((s) => s.id_cliente_domicilio), [10]);
  assert.deepEqual(app.sucursalesConCargaOcultas.map((s) => s.id_cliente_domicilio), [20]);
  assert.equal(app.celdas['1:20'], '3');
  assert.equal(app.puedeConfirmar, false);
  app.guardadosPendientes = 1;
  assert.equal(app.cambiarSucursalVisible(10, false), true);
  assert.equal(app.sucursalesVisibles.length, 0);
});

test('deseleccionar todas oculta incluso las sucursales con carga y permite restaurarlas', () => {
  const app = appMasivo();
  assert.equal(app.deseleccionarTodasSucursales(), true);
  assert.equal(app.sucursalesVisibles.length, 0);
  assert.equal(app.puedeConfirmar, false);
  app.mostrarTodasSucursales();
  app.celdas = { '1:20': '3' };
  assert.equal(app.deseleccionarTodasSucursales(), true);
  assert.equal(app.sucursalesVisibles.length, 0);
  assert.equal(app.celdas['1:20'], '3');
  assert.equal(app.cambiarSucursalVisible(20, true), true);
  assert.deepEqual(app.sucursalesVisibles.map((s) => s.id_cliente_domicilio), [20]);
  app.guardadosPendientes = 1;
  assert.equal(app.deseleccionarTodasSucursales(), true);
  assert.equal(app.sucursalesVisibles.length, 0);
});

test('tras deseleccionar todas, alternar una sucursal la muestra y vuelve a ocultarla', () => {
  const app = appMasivo();
  app.deseleccionarTodasSucursales();
  assert.equal(app.alternarSucursalVisible(20), true);
  assert.deepEqual(app.sucursalesVisibles.map((s) => s.id_cliente_domicilio), [20]);
  assert.equal(app.alternarSucursalVisible(20), true);
  assert.equal(app.sucursalesVisibles.length, 0);
  app.mostrarTodasSucursales();
  assert.deepEqual(app.sucursalesVisibles.map((s) => s.id_cliente_domicilio), [10, 20]);
});

test('ver todos carga la marca elegida y la búsqueda rápida conserva su listado completo', async () => {
  const app = appMasivo();
  app.marcaFiltro = '12';
  const consultas = [];
  app._fetchArticulos = async (args) => { consultas.push(args); };
  await app.listarCatalogoCompleto();
  assert.equal(app.qArt, '');
  assert.equal(app.vistaCatalogoSimple, 'lista');
  assert.deepEqual(consultas.pop(), { q: '', todos: true, tam: 5000 });
  app.catalogoMasivoAbierto = false;
  await app.listarTodosArticulos();
  assert.deepEqual(consultas.pop(), { q: '', todos: true, tam: 5000 });
});

test('el catálogo completo envía la marca al servidor y permite tildar varios artículos', async () => {
  const app = appMasivo();
  app.marcaFiltro = '12';
  app.catalogoMasivoAbierto = true;
  app.abrirPanelArt = () => {};
  let urlConsultada = '';
  app.getJson = async (url) => {
    urlConsultada = url;
    return { ok: true, items: [
      { id_articulo: 1, nombre: 'Media A' },
      { id_articulo: 2, nombre: 'Media B' },
    ] };
  };
  await app.listarCatalogoCompleto();
  assert.match(urlConsultada, /tam=5000/);
  assert.match(urlConsultada, /todos=1/);
  assert.match(urlConsultada, /marca_id=12/);
  app.toggleSeleccionArticulo(app.articulosBusqueda[0]);
  app.toggleSeleccionArticulo(app.articulosBusqueda[1]);
  assert.equal(app.cantidadSeleccionados, 2);
});

test('una sucursal con carga oculta impide confirmar por la API', async () => {
  const app = appMasivo();
  app.celdas = { '1:20': '3' };
  app.cambiarSucursalVisible(20, false);
  let envio = false;
  app.postJson = async () => { envio = true; };
  await app.confirmarLote();
  assert.equal(envio, false);
});

test('pedido masivo guarda por sucursal y bloquea confirmación hasta terminar', async () => {
  const app = appMasivo();
  app.articulos = [{ id_articulo: 1, multiplo_empaque: 1 }];
  app.marcarTotalesEstimados = () => {};
  app.flashGuardado = () => {};
  const guardados = [];
  let responder;
  app.postJson = async (url, body) => {
    guardados.push([url, body]);
    if (body.id_cliente_domicilio === 10) {
      return await new Promise((resolve) => { responder = resolve; });
    }
    return { data: { ok: true, celda: { cantidad_packs: body.cantidad_packs } } };
  };
  const primero = app.onCelda(1, 10, '2');
  assert.equal(app.puedeConfirmar, false);
  const segundo = await app.onCelda(1, 20, '3');
  assert.equal(segundo, true);
  responder({ data: { ok: true, celda: { cantidad_packs: '2' } } });
  assert.equal(await primero, true);
  assert.equal(app.puedeConfirmar, true);
  assert.deepEqual(guardados.map(([, body]) => [body.id_articulo, body.id_cliente_domicilio, body.cantidad_packs]), [
    [1, 10, '2'], [1, 20, '3'],
  ]);
  assert.deepEqual(app.celdas, { '1:10': '2', '1:20': '3' });
});

test('pedido masivo restaura la cantidad anterior si falla el guardado', async () => {
  const app = appMasivo();
  app.articulos = [{ id_articulo: 1, multiplo_empaque: 1 }];
  app.celdas = { '1:10': '2' };
  app.marcarTotalesEstimados = () => {};
  app.postJson = async () => { throw new Error('sin conexión'); };
  assert.equal(await app.onCelda(1, 10, '5'), false);
  assert.equal(app.celdas['1:10'], '2');
  assert.equal(app.guardadosPendientes, 0);
});

test('pedido masivo no confirma mientras guarda precio y revierte un error', async () => {
  const app = appMasivo();
  app.puedeEditarPrecioLinea = true;
  app.articulos = [{ id_articulo: 1, precio_unitario_neto: 100 }];
  app.urls.precio_fila = '/precio';
  app.marcarTotalesEstimados = () => {};
  let responder;
  app.postJson = async () => await new Promise((resolve) => { responder = resolve; });
  const pendiente = app.onPrecioFila(1, '150');
  assert.equal(app.puedeConfirmar, false);
  responder({ data: { ok: false, error: 'Precio rechazado' } });
  await pendiente;
  assert.equal(app.articulos[0].precio_unitario_neto, 100);
  assert.equal(app.guardadosPendientes, 0);
  assert.equal(app.puedeConfirmar, true);
});
