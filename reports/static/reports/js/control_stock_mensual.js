(function () {
  "use strict";

  const root = document.getElementById("reports-dashboard-detail");
  if (!root) return;
  const reportSlug = (root.dataset.reportSlug || "").trim();
  if (reportSlug !== "control-stock-mensual") return;

  const filtersRoot = document.getElementById("csm-filtros-root");
  const marcasUrl = filtersRoot?.dataset.csmMarcasUrl || "";

  let activeTab = "stock_teorico";
  let lastCtx = null;
  let searchTerm = "";

  const fmtAR = new Intl.NumberFormat("es-AR", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });

  function formatDoc(val) {
    const num = Number(val || 0);
    return fmtAR.format(Number.isFinite(num) ? num : 0);
  }

  function escapeHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function readSelectedMarcas() {
    const sel = document.getElementById("csm_marcas_incluidos");
    if (!sel) return [];
    return Array.from(sel.options)
      .filter((o) => o.selected && o.value)
      .map((o) => o.value);
  }

  function syncUrlFromForm() {
    const params = new URLSearchParams();
    const md = document.getElementById("csm_mes_desde")?.value || "";
    const mh = document.getElementById("csm_mes_hasta")?.value || "";
    if (md) params.set("mes_desde", md);
    if (mh) params.set("mes_hasta", mh);
    readSelectedMarcas().forEach((v) => params.append("marcas_incluidos", v));
    const qs = params.toString();
    const next = qs ? `${window.location.pathname}?${qs}` : window.location.pathname;
    window.history.replaceState({}, "", next);
  }

  function hydrateFromUrl() {
    const params = new URLSearchParams(window.location.search);
    const md = params.get("mes_desde");
    const mh = params.get("mes_hasta");
    const selDesde = document.getElementById("csm_mes_desde");
    const selHasta = document.getElementById("csm_mes_hasta");
    if (selDesde && md) {
      if (!Array.from(selDesde.options).some((o) => o.value === md)) {
        const opt = document.createElement("option");
        opt.value = md;
        opt.textContent = md;
        selDesde.appendChild(opt);
      }
      selDesde.value = md;
    }
    if (selHasta && mh) {
      if (!Array.from(selHasta.options).some((o) => o.value === mh)) {
        const opt = document.createElement("option");
        opt.value = mh;
        opt.textContent = mh;
        selHasta.appendChild(opt);
      }
      selHasta.value = mh;
    }
  }

  function setupMarcasAutocomplete() {
    const sel = document.getElementById("csm_marcas_incluidos");
    const container = document.getElementById("csm_marcas_tags_container");
    const input = document.getElementById("csm_marcas_search");
    const dropdown = document.getElementById("csm_marcas_dropdown");
    const chipsBox = container?.querySelector(".tags-chips");
    if (!sel || !container || !input || !dropdown || !chipsBox || !marcasUrl) return;

    let timer = null;

    function renderChips() {
      chipsBox.innerHTML = "";
      Array.from(sel.options)
        .filter((o) => o.selected)
        .forEach((o) => {
          const chip = document.createElement("span");
          chip.className =
            "inline-flex items-center gap-1 px-2 py-0.5 rounded bg-sky-100 dark:bg-sky-900/50 text-sky-800 dark:text-sky-200 text-[11px] font-medium";
          chip.innerHTML = `<span>${escapeHtml(o.textContent)}</span><button type="button" class="ml-0.5 hover:text-rose-600" aria-label="Quitar">&times;</button>`;
          chip.querySelector("button")?.addEventListener("click", () => {
            o.remove();
            renderChips();
            syncUrlFromForm();
          });
          chipsBox.appendChild(chip);
        });
    }

    function addMarca(item) {
      const val = String(item.id);
      if (Array.from(sel.options).some((o) => o.value === val)) return;
      const opt = document.createElement("option");
      opt.value = val;
      opt.textContent = item.nombre || val;
      opt.selected = true;
      sel.appendChild(opt);
      renderChips();
      syncUrlFromForm();
    }

    async function loadSuggestions(q) {
      try {
        const resp = await fetch(`${marcasUrl}?q=${encodeURIComponent(q)}&limit=25`, {
          headers: { Accept: "application/json" },
          credentials: "same-origin",
        });
        if (!resp.ok) return;
        const data = await resp.json();
        const items = data.marcas || [];
        if (!items.length) {
          dropdown.classList.add("hidden");
          dropdown.innerHTML = "";
          return;
        }
        dropdown.innerHTML = items
          .map(
            (it) =>
              `<button type="button" data-id="${escapeHtml(it.id)}" data-nombre="${escapeHtml(it.nombre)}" class="w-full text-left px-3 py-1.5 text-xs hover:bg-sky-50 dark:hover:bg-slate-700 text-slate-800 dark:text-slate-100">${escapeHtml(it.nombre)}</button>`
          )
          .join("");
        dropdown.classList.remove("hidden");
        dropdown.querySelectorAll("button").forEach((btn) => {
          btn.addEventListener("click", () => {
            addMarca({ id: btn.dataset.id, nombre: btn.dataset.nombre });
            input.value = "";
            dropdown.classList.add("hidden");
          });
        });
      } catch (_err) {
        dropdown.classList.add("hidden");
      }
    }

    input.addEventListener("input", () => {
      clearTimeout(timer);
      timer = setTimeout(() => loadSuggestions(input.value.trim()), 200);
    });
    input.addEventListener("focus", () => {
      if (!dropdown.innerHTML) loadSuggestions(input.value.trim());
    });
    document.addEventListener("click", (ev) => {
      if (!container.contains(ev.target)) {
        dropdown.classList.add("hidden");
      }
    });
  }

  function renderKpis(ctx) {
    const st = ctx.stock_teorico || {};
    const tot = st.totales || {};
    const set = (id, val) => {
      const el = document.getElementById(id);
      if (el) el.textContent = val;
    };
    set("csm-kpi-producido", formatDoc(tot.producido));
    set("csm-kpi-compras", formatDoc(tot.compras));
    set("csm-kpi-ventas", formatDoc(tot.ventas));
    set("csm-kpi-consignacion", formatDoc(tot.consignacion));
    set("csm-kpi-neto", formatDoc(tot.neto_periodo));
    set("csm-kpi-articulos", String(st.cantidad_articulos || 0));

    const periodoBadge = document.getElementById("csm-periodo-badge");
    if (periodoBadge && ctx.desde_ar && ctx.hasta_ar) {
      periodoBadge.textContent = `Período: ${ctx.desde_ar} al ${ctx.hasta_ar}`;
    }

    const tabCounts = {
      stock_teorico: st.cantidad_articulos || 0,
      producido: (ctx.producido || {}).cantidad_articulos || 0,
      compras: (ctx.compras || {}).cantidad_articulos || 0,
      ventas: (ctx.ventas || {}).cantidad_articulos || 0,
      consignacion: (ctx.consignacion || {}).cantidad_articulos || 0,
    };
    Object.entries(tabCounts).forEach(([key, count]) => {
      const badge = document.querySelector(`[data-csm-tab-count="${key}"]`);
      if (badge) badge.textContent = String(count);
    });
  }

  function renderActiveTable() {
    const thead = document.getElementById("csm-table-head");
    const tbody = document.getElementById("csm-table-body");
    const tfoot = document.getElementById("csm-table-foot");
    const emptyEl = document.getElementById("csm-empty-state");
    if (!thead || !tbody || !tfoot || !lastCtx) return;

    const q = searchTerm.trim().toLowerCase();

    if (activeTab === "stock_teorico") {
      const st = lastCtx.stock_teorico || {};
      const filasAll = st.filas || [];
      const filas = q
        ? filasAll.filter(
            (r) =>
              (r.codigo_art || "").toLowerCase().includes(q) ||
              (r.marca || "").toLowerCase().includes(q) ||
              (r.articulo || "").toLowerCase().includes(q)
          )
        : filasAll;

      thead.innerHTML = `
        <tr class="bg-[#366092] text-white text-xs">
          <th class="px-3 py-2 text-left font-semibold">Código Art.</th>
          <th class="px-3 py-2 text-left font-semibold">Marca</th>
          <th class="px-3 py-2 text-left font-semibold">Artículo</th>
          <th class="px-3 py-2 text-right font-semibold">Producido</th>
          <th class="px-3 py-2 text-right font-semibold">Compras</th>
          <th class="px-3 py-2 text-right font-semibold">Ventas</th>
          <th class="px-3 py-2 text-right font-semibold">Consignación</th>
          <th class="px-3 py-2 text-right font-semibold">Neto Período</th>
        </tr>`;

      if (!filas.length) {
        tbody.innerHTML = "";
        tfoot.innerHTML = "";
        if (emptyEl) emptyEl.classList.remove("hidden");
        return;
      }
      if (emptyEl) emptyEl.classList.add("hidden");

      let tp = 0, tc = 0, tv = 0, tg = 0, tn = 0;
      tbody.innerHTML = filas
        .map((r) => {
          tp += Number(r.producido || 0);
          tc += Number(r.compras || 0);
          tv += Number(r.ventas || 0);
          tg += Number(r.consignacion || 0);
          tn += Number(r.neto_periodo || 0);
          const netoCls =
            Number(r.neto_periodo || 0) < 0
              ? "text-rose-600 dark:text-rose-400 font-semibold"
              : "text-emerald-700 dark:text-emerald-400 font-semibold";
          return `
            <tr class="border-b border-slate-100 dark:border-slate-700/60 hover:bg-slate-50 dark:hover:bg-slate-800/50 text-xs">
              <td class="px-3 py-1.5 font-mono text-slate-700 dark:text-slate-200">${escapeHtml(r.codigo_art)}</td>
              <td class="px-3 py-1.5 text-slate-700 dark:text-slate-200">${escapeHtml(r.marca)}</td>
              <td class="px-3 py-1.5 text-slate-900 dark:text-slate-100">${escapeHtml(r.articulo)}</td>
              <td class="px-3 py-1.5 text-right tabular-nums">${formatDoc(r.producido)}</td>
              <td class="px-3 py-1.5 text-right tabular-nums">${formatDoc(r.compras)}</td>
              <td class="px-3 py-1.5 text-right tabular-nums">${formatDoc(r.ventas)}</td>
              <td class="px-3 py-1.5 text-right tabular-nums">${formatDoc(r.consignacion)}</td>
              <td class="px-3 py-1.5 text-right tabular-nums ${netoCls}">${formatDoc(r.neto_periodo)}</td>
            </tr>`;
        })
        .join("");

      tfoot.innerHTML = `
        <tr class="bg-slate-100 dark:bg-slate-800 font-bold text-xs text-slate-900 dark:text-slate-100">
          <td class="px-3 py-2">TOTAL</td>
          <td class="px-3 py-2"></td>
          <td class="px-3 py-2">${filas.length} artículos</td>
          <td class="px-3 py-2 text-right tabular-nums">${formatDoc(tp)}</td>
          <td class="px-3 py-2 text-right tabular-nums">${formatDoc(tc)}</td>
          <td class="px-3 py-2 text-right tabular-nums">${formatDoc(tv)}</td>
          <td class="px-3 py-2 text-right tabular-nums">${formatDoc(tg)}</td>
          <td class="px-3 py-2 text-right tabular-nums">${formatDoc(tn)}</td>
        </tr>`;
      return;
    }

    const tabla = lastCtx[activeTab] || {};
    const mesesCols = lastCtx.meses_columnas || [];
    const filasAll = tabla.filas || [];
    const filas = q
      ? filasAll.filter(
          (r) =>
            (r.marca || "").toLowerCase().includes(q) ||
            (r.superart || "").toLowerCase().includes(q) ||
            (r.articulo || "").toLowerCase().includes(q) ||
            (r.codigo_art || "").toLowerCase().includes(q)
        )
      : filasAll;

    const thMeses = mesesCols
      .map((m) => `<th class="px-3 py-2 text-right font-semibold whitespace-nowrap">${escapeHtml(m.label || m.ym)}</th>`)
      .join("");
    thead.innerHTML = `
      <tr class="bg-[#366092] text-white text-xs">
        <th class="px-3 py-2 text-left font-semibold">Marca</th>
        <th class="px-3 py-2 text-left font-semibold">SuperArtículo</th>
        <th class="px-3 py-2 text-left font-semibold">Artículo</th>
        ${thMeses}
        <th class="px-3 py-2 text-right font-semibold whitespace-nowrap">TotalDoc</th>
      </tr>`;

    if (!filas.length) {
      tbody.innerHTML = "";
      tfoot.innerHTML = "";
      if (emptyEl) emptyEl.classList.remove("hidden");
      return;
    }
    if (emptyEl) emptyEl.classList.add("hidden");

    const sumMes = {};
    mesesCols.forEach((m) => (sumMes[m.ym] = 0));
    let sumTot = 0;

    tbody.innerHTML = filas
      .map((r) => {
        const pm = r.por_mes || {};
        sumTot += Number(r.total_doc || 0);
        const tdsMes = mesesCols
          .map((m) => {
            const v = Number(pm[m.ym] || 0);
            sumMes[m.ym] += v;
            return `<td class="px-3 py-1.5 text-right tabular-nums">${v ? formatDoc(v) : "-"}</td>`;
          })
          .join("");
        return `
          <tr class="border-b border-slate-100 dark:border-slate-700/60 hover:bg-slate-50 dark:hover:bg-slate-800/50 text-xs">
            <td class="px-3 py-1.5 text-slate-700 dark:text-slate-200">${escapeHtml(r.marca)}</td>
            <td class="px-3 py-1.5 font-mono text-slate-600 dark:text-slate-300">${escapeHtml(r.superart)}</td>
            <td class="px-3 py-1.5 text-slate-900 dark:text-slate-100">${escapeHtml(r.articulo)}</td>
            ${tdsMes}
            <td class="px-3 py-1.5 text-right tabular-nums font-semibold">${formatDoc(r.total_doc)}</td>
          </tr>`;
      })
      .join("");

    const tfootMes = mesesCols
      .map((m) => `<td class="px-3 py-2 text-right tabular-nums">${formatDoc(sumMes[m.ym])}</td>`)
      .join("");
    tfoot.innerHTML = `
      <tr class="bg-slate-100 dark:bg-slate-800 font-bold text-xs text-slate-900 dark:text-slate-100">
        <td class="px-3 py-2">TOTAL</td>
        <td class="px-3 py-2"></td>
        <td class="px-3 py-2">${filas.length} artículos</td>
        ${tfootMes}
        <td class="px-3 py-2 text-right tabular-nums">${formatDoc(sumTot)}</td>
      </tr>`;
  }

  function updateTabStyles() {
    document.querySelectorAll("[data-csm-tab]").forEach((btn) => {
      const isAct = btn.dataset.csmTab === activeTab;
      btn.classList.toggle("bg-sky-600", isAct);
      btn.classList.toggle("text-white", isAct);
      btn.classList.toggle("bg-slate-100", !isAct);
      btn.classList.toggle("dark:bg-slate-800", !isAct);
      btn.classList.toggle("text-slate-700", !isAct);
      btn.classList.toggle("dark:text-slate-200", !isAct);
    });
  }

  function renderTable(response) {
    const extra = response?.meta?.extra || {};
    const ctx = extra.control_stock_mensual;
    if (!ctx) return;
    lastCtx = ctx;
    syncUrlFromForm();
    renderKpis(ctx);
    updateTabStyles();
    renderActiveTable();
  }

  window.controlStockMensualHandler = { renderTable };

  document.addEventListener("reportDataLoaded", (event) => {
    if (!event.detail || event.detail.slug !== "control-stock-mensual") return;
    renderTable(event.detail.response);
  });

  document.addEventListener("DOMContentLoaded", () => {
    hydrateFromUrl();
    setupMarcasAutocomplete();

    document.querySelectorAll("[data-csm-tab]").forEach((btn) => {
      btn.addEventListener("click", () => {
        activeTab = btn.dataset.csmTab || "stock_teorico";
        updateTabStyles();
        renderActiveTable();
      });
    });

    const searchInput = document.getElementById("csm-search-input");
    if (searchInput) {
      searchInput.addEventListener("input", () => {
        searchTerm = searchInput.value || "";
        renderActiveTable();
      });
    }
  });
})();
