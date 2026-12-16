/** Native <dialog> drawers and modals for Provenance Evidence, Table Ledger, PDF BBox, Search, and Glossary. */

import { api, buildPdfCropUrl, escapeHtml, formatFiscalValue, formatSignedPct, unitLabel } from "./api.js";
import { renderMultiLineChart } from "./charts.js";
import { attachTableSort, buildSortableTableHtml, exportRowsToCsv } from "./tableComponent.js";

export function createDialogControllers(getStateFilter, onNavigatePillar) {
  const indDialog = document.getElementById("indicator-dialog");
  const tblDialog = document.getElementById("table-dialog");
  const pdfDialog = document.getElementById("pdf-dialog");
  const searchDialog = document.getElementById("search-dialog");
  const glossaryDialog = document.getElementById("glossary-dialog");

  let activePdfState = { reportId: null, pdfPage: 1, totalPages: 1, bbox: null, title: "", blobUrl: null };
  let activeTablePayload = null;

  document.querySelectorAll("[data-close-dialog]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const dlg = document.getElementById(btn.dataset.closeDialog);
      if (dlg?.open) dlg.close();
    });
  });

  function navigateOrOpenIndicator(indicatorId) {
    if (!indicatorId) return;
    if (indicatorId.startsWith("PILLAR:")) {
      const targetPillar = indicatorId.slice("PILLAR:".length);
      if (indDialog.open) indDialog.close();
      onNavigatePillar?.(targetPillar);
      return;
    }
    openIndicatorDrawer(indicatorId);
  }

  async function renderPdfPageStage() {
    const body = document.getElementById("pdf-dialog-body");
    const counter = document.getElementById("pdf-page-counter");
    const rawLink = document.getElementById("pdf-raw-link");
    const prevBtn = document.getElementById("pdf-prev-btn");
    const nextBtn = document.getElementById("pdf-next-btn");

    const { reportId, pdfPage, bbox } = activePdfState;
    if (!reportId) {
      counter.textContent = "Unavailable";
      prevBtn.disabled = true;
      nextBtn.disabled = true;
      rawLink.removeAttribute("href");
      body.innerHTML = `<p class="muted-note">Source report identifier is unavailable for this citation.</p>`;
      return;
    }

    counter.textContent = `PDF Page ${pdfPage}`;
    rawLink.href = `/api/reports/${encodeURIComponent(reportId)}/pdf#page=${pdfPage}`;
    body.innerHTML = `<div class="loading-state"><div class="spinner"></div><p>Rendering exact PDF page ${pdfPage}…</p></div>`;

    try {
      const res = await fetch(`/api/reports/${encodeURIComponent(reportId)}/pages/${pdfPage}.png?dpi=165`);
      if (!res.ok) throw new Error(`Failed to render PDF page (${res.status})`);
      const pdfW = Number(res.headers.get("X-Pdf-Width-Pt") || 595);
      const pdfH = Number(res.headers.get("X-Pdf-Height-Pt") || 842);
      const totalPages = Number(res.headers.get("X-Total-Pages") || pdfPage);
      activePdfState.totalPages = totalPages;

      counter.textContent = `PDF Page ${pdfPage} of ${totalPages}`;
      prevBtn.disabled = pdfPage <= 1;
      nextBtn.disabled = pdfPage >= totalPages;

      const blob = await res.blob();
      if (activePdfState.blobUrl) URL.revokeObjectURL(activePdfState.blobUrl);
      const imgUrl = URL.createObjectURL(blob);
      activePdfState.blobUrl = imgUrl;

      let overlayHtml = "";
      const yTop = bbox?.top ?? bbox?.y0;
      const yBottom = bbox?.bottom ?? bbox?.y1;
      const boxPage = bbox?.page ?? pdfPage;
      const refPdfW = bbox?.page_width || pdfW;
      const refPdfH = bbox?.page_height || pdfH;
      if (bbox && boxPage === pdfPage && yTop !== undefined && yBottom !== undefined && refPdfW > 0 && refPdfH > 0) {
        const leftPct = Math.max(0, (bbox.x0 / refPdfW) * 100);
        const topPct = Math.max(0, (yTop / refPdfH) * 100);
        const widthPct = Math.min(100 - leftPct, ((bbox.x1 - bbox.x0) / refPdfW) * 100);
        const heightPct = Math.min(100 - topPct, ((yBottom - yTop) / refPdfH) * 100);
        overlayHtml = `
          <div class="pdf-bbox-overlay"
               style="left:${leftPct.toFixed(2)}%; top:${topPct.toFixed(2)}%; width:${widthPct.toFixed(2)}%; height:${heightPct.toFixed(2)}%"
               title="Extracted SFAR source bounding box"></div>
        `;
      }

      body.innerHTML = `
        <div class="pdf-stage">
          <img class="pdf-page-img" src="${imgUrl}" alt="Rendered SFAR PDF page ${pdfPage}" />
          ${overlayHtml}
        </div>
      `;
    } catch (err) {
      body.innerHTML = `<p class="muted-note">Could not render page: ${escapeHtml(err.message)}</p>`;
    }
  }

  document.getElementById("pdf-prev-btn").addEventListener("click", () => {
    if (activePdfState.pdfPage > 1) {
      activePdfState.pdfPage -= 1;
      renderPdfPageStage();
    }
  });
  document.getElementById("pdf-next-btn").addEventListener("click", () => {
    if (activePdfState.pdfPage < activePdfState.totalPages) {
      activePdfState.pdfPage += 1;
      renderPdfPageStage();
    }
  });

  let returnDialogAfterPdf = null;
  pdfDialog.addEventListener("close", () => {
    if (returnDialogAfterPdf && !returnDialogAfterPdf.open) {
      const dlg = returnDialogAfterPdf;
      returnDialogAfterPdf = null;
      dlg.showModal();
    }
  });

  async function openPdfModal({ reportId, pdfPage, title = "SFAR Source Page", badge = "PDF PROVENANCE", bbox = null }) {
    if (!reportId) return;
    if (indDialog.open) {
      returnDialogAfterPdf = indDialog;
      indDialog.close();
    } else if (tblDialog.open) {
      returnDialogAfterPdf = tblDialog;
      tblDialog.close();
    } else {
      returnDialogAfterPdf = null;
    }
    document.getElementById("pdf-dialog-badge").textContent = badge;
    document.getElementById("pdf-dialog-title").textContent = title;
    activePdfState = {
      reportId,
      pdfPage: Number(pdfPage) || 1,
      totalPages: Number(pdfPage) || 1,
      bbox,
      title,
      blobUrl: activePdfState.blobUrl,
    };
    if (!pdfDialog.open) pdfDialog.showModal();
    await renderPdfPageStage();
  }

  async function openTableInspector(tableUid) {
    const titleEl = document.getElementById("tbl-dialog-title");
    const uidEl = document.getElementById("tbl-dialog-uid");
    const statusEl = document.getElementById("tbl-dialog-status");
    const body = document.getElementById("tbl-dialog-body");

    titleEl.textContent = "Loading SFAR Table…";
    uidEl.textContent = tableUid;
    body.innerHTML = `<div class="loading-state"><div class="spinner"></div></div>`;
    if (!tblDialog.open) tblDialog.showModal();

    try {
      const data = await api.getTable(tableUid);
      activeTablePayload = data;
      titleEl.textContent = data.caption || data.table_id_printed || tableUid;
      statusEl.textContent =
        data.validation_status === "verified" || data.validation_status === "human_verified"
          ? "VERIFIED"
          : data.validation_status === "needs_review"
            ? "MACHINE CHECKED"
            : "QUARANTINED / REVIEW";
      statusEl.className = `badge ${
        data.validation_status === "verified" || data.validation_status === "human_verified" || data.validation_status === "needs_review"
          ? "badge-verified"
          : "badge-quarantined"
      }`;

      const activeCols = data.columns.filter((c) => {
        if (c.has_numeric_data || c.col_idx <= 1) return true;
        return data.rows.some((r) => r.cells.some((cell) => cell.col_idx === c.col_idx && cell.text.trim()));
      });

      const columnsMeta = [
        { label: "Line Item / Particulars", sortable: true, numeric: false },
        ...activeCols.filter((c) => c.col_idx > 0 || !data.rows.every((r) => !r.label)).map((c) => ({
          label: c.label,
          sortable: true,
          numeric: c.has_numeric_data,
          colIdx: c.col_idx,
        })),
        { label: "Canonical & PDF Ref", sortable: true, numeric: false },
      ];

      const colObjects = columnsMeta.slice(1, -1);
      const firstPdfPage = data.pdf_pages?.[0] || 1;
      const rowsHtml = data.rows.map((row) => {
        const byCol = new Map(row.cells.map((c) => [c.col_idx, c]));
        const labelTxt = row.label || byCol.get(0)?.text || "—";
        const rowBbox = row.cells.find((c) => c.bbox)?.bbox || data.bbox;
        const numCells = colObjects.map((colMeta) => {
          const cell = byCol.get(colMeta.colIdx);
          const rawTxt = cell?.text || "";
          const numVal = cell?.numeric_value;
          const cls = colMeta.numeric ? "num-cell" : "";
          const sortAttr = numVal !== null && numVal !== undefined
            ? `data-sort-num="${numVal}"`
            : `data-sort-val="${escapeHtml(rawTxt)}"`;
          return `<td class="${cls}" ${sortAttr}>${escapeHtml(rawTxt || "—")}</td>`;
        }).join("");

        const matchBtn = row.match
          ? `<button type="button" class="chip-btn" data-open-ind="${escapeHtml(row.match.indicator_id)}">${escapeHtml(row.match.canonical_name)}</button>`
          : `<span class="muted-note">—</span>`;
        const rowPdfBtn = `<button type="button" class="chip-btn" data-row-pdf="${escapeHtml(data.report_id)}|${firstPdfPage}" data-bbox='${escapeHtml(JSON.stringify(rowBbox || null))}' title="Highlight in PDF">p.${firstPdfPage}</button>`;

        return `<tr><td><strong>${escapeHtml(labelTxt)}</strong></td>${numCells}<td style="display:flex; flex-wrap:wrap; gap:4px">${matchBtn} ${rowPdfBtn}</td></tr>`;
      }).join("");

      const errHtml = data.validation_errors?.length
        ? `<div class="finding-subblock" style="border-color:var(--warn)"><strong>Validation Notes:</strong> ${escapeHtml(data.validation_errors.join(" | "))}</div>`
        : "";
      const footHtml = data.footnotes?.length
        ? `<div class="muted-note"><strong>Footnotes:</strong> ${escapeHtml(data.footnotes.join(" • "))}</div>`
        : "";
      const cropUrl = buildPdfCropUrl(data.report_id, firstPdfPage, data.bbox, 130);

      body.innerHTML = `
        <div class="ref-chain-box">
          <span class="badge badge-pillar">${escapeHtml(data.state_name)} • ${escapeHtml(data.financial_year)}</span>
          <span>${escapeHtml(data.report_number || "CAG SFAR")}</span>
          <span>→ Ch. ${escapeHtml(data.chapter_no || "App")}</span>
          <span>→ ${escapeHtml(data.table_id_printed || data.table_uid)}</span>
          <span>→ Printed p.${escapeHtml((data.printed_pages || []).join(", ") || "—")} (PDF p.${escapeHtml((data.pdf_pages || []).join(", "))})</span>
          <span class="mono-id">• Unit: ${escapeHtml(unitLabel(data.unit_as_printed))} (×${data.unit_multiplier_to_cr})</span>
        </div>
        ${cropUrl ? `
          <details>
            <summary class="link-btn" style="cursor:pointer">Show cropped PDF table snapshot from Page ${firstPdfPage}</summary>
            <div style="margin-top:8px"><img class="pdf-crop-preview" src="${cropUrl}" alt="Cropped PDF snapshot of ${escapeHtml(data.caption)}" loading="lazy" /></div>
          </details>
        ` : ""}
        ${errHtml}
        ${buildSortableTableHtml({
          id: "table-inspector-grid",
          caption: data.caption,
          columns: columnsMeta,
          rowsHtml,
        })}
        ${footHtml}
      `;

      const tblEl = body.querySelector("#table-inspector-grid");
      attachTableSort(tblEl);
      body.querySelectorAll("[data-open-ind]").forEach((btn) => {
        btn.addEventListener("click", () => navigateOrOpenIndicator(btn.dataset.openInd));
      });
      body.querySelectorAll("[data-row-pdf]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const [reportId, pdfPage] = btn.dataset.rowPdf.split("|");
          const bbox = btn.dataset.bbox ? JSON.parse(btn.dataset.bbox) : null;
          openPdfModal({ reportId, pdfPage: Number(pdfPage), title: `${data.table_id_printed || "Table"} — ${data.state_name}`, bbox });
        });
      });
    } catch (err) {
      body.innerHTML = `<p class="muted-note">Error loading table: ${escapeHtml(err.message)}</p>`;
    }
  }

  document.getElementById("tbl-open-pdf-btn").addEventListener("click", () => {
    if (!activeTablePayload) return;
    openPdfModal({
      reportId: activeTablePayload.report_id,
      pdfPage: activeTablePayload.pdf_pages?.[0] || 1,
      title: `${activeTablePayload.table_id_printed || "Table"} — ${activeTablePayload.state_name}`,
      bbox: activeTablePayload.bbox,
    });
  });

  document.getElementById("tbl-export-csv-btn").addEventListener("click", () => {
    if (!activeTablePayload) return;
    const cols = ["Row Label", ...activeTablePayload.columns.map((c) => c.label)];
    const rows = activeTablePayload.rows.map((r) => {
      const byCol = new Map(r.cells.map((c) => [c.col_idx, c.text]));
      return [r.label || "", ...activeTablePayload.columns.map((c) => byCol.get(c.col_idx) || "")];
    });
    exportRowsToCsv(`${activeTablePayload.table_uid}.csv`, cols, rows);
  });

  async function openIndicatorDrawer(indicatorId) {
    if (!indicatorId || indicatorId.startsWith("PILLAR:")) {
      navigateOrOpenIndicator(indicatorId);
      return;
    }
    const titleEl = document.getElementById("ind-dialog-title");
    const idEl = document.getElementById("ind-dialog-id");
    const pillarEl = document.getElementById("ind-dialog-pillar");
    const body = document.getElementById("ind-dialog-body");

    titleEl.textContent = "Loading Indicator Evidence…";
    idEl.textContent = indicatorId;
    body.innerHTML = `<div class="loading-state"><div class="spinner"></div></div>`;
    if (!indDialog.open) indDialog.showModal();

    try {
      const { state, fy } = getStateFilter();
      const data = await api.getIndicator(indicatorId, state, fy);
      const cat = data.catalogue;
      const obs = data.primary_observation;

      pillarEl.textContent = cat.pillar;
      titleEl.textContent = cat.canonical_name;

      const cropUrl = obs ? buildPdfCropUrl(obs.report_id, obs.pdf_page, obs.bbox, 130) : null;
      const heroSection = obs
        ? `
          <div class="card" style="background:var(--surface-alt)">
            <div style="display:flex; justify-content:space-between; flex-wrap:wrap; gap:10px; align-items:flex-start">
              <div>
                <div class="muted-note">${escapeHtml(obs.state_or_ut)} • FY ${escapeHtml(obs.financial_year)}</div>
                <div class="kpi-value" style="margin-top:4px">${formatFiscalValue(obs.latest_actual, obs.unit)}</div>
                <div class="kpi-meta-pills" style="margin-top:6px">
                  ${obs.yoy_pct !== null ? `<span class="badge ${obs.yoy_pct >= 0 ? "badge-verified" : "badge-alert"}">YoY ${formatSignedPct(obs.yoy_pct)}</span>` : ""}
                  ${obs.pct_of_gsdp !== null ? `<span class="badge badge-pillar">${obs.pct_of_gsdp}% of GSDP</span>` : ""}
                  ${obs.latest_be !== null ? `<span class="badge badge-pillar">BE: ${formatFiscalValue(obs.latest_be, obs.unit)} (${obs.pct_of_be ?? "—"}%)</span>` : ""}
                  ${obs.cagr_pct !== null ? `<span class="badge badge-pillar">CAGR: ${formatSignedPct(obs.cagr_pct)}</span>` : ""}
                </div>
              </div>
              <div style="display:flex; flex-direction:column; gap:6px; align-items:flex-end">
                <button type="button" class="btn btn-primary" data-jump-pdf="${escapeHtml(obs.report_id)}|${obs.pdf_page}" data-bbox='${escapeHtml(JSON.stringify(obs.bbox || null))}'>
                  View Highlighted PDF (p.${obs.printed_page || obs.pdf_page})
                </button>
                <a class="link-btn" href="/api/reports/${encodeURIComponent(obs.report_id)}/pdf#page=${obs.pdf_page}" target="_blank" rel="noopener">Open Raw PDF Page ${obs.pdf_page} ↗</a>
              </div>
            </div>
            <div class="ref-chain-box" style="margin-top:10px; background:var(--surface)">
              <strong>Reference Map:</strong>
              <span>Ch. ${escapeHtml(obs.chapter_no || "—")}</span>
              <span>→</span>
              <button type="button" class="link-btn" data-jump-table="${escapeHtml(obs.table_uid)}">${escapeHtml(obs.table_id_printed || obs.table_uid)}</button>
              <span>→ Printed p.${escapeHtml(obs.printed_page ?? "—")} (PDF p.${obs.pdf_page})</span>
              <span class="mono-id">• Row: "${escapeHtml(obs.raw_label)}" (${escapeHtml(obs.match_method)})</span>
            </div>
            ${cropUrl ? `
              <div style="margin-top:10px">
                <div class="mono-id" style="margin-bottom:4px">Extracted Source Region Preview (from PDF p.${obs.pdf_page}):</div>
                <img class="pdf-crop-preview" src="${cropUrl}" alt="Source PDF extract for ${escapeHtml(cat.canonical_name)}" loading="lazy" />
              </div>
            ` : ""}
          </div>
        `
        : `<div class="finding-subblock">No numeric table row matched in the active selection; see cross-state data or audit findings below.</div>`;

      const stateCompHtml = data.state_comparisons?.length
        ? `
          <div>
            <h3 style="margin:0 0 8px; font-size:0.95rem">Extracted Values &amp; PDF Provenance Across Ingested States</h3>
            ${buildSortableTableHtml({
              id: "drawer-state-comp",
              caption: "State comparison",
              columns: [
                { label: "State", sortable: true },
                { label: "FY", sortable: true },
                { label: "Actuals", sortable: true, numeric: true },
                { label: "YoY %", sortable: true, numeric: true },
                { label: "% GSDP", sortable: true, numeric: true },
                { label: "Source & PDF", sortable: false },
              ],
              rowsHtml: data.state_comparisons.map((sc) => `
                <tr>
                  <td><strong>${escapeHtml(sc.state_or_ut)}</strong></td>
                  <td>${escapeHtml(sc.financial_year)}</td>
                  <td class="num-cell" data-sort-num="${sc.latest_actual ?? ""}">${formatFiscalValue(sc.latest_actual, sc.unit)}</td>
                  <td class="num-cell" data-sort-num="${sc.yoy_pct ?? ""}">${sc.yoy_pct !== null ? formatSignedPct(sc.yoy_pct) : "—"}</td>
                  <td class="num-cell" data-sort-num="${sc.pct_of_gsdp ?? ""}">${sc.pct_of_gsdp !== null ? `${sc.pct_of_gsdp}%` : "—"}</td>
                  <td style="white-space:nowrap">
                    <button type="button" class="link-btn" data-jump-table="${escapeHtml(sc.table_uid)}">${escapeHtml(sc.table_id_printed || "Table")}</button>
                    •
                    <button type="button" class="link-btn" data-jump-pdf="${escapeHtml(sc.report_id)}|${sc.pdf_page}" data-bbox='${escapeHtml(JSON.stringify(sc.bbox || null))}'>PDF p.${sc.pdf_page}</button>
                  </td>
                </tr>
              `).join(""),
            })}
          </div>
        `
        : "";

      const occurrencesHtml = data.all_occurrences?.length
        ? `
          <div>
            <h3 style="margin:0 0 8px; font-size:0.95rem">All Source Provenance Citations (${data.all_occurrences.length})</h3>
            ${data.all_occurrences.slice(0, 10).map((occ) => `
              <div style="display:flex; justify-content:space-between; align-items:center; gap:8px; padding:8px 10px; border:1px solid var(--border); border-radius:8px; margin-bottom:6px; font-size:0.8rem">
                <div>
                  <strong>${escapeHtml(occ.state_name)} • ${escapeHtml(occ.table_id_printed || occ.table_uid)}</strong>
                  <div class="muted-note">${escapeHtml(occ.caption)} • Row: "${escapeHtml(occ.raw_label)}"</div>
                </div>
                <div style="display:flex; gap:6px; flex-shrink:0">
                  <button type="button" class="btn btn-secondary" data-jump-table="${escapeHtml(occ.table_uid)}">Table</button>
                  <button type="button" class="btn btn-primary" data-jump-pdf="${escapeHtml(occ.report_id)}|${occ.pdf_page}" data-bbox='${escapeHtml(JSON.stringify(occ.bbox || null))}'>PDF p.${occ.pdf_page}</button>
                </div>
              </div>
            `).join("")}
          </div>
        `
        : "";

      const findingsHtml = data.related_findings?.length
        ? `
          <div>
            <h3 style="margin:0 0 8px; font-size:0.95rem">Related Audit Findings (${data.related_findings.length})</h3>
            ${data.related_findings.slice(0, 5).map((f) => `
              <div class="finding-subblock" style="margin-bottom:8px">
                <strong>${escapeHtml(f.state_name)} §${escapeHtml(f.section_no)} — ${escapeHtml(f.title)}</strong>
                <p style="margin:4px 0 6px; color:var(--ink-muted)">${escapeHtml((f.observation_text || "").slice(0, 260))}…</p>
                <div class="chip-row">
                  <button type="button" class="chip-btn" data-jump-pdf="${escapeHtml(f.report_id)}|${f.provenance?.pdf_page || 1}" data-bbox='${escapeHtml(JSON.stringify(f.provenance?.bbox || null))}'>PDF p.${f.provenance?.pdf_page || 1}</button>
                  ${(f.referenced_table_links || []).map((tl) => `<button type="button" class="chip-btn" data-jump-table="${escapeHtml(tl.table_uid)}">${escapeHtml(tl.label)}</button>`).join("")}
                </div>
              </div>
            `).join("")}
          </div>
        `
        : "";

      body.innerHTML = `
        ${heroSection}
        <div>
          <h3 style="margin:0 0 6px; font-size:0.95rem">Plain-English Definition &amp; Formula</h3>
          <p style="margin:0 0 6px; font-size:0.88rem">${escapeHtml(cat.plain_english_summary)}</p>
          <div class="mono-id">
            Formula / Basis: ${escapeHtml(cat.formula_or_definition || "Direct SFAR extraction")}
            ${cat.lmmh_major_head ? ` • LMMH Heads: ${escapeHtml(cat.lmmh_major_head)}` : ""}
            • Standard 3-Ch Ref: ${escapeHtml(cat.karnataka_2024_25_ref || "—")}
            • Legacy 5-Ch Ref: ${escapeHtml(cat.legacy_5ch_ref || "—")}
          </div>
        </div>
        <div id="drawer-trend-chart"></div>
        ${stateCompHtml}
        ${findingsHtml}
        ${occurrencesHtml}
      `;

      const chartSlot = body.querySelector("#drawer-trend-chart");
      if (obs && obs.series?.length) {
        const actuals = obs.series.filter((s) => s.stage === "Actuals");
        if (actuals.length >= 2) {
          renderMultiLineChart(chartSlot, {
            title: `${obs.state_or_ut}: Multi-Year Actuals Trajectory`,
            caption: `Extracted directly from ${obs.table_id_printed || obs.table_uid} (${unitLabel(obs.unit)})`,
            labels: actuals.map((s) => s.fy),
            series: [{ indicator_id: indicatorId, label: cat.canonical_name, values: actuals.map((s) => s.value) }],
            unit: obs.unit,
          });
        }
      }

      const compTbl = body.querySelector("#drawer-state-comp");
      if (compTbl) attachTableSort(compTbl);

      body.querySelectorAll("[data-jump-pdf]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const [reportId, pdfPage] = btn.dataset.jumpPdf.split("|");
          if (!reportId) return;
          const bbox = btn.dataset.bbox ? JSON.parse(btn.dataset.bbox) : null;
          openPdfModal({ reportId, pdfPage: Number(pdfPage), title: `${cat.canonical_name} — Source Page`, bbox });
        });
      });

      body.querySelectorAll("[data-jump-table]").forEach((btn) => {
        btn.addEventListener("click", () => openTableInspector(btn.dataset.jumpTable));
      });
    } catch (err) {
      body.innerHTML = `<p class="muted-note">Error loading indicator: ${escapeHtml(err.message)}</p>`;
    }
  }

  // Global Search Dialog
  const searchInput = document.getElementById("global-search-input");
  const searchResults = document.getElementById("global-search-results");
  let searchTimer = null;

  function openSearchModal() {
    if (!searchDialog.open) searchDialog.showModal();
    searchInput.focus();
  }

  searchInput.addEventListener("input", () => {
    clearTimeout(searchTimer);
    const q = searchInput.value.trim();
    if (q.length < 2) {
      searchResults.innerHTML = `<p class="muted-note">Type 2 or more characters to search across extracted SFAR data.</p>`;
      return;
    }
    searchTimer = setTimeout(async () => {
      try {
        const { state, fy } = getStateFilter();
        const res = await api.search(q, state, fy);
        const sections = [];

        if (res.indicators?.length) {
          sections.push(`
            <div class="search-group">
              <h3>Canonical Indicators (${res.indicators.length})</h3>
              ${res.indicators.slice(0, 8).map((ind) => `
                <button type="button" class="search-hit" data-search-ind="${escapeHtml(ind.indicator_id)}">
                  <div>
                    <strong>${escapeHtml(ind.canonical_name)}</strong>
                    <div class="mono-id">${escapeHtml(ind.pillar)} • ${escapeHtml(ind.indicator_id)}</div>
                  </div>
                  <span class="badge ${ind.has_extracted ? "badge-verified" : "badge-pillar"}">${ind.has_extracted ? "Extracted" : "Catalogue"}</span>
                </button>
              `).join("")}
            </div>
          `);
        }

        if (res.tables?.length) {
          sections.push(`
            <div class="search-group">
              <h3>SFAR Tables (${res.tables.length})</h3>
              ${res.tables.slice(0, 8).map((tbl) => `
                <button type="button" class="search-hit" data-search-tbl="${escapeHtml(tbl.table_uid)}">
                  <div>
                    <strong>${escapeHtml(tbl.state_name)}: ${escapeHtml(tbl.caption)}</strong>
                    <div class="mono-id">${escapeHtml(tbl.table_id_printed || tbl.table_uid)} • PDF p.${tbl.pdf_page}</div>
                  </div>
                  <span class="badge badge-pillar">${escapeHtml(tbl.pillar)}</span>
                </button>
              `).join("")}
            </div>
          `);
        }

        if (res.findings?.length) {
          sections.push(`
            <div class="search-group">
              <h3>Audit Findings (${res.findings.length})</h3>
              ${res.findings.slice(0, 6).map((f) => `
                <button type="button" class="search-hit" data-search-pdf="${escapeHtml(f.report_id)}|${f.provenance?.pdf_page || 1}" data-search-title="${escapeHtml(f.title)}">
                  <div>
                    <strong>${escapeHtml(f.state_name)} §${escapeHtml(f.section_no)}: ${escapeHtml(f.title)}</strong>
                    <div class="muted-note">${escapeHtml((f.observation_text || "").slice(0, 120))}…</div>
                  </div>
                  <span class="badge badge-pillar">PDF p.${f.provenance?.pdf_page || 1}</span>
                </button>
              `).join("")}
            </div>
          `);
        }

        if (res.glossary?.length) {
          sections.push(`
            <div class="search-group">
              <h3>Glossary Terms (${res.glossary.length})</h3>
              ${res.glossary.slice(0, 5).map((g) => `
                <div class="glossary-item">
                  <strong>${escapeHtml(g.term)}</strong>
                  <div class="muted-note">${escapeHtml(g.plain_english_definition)}</div>
                </div>
              `).join("")}
            </div>
          `);
        }

        searchResults.innerHTML = sections.length
          ? sections.join("")
          : `<p class="muted-note">No SFAR records matched "${escapeHtml(q)}".</p>`;

        searchResults.querySelectorAll("[data-search-ind]").forEach((btn) => {
          btn.addEventListener("click", () => {
            searchDialog.close();
            navigateOrOpenIndicator(btn.dataset.searchInd);
          });
        });
        searchResults.querySelectorAll("[data-search-tbl]").forEach((btn) => {
          btn.addEventListener("click", () => {
            searchDialog.close();
            openTableInspector(btn.dataset.searchTbl);
          });
        });
        searchResults.querySelectorAll("[data-search-pdf]").forEach((btn) => {
          btn.addEventListener("click", () => {
            const [reportId, pdfPage] = btn.dataset.searchPdf.split("|");
            searchDialog.close();
            openPdfModal({ reportId, pdfPage: Number(pdfPage), title: btn.dataset.searchTitle });
          });
        });
      } catch (err) {
        searchResults.innerHTML = `<p class="muted-note">Search failed: ${escapeHtml(err.message)}</p>`;
      }
    }, 180);
  });

  // Glossary Dialog
  const glossaryInput = document.getElementById("glossary-search-input");
  const glossaryList = document.getElementById("glossary-list");
  let glossaryCache = null;

  async function renderGlossaryItems(q = "") {
    if (!glossaryCache) {
      const res = await api.getGlossary("");
      glossaryCache = res.items || [];
    }
    const low = q.trim().toLowerCase();
    const filtered = low
      ? glossaryCache.filter((g) =>
          `${g.term} ${g.category} ${g.plain_english_definition}`.toLowerCase().includes(low)
        )
      : glossaryCache;

    glossaryList.innerHTML = filtered.map((g) => `
      <div class="glossary-item">
        <div style="display:flex; justify-content:space-between; gap:8px; align-items:baseline">
          <strong>${escapeHtml(g.term)}</strong>
          <span class="badge badge-pillar">${escapeHtml(g.category)}</span>
        </div>
        <p style="margin:6px 0 4px; font-size:0.86rem">${escapeHtml(g.plain_english_definition)}</p>
        <div class="mono-id">SFAR Ref: ${escapeHtml(g.sfar_reference)}</div>
      </div>
    `).join("") || `<p class="muted-note">No matching fiscal glossary terms.</p>`;
  }

  glossaryInput.addEventListener("input", () => renderGlossaryItems(glossaryInput.value));

  async function openGlossaryModal() {
    if (!glossaryDialog.open) glossaryDialog.showModal();
    await renderGlossaryItems(glossaryInput.value);
    glossaryInput.focus();
  }

  return {
    openIndicatorDrawer: navigateOrOpenIndicator,
    openTableInspector,
    openPdfModal,
    openSearchModal,
    openGlossaryModal,
  };
}
