import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';

const html = readFileSync(new URL('../templates/stock/alta_movimiento.html', import.meta.url), 'utf8');
const source = [...html.matchAll(/<script\b[^>]*>([\s\S]*?)<\/script>/g)]
  .map(match => match[1]).find(script => script.includes("Alpine.data('ingresoMovStock'"));
assert.ok(source, 'el formulario define ingresoMovStock');

function crearApp(respuestas) {
  let factory;
  const llamadas = [];
  const context = {
    document: {
      querySelector: () => ({ value: 'csrf-prueba' }),
      addEventListener: (_event, callback) => callback(),
    },
    Alpine: { data: (_name, fn) => { factory = fn; } },
    fetch: async (_url, opciones) => {
      llamadas.push(JSON.parse(opciones.body));
      const siguiente = respuestas.shift();
      return { ok: siguiente.ok, json: async () => siguiente.data };
    },
    URLSearchParams,
    setTimeout,
    clearTimeout,
    console,
  };
  vm.runInNewContext(source.replace(/{%[\s\S]*?%}/g, '/api/prueba'), context);
  const app = factory();
  app.cabecera.motivo_movimiento = '6';
  app.cabecera.deposito_origen = '3';
  app.cabecera.deposito_destino = '4';
  Object.defineProperty(app, 'cabeceraMinimaCompleta', { get: () => true });
  Object.defineProperty(app, 'mostrarDepDestino', { get: () => true });
  Object.defineProperty(app, 'puedeCambiarES', { get: () => false });
  app.getDefaultES = () => 'S';
  app.normalizarRenglones = rows => rows;
  return { app, llamadas };
}

const articulo = (id, nombre) => ({ IDArt: id, CodigoArticulo: String(id), Descripcion: nombre, id_manual: `M${id}` });

test('multiselección conserva el artículo pendiente cuando falla el siguiente', async () => {
  const { app, llamadas } = crearApp([
    { ok: true, data: { renglones: [{ Orden: 1, IDArt: 10 }] } },
    { ok: false, data: { error: 'Sin saldo' } },
  ]);
  app.articulosSeleccionados = {
    10: { articulo: articulo(10, 'Primero'), cantidad: '2', tipo_unidad: 'Unidad', ES: 'S' },
    11: { articulo: articulo(11, 'Segundo'), cantidad: '3', tipo_unidad: 'Unidad', ES: 'S' },
  };
  app.seleccionBusquedaAbierta = true;

  await app.agregarSeleccionadosBusqueda();

  assert.equal(llamadas.length, 2);
  assert.equal(llamadas[0].IDArt, 10);
  assert.equal(llamadas[1].IDArt, 11);
  assert.equal(llamadas[0].CodDeposito, '3');
  assert.equal(llamadas[0].cod_deposito_destino, '4');
  assert.deepEqual(Object.keys(app.articulosSeleccionados), ['11']);
  assert.equal(app.renglones[0].IDArt, 10);
  assert.match(app.seleccionProgreso, /Sin saldo/);
  assert.equal(app.seleccionBusquedaAbierta, true);
});

test('ajuste exige saldo final y no envía un renglón vacío', async () => {
  const { app, llamadas } = crearApp([]);
  app.cabecera.motivo_movimiento = '2';
  app.articulosSeleccionados = { 10: { articulo: articulo(10, 'Ajuste'), cantidad: '', tipo_unidad: 'Unidad', ES: 'E' } };

  await app.agregarSeleccionadosBusqueda();

  assert.equal(llamadas.length, 0);
  assert.match(app.seleccionProgreso, /cantidad válida/);
});
