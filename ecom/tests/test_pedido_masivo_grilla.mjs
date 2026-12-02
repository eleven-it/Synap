import test from 'node:test';
import assert from 'node:assert/strict';

let crearApp;
globalThis.window = {
  Alpine: { data(nombre, factory) { if (nombre === 'pedidoMasivoApp') crearApp = factory; } },
};
globalThis.document = { addEventListener() {}, querySelector() { return null; }, querySelectorAll() { return []; } };
await import('../static/ecom/js/pedido_masivo_app.mjs');

function appMasivo() {
  const app = crearApp();
  app.draftId = 178;
  app.draftEstado = 'borrador';
  app.sucursales = [{ id_cliente_domicilio: 1 }, { id_cliente_domicilio: 2 }];
  app.articulos = [
    { id_articulo: 10, nombre: 'Primero' },
    { id_articulo: 11, nombre: 'Segundo' },
    { id_articulo: 12, nombre: 'Tercero' },
    { id_articulo: 13, nombre: 'Sin cantidad' },
  ];
  app.celdas = { '10:1': '2', '10:2': '3', '11:1': '4', '12:1': '5' };
  app.$nextTick = () => {};
  app.marcarTotalesEstimados = () => {};
  app.flashGuardado = () => {};
  return app;
}

test('Enter baja a la siguiente fila visible de la misma sucursal', () => {
  const app = appMasivo();
  app.qTabla = 'do'; // Solo Segundo; al terminar vuelve al buscador.
  const focos = [];
  app._qtyInputVisible = (art, dom) => ({
    offsetParent: {}, disabled: false,
    focus() { focos.push([art, dom]); }, select() {},
  });
  app.focusBuscadorArt = () => { focos.push('buscador'); };

  app.qTabla = '';
  app.onEnterCantidad(10, 2);
  assert.deepEqual(focos, [[11, 2]]);

  app.qTabla = 'tercero';
  app.onEnterCantidad(12, 2);
  assert.deepEqual(focos, [[11, 2], 'buscador']);
});

test('eliminar pide confirmación y conserva los otros renglones y cantidades', async () => {
  const app = appMasivo();
  app.urls = { eliminar_fila: '/eliminar-fila' };
  let confirmar;
  let solicitudes = 0;
  app.abrirDialogo = (tipo, opciones) => {
    assert.equal(tipo, 'eliminar_fila');
    assert.match(opciones.mensaje, /¿Desea eliminar este renglón\?/);
    confirmar = opciones.onConfirm;
  };
  app.postJson = async (url, body) => {
    solicitudes += 1;
    assert.equal(url, '/eliminar-fila');
    assert.deepEqual(body, { draft_id: 178, id_articulo: 10 });
    // El servidor devuelve solo filas con cantidad. La fila 11 no persistida
    // todavía en alguna sucursal debe seguir visible en la grilla local.
    return { data: { ok: true, matriz: { estado: 'borrador', articulos: [{ id_articulo: 12 }], celdas: { '12:1': '5' } } } };
  };
  app.solicitarEliminarFila(app.articulos[0]);
  assert.equal(solicitudes, 0);
  assert.deepEqual(app.articulos.map((a) => a.id_articulo), [10, 11, 12, 13]);

  assert.equal(await confirmar(), true);
  assert.equal(solicitudes, 1);
  assert.deepEqual(app.articulos.map((a) => a.id_articulo), [11, 12, 13]);
  assert.deepEqual(app.celdas, { '11:1': '4', '12:1': '5' });
});

test('un error al borrar mantiene la grilla intacta', async () => {
  const app = appMasivo();
  app.urls = { eliminar_fila: '/eliminar-fila' };
  app.postJson = async () => ({ data: { ok: false, error: 'Error' } });
  app.mostrarAviso = () => {};
  assert.equal(await app.eliminarFila(10), false);
  assert.deepEqual(app.articulos.map((a) => a.id_articulo), [10, 11, 12, 13]);
  assert.equal(app.celdas['10:1'], '2');
});
