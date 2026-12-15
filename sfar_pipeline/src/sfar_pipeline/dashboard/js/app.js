/** Main SFAR Dashboard Coordinator — strictly data-driven, zero state/year/catalogue hardcoding. */

import { api, buildPdfCropUrl, escapeHtml, formatFiscalValue, formatSignedPct, unitLabel } from "./api.js";
import { renderCompositionCard, renderGroupedBarChart, renderMultiLineChart, renderSparklineSVG } from "./charts.js";
import { createDialogControllers } from "./dialogs.js";
import { renderIndiaMap } from "./indiaMap.js";
import { attachTableSort, buildSortableTableHtml } from "./tableComponent.js";

const store = {
  meta: null,
  geojson: null,
  stateCode: "ALL",
  fy: "ALL",
  activeView: "OVERVIEW", // OVERVIEW | RECEIPTS | EXPENDITURE | DEFICIT_DEBT | BUDGET_CONTROL | ACCOUNT_QUALITY | FINDINGS | EXPLORER
  mapMetricId: "revenue_receipts",
};

const stateFilterEl = document.getElementById("state-filter");
const fyFilterEl = document.getElementById("fy-filter");
const tablistEl = document.getElementById("pillar-tablist");
const viewContainer = document.getElementById("view-container");
const statusBanner = document.getElementById("status-banner");
const statusBannerText = document.getElementById("status-banner-text");
const footerStatsEl = document.getElementById("footer-catalogue-stats");

function navigateToView(viewId) {
  store.activeView = viewId;
  tablistEl.querySelectorAll("[data-view-tab]").forEach((b) =>
    b.setAttribute("aria-selected", b.dataset.viewTab === viewId ? "true" : "false")
  );
  renderCurrentView();
  window.scrollTo({ top: 0, behavior: "smooth" });
}

const dialogs = createDialogControllers(() => ({ state: store.stateCode, fy: store.fy }), navigateToView);

function initThemeToggle() {
  const btn = document.getElementById("theme-toggle");
  const textEl = document.getElementById("theme-toggle-text");
  const apply = (mode) => {
    if (mode === "dark" || mode === "light") {
      document.documentElement.dataset.theme = mode;
      btn.setAttribute("aria-pressed", mode === "dark" ? "true" : "false");
      textEl.textContent = mode === "dark" ? "Dark" : "Light";
    } else {
      delete document.documentElement.dataset.theme;
      const prefersDark = window.matchMedia("(prefers-color-scheme: dark)").matches;
      btn.setAttribute("aria-pressed", prefersDark ? "true" : "false");
      textEl.textContent = prefersDark ? "Dark" : "Light";
    }
  };

  apply(localStorage.getItem("sfar-theme"));
  btn.addEventListener("click", () => {
    const cur = document.documentElement.dataset.theme
      || (window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
    const next = cur === "dark" ? "light" : "dark";
    localStorage.setItem("sfar-theme", next);
    apply(next);
  });
}

function populateDynamicFilters(meta) {
  const prevState = store.stateCode;
  const prevFy = store.fy;

  stateFilterEl.innerHTML = [
    `<option value="ALL">All Ingested States (${meta.states.length})</option>`,
    ...meta.states.map((s) => `<option value="${escapeHtml(s.state_code)}">${escapeHtml(s.state_name)} (${escapeHtml(s.state_code)}) — ${s.years.join(", ")}</option>`),
  ].join("");

  if (prevState !== "ALL" && meta.states.some((s) => s.state_code === prevState)) {
    stateFilterEl.value = prevState;
  } else {
    store.stateCode = "ALL";
    stateFilterEl.value = "ALL";
  }

  fyFilterEl.innerHTML = [
    `<option value="ALL">Latest Available (${escapeHtml(meta.default_fy || "All")})</option>`,
    ...meta.financial_years.map((y) => `<option value="${escapeHtml(y)}">FY ${escapeHtml(y)}</option>`),
  ].join("");

  if (prevFy !== "ALL" && meta.financial_years.includes(prevFy)) {
    fyFilterEl.value = prevFy;
  } else {
    store.fy = "ALL";
    fyFilterEl.value = "ALL";
  }

  const tabs = [
    ...meta.pillars.map((p) => ({ id: p.id, label: p.short_label })),
    { id: "FINDINGS", label: "Audit Findings & Recs" },
    { id: "EXPLORER", label: "All Tables & PDF Map" },
  ];

  tablistEl.innerHTML = tabs.map((t) => `
    <button type="button" role="tab" class="pillar-tab" data-view-tab="${escapeHtml(t.id)}"
            aria-selected="${store.activeView === t.id ? "true" : "false"}">
      ${escapeHtml(t.label)}
    </button>
  `).join("");

  const tabBtns = [...tablistEl.querySelectorAll("[data-view-tab]")];
  tabBtns.forEach((tabBtn, idx) => {
    tabBtn.addEventListener("click", () => {
      store.activeView = tabBtn.dataset.viewTab;
      tabBtns.forEach((b) => b.setAttribute("aria-selected", b === tabBtn ? "true" : "false"));
      renderCurrentView();
    });
    tabBtn.addEventListener("keydown", (ev) => {
      let targetIdx = null;
      if (ev.key === "ArrowRight") targetIdx = (idx + 1) % tabBtns.length;
      else if (ev.key === "ArrowLeft") targetIdx = (idx - 1 + tabBtns.length) % tabBtns.length;
      else if (ev.key === "Home") targetIdx = 0;
      else if (ev.key === "End") targetIdx = tabBtns.length - 1;
      if (targetIdx !== null) {
        ev.preventDefault();
        tabBtns[targetIdx].focus();
        tabBtns[targetIdx].click();
      }
    });
  });

  if (meta.catalogue_stats) {
    const cs = meta.catalogue_stats;
    footerStatsEl.textContent = `${cs.reports_ingested} SFAR reports ingested • ${cs.indicators_count} canonical indicators • ${cs.math_rules_count} accounting rules • ${cs.glossary_count} glossary terms`;
  }
}

function renderPdfGalleryHtml(chartsList, limit = 12) {
  const items = (chartsList || []).filter((ch) => ch.report_id && ch.bbox);
  if (!items.length) return `<p class="muted-note">No PDF figures/charts extracted for this view.</p>`;

  return `
    <div class="pdf-gallery-grid">
      ${items.slice(0, limit).map((ch) => {
        const cropUrl = buildPdfCropUrl(ch.report_id, ch.pdf_page, ch.bbox, 130);
        return `
          <article class="card pdf-figure-card">
            <div>
              <div class="finding-meta" style="margin-bottom:6px">
                <span class="badge badge-pillar">${escapeHtml(ch.state_name)} • ${escapeHtml(ch.chart_id_printed || "Figure")}</span>
                <span class="mono-id">PDF p.${ch.pdf_page}</span>
              </div>
              <h4 style="margin:0 0 8px; font-size:0.86rem; line-height:1.35">${escapeHtml(ch.caption)}</h4>
            </div>
            ${cropUrl ? `
              <div class="pdf-figure-img-wrap">
                <img src="${cropUrl}" alt="${escapeHtml(ch.caption)}" loading="lazy" />
              </div>
            ` : ""}
            <div style="display:flex; justify-content:space-between; align-items:center; gap:8px; font-size:0.76rem">
              <span class="mono-id">${ch.printed_page ? `Printed p.${escapeHtml(ch.printed_page)}` : `Page ${ch.pdf_page}`}</span>
              <button type="button" class="btn btn-secondary"
                      data-open-pdf="${escapeHtml(ch.report_id)}|${ch.pdf_page}"
                      data-bbox='${escapeHtml(JSON.stringify(ch.bbox || null))}'
                      data-title="${escapeHtml(ch.caption)}">
                Open PDF Page + Box
              </button>
            </div>
          </article>
        `;
      }).join("")}
    </div>
  `;
}

function renderKpiCardHtml(card) {
  const spark = card.sparkline?.length ? renderSparklineSVG(card.sparkline) : "";
  const compareHtml = card.state_comparisons?.length
    ? (() => {
        const maxVal = Math.max(...card.state_comparisons.map((c) => Math.abs(c.value || 0)), 1);
        return `
          <div class="state-compare-bars">
            ${card.state_comparisons.map((sc) => {
              const pct = Math.min(100, (Math.abs(sc.value || 0) / maxVal) * 100);
              const pdfTag = sc.report_id
                ? `<button type="button" class="link-btn" style="font-size:0.71rem" data-open-pdf="${escapeHtml(sc.report_id)}|${sc.pdf_page}" data-bbox='${escapeHtml(JSON.stringify(sc.bbox || null))}' data-title="${escapeHtml(card.canonical_name)} (${escapeHtml(sc.state_code)})">p.${sc.printed_page || sc.pdf_page}</button>`
                : "";
              return `
                <div class="compare-bar-row">
                  <span><strong>${escapeHtml(sc.state_code)}</strong> ${pdfTag}</span>
                  <div class="compare-track"><div class="compare-fill" style="width:${pct.toFixed(1)}%"></div></div>
                  <span class="num">${formatFiscalValue(sc.value, card.unit)}</span>
                </div>
              `;
            }).join("")}
          </div>
        `;
      })()
    : "";

  const prov = card.provenance;
  const srcLabel = prov
    ? `${prov.chapter_no ? `Ch.${prov.chapter_no} • ` : ""}${prov.table_id_printed || "Table"} • p.${prov.printed_page || prov.pdf_page}`
    : "SFAR";

  return `
    <article class="kpi-card">
      <div class="kpi-top">
        <h3 class="kpi-name">${escapeHtml(card.canonical_name)}</h3>
        <span class="badge ${card.validation_status === "verified" ? "badge-verified" : "badge-mixed"}">
          ${escapeHtml(card.validation_status || "verified")}
        </span>
      </div>

      <div class="kpi-value-row">
        <div class="kpi-value">${card.state_comparisons?.length ? `${card.state_comparisons.length} States` : formatFiscalValue(card.primary_value, card.unit)}</div>
        ${spark}
      </div>

      <div class="kpi-meta-pills">
        ${card.yoy_pct !== undefined && card.yoy_pct !== null ? `<span class="badge ${card.yoy_pct >= 0 ? "badge-verified" : "badge-alert"}">YoY ${formatSignedPct(card.yoy_pct)}</span>` : ""}
        ${card.pct_of_gsdp !== undefined && card.pct_of_gsdp !== null ? `<span class="badge badge-pillar">${card.pct_of_gsdp}% of GSDP</span>` : ""}
        ${card.pct_of_be !== undefined && card.pct_of_be !== null ? `<span class="badge badge-pillar">${card.pct_of_be}% of BE</span>` : ""}
      </div>

      ${compareHtml}
      <p class="kpi-plain">${escapeHtml(card.plain_english_summary)}</p>

      <div class="kpi-footer">
        <button type="button" class="link-btn" data-open-ind="${escapeHtml(card.indicator_id)}">Inspect Evidence &amp; Formula →</button>
        ${prov && prov.report_id ? `<button type="button" class="link-btn" data-open-pdf="${escapeHtml(prov.report_id)}|${prov.pdf_page}" data-bbox='${escapeHtml(JSON.stringify(prov.bbox || null))}' data-title="${escapeHtml(card.canonical_name)}">${escapeHtml(srcLabel)}</button>` : ""}
      </div>
    </article>
  `;
}

function renderExecutivePanelHtml(overview) {
  if (overview.mode === "single_state" && overview.selected_state) {
    const st = overview.selected_state;
    const dq = overview.data_quality?.[0] || {};
    const tocTop = (st.toc || []).slice(0, 8);
    return `
      <div class="card" style="display:flex; flex-direction:column; justify-content:space-between; gap:14px">
        <div>
          <div class="finding-meta">
            <span class="badge badge-pillar">${escapeHtml(st.state_code)} • FY ${escapeHtml(st.financial_year)}</span>
            <span class="badge badge-verified">${dq.verified_tables ?? 0} / ${dq.total_tables ?? 0} Tables Verified</span>
            <span class="badge badge-pillar">${escapeHtml(st.schema_version || "3ch")} layout</span>
          </div>
          <h2 style="margin:8px 0 4px; font-size:1.35rem">${escapeHtml(st.state_name)} — State Finances Audit Report</h2>
          <p class="muted-note" style="margin:0">${escapeHtml(st.report_number || "CAG SFAR")} • ${st.total_pages || "—"} PDF pages • Dual-engine consensus: ${dq.consensus_rate_pct ?? "—"}%</p>
        </div>

        <div>
          <h3 style="margin:0 0 8px; font-size:0.88rem; text-transform:uppercase; color:var(--ink-muted)">Report Chapter Structure (Click to Open PDF)</h3>
          <div style="display:grid; grid-template-columns:repeat(auto-fill, minmax(220px, 1fr)); gap:8px">
            ${tocTop.map((t) => `
              <button type="button" class="search-hit" style="margin:0; padding:8px 10px"
                      data-open-pdf="${escapeHtml(st.report_id)}|${t.pdf_page || 1}" data-title="${escapeHtml(t.title)}">
                <span style="font-size:0.8rem"><strong>${escapeHtml(t.section_code || "")}</strong> ${escapeHtml(t.title)}</span>
                <span class="mono-id">p.${t.pdf_page || 1}</span>
              </button>
            `).join("") || `<p class="muted-note">No outline entries available.</p>`}
          </div>
        </div>

        <div style="display:flex; flex-wrap:wrap; gap:10px; padding-top:8px; border-top:1px solid var(--border)">
          <button type="button" class="btn btn-primary" data-open-pdf="${escapeHtml(st.report_id)}|1" data-title="${escapeHtml(st.state_name)} SFAR Cover">Open Source PDF Viewer</button>
          <a class="btn btn-secondary" href="/api/reports/${encodeURIComponent(st.report_id)}/pdf" target="_blank" rel="noopener">Open Full PDF ↗</a>
          <button type="button" class="btn btn-secondary" data-reset-all>Compare All Ingested States</button>
        </div>
      </div>
    `;
  }

  const states = overview.map_states || [];
  return `
    <div class="card" style="display:flex; flex-direction:column; gap:14px">
      <div>
        <div class="finding-meta">
          <span class="badge badge-pillar">ALL INGESTED STATES (${states.length})</span>
          <span class="badge badge-verified">SFAR-Only Grounded</span>
        </div>
        <h2 style="margin:8px 0 4px; font-size:1.3rem">Multi-State SFAR Comparison Matrix</h2>
        <p class="muted-note" style="margin:0">
          Dynamically assembled from extracted SFAR bundles. Click any row or state on the India map to drill down from macro aggregates to exact PDF coordinates.
        </p>
      </div>

      ${buildSortableTableHtml({
        id: "overview-states-matrix",
        caption: "Ingested SFAR states summary",
        columns: [
          { label: "State", sortable: true },
          { label: "FY", sortable: true },
          { label: "GSDP (₹ Cr)", sortable: true, numeric: true },
          { label: "Rev. Receipts", sortable: true, numeric: true },
          { label: "Fiscal Deficit %", sortable: true, numeric: true },
          { label: "Verified Tables", sortable: true, numeric: true },
          { label: "Findings", sortable: true, numeric: true },
        ],
        rowsHtml: states.map((s) => `
          <tr>
            <td>
              <button type="button" class="link-btn" data-select-state="${escapeHtml(s.state_code)}">
                <strong>${escapeHtml(s.state_name)}</strong> (${escapeHtml(s.state_code)})
              </button>
              <div class="mono-id">${escapeHtml(s.report_number || "")} • <button type="button" class="link-btn" style="font-size:0.72rem" data-open-pdf="${escapeHtml(s.report_id)}|1" data-title="${escapeHtml(s.state_name)} SFAR">PDF</button></div>
            </td>
            <td>${escapeHtml(s.financial_year)}</td>
            <td class="num-cell" data-sort-num="${s.metrics?.gsdp ?? ""}">${formatFiscalValue(s.metrics?.gsdp, "INR_crore")}</td>
            <td class="num-cell" data-sort-num="${s.metrics?.revenue_receipts ?? ""}">${formatFiscalValue(s.metrics?.revenue_receipts, "INR_crore")}</td>
            <td class="num-cell" data-sort-num="${s.metrics?.fiscal_deficit_gsdp_pct ?? ""}">${formatFiscalValue(s.metrics?.fiscal_deficit_gsdp_pct, "percent")}</td>
            <td class="num-cell" data-sort-num="${s.verified_tables}">${s.verified_tables} / ${s.total_tables}</td>
            <td class="num-cell" data-sort-num="${s.findings_count}">${s.findings_count}</td>
          </tr>
        `).join(""),
      })}
    </div>
  `;
}

async function renderOverviewView() {
  const overview = await api.getOverview(store.stateCode, store.fy);
  if (overview.mode === "empty") {
    viewContainer.innerHTML = `<div class="card"><h2>No SFAR Data Ingested</h2><p class="muted-note">Run <code>sfar-extract ingest &lt;sfar.pdf&gt;</code> and click Refresh Data.</p></div>`;
    return;
  }

  viewContainer.innerHTML = `
    <div class="hero-grid">
      <div id="india-map-panel" class="card"></div>
      <div id="executive-panel">${renderExecutivePanelHtml(overview)}</div>
    </div>

    <div class="section-header">
      <div>
        <h2 class="section-title">Statistical Diagrams &amp; Fiscal Trends</h2>
        <p class="section-subtitle">Interactive multi-year trajectories, compositional splits, cross-state aggregates, and pillar audit coverage.</p>
      </div>
    </div>
    <div id="overview-charts-grid" class="charts-grid"></div>

    <div class="section-header">
      <div>
        <h2 class="section-title">Headline Fiscal Aggregates (${overview.selected_state ? escapeHtml(overview.selected_state.state_name) : "Cross-State"})</h2>
        <p class="section-subtitle">Extracted from canonical SFAR tables with YoY change, % of GSDP, BE variance, and exact source citations.</p>
      </div>
    </div>
    <div class="kpi-grid-wrap">
      <div class="kpi-grid">
        ${overview.kpi_cards.map(renderKpiCardHtml).join("")}
      </div>
    </div>

    <div class="section-header">
      <div>
        <h2 class="section-title">Extracted PDF Charts &amp; Diagrams Preview</h2>
        <p class="section-subtitle">Cropped directly from the original CAG SFAR PDF pages — click any figure to view its full highlighted source page.</p>
      </div>
      <button type="button" class="btn btn-secondary" data-jump-pillar="EXPLORER">Browse All Tables &amp; Charts →</button>
    </div>
    ${renderPdfGalleryHtml(overview.pdf_charts_preview, 6)}

    <div class="section-header">
      <div>
        <h2 class="section-title">Explore SFAR Pillars (Top-to-Leaf Drill-Down)</h2>
        <p class="section-subtitle">Jump directly to Receipts, Expenditure, Fiscal Deficit &amp; Debt, Budgetary Control, or Accounts Quality.</p>
      </div>
    </div>
    <div class="pillar-cards-grid">
      ${overview.pillar_summary.map((p) => `
        <button type="button" class="pillar-summary-card" data-jump-pillar="${escapeHtml(p.id)}">
          <div style="display:flex; justify-content:space-between; width:100%; align-items:center">
            <strong>${escapeHtml(p.label)}</strong>
            <span class="badge badge-pillar">${p.mapped_indicators_count} KPIs</span>
          </div>
          <p class="muted-note" style="margin:0; font-size:0.8rem">${escapeHtml(p.description)}</p>
          <div class="pillar-stats-row">
            <span>${p.tables_count} Tables</span>
            <span>•</span>
            <span>${p.findings_count} Findings</span>
            <span>•</span>
            <span>${p.recommendations_count} Recs</span>
          </div>
        </button>
      `).join("")}
    </div>
  `;

  renderIndiaMap(document.getElementById("india-map-panel"), {
    geojson: store.geojson,
    mapStates: overview.map_states,
    selectedStateCode: store.stateCode,
    activeMetricId: store.mapMetricId,
    onSelectState: (nextCode) => {
      store.stateCode = nextCode;
      stateFilterEl.value = nextCode;
      renderCurrentView();
    },
    onChangeMetric: (metricId) => {
      store.mapMetricId = metricId;
      renderOverviewView();
    },
  });

  const chartsGrid = document.getElementById("overview-charts-grid");
  const charts = overview.charts || {};
  if (charts.fiscal_trajectory) {
    const slot = document.createElement("div");
    chartsGrid.appendChild(slot);
    renderMultiLineChart(slot, {
      ...charts.fiscal_trajectory,
      onSelectIndicator: (iid) => dialogs.openIndicatorDrawer(iid),
    });
  }
  if (charts.receipts_composition) {
    const slot = document.createElement("div");
    chartsGrid.appendChild(slot);
    renderCompositionCard(slot, {
      ...charts.receipts_composition,
      onSelectIndicator: (iid) => dialogs.openIndicatorDrawer(iid),
    });
  }
  if (charts.expenditure_composition) {
    const slot = document.createElement("div");
    chartsGrid.appendChild(slot);
    renderCompositionCard(slot, {
      ...charts.expenditure_composition,
      onSelectIndicator: (iid) => dialogs.openIndicatorDrawer(iid),
    });
  }
  if (charts.state_comparison) {
    const slot = document.createElement("div");
    chartsGrid.appendChild(slot);
    renderGroupedBarChart(slot, {
      title: charts.state_comparison.title,
      categories: charts.state_comparison.states,
      series: charts.state_comparison.series,
      unit: charts.state_comparison.unit,
      onSelectIndicator: (iid) => dialogs.openIndicatorDrawer(iid),
    });
  }
  if (charts.revenue_trends_by_state) {
    const slot = document.createElement("div");
    chartsGrid.appendChild(slot);
    renderMultiLineChart(slot, {
      ...charts.revenue_trends_by_state,
      onSelectIndicator: (iid) => dialogs.openIndicatorDrawer(iid),
    });
  }
  if (charts.pillar_activity) {
    const slot = document.createElement("div");
    chartsGrid.appendChild(slot);
    renderGroupedBarChart(slot, {
      title: charts.pillar_activity.title,
      caption: "Number of extracted tables, CAG findings, and mapped KPIs per pillar.",
      categories: charts.pillar_activity.categories,
      series: charts.pillar_activity.series,
      unit: "count",
    });
  }

  const matrixTbl = viewContainer.querySelector("#overview-states-matrix");
  if (matrixTbl) attachTableSort(matrixTbl);

  wireCommonInteractiveTriggers(viewContainer);
}

async function renderPillarView(pillarId) {
  const data = await api.getPillar(pillarId, store.stateCode, store.fy);
  const p = data.pillar;
  const pc = data.pillar_charts || {};

  viewContainer.innerHTML = `
    <div class="card" style="margin-bottom:18px">
      <div class="finding-meta">
        <span class="badge badge-pillar">${escapeHtml(p.id)}</span>
        <span class="badge badge-verified">${data.indicators.length} Canonical Indicators Extracted</span>
        <span class="badge badge-pillar">${data.tables.length} SFAR Tables</span>
        <span class="badge badge-pillar">${data.pdf_charts.length} PDF Figures</span>
        <span class="badge badge-pillar">${data.findings.length} Findings • ${data.recommendations.length} Recs</span>
      </div>
      <h1 style="margin:8px 0 4px; font-size:1.35rem">${escapeHtml(p.label)}</h1>
      <p class="muted-note" style="margin:0">${escapeHtml(p.description)}</p>
    </div>

    <div class="section-header">
      <div>
        <h2 class="section-title">Statistical Charts &amp; Analytics (${escapeHtml(p.label)})</h2>
        <p class="section-subtitle">Auto-generated from extracted multi-year trends, budget execution, indicator magnitudes, and chapter coverage.</p>
      </div>
    </div>
    <div id="pillar-charts-grid" class="charts-grid" style="margin-bottom:20px"></div>

    <div class="section-header">
      <div>
        <h2 class="section-title">Top-to-Leaf Indicators (${data.indicators.length})</h2>
        <p class="section-subtitle">Ordered hierarchically from macro aggregates down to leaf components. Click any indicator for full trend, formula &amp; PDF proof.</p>
      </div>
    </div>
    <div class="kpi-grid-wrap">
      <div class="kpi-grid">
        ${data.indicators.map((ind) => {
          const primaryObs = ind.observations[0];
          const cardObj = {
            indicator_id: ind.indicator_id,
            canonical_name: `${"↳ ".repeat(Math.max(0, ind.hierarchy_level - 1))}${ind.canonical_name}`,
            unit: ind.unit,
            plain_english_summary: ind.plain_english_summary,
            primary_value: ind.observations.length === 1 ? primaryObs.latest_actual : null,
            yoy_pct: ind.observations.length === 1 ? primaryObs.yoy_pct : null,
            pct_of_gsdp: ind.observations.length === 1 ? primaryObs.pct_of_gsdp : null,
            pct_of_be: ind.observations.length === 1 ? primaryObs.pct_of_be : null,
            validation_status: primaryObs?.validation_status || "verified",
            sparkline: ind.observations.length === 1
              ? (primaryObs.series || []).filter((s) => s.stage === "Actuals").map((s) => ({ fy: s.fy, value: s.value }))
              : [],
            state_comparisons: ind.observations.length > 1
              ? ind.observations.map((o) => ({
                  state_code: o.state_code,
                  report_id: o.report_id,
                  value: o.latest_actual,
                  pdf_page: o.pdf_page,
                  printed_page: o.printed_page,
                  bbox: o.bbox,
                }))
              : [],
            provenance: primaryObs,
          };
          return renderKpiCardHtml(cardObj);
        }).join("") || `<p class="muted-note">No canonical summary rows matched for this pillar; explore full extracted tables and PDF charts below.</p>`}
      </div>
    </div>

    ${data.pdf_charts?.length ? `
      <div class="section-header">
        <div>
          <h2 class="section-title">Diagrams &amp; Charts from SFAR PDF (${data.pdf_charts.length})</h2>
          <p class="section-subtitle">Real extracted figures cropped directly from report pages. Click any figure to view the full highlighted page.</p>
        </div>
      </div>
      ${renderPdfGalleryHtml(data.pdf_charts, 12)}
    ` : ""}

    <div class="section-header">
      <div>
        <h2 class="section-title">Extracted SFAR Source Tables (${data.tables.length})</h2>
        <p class="section-subtitle">Click "Inspect Ledger" for sortable columns &amp; CSV export, or "PDF" to inspect the exact source table bounding box.</p>
      </div>
    </div>
    <div class="card">
      ${buildSortableTableHtml({
        id: "pillar-tables-list",
        caption: `${p.label} extracted tables`,
        columns: [
          { label: "State", sortable: true },
          { label: "Table ID", sortable: true },
          { label: "Caption", sortable: true },
          { label: "Pages", sortable: true },
          { label: "Unit", sortable: true },
          { label: "Status", sortable: true },
          { label: "Rows", sortable: true, numeric: true },
          { label: "Actions", sortable: false },
        ],
        rowsHtml: data.tables.map((t) => `
          <tr>
            <td><strong>${escapeHtml(t.state_name)}</strong></td>
            <td class="mono-id">${escapeHtml(t.table_id_printed || "—")}</td>
            <td>${escapeHtml(t.caption)}</td>
            <td class="mono-id">PDF ${(t.pdf_pages || []).join(",")}</td>
            <td>${escapeHtml(unitLabel(t.unit_as_printed))}</td>
            <td><span class="badge ${t.validation_status === "verified" ? "badge-verified" : "badge-quarantined"}">${escapeHtml(t.validation_status)}</span></td>
            <td class="num-cell" data-sort-num="${t.row_count}">${t.row_count}</td>
            <td style="white-space:nowrap">
              <button type="button" class="link-btn" data-open-table="${escapeHtml(t.table_uid)}">Inspect Ledger</button>
              •
              <button type="button" class="link-btn" data-open-pdf="${escapeHtml(t.report_id)}|${t.pdf_pages?.[0] || 1}" data-bbox='${escapeHtml(JSON.stringify(t.bbox || null))}' data-title="${escapeHtml(t.caption)}">PDF</button>
            </td>
          </tr>
        `).join(""),
      })}
    </div>

    ${data.recommendations?.length ? `
      <div class="section-header">
        <div>
          <h2 class="section-title">Audit Recommendations (${data.recommendations.length})</h2>
        </div>
      </div>
      <div class="findings-grid">
        ${data.recommendations.map(renderRecCardHtml).join("")}
      </div>
    ` : ""}

    <div class="section-header">
      <div>
        <h2 class="section-title">CAG Audit Findings (${data.findings.length})</h2>
        <p class="section-subtitle">Extracted verbatim from report chapters with Government Replies, clickable Table references, and PDF page highlights.</p>
      </div>
    </div>
    <div class="findings-grid">
      ${data.findings.map(renderFindingCardHtml).join("") || `<p class="muted-note">No findings categorized under ${escapeHtml(p.label)}.</p>`}
    </div>

    ${data.unmatched_catalogue?.length ? `
      <details class="card" style="margin-top:20px">
        <summary style="cursor:pointer; font-weight:700">Additional Catalogue Reference Indicators (${data.unmatched_catalogue.length} defined in SFAR Schema)</summary>
        <div style="display:grid; grid-template-columns:repeat(auto-fill, minmax(260px, 1fr)); gap:10px; margin-top:12px">
          ${data.unmatched_catalogue.map((u) => `
            <div style="padding:10px; border:1px solid var(--border); border-radius:8px; font-size:0.8rem">
              <button type="button" class="link-btn" data-open-ind="${escapeHtml(u.indicator_id)}"><strong>${escapeHtml(u.canonical_name)}</strong></button>
              <div class="muted-note" style="margin-top:4px">${escapeHtml(u.plain_english_summary)}</div>
            </div>
          `).join("")}
        </div>
      </details>
    ` : ""}
  `;

  const chartWrap = document.getElementById("pillar-charts-grid");
  if (pc.multi_year_trends?.labels?.length && pc.multi_year_trends?.series?.length) {
    const slot = document.createElement("div");
    chartWrap.appendChild(slot);
    renderMultiLineChart(slot, {
      ...pc.multi_year_trends,
      onSelectIndicator: (iid) => dialogs.openIndicatorDrawer(iid),
    });
  }
  if (pc.indicator_comparison?.categories?.length) {
    const slot = document.createElement("div");
    chartWrap.appendChild(slot);
    renderGroupedBarChart(slot, {
      ...pc.indicator_comparison,
      onSelectIndicator: (iid) => dialogs.openIndicatorDrawer(iid),
    });
  }
  if (pc.budget_vs_actual?.length) {
    const slot = document.createElement("div");
    chartWrap.appendChild(slot);
    renderGroupedBarChart(slot, {
      title: `${p.label}: Budget Estimate (BE) vs Actuals`,
      caption: "Comparing sanctioned Budget Estimates against audited Actuals (₹ Crore)",
      categories: pc.budget_vs_actual.map((x) => x.label),
      series: [
        { indicator_id: pc.budget_vs_actual[0].indicator_id, label: "Budget Estimate (BE)", values: pc.budget_vs_actual.map((x) => x.be) },
        { indicator_id: pc.budget_vs_actual[0].indicator_id, label: "Actuals", values: pc.budget_vs_actual.map((x) => x.actual) },
      ],
      unit: "INR_crore",
      onSelectIndicator: (iid) => dialogs.openIndicatorDrawer(iid),
    });
  }
  if (pc.coverage_breakdown?.categories?.length) {
    const slot = document.createElement("div");
    chartWrap.appendChild(slot);
    renderGroupedBarChart(slot, {
      ...pc.coverage_breakdown,
      caption: "Extracted tables verified vs queued for audit review by report chapter.",
    });
  }

  const tblEl = viewContainer.querySelector("#pillar-tables-list");
  if (tblEl) attachTableSort(tblEl);
  wireCommonInteractiveTriggers(viewContainer);
}

function renderRecCardHtml(rec) {
  const pdfPage = rec.provenance?.pdf_page || 1;
  return `
    <article class="card finding-card">
      <div class="finding-meta">
        <span class="badge badge-pillar">${escapeHtml(rec.state_name)} • Ch.${escapeHtml(rec.chapter_no)}</span>
        <span class="badge ${rec.rec_source === "chapter_end" ? "badge-verified" : "badge-mixed"}">${escapeHtml(rec.rec_source)}</span>
      </div>
      <p style="margin:0; font-size:0.86rem">${escapeHtml(rec.rec_text)}</p>
      <div class="chip-row">
        ${(rec.linked_indicators || []).map((iid) => `<button type="button" class="chip-btn" data-open-ind="${escapeHtml(iid)}">${escapeHtml(iid.replace("SFAR.", ""))}</button>`).join("")}
        ${rec.report_id ? `<button type="button" class="chip-btn" data-open-pdf="${escapeHtml(rec.report_id)}|${pdfPage}" data-bbox='${escapeHtml(JSON.stringify(rec.provenance?.bbox || null))}' data-title="Recommendation Ch.${escapeHtml(rec.chapter_no)}">Open PDF p.${pdfPage}</button>` : ""}
      </div>
    </article>
  `;
}

function renderFindingCardHtml(f) {
  const pdfPage = f.provenance?.pdf_page || 1;
  return `
    <article class="card finding-card">
      <div class="finding-meta">
        <span class="badge badge-pillar">${escapeHtml(f.state_name)} • §${escapeHtml(f.section_no || f.chapter_no)}</span>
        <span class="badge badge-pillar">${escapeHtml(f.pillar)}</span>
        ${f.is_good_practice ? `<span class="badge badge-good">Good Practice</span>` : ""}
      </div>
      <h3 class="finding-title">${escapeHtml(f.title)}</h3>
      <p class="finding-excerpt">${escapeHtml((f.observation_text || "").slice(0, 320))}${(f.observation_text || "").length > 320 ? "…" : ""}</p>
      ${f.govt_reply_text ? `<div class="finding-subblock"><strong>Government Reply:</strong> ${escapeHtml(f.govt_reply_text.slice(0, 220))}${f.govt_reply_text.length > 220 ? "…" : ""}</div>` : ""}
      ${f.provenance?.citation_text ? `<div class="mono-id">${escapeHtml(f.provenance.citation_text)}</div>` : ""}
      <div class="chip-row">
        ${(f.linked_indicators || []).slice(0, 4).map((iid) => `
          <button type="button" class="chip-btn" data-open-ind="${escapeHtml(iid)}">${escapeHtml(iid.replace("SFAR.", ""))}</button>
        `).join("")}
        ${(f.referenced_table_links || []).map((tl) => `
          <button type="button" class="chip-btn" data-open-table="${escapeHtml(tl.table_uid)}">${escapeHtml(tl.label)}</button>
        `).join("")}
        ${f.report_id ? `<button type="button" class="chip-btn" data-open-pdf="${escapeHtml(f.report_id)}|${pdfPage}" data-bbox='${escapeHtml(JSON.stringify(f.provenance?.bbox || null))}' data-title="${escapeHtml(f.title)}">Open PDF p.${pdfPage}</button>` : ""}
      </div>
    </article>
  `;
}

async function renderFindingsView() {
  const [fRes, rRes] = await Promise.all([
    api.getFindings({ state: store.stateCode, fy: store.fy }),
    api.getRecommendations({ state: store.stateCode, fy: store.fy }),
  ]);

  viewContainer.innerHTML = `
    <div class="card" style="margin-bottom:18px; display:flex; flex-wrap:wrap; justify-content:space-between; gap:12px; align-items:center">
      <div>
        <h1 style="margin:0; font-size:1.3rem">CAG Audit Findings &amp; Recommendations</h1>
        <p class="muted-note" style="margin:2px 0 0">${fRes.count} Audit Findings &amp; ${rRes.count} Recommendations extracted from selected SFAR report(s).</p>
      </div>
      <div style="display:flex; gap:8px; align-items:center; flex-wrap:wrap">
        <search><input id="findings-local-filter" type="search" placeholder="Filter findings text…" style="padding:7px 12px; border:1px solid var(--border-strong); border-radius:8px; background:var(--surface-alt); color:var(--ink)" /></search>
        <label style="display:inline-flex; align-items:center; gap:6px; font-size:0.84rem; cursor:pointer">
          <input type="checkbox" id="good-practice-toggle" /> Good Practices Only
        </label>
      </div>
    </div>

    <div class="section-header">
      <h2 class="section-title">Formal Audit Recommendations (${rRes.count})</h2>
    </div>
    <div class="findings-grid" style="margin-bottom:24px">
      ${rRes.items.map(renderRecCardHtml).join("")}
    </div>

    <div class="section-header">
      <h2 class="section-title">Audit Findings &amp; Observations (<span id="findings-visible-count">${fRes.count}</span>)</h2>
    </div>
    <div id="findings-cards-grid" class="findings-grid">
      ${fRes.items.map(renderFindingCardHtml).join("")}
    </div>
  `;

  const localInput = document.getElementById("findings-local-filter");
  const gpCheck = document.getElementById("good-practice-toggle");
  const grid = document.getElementById("findings-cards-grid");
  const cntEl = document.getElementById("findings-visible-count");

  const applyFilter = async () => {
    const filtered = await api.getFindings({
      state: store.stateCode,
      fy: store.fy,
      q: localInput.value.trim(),
      goodPracticeOnly: gpCheck.checked,
    });
    cntEl.textContent = String(filtered.count);
    grid.innerHTML = filtered.items.map(renderFindingCardHtml).join("") || `<p class="muted-note">No findings matched.</p>`;
    wireCommonInteractiveTriggers(grid);
  };

  localInput.addEventListener("input", applyFilter);
  gpCheck.addEventListener("change", applyFilter);
  wireCommonInteractiveTriggers(viewContainer);
}

async function renderExplorerView() {
  const exp = await api.getExplorer(store.stateCode, store.fy);

  viewContainer.innerHTML = `
    <div class="card" style="margin-bottom:18px">
      <div class="finding-meta">
        <span class="badge badge-pillar">${exp.reports.length} Report(s)</span>
        <span class="badge badge-verified">${exp.tables.length} Extracted Tables</span>
        <span class="badge badge-pillar">${exp.pdf_charts.length} PDF Figures &amp; Charts</span>
        <span class="badge badge-pillar">${exp.math_rules.length} Accounting Rules</span>
      </div>
      <h1 style="margin:8px 0 4px; font-size:1.35rem">Complete SFAR Data &amp; PDF Provenance Repository</h1>
      <p class="muted-note" style="margin:0">Every table, chart crop, chapter outline, and cross-chapter schema mapping extracted from the ingested PDFs.</p>
    </div>

    <div class="section-header">
      <div>
        <h2 class="section-title">Extraction Quality &amp; Verification Scorecard</h2>
      </div>
    </div>
    <div class="kpi-grid" style="margin-bottom:20px">
      ${exp.reports.map((rep) => `
        <article class="card">
          <div class="finding-meta">
            <span class="badge badge-pillar">${escapeHtml(rep.state_code)} • FY ${escapeHtml(rep.financial_year)}</span>
            <span class="badge badge-verified">${rep.validation_summary?.consensus_rate_pct ?? 0}% Consensus</span>
          </div>
          <h3 style="margin:8px 0 4px; font-size:1.05rem">${escapeHtml(rep.state_name)} (${escapeHtml(rep.report_number || rep.report_id)})</h3>
          <div class="mono-id">
            Verified Tables: ${rep.validation_summary?.verified_tables ?? 0} / ${rep.validation_summary?.total_tables ?? 0}
            • Math Pass: ${rep.validation_summary?.math_pass_rate_pct ?? 0}%
            • Mapped Indicators: ${rep.mapped_indicators_count}
          </div>
          <div style="margin-top:10px; display:flex; gap:8px; flex-wrap:wrap">
            <button type="button" class="btn btn-primary" data-open-pdf="${escapeHtml(rep.report_id)}|1" data-title="${escapeHtml(rep.state_name)} SFAR">Browse PDF</button>
            <a class="btn btn-secondary" href="/api/reports/${encodeURIComponent(rep.report_id)}/pdf" target="_blank" rel="noopener">Open Full PDF ↗</a>
          </div>
        </article>
      `).join("")}
    </div>

    <div class="section-header">
      <div>
        <h2 class="section-title">All Extracted SFAR Tables (${exp.tables.length})</h2>
        <p class="section-subtitle">Search any table across all chapters &amp; appendices, inspect its parsed cells, or jump directly to the highlighted PDF page.</p>
      </div>
      <search>
        <input id="explorer-table-filter" type="search" placeholder="Filter by table ID, caption, or chapter…" style="padding:7px 12px; min-width:260px; border:1px solid var(--border-strong); border-radius:8px; background:var(--surface-alt); color:var(--ink)" />
      </search>
    </div>
    <div id="explorer-tables-wrap" class="card" style="margin-bottom:24px"></div>

    <div class="section-header">
      <div>
        <h2 class="section-title">All Extracted PDF Figures &amp; Charts (${exp.pdf_charts.length})</h2>
        <p class="section-subtitle">Showing first 24 figures cropped directly from report PDFs (filter by Pillar tabs to narrow down).</p>
      </div>
    </div>
    ${renderPdfGalleryHtml(exp.pdf_charts, 24)}

    ${exp.crosswalk?.length ? `
      <div class="section-header">
        <h2 class="section-title">3-Chapter (Modern) ↔ 5-Chapter (Legacy) Structural Crosswalk</h2>
      </div>
      <div class="card">
        ${buildSortableTableHtml({
          id: "explorer-crosswalk-table",
          caption: "3-Chapter vs 5-Chapter SFAR crosswalk",
          columns: [
            { label: "Topic / Pillar", sortable: true },
            { label: "3-Chapter Layout", sortable: true },
            { label: "5-Chapter Legacy", sortable: true },
          ],
          rowsHtml: exp.crosswalk.map((cw) => `
            <tr>
              <td><strong>${escapeHtml(cw.topic || cw.pillar || cw[Object.keys(cw)[0]])}</strong></td>
              <td>${escapeHtml(cw.modern_3ch_section || cw[Object.keys(cw)[1]] || "—")}</td>
              <td>${escapeHtml(cw.legacy_5ch_section || cw[Object.keys(cw)[2]] || "—")}</td>
            </tr>
          `).join(""),
        })}
      </div>
    ` : ""}
  `;

  const wrap = document.getElementById("explorer-tables-wrap");
  const filterInput = document.getElementById("explorer-table-filter");

  const renderTbls = (q = "") => {
    const low = q.trim().toLowerCase();
    const list = low
      ? exp.tables.filter((t) =>
          `${t.state_name} ${t.table_id_printed || ""} ${t.caption} ${t.pillar} ch.${t.chapter_no || ""}`.toLowerCase().includes(low)
        )
      : exp.tables;

    wrap.innerHTML = buildSortableTableHtml({
      id: "explorer-all-tables-grid",
      caption: "All extracted SFAR tables",
      columns: [
        { label: "State", sortable: true },
        { label: "Pillar", sortable: true },
        { label: "Ch.", sortable: true },
        { label: "Table ID", sortable: true },
        { label: "Caption", sortable: true },
        { label: "PDF Page", sortable: true },
        { label: "Status", sortable: true },
        { label: "Rows", sortable: true, numeric: true },
        { label: "Open", sortable: false },
      ],
      rowsHtml: list.map((t) => `
        <tr>
          <td><strong>${escapeHtml(t.state_code)}</strong></td>
          <td><span class="badge badge-pillar">${escapeHtml(t.pillar)}</span></td>
          <td>${escapeHtml(t.chapter_no || "App")}</td>
          <td class="mono-id">${escapeHtml(t.table_id_printed || "—")}</td>
          <td>${escapeHtml(t.caption)}</td>
          <td class="mono-id">p.${(t.pdf_pages || [1])[0]}</td>
          <td><span class="badge ${t.validation_status === "verified" ? "badge-verified" : "badge-quarantined"}">${escapeHtml(t.validation_status)}</span></td>
          <td class="num-cell" data-sort-num="${t.row_count}">${t.row_count}</td>
          <td style="white-space:nowrap">
            <button type="button" class="link-btn" data-open-table="${escapeHtml(t.table_uid)}">Ledger</button>
            •
            <button type="button" class="link-btn" data-open-pdf="${escapeHtml(t.report_id)}|${t.pdf_pages?.[0] || 1}" data-bbox='${escapeHtml(JSON.stringify(t.bbox || null))}' data-title="${escapeHtml(t.caption)}">PDF</button>
          </td>
        </tr>
      `).join(""),
    });

    const tbl = wrap.querySelector("#explorer-all-tables-grid");
    if (tbl) attachTableSort(tbl);
    wireCommonInteractiveTriggers(wrap);
  };

  renderTbls("");
  filterInput.addEventListener("input", () => renderTbls(filterInput.value));
  const cwTbl = viewContainer.querySelector("#explorer-crosswalk-table");
  if (cwTbl) attachTableSort(cwTbl);
  wireCommonInteractiveTriggers(viewContainer);
}

function wireCommonInteractiveTriggers(rootEl) {
  rootEl.querySelectorAll("[data-open-ind]").forEach((btn) => {
    btn.addEventListener("click", () => dialogs.openIndicatorDrawer(btn.dataset.openInd));
  });
  rootEl.querySelectorAll("[data-open-table]").forEach((btn) => {
    btn.addEventListener("click", () => dialogs.openTableInspector(btn.dataset.openTable));
  });
  rootEl.querySelectorAll("[data-open-pdf]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const [reportId, pdfPage] = btn.dataset.openPdf.split("|");
      if (!reportId) return;
      const bbox = btn.dataset.bbox ? JSON.parse(btn.dataset.bbox) : null;
      dialogs.openPdfModal({ reportId, pdfPage: Number(pdfPage), title: btn.dataset.title || "SFAR Source Page", bbox });
    });
  });
  rootEl.querySelectorAll("[data-select-state]").forEach((btn) => {
    btn.addEventListener("click", () => {
      store.stateCode = btn.dataset.selectState;
      stateFilterEl.value = store.stateCode;
      renderCurrentView();
    });
  });
  rootEl.querySelectorAll("[data-reset-all]").forEach((btn) => {
    btn.addEventListener("click", () => {
      store.stateCode = "ALL";
      stateFilterEl.value = "ALL";
      renderCurrentView();
    });
  });
  rootEl.querySelectorAll("[data-jump-pillar]").forEach((btn) => {
    btn.addEventListener("click", () => navigateToView(btn.dataset.jumpPillar));
  });
}

async function renderCurrentView() {
  statusBanner.hidden = true;
  viewContainer.innerHTML = `<div class="loading-state"><div class="spinner"></div><p>Loading ${escapeHtml(store.activeView)}…</p></div>`;
  try {
    if (store.activeView === "OVERVIEW") {
      await renderOverviewView();
    } else if (store.activeView === "FINDINGS") {
      await renderFindingsView();
    } else if (store.activeView === "EXPLORER") {
      await renderExplorerView();
    } else {
      await renderPillarView(store.activeView);
    }
  } catch (err) {
    statusBannerText.textContent = `Could not load view: ${err.message}`;
    statusBanner.hidden = false;
    viewContainer.innerHTML = "";
  }
}

async function bootstrap() {
  initThemeToggle();

  stateFilterEl.addEventListener("change", () => {
    store.stateCode = stateFilterEl.value;
    renderCurrentView();
  });
  fyFilterEl.addEventListener("change", () => {
    store.fy = fyFilterEl.value;
    renderCurrentView();
  });

  document.getElementById("open-search-btn").addEventListener("click", dialogs.openSearchModal);
  document.getElementById("open-glossary-btn").addEventListener("click", dialogs.openGlossaryModal);
  document.getElementById("reload-data-btn").addEventListener("click", async () => {
    const res = await api.reload();
    store.meta = res.meta;
    store.geojson = await api.getGeoJson();
    populateDynamicFilters(store.meta);
    await renderCurrentView();
  });

  document.addEventListener("keydown", (ev) => {
    if ((ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === "k") {
      ev.preventDefault();
      dialogs.openSearchModal();
    }
  });

  try {
    const [meta, geojson] = await Promise.all([api.getMeta(), api.getGeoJson()]);
    store.meta = meta;
    store.geojson = geojson;
    populateDynamicFilters(meta);
    await renderCurrentView();
  } catch (err) {
    statusBannerText.textContent = `Failed to initialize SFAR Observatory: ${err.message}`;
    statusBanner.hidden = false;
  }
}

bootstrap();
