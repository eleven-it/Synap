/**
 * Listado de clientes mayoristapp — búsqueda predictiva de selección única.
 */

function getCookie(name) {
  const v = document.cookie.match("(^|;)\\s*" + name + "\\s*=\\s*([^;]+)");
  return v ? v.pop() : "";
}

function clienteLabel(c) {
  const cod = c.Codigo != null ? c.Codigo : c.codigo;
  const nombre = (c.nombre_cliente || c.nombre || c.Nombre || "").trim();
  if (cod != null && nombre) return `${nombre} (#${cod})`;
  return nombre || (cod != null ? String(cod) : "—");
}

async function seleccionarCliente(url, codigo, statusEl) {
  if (!url || codigo == null || codigo === "") return false;
  statusEl.textContent = "Guardando cliente en sesión…";
  try {
    const r = await fetch(`${url}?ajax=1`, {
      method: "POST",
      credentials: "same-origin",
      headers: {
        "Content-Type": "application/json",
        Accept: "application/json",
        "X-CSRFToken": getCookie("csrftoken"),
      },
      body: JSON.stringify({ codigo: codigo, Codigo: codigo }),
    });
    const data = await r.json().catch(() => ({}));
    if (!r.ok) {
      statusEl.textContent = data.detail || "No se pudo seleccionar el cliente.";
      return false;
    }
    statusEl.textContent = "Cliente seleccionado. Ya puede usar el portal y los comprobantes.";
    return true;
  } catch {
    statusEl.textContent = "Error de red al seleccionar el cliente.";
    return false;
  }
}

function mostrarPanelSeleccion(label) {
  const panel = document.getElementById("cliente-seleccion-panel");
  const lab = document.getElementById("cliente-seleccion-label");
  if (lab) lab.textContent = label;
  if (panel) panel.classList.remove("hidden");
}

function iniciarGestionClientes(root, seleccionarUrl, statusEl) {
  const form = document.getElementById("cliente-gestion-form");
  if (!form) return;
  form.dataset.codigo = root.dataset.codigo || "";
  const api = root.dataset.rapidoUrl;
  const mensaje = document.getElementById("cliente-gestion-status");
  const campo = (name) => form.elements.namedItem(name);
  const cargarOpciones = (select, valores, elegido = "") => {
    select.replaceChildren(new Option("Seleccioná…", ""));
    Object.entries(valores || {}).forEach(([id, nombre]) => select.add(new Option(nombre, id)));
    select.value = String(elegido || "");
  };
  const catalogo = async (accion, params = {}) => {
    const url = new URL(api, window.location.origin);
    url.searchParams.set("ajax", "1");
    url.searchParams.set("accion", accion);
    Object.entries(params).forEach(([k, v]) => url.searchParams.set(k, v));
    const response = await fetch(url, { credentials: "same-origin" });
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail || "No se pudieron cargar los datos del cliente.");
    return data;
  };
  const provincia = campo("provinciaCliente");
  const departamento = campo("departamentoCliente");
  const distrito = campo("distritoCliente");
  const cargarDepartamentos = async (id = "") => {
    cargarOpciones(departamento, await catalogo("departamento", { idProvincia: provincia.value }), id);
    cargarOpciones(distrito, {});
  };
  const cargarDistritos = async (id = "") => {
    cargarOpciones(distrito, await catalogo("distrito", { idDepartamento: departamento.value }), id);
  };
  provincia.addEventListener("change", () => cargarDepartamentos().catch((e) => { mensaje.textContent = e.message; }));
  departamento.addEventListener("change", () => cargarDistritos().catch((e) => { mensaje.textContent = e.message; }));
  const identidad = ["nombreCliente", "tipoDocCliente", "documentoCliente", "ivaCliente", "tipoCliente"];
  const sucursales = document.getElementById("cliente-sucursales");
  const sucursalEditor = document.getElementById("cliente-sucursal-editor");
  const sucursalStatus = document.getElementById("cliente-sucursal-status");
  const sucursalCampo = (name) => root.querySelector(`[name="sucursal${name}"]`);
  let sucursalActual = "";
  let catalogoInicial = null;
  const geoSucursal = async (provinciaId, departamentoId, distritoId = "", zonaId = "") => {
    cargarOpciones(sucursalCampo("Departamento"), provinciaId ? await catalogo("departamento", { idProvincia: provinciaId }) : {}, departamentoId);
    cargarOpciones(sucursalCampo("Distrito"), departamentoId ? await catalogo("distrito", { idDepartamento: departamentoId }) : {}, distritoId);
    const url = new URL(root.dataset.domicilioUrl, window.location.origin);
    url.searchParams.set("ajax", "1"); url.searchParams.set("accion", "zona");
    url.searchParams.set("idProvincia", provinciaId || "");
    const response = await fetch(url, { credentials: "same-origin" });
    const zonas = await response.json();
    if (!response.ok) throw new Error(zonas.detail || "No se pudieron cargar las zonas.");
    cargarOpciones(sucursalCampo("Zona"), zonas, zonaId);
  };
  sucursalCampo("Provincia")?.addEventListener("change", () =>
    geoSucursal(sucursalCampo("Provincia").value, "").catch(e => { sucursalStatus.textContent = e.message; }));
  sucursalCampo("Departamento")?.addEventListener("change", async () => {
    try { cargarOpciones(sucursalCampo("Distrito"), await catalogo("distrito", { idDepartamento: sucursalCampo("Departamento").value })); }
    catch (e) { sucursalStatus.textContent = e.message; }
  });
  const abrirSucursal = async (id = "") => {
    if (!sucursalEditor) return;
    sucursalActual = String(id || "");
    if (!catalogoInicial) catalogoInicial = await catalogo("inicio");
    ["Calle", "Numero", "Piso"].forEach(n => { sucursalCampo(n).value = ""; });
    cargarOpciones(sucursalCampo("Provincia"), catalogoInicial?.provincia || {});
    cargarOpciones(sucursalCampo("Transporte"), catalogoInicial?.transporte || {});
    sucursalEditor.classList.remove("hidden");
    sucursalStatus.textContent = "";
    document.getElementById("cliente-sucursal-titulo").textContent = id ? "Editar domicilio / sucursal" : "Nueva sucursal";
    try {
      if (id) {
        const url = new URL(root.dataset.domicilioUrl, window.location.origin);
        url.searchParams.set("ajax", "1"); url.searchParams.set("accion", "traer");
        url.searchParams.set("idDomicilio", id);
        const response = await fetch(url, { credentials: "same-origin" });
        const result = await response.json();
        if (!response.ok) throw new Error(result.detail || "No se pudo abrir el domicilio.");
        const d = result.dom;
        sucursalCampo("Calle").value = d.Calle || "";
        sucursalCampo("Numero").value = d.NroCalle || "";
        sucursalCampo("Piso").value = d.Dpto || "";
        sucursalCampo("Provincia").value = String(d.CodProvincia || "");
        await geoSucursal(d.CodProvincia, d.IDDepartamento, d.IDDistrito, d.id_zona);
        sucursalCampo("Transporte").value = String(d.id_transporte || "");
      } else {
        const actual = (await catalogo("obtieneCliente", { codCliente: root.dataset.codigo })).cliente || {};
        sucursalCampo("Provincia").value = String(actual.CodProvincia || "");
        await geoSucursal(actual.CodProvincia, actual.IDDepartamento, actual.IDDistrito);
      }
      sucursalEditor.scrollIntoView({ behavior: "smooth", block: "nearest" });
    } catch (e) { sucursalStatus.textContent = e.message; }
  };
  const cargarSucursales = async (codigo) => {
    if (!sucursales) return;
    const response = await fetch(`${root.dataset.transporteUrl}?codigo=${encodeURIComponent(codigo)}`, { credentials: "same-origin" });
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail || "No se pudieron cargar los domicilios.");
    const lista = document.getElementById("cliente-sucursales-lista");
    if (!lista) return;
    lista.replaceChildren();
    (data.domicilios || []).forEach((d) => {
      const row = document.createElement("tr");
      row.className = "border-t border-slate-100 dark:border-slate-700";
      const values = [d.numero || "—", d.calle || "—", d.zona || "—",
        (data.transportes || []).find(t => String(t.id) === String(d.id_transporte))?.nombre || "—"];
      values.forEach(value => {
        const td = document.createElement("td");
        td.className = "px-3 py-2";
        td.textContent = value;
        row.append(td);
      });
      const action = document.createElement("td");
      action.className = "px-3 py-2";
      const link = document.createElement("a");
      link.href = `${window.location.pathname}?vista=sucursal&cliente=${encodeURIComponent(codigo)}&domicilio=${encodeURIComponent(d.id)}`;
      link.className = "font-semibold text-sky-700 dark:text-sky-300";
      link.textContent = "Editar";
      action.append(link);
      row.append(action);
      lista.append(row);
    });
    if (!lista.children.length) {
      const row = document.createElement("tr");
      const cell = document.createElement("td");
      cell.colSpan = 5;
      cell.className = "px-3 py-8 text-center text-slate-500";
      cell.textContent = "Este cliente todavía no tiene domicilios de entrega.";
      row.append(cell);
      lista.append(row);
    }
  };
  sucursalEditor?.addEventListener("keydown", e => { if (e.key === "Enter") e.preventDefault(); });
  document.getElementById("cliente-sucursal-guardar")?.addEventListener("click", async (event) => {
    const codigo = form.dataset.codigo;
    const valores = ["Calle", "Numero", "Provincia", "Departamento", "Distrito"];
    if (!codigo || valores.some(n => !String(sucursalCampo(n).value || "").trim())) {
      sucursalStatus.textContent = "Completá nombre/calle, código/número, provincia, departamento y localidad.";
      return;
    }
    const editar = !!sucursalActual;
    const sufijo = editar ? "Ed" : "";
    const data = { accion: editar ? "editar" : "alta", idCliente: codigo };
    if (editar) data.idClienteDom = sucursalActual;
    const claves = { Calle: "calleCliente", Numero: "numeroCliente", Piso: "deptoCliente",
                    Provincia: "provinciaCliente", Departamento: "departamentoCliente",
                    Distrito: "distritoCliente", Zona: "zonaCliente", Transporte: "idTransporte" };
    Object.entries(claves).forEach(([origen, destino]) => { data[`${destino}${sufijo}`] = sucursalCampo(origen).value; });
    event.currentTarget.disabled = true;
    sucursalStatus.textContent = "Guardando sucursal…";
    try {
      const response = await fetch(`${root.dataset.domicilioUrl}?ajax=1`, {
        method: "POST", credentials: "same-origin",
        headers: { "Content-Type": "application/json", "X-CSRFToken": getCookie("csrftoken") },
        body: JSON.stringify(data),
      });
      const result = await response.json();
      if (!response.ok) throw new Error(result.detail || "No se pudo guardar la sucursal.");
      sucursalStatus.textContent = "Sucursal guardada en la ficha del cliente.";
      window.location.assign(`${window.location.pathname}?vista=sucursales&cliente=${encodeURIComponent(codigo)}`);
    } catch (e) { sucursalStatus.textContent = e.message; }
    finally { event.currentTarget.disabled = false; }
  });
  const mostrar = async (codigo = "") => {
    root.dataset.creando = codigo ? "" : "1";
    document.getElementById("cliente-seleccion-panel")?.classList.toggle("hidden", !codigo);
    form.reset();
    form.dataset.codigo = codigo;
    document.getElementById("cliente-gestion-titulo").textContent = codigo ? `Editar cliente #${codigo}` : "Nuevo cliente";
    mensaje.textContent = "Cargando datos…";
    form.classList.remove("hidden");
    form.scrollIntoView({ behavior: "smooth", block: "start" });
    try {
      const inicial = await catalogo("inicio");
      catalogoInicial = inicial;
      cargarOpciones(campo("ivaCliente"), inicial.ivaCliente);
      cargarOpciones(campo("tipoCliente"), inicial.tipoCliente);
      cargarOpciones(provincia, inicial.provincia);
      cargarOpciones(campo("idTransporte"), inicial.transporte);
      document.getElementById("cliente-alta-transporte-wrap")?.classList.toggle("hidden", !!codigo);
      let actual = {};
      if (codigo) actual = (await catalogo("obtieneCliente", { codCliente: codigo })).cliente || {};
      const valores = {
        nombreCliente: actual.nombre_cliente, tipoDocCliente: actual.tipo_doc || "CUIT",
        documentoCliente: actual.CUIT, ivaCliente: actual.IDIva, tipoCliente: actual.TipoCliente,
        telefonoCliente: actual.telefono, emailCliente: actual.Email,
        calleCliente: actual.Calle, numeroCliente: actual.NroCalle, deptoCliente: actual.Dpto,
        provinciaCliente: actual.CodProvincia,
      };
      Object.entries(valores).forEach(([nombre, valor]) => { if (valor != null) campo(nombre).value = String(valor); });
      if (codigo) {
        await cargarDepartamentos(actual.IDDepartamento);
        await cargarDistritos(actual.IDDistrito);
      } else {
        cargarOpciones(departamento, {});
        cargarOpciones(distrito, {});
      }
      identidad.forEach((nombre) => { campo(nombre).disabled = !!codigo && root.dataset.editarIdentidad !== "1"; });
      mensaje.textContent = codigo ? "Editá los datos y guardá los cambios." : "Completá los datos para crear el cliente.";
    } catch (error) { mensaje.textContent = error.message; }
  };
  if (root.dataset.vista === "cliente") mostrar(root.dataset.codigo).catch(e => { mensaje.textContent = e.message; });
  if (root.dataset.vista === "sucursales") cargarSucursales(root.dataset.codigo).catch(e => {
    document.getElementById("cliente-sucursales-status").textContent = e.message;
  });
  if (root.dataset.vista === "sucursal") abrirSucursal(root.dataset.domicilio).catch(e => { sucursalStatus.textContent = e.message; });
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (!form.reportValidity()) return;
    const codigo = form.dataset.codigo;
    const data = Object.fromEntries(new FormData(form));
    data.accion = codigo ? "editaCliente" : "altaCliente";
    if (codigo) data.codCliente = codigo;
    if (data.documentoCliente) {
      data[data.tipoDocCliente === "DNI" ? "nroDocCliente" : "nroCuitCliente"] = data.documentoCliente;
    }
    delete data.documentoCliente;
    if (codigo) delete data.idTransporte;
    Object.keys(data).filter(key => key.startsWith("sucursal")).forEach(key => { delete data[key]; });
    const boton = form.querySelector('button[type="submit"]');
    boton.disabled = true;
    mensaje.textContent = "Guardando cliente…";
    try {
      const response = await fetch(`${api}?ajax=1`, {
        method: "POST", credentials: "same-origin",
        headers: { "Content-Type": "application/json", "X-CSRFToken": getCookie("csrftoken") },
        body: JSON.stringify(data),
      });
      const resultado = await response.json();
      if (!response.ok) throw new Error(resultado.detail || resultado.cartel || "No se pudo guardar el cliente.");
      const id = resultado.codigo || codigo;
      await seleccionarCliente(seleccionarUrl, id, statusEl);
      root.dataset.codigo = String(id);
      root.dataset.creando = "";
      mostrarPanelSeleccion(`${data.nombreCliente || campo("nombreCliente").value} (#${id})`);
      mensaje.textContent = "Cliente guardado.";
      form.classList.add("hidden");
      window.location.assign(`${window.location.pathname}?cliente=${encodeURIComponent(id)}`);
    } catch (error) { mensaje.textContent = error.message; }
    finally { boton.disabled = false; }
  });
}

async function cargarClienteSesion(root, statusEl) {
  const url = root.getAttribute("data-seleccionado-url");
  if (!url) return;
  try {
    const r = await fetch(`${url}?ajax=1`, {
      credentials: "same-origin",
      headers: { Accept: "application/json" },
    });
    if (!r.ok) return;
    const data = await r.json();
    const bag = data.cliente || data;
    const lista = Array.isArray(bag) ? bag[0] : bag;
    if (!lista || typeof lista !== "object") return;
    const cod = lista.Codigo != null ? lista.Codigo : lista.codigo;
    if (cod == null) return;
    root.dataset.codigo = String(cod);
    const label = clienteLabel(lista);
    if (!root.dataset.creando) mostrarPanelSeleccion(label);
    statusEl.textContent = "Cliente activo en sesión.";
  } catch {
    /* sin cliente previo */
  }
}

async function init() {
  const root = document.getElementById("clientes-app");
  if (!root) return;

  const buscarUrl = root.getAttribute("data-buscar-url");
  const seleccionarUrl = root.getAttribute("data-seleccionar-url");
  const statusEl = document.getElementById("clientes-status") || { textContent: "" };
  const input = document.getElementById("ecom_cliente_search");
  const dropdown = document.getElementById("ecom_cliente_dropdown");
  const predictiveUrl = root.getAttribute("data-predictive-url");
  iniciarGestionClientes(root, seleccionarUrl, statusEl);
  if (!buscarUrl || !seleccionarUrl || !input || !dropdown || !predictiveUrl) return;
  root.addEventListener("click", async (event) => {
    const editar = event.target.closest("[data-cliente-editar]");
    const elegir = editar || event.target.closest("[data-cliente-seleccionar]");
    if (!elegir) return;
    const codigo = elegir.dataset.clienteEditar || elegir.dataset.clienteSeleccionar;
    elegir.disabled = true;
    try {
      const ok = await seleccionarCliente(seleccionarUrl, codigo, statusEl);
      if (!ok) return;
      root.dataset.codigo = String(codigo);
      mostrarPanelSeleccion(`${elegir.dataset.clienteNombre} (#${codigo})`);
      if (editar) document.getElementById("cliente-editar-abrir")?.click();
      else {
        const url = new URL(window.location.href);
        url.searchParams.set("cliente", String(codigo));
        url.searchParams.delete("pagina");
        url.searchParams.delete("q");
        window.location.assign(url.pathname + url.search);
      }
    } finally { elegir.disabled = false; }
  });
  const { initPredictiveInput, fetchClientesMayoristapp } = await import(predictiveUrl);
  let selecting = false;
  const search = fetchClientesMayoristapp(buscarUrl, 15);
  const searchExpanded = fetchClientesMayoristapp(buscarUrl, 50);
  initPredictiveInput({
    input,
    dropdown,
    minChars: 0,
    emptyMessage: "No se encontraron clientes de tu cartera.",
    fetchItemsExpanded: searchExpanded,
    async fetchItems(query) {
      if (statusEl) statusEl.textContent = "Buscando clientes…";
      try {
        const items = await search(query);
        if (statusEl) statusEl.textContent = items.length
          ? `${items.length} cliente(s) encontrado(s).`
          : "No se encontraron clientes de tu cartera.";
        return items;
      } catch (error) {
        if (statusEl) statusEl.textContent = "No se pudo buscar clientes. Intentá de nuevo.";
        throw error;
      }
    },
    async onPick(item) {
      if (selecting || !item.value) return;
      selecting = true;
      input.disabled = true;
      document.getElementById("cliente-gestion-form")?.classList.add("hidden");
      try {
        const ok = await seleccionarCliente(seleccionarUrl, item.value, statusEl);
        if (!ok) return;
        mostrarPanelSeleccion(item.label);
        root.dataset.codigo = String(item.value);
        const reporteUrl = root.getAttribute("data-reporte-url");
        if (reporteUrl) {
          statusEl.textContent = "Cargando reporte…";
          window.location.assign(reporteUrl);
        } else {
          const url = new URL(window.location.href);
          url.searchParams.set("cliente", String(item.value));
          url.searchParams.delete("pagina");
          url.searchParams.delete("q");
          window.location.assign(url.pathname + url.search);
        }
      } finally {
        selecting = false;
        input.disabled = false;
      }
    },
  });

  if (statusEl) {
    cargarClienteSesion(root, statusEl);
  }
}

if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", function () {
    init().catch(function () {
      const statusEl = document.getElementById("clientes-status");
      if (statusEl) statusEl.textContent = "No se pudo inicializar la búsqueda de clientes.";
    });
  });
} else {
  init().catch(function () {
    const statusEl = document.getElementById("clientes-status");
    if (statusEl) statusEl.textContent = "No se pudo inicializar la búsqueda de clientes.";
  });
}
