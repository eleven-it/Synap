/**
 * Core Alpine — pedido masivo por sucursales (matriz packs × sucursales).
 * Extraído del inline de `pedido_masivo_sucursales.html` (D.4). Compone el mixin
 * de diálogos canon (OrderShell) para reemplazar `confirm()` nativo por el modal
 * `pedidos_modal.html` (D.5). Totales híbridos: estimado FE instantáneo + preview servidor.
 */
import { orderDialogsMixin } from './order_dialogs.mjs';
import {
  addDaysIso,
  cabeceraConDisplay,
  displayToIso,
  isoToDisplay,
  payloadCabeceraApi,
} from './cabecera_comercial_dates.mjs';

/**
 * Compone mixins Alpine preservando getters (no usar spread/Object.assign).
 * @param  {...(Record<string, unknown>|(() => Record<string, unknown>))} mixins
 * @returns {Record<string, unknown>}
 */
export function compose(...mixins) {
  const target = {};
  for (const m of mixins) {
    const obj = typeof m === 'function' ? m() : m;
    Object.defineProperties(target, Object.getOwnPropertyDescriptors(obj));
  }
  return target;
}

function roundMoney(n) {
  return Math.round(Number(n || 0) * 100) / 100;
}

/** Múltiplo mínimo de empaque (>0) desde multiplo_cantidad_vta. */
function multiploEmpaque(art) {
  const mc = Number(art?.multiplo_cantidad_vta || 0);
  if (mc > 0) return mc;
  return Number(art?.multiplo_empaque || 1) || 1;
}

/** True si qty es 0/vacía o múltiplo entero de multiplo. */
function cantidadOk(qty, multiplo) {
  const q = parseFloat(String(qty ?? '').trim());
  const m = Number(multiplo || 1);
  if (isNaN(q) || q <= 0 || m <= 1) return true;
  const resto = q % m;
  return Math.abs(resto) < 1e-9;
}

function sugerenciaMultiplo(qty, multiplo) {
  const q = Math.floor(parseFloat(qty) || 0);
  const m = Number(multiplo || 1);
  if (m <= 1) return '';
  const inf = Math.max(m, Math.floor(q / m) * m);
  const sup = inf + m;
  const ejemplos = [];
  if (inf > 0) ejemplos.push(inf);
  ejemplos.push(sup);
  if (sup + m <= sup + m * 2) ejemplos.push(sup + m);
  return 'Usá ' + [...new Set(ejemplos)].join(', ') + '…';
}

function pedidoMasivoCore() {
  return {
    urls: {},
    draftId: null,
    draftEstado: '',
    idCliente: null,
    clienteNombre: '',
    listaPrecio: '',
    listaPrecioPdfUrl: '',
    listaId: 1,
    clientes: [],
    clienteSel: '',
    qCliente: '',
    panelCli: false,
    busquedaMovilActiva: false,
    busquedaArtMovilActiva: false,
    _mobileSearchInput: null,
    idxCli: 0,
    cargandoCli: false,
    opcionesSucursal: [],
    sucursalSel: null,
    qSucursal: '',
    panelSuc: false,
    idxSuc: 0,
    cargandoSuc: false,
    sucursales: [],
    sucursalesOcultas: {},
    articulos: [],
    eliminandoFilaId: null,
    celdas: {},
    celdasInvalidas: {},
    descuentosFila: {},
    descPiePct: 0,
    detalleComprobante: '',
    observacionInterna: '',
    ultimoError: {},
    articulosBusqueda: [],
    qArt: '',
    qTabla: '',
    panelTabla: false,
    idxTabla: 0,
    filaResaltadaId: null,
    _flashFilaTimer: null,
    panelArt: false,
    idxArt: 0,
    cargandoArt: false,
    artBusquedaHecha: false,
    _artBusquedaSeq: 0,
    _articulosBusquedaAbort: null,
    artDropdownStyle: '',
    _blurArtTimer: null,
    // Modal detalle sucursal (NroCalle / cliente_domicilio).
    modalSucursalAbierto: false,
    sucursalDetalle: null,
    error: '',
    abriendo: false,
    /** true = abriendo PED (cod_mov); false = abriendo borrador/draft. */
    abriendoEsPedido: false,
    guardadoChip: '',
    guardadosPendientes: 0,
    confirmando: false,
    confirmProgreso: null,
    anulando: false,
    mensajeOk: '',
    nuevoMenuAbierto: false,
    _chipTimer: null,
    // Preview híbrido: estimado FE instantáneo + validación servidor (debounce).
    preview: { sucursales: [], total_lote: { neto: 0, iva: 0, total: 0 }, warning: '' },
    previewEstimado: { neto: 0, iva: 0, total: 0 },
    previewFuente: 'estimado',
    previewCargando: false,
    _previewTimer: null,
    _previewSeq: 0,
    // Vendedor operativo (supervisor) — el include reutiliza `esCliente`.
    esCliente: false,
    vendedorCartera: [],
    vendedorOperativo: null,
    vendedorOperativoNombre: '',
    vendedorPropio: null,
    mostrarSelectorVendedor: false,
    selectorVendedorInline: false,
    selectorVendedorHero: true,
    operandoComoOtro: false,
    _vendedorPendiente: null,
    cabecera: null,
    puedeEditarCabecera: false,
    puedeEditarLista: false,
    puedeEditarCondicion: false,
    puedeEditarVencimiento: false,
    puedeEditarDescPie: false,
    puedeEditarDescRenglon: false,
    puedeEditarPrecioLinea: false,
    listaChangeOpen: false,
    listaIdPendiente: null,
    condicionesVenta: [],
    listasPrecio: [],
    tipo: 'PED',
    formaEntrega: '',
    logisticaActiva: false,
    rutasEntrega: [],
    idRuta: null,
    transportes: [],
    repartidores: [],
    operadoresLogisticos: [],
    idRepartidor: null,
    operadorLogistico: '',
    transportesPorDomicilio: {},
    numerosSeguimientoPorDomicilio: {},
    linksSeguimientoPorDomicilio: {},
    get muestraRutaEntrega() {
      const forma = String(this.formaEntrega || '').trim().toLowerCase();
      return this.logisticaActiva && ['transporte', 'envía por despacho', 'envia por despacho'].includes(forma);
    },
    // Contexto comercial compacto por defecto para reservar alto a la matriz.
    contextoAbierto: false,
    // ── Pedido simple (masivo 1 columna) ──
    modoSimple: false,
    idDomicilioInicial: null,
    codMovOrigen: null,
    // PED cargado/consultado (acciones hero mail/repetir/PDF/anular).
    pedidoCodMov: null,
    pedidoNro: '',
    pedidoEstado: '',
    pedidoEditable: true,
    pedidoRepetido: false,
    puedeAnularPedido: false,
    readonly: false,
    aprobacionPedidosActiva: false,
    urlResumenLote: '',
    emailCliente: '',
    credito: null,
    advertenciasCarga: [],
    // Input compartido para modales mail/anular (contrato pedidos_modal.html).
    dialogInput: '',
    dialogInputError: '',
    // Catálogo completo en matriz (Mostrar/Ocultar todos).
    catalogoDesplegado: false,
    catalogoMasivoAbierto: false,
    articulosSeleccionados: {},
    filtrosAvanzadosAbiertos: false,
    facetasCatalogo: { marcas: [], rubros: [], subrubros: [] },
    marcaFiltro: '',
    marcaPlantilla: '',
    rubroFiltro: '',
    subrubroFiltro: '',
    carritoAbierto: false,
    carritoEnLineaAbierto: false,
    vistaCatalogoSimple: 'lista',
    paginaGaleriaSimple: 1,
    hayMasGaleriaSimple: false,
    nuevoPedidoSimpleAbierto: false,
    seleccionSimpleAbierta: false,
    cantidadesSeleccionadas: {},
    cantidadesCarrito: {},
    tecladoCantidadAbierto: false,
    tecladoCantidadOrigen: '',
    tecladoCantidadId: '',
    tecladoCantidadValor: '',
    tecladoCantidadReemplazar: true,
    guardandoCantidadSimple: false,
    vaciandoCarritoSimple: false,
    fichaArticuloAbierta: false,
    fichaArticulo: null,
    fichaDetalle: null,
    fichaCargando: false,
    fichaFotoError: false,
    detallesComercialesAbiertos: false,
    esperaOperacion: false,
    esperaMensaje: 'Procesando…',
    importArchivo: null,
    importNombreArchivo: '',
    importErrores: [],
    importErroresTotal: 0,
    importando: false,

    get totalesPie() {
      if (this.previewFuente === 'servidor') {
        return this.preview.total_lote || { neto: 0, iva: 0, total: 0 };
      }
      return this.previewEstimado || { neto: 0, iva: 0, total: 0 };
    },
    get resumenPieSimple() {
      const totales = this.totalesPie;
      const bruto = this.carritoItems.reduce((suma, art) => {
        const cantidad = Number(this.celda(art.id_articulo, this.sucursales[0]?.id_cliente_domicilio)) || 0;
        return suma + cantidad * Number(art.precio_unitario_neto || 0);
      }, 0);
      const subtotal = Number(totales.neto || 0);
      return {
        bruto: roundMoney(bruto),
        descuento: roundMoney(Math.max(0, bruto - subtotal)),
        subtotal,
        iva: Number(totales.iva || 0),
        internos: Number(totales.impuesto_interno || 0),
        percepciones: null,
        total: Number(totales.total || 0),
      };
    },
    get articulosGaleriaSimple() {
      return this.articulosBusqueda;
    },

    /**
     * Solo avisos que pueden impedir o truncar el guardado (p. ej. artículo inválido).
     * Omite timeouts / límites blandos de preview: no bloquean confirmar.
     */
    get previewWarningBloqueante() {
      return this._filtroWarningPreview(this.preview?.warning || '');
    },

    get previewResumenSucursales() {
      const desdeServidor = (this.preview.sucursales || []).length;
      if (desdeServidor > 0) {
        return `${desdeServidor} sucursal${desdeServidor === 1 ? '' : 'es'} con carga`;
      }
      // Fallback FE: domicilios con al menos una cantidad > 0.
      const ids = new Set();
      for (const [key, raw] of Object.entries(this.celdas || {})) {
        const qty = parseFloat(raw);
        if (!isNaN(qty) && qty > 0) {
          const parts = String(key).split(':');
          if (parts[1]) ids.add(parts[1]);
        }
      }
      const n = ids.size;
      return `${n} sucursal${n === 1 ? '' : 'es'} con carga`;
    },

    get esBorradorEditable() {
      const e = String(this.draftEstado || 'borrador');
      return e === 'borrador' || e === 'confirmando';
    },

    get puedeAnularBorrador() {
      return Boolean(this.draftId && this.esBorradorEditable && this.urls.anular);
    },

    get etiquetaEstadoDraft() {
      if (!this.draftId) return '';
      // PED origen no editable: no confundir con borrador activo.
      if (this.pedidoSoloConsulta) return '';
      const e = String(this.draftEstado || 'borrador');
      const map = {
        borrador: 'Borrador',
        confirmando: 'Confirmando',
        confirmado: 'Confirmado',
        archivado: 'Archivado',
        anulado: 'Anulado',
      };
      const label = map[e] || 'Borrador';
      return `${label} #${this.draftId}`;
    },

    /** Clase de color del badge de estado en el hero (oscuro). */
    get claseEstadoDraft() {
      const e = String(this.draftEstado || 'borrador');
      const map = {
        borrador: 'pedidos-badge-estado--borrador',
        confirmando: 'pedidos-badge-estado--confirmando',
        confirmado: 'pedidos-badge-estado--confirmado',
        archivado: 'pedidos-badge-estado--archivado',
        anulado: 'pedidos-badge-estado--anulado',
      };
      return map[e] || map.borrador;
    },

    /** Texto de carga: pedido vs borrador (no confundir PED con draft). */
    get abriendoMensaje() {
      return this.abriendoEsPedido ? 'Abriendo pedido…' : 'Abriendo borrador…';
    },

    /** Etiqueta hero del PED cargado: «PED 0001-… · Pendiente». */
    get etiquetaPedidoCargado() {
      if (!this.pedidoCodMov) return '';
      const nro = this.pedidoNro
        ? `PED ${this.pedidoNro}`
        : `PED #${this.pedidoCodMov}`;
      const est = String(this.pedidoEstado || '').trim();
      return est ? `${nro} · ${est}` : nro;
    },

    /**
     * Color del badge PED según estado MySQL (paridad visual con OrderShell /
     * compra_mayorista_pedido).
     */
    get clasePedidoEstado() {
      const raw = String(this.pedidoEstado || '').trim().toLowerCase();
      const map = {
        pendiente: 'pedidos-badge-estado--ped-pendiente',
        'en preparación': 'pedidos-badge-estado--ped-preparacion',
        'en preparacion': 'pedidos-badge-estado--ped-preparacion',
        preparado: 'pedidos-badge-estado--ped-preparado',
        'en remito': 'pedidos-badge-estado--ped-remito',
        parcial: 'pedidos-badge-estado--ped-remito',
        cerrado: 'pedidos-badge-estado--ped-facturado',
        facturado: 'pedidos-badge-estado--ped-facturado',
        anulado: 'pedidos-badge-estado--anulado',
      };
      return map[raw] || 'pedidos-badge-estado--ped-otro';
    },

    // ── Pedido simple: título, consulta/edición y acciones hero ──
    get tituloPantalla() {
      return this.modoSimple ? 'Pedido simple' : 'Pedido masivo por sucursales';
    },
    /** PED cargado que NO es editable (en producción/anulado) → solo lectura. */
    get pedidoSoloConsulta() {
      return Boolean(this.modoSimple && this.pedidoCodMov && !this.pedidoEditable);
    },
    /** La matriz acepta ediciones (borrador editable, no consulta, no readonly). */
    get matrizEditable() {
      return this.esBorradorEditable && !this.pedidoSoloConsulta && !this.readonly;
    },
    get puedeConfirmar() {
      return Boolean(this.draftId && this.matrizEditable && !this.guardadosPendientes
        && (this.modoSimple || (this.sucursalesVisibles.length && !this.sucursalesConCargaOcultas.length)));
    },
    get puedeToggleCatalogo() {
      return Boolean(this.matrizEditable && this.idCliente && this.draftId);
    },
    get puedeImportarExcel() {
      return Boolean(this.matrizEditable && this.draftId && this.urls.importar);
    },
    get cantidadSeleccionados() {
      return Object.keys(this.articulosSeleccionados || {}).length;
    },
    get sucursalesVisibles() {
      if (this.modoSimple) return this.sucursales;
      return (this.sucursales || []).filter(
        (s) => !this.sucursalesOcultas[String(s.id_cliente_domicilio)],
      );
    },
    get sucursalesConCargaOcultas() {
      if (this.modoSimple) return [];
      return (this.sucursales || []).filter((s) =>
        this.sucursalesOcultas[String(s.id_cliente_domicilio)]
        && this.sucursalTieneCantidad(s.id_cliente_domicilio));
    },
    sucursalTieneCantidad(idDom) {
      const suffix = ':' + String(idDom);
      return Object.entries(this.celdas || {}).some(
        ([key, value]) => key.endsWith(suffix) && Number(value) > 0,
      );
    },
    cambiarSucursalVisible(idDom, visible) {
      if (this.modoSimple) return false;
      const key = String(idDom);
      const next = { ...this.sucursalesOcultas };
      if (visible) delete next[key];
      else next[key] = true;
      this.sucursalesOcultas = next;
      this._sincronizarColumnasVisibles();
      return true;
    },
    alternarSucursalVisible(idDom) {
      return this.cambiarSucursalVisible(idDom, Boolean(this.sucursalesOcultas[String(idDom)]));
    },
    mostrarTodasSucursales() {
      this.sucursalesOcultas = {};
      this._sincronizarColumnasVisibles();
    },
    deseleccionarTodasSucursales() {
      if (this.modoSimple) return false;
      this.sucursalesOcultas = Object.fromEntries(
        (this.sucursales || []).map((s) => [String(s.id_cliente_domicilio), true]),
      );
      this._sincronizarColumnasVisibles();
      return true;
    },
    _sincronizarColumnasVisibles() {
      this.$nextTick(() => {
        for (const ref of ['pmZoneMid', 'pmZoneMidHead', 'pmTotalesMid']) {
          const el = this.$refs?.[ref];
          if (el) el.scrollLeft = 0;
        }
        this._syncTotalesBarLayout();
      });
    },
    get seleccionadosSimple() {
      return Object.values(this.articulosSeleccionados || {});
    },
    get subrubrosFiltrados() {
      return (this.facetasCatalogo.subrubros || []).filter(
        (s) => !this.rubroFiltro || String(s.rubro_id) === String(this.rubroFiltro),
      );
    },
    get carritoItems() {
      if (!this.modoSimple || !this.sucursales.length) return [];
      const domicilio = this.sucursales[0].id_cliente_domicilio;
      return (this.articulos || []).filter(
        (art) => Number(this.celda(art.id_articulo, domicilio)) > 0,
      );
    },
    get sugerenciasTabla() {
      const q = (this.qTabla || '').trim().toLowerCase();
      if (!q) return [];
      return (this.articulos || [])
        .filter((a) => this._textoBusquedaArticulo(a).includes(q))
        .slice(0, 8);
    },
    /** Un PED está cargado o consultado → habilita PDF / repetir / mail. */
    get pedidoCargado() {
      return Boolean(this.modoSimple && this.pedidoCodMov);
    },
    /** Tras confirmar (o PED en solo consulta): ofrecer Nuevo como en el Hub. */
    get mostrarBotonNuevo() {
      return (
        this.pedidoSoloConsulta
        || String(this.draftEstado || '') === 'confirmado'
      );
    },
    get pdfPedidoUrl() {
      if (!this.pedidoCodMov || !this.urls.pdf_tpl) return '#';
      const t = String(this.urls.pdf_tpl);
      if (t.includes('cod_mov=')) return t.replace(/cod_mov=\d+/, `cod_mov=${this.pedidoCodMov}`);
      return t.replace(/\/0(\/|$)/, `/${this.pedidoCodMov}$1`);
    },

    init() {
      const el = document.getElementById('pm-bootstrap');
      const boot = el ? JSON.parse(el.textContent) : {};
      this.urls = boot.urls || {};
      this.logisticaActiva = !!boot.logistica_activa;
      this.rutasEntrega = Array.isArray(boot.rutas_entrega) ? boot.rutas_entrega : [];
      if (!this.idRuta && this.rutasEntrega.length) this.idRuta = this.rutasEntrega[0].id;
      this.transportes = Array.isArray(boot.transportes) ? boot.transportes : [];
      this.repartidores = Array.isArray(boot.repartidores) ? boot.repartidores : [];
      this.operadoresLogisticos = Array.isArray(boot.operadores_logisticos) ? boot.operadores_logisticos : [];
      this.formaEntrega = boot.forma_entrega_default || '';
      this.idRepartidor = this.repartidores[0]?.id || null;
      this.operadorLogistico = this.operadoresLogisticos[0] || '';
      this.modoSimple = String(boot.modo || '') === 'simple';
      if (this.modoSimple) this.contextoAbierto = true;
      this.idDomicilioInicial = boot.id_domicilio || null;
      this.readonly = Boolean(boot.readonly);
      this.aprobacionPedidosActiva = Boolean(boot.aprobacion_pedidos_activa);
      try {
        const guardado = sessionStorage.getItem('pm-contexto-abierto');
        if (!this.modoSimple && guardado === '1') this.contextoAbierto = true;
      } catch { /* sessionStorage no disponible */ }
      this.cargarCarteraVendedor();
      if (this.modoSimple && !boot.cod_mov && !boot.draft_id) {
        this._iniciarEspera('Cargando selección de clientes…');
        this.buscarClientes()
          .catch(() => this.mostrarAviso('No se pudo cargar la lista de clientes.', 'error'))
          .finally(() => this._finEspera());
      } else {
        this.buscarClientes();
      }
      // Prioridad: abrir PED (cod_mov) → recuperar borrador → nuevo simple.
      if (boot.cod_mov) {
        this.modoSimple = true;
        this.contextoAbierto = true;
        const consulta = Boolean(
          boot.consulta || (boot.readonly && boot.cod_mov),
        );
        this.abrirPedido(boot.cod_mov, !!boot.repetir, consulta);
      } else if (boot.draft_id) {
        this.abrirDraft(boot.draft_id);
      } else if (this.modoSimple) {
        this.$nextTick(() => {
          this.restaurarClientePedidoNuevo();
          this.$refs.pmClienteSimple?.focus();
        });
      }
      // Al hacer scroll de la matriz, cerrar el dropdown (evita menú desfasado).
      this._onMatrixScrollCloseArt = () => {
        if (this.panelArt && !this._scrollBuscadorProgramatico) this.cerrarPanelArt();
      };
      this.$watch('draftId', () => {
        this.$nextTick(() => {
          this._bindMatrixScrollSync();
          this._syncTotalesBarLayout();
        });
      });
      this.$watch(
        () => (this.articulos || []).length,
        () => this.$nextTick(() => this._syncTotalesBarLayout()),
      );
      this.$watch(
        () => (this.sucursales || []).length,
        () => this.$nextTick(() => this._syncTotalesBarLayout()),
      );
      this.$watch('mostrarTotalesPorSucursal', (on) => {
        if (on) this.$nextTick(() => this._syncTotalesBarLayout());
      });
      if (typeof ResizeObserver !== 'undefined') {
        this._pmTotalesRo = new ResizeObserver(() => this._syncTotalesBarLayout());
        this.$nextTick(() => {
          const mid = this.$refs.pmZoneMid;
          if (mid) this._pmTotalesRo.observe(mid);
        });
      }
      this.$nextTick(() => {
        this._bindMatrixScrollSync();
        this._syncTotalesBarLayout();
      });
    },
    /**
     * Sincroniza el scroll vertical del shell de 3 zonas (desktop): la zona media
     * (`pmZoneMid`) es el único contenedor con overflow-y; su `scrollTop` se espeja
     * a las zonas fijas izquierda/derecha (overflow oculto) para mantener las filas
     * alineadas. La rueda del ratón sobre las zonas fijas se reenvía a la zona media.
     * El scroll horizontal ocurre solo en la zona media (solo sucursales).
     */
    _bindMatrixScrollSync() {
      const mid = this.$refs.pmZoneMid;
      if (!mid || mid._pmSyncBound) return;
      const midHead = this.$refs.pmZoneMidHead;
      const leftScroll = this.$refs.pmZoneLeftScroll;
      const rightScroll = this.$refs.pmZoneRightScroll;
      const left = this.$refs.pmZoneLeft;
      const right = this.$refs.pmZoneRight;
      const mirror = () => {
        const t = mid.scrollTop;
        const x = mid.scrollLeft;
        if (leftScroll) leftScroll.scrollTop = t;
        if (rightScroll) rightScroll.scrollTop = t;
        if (midHead) midHead.scrollLeft = x;
        const totMid = this.$refs.pmTotalesMid;
        if (totMid) totMid.scrollLeft = x;
      };
      mid.addEventListener('scroll', () => {
        mirror();
        this._onMatrixScrollCloseArt();
      }, { passive: true });
      // Reenvía la rueda vertical sobre las zonas fijas hacia la zona media,
      // excepto cuando el puntero está sobre el dropdown de artículos (debe scrollear el listbox).
      const fwdWheel = (e) => {
        if (!e.deltaY && !e.deltaX) return;
        if (e.target && typeof e.target.closest === 'function'
            && e.target.closest('.pm-art-dropdown')) {
          return;
        }
        if (e.deltaY) mid.scrollTop += e.deltaY;
        if (e.deltaX) mid.scrollLeft += e.deltaX;
        mirror();
        e.preventDefault();
      };
      if (left) left.addEventListener('wheel', fwdWheel, { passive: false });
      if (right) right.addEventListener('wheel', fwdWheel, { passive: false });
      mid._pmSyncBound = true;
      this.$nextTick(() => this._syncTotalesBarLayout());
    },
    /**
     * Alinea la barra de totales con anchos reales del shell (thead / zonas).
     * Necesario porque la zona media estira columnas (`min-width:100%`) y puede
     * tener scrollbar vertical que reduce el clientWidth.
     */
    _syncTotalesBarLayout() {
      if (!this.mostrarTotalesPorSucursal) return;
      const left = this.$refs.pmZoneLeft;
      const mid = this.$refs.pmZoneMid;
      const right = this.$refs.pmZoneRight;
      const bar = this.$refs.pmTotalesBar;
      const totMid = this.$refs.pmTotalesMid;
      const totInner = this.$refs.pmTotalesMidInner;
      if (!bar || !mid) return;

      const leftEl = bar.querySelector('.pm-totales-left');
      const rightEl = bar.querySelector('.pm-totales-right');
      if (left && leftEl) leftEl.style.width = `${left.offsetWidth}px`;
      if (right && rightEl) rightEl.style.width = `${right.offsetWidth}px`;

      const ths = (this.$refs.pmZoneMidHead || mid).querySelectorAll('thead th.pm-c-suc');
      const cells = totInner ? totInner.querySelectorAll('.pm-totales-suc') : [];
      let innerW = 0;
      ths.forEach((th, i) => {
        const w = th.getBoundingClientRect().width;
        innerW += w;
        const cell = cells[i];
        if (!cell) return;
        cell.style.flex = `0 0 ${w}px`;
        cell.style.width = `${w}px`;
        cell.style.minWidth = `${w}px`;
        cell.style.maxWidth = `${w}px`;
      });
      if (totInner && innerW > 0) totInner.style.width = `${innerW}px`;
      if (totMid) totMid.scrollLeft = mid.scrollLeft;
    },
    abrirPanelCli() { this.panelCli = true; },
    cerrarPanelCli() {
      this.panelCli = false;
      this.cerrarBusquedaMovil('pm-cli');
    },
    prepararBusquedaMovil(event) {
      if (!this.modoSimple || !window.matchMedia('(max-width: 1023px)').matches) return;
      this.busquedaMovilActiva = true;
      this._mobileSearchInput = event.target;
      this.busquedaArtMovilActiva = event.target.id === 'pm-art-mob';
      const ajustar = () => {
        const input = this._mobileSearchInput;
        if (!input || !input.isConnected || document.activeElement !== input) return;
        const viewport = window.visualViewport;
        const visibleTop = viewport ? viewport.offsetTop : 0;
        const visibleBottom = visibleTop + (viewport ? viewport.height : window.innerHeight);
        const esArticulo = input.id === 'pm-art-mob';
        if (esArticulo) {
          this.$el.style.setProperty('--pm-visual-top', `${Math.max(0, visibleTop)}px`);
          this.$el.style.setProperty('--pm-visual-height', `${Math.max(0, viewport ? viewport.height : window.innerHeight)}px`);
          return;
        }
        const rect = input.getBoundingClientRect();
        const topDeseado = visibleTop + 120;
        const desplazamiento = rect.top - topDeseado;
        if (Math.abs(desplazamiento) > 16) window.scrollBy(0, desplazamiento);
        requestAnimationFrame(() => {
          if (this._mobileSearchInput !== input) return;
          const actual = input.getBoundingClientRect();
          const espacio = visibleBottom - actual.bottom - 12;
          this.$el.style.setProperty('--pm-search-space', `${Math.max(56, Math.floor(espacio))}px`);
        });
      };
      this._mobileSearchAdjust = ajustar;
      if (!this._mobileSearchResize) {
        this._mobileSearchResize = () => {
          clearTimeout(this._mobileSearchTimer);
          this._mobileSearchTimer = setTimeout(() => {
            requestAnimationFrame(() => this._mobileSearchAdjust?.());
          }, 180);
        };
        window.visualViewport?.addEventListener('resize', this._mobileSearchResize);
      }
      clearTimeout(this._mobileSearchTimer);
      this.$nextTick(() => requestAnimationFrame(ajustar));
      this._mobileSearchTimer = setTimeout(() => requestAnimationFrame(ajustar), 300);
    },
    cerrarBusquedaMovil(idInput) {
      if (this._mobileSearchInput?.id !== idInput) return;
      this.busquedaMovilActiva = false;
      this.busquedaArtMovilActiva = false;
      this._mobileSearchInput = null;
      this._mobileSearchAdjust = null;
      clearTimeout(this._mobileSearchTimer);
      this.$el.style.removeProperty('--pm-search-space');
      this.$el.style.removeProperty('--pm-visual-top');
      this.$el.style.removeProperty('--pm-visual-height');
      if (this._mobileSearchResize) {
        window.visualViewport?.removeEventListener('resize', this._mobileSearchResize);
        this._mobileSearchResize = null;
      }
    },
    abrirPanelSuc() {
      if (!this.clienteSel) return;
      this.panelSuc = true;
      if (!this.opcionesSucursal.length && !this.cargandoSuc) {
        this.cargarOpcionesSucursal(this.clienteSel);
      }
    },
    cerrarPanelSuc() {
      this.panelSuc = false;
      this.cerrarBusquedaMovil('pm-sucursal');
    },
    _etiquetaSucursal(s) {
      return String(
        s?.etiqueta || s?.nombre || s?.NroCalle || s?.nro || s?.id_cliente_domicilio || '',
      ).trim();
    },
    get sucursalesFiltradas() {
      const q = String(this.qSucursal || '').trim().toLowerCase();
      if (!q) return this.opcionesSucursal;
      return this.opcionesSucursal.filter((s) => this._etiquetaSucursal(s).toLowerCase().includes(q));
    },
    _aplicarSucursal(s) {
      if (!s) return;
      this.sucursalSel = s;
      this.qSucursal = this._etiquetaSucursal(s);
      this.idDomicilioInicial = Number(s.id_cliente_domicilio);
    },
    async cargarOpcionesSucursal(idCliente) {
      if (!this.urls.sucursales || !idCliente) {
        this.opcionesSucursal = [];
        return [];
      }
      const id = String(idCliente);
      this.cargandoSuc = true;
      try {
        const data = await this.getJson(
          `${this.urls.sucursales}?id_cliente=${encodeURIComponent(id)}`,
        );
        if (String(this.clienteSel || '') !== id) return [];
        if (!data.ok) {
          this.mostrarAviso(data.error || 'No se pudieron cargar las sucursales.', 'error');
          this.opcionesSucursal = [];
          return [];
        }
        this.opcionesSucursal = this._ordenarSucursalesAsc(data.sucursales || []);
        this.idxSuc = 0;
        return this.opcionesSucursal;
      } finally {
        if (String(this.clienteSel || '') === id) this.cargandoSuc = false;
      }
    },
    async elegirSucursal(s) {
      if (this.modoSimple) {
        this.articulosBusqueda = [];
        this.hayMasGaleriaSimple = false;
        this.paginaGaleriaSimple = 1;
      }
      this._aplicarSucursal(s);
      this.cerrarPanelSuc();
      await this.abrirCliente();
    },
    moverSelSuc(delta) {
      const items = this.sucursalesFiltradas;
      if (!items.length) return;
      this.idxSuc = (this.idxSuc + delta + items.length) % items.length;
    },
    elegirResaltadoSuc() {
      const s = this.sucursalesFiltradas[this.idxSuc];
      if (s) this.elegirSucursal(s);
    },
    _aplicarListaDesdeCliente(c) {
      const lp = c?.lista_precio || c?.listaPrecio;
      if (!lp) return;
      if (lp && typeof lp === 'object') {
        this.listaPrecio = String(lp.nombre || lp.name || (lp.codigo != null ? `Lista ${lp.codigo}` : '')).trim();
      } else {
        this.listaPrecio = String(lp || '').trim();
      }
      const pdf = c?.lista_precio_pdf_url || c?.lista_precios_pdf || c?.listaPrecioPdf;
      if (pdf) this.listaPrecioPdfUrl = String(pdf).trim();
    },
    /** Nombre visible del cliente sin sufijo «(cod: N)». */
    _nombreClienteVisible(raw) {
      const s = String(raw || '').trim();
      if (!s) return '';
      return s.replace(/\s*\(cod:\s*\d+\)\s*$/i, '').trim() || s;
    },
    async elegirCliente(c) {
      const id = String(c.id_cliente);
      if (this.abriendo) return;
      if (!this.modoSimple && this.draftId && String(this.idCliente) === id && this.clienteSel === id) return;
      const cambioClienteSimple = this.modoSimple && String(this.idCliente || '') !== id;
      this.clienteSel = id;
      const nombre = this._nombreClienteVisible(c.nombre || c.etiqueta || '');
      this.clienteNombre = nombre;
      this.qCliente = nombre;
      this._aplicarListaDesdeCliente(c);
      this.facetasCatalogo = { marcas: [], rubros: [], subrubros: [] };
      this.marcaFiltro = '';
      this.marcaPlantilla = '';
      this.rubroFiltro = '';
      this.subrubroFiltro = '';
      this.filtrosAvanzadosAbiertos = false;
      this.carritoAbierto = false;
      if (cambioClienteSimple) {
        this.cabecera = null;
        this.credito = null;
        this.formaEntrega = '';
      }
      this.cerrarPanelCli();
      if (this.modoSimple) {
        this.opcionesSucursal = [];
        this.sucursalSel = null;
        this.qSucursal = '';
        this.idDomicilioInicial = null;
        const sucursales = await this.cargarOpcionesSucursal(id);
        if (!sucursales.length) {
          this.mostrarAviso('Este cliente no tiene sucursales activas.', 'error');
          return;
        }
        if (sucursales.length === 1) {
          this._aplicarSucursal(sucursales[0]);
          await this.abrirCliente();
          return;
        }
        this.panelSuc = true;
        return;
      }
      await this.abrirCliente();
    },
    moverSelCli(delta) {
      if (!this.clientes.length) return;
      this.idxCli = (this.idxCli + delta + this.clientes.length) % this.clientes.length;
    },
    elegirResaltadoCli() {
      if (this.clientes[this.idxCli]) this.elegirCliente(this.clientes[this.idxCli]);
    },
    csrf() {
      const m = document.cookie.match(/csrftoken=([^;]+)/);
      return m ? decodeURIComponent(m[1]) : '';
    },
    money(v) {
      const n = Number(v || 0);
      return `$${n.toLocaleString('es-AR', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
    },
    /**
     * Feedback operativo en modal (fuente de verdad MPR: `mprShowAviso`).
     * `tipo`: 'error' (default) | 'success' | 'warning' | 'info'. `titulo` opcional.
     */
    mostrarAviso(texto, tipo, titulo) {
      if (typeof window.mprShowAviso === 'function') {
        if (titulo) {
          window.mprShowAviso('', { tipo: tipo || 'error', titulo, mensaje: texto || '' });
        } else {
          window.mprShowAviso(texto || '', tipo || 'error');
        }
        return;
      }
      window.alert(texto || '');
    },
    async getJson(url, options = {}) {
      const r = await fetch(url, {
        credentials: 'same-origin',
        headers: { 'Accept': 'application/json' },
        signal: options.signal,
      });
      return r.json();
    },
    async postJson(url, body) {
      const r = await fetch(url, {
        method: 'POST',
        credentials: 'same-origin',
        headers: {
          'Content-Type': 'application/json',
          'Accept': 'application/json',
          'X-CSRFToken': this.csrf(),
        },
        body: JSON.stringify(body),
      });
      const data = await r.json().catch(() => ({}));
      return { status: r.status, data };
    },
    abrirImportarExcel() {
      this.importArchivo = null;
      this.importNombreArchivo = '';
      this.importErrores = [];
      this.importErroresTotal = 0;
      this.abrirDialogo('masivo_importar', {
        titulo: 'Importar pedido',
        mensaje: 'Solo completá cantidades (packs) en la plantilla de este cliente. Hay una fila por color/SKU. El archivo reemplaza el borrador. No uses una planilla de otro cliente.',
        confirmarTexto: 'Importar y reemplazar',
        cancelarTexto: 'Cancelar',
      });
    },
    onSeleccionarExcel(ev) {
      const f = ev?.target?.files?.[0] || null;
      this.importArchivo = f;
      this.importNombreArchivo = f ? f.name : '';
      this.importErrores = [];
      this.importErroresTotal = 0;
    },
    _ordenarErroresImport(lista) {
      return [...(lista || [])].sort((a, b) => {
        const fa = Number(a?.fila);
        const fb = Number(b?.fila);
        const ha = Number.isFinite(fa) && fa > 0;
        const hb = Number.isFinite(fb) && fb > 0;
        if (ha && hb && fa !== fb) return fa - fb;
        if (ha && !hb) return -1;
        if (!ha && hb) return 1;
        return String(a?.mensaje || '').localeCompare(String(b?.mensaje || ''), 'es');
      });
    },
    importErroresRestantes() {
      const total = Number(this.importErroresTotal || this.importErrores.length || 0);
      const shown = (this.importErrores || []).length;
      return Math.max(0, total - shown);
    },
    encabezadoErrorImport(er) {
      const partes = [];
      const fila = Number(er?.fila);
      if (Number.isFinite(fila) && fila > 0) partes.push(`Fila ${fila}`);
      const cod = String(er?.codigo_articulo || '').trim();
      if (cod) partes.push(`Código ${cod}`);
      const col = String(er?.columna || '').trim();
      if (col) partes.push(`Col. ${col}`);
      const suc = String(er?.sucursal || '').trim();
      if (suc) partes.push(suc);
      return partes.join(' · ') || 'Error de importación';
    },
    descargarPlantillaExcel() {
      if (!this.draftId || !this.urls.plantilla_excel) return;
      const params = new URLSearchParams({ draft_id: String(this.draftId) });
      if (this.marcaPlantilla) params.set('marca_id', String(this.marcaPlantilla));
      const u = `${this.urls.plantilla_excel}?${params.toString()}`;
      window.location.href = u;
    },
    async cargarMarcasPlantilla() {
      if (!this.idCliente || !this.urls.articulos || this.facetasCatalogo.marcas.length) return;
      try {
        const url = `${this.urls.articulos}?id_cliente=${encodeURIComponent(this.idCliente)}&facetas=1`
          + this.parametroDomicilioCatalogo();
        const data = await this.getJson(url);
        if (!data.ok) throw new Error(data.error || 'No se pudieron cargar las marcas.');
        this.facetasCatalogo = {
          marcas: data.marcas || [], rubros: data.rubros || [], subrubros: data.subrubros || [],
        };
      } catch (error) {
        this.mostrarAviso(error.message || 'No se pudieron cargar las marcas.', 'error');
      }
    },
    async ejecutarImportarExcel() {
      if (!this.draftId || !this.urls.importar || !this.importArchivo || this.importando) return;
      this.importando = true;
      this.esperaOperacion = true;
      this.esperaMensaje = 'Importando Excel…';
      this.importErrores = [];
      try {
        const fd = new FormData();
        fd.append('draft_id', String(this.draftId));
        fd.append('archivo', this.importArchivo);
        const r = await fetch(this.urls.importar, {
          method: 'POST',
          credentials: 'same-origin',
          headers: {
            Accept: 'application/json',
            'X-CSRFToken': this.csrf(),
          },
          body: fd,
        });
        const data = await r.json().catch(() => ({}));
        if (!data.ok) {
          this.importErrores = this._ordenarErroresImport(
            Array.isArray(data.errores) ? data.errores : [],
          );
          this.importErroresTotal = Number(data.errores_total || this.importErrores.length);
          if (!this.importErrores.length) {
            this.mostrarAviso(data.error || 'No se pudo importar el Excel.', 'error');
          }
          return;
        }
        this.cerrarDialogo();
        if (data.matriz) this.aplicarMatriz(data.matriz);
        this.catalogoDesplegado = false;
        const avisos = Array.isArray(data.avisos) ? data.avisos : [];
        if (avisos.length) {
          const detalle = avisos.map((a) => a.mensaje).filter(Boolean).join('\n');
          this.mostrarAviso(
            detalle || 'Hay cantidades en columnas sin sucursal válida que no se importaron.',
            'warning',
            'Cantidades no importadas',
          );
        }
        this.mostrarAviso(data.message || 'Pedido importado.', 'success');
      } catch (e) {
        this.mostrarAviso('No se pudo importar el Excel.', 'error');
      } finally {
        this.importando = false;
        this.esperaOperacion = false;
      }
    },
    /** Lee NDJSON línea a línea desde un POST (confirmación masiva con progreso). */
    async postNdjsonStream(url, body, onEvent) {
      const r = await fetch(url, {
        method: 'POST',
        credentials: 'same-origin',
        headers: {
          'Content-Type': 'application/json',
          // Preferimos */*; la vista también declara renderer NDJSON como defensa.
          // La respuesta sigue siendo NDJSON vía StreamingHttpResponse.
          'Accept': '*/*',
          'X-CSRFToken': this.csrf(),
        },
        body: JSON.stringify(body),
      });
      const ct = (r.headers.get('content-type') || '').toLowerCase();
      if (!r.ok && !ct.includes('ndjson')) {
        const data = await r.json().catch(() => ({}));
        return { status: r.status, fin: data };
      }
      if (!r.body) {
        const data = await r.json().catch(() => ({}));
        return { status: r.status, fin: data };
      }
      const reader = r.body.getReader();
      const decoder = new TextDecoder();
      let buffer = '';
      let fin = null;
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const lines = buffer.split('\n');
        buffer = lines.pop() || '';
        for (const line of lines) {
          const trimmed = line.trim();
          if (!trimmed) continue;
          let ev;
          try {
            ev = JSON.parse(trimmed);
          } catch {
            continue;
          }
          if (typeof onEvent === 'function') onEvent(ev);
          if (ev.event === 'fin') fin = ev;
        }
      }
      const rest = buffer.trim();
      if (rest) {
        try {
          const ev = JSON.parse(rest);
          if (typeof onEvent === 'function') onEvent(ev);
          if (ev.event === 'fin') fin = ev;
        } catch { /* línea parcial ignorada */ }
      }
      return { status: r.status, fin };
    },
    aplicarMatriz(m) {
      if (this.draftId !== m.draft_id) {
        this.catalogoMasivoAbierto = false;
        this.articulosBusqueda = [];
        this.sucursalesOcultas = {};
        this._limpiarSeleccionArticulos();
      }
      this.draftId = m.draft_id;
      this.draftEstado = m.estado || 'borrador';
      this.idCliente = m.id_cliente;
      this.clienteSel = String(m.id_cliente || '');
      this.clienteNombre = this._nombreClienteVisible(m.nombre_cliente || this.clienteNombre || '');
      this.qCliente = this.clienteNombre;
      if (m.cabecera) {
        this.puedeEditarCabecera = !!m.cabecera.puede_editar;
        this.puedeEditarLista = m.cabecera.puede_editar_lista != null
          ? !!m.cabecera.puede_editar_lista
          : this.puedeEditarCabecera;
        this.puedeEditarCondicion = m.cabecera.puede_editar_condicion != null
          ? !!m.cabecera.puede_editar_condicion
          : this.puedeEditarCabecera;
        this.puedeEditarVencimiento = m.cabecera.puede_editar_vencimiento != null
          ? !!m.cabecera.puede_editar_vencimiento
          : this.puedeEditarCabecera;
        this.puedeEditarDescPie = m.cabecera.puede_editar_descuento_pie != null
          ? !!m.cabecera.puede_editar_descuento_pie
          : this.puedeEditarCabecera;
        this.puedeEditarDescRenglon = m.cabecera.puede_editar_descuento_renglon != null
          ? !!m.cabecera.puede_editar_descuento_renglon
          : this.puedeEditarCabecera;
        this.puedeEditarPrecioLinea = m.cabecera.puede_editar_precio_linea != null
          ? !!m.cabecera.puede_editar_precio_linea
          : this.puedeEditarCabecera;
        this.cabecera = cabeceraConDisplay(m.cabecera);
        this.listaId = Number(this.cabecera?.lista_id || m.lista_id || 1);
        this._cargarCatalogosCabecera();
      }
      // Lista de precios en solo lectura (nombre + PDF cuando el backend los provea).
      const lp = m.lista_precio || m.listaPrecio || '';
      if (lp && typeof lp === 'object') {
        this.listaPrecio = String(lp.nombre || lp.name || (lp.codigo != null ? `Lista ${lp.codigo}` : '')).trim();
      } else {
        this.listaPrecio = String(lp || '').trim();
      }
      this.listaPrecioPdfUrl = String(
        m.lista_precio_pdf_url || m.lista_precios_pdf || m.listaPrecioPdf || '',
      ).trim();
      this.listaId = Number(m.lista_id || 1);
      this.sucursales = this._ordenarSucursalesAsc(m.sucursales || []);
      for (const s of this.sucursales) {
        const key = String(s.id_cliente_domicilio);
        if (this.transportesPorDomicilio[key] === undefined) {
          this.transportesPorDomicilio[key] = Number(s.id_transporte) || null;
        }
      }
      this.articulos = (m.articulos || []).map(a => ({
        id_articulo: a.id_articulo,
        id_manual: a.id_manual || a.codigo || '',
        codartprov: a.codartprov || '',
        codigo: a.codigo || a.id_manual || '',
        nombre: a.nombre || a.descripcion || '',
        descripcion: a.descripcion || a.nombre || '',
        // Precio real del motor de precios para la lista del cliente (REQ-MAS-07).
        precio_unitario_neto: Number(a.precio_unitario_neto || a.precio_lista1 || 0),
        precio_lista1: Number(a.precio_lista1 || 0),
        porcentaje_descuento: Number(a.porcentaje_descuento || 0),
        alicuota_iva: Number(a.alicuota_iva ?? 21),
        impuesto_interno_pct: Number(a.impuesto_interno_pct || 0),
        multiplo_cantidad_vta: Number(a.multiplo_cantidad_vta || 0),
        multiplo_empaque: Number(a.multiplo_empaque || multiploEmpaque(a)),
        stock_disponible_packs: a.stock_disponible_packs != null && a.stock_disponible_packs !== undefined
          ? Number(a.stock_disponible_packs)
          : null,
      }));
      this.celdas = m.celdas || {};
      this.celdasInvalidas = {};
      // Descuentos por fila (REQ-MAS-08/09): mapa id_articulo → % renglón efectivo.
      this.descuentosFila = m.descuentos_fila || {};
      this.descPiePct = Number(m.desc_pie_pct || 0);
      this.ultimoError = m.ultimo_error || {};
      // Modo simple + metadata de origen (REQ-PSU-02/03) y crédito hero.
      if (String(m.modo || '') === 'simple') {
        this.modoSimple = true;
        this.contextoAbierto = true;
      }
      if (this.modoSimple && this.sucursales[0]) {
        this._aplicarSucursal(this.sucursales[0]);
        if (!this.opcionesSucursal.length && this.idCliente) {
          this.cargarOpcionesSucursal(this.idCliente);
        }
      }
      this.codMovOrigen = m.cod_mov_origen || null;
      // Revalidar PED origen al recuperar borrador (puede haber dejado de ser Pendiente).
      const origen = m.origen_pedido || null;
      if (this.codMovOrigen && origen) {
        this.pedidoCodMov = origen.cod_mov || this.codMovOrigen;
        this.pedidoNro = String(origen.nro_comprobante || this.pedidoNro || '').trim();
        this.pedidoEstado = String(origen.estado || '').trim();
        this.puedeAnularPedido = !!origen.puede_anular;
        this.pedidoEditable = origen.editable !== false && !!origen.puede_anular;
        if (!this.puedeAnularPedido) {
          this.mostrarAviso(
            `El PED ${this.pedidoNro || this.pedidoCodMov} está en «${this.pedidoEstado || 'otro estado'}» y ya no se puede anular. Solo consulta; usá «Repetir» para un pedido nuevo.`,
            'warning',
            'Pedido no editable',
          );
        }
        // URL refleja consulta del PED (no un borrador “activo” confuso).
        if (this.draftId && this.pedidoCodMov) {
          history.replaceState(
            null,
            '',
            `?modo=simple&draft=${this.draftId}&cod_mov=${this.pedidoCodMov}`,
          );
        }
      }
      if (m.credito) this.credito = m.credito;
      if (!this.clienteNombre) {
        const c = this.clientes.find(x => String(x.id_cliente) === String(this.idCliente));
        if (c) {
          this.clienteNombre = this._nombreClienteVisible(c.nombre || c.etiqueta || '');
          this.qCliente = this.clienteNombre;
        }
      }
      this.marcarTotalesEstimados();
      this.$nextTick(() => this._syncTotalesBarLayout());
    },
    async _cargarCatalogosCabecera() {
      if (!this.urls.condiciones_venta && !this.urls.lista_precio) return;
      const qCv = this.cabecera?.id_condventa != null
        ? `?id_condventa=${this.cabecera.id_condventa}`
        : '';
      const qLista = this.cabecera?.lista_id != null
        ? `?cod_lista_cliente=${this.cabecera.lista_id}`
        : '';
      const tasks = [];
      if (this.urls.condiciones_venta) {
        tasks.push(this.getJson(`${this.urls.condiciones_venta}${qCv}`));
      }
      if (this.urls.lista_precio) {
        tasks.push(this.getJson(`${this.urls.lista_precio}${qLista}`));
      }
      const results = await Promise.all(tasks);
      let i = 0;
      if (this.urls.condiciones_venta) {
        const data = results[i++];
        if (Array.isArray(data)) this.condicionesVenta = data;
      }
      if (this.urls.lista_precio) {
        const data = results[i++];
        if (Array.isArray(data)) this.listasPrecio = data;
      }
    },
    _recalcVencimientoDisplay() {
      if (!this.cabecera) return;
      const fp = this.cabecera.fecha_pedido || displayToIso(this.cabecera.fecha_pedido_display);
      if (!fp) return;
      this.cabecera.fecha_pedido = fp;
      const cv = this.condicionesVenta.find(
        (c) => Number(c.Codigo) === Number(this.cabecera.id_condventa),
      );
      const dias = cv ? Number(cv.Dias || 0) : Number(this.cabecera.dias_condicion || 0);
      const ven = addDaysIso(fp, dias);
      if (ven) {
        this.cabecera.vencimiento = ven;
        if (!this.puedeEditarVencimiento) {
          this.cabecera.vencimiento_display = isoToDisplay(ven);
        }
      }
    },
    onCabeceraFechaChange(campo) {
      if (!this.cabecera) return;
      const map = {
        fecha_pedido: 'fecha_pedido_display',
        fecha_entrega: 'fecha_entrega_display',
        vencimiento: 'vencimiento_display',
      };
      const iso = displayToIso(this.cabecera[map[campo]]);
      if (!iso) return;
      this.cabecera[campo] = iso;
      if (campo === 'fecha_pedido') this._recalcVencimientoDisplay();
      if (campo === 'vencimiento' && !this.puedeEditarVencimiento) {
        this._recalcVencimientoDisplay();
      }
    },
    /**
     * Cambio desde `input type="date"` (valor ISO ligado a `cabecera[campo]`).
     * Sincroniza el espejo `*_display` (dd/MM/yyyy) y reutiliza la lógica
     * existente (recalcular vencimiento) vía `onCabeceraFechaChange`.
     */
    onCabeceraFechaIso(campo) {
      if (!this.cabecera) return;
      const map = {
        fecha_pedido: 'fecha_pedido_display',
        fecha_entrega: 'fecha_entrega_display',
        vencimiento: 'vencimiento_display',
      };
      this.cabecera[map[campo]] = isoToDisplay(this.cabecera[campo]) || '';
      this.onCabeceraFechaChange(campo);
    },
    onCabeceraCondicionChange() {
      if (!this.cabecera || !this.puedeEditarCondicion) return;
      const cv = this.condicionesVenta.find(
        (c) => Number(c.Codigo) === Number(this.cabecera.id_condventa),
      );
      if (cv) {
        this.cabecera.cond_venta = cv.Descripcion;
        this.cabecera.dias_condicion = Number(cv.Dias || 0);
      }
      this._recalcVencimientoDisplay();
    },
    async onCabeceraListaChange() {
      if (!this.cabecera || !this.puedeEditarLista) return;
      const nueva = Number(this.cabecera.lista_id || 1);
      const actual = Number(this.listaId || 1);
      if (nueva === actual) return;
      if (!this.articulos.length || !this.draftId) {
        this.listaId = nueva;
        return;
      }
      this.cabecera.lista_id = actual;
      this.listaIdPendiente = nueva;
      this.listaChangeOpen = true;
    },
    _cerrarCambioLista() {
      this.listaChangeOpen = false;
      this.listaIdPendiente = null;
    },
    async confirmarCambioLista(recalcular) {
      const nueva = Number(this.listaIdPendiente || 0);
      if (!nueva) {
        this._cerrarCambioLista();
        return;
      }
      if (this.cabecera) this.cabecera.lista_id = nueva;
      this.listaId = nueva;
      this._cerrarCambioLista();
      if (recalcular && this.urls.recalcular_precios && this.draftId) {
        const { data } = await this.postJson(this.urls.recalcular_precios, {
          draft_id: this.draftId,
          lista_id: nueva,
        });
        if (!data.ok) {
          this.mostrarAviso(data.error || 'No se pudieron recalcular los precios.', 'error');
          return;
        }
        if (data.matriz) this.aplicarMatriz(data.matriz);
        this.flashGuardado();
      }
      this.marcarTotalesEstimados();
    },
    /** Expande/compacta la sección «Contexto comercial» (persistido por sesión). */
    toggleContexto() {
      this.contextoAbierto = !this.contextoAbierto;
      try {
        sessionStorage.setItem('pm-contexto-abierto', this.contextoAbierto ? '1' : '0');
      } catch { /* sessionStorage no disponible */ }
    },
    _payloadCabecera() {
      return payloadCabeceraApi(this.cabecera, {
        puedeEditar: this.puedeEditarCabecera,
        puedeEditarLista: this.puedeEditarLista,
        puedeEditarCondicion: this.puedeEditarCondicion,
        puedeEditarVencimiento: this.puedeEditarVencimiento,
      });
    },
    async buscarClientes() {
      if (!this.urls.clientes) return;
      this.cargandoCli = true;
      try {
        const data = await this.getJson(this.urls.clientes + '?q=' + encodeURIComponent(this.qCliente || ''));
        if (data.ok) {
          this.clientes = data.items || [];
          this.idxCli = 0;
        } else {
          if (data.error) this.mostrarAviso(data.error, 'error');
          this.clientes = [];
        }
      } catch {
        this.mostrarAviso('No se pudo cargar la lista de clientes.', 'error');
        this.clientes = [];
      } finally {
        this.cargandoCli = false;
      }
    },
    async abrirCliente() {
      if (!this.clienteSel) return;
      if (this.abriendo) return;
      if (this.modoSimple && !this.idDomicilioInicial) {
        const sucursales = this.opcionesSucursal.length
          ? this.opcionesSucursal
          : await this.cargarOpcionesSucursal(this.clienteSel);
        if (!sucursales.length) {
          this.mostrarAviso('Este cliente no tiene sucursales activas.', 'error');
        } else {
          this.mostrarAviso('Elegí la sucursal del pedido.', 'info');
          this.panelSuc = sucursales.length > 1;
        }
        return;
      }
      const domicilioActual = this.sucursales[0]?.id_cliente_domicilio;
      if (
        this.draftId
        && String(this.idCliente) === String(this.clienteSel)
        && (!this.modoSimple || Number(domicilioActual) === Number(this.idDomicilioInicial))
      ) return;
      this.abriendoEsPedido = false;
      this.abriendo = true; this.error = ''; this.mensajeOk = '';
      const body = { id_cliente: Number(this.clienteSel) };
      if (this.modoSimple) {
        body.modo = 'simple';
        body.id_domicilio = Number(this.idDomicilioInicial);
      }
      const { data } = await this.postJson(this.urls.abrir, body);
      this.abriendo = false;
      if (!data.ok) { this.mostrarAviso(data.error || 'No se pudo abrir.', 'error'); return; }
      // Cliente nuevo elegido a mano: no arrastra PED cargado previo.
      this._resetPedidoCargado();
      this.aplicarMatriz(data.matriz);
      if (this.puedeImportarExcel) void this.cargarMarcasPlantilla();
      const c = this.clientes.find(x => String(x.id_cliente) === String(this.clienteSel));
      if (c) {
        this.clienteNombre = this._nombreClienteVisible(c.nombre || c.etiqueta || this.clienteNombre);
        this.qCliente = this.clienteNombre;
      }
      this._replaceHistoryDraft();
    },
    async abrirDraft(id) {
      this.abriendoEsPedido = false;
      this.abriendo = true; this.error = '';
      const body = { draft_id: Number(id) };
      if (this.modoSimple) body.modo = 'simple';
      if (this.readonly) body.readonly = true;
      const { data } = await this.postJson(this.urls.abrir, body);
      this.abriendo = false;
      if (!data.ok) { this.mostrarAviso(data.error || 'No se pudo recuperar el borrador.', 'error'); return; }
      this.aplicarMatriz(data.matriz);
      if (this.puedeImportarExcel) void this.cargarMarcasPlantilla();
    },
    /** Reemplaza la URL preservando modo=simple + draft para F5/bookmark. */
    _replaceHistoryDraft() {
      if (!this.draftId) return;
      const modoQ = this.modoSimple ? 'modo=simple&' : '';
      const roQ = this.readonly ? '&readonly=1' : '';
      history.replaceState(null, '', `?${modoQ}draft=${this.draftId}${roQ}`);
    },
    _resetPedidoCargado() {
      this.detalleComprobante = '';
      this.observacionInterna = '';
      this.pedidoCodMov = null;
      this.pedidoNro = '';
      this.pedidoEstado = '';
      this.pedidoEditable = true;
      this.pedidoRepetido = false;
      this.puedeAnularPedido = false;
      this.emailCliente = '';
      this.advertenciasCarga = [];
    },
    /**
     * Carga un PED (``cod_mov``) en un borrador simple. Con ``repetir`` copia las
     * líneas a un borrador nuevo sin anular el origen (REQ-PSU-07/CAR-008).
     */
    async abrirPedido(cod, repetir = false, consulta = false) {
      const codMov = Number(cod);
      if (!Number.isFinite(codMov) || codMov <= 0 || !this.urls.abrir_pedido) return;
      this.abriendoEsPedido = true;
      this.abriendo = true;
      this.error = '';
      this.mensajeOk = '';
      const body = {
        cod_mov: codMov,
        repetir: !!repetir,
      };
      if (consulta) body.consulta = true;
      const { data } = await this.postJson(this.urls.abrir_pedido, body);
      this.abriendo = false;
      if (!data.ok) {
        this.mostrarAviso(data.error || 'No se pudo cargar el pedido.', 'error');
        return;
      }
      this.modoSimple = true;
      this.aplicarMatriz(data.matriz);
      this._aplicarPedidoInfo(data.pedido, data.advertencias);
      const esConsulta = consulta || !!(data.pedido && data.pedido.consulta);
      if (this.draftId) {
        const codQ = this.pedidoCodMov ? `&cod_mov=${this.pedidoCodMov}` : '';
        if (esConsulta) {
          history.replaceState(null, '', `?modo=simple${codQ}&consulta=1`);
        } else {
          history.replaceState(null, '', `?modo=simple&draft=${this.draftId}${codQ}`);
        }
      }
    },
    _aplicarPedidoInfo(info, advertencias) {
      const p = info || {};
      this.detalleComprobante = String(p.observaciones || '');
      this.observacionInterna = String(p.observacion_interna || '');
      if (p.forma_entrega) this.formaEntrega = p.forma_entrega;
      if (p.id_ruta) this.idRuta = Number(p.id_ruta);
      if (p.id_repartidor) this.idRepartidor = Number(p.id_repartidor);
      if (p.operador_logistico) this.operadorLogistico = p.operador_logistico;
      if (p.id_cliente_domicilio && p.id_transporte) {
        this.transportesPorDomicilio[String(p.id_cliente_domicilio)] = Number(p.id_transporte);
      }
      if (p.id_cliente_domicilio && p.nro_seguimiento) {
        this.numerosSeguimientoPorDomicilio[String(p.id_cliente_domicilio)] = p.nro_seguimiento;
      }
      this.pedidoCodMov = p.cod_mov || null;
      this.pedidoNro = String(p.nro_comprobante || '').trim();
      this.pedidoEstado = String(p.estado || '').trim();
      this.pedidoEditable = p.editable !== false;
      this.pedidoRepetido = !!p.repetido;
      this.puedeAnularPedido = !!p.puede_anular;
      this.emailCliente = String(p.email_cliente || '').trim();
      this.advertenciasCarga = Array.isArray(advertencias) ? advertencias : [];
      if (p.repetido) {
        this.mostrarAviso('Pedido copiado a un borrador nuevo. Revisá y confirmá para generar un PED.', 'success');
      } else if (this.pedidoSoloConsulta) {
        // Badge del hero ya muestra nro + estado; aviso corto sin repetir el PED.
        this.mostrarAviso('Pedido en solo lectura.', 'info');
      }
      // Avisos de conversión/redondeo al cargar el PED (prioridad sobre el info anterior).
      if (this.advertenciasCarga.length) {
        this.mostrarAviso(this.advertenciasCarga.join('\n'), 'warning', 'Avisos al cargar el pedido');
      }
    },
    celda(idArt, idDom) {
      return this.celdas[idArt + ':' + idDom] || '';
    },
    celdaInvalida(idArt, idDom) {
      return !!this.celdasInvalidas[idArt + ':' + idDom];
    },
    _marcarCeldaInvalida(idArt, idDom, invalido) {
      const key = idArt + ':' + idDom;
      if (invalido) this.celdasInvalidas[key] = true;
      else delete this.celdasInvalidas[key];
    },
    _artPorId(idArt) {
      return (this.articulos || []).find(
        (a) => String(a.id_articulo) === String(idArt),
      );
    },
    _escanearInfraccionesMultiplo() {
      const out = [];
      for (const art of this.articulos || []) {
        const multiplo = multiploEmpaque(art);
        if (multiplo <= 1) continue;
        for (const su of this.sucursales || []) {
          const idDom = su.id_cliente_domicilio;
          const qty = parseFloat(this.celda(art.id_articulo, idDom));
          if (isNaN(qty) || qty <= 0) continue;
          if (cantidadOk(qty, multiplo)) continue;
          out.push({
            id_articulo: art.id_articulo,
            id_cliente_domicilio: idDom,
            codigo: art.codigo || art.id_manual || '',
            nombre: art.nombre || art.descripcion || '',
            cantidad: qty,
            multiplo_empaque: multiplo,
          });
          this._marcarCeldaInvalida(art.id_articulo, idDom, true);
        }
      }
      return out;
    },
    _lineaInfraccionMultiplo(item) {
      const cod = item.codigo ? `${item.codigo} — ` : '';
      const nom = item.nombre || `Art. ${item.id_articulo}`;
      return `${cod}${nom}: ${item.cantidad} (empaque ${item.multiplo_empaque})`;
    },
    _mostrarModalMultiploCelda(idArt, idDom, qty, multiplo, onClose) {
      const art = this._artPorId(idArt);
      const cod = (art && (art.codigo || art.id_manual)) || '';
      const nom = (art && (art.nombre || art.descripcion)) || `Art. ${idArt}`;
      const sugerencia = sugerenciaMultiplo(qty, multiplo);
      const lineas = [
        `${cod ? cod + ' — ' : ''}${nom}`,
        `Cantidad ingresada: ${qty}`,
        `Unidad de empaquetado: ${multiplo}`,
      ];
      if (sugerencia) lineas.push(sugerencia);
      this.abrirDialogo('aviso', {
        titulo: 'Cantidad inválida',
        mensaje: lineas.join('\n'),
        confirmarTexto: 'Entendido',
        variante: 'warning',
        onConfirm: () => {
          if (typeof onClose === 'function') onClose();
          else {
            const el = this._qtyInputVisible(idArt, idDom);
            if (el) {
              el.focus();
              el.select && el.select();
            }
          }
        },
      });
      const el = this._qtyInputVisible(idArt, idDom);
      if (el) this._dialogFocoPrevio = el;
    },
    _mostrarModalListaInfracciones(infracciones) {
      const lineas = infracciones.map((it) => this._lineaInfraccionMultiplo(it));
      this.abrirDialogo('aviso', {
        titulo: 'Cantidades inválidas',
        mensaje: [
          'Corregí las cantidades antes de continuar. Deben ser múltiplo de la unidad de empaquetado:',
          '',
          ...lineas,
        ].join('\n'),
        confirmarTexto: 'Entendido',
        variante: 'warning',
      });
    },
    fmtPrecio(v) {
      const n = Number(v);
      if (!n && n !== 0) return '—';
      return n.toLocaleString('es-AR', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    },
    /** Packs enteros/tabular para columna stock (valor > 0). */
    fmtStockPacks(v) {
      if (v == null || v === undefined) return '—';
      const n = Number(v);
      if (Number.isNaN(n)) return '—';
      return Math.floor(n).toLocaleString('es-AR');
    },
    /** Sublínea PWA: «stock 12» / «sin stock» / «stock —». */
    stockPacksTexto(art) {
      const v = art?.stock_disponible_packs;
      if (v == null || v === undefined) return 'stock —';
      const n = Number(v);
      if (Number.isNaN(n) || n === 0) return 'sin stock';
      return `stock ${this.fmtStockPacks(v)}`;
    },
    _mapArticuloItem(it) {
      return {
        id_articulo: it.id_articulo || it.IDArt,
        id_manual: it.id_manual || '',
        codartprov: it.codartprov || '',
        marca_id: it.marca_id || null,
        rubro_id: it.rubro_id || null,
        subrubro_id: it.subrubro_id || null,
        codigo: it.id_manual || it.codigo || '',
        nombre: it.nombre || it.descripcion || '',
        descripcion: it.nombre || it.descripcion || '',
        precio_unitario_neto: Number(it.precio_unitario_neto || it.precio_lista1 || 0),
        precio_lista1: Number(it.precio_lista1 || 0),
        alicuota_iva: Number(it.alicuota_iva ?? 21),
        stock_disponible_packs: it.stock_disponible_packs != null && it.stock_disponible_packs !== undefined
          ? Number(it.stock_disponible_packs)
          : null,
        multiplo_cantidad_vta: Number(it.multiplo_cantidad_vta || 0),
        multiplo_empaque: Number(it.multiplo_empaque || multiploEmpaque(it)),
        foto_url: it.foto_url || '',
        impuesto_interno_pct: Number(it.impuesto_interno_pct || 0),
      };
    },
    _mapArticuloFila(a) {
      const mapped = this._mapArticuloItem(a);
      return {
        ...mapped,
        id_articulo: Number(mapped.id_articulo),
        porcentaje_descuento: Number(a.porcentaje_descuento || 0),
      };
    },
    _sumaPacksFilaNumerica(idArt) {
      let s = 0;
      for (const su of this.sucursales || []) {
        const v = parseFloat(this.celda(idArt, su.id_cliente_domicilio));
        if (!Number.isNaN(v)) s += v;
      }
      return s;
    },
    _iniciarEspera(msg) {
      this.esperaMensaje = msg || 'Procesando…';
      this.esperaOperacion = true;
    },
    _finEspera() {
      this.esperaOperacion = false;
    },
    _limpiarSeleccionArticulos() {
      this.articulosSeleccionados = {};
      this.cantidadesSeleccionadas = {};
    },
    estaSeleccionado(a) {
      const id = this._idArticuloKey(a);
      return !!(id && (this.articulosSeleccionados || {})[id]);
    },
    estaEnTabla(a) {
      const id = Number(a?.id_articulo ?? a?.IDArt ?? 0);
      if (!id) return false;
      return (this.articulos || []).some((x) => Number(x.id_articulo) === id);
    },
    _textoBusquedaArticulo(a) {
      return [
        a?.id_manual,
        a?.codigo,
        a?.nombre,
        a?.descripcion,
        a?.id_articulo != null ? String(a.id_articulo) : '',
      ]
        .map((x) => String(x || '').trim())
        .filter(Boolean)
        .join(' ')
        .toLowerCase();
    },
    coincideBusquedaTabla(art) {
      const q = (this.qTabla || '').trim().toLowerCase();
      if (!q) return true;
      return this._textoBusquedaArticulo(art).includes(q);
    },
    contadorFilasTablaVisible() {
      const q = (this.qTabla || '').trim();
      if (!q) return (this.articulos || []).length;
      return (this.articulos || []).filter((a) => this.coincideBusquedaTabla(a)).length;
    },
    limpiarBusquedaTabla() {
      this.qTabla = '';
      this.panelTabla = false;
      this.idxTabla = 0;
      this.filaResaltadaId = null;
    },
    abrirPanelTabla() {
      this.panelTabla = true;
    },
    moverSelTabla(delta) {
      const n = this.sugerenciasTabla.length;
      if (!n) return;
      this.idxTabla = (this.idxTabla + delta + n) % n;
    },
    aplicarSugerenciaTablaActiva() {
      const item = this.sugerenciasTabla[this.idxTabla];
      if (item) this.seleccionarFilaTabla(item);
    },
    seleccionarFilaTabla(art) {
      const id = Number(art?.id_articulo);
      if (!id) return;
      this.qTabla = art.id_manual || art.nombre || String(id);
      this.panelTabla = false;
      this.idxTabla = 0;
      this.irAFilaArticulo(id);
    },
    irAFilaArticulo(idArt, { scroll = true, flash = true } = {}) {
      const id = Number(idArt);
      if (!id) return;
      if (flash) {
        this.filaResaltadaId = id;
        clearTimeout(this._flashFilaTimer);
        this._flashFilaTimer = setTimeout(() => {
          this.filaResaltadaId = null;
        }, 2500);
      }
      if (!scroll) return;
      this.$nextTick(() => {
        const mid = this.$refs.pmZoneMid;
        const row = mid?.querySelector(`tr[data-pm-fila="${id}"]`)
          || document.querySelector(`[data-pm-fila="${id}"]`);
        if (row && mid) {
          const top = row.offsetTop - (mid.clientHeight / 2) + (row.offsetHeight / 2);
          mid.scrollTop = Math.max(0, top);
          const leftScroll = this.$refs.pmZoneLeftScroll;
          const rightScroll = this.$refs.pmZoneRightScroll;
          if (leftScroll) leftScroll.scrollTop = mid.scrollTop;
          if (rightScroll) rightScroll.scrollTop = mid.scrollTop;
        } else if (row) {
          row.scrollIntoView({ behavior: 'smooth', block: 'center' });
        }
      });
    },
    _idArticuloKey(a) {
      const n = Number(a?.id_articulo ?? a?.IDArt ?? 0);
      return n > 0 ? String(n) : '';
    },
    toggleSeleccionArticulo(a) {
      const id = this._idArticuloKey(a);
      if (!id) return;
      const estaba = Boolean((this.articulosSeleccionados || {})[id]);
      const next = { ...(this.articulosSeleccionados || {}) };
      if (!estaba) next[id] = this._mapArticuloItem(a);
      else delete next[id];
      this.articulosSeleccionados = next;
      if (this.modoSimple) {
        if (estaba) delete this.cantidadesSeleccionadas[id];
        else this.cantidadesSeleccionadas[id] = Number(this.celda(id, this.sucursales[0]?.id_cliente_domicilio)) || 1;
      }
    },
    abrirSeleccionSimple() {
      if (!this.modoSimple || !this.cantidadSeleccionados) return;
      document.activeElement?.blur?.();
      this.cerrarPanelArt();
      this.seleccionSimpleAbierta = true;
    },
    abrirTecladoCantidad(articulo, origen) {
      if (!this.modoSimple || !this.matrizEditable || this.guardandoCantidadSimple) return;
      const id = this._idArticuloKey(articulo);
      if (!id || !['seleccion', 'carrito'].includes(origen)) return;
      document.activeElement?.blur?.();
      this.tecladoCantidadOrigen = origen;
      this.tecladoCantidadId = id;
      this.tecladoCantidadValor = String(origen === 'seleccion'
        ? this.cantidadesSeleccionadas[id] ?? 1
        : this.cantidadesCarrito[id] ?? this.celda(id, this.sucursales[0]?.id_cliente_domicilio) ?? 0);
      this.tecladoCantidadReemplazar = true;
      this.tecladoCantidadAbierto = true;
    },
    teclaCantidad(digito) {
      if (!this.tecladoCantidadAbierto) return;
      const tecla = String(digito);
      if (tecla === 'borrar') {
        this.tecladoCantidadValor = this.tecladoCantidadReemplazar ? '' : this.tecladoCantidadValor.slice(0, -1);
        this.tecladoCantidadReemplazar = false;
        return;
      }
      if (tecla === 'limpiar') {
        this.tecladoCantidadValor = '';
        this.tecladoCantidadReemplazar = false;
        return;
      }
      if (tecla === '.') {
        if (this.tecladoCantidadReemplazar) this.tecladoCantidadValor = '0.';
        else if (!this.tecladoCantidadValor.includes('.')) this.tecladoCantidadValor = (this.tecladoCantidadValor || '0') + '.';
      } else if (/^[0-9]$/.test(tecla)) {
        if (this.tecladoCantidadReemplazar) this.tecladoCantidadValor = tecla;
        else if ((this.tecladoCantidadValor.split('.')[1] || '').length < 3) {
          this.tecladoCantidadValor = this.tecladoCantidadValor === '0' ? tecla : this.tecladoCantidadValor + tecla;
        }
      }
      this.tecladoCantidadReemplazar = false;
    },
    ajustarTecladoCantidad(delta) {
      const actual = Number(this.tecladoCantidadValor || 0);
      this.tecladoCantidadValor = String(Math.max(0, Math.round((actual + delta) * 1000) / 1000));
      this.tecladoCantidadReemplazar = true;
    },
    aceptarTecladoCantidad() {
      const valor = Number(this.tecladoCantidadValor);
      if (!String(this.tecladoCantidadValor).trim() || !Number.isFinite(valor) || valor < 0
          || (this.tecladoCantidadOrigen === 'seleccion' && valor === 0)) {
        this.mostrarAviso('Ingresá una cantidad válida mayor que cero.', 'error');
        return;
      }
      if (this.tecladoCantidadOrigen === 'seleccion') this.cantidadesSeleccionadas[this.tecladoCantidadId] = valor;
      else this.cantidadesCarrito[this.tecladoCantidadId] = String(valor);
      this.tecladoCantidadAbierto = false;
    },
    abrirCarritoSimple() {
      if (!this.modoSimple) return;
      this.cantidadesCarrito = Object.fromEntries(this.carritoItems.map((art) => [
        String(art.id_articulo),
        String(this.celda(art.id_articulo, this.sucursales[0].id_cliente_domicilio)),
      ]));
      this.carritoAbierto = true;
    },
    solicitarVaciarCarritoSimple() {
      if (!this.modoSimple || !this.matrizEditable || !this.carritoItems.length || this.vaciandoCarritoSimple) return;
      this.abrirDialogo('vaciar', {
        titulo: 'Vaciar carrito',
        mensaje: 'Se quitarán todos los artículos de este pedido. ¿Querés continuar?',
        confirmarTexto: 'Quitar todos',
        cancelarTexto: 'Conservar artículos',
        onConfirm: () => this.vaciarCarritoSimple(),
      });
    },
    async vaciarCarritoSimple() {
      if (!this.modoSimple || !this.matrizEditable || !this.carritoItems.length || this.vaciandoCarritoSimple) return false;
      if (!this.draftId || !this.urls.vaciar_carrito_simple) {
        this.mostrarAviso('No se encontró el borrador del pedido.', 'error');
        return false;
      }
      this.vaciandoCarritoSimple = true;
      this._iniciarEspera('Quitando artículos del carrito…');
      try {
        await this._yieldUi();
        const { data } = await this.postJson(this.urls.vaciar_carrito_simple, { draft_id: this.draftId });
        if (!data?.ok || !data.matriz) {
          this.mostrarAviso(data?.error || 'No se pudo vaciar el carrito.', 'error');
          return false;
        }
        this.aplicarMatriz(data.matriz);
        this.cantidadesCarrito = {};
        this.carritoEnLineaAbierto = false;
        this.mostrarAviso('Se quitaron todos los artículos del carrito.', 'success');
        return true;
      } catch {
        this.mostrarAviso('No se pudo vaciar el carrito. Intentá de nuevo.', 'error');
        return false;
      } finally {
        this._finEspera();
        this.vaciandoCarritoSimple = false;
      }
    },
    async agregarArticuloSeleccionadoSimple(articulo) {
      const domicilio = this.sucursales[0]?.id_cliente_domicilio;
      const id = this._idArticuloKey(articulo);
      const cantidad = Number(this.cantidadesSeleccionadas[id]);
      if (!this.modoSimple || !articulo || !domicilio || !this.matrizEditable) return false;
      if (!Number.isFinite(cantidad) || cantidad <= 0) {
        this.mostrarAviso('Ingresá una cantidad mayor que cero.', 'error');
        return false;
      }
      const multiplo = multiploEmpaque(articulo);
      if (!cantidadOk(cantidad, multiplo)) {
        this._mostrarModalMultiploCelda(articulo.id_articulo, domicilio, cantidad, multiplo);
        return false;
      }
      if (!this.articulos.some((item) => Number(item.id_articulo) === Number(id))) {
        this.articulos = [...this.articulos, this._mapArticuloFila(articulo)];
      }
      const guardado = await this.onCelda(id, domicilio, String(cantidad));
      if (guardado) {
        const next = { ...this.articulosSeleccionados };
        delete next[id];
        this.articulosSeleccionados = next;
        delete this.cantidadesSeleccionadas[id];
      }
      return guardado;
    },
    async agregarSeleccionadosSimple() {
      if (!this.modoSimple || this.guardandoCantidadSimple) return;
      const items = this.seleccionadosSimple;
      if (!items.length) return;
      this.guardandoCantidadSimple = true;
      this._iniciarEspera(`Agregando 1 de ${items.length} artículos al carrito…`);
      try {
        await this._yieldUi();
        for (const [indice, articulo] of items.entries()) {
          this.esperaMensaje = `Agregando ${indice + 1} de ${items.length} artículos al carrito…`;
          if (!await this.agregarArticuloSeleccionadoSimple(articulo)) return;
        }
        this.seleccionSimpleAbierta = false;
        this.carritoEnLineaAbierto = false;
        this.abrirCarritoEnLineaSimple();
      } finally {
        this._finEspera();
        this.guardandoCantidadSimple = false;
      }
    },
    async agregarUnoSeleccionadoSimple(articulo) {
      if (this.guardandoCantidadSimple) return;
      this.guardandoCantidadSimple = true;
      this._iniciarEspera('Agregando artículo al carrito…');
      try {
        await this._yieldUi();
        const guardado = await this.agregarArticuloSeleccionadoSimple(articulo);
        if (guardado && !this.cantidadSeleccionados) {
          this.seleccionSimpleAbierta = false;
          this.carritoEnLineaAbierto = false;
          this.abrirCarritoEnLineaSimple();
        }
      } finally {
        this._finEspera();
        this.guardandoCantidadSimple = false;
      }
    },
    async guardarCantidadCarrito(articulo) {
      if (!this.modoSimple || this.guardandoCantidadSimple || !this.matrizEditable) return false;
      const id = String(articulo.id_articulo);
      const domicilio = this.sucursales[0]?.id_cliente_domicilio;
      const valor = String(this.cantidadesCarrito[id] ?? '').trim();
      this.guardandoCantidadSimple = true;
      this._iniciarEspera('Guardando cantidad del carrito…');
      try {
        await this._yieldUi();
        const guardado = await this.onCelda(id, domicilio, valor);
        if (guardado) this.cantidadesCarrito[id] = String(this.celda(id, domicilio));
        return guardado;
      } finally {
        this._finEspera();
        this.guardandoCantidadSimple = false;
      }
    },
    async confirmarDesdeCarritoSimple() {
      if (!this.modoSimple || this.guardandoCantidadSimple) return;
      for (const articulo of [...this.carritoItems]) {
        const id = String(articulo.id_articulo);
        const actual = String(this.celda(id, this.sucursales[0].id_cliente_domicilio));
        if (String(this.cantidadesCarrito[id] ?? actual) !== actual) {
          if (!await this.guardarCantidadCarrito(articulo)) return;
        }
      }
      this.carritoAbierto = false;
      if (this.modoSimple) {
        this.carritoEnLineaAbierto = false;
        this.articulosBusqueda = [];
        this.hayMasGaleriaSimple = false;
        this.paginaGaleriaSimple = 1;
      }
      await this.confirmarLote();
    },
    async abrirFichaArticulo(articulo) {
      if (!this.modoSimple || !articulo) return;
      if (this.busquedaArtMovilActiva) {
        document.activeElement?.blur?.();
        this.cerrarPanelArt();
      }
      this.fichaArticulo = this._mapArticuloItem(articulo);
      this.fichaDetalle = null;
      this.fichaFotoError = false;
      this.fichaArticuloAbierta = true;
      this.fichaCargando = true;
      try {
        const id = Number(this.fichaArticulo.id_articulo);
        const url = `${this.urls.articulos}?id_cliente=${encodeURIComponent(this.idCliente)}`
          + `&detalle_id=${encodeURIComponent(id)}`
          + `&lista_id=${encodeURIComponent(String(this.cabecera?.lista_id || this.listaId || 1))}`
          + this.parametroDomicilioCatalogo();
        const data = await this.getJson(url);
        if (this.fichaArticuloAbierta && Number(this.fichaArticulo?.id_articulo) === id && data?.ok && data.item) {
          this.fichaDetalle = data.item;
          this.fichaArticulo.impuesto_interno_pct = Number(data.item.impuesto_interno_pct || 0);
        }
      } catch {
        // La ficha conserva los datos del catálogo del pedido si el detalle no está disponible.
      } finally {
        if (!this.fichaDetalle && !this.facetasCatalogo.marcas.length && this.urls.articulos && this.idCliente) {
          try {
            const url = `${this.urls.articulos}?id_cliente=${encodeURIComponent(this.idCliente)}&facetas=1`
              + this.parametroDomicilioCatalogo();
            const datos = await this.getJson(url);
            if (datos.ok) {
              this.facetasCatalogo = {
                marcas: datos.marcas || [], rubros: datos.rubros || [], subrubros: datos.subrubros || [],
              };
            }
          } catch {
            // Marca y rubro siguen mostrando «—» si no hay catálogo accesible.
          }
        }
        this.fichaCargando = false;
      }
    },
    nombreFaceta(tipo, id) {
      return (this.facetasCatalogo[tipo] || []).find((item) => String(item.id) === String(id))?.nombre || '—';
    },
    precioFinalArticulo(articulo) {
      const neto = Number(articulo?.precio_unitario_neto || 0);
      return neto * (1 + (Number(articulo?.alicuota_iva || 0) + Number(articulo?.impuesto_interno_pct || 0)) / 100);
    },
    async cambiarVistaCatalogoSimple(vista) {
      if (!this.modoSimple || !['lista', 'galeria'].includes(vista)) return;
      this.vistaCatalogoSimple = vista;
      if (vista === 'galeria' && this.idCliente) {
        if (!this.facetasCatalogo.marcas.length) {
          try {
            const data = await this.getJson(`${this.urls.articulos}?id_cliente=${encodeURIComponent(this.idCliente)}&facetas=1`
              + this.parametroDomicilioCatalogo());
            if (data.ok) this.facetasCatalogo = {
              marcas: data.marcas || [], rubros: data.rubros || [], subrubros: data.subrubros || [],
            };
          } catch { /* La galería sigue disponible aunque no carguen nombres de facetas. */ }
        }
        this.paginaGaleriaSimple = 1;
        await this._fetchArticulos({ q: this.qArt.trim(), todos: true, tam: 24 });
        this.cerrarPanelArt();
      }
    },
    async cargarMasGaleriaSimple() {
      if (!(this.modoSimple && this.vistaCatalogoSimple === 'galeria')
          && !this.catalogoMasivoAbierto) return;
      if (!this.hayMasGaleriaSimple || this.cargandoArt) return;
      const pagina = this.paginaGaleriaSimple + 1;
      await this._fetchArticulos({ q: this.qArt.trim(), todos: true, tam: 24, pagina, append: true });
      this.cerrarPanelArt();
    },
    abrirCarritoEnLineaSimple() {
      if (!this.modoSimple) return;
      this.carritoEnLineaAbierto = !this.carritoEnLineaAbierto;
      if (this.carritoEnLineaAbierto) {
        this.cantidadesCarrito = Object.fromEntries(this.carritoItems.map((art) => [
          String(art.id_articulo), String(this.celda(art.id_articulo, this.sucursales[0].id_cliente_domicilio)),
        ]));
      }
    },
    stockTotalDepositos() {
      return (this.fichaDetalle?.stock_depositos || []).reduce(
        (total, deposito) => total + Math.max(0, Number(deposito.disponible || 0)), 0,
      );
    },
    async abrirFiltrosAvanzados() {
      this.filtrosAvanzadosAbiertos = !this.filtrosAvanzadosAbiertos;
      if (!this.filtrosAvanzadosAbiertos || !this.idCliente || this.facetasCatalogo.marcas.length) return;
      try {
        const url = `${this.urls.articulos}?id_cliente=${encodeURIComponent(this.idCliente)}&facetas=1`
          + this.parametroDomicilioCatalogo();
        const data = await this.getJson(url);
        if (!data.ok) {
          this.mostrarAviso(data.error || 'No se pudieron cargar los filtros.', 'error');
          return;
        }
        this.facetasCatalogo = {
          marcas: data.marcas || [], rubros: data.rubros || [], subrubros: data.subrubros || [],
        };
      } catch {
        this.mostrarAviso('No se pudieron cargar los filtros.', 'error');
      }
    },
    parametrosFiltrosCatalogo() {
      const params = new URLSearchParams();
      if (this.marcaFiltro) params.set('marca_id', this.marcaFiltro);
      if (this.rubroFiltro) params.set('rubro_id', this.rubroFiltro);
      if (this.subrubroFiltro) params.set('subrubro_id', this.subrubroFiltro);
      return params.toString();
    },
    parametroDomicilioCatalogo() {
      const id = this.modoSimple ? Number(this.sucursales[0]?.id_cliente_domicilio || 0) : 0;
      return id > 0 ? `&id_cliente_domicilio=${encodeURIComponent(String(id))}` : '';
    },
    async aplicarFiltrosCatalogo() {
      if (!this.idCliente) return;
      this.catalogoDesplegado = false;
      this.paginaGaleriaSimple = 1;
      await this._fetchArticulos({ q: this.qArt.trim(), todos: true,
        tam: this.modoSimple && this.vistaCatalogoSimple !== 'galeria' ? 5000 : 24 });
    },
    async abrirCatalogoMasivo() {
      if (this.modoSimple || !this.draftId || !this.matrizEditable) return;
      this.catalogoMasivoAbierto = true;
      if (!this.facetasCatalogo.marcas.length) await this.cargarFacetasCatalogo();
      if (!this.articulosBusqueda.length) await this.listarTodosArticulos();
    },
    cerrarCatalogoMasivo() {
      this.catalogoMasivoAbierto = false;
      this._limpiarSeleccionArticulos();
      this.cerrarPanelArt();
    },
    async cambiarVistaCatalogoMasivo(vista) {
      if (this.modoSimple || !['lista', 'galeria'].includes(vista)) return;
      this.vistaCatalogoSimple = vista;
      this.catalogoMasivoAbierto = true;
      this.paginaGaleriaSimple = 1;
      await this._fetchArticulos({ q: this.qArt.trim(), todos: true, tam: 24 });
    },
    async cargarFacetasCatalogo() {
      if (!this.idCliente || !this.urls.articulos) return;
      try {
        const url = `${this.urls.articulos}?id_cliente=${encodeURIComponent(this.idCliente)}&facetas=1`
          + this.parametroDomicilioCatalogo();
        const data = await this.getJson(url);
        if (data.ok) this.facetasCatalogo = {
          marcas: data.marcas || [], rubros: data.rubros || [], subrubros: data.subrubros || [],
        };
      } catch { this.mostrarAviso('No se pudieron cargar las marcas.', 'warning'); }
    },
    async listarCatalogoCompleto() {
      if (!this.idCliente || !this.urls.articulos) return;
      this.qArt = '';
      this.paginaGaleriaSimple = 1;
      this.vistaCatalogoSimple = 'lista';
      this.hayMasGaleriaSimple = false;
      await this._fetchArticulos({ q: '', todos: true, tam: 5000 });
    },
    /** Espacio: marca/desmarca el ítem resaltado del dropdown. */
    onSpaceArt() {
      if (!this.panelArt || !this.articulosBusqueda.length) return;
      const a = this.articulosBusqueda[this.idxArt];
      if (a) this.toggleSeleccionArticulo(a);
    },
    async toggleCatalogo() {
      if (!this.puedeToggleCatalogo) return;
      if (!this.modoSimple) {
        if (this.catalogoMasivoAbierto) this.cerrarCatalogoMasivo();
        else await this.abrirCatalogoMasivo();
        return;
      }
      if (this.catalogoDesplegado) {
        await this.ocultarTodosSinCantidad();
      } else {
        await this.mostrarTodosCatalogo();
      }
    },
    async _yieldUi() {
      await this.$nextTick();
      await new Promise((r) => setTimeout(r, 30));
    },
    async mostrarTodosCatalogo() {
      if (!this.idCliente || !this.urls.articulos || !this.draftId) return;
      this._iniciarEspera('Procesando…');
      await this._yieldUi();
      try {
        const u = `${this.urls.articulos}?id_cliente=${encodeURIComponent(this.idCliente)}`
          + `&lista_id=${encodeURIComponent(String(this.cabecera?.lista_id || this.listaId || 1))}`
          + '&tam=5000&todos=1'
          + this.parametroDomicilioCatalogo()
          + (this.parametrosFiltrosCatalogo() ? `&${this.parametrosFiltrosCatalogo()}` : '');
        const data = await this.getJson(u);
        if (!data.ok) {
          this.mostrarAviso(data.error || 'No se pudo cargar el catálogo.', 'error');
          return;
        }
        if (data.sin_marcas) {
          this.mostrarAviso('No hay marcas asignadas para este cliente en tu territorio.', 'error');
          return;
        }
        if (this.modoSimple) {
          this.articulos = (this.articulos || []).filter(
            (art) => this._sumaPacksFilaNumerica(art.id_articulo) > 0,
          );
        }
        const existentes = new Set((this.articulos || []).map((x) => Number(x.id_articulo)));
        const nuevos = [];
        for (const it of data.items || []) {
          const fila = this._mapArticuloFila(it);
          const id = Number(fila.id_articulo);
          if (!id || existentes.has(id)) continue;
          nuevos.push(fila);
          existentes.add(id);
        }
        if (nuevos.length) {
          this.articulos = [...(this.articulos || []), ...nuevos];
          this.marcarTotalesEstimados();
        }
        this.catalogoDesplegado = true;
      } catch {
        this.mostrarAviso('No se pudo cargar el catálogo.', 'error');
      } finally {
        this._finEspera();
      }
    },
    async ocultarTodosSinCantidad() {
      this._iniciarEspera('Procesando…');
      await this._yieldUi();
      try {
        this.articulos = (this.articulos || []).filter(
          (art) => this._sumaPacksFilaNumerica(art.id_articulo) > 0,
        );
        this.marcarTotalesEstimados();
        this.catalogoDesplegado = false;
      } finally {
        this._finEspera();
      }
    },
    async agregarSeleccionados() {
      const items = Object.values(this.articulosSeleccionados || {});
      if (!items.length) return;
      const usarEspera = items.length > 15;
      if (usarEspera) {
        this._iniciarEspera('Procesando…');
        await this._yieldUi();
      }
      try {
        const existentes = new Set((this.articulos || []).map((x) => Number(x.id_articulo)));
        const nuevos = [];
        let ultimoAgregado = null;
        let duplicados = 0;
        for (const a of items) {
          const id = Number(a.id_articulo || a.IDArt);
          if (!id) continue;
          if (existentes.has(id)) {
            duplicados += 1;
            this.irAFilaArticulo(id);
            continue;
          }
          nuevos.push(this._mapArticuloFila(a));
          existentes.add(id);
          ultimoAgregado = id;
        }
        if (duplicados && !nuevos.length) {
          this.mostrarAviso(
            duplicados === 1
              ? 'Ese artículo ya está en la tabla.'
              : `${duplicados} artículos ya estaban en la tabla.`,
            'info',
          );
        } else if (duplicados) {
          this.mostrarAviso(
            `Se agregaron ${nuevos.length} artículo(s). ${duplicados} ya estaban en la tabla.`,
            'info',
          );
        }
        if (nuevos.length) {
          this.articulos = [...(this.articulos || []), ...nuevos];
          this.marcarTotalesEstimados();
        }
        this.qArt = '';
        this.articulosBusqueda = [];
        this.artBusquedaHecha = false;
        this._limpiarSeleccionArticulos();
        this.cerrarPanelArt();
        if (!this.modoSimple) this.catalogoMasivoAbierto = false;
        if (ultimoAgregado != null) {
          this.focusPrimeraCantidad(ultimoAgregado);
        } else {
          this.focusBuscadorArt();
        }
      } finally {
        if (usarEspera) this._finEspera();
      }
    },
    descFila(idArt) {
      const v = this.descuentosFila[idArt] ?? this.descuentosFila[String(idArt)];
      const n = Number(v);
      return Number.isFinite(n) && n > 0 ? n : '';
    },
    sumaFila(idArt) {
      let s = 0;
      for (const su of this.sucursales) {
        const v = parseFloat(this.celda(idArt, su.id_cliente_domicilio));
        if (!isNaN(v)) s += v;
      }
      return s ? s.toLocaleString('es-AR', { maximumFractionDigits: 3 }) : '—';
    },
    get mostrarTotalesPorSucursal() {
      return (this.articulos || []).length > 1;
    },
    /** Suma packs de todas las líneas para una sucursal. */
    sumaColumnaSucursal(idDom) {
      let s = 0;
      for (const art of this.articulos || []) {
        const v = parseFloat(this.celda(art.id_articulo, idDom));
        if (!isNaN(v)) s += v;
      }
      return s ? s.toLocaleString('es-AR', { maximumFractionDigits: 3 }) : '—';
    },
    /** Suma packs de todas las celdas (para columna Total del pie). */
    sumaTotalMatriz() {
      let s = 0;
      for (const art of this.articulos || []) {
        for (const su of this.sucursales || []) {
          const v = parseFloat(this.celda(art.id_articulo, su.id_cliente_domicilio));
          if (!isNaN(v)) s += v;
        }
      }
      return s ? s.toLocaleString('es-AR', { maximumFractionDigits: 3 }) : '—';
    },
    get alertasUltimoError() {
      const u = this.ultimoError || {};
      return Object.keys(u).map((k) => {
        const v = u[k];
        const texto = typeof v === 'string' ? v : (v && v.error) || JSON.stringify(v);
        if (k === '_lote') return texto;
        return `Sucursal ${k}: ${texto}`;
      });
    },
    solicitarEliminarFila(art) {
      if (!this.matrizEditable || this.eliminandoFilaId) return;
      const id = Number(art?.id_articulo);
      if (!id || !(this.articulos || []).some((a) => Number(a.id_articulo) === id)) return;
      const nombre = art.nombre || art.descripcion || art.id_manual || `#${id}`;
      this.abrirDialogo('eliminar_fila', {
        titulo: 'Eliminar renglón',
        mensaje: `¿Desea eliminar este renglón? ${nombre}. Se quitarán sus cantidades de todas las sucursales.`,
        confirmarTexto: 'Eliminar renglón',
        cancelarTexto: 'Conservar renglón',
        variante: 'danger',
        onConfirm: () => this.eliminarFila(id),
      });
    },
    async eliminarFila(idArt) {
      const id = Number(idArt);
      if (!id || !this.matrizEditable || this.eliminandoFilaId) return false;
      this.eliminandoFilaId = id;
      this.error = '';
      if (this.catalogoDesplegado) this.catalogoDesplegado = false;
      const quitarLocal = () => {
        this.articulos = this.articulos.filter((a) => Number(a.id_articulo) !== id);
        Object.keys(this.celdas || {}).forEach((k) => {
          if (k.startsWith(`${id}:`)) delete this.celdas[k];
        });
        if (this.descuentosFila) {
          delete this.descuentosFila[id];
          delete this.descuentosFila[String(id)];
        }
        this.marcarTotalesEstimados();
      };
      try {
        // Al pulsar el botón, el blur del input puede estar guardando su cantidad.
        // Esperar ese guardado evita que una respuesta tardía recree la fila borrada.
        for (let i = 0; this.guardadosPendientes && i < 200; i += 1) {
          await new Promise((resolve) => setTimeout(resolve, 50));
        }
        if (this.guardadosPendientes) {
          this.mostrarAviso('Todavía se están guardando cantidades. Volvé a intentar.', 'error');
          return false;
        }
        if (!this.draftId || !this.urls.eliminar_fila) {
          quitarLocal();
          return true;
        }
        const { data } = await this.postJson(this.urls.eliminar_fila, {
          draft_id: this.draftId,
          id_articulo: id,
        });
        if (!data.ok) {
          this.mostrarAviso(data.error || 'No se pudo quitar el artículo.', 'error');
          return false;
        }
        // La respuesta contiene solo artículos persistidos con cantidad. Conservar
        // los demás renglones agregados en esta sesión y quitar únicamente el elegido.
        quitarLocal();
        if (data.matriz?.estado) this.draftEstado = data.matriz.estado;
        this.flashGuardado();
        return true;
      } catch {
        this.mostrarAviso('No se pudo quitar el artículo. Volvé a intentar.', 'error');
        return false;
      } finally {
        this.eliminandoFilaId = null;
      }
    },
    async onCelda(idArt, idDom, raw) {
      if (this.readonly || !this.matrizEditable) return false;
      const key = idArt + ':' + idDom;
      const val = String(raw || '').trim();
      const prev = this.celdas[key] || '';
      this.celdas[key] = val;
      this.marcarTotalesEstimados();
      const qtyNum = val === '' ? 0 : parseFloat(val);
      const art = this._artPorId(idArt);
      const multiplo = multiploEmpaque(art || {});
      if (!isNaN(qtyNum) && qtyNum > 0 && !cantidadOk(qtyNum, multiplo)) {
        this._marcarCeldaInvalida(idArt, idDom, true);
        this.celdas[key] = prev;
        this._mostrarModalMultiploCelda(idArt, idDom, qtyNum, multiplo);
        this.marcarTotalesEstimados();
        return false;
      }
      this._marcarCeldaInvalida(idArt, idDom, false);
      this.guardadosPendientes += 1;
      this.guardadoChip = 'Guardando…';
      try {
        const { data } = await this.postJson(this.urls.celda, {
          draft_id: this.draftId,
          id_articulo: idArt,
          id_cliente_domicilio: idDom,
          cantidad_packs: val === '' ? 0 : val,
        });
        if (!data.ok) {
          this.celdas[key] = prev;
          this.marcarTotalesEstimados();
          if (data.code === 'multiplo_empaque' || /empaquetado/i.test(data.error || '')) {
            const mult = Number(data.multiplo_empaque || multiplo);
            this._marcarCeldaInvalida(idArt, idDom, true);
            this._mostrarModalMultiploCelda(idArt, idDom, qtyNum, mult);
            return false;
          }
          this.mostrarAviso(data.error || 'Error al guardar', 'error');
          return false;
        }
        if (data.celda && data.celda.eliminada) delete this.celdas[key];
        else if (data.celda) this.celdas[key] = data.celda.cantidad_packs;
        this.flashGuardado();
        this.marcarTotalesEstimados();
        return true;
      } catch {
        this.celdas[key] = prev;
        this.marcarTotalesEstimados();
        this.mostrarAviso('No se pudo guardar la cantidad. Volvé a intentar.', 'error');
        return false;
      } finally {
        this.guardadosPendientes -= 1;
        if (!this.guardadosPendientes && this.guardadoChip === 'Guardando…') this.guardadoChip = '';
      }
    },
    async onPrecioFila(idArt, raw) {
      if (this.readonly || !this.matrizEditable || !this.puedeEditarPrecioLinea) return;
      if (!this.draftId || !this.urls.precio_fila) return;
      const val = String(raw || '').trim();
      const precio = val === '' ? 0 : Number(val);
      const art = this.articulos.find((a) => Number(a.id_articulo) === Number(idArt));
      const anterior = art?.precio_unitario_neto;
      if (art) art.precio_unitario_neto = precio;
      this.marcarTotalesEstimados();
      this.guardadosPendientes += 1;
      try {
        const { data } = await this.postJson(this.urls.precio_fila, {
          draft_id: this.draftId,
          id_articulo: idArt,
          precio_unitario_neto: val === '' ? 0 : val,
        });
        if (!data.ok) throw new Error(data.error || 'No se pudo guardar el precio.');
        if (data.matriz) this.aplicarMatriz(data.matriz);
        this.flashGuardado();
      } catch (error) {
        if (art) art.precio_unitario_neto = anterior;
        this.marcarTotalesEstimados();
        this.mostrarAviso(error.message || 'No se pudo guardar el precio.', 'error');
      } finally {
        this.guardadosPendientes -= 1;
      }
    },
    _filaTieneCantidad(art) {
      for (const s of this.sucursales || []) {
        const qty = parseFloat(this.celda(art.id_articulo, s.id_cliente_domicilio));
        if (!isNaN(qty) && qty > 0) return true;
      }
      return false;
    },
    _escanearPreciosCero() {
      return (this.articulos || []).filter((art) => (
        this._filaTieneCantidad(art) && Number(art.precio_unitario_neto || 0) <= 0
      ));
    },
    _mostrarModalPreciosCero(arts) {
      const lineas = arts.map((art) => {
        const nom = art.nombre || art.descripcion || `Art. ${art.id_articulo}`;
        return `• ${nom}: precio 0`;
      });
      this.abrirDialogo('aviso', {
        titulo: 'Precios en 0',
        mensaje: [
          'Hay líneas con precio 0. Corregilas antes de continuar:',
          '',
          ...lineas,
        ].join('\n'),
        confirmarTexto: 'Entendido',
        variante: 'warning',
      });
    },
    async onDescFila(idArt, raw) {
      if (this.readonly || !this.matrizEditable || !this.puedeEditarDescRenglon) return;
      if (!this.draftId || !this.urls.descuento_fila) return;
      const val = String(raw || '').trim();
      const pct = val === '' ? 0 : Number(val);
      const anterior = this.descuentosFila[String(idArt)];
      this.descuentosFila[idArt] = pct;
      this.descuentosFila[String(idArt)] = pct;
      this.marcarTotalesEstimados();
      this.guardadosPendientes += 1;
      try {
        const { data } = await this.postJson(this.urls.descuento_fila, {
          draft_id: this.draftId,
          id_articulo: idArt,
          porcentaje_descuento: val === '' ? 0 : val,
        });
        if (!data.ok) throw new Error(data.error || 'No se pudo guardar el descuento.');
        if (data.matriz) this.aplicarMatriz(data.matriz);
        this.flashGuardado();
      } catch (error) {
        if (anterior === undefined) delete this.descuentosFila[String(idArt)];
        else this.descuentosFila[String(idArt)] = anterior;
        this.marcarTotalesEstimados();
        this.mostrarAviso(error.message || 'No se pudo guardar el descuento.', 'error');
      } finally {
        this.guardadosPendientes -= 1;
      }
    },
    async onDescPie(raw) {
      if (this.readonly || !this.matrizEditable || !this.puedeEditarDescPie) return;
      if (!this.draftId || !this.urls.descuento_pie) return;
      const val = String(raw || '').trim();
      const anterior = this.descPiePct;
      this.descPiePct = val === '' ? 0 : Number(val);
      this.marcarTotalesEstimados();
      this.guardadosPendientes += 1;
      try {
        const { data } = await this.postJson(this.urls.descuento_pie, {
          draft_id: this.draftId,
          desc_pie_pct: val === '' ? 0 : val,
        });
        if (!data.ok) throw new Error(data.error || 'No se pudo guardar el descuento de pie.');
        if (data.matriz) this.aplicarMatriz(data.matriz);
        this.flashGuardado();
      } catch (error) {
        this.descPiePct = anterior;
        this.marcarTotalesEstimados();
        this.mostrarAviso(error.message || 'No se pudo guardar el descuento de pie.', 'error');
      } finally {
        this.guardadosPendientes -= 1;
      }
    },
    /** Pie en modo estimado (FE). No dispara preview servidor. */
    marcarTotalesEstimados() {
      this.recalcularPreviewEstimado();
      this.previewFuente = 'estimado';
      if (this.preview) this.preview.warning = '';
    },
    /**
     * Aproximación transparente de totales en el cliente (sin round-trip).
     * Prorratea el desc. de pie sobre líneas y aplica alícuota IVA por artículo.
     */
    recalcularPreviewEstimado() {
      const descPiePct = Math.min(100, Math.max(0, Number(this.descPiePct || 0)));
      const factorPie = 1 - descPiePct / 100;
      let netoBruto = 0;
      const lineas = [];

      for (const art of this.articulos) {
        const idArt = art.id_articulo;
        const precio = Number(art.precio_unitario_neto || 0);
        const rawDesc = this.descuentosFila[idArt] ?? this.descuentosFila[String(idArt)]
          ?? art.porcentaje_descuento ?? 0;
        const pctDescFila = Math.min(100, Math.max(0, Number(rawDesc || 0)));
        const factorFila = 1 - pctDescFila / 100;
        const alic = Number(art.alicuota_iva ?? 21);

        let netoLinea = 0;
        for (const su of this.sucursales) {
          const qty = parseFloat(this.celda(idArt, su.id_cliente_domicilio));
          if (!isNaN(qty) && qty > 0) {
            netoLinea += precio * qty * factorFila;
          }
        }
        if (netoLinea > 0) {
          netoBruto += netoLinea;
          lineas.push({ neto: netoLinea, alic, interno: Number(art.impuesto_interno_pct || 0) });
        }
      }

      const neto = netoBruto * factorPie;
      let iva = 0;
      let impuestoInterno = 0;
      for (const ln of lineas) {
        iva += ln.neto * factorPie * (ln.alic / 100);
        if (this.modoSimple) impuestoInterno += ln.neto * factorPie * (ln.interno / 100);
      }

      this.previewEstimado = {
        neto: roundMoney(neto),
        iva: roundMoney(iva),
        impuesto_interno: roundMoney(impuestoInterno),
        total: roundMoney(neto + iva + impuestoInterno),
      };
    },
    /** Quita avisos informativos de preview que no frenan el confirm. */
    _filtroWarningPreview(raw) {
      const text = String(raw || '').trim();
      if (!text) return '';
      const partes = text.split(/(?<=\.)\s+/).map((p) => p.trim()).filter(Boolean);
      const bloqueantes = partes.filter((p) => {
        if (/tiempo límite/i.test(p)) return false;
        if (/Podés confirmar el lote igualmente/i.test(p)) return false;
        if (/límite recomendado/i.test(p) && /puede demorar/i.test(p)) return false;
        return true;
      });
      return bloqueantes.join(' ');
    },
    /**
     * Preview servidor bajo demanda (botón «Validar totales» o al abrir modal de confirm).
     * No se agenda en cada edición: el pie usa estimado FE.
     */
    async refrescarPreview() {
      if (!this.draftId || !this.urls.preview) return;
      const infracciones = this._escanearInfraccionesMultiplo();
      if (infracciones.length) {
        this._mostrarModalListaInfracciones(infracciones);
        return;
      }
      const preciosCero = this._escanearPreciosCero();
      if (preciosCero.length) {
        this._mostrarModalPreciosCero(preciosCero);
        return;
      }
      if (this._previewTimer) {
        clearTimeout(this._previewTimer);
        this._previewTimer = null;
      }
      const seq = ++this._previewSeq;
      this.previewCargando = true;
      try {
        const { data } = await this.postJson(this.urls.preview, {
          draft_id: this.draftId,
          desc_pie_pct: this.descPiePct,
          ...this._payloadCabecera(),
        });
        if (seq !== this._previewSeq) return;
        if (!data || !data.ok) {
          if (data && data.code === 'precio_cero') {
            this._mostrarModalPreciosCero(data.lineas_precio_cero || this._escanearPreciosCero());
            return;
          }
          this.mostrarAviso((data && (data.error || data.message)) || 'No se pudo validar los totales.', 'error');
          return;
        }
        this.preview = {
          sucursales: data.sucursales || [],
          total_lote: data.total_lote || { neto: 0, iva: 0, total: 0 },
          warning: this._filtroWarningPreview(data.warning || ''),
        };
        this.recalcularPreviewEstimado();
        const serverTotal = Number(this.preview.total_lote.total || 0);
        const estimadoTotal = Number(this.previewEstimado?.total || 0);
        // Timeout / preview vacío: conservar estimado en el pie/modal (no mostrar $0).
        if (data.preview_incompleto || (serverTotal <= 0 && estimadoTotal > 0)) {
          this.previewFuente = 'estimado';
        } else {
          this.previewFuente = 'servidor';
        }
      } finally {
        if (seq === this._previewSeq) {
          this.previewCargando = false;
        }
      }
    },
    totalSucursal(idDom) {
      const s = (this.preview.sucursales || []).find(
        x => String(x.id_cliente_domicilio) === String(idDom),
      );
      return s ? this.money(s.total) : '—';
    },
    flashGuardado() {
      this.guardadoChip = 'Guardado';
      clearTimeout(this._chipTimer);
      this._chipTimer = setTimeout(() => { this.guardadoChip = ''; }, 1500);
    },
    invalidarBusquedaArticulos() {
      ++this._artBusquedaSeq;
      this._articulosBusquedaAbort?.abort();
      this._articulosBusquedaAbort = null;
      this.articulosBusqueda = [];
      this.artBusquedaHecha = false;
      this.cargandoArt = false;
      this.hayMasGaleriaSimple = false;
    },
    async buscarArticulos() {
      if (!this.idCliente || !this.urls.articulos) return;
      const q = (this.qArt || '').trim();
      if (!this.modoSimple && this.catalogoMasivoAbierto && q.length >= 2) {
        await this._fetchArticulos({ q, todos: false, tam: 24 });
        return;
      }
      if (this.modoSimple && this.vistaCatalogoSimple === 'galeria') {
        this.paginaGaleriaSimple = 1;
        await this._fetchArticulos({ q, todos: true, tam: 24 });
        this.cerrarPanelArt();
        return;
      }
      if (q.length < 2) {
        ++this._artBusquedaSeq;
        if (this._articulosBusquedaAbort) {
          this._articulosBusquedaAbort.abort();
          this._articulosBusquedaAbort = null;
        }
        this.articulosBusqueda = [];
        this.artBusquedaHecha = false;
        this.cargandoArt = false;
        return;
      }
      await this._fetchArticulos({ q, todos: false, tam: 20 });
    },
    /**
     * Catálogo completo filtrado (Tercero/Terminado + e-commerce + marcas territorio).
     * Disparado por flecha abajo / botón «ver todos» en desktop y móvil.
     */
    async listarTodosArticulos() {
      if (!this.idCliente || !this.urls.articulos) return;
      this.qArt = '';
      this.paginaGaleriaSimple = 1;
      await this._fetchArticulos({ q: '', todos: true,
        tam: this.catalogoMasivoAbierto || (this.modoSimple && this.vistaCatalogoSimple === 'galeria') ? 24 : 5000 });
    },
    async _fetchArticulos({ q = '', todos = false, tam = 20, pagina = 1, append = false } = {}) {
      if (!this.idCliente || !this.urls.articulos) return;
      if (this._articulosBusquedaAbort) {
        this._articulosBusquedaAbort.abort();
      }
      const seq = ++this._artBusquedaSeq;
      const abortController = new AbortController();
      this._articulosBusquedaAbort = abortController;
      this.cargandoArt = true;
      this.abrirPanelArt();
      let u = this.urls.articulos
        + '?id_cliente=' + this.idCliente
        + '&lista_id=' + (this.cabecera?.lista_id || this.listaId || 1)
        + '&tam=' + encodeURIComponent(String(tam))
        + '&pagina=' + encodeURIComponent(String(pagina))
        + this.parametroDomicilioCatalogo();
      if (tam <= 24) u += '&fotos=1';
      if (todos) u += '&todos=1';
      if (q) u += '&q=' + encodeURIComponent(q);
      const filtros = this.parametrosFiltrosCatalogo();
      if (filtros) u += `&${filtros}`;
      try {
        const data = await this.getJson(u, { signal: abortController.signal });
        if (seq !== this._artBusquedaSeq || abortController.signal.aborted) return;
        if (!data.ok) { if (data.error) this.mostrarAviso(data.error, 'error'); this.articulosBusqueda = []; this.artBusquedaHecha = true; return; }
        if (data.sin_marcas) {
          this.mostrarAviso('No hay marcas asignadas para este cliente en tu territorio.', 'error');
          this.articulosBusqueda = [];
          this.artBusquedaHecha = true;
          return;
        }
        const items = (data.items || []).map((it) => this._mapArticuloItem(it));
        this.articulosBusqueda = append ? [...this.articulosBusqueda, ...items] : items;
        if (tam === 24 && (this.catalogoMasivoAbierto || this.vistaCatalogoSimple === 'galeria')) {
          this.paginaGaleriaSimple = pagina;
          this.hayMasGaleriaSimple = items.length === tam;
        }
        this.idxArt = 0;
        this.artBusquedaHecha = true;
      } catch (error) {
        if (error?.name !== 'AbortError' && seq === this._artBusquedaSeq) {
          this.mostrarAviso('No se pudieron buscar artículos.', 'error');
          this.articulosBusqueda = [];
          this.artBusquedaHecha = true;
        }
      } finally {
        if (seq === this._artBusquedaSeq) this.cargandoArt = false;
        if (this._articulosBusquedaAbort === abortController) {
          this._articulosBusquedaAbort = null;
        }
      }
    },
    abrirPanelArt() {
      if (this._blurArtTimer) {
        clearTimeout(this._blurArtTimer);
        this._blurArtTimer = null;
      }
      this.panelArt = true;
    },
    /**
     * Cierra el panel al salir el foco del buscador/dropdown (no al clickear una opción).
     */
    onFocusOutBuscadorArt(event) {
      const root = event.currentTarget;
      const next = event.relatedTarget;
      if (next && root && root.contains(next)) return;
      if (this._blurArtTimer) clearTimeout(this._blurArtTimer);
      this._blurArtTimer = setTimeout(() => {
        this.cerrarPanelArt();
        this._blurArtTimer = null;
      }, 80);
    },
    onBlurBuscadorArt() {
      // Compat: mismo cierre que focusout.
      this.onFocusOutBuscadorArt({ currentTarget: null, relatedTarget: null });
    },
    cerrarPanelArt() {
      if (this._blurArtTimer) {
        clearTimeout(this._blurArtTimer);
        this._blurArtTimer = null;
      }
      this.panelArt = false;
      this.artDropdownStyle = '';
      this.cerrarBusquedaMovil('pm-art-mob');
    },
    actualizarPosDropdownArt() {
      // Dropdown anclado con CSS absolute al input; no requiere coords fixed.
    },
    /** El buscador está en la primera fila de la matriz. */
    scrollBuscadorIntoView() {
      const mid = this.$refs.pmZoneMid;
      const leftScroll = this.$refs.pmZoneLeftScroll;
      const rightScroll = this.$refs.pmZoneRightScroll;
      this._scrollBuscadorProgramatico = true;
      if (mid) mid.scrollTop = 0;
      const top = mid ? mid.scrollTop : 0;
      if (leftScroll) leftScroll.scrollTop = top;
      if (rightScroll) rightScroll.scrollTop = top;
      clearTimeout(this._scrollBuscadorTimer);
      this._scrollBuscadorTimer = setTimeout(() => {
        this._scrollBuscadorProgramatico = false;
      }, 120);
    },
    focusBuscadorArt() {
      this.$nextTick(() => {
        this.scrollBuscadorIntoView();
        // En viewport <lg el buscador desktop está oculto: preferimos #pm-art-mob.
        const esMovil = typeof window !== 'undefined'
          && window.matchMedia
          && window.matchMedia('(max-width: 1023px)').matches;
        const desktop = this.$refs.pmArtInput || document.getElementById('pm-art');
        const movil = document.getElementById('pm-art-mob');
        let el;
        if (esMovil && movil) {
          el = movil;
        } else if (desktop && desktop.offsetParent !== null) {
          el = desktop;
        } else {
          el = movil || desktop;
        }
        if (el) {
          el.focus();
          el.scrollIntoView({ block: 'nearest' });
        }
      });
    },
    /**
     * Devuelve el input de cantidad VISIBLE para (idArt, idDom). El markup
     * duplica los inputs (desktop matriz + móvil acordeón/lista) con el mismo
     * `data-pm-qty`; enfocar a ciegas caía en el clon oculto. Elegimos el que
     * está pintado (`offsetParent !== null`) según el viewport activo.
     */
    _qtyInputVisible(idArt, idDom) {
      const sel = '[data-pm-qty="' + idArt + ':' + idDom + '"]';
      const nodes = document.querySelectorAll(sel);
      for (const el of nodes) {
        if (el.offsetParent !== null) return el;
      }
      return nodes[0] || null;
    },
    focusPrimeraCantidad(idArt) {
      this.$nextTick(() => {
        if (!this.sucursalesVisibles.length) {
          this.focusBuscadorArt();
          return;
        }
        const idDom = this.sucursalesVisibles[0].id_cliente_domicilio;
        const el = this._qtyInputVisible(idArt, idDom);
        if (el) {
          el.focus();
          el.select && el.select();
        } else {
          this.focusBuscadorArt();
        }
      });
    },
    onEnterCantidad(idArt, idDom) {
      const filas = (this.articulos || []).filter((art) => this.coincideBusquedaTabla(art));
      const indice = filas.findIndex((art) => Number(art.id_articulo) === Number(idArt));
      for (let i = indice + 1; i < filas.length; i += 1) {
        const el = this._qtyInputVisible(filas[i].id_articulo, idDom);
        if (el && !el.disabled && el.offsetParent !== null) {
          el.focus();
          el.select?.();
          return;
        }
      }
      // Fin de columna: volver al buscador para agregar otro artículo.
      this.focusBuscadorArt();
    },
    /**
     * Flecha abajo: si no hay lista abierta, trae todo el catálogo; si hay, navega.
     */
    async onArrowDownArt() {
      if (this.articulosBusqueda.length) {
        this.moverSelArt(1);
        return;
      }
      await this.listarTodosArticulos();
    },
    moverSelArt(delta) {
      if (!this.articulosBusqueda.length) return;
      this.idxArt = (this.idxArt + delta + this.articulosBusqueda.length) % this.articulosBusqueda.length;
      this.$nextTick(() => this.scrollArtResaltado());
    },
    /** Mantiene visible el ítem resaltado dentro del dropdown (max-h + overflow). */
    scrollArtResaltado() {
      const roots = [this.$refs.pmArtDropdown, this.$refs.pmArtDropdownMob].filter(Boolean);
      for (const root of roots) {
        if (getComputedStyle(root).display === 'none') continue;
        const list = root.querySelector('.pm-art-dropdown-list') || root;
        const row = list.querySelector(`[data-art-index="${this.idxArt}"]`);
        if (row) {
          row.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
          return;
        }
      }
    },
    elegirResaltadoArt() {
      if (this.modoSimple && this.articulosBusqueda[this.idxArt]) {
        this.toggleSeleccionArticulo(this.articulosBusqueda[this.idxArt]);
        return;
      }
      if (this.cantidadSeleccionados > 0) {
        this.agregarSeleccionados();
        return;
      }
      if (this.articulosBusqueda[this.idxArt]) this.elegirArticulo(this.articulosBusqueda[this.idxArt]);
    },
    /** Nº de sucursal = cliente_domicilio.NroCalle (campo `nro` en la matriz). */
    nroSucursal(s) {
      if (!s) return '—';
      const nro = String(s.nro || '').trim();
      if (nro && nro !== '-') return nro;
      return String(s.id_cliente_domicilio || '—');
    },
    /** Orden ascendente numérico por NroCalle (fallback id domicilio). */
    _nroSucursalSortKey(s) {
      const raw = String(s?.nro || '').trim();
      const m = raw.match(/\d+/);
      const idDom = Number(s?.id_cliente_domicilio || 0);
      if (m) return [0, Number(m[0]), idDom];
      return [1, idDom, 0];
    },
    _ordenarSucursalesAsc(list) {
      return [...(list || [])].sort((a, b) => {
        const ka = this._nroSucursalSortKey(a);
        const kb = this._nroSucursalSortKey(b);
        for (let i = 0; i < ka.length; i += 1) {
          if (ka[i] !== kb[i]) return ka[i] - kb[i];
        }
        return 0;
      });
    },
    etiquetaSucursalCompleta(s) {
      if (!s) return '';
      const parts = [s.calle, s.nro, s.dpto, s.distrito, s.provincia, s.zona]
        .map(x => String(x || '').trim())
        .filter(x => x && x !== '-');
      return parts.join(' · ') || (s.nombre || s.etiqueta || '');
    },
    abrirDetalleSucursal(s) {
      if (!s) return;
      this.sucursalDetalle = {
        id_cliente_domicilio: s.id_cliente_domicilio,
        nro: this.nroSucursal(s),
        calle: String(s.calle || '').trim(),
        dpto: String(s.dpto || '').trim(),
        distrito: String(s.distrito || '').trim(),
        provincia: String(s.provincia || '').trim(),
        zona: String(s.zona || '').trim(),
        nombre: s.nombre || s.etiqueta || '',
      };
      this.modalSucursalAbierto = true;
    },
    cerrarDetalleSucursal() {
      this.modalSucursalAbierto = false;
      this.sucursalDetalle = null;
    },
    elegirArticulo(a) {
      if (this._blurArtTimer) {
        clearTimeout(this._blurArtTimer);
        this._blurArtTimer = null;
      }
      const id = Number(a.id_articulo || a.IDArt);
      if (!id) return;
      const ya = this.articulos.some(x => Number(x.id_articulo) === id);
      this.qArt = '';
      this.articulosBusqueda = [];
      this.artBusquedaHecha = false;
      this._limpiarSeleccionArticulos();
      this.cerrarPanelArt();
      if (ya) {
        this.mostrarAviso('Ese artículo ya está en la tabla.', 'info');
        this.irAFilaArticulo(id);
        return;
      }
      this.articulos.push(this._mapArticuloFila(a));
      this.marcarTotalesEstimados();
      if (!this.sucursales.length) {
        this.focusBuscadorArt();
      } else {
        this.focusPrimeraCantidad(id);
      }
    },
    // ── Confirmación con modal canon (D.5) — reemplaza confirm() nativo ──
    anularBorrador() {
      if (!this.puedeAnularBorrador) return;
      this.error = '';
      this.abrirDialogo('masivo_anular', {
        titulo: 'Anular borrador masivo',
        mensaje: 'El borrador quedará en la columna Anulado del hub. Podés recuperarlo con Continuar.',
        confirmarTexto: 'Anular borrador',
        cancelarTexto: 'Cancelar',
        onConfirm: () => this._ejecutarAnularBorrador(),
      });
    },
    async _ejecutarAnularBorrador() {
      if (!this.draftId || !this.urls.anular) return;
      this.anulando = true;
      this.error = '';
      this.mensajeOk = '';
      const { data } = await this.postJson(this.urls.anular, { draft_id: this.draftId });
      this.anulando = false;
      if (!data.ok) {
        this.mostrarAviso(data.error || 'No se pudo anular el borrador.', 'error');
        return;
      }
      if (data.matriz) this.aplicarMatriz(data.matriz);
      this.mostrarAviso(data.message || 'Borrador anulado. Podés recuperarlo desde el hub.', 'success');
    },
    // ── Acciones hero PED (mail / repetir / PDF / anular) — REQ-PSU-07 ──
    verPdfPedido() {
      const url = this.pdfPedidoUrl;
      if (!url || url === '#') return;
      window.open(url, '_blank', 'noopener');
    },
    repetirPedido() {
      if (!this.pedidoCodMov) return;
      this.abrirPedido(this.pedidoCodMov, true);
    },
    /** Mismo destino que el Hub: captura limpia simple o masiva. */
    onNuevoSimple() {
      const u = this.urls.nuevo_simple;
      if (u) {
        this._iniciarEspera('Abriendo nuevo pedido…');
        setTimeout(() => { window.location.href = u; }, 30);
      }
    },
    onNuevoMismoCliente() {
      if (!this.modoSimple || !this.idCliente) return;
      try {
        sessionStorage.setItem('pm-nuevo-simple-cliente', JSON.stringify({
          id_cliente: Number(this.idCliente),
          nombre: this.clienteNombre || this.qCliente,
          id_domicilio: Number(this.sucursales[0]?.id_cliente_domicilio || 0),
        }));
      } catch { /* El usuario podrá elegir el cliente en la nueva pantalla. */ }
      this.onNuevoSimple();
    },
    async restaurarClientePedidoNuevo() {
      let cliente = null;
      try {
        cliente = JSON.parse(sessionStorage.getItem('pm-nuevo-simple-cliente') || 'null');
        sessionStorage.removeItem('pm-nuevo-simple-cliente');
      } catch { return; }
      if (!cliente?.id_cliente) return;
      await this.elegirCliente(cliente);
      if (!this.draftId && cliente.id_domicilio) {
        const domicilio = this.opcionesSucursal.find(
          (s) => Number(s.id_cliente_domicilio) === Number(cliente.id_domicilio),
        );
        if (domicilio) await this.elegirSucursal(domicilio);
      }
    },
    onNuevoMasivo() {
      const u = this.urls.nuevo_masivo;
      if (u) window.location.href = u;
    },
    solicitarEnviarMail() {
      if (!this.pedidoCodMov || !this.urls.mail_enqueue) return;
      this.dialogInput = this.emailCliente || '';
      this.dialogInputError = '';
      this.abrirDialogo('enviar_mail', {
        titulo: 'Enviar comprobante por mail',
        mensaje: 'Correo del destinatario',
        confirmarTexto: 'Encolar envío',
        cancelarTexto: 'Cancelar',
        onConfirm: () => this._ejecutarEnviarMail(),
      });
    },
    async _ejecutarEnviarMail() {
      const email = String(this.dialogInput || '').trim();
      if (!email || email.indexOf('@') < 1) {
        this.dialogInputError = 'Debe indicar un correo electrónico válido.';
        this.abrirDialogo('enviar_mail', {
          titulo: 'Enviar comprobante por mail',
          mensaje: 'Correo del destinatario',
          confirmarTexto: 'Encolar envío',
          cancelarTexto: 'Cancelar',
          onConfirm: () => this._ejecutarEnviarMail(),
        });
        return;
      }
      const { data } = await this.postJson(this.urls.mail_enqueue, {
        codMov: this.pedidoCodMov,
        tipocomprobante: 0,
        email,
      });
      const okMsg = data && (data.msg === 'ok' || data.ok);
      if (!okMsg) {
        this.mostrarAviso((data && (data.error || data.detail)) || 'No se pudo encolar el mail.', 'error');
        return;
      }
      this.mostrarAviso('Solicitud de envío registrada.', 'success');
    },
    solicitarAnularPedido() {
      if (!this.puedeAnularPedido || !this.pedidoCodMov || !this.urls.anular_pedido) return;
      this.dialogInput = '';
      this.dialogInputError = '';
      this.abrirDialogo('anular_pedido', {
        titulo: 'Anular pedido',
        mensaje: 'Solo es posible en estado Pendiente. Indicá el motivo (obligatorio).',
        confirmarTexto: 'Anular pedido',
        cancelarTexto: 'Cancelar',
        variante: 'danger',
        onConfirm: () => this._ejecutarAnularPedido(),
      });
    },
    async _ejecutarAnularPedido() {
      const motivo = String(this.dialogInput || '').trim();
      if (!motivo) {
        this.dialogInputError = 'Debe indicar el motivo de anulación.';
        this.abrirDialogo('anular_pedido', {
          titulo: 'Anular pedido',
          mensaje: 'Solo es posible en estado Pendiente. Indicá el motivo (obligatorio).',
          confirmarTexto: 'Anular pedido',
          cancelarTexto: 'Cancelar',
          variante: 'danger',
          onConfirm: () => this._ejecutarAnularPedido(),
        });
        return;
      }
      const { data } = await this.postJson(this.urls.anular_pedido, {
        anularPedido: '1',
        codMovPedido: this.pedidoCodMov,
        motivo,
      });
      const okMsg = data && (data.msg === 'ok' || data.ok);
      if (!okMsg) {
        this.mostrarAviso((data && (data.error || data.detail)) || 'No se pudo anular el pedido.', 'error');
        return;
      }
      this.mostrarAviso('Pedido anulado.', 'success');
      this.puedeAnularPedido = false;
      this.pedidoEditable = false;
      // Recargar el PED anulado en consulta (solo lectura).
      this.abrirPedido(this.pedidoCodMov, false);
    },
    async confirmarLote() {
      if (!this.draftId || !this.urls.confirmar || this.confirmando) return;
      if (this.guardadosPendientes) {
        this.mostrarAviso('Esperá a que terminen de guardarse las cantidades.', 'warning');
        return;
      }
      if (!this.modoSimple && this.sucursalesConCargaOcultas.length) {
        this.mostrarAviso('Hay sucursales con cantidades ocultas. Mostralas o vaciá sus cantidades antes de confirmar.', 'warning');
        return;
      }
      if (this.pedidoSoloConsulta) {
        this.mostrarAviso('Este pedido no es editable (en producción o anulado). Solo consulta.', 'warning');
        return;
      }
      this.error = '';
      this.mensajeOk = '';
      if (this.formaEntrega === 'Transporte') {
        const sinTransporte = this._sucursalesConCarga().filter((s) =>
          !Number(this.transportesPorDomicilio[String(s.id_cliente_domicilio)] || s.id_transporte || 0));
        if (sinTransporte.length) {
          this.contextoAbierto = true;
          this.mostrarAviso(`Seleccioná un transporte para: ${sinTransporte.map((s) => s.nombre || s.etiqueta).join(', ')}.`, 'error');
          return;
        }
      }
      if (this.formaEntrega === 'Envia repartidor' && !this.idRepartidor) {
        this.mostrarAviso('Seleccioná un usuario repartidor.', 'error');
        return;
      }
      const fe = (
        this.cabecera?.fecha_entrega
        || displayToIso(this.cabecera?.fecha_entrega_display)
        || ''
      ).toString().trim();
      if (!fe) {
        this.contextoAbierto = true;
        this.$nextTick(() => {
          const elFecha = document.getElementById('pm-fecha-entrega');
          this.abrirDialogo('aviso', {
            titulo: 'Fecha de entrega requerida',
            mensaje: 'Completá la fecha de entrega antes de confirmar el pedido.',
            confirmarTexto: 'Entendido',
            variante: 'warning',
            onConfirm: () => this.focusFechaEntrega(),
          });
          // Esc / cierre también deja el foco en el campo.
          if (elFecha) this._dialogFocoPrevio = elFecha;
        });
        return;
      }
      const infracciones = this._escanearInfraccionesMultiplo();
      if (infracciones.length) {
        this._mostrarModalListaInfracciones(infracciones);
        return;
      }
      const preciosCero = this._escanearPreciosCero();
      if (preciosCero.length) {
        this._mostrarModalPreciosCero(preciosCero);
        return;
      }
      this.recalcularPreviewEstimado();
      // Modo simple: mensaje según sea alta nueva o edición (anula+crea REQ-PSU-06).
      let titulo = 'Confirmar pedido masivo';
      let mensaje = 'Se creará un PED por cada sucursal con cantidad cargada.';
      let confirmarTexto = 'Confirmar pedido';
      let variante = 'primary';
      if (this.modoSimple) {
        if (this.codMovOrigen && !this.puedeAnularPedido) {
          this.mostrarAviso(
            `No se puede confirmar: el PED origen ${this.pedidoNro || this.codMovOrigen} está en «${this.pedidoEstado || 'otro estado'}» y ya no se puede anular.`,
            'error',
            'No se pudo confirmar',
          );
          return;
        }
        if (this.codMovOrigen) {
          titulo = 'Confirmar cambios del pedido simple';
          mensaje = `Se anulará el PED ${this.pedidoNro || this.codMovOrigen} y se creará uno nuevo con las cantidades cargadas. El número de comprobante cambiará.`;
          confirmarTexto = 'Anular y crear nuevo';
          variante = 'danger';
        } else {
          titulo = 'Confirmar pedido simple';
          mensaje = 'Se creará un PED con las cantidades cargadas para la sucursal seleccionada.';
        }
      }
      // Abrir modal al instante; la validación servidor corre en paralelo (UI «Validando…»).
      this.abrirDialogo('masivo_confirmar', {
        titulo,
        mensaje,
        confirmarTexto,
        cancelarTexto: 'Cancelar',
        variante,
        onConfirm: () => this._ejecutarConfirmarLote(),
      });
      this.refrescarPreview();
    },
    /** Abre el contexto comercial y enfoca el campo fecha de entrega. */
    focusFechaEntrega() {
      this.contextoAbierto = true;
      this.$nextTick(() => {
        const el = document.getElementById('pm-fecha-entrega');
        if (!el) return;
        el.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
        el.focus();
        el.classList.add('ring-2', 'ring-amber-500', 'border-amber-500');
        setTimeout(() => {
          el.classList.remove('ring-2', 'ring-amber-500', 'border-amber-500');
        }, 2500);
      });
    },
    /** Sucursales con al menos una celda con cantidad > 0 (orden id asc). */
    _sucursalesConCarga() {
      const ids = new Set();
      for (const [key, raw] of Object.entries(this.celdas || {})) {
        const qty = parseFloat(raw);
        if (!isNaN(qty) && qty > 0) {
          const parts = String(key).split(':');
          if (parts[1]) ids.add(Number(parts[1]));
        }
      }
      return this._ordenarSucursalesAsc(
        (this.sucursales || []).filter((s) => ids.has(Number(s.id_cliente_domicilio))),
      );
    },
    _nombreSucursal(idDom) {
      const su = (this.sucursales || []).find(
        (s) => String(s.id_cliente_domicilio) === String(idDom),
      );
      return (su && (su.nombre || su.etiqueta)) || `Sucursal #${idDom}`;
    },
    _initConfirmProgreso() {
      const items = this._sucursalesConCarga().map((su) => ({
        id: Number(su.id_cliente_domicilio),
        nombre: su.nombre || su.etiqueta || `Sucursal #${su.id_cliente_domicilio}`,
        estado: 'pendiente',
        codigo: null,
        nro: '',
        error: '',
      }));
      this.confirmProgreso = {
        total: items.length,
        hechos: 0,
        actualIndex: 0,
        actualNombre: '',
        finOk: null,
        finMessage: '',
        items,
      };
    },
    _aplicarEventoProgreso(ev) {
      if (!this.confirmProgreso || !ev) return;
      if (ev.event === 'inicio') {
        this.confirmProgreso.total = Number(ev.total || this.confirmProgreso.total);
        return;
      }
      if (ev.event !== 'sucursal') return;
      const idDom = Number(ev.id_cliente_domicilio);
      let item = this.confirmProgreso.items.find((i) => i.id === idDom);
      if (!item) {
        item = {
          id: idDom,
          nombre: ev.nombre || this._nombreSucursal(idDom),
          estado: 'pendiente',
          codigo: null,
          nro: '',
          error: '',
        };
        this.confirmProgreso.items.push(item);
      }
      if (ev.nombre) item.nombre = ev.nombre;
      if (ev.estado === 'procesando') {
        item.estado = 'procesando';
        this.confirmProgreso.actualIndex = Number(ev.index || 0);
        this.confirmProgreso.actualNombre = item.nombre;
        return;
      }
      if (ev.estado === 'ok') {
        item.estado = 'ok';
        item.codigo = ev.codigo_movimiento ?? null;
        item.nro = ev.nro_comprobante || '';
        this.confirmProgreso.hechos = this.confirmProgreso.items.filter(
          (i) => i.estado === 'ok',
        ).length;
        return;
      }
      if (ev.estado === 'error') {
        item.estado = 'error';
        item.error = ev.error || 'Error al confirmar.';
      }
    },
    get confirmProgresoPct() {
      const p = this.confirmProgreso;
      if (!p || !p.total) return 0;
      return Math.min(100, Math.round((p.hechos / p.total) * 100));
    },
    /**
     * Arma un mensaje accionable con la causa del fallo de confirmación.
     * Prioriza message/error/detail y detalla errores por sucursal (payload o matriz).
     */
    _formatoErrorConfirmacion(data, status) {
      const d = data || {};
      const primario = [d.message, d.error, d.detail]
        .map((x) => String(x || '').trim())
        .find(Boolean) || '';
      const mapa = (d.errores && typeof d.errores === 'object')
        ? d.errores
        : ((d.matriz && d.matriz.ultimo_error) || {});
      const detalles = [];
      Object.keys(mapa || {}).forEach((k) => {
        if (k === '_compensacion') return;
        const v = mapa[k];
        const texto = typeof v === 'string' ? v : (v && (v.error || v.message)) || JSON.stringify(v);
        if (!texto) return;
        if (k === '_lote') detalles.push(texto);
        else detalles.push(`Sucursal ${k}: ${texto}`);
      });
      if (Array.isArray(d.compensacion) && d.compensacion.length) {
        detalles.push(`Compensación: ${d.compensacion.join('; ')}`);
      }
      const unidos = detalles.filter(Boolean);
      if (primario && unidos.length) {
        const yaIncluye = unidos.some((t) => t.includes(primario) || primario.includes(t));
        return yaIncluye ? unidos.join(' · ') : `${primario} — ${unidos.join(' · ')}`;
      }
      if (primario) return primario;
      if (unidos.length) return unidos.join(' · ');
      if (status === 406) {
        return 'El servidor rechazó el formato de respuesta (406). Recargá la página con Ctrl+F5 e intentá de nuevo.';
      }
      if (status && status >= 400) {
        return `No se pudo confirmar el pedido (error HTTP ${status}). Revisá permisos, sesión o reintentá.`;
      }
      return 'No se pudo confirmar el pedido. Revisá cantidades, artículos y punto de venta.';
    },
    async _ejecutarConfirmarLote() {
      if (!this.draftId || !this.urls.confirmar) return;
      this.confirmando = true;
      this.error = '';
      this.mensajeOk = '';
      this._initConfirmProgreso();
      this.dialogKind = 'masivo_progreso';
      this.dialogTitulo = 'Creando pedidos…';
      this.dialogMensaje = 'Se genera un PED por cada sucursal con cantidad cargada.';

      let status = 0;
      let data = {};
      try {
        const res = await this.postNdjsonStream(
          this.urls.confirmar,
          {
            draft_id: this.draftId,
            desc_pie_pct: this.descPiePct,
            forma_entrega: this.formaEntrega,
            observaciones: this.detalleComprobante,
            observacion_interna: this.observacionInterna,
            id_ruta: this.muestraRutaEntrega ? this.idRuta : null,
            id_repartidor: this.formaEntrega.trim().toLowerCase() === 'envia repartidor' ? this.idRepartidor : null,
            operador_logistico: this.formaEntrega.trim().toLowerCase() === 'operador logistico' ? this.operadorLogistico : '',
            transportes_por_domicilio: this.formaEntrega.trim().toLowerCase() === 'transporte'
              ? this.transportesPorDomicilio : {},
            seguimientos_por_domicilio: this.formaEntrega.trim().toLowerCase() === 'transporte'
              ? Object.fromEntries(this.sucursales.map((s) => {
                const key = String(s.id_cliente_domicilio);
                const numero = String(this.numerosSeguimientoPorDomicilio[key] || '').trim();
                const link = String(this.linksSeguimientoPorDomicilio[key] || '').trim();
                return [key, link ? `${numero} - ${link}` : numero];
              })) : {},
            stream: true,
            ...this._payloadCabecera(),
          },
          (ev) => this._aplicarEventoProgreso(ev),
        );
        status = res.status;
        data = res.fin || {};
      } catch (e) {
        this.confirmando = false;
        this.confirmProgreso = null;
        this.dialogKind = 'masivo_confirmar';
        this.mostrarAviso('No se pudo confirmar el pedido: fallo de red o respuesta inválida.', 'error', 'No se pudo confirmar');
        return;
      }

      this.confirmando = false;
      if (this.confirmProgreso) {
        this.confirmProgreso.finOk = !!data.ok;
        this.confirmProgreso.finMessage = data.message
          || ((!data.ok && status >= 400) ? this._formatoErrorConfirmacion(data, status) : '');
      }

      if (data.matriz) this.aplicarMatriz(data.matriz);
      else if (data.errores && typeof data.errores === 'object') {
        this.ultimoError = data.errores;
      }

      if (!data.ok || status === 409 || status >= 400) {
        if (data.code === 'precio_cero') {
          this.confirmProgreso = null;
          this.dialogOpen = false;
          this._mostrarModalPreciosCero(data.lineas_precio_cero || this._escanearPreciosCero());
          return;
        }
        this.mostrarAviso(this._formatoErrorConfirmacion(data, status), 'error', 'No se pudo confirmar');
        if (data.matriz?.ultimo_error) this.ultimoError = data.matriz.ultimo_error;
        else if (data.errores) this.ultimoError = data.errores;
        // Volver al resumen editable tras breve pausa para leer el error en el modal.
        setTimeout(() => {
          this.confirmProgreso = null;
          this.dialogKind = 'masivo_confirmar';
        }, 2500);
        return;
      }

      this.ultimoError = {};
      let okMsg = data.message || 'Pedido confirmado.';
      this.draftEstado = 'confirmado';
      const cods = data.codigos_movimiento || [];
      if (cods.length) {
        okMsg += ' PED: ' + cods.join(', ');
      }
      const tplResumen = this.urls.resumen_lote_tpl || '';
      const esMasivoMultiped = !this.modoSimple && cods.length > 1;
      const lotePendiente = String(
        data.estado_aprobacion_lote
        || data.matriz?.estado_aprobacion_lote
        || (this.aprobacionPedidosActiva ? 'pendiente' : '-'),
      ) === 'pendiente';
      if (this.draftId && tplResumen && (esMasivoMultiped || lotePendiente)) {
        this.urlResumenLote = String(tplResumen).replace('{draft_id}', String(this.draftId));
        if (lotePendiente && this.aprobacionPedidosActiva) {
          okMsg += ' El lote quedó pendiente de autorización comercial a nivel lote.';
        }
        okMsg += ' Podés ver el resumen del lote desde el enlace inferior.';
      } else {
        this.urlResumenLote = '';
      }
      if (this.confirmProgreso) {
        this.confirmProgreso.finMessage = okMsg;
      }
      this.mostrarAviso(okMsg, 'success');
      // Modo simple: habilitar acciones hero (PDF/mail/anular) sobre el PED creado.
      if (this.modoSimple && cods.length) {
        this.pedidoCodMov = Number(cods[0]);
        this.pedidoNro = '';
        this.pedidoEditable = false;
        this.puedeAnularPedido = true;
        this.codMovOrigen = null;
      }
      this.flashGuardado();
      if (!this.urlResumenLote) {
        setTimeout(() => {
          this.confirmProgreso = null;
          this.cerrarDialogo();
          if (this.modoSimple) this.nuevoPedidoSimpleAbierto = true;
        }, 1500);
      }
    },
    async cargarCarteraVendedor() {
      if (!this.urls.vendedores_cartera) return;
      try {
        const data = await this.getJson(this.urls.vendedores_cartera);
        this.vendedorCartera = data.vendedores || [];
        this.vendedorOperativo = data.operativo ?? null;
        this.vendedorPropio = data.propio ?? null;
        this.mostrarSelectorVendedor = Boolean(data.mostrar_selector);
        this.operandoComoOtro = Boolean(data.operando_como_otro);
        const actual = (this.vendedorCartera || []).find(v => v.cod_viajante === this.vendedorOperativo);
        this.vendedorOperativoNombre = actual ? actual.nombre : '';
      } catch {
        this.mostrarSelectorVendedor = false;
      }
    },
    // ── Cambio de vendedor operativo con modal canon (D.5) ──
    solicitarCambioVendedor(codRaw) {
      const cod = Number(codRaw);
      if (!Number.isFinite(cod) || cod === this.vendedorOperativo) return;
      const dest = (this.vendedorCartera || []).find(v => v.cod_viajante === cod);
      const nombre = dest ? dest.nombre : ('Vendedor ' + cod);
      const hayBorrador = Boolean(this.draftId);
      if (!hayBorrador && !this.clienteSel) {
        this._aplicarCambioVendedor(cod);
        return;
      }
      this._vendedorPendiente = cod;
      this.abrirDialogo('cambio_vendedor', {
        titulo: 'Cambiar vendedor operativo',
        mensaje: hayBorrador
          ? ('El borrador se cargará a nombre de ' + nombre + '. Se actualizarán las sucursales de su territorio.')
          : ('Vas a operar como ' + nombre + '.'),
        confirmarTexto: 'Cambiar vendedor',
        cancelarTexto: 'Cancelar',
        onConfirm: async () => { await this._aplicarCambioVendedor(this._vendedorPendiente); },
      });
      // Si el usuario cancela, revierte el <select> al vendedor vigente.
      this.$nextTick(() => this.cargarCarteraVendedor());
    },
    async _aplicarCambioVendedor(cod) {
      this._vendedorPendiente = null;
      if (!this.urls.vendedor_operativo || !Number.isFinite(cod)) return;
      const { data } = await this.postJson(this.urls.vendedor_operativo, { cod_viajante: cod });
      if (!data.ok) {
        this.mostrarAviso(data.detail || 'No se pudo cambiar el vendedor.', 'error');
        await this.cargarCarteraVendedor();
        return;
      }
      this.vendedorOperativo = data.operativo;
      await this.cargarCarteraVendedor();
      if (this.draftId) {
        await this.abrirDraft(this.draftId);
        this.mostrarAviso('Vendedor del borrador actualizado.', 'success');
        return;
      }
      this.buscarClientes();
    },
  };
}

function register() {
  if (!window.Alpine || window.__synapPedidoMasivoRegistered) return false;
  window.Alpine.data('pedidoMasivoApp', () => compose(
    orderDialogsMixin,
    pedidoMasivoCore,
  ));
  window.__synapPedidoMasivoRegistered = true;
  return true;
}

function remountRoot() {
  const { Alpine } = window;
  const root = document.querySelector('[x-data="pedidoMasivoApp()"]')
    || document.querySelector('[x-data*="pedidoMasivoApp"]');
  if (!Alpine || !root) return;

  let data;
  try {
    data = Alpine.$data(root);
  } catch {
    data = null;
  }
  if (typeof data?.money !== 'function') {
    Alpine.destroyTree(root);
    Alpine.initTree(root);
  }
}

document.addEventListener('alpine:init', register);

if (window.Alpine) {
  register();
  remountRoot();
}
