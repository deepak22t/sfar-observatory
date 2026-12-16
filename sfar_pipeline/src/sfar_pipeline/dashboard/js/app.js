/** Main SFAR Dashboard Coordinator — strictly data-driven, zero state/year/catalogue hardcoding. */

import { api, escapeHtml, formatFiscalValue, formatSignedPct, unitLabel } from "./api.js";
import { renderCompositionCard, renderGroupedBarChart, renderHorizontalBarChart, renderMultiLineChart, renderSparklineSVG } from "./charts.js";
import { createDialogControllers } from "./dialogs.js";
import { renderIndiaMap } from "./indiaMap.js";
import { attachTableSort, buildSortableTableHtml } from "./tableComponent.js";

const store = {
  meta: null,
  geojson: null,
  stateCode: "ALL",
  fy: "ALL",
  activeView: "OVERVIEW", // OVERVIEW | RECEIPTS | EXPENDITURE | DEFICIT_DEBT | BUDGET_CONTROL | ACCOUNT_QUALITY | FINDINGS
  mapMetricId: "gsdp",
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

  const sectionLabels = {
    OVERVIEW: "Overview & Macro Economy",
    RECEIPTS: "Receipts",
    EXPENDITURE: "Expenditure",
    DEFICIT_DEBT: "Deficit & Debt",
    BUDGET_CONTROL: "Budget Management",
    ACCOUNT_QUALITY: "Quality of Accounts",
  };
  const tabs = [
    ...meta.pillars.map((p) => ({ id: p.id, label: sectionLabels[p.id] || p.short_label })),
    { id: "FINDINGS", label: "Conclusions & Recs" },
  ];

  tablistEl.innerHTML = tabs.map((t) => `
    <button type="button" role="tab" class="pillar-tab" data-view-tab="${escapeHtml(t.id)}"
            aria-selected="${store.activeView === t.id ? "true" : "false"}">
      <span>${escapeHtml(t.label)}</span>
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
      if (ev.key === "ArrowDown" || ev.key === "ArrowRight") targetIdx = (idx + 1) % tabBtns.length;
      else if (ev.key === "ArrowUp" || ev.key === "ArrowLeft") targetIdx = (idx - 1 + tabBtns.length) % tabBtns.length;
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
    footerStatsEl.textContent = `${cs.reports_ingested} State Finances Audit Reports • ${cs.indicators_count} standardized fiscal indicators • Direct CAG PDF citations`;
  }
}

const SECTION_CONTEXT = {
  OVERVIEW: {
    question: "Macroeconomic GSDP standing in India's economy, headline fiscal aggregates, and audit conclusions.",
    prev: null,
    next: "RECEIPTS",
  },
  RECEIPTS: {
    question: "Revenue Receipts (Own-Tax, Non-Tax, Union Tax Share, GoI Grants) and Capital Receipts.",
    prev: "OVERVIEW",
    next: "EXPENDITURE",
  },
  EXPENDITURE: {
    question: "Revenue vs Capital Expenditure, Committed Expenditure (Salaries, Pensions, Interest), and Sectoral Outlays.",
    prev: "RECEIPTS",
    next: "DEFICIT_DEBT",
  },
  DEFICIT_DEBT: {
    question: "Revenue Deficit, Fiscal Deficit (% of GSDP), Primary Deficit, Outstanding Liabilities, and Guarantees.",
    prev: "EXPENDITURE",
    next: "BUDGET_CONTROL",
  },
  BUDGET_CONTROL: {
    question: "Budget Estimates vs Actuals discipline: Savings, Excess Expenditure, Surrenders, and Re-appropriations.",
    prev: "DEFICIT_DEBT",
    next: "ACCOUNT_QUALITY",
  },
  ACCOUNT_QUALITY: {
    question: "Transparency & Accounting Controls: Pending UCs, AC/DC Bills, PD Accounts, and Minor Head 800.",
    prev: "BUDGET_CONTROL",
    next: "FINDINGS",
  },
};

function renderTreeNodeHtml(node, depth = 0) {
  const hasChildren = Array.isArray(node.children) && node.children.length > 0;
  const valStr = formatFiscalValue(node.latest_actual, node.unit);
  const yoyBadge = node.yoy_pct !== null && node.yoy_pct !== undefined
    ? `<span class="badge ${node.yoy_pct >= 0 ? "badge-verified" : "badge-alert"}">YoY ${formatSignedPct(node.yoy_pct)}</span>`
    : "";
  const gsdpBadge = node.pct_of_gsdp !== null && node.pct_of_gsdp !== undefined
    ? `<span class="badge badge-pillar">${node.pct_of_gsdp}% GSDP</span>`
    : "";
  const shareBar = node.share_of_parent_pct !== null && node.share_of_parent_pct !== undefined
    ? `
      <div style="min-width:92px">
        <div class="mono-id">${node.share_of_parent_pct}% of parent</div>
        <div class="comp-bar-track"><div class="comp-bar-fill" style="width:${Math.min(100, node.share_of_parent_pct)}%; background:var(--accent)"></div></div>
      </div>
    `
    : `<div class="kpi-meta-pills">${gsdpBadge}${yoyBadge}</div>`;

  const rowInner = `
    <div style="min-width:0">
      <div style="display:flex; align-items:center; gap:6px">
        ${hasChildren ? `<span class="tree-toggle-caret" aria-hidden="true">▸</span>` : `<span style="inline-size:14px; display:inline-block; color:var(--ink-muted)">•</span>`}
        <strong style="font-size:${depth === 0 ? "0.86rem" : "0.81rem"}">${escapeHtml(node.canonical_name)}</strong>
      </div>
      <div class="muted-note" style="padding-inline-start:20px; font-size:0.72rem">${escapeHtml(node.plain_english_summary || "")}</div>
    </div>
    <div class="num" style="font-weight:800; font-size:${depth === 0 ? "0.96rem" : "0.86rem"}; white-space:nowrap">${valStr}</div>
    <div>${shareBar}</div>
    <div style="display:flex; align-items:center; gap:8px; white-space:nowrap">
      <button type="button" class="chip-btn" data-open-ind="${escapeHtml(node.indicator_id)}">Analysis →</button>
      ${node.report_id ? `<button type="button" class="link-btn" style="font-size:0.71rem" data-open-pdf="${escapeHtml(node.report_id)}|${node.pdf_page}" data-bbox='${escapeHtml(JSON.stringify(node.bbox || null))}' data-title="${escapeHtml(node.canonical_name)}">${escapeHtml(node.source_ref || `p.${node.pdf_page}`)}</button>` : ""}
    </div>
  `;

  if (!hasChildren) {
    return `<div class="tree-row ${depth === 0 ? "is-root" : ""}">${rowInner}</div>`;
  }

  return `
    <div class="tree-node">
      <details ${depth === 0 ? "open" : ""}>
        <summary class="tree-row ${depth === 0 ? "is-root" : ""}">${rowInner}</summary>
        <div class="tree-children">
          ${node.children.map((ch) => renderTreeNodeHtml(ch, depth + 1)).join("")}
        </div>
      </details>
    </div>
  `;
}

function renderHierarchyTreeHtml(roots, emptyMsg = "No hierarchical indicators extracted for this slice.") {
  if (!roots || !roots.length) {
    return `<p class="muted-note">${escapeHtml(emptyMsg)}</p>`;
  }
  return `<div class="fiscal-tree">${roots.map((n) => renderTreeNodeHtml(n, 0)).join("")}</div>`;
}

const PILLAR_DISPLAY_NAMES = {
  OVERVIEW: "Overview",
  RECEIPTS: "Receipts",
  EXPENDITURE: "Expenditure",
  DEFICIT_DEBT: "Deficit & Debt",
  BUDGET_CONTROL: "Budget Management",
  ACCOUNT_QUALITY: "Quality of Accounts",
};

function formatPillarName(pillar) {
  return PILLAR_DISPLAY_NAMES[pillar] || pillar || "Overview";
}

function formatIndicatorName(iid) {
  if (!iid) return "";
  if (iid.startsWith("PILLAR:")) {
    return iid.slice("PILLAR:".length).replaceAll("_", " ");
  }
  return store.meta?.indicator_names?.[iid] || iid.replace("SFAR.", "");
}

function renderCardFootLinksHtml({ linkedIndicators = [], tableLinks = [], reportId, pdfPage, bbox, pdfTitle }) {
  const indLinks = (linkedIndicators || [])
    .filter((iid) => !iid.startsWith("PILLAR:"))
    .slice(0, 2)
    .map((iid) => `<button type="button" class="link-btn" style="font-size:0.72rem" data-open-ind="${escapeHtml(iid)}">${escapeHtml(formatIndicatorName(iid))}</button>`);
  const tblLinks = (tableLinks || [])
    .slice(0, 2)
    .map((tl) => `<button type="button" class="link-btn" style="font-size:0.72rem" data-open-table="${escapeHtml(tl.table_uid)}">${escapeHtml(tl.label)}</button>`);
  const leftItems = [...indLinks, ...tblLinks].join(`<span class="muted-note"> • </span>`);
  const rightPdf = reportId
    ? `<button type="button" class="link-btn" style="font-size:0.72rem; color:var(--accent-hover)" data-open-pdf="${escapeHtml(reportId)}|${pdfPage}" data-bbox='${escapeHtml(JSON.stringify(bbox || null))}' data-title="${escapeHtml(pdfTitle || "SFAR Source")}">p.${pdfPage} ↗</button>`
    : "";
  if (!leftItems && !rightPdf) return "";
  return `
    <div class="kpi-footer" style="margin-top:auto">
      <div style="display:flex; flex-wrap:wrap; align-items:center; gap:5px">${leftItems || `<span class="muted-note">CAG SFAR</span>`}</div>
      ${rightPdf}
    </div>
  `;
}

function renderConclusionCardHtml(c) {
  const pdfPage = c.provenance?.pdf_page || 1;
  return `
    <article class="card finding-card">
      <div class="finding-meta">
        <span class="badge badge-verified">${escapeHtml(c.state_name)} • Para ${escapeHtml(c.section_no || c.chapter_no)}</span>
        <span class="badge badge-pillar">${escapeHtml(formatPillarName(c.pillar))}</span>
      </div>
      <ul style="margin:2px 0; padding-inline-start:18px; font-size:0.83rem; line-height:1.42; color:var(--ink)">
        ${(c.summary_points || []).map((pt) => `<li style="margin-bottom:4px">${escapeHtml(pt)}</li>`).join("")}
      </ul>
      ${renderCardFootLinksHtml({
        linkedIndicators: c.linked_indicators,
        reportId: c.report_id,
        pdfPage,
        bbox: c.provenance?.bbox,
        pdfTitle: `Para ${c.section_no || c.chapter_no} Conclusion`,
      })}
    </article>
  `;
}

function formatStatusLabel(status) {
  if (status === "verified" || status === "human_verified") return "Verified";
  if (status === "needs_review" || status === "machine_verified") return "Machine Checked";
  if (status === "mixed") return "Mixed";
  return "Quarantined";
}

function isPassedStatus(status) {
  return status === "verified" || status === "human_verified" || status === "needs_review" || status === "machine_verified";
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
        <span class="badge ${isPassedStatus(card.validation_status) ? "badge-verified" : "badge-mixed"}">
          ${escapeHtml(formatStatusLabel(card.validation_status))}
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

      <div class="kpi-footer">
        <button type="button" class="link-btn" data-open-ind="${escapeHtml(card.indicator_id)}">Evidence &amp; Formula →</button>
        ${prov && prov.report_id ? `<button type="button" class="link-btn" data-open-pdf="${escapeHtml(prov.report_id)}|${prov.pdf_page}" data-bbox='${escapeHtml(JSON.stringify(prov.bbox || null))}' data-title="${escapeHtml(card.canonical_name)}">${escapeHtml(srcLabel)}</button>` : ""}
      </div>
    </article>
  `;
}

function renderExecutivePanelHtml(overview) {
  if (overview.mode === "single_state" && overview.selected_state) {
    const st = overview.selected_state;
    const ep = overview.economy_profile || {};
    const gsdpVal = ep.gsdp?.latest_actual;
    const gsdpGrowth = ep.gsdp_growth?.latest_actual;
    const indiaGdpGrowth = ep.india_gdp_growth?.latest_actual;
    const sharePct = ep.share_in_india_gdp_pct?.latest_actual;
    const statePci = ep.state_pci?.latest_actual;
    const indiaPci = ep.india_pci?.latest_actual;
    const demos = ep.demographics || [];

    return `
      <div class="card" style="display:flex; flex-direction:column; justify-content:space-between; gap:12px">
        <div>
          <div class="finding-meta">
            <span class="badge badge-verified">Macro Economy &amp; State Profile</span>
            <span class="badge badge-pillar">${escapeHtml(st.state_code)} • FY ${escapeHtml(st.financial_year)}</span>
            <span class="badge badge-pillar">${escapeHtml(st.report_number || "CAG SFAR")}</span>
          </div>
          <h2 style="margin:6px 0 3px; font-size:1.08rem">${escapeHtml(st.state_name)} — Economic Standing &amp; Fiscal Context</h2>
          <p class="muted-note" style="margin:0">
            ${sharePct !== null && sharePct !== undefined
              ? `${escapeHtml(st.state_name)} contributes <strong>${sharePct}%</strong> of India's national GDP${statePci && indiaPci ? `, with per-capita income <strong>${ep.pci_multiple}×</strong> the All-India average.` : "."}`
              : `GSDP and macro baseline from CAG SFAR (${escapeHtml(st.financial_year)}). Use the left sections to inspect Receipts, Expenditure, Deficit & Debt, and Audit Conclusions.`}
          </p>
        </div>

        <div class="econ-metrics-grid">
          <div class="econ-tile">
            <div class="econ-tile-label">State GSDP (Current Prices)</div>
            <div class="econ-tile-val">${formatFiscalValue(gsdpVal, "INR_crore")}</div>
            <div class="econ-tile-sub">${gsdpGrowth !== null && gsdpGrowth !== undefined ? `Growth: ${formatSignedPct(gsdpGrowth)} YoY` : "GSDP"}</div>
          </div>

          <div class="econ-tile">
            <div class="econ-tile-label">Share in India's GDP</div>
            <div class="econ-tile-val" style="color:var(--accent-hover)">${sharePct !== null && sharePct !== undefined ? `${sharePct}%` : "—"}</div>
            <div class="econ-tile-sub">${ep.india_gdp?.latest_actual ? `India GDP: ${formatFiscalValue(ep.india_gdp.latest_actual, "INR_crore")}` : "National GDP share"}</div>
          </div>

          <div class="econ-tile">
            <div class="econ-tile-label">Per Capita Income</div>
            <div class="econ-tile-val">${formatFiscalValue(statePci, "INR")}</div>
            <div class="econ-tile-sub">${indiaPci ? `India Avg: ${formatFiscalValue(indiaPci, "INR")} (${ep.pci_multiple}×)` : "Annual per person"}</div>
          </div>

          <div class="econ-tile">
            <div class="econ-tile-label">GSDP vs India Growth</div>
            <div class="econ-tile-val">${gsdpGrowth !== null && gsdpGrowth !== undefined ? formatSignedPct(gsdpGrowth) : "—"}</div>
            <div class="econ-tile-sub">${indiaGdpGrowth !== null && indiaGdpGrowth !== undefined ? `India GDP Growth: ${formatSignedPct(indiaGdpGrowth)}` : "Nominal GSDP growth"}</div>
          </div>
        </div>

        ${demos.length ? `
          <div>
            <div class="econ-tile-label" style="margin-bottom:5px">Socio-Demographic Profile vs All-India Average</div>
            <div class="demo-grid">
              ${demos.slice(0, 6).map((d) => `
                <div class="demo-item">
                  <div style="font-weight:650; color:var(--ink)">${escapeHtml(d.label)}</div>
                  <div class="num" style="margin-top:2px">
                    <strong style="color:var(--accent-hover)">${d.state_value}${escapeHtml(d.unit_hint)}</strong>
                    ${d.india_value !== null && d.india_value !== undefined ? `<span class="muted-note"> vs India ${d.india_value}${escapeHtml(d.unit_hint)}</span>` : ""}
                  </div>
                </div>
              `).join("")}
            </div>
          </div>
        ` : ""}

        <div style="display:flex; flex-wrap:wrap; gap:8px; padding-top:8px; border-top:1px solid var(--border)">
          <button type="button" class="btn btn-primary" data-jump-pillar="RECEIPTS">Explore Receipts →</button>
          <button type="button" class="btn btn-secondary" data-jump-pillar="FINDINGS">Audit Conclusions &amp; Recommendations</button>
          <a class="btn btn-ghost" href="/api/reports/${encodeURIComponent(st.report_id)}/pdf" target="_blank" rel="noopener">Full CAG Report PDF ↗</a>
          <button type="button" class="btn btn-ghost" data-reset-all>← All States</button>
        </div>
      </div>
    `;
  }

  const states = overview.map_states || [];
  return `
    <div class="card" style="display:flex; flex-direction:column; gap:12px">
      <div>
        <div class="finding-meta">
          <span class="badge badge-verified">Macro Economy &amp; Fiscal Snapshot</span>
          <span class="badge badge-pillar">${states.length} States Available</span>
        </div>
        <h2 style="margin:6px 0 2px; font-size:1.05rem">State Economies &amp; Fiscal Standing Across India</h2>
        <p class="muted-note" style="margin:0">
          Select any state from the map or table below to inspect its macro economy, receipts, expenditure, debt, and CAG audit conclusions.
        </p>
      </div>

      ${buildSortableTableHtml({
        id: "overview-states-matrix",
        caption: "State economies and fiscal summary",
        columns: [
          { label: "State", sortable: true },
          { label: "FY", sortable: true },
          { label: "GSDP (₹ Cr)", sortable: true, numeric: true },
          { label: "India GDP %", sortable: true, numeric: true },
          { label: "Rev. Receipts", sortable: true, numeric: true },
          { label: "Fiscal Deficit %", sortable: true, numeric: true },
          { label: "Recs & Findings", sortable: true, numeric: true },
        ],
        rowsHtml: states.map((s) => `
          <tr>
            <td>
              <button type="button" class="link-btn" data-select-state="${escapeHtml(s.state_code)}">
                <strong>${escapeHtml(s.state_name)}</strong> (${escapeHtml(s.state_code)}) →
              </button>
              <div class="mono-id">${escapeHtml(s.report_number || "")}</div>
            </td>
            <td>${escapeHtml(s.financial_year)}</td>
            <td class="num-cell" data-sort-num="${s.metrics?.gsdp ?? ""}">${formatFiscalValue(s.metrics?.gsdp, "INR_crore")}</td>
            <td class="num-cell" data-sort-num="${s.metrics?.share_in_india_gdp_pct ?? ""}">${s.metrics?.share_in_india_gdp_pct !== null && s.metrics?.share_in_india_gdp_pct !== undefined ? `${s.metrics.share_in_india_gdp_pct}%` : "—"}</td>
            <td class="num-cell" data-sort-num="${s.metrics?.revenue_receipts ?? ""}">${formatFiscalValue(s.metrics?.revenue_receipts, "INR_crore")}</td>
            <td class="num-cell" data-sort-num="${s.metrics?.fiscal_deficit_gsdp_pct ?? ""}">${formatFiscalValue(s.metrics?.fiscal_deficit_gsdp_pct, "percent")}</td>
            <td class="num-cell" data-sort-num="${s.findings_count}">${s.recommendations_count ?? 0} Recs • ${s.findings_count}</td>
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

  const recsPreview = overview.recent_recommendations || [];
  const conclusionsPreview = overview.conclusions || [];
  const findingsPreview = overview.recent_findings || [];

  viewContainer.innerHTML = `
    <div class="hero-grid">
      <div id="india-map-panel" class="card"></div>
      <div id="executive-panel">${renderExecutivePanelHtml(overview)}</div>
    </div>

    <div class="section-header">
      <div>
        <h2 class="section-title">Statistical Visuals (${overview.selected_state ? escapeHtml(overview.selected_state.state_name) : "Cross-State"})</h2>
        <p class="section-subtitle">Hover data points for exact printed figures; click any legend or bar for historical trend, formula &amp; audit links</p>
      </div>
    </div>
    <div id="overview-charts-grid" class="charts-grid"></div>

    <div class="section-header">
      <div>
        <h2 class="section-title">Fiscal Hierarchy Breakdown (Top-to-Leaf Components)</h2>
        <p class="section-subtitle">Expand any parent head to inspect its exact sub-components and source reference</p>
      </div>
    </div>
    ${renderHierarchyTreeHtml(overview.hierarchy_tree)}

    ${conclusionsPreview.length ? `
      <div class="section-header">
        <div>
          <h2 class="section-title">Audit Conclusions</h2>
          <p class="section-subtitle">Summary conclusions from the SFAR report</p>
        </div>
        <button type="button" class="btn btn-secondary" data-jump-pillar="FINDINGS">All Conclusions &amp; Recs →</button>
      </div>
      <div class="findings-grid">
        ${conclusionsPreview.slice(0, 3).map(renderConclusionCardHtml).join("")}
      </div>
    ` : ""}

    <div class="section-header">
      <div>
        <h2 class="section-title">Recommendations &amp; Audit Observations</h2>
        <p class="section-subtitle">Key CAG recommendations and observations from the SFAR report</p>
      </div>
      <button type="button" class="btn btn-primary" data-jump-pillar="FINDINGS">All Conclusions &amp; Recs →</button>
    </div>
    <div class="findings-grid">
      ${recsPreview.slice(0, 3).map(renderRecCardHtml).join("")}
      ${findingsPreview.slice(0, 3).map(renderFindingCardHtml).join("")}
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
  if (charts.economy_growth_benchmark) {
    const slot = document.createElement("div");
    chartsGrid.appendChild(slot);
    renderMultiLineChart(slot, {
      ...charts.economy_growth_benchmark,
      caption: "Comparing State economic growth rate against India's national GDP growth.",
      onSelectIndicator: (iid) => dialogs.openIndicatorDrawer(iid),
    });
  }
  if (charts.pci_benchmark) {
    const slot = document.createElement("div");
    chartsGrid.appendChild(slot);
    renderMultiLineChart(slot, {
      ...charts.pci_benchmark,
      caption: "Per Capita Income trajectory benchmarked against the All-India average.",
      onSelectIndicator: (iid) => dialogs.openIndicatorDrawer(iid),
    });
  }
  if (charts.state_economy_comparison) {
    const slot = document.createElement("div");
    chartsGrid.appendChild(slot);
    renderHorizontalBarChart(slot, {
      ...charts.state_economy_comparison,
      caption: "Gross State Domestic Product (GSDP) scale comparison across states (₹ Crore).",
      onSelectIndicator: (iid) => dialogs.openIndicatorDrawer(iid),
    });
  }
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
  if (charts.be_vs_actual_headline) {
    const slot = document.createElement("div");
    chartsGrid.appendChild(slot);
    renderGroupedBarChart(slot, {
      ...charts.be_vs_actual_headline,
      caption: "Comparing sanctioned Budget Estimates against audited Actuals (₹ Crore).",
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
  if (charts.deficit_gsdp_comparison) {
    const slot = document.createElement("div");
    chartsGrid.appendChild(slot);
    renderGroupedBarChart(slot, {
      ...charts.deficit_gsdp_comparison,
      caption: "Comparing Fiscal Deficit, Revenue Deficit/Surplus, and Outstanding Debt as % of GSDP.",
      onSelectIndicator: (iid) => dialogs.openIndicatorDrawer(iid),
    });
  }
  if (charts.expenditure_mix_by_state) {
    const slot = document.createElement("div");
    chartsGrid.appendChild(slot);
    renderHorizontalBarChart(slot, {
      ...charts.expenditure_mix_by_state,
      caption: "Own Tax Capacity vs Committed Expenditure vs Capital Outlay across states (₹ Crore).",
      onSelectIndicator: (iid) => dialogs.openIndicatorDrawer(iid),
    });
  }
  if (charts.lifecycle_audit_summary) {
    const slot = document.createElement("div");
    chartsGrid.appendChild(slot);
    renderGroupedBarChart(slot, {
      title: charts.lifecycle_audit_summary.title,
      caption: "Distribution of CAG Audit Observations & Recommendations across each stage of public finance.",
      categories: charts.lifecycle_audit_summary.categories,
      series: charts.lifecycle_audit_summary.series,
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
  const lc = SECTION_CONTEXT[pillarId] || { question: p.description, prev: "OVERVIEW", next: "FINDINGS" };

  viewContainer.innerHTML = `
    <div class="card" style="margin-bottom:14px">
      <div style="display:flex; justify-content:space-between; align-items:flex-start; flex-wrap:wrap; gap:10px">
        <div>
          <div class="finding-meta">
            <span class="badge badge-verified">${escapeHtml(p.short_label)}</span>
            <span class="badge badge-pillar">${data.indicators.length} Indicators</span>
            <span class="badge badge-pillar">${data.recommendations.length} Recommendations</span>
            <span class="badge badge-pillar">${data.findings.length} Findings</span>
          </div>
          <h1 style="margin:6px 0 3px; font-size:1.12rem">${escapeHtml(p.label)}</h1>
          <p class="muted-note" style="margin:0">${escapeHtml(lc.question)}</p>
        </div>
        <div style="display:flex; gap:6px; flex-wrap:wrap">
          ${lc.prev ? `<button type="button" class="btn btn-secondary" data-jump-pillar="${escapeHtml(lc.prev)}">← Previous Section</button>` : ""}
          ${lc.next ? `<button type="button" class="btn btn-primary" data-jump-pillar="${escapeHtml(lc.next)}">Next Section →</button>` : ""}
        </div>
      </div>
    </div>

    <div class="section-header">
      <h2 class="section-title">Statistical Visuals (${escapeHtml(p.short_label)})</h2>
    </div>
    <div id="pillar-charts-grid" class="charts-grid" style="margin-bottom:14px"></div>

    <div class="section-header">
      <div>
        <h2 class="section-title">Component Breakdown</h2>
        <p class="section-subtitle">Click Analysis on any indicator to inspect trends, formulas, audit observations, and CAG PDF reference</p>
      </div>
    </div>
    ${renderHierarchyTreeHtml(data.hierarchy_tree, `No hierarchical indicators available for ${p.label} in current selection.`)}

    ${data.conclusions?.length ? `
      <div class="section-header">
        <div>
          <h2 class="section-title">Conclusion</h2>
          <p class="section-subtitle">CAG audit conclusion for this section</p>
        </div>
      </div>
      <div class="findings-grid">
        ${data.conclusions.map(renderConclusionCardHtml).join("")}
      </div>
    ` : ""}

    ${data.recommendations?.length ? `
      <div class="section-header">
        <div>
          <h2 class="section-title">Recommendations (${data.recommendations.length})</h2>
          <p class="section-subtitle">CAG recommendations from this section</p>
        </div>
      </div>
      <div class="findings-grid">
        ${data.recommendations.map(renderRecCardHtml).join("")}
      </div>
    ` : ""}

    <div class="section-header">
      <div>
        <h2 class="section-title">Audit Findings &amp; Government Replies (${data.findings.length})</h2>
      </div>
    </div>
    <div class="findings-grid">
      ${data.findings.map(renderFindingCardHtml).join("") || `<p class="muted-note">No findings categorized under ${escapeHtml(p.label)}.</p>`}
    </div>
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
  if (pc.component_breakdown?.items?.length) {
    const slot = document.createElement("div");
    chartWrap.appendChild(slot);
    renderCompositionCard(slot, {
      ...pc.component_breakdown,
      onSelectIndicator: (iid) => dialogs.openIndicatorDrawer(iid),
    });
  }
  if (pc.indicator_comparison?.categories?.length) {
    const slot = document.createElement("div");
    chartWrap.appendChild(slot);
    if (pc.indicator_comparison.series?.length === 1) {
      renderHorizontalBarChart(slot, {
        ...pc.indicator_comparison,
        onSelectIndicator: (iid) => dialogs.openIndicatorDrawer(iid),
      });
    } else {
      renderGroupedBarChart(slot, {
        ...pc.indicator_comparison,
        onSelectIndicator: (iid) => dialogs.openIndicatorDrawer(iid),
      });
    }
  }
  if (pc.ratio_comparison?.categories?.length) {
    const slot = document.createElement("div");
    chartWrap.appendChild(slot);
    renderHorizontalBarChart(slot, {
      ...pc.ratio_comparison,
      caption: "Key fiscal ratios & shares (%) benchmarked directly from SFAR data.",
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
  if (pc.audit_verdict_chart?.categories?.length) {
    const slot = document.createElement("div");
    chartWrap.appendChild(slot);
    renderHorizontalBarChart(slot, {
      ...pc.audit_verdict_chart,
      caption: "Where CAG raised audit observations vs noted fiscal good practices.",
    });
  }

  wireCommonInteractiveTriggers(viewContainer);
}

function renderRecCardHtml(rec) {
  const pdfPage = rec.provenance?.pdf_page || 1;
  const refTag = rec.section_no && !String(rec.section_no).endsWith(".end")
    ? `Para ${rec.section_no}`
    : `Ch. ${rec.chapter_no}`;
  return `
    <article class="card finding-card">
      <div class="finding-meta">
        <span class="badge badge-pillar">${escapeHtml(rec.state_name)} • ${escapeHtml(refTag)}</span>
        <span class="badge badge-verified">Recommendation</span>
      </div>
      <p style="margin:0; font-size:0.85rem; line-height:1.45">${escapeHtml(rec.rec_text)}</p>
      ${renderCardFootLinksHtml({
        linkedIndicators: rec.linked_indicators,
        reportId: rec.report_id,
        pdfPage,
        bbox: rec.provenance?.bbox,
        pdfTitle: `${rec.state_name} ${refTag} Recommendation`,
      })}
    </article>
  `;
}

function renderFindingCardHtml(f) {
  const pdfPage = f.provenance?.pdf_page || 1;
  return `
    <article class="card finding-card">
      <div class="finding-meta">
        <span class="badge badge-pillar">${escapeHtml(f.state_name)} • §${escapeHtml(f.section_no || f.chapter_no)}</span>
        <span class="badge badge-pillar">${escapeHtml(formatPillarName(f.pillar))}</span>
        ${f.is_good_practice ? `<span class="badge badge-good">Good Practice</span>` : ""}
      </div>
      <h3 class="finding-title">${escapeHtml(f.title)}</h3>
      <p class="finding-excerpt">${escapeHtml((f.observation_text || "").slice(0, 300))}${(f.observation_text || "").length > 300 ? "…" : ""}</p>
      ${f.govt_reply_text ? `<div class="finding-subblock"><strong>Government Reply:</strong> ${escapeHtml(f.govt_reply_text.slice(0, 210))}${f.govt_reply_text.length > 210 ? "…" : ""}</div>` : ""}
      ${renderCardFootLinksHtml({
        linkedIndicators: f.linked_indicators,
        tableLinks: f.referenced_table_links,
        reportId: f.report_id,
        pdfPage,
        bbox: f.provenance?.bbox,
        pdfTitle: f.title,
      })}
    </article>
  `;
}

async function renderFindingsView() {
  const [fRes, rRes] = await Promise.all([
    api.getFindings({ state: store.stateCode, fy: store.fy }),
    api.getRecommendations({ state: store.stateCode, fy: store.fy }),
  ]);
  const conclusions = rRes.conclusions || [];

  viewContainer.innerHTML = `
    <div class="card" style="margin-bottom:18px; display:flex; flex-wrap:wrap; justify-content:space-between; gap:12px; align-items:center">
      <div>
        <span class="badge badge-verified">Audit Report Takeaways</span>
        <h1 style="margin:4px 0 0; font-size:1.15rem">Conclusions, Recommendations &amp; Audit Observations</h1>
        <p class="muted-note" style="margin:2px 0 0">${conclusions.length} Conclusions • ${rRes.count} Recommendations • ${fRes.count} Audit Observations.</p>
      </div>
      <div style="display:flex; gap:8px; align-items:center; flex-wrap:wrap">
        <search><input id="findings-local-filter" type="search" placeholder="Filter findings text…" style="padding:7px 12px; border:1px solid var(--border-strong); border-radius:8px; background:var(--surface-alt); color:var(--ink)" /></search>
        <label style="display:inline-flex; align-items:center; gap:6px; font-size:0.84rem; cursor:pointer">
          <input type="checkbox" id="good-practice-toggle" /> Good Practices Only
        </label>
      </div>
    </div>

    <div id="findings-charts-grid" class="charts-grid" style="margin-bottom:14px"></div>

    ${conclusions.length ? `
      <div class="section-header">
        <div>
          <h2 class="section-title">Conclusions (${conclusions.length})</h2>
          <p class="section-subtitle">Summary conclusions printed in the SFAR report</p>
        </div>
      </div>
      <div class="findings-grid" style="margin-bottom:20px">
        ${conclusions.map(renderConclusionCardHtml).join("")}
      </div>
    ` : ""}

    <div class="section-header">
      <div>
        <h2 class="section-title">Recommendations (${rRes.count})</h2>
        <p class="section-subtitle">Actionable recommendations addressed to the State Government</p>
      </div>
    </div>
    <div class="findings-grid" style="margin-bottom:24px">
      ${rRes.items.map(renderRecCardHtml).join("")}
    </div>

    <div class="section-header">
      <h2 class="section-title">Audit Observations (<span id="findings-visible-count">${fRes.count}</span>)</h2>
    </div>
    <div id="findings-cards-grid" class="findings-grid">
      ${fRes.items.map(renderFindingCardHtml).join("")}
    </div>
  `;

  const localInput = document.getElementById("findings-local-filter");
  const gpCheck = document.getElementById("good-practice-toggle");
  const grid = document.getElementById("findings-cards-grid");
  const cntEl = document.getElementById("findings-visible-count");
  const fCharts = document.getElementById("findings-charts-grid");

  if (fRes.items.length || rRes.items.length) {
    const pillars = [...new Set(fRes.items.map((f) => f.pillar || "OVERVIEW"))];
    const slot1 = document.createElement("div");
    fCharts.appendChild(slot1);
    renderHorizontalBarChart(slot1, {
      title: "Audit Observations by Section",
      caption: "Distribution of CAG SFAR audit observations and good practices.",
      categories: pillars.map(formatPillarName),
      series: [
        { indicator_id: "", label: "Total Findings", values: pillars.map((p) => fRes.items.filter((f) => (f.pillar || "OVERVIEW") === p).length) },
        { indicator_id: "", label: "Good Practices", values: pillars.map((p) => fRes.items.filter((f) => (f.pillar || "OVERVIEW") === p && f.is_good_practice).length) },
      ],
      unit: "count",
    });

    const states = [...new Set([...fRes.items.map((f) => f.state_name), ...rRes.items.map((r) => r.state_name)])];
    const slot2 = document.createElement("div");
    fCharts.appendChild(slot2);
    renderGroupedBarChart(slot2, {
      title: "Findings & Recommendations by State",
      caption: "Count of audit paragraphs vs formal CAG recommendations extracted.",
      categories: states,
      series: [
        { indicator_id: "", label: "Findings", values: states.map((s) => fRes.items.filter((f) => f.state_name === s).length) },
        { indicator_id: "", label: "Recommendations", values: states.map((s) => rRes.items.filter((r) => r.state_name === s).length) },
      ],
      unit: "count",
    });
  }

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
