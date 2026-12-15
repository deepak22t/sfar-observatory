/** Modular accessible SVG statistical charts (zero external CDN dependency). */

import { escapeHtml, formatFiscalValue } from "./api.js";

const PALETTE = ["var(--chart-1)", "var(--chart-2)", "var(--chart-3)", "var(--chart-4)", "var(--chart-5)"];

function compactAxisNum(val) {
  const abs = Math.abs(val);
  if (abs >= 100000) return `${(val / 100000).toFixed(1)}L`;
  if (abs >= 1000) return `${(val / 1000).toFixed(0)}k`;
  return val.toFixed(0);
}

export function renderSparklineSVG(points, width = 140, height = 34) {
  const clean = (points || []).filter((p) => p.value !== null && p.value !== undefined);
  if (clean.length < 2) return "";
  const vals = clean.map((p) => p.value);
  const min = Math.min(...vals);
  const max = Math.max(...vals);
  const span = Math.max(max - min, 1e-6);
  const pad = 4;
  const coords = clean.map((p, idx) => {
    const x = pad + (idx / (clean.length - 1)) * (width - pad * 2);
    const y = height - pad - ((p.value - min) / span) * (height - pad * 2);
    return [Number(x.toFixed(1)), Number(y.toFixed(1)), p];
  });
  const lineD = coords.map((c, idx) => `${idx === 0 ? "M" : "L"}${c[0]},${c[1]}`).join(" ");
  const last = coords[coords.length - 1];
  return `
    <svg width="${width}" height="${height}" viewBox="0 0 ${width} ${height}" aria-label="Multi-year trend sparkline">
      <path d="${lineD}" fill="none" stroke="var(--accent)" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" />
      <circle cx="${last[0]}" cy="${last[1]}" r="3" fill="var(--accent)" />
    </svg>
  `;
}

export function renderMultiLineChart(container, { title, caption, labels = [], series = [], unit = "INR_crore", onSelectIndicator }) {
  if (!labels.length || !series.length) {
    container.innerHTML = `<div class="card chart-card"><h3>${escapeHtml(title)}</h3><p class="muted-note">Insufficient multi-year points in extracted tables.</p></div>`;
    return;
  }

  const w = 560, h = 250;
  const pad = { top: 18, right: 20, bottom: 38, left: 58 };
  const plotW = w - pad.left - pad.right;
  const plotH = h - pad.top - pad.bottom;

  const allVals = series.flatMap((s) => s.values.filter((v) => v !== null && v !== undefined));
  if (!allVals.length) {
    container.innerHTML = `<div class="card chart-card"><h3>${escapeHtml(title)}</h3><p class="muted-note">No numeric data points available.</p></div>`;
    return;
  }

  let minV = Math.min(0, ...allVals);
  let maxV = Math.max(...allVals);
  if (maxV === minV) maxV = minV + 10;
  const range = maxV - minV;

  const xPos = (idx) => (labels.length === 1 ? pad.left + plotW / 2 : pad.left + (idx / (labels.length - 1)) * plotW);
  const yPos = (val) => pad.top + ((maxV - val) / range) * plotH;

  const gridLines = [0, 0.25, 0.5, 0.75, 1].map((t) => {
    const val = minV + t * range;
    const y = yPos(val);
    return `
      <line x1="${pad.left}" y1="${y.toFixed(1)}" x2="${w - pad.right}" y2="${y.toFixed(1)}" stroke="var(--border)" stroke-dasharray="3 3" />
      <text x="${pad.left - 8}" y="${(y + 4).toFixed(1)}" text-anchor="end" fill="var(--ink-muted)" font-size="10.5">${compactAxisNum(val)}</text>
    `;
  }).join("");

  const xLabels = labels.map((lbl, idx) => {
    if (labels.length > 7 && idx % 2 === 1 && idx !== labels.length - 1) return "";
    return `<text x="${xPos(idx).toFixed(1)}" y="${h - 12}" text-anchor="middle" fill="var(--ink-muted)" font-size="10.5">${escapeHtml(lbl)}</text>`;
  }).join("");

  const zeroY = minV < 0 && maxV > 0 ? `<line x1="${pad.left}" y1="${yPos(0).toFixed(1)}" x2="${w - pad.right}" y2="${yPos(0).toFixed(1)}" stroke="var(--border-strong)" stroke-width="1.2" />` : "";

  const pathsHtml = series.map((s, sIdx) => {
    const color = PALETTE[sIdx % PALETTE.length];
    const pts = s.values
      .map((v, idx) => (v === null || v === undefined ? null : { x: xPos(idx), y: yPos(v), v, fy: labels[idx] }))
      .filter(Boolean);
    if (!pts.length) return "";
    const d = pts.map((p, i) => `${i === 0 ? "M" : "L"}${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(" ");
    const dots = pts.map((p) => `
      <circle cx="${p.x.toFixed(1)}" cy="${p.y.toFixed(1)}" r="3.6" fill="${color}" stroke="var(--surface)" stroke-width="1.4">
        <title>${escapeHtml(s.label)} (${escapeHtml(p.fy)}): ${formatFiscalValue(p.v, unit)}</title>
      </circle>
    `).join("");
    return `<path d="${d}" fill="none" stroke="${color}" stroke-width="2.3" stroke-linecap="round" stroke-linejoin="round" />${dots}`;
  }).join("");

  const legendHtml = series.map((s, sIdx) => `
    <button type="button" class="link-btn chart-legend-item" data-chart-ind="${escapeHtml(s.indicator_id || "")}" style="color:var(--ink)">
      <span class="swatch-box" style="background:${PALETTE[sIdx % PALETTE.length]}"></span>
      <span>${escapeHtml(s.label)}</span>
    </button>
  `).join("");

  container.innerHTML = `
    <div class="card chart-card">
      <h3>${escapeHtml(title)}</h3>
      <p class="chart-caption">${escapeHtml(caption || "Hover data points for exact values; click legend label for source evidence.")}</p>
      <div class="chart-svg-wrap">
        <svg viewBox="0 0 ${w} ${h}" width="${w}" height="${h}" preserveAspectRatio="xMidYMid meet" style="display:block; width:100%; height:auto" role="img" aria-label="${escapeHtml(title)}">
          ${gridLines}
          ${zeroY}
          ${xLabels}
          ${pathsHtml}
        </svg>
      </div>
      <div class="chart-legend">${legendHtml}</div>
    </div>
  `;

  if (onSelectIndicator) {
    container.querySelectorAll("[data-chart-ind]").forEach((btn) => {
      if (btn.dataset.chartInd) {
        btn.addEventListener("click", () => onSelectIndicator(btn.dataset.chartInd));
      }
    });
  }
}

export function renderGroupedBarChart(container, { title, caption, categories = [], series = [], unit = "INR_crore", onSelectIndicator }) {
  if (!categories.length || !series.length) {
    container.innerHTML = `<div class="card chart-card"><h3>${escapeHtml(title)}</h3><p class="muted-note">No comparative records available for current selection.</p></div>`;
    return;
  }

  const rotateLabels = categories.length > 3;
  const w = 560, h = rotateLabels ? 296 : 250;
  const pad = { top: 18, right: 20, bottom: rotateLabels ? 86 : 44, left: rotateLabels ? 88 : 58 };
  const plotW = w - pad.left - pad.right;
  const plotH = h - pad.top - pad.bottom;

  const vals = series.flatMap((s) => s.values.filter((v) => v !== null && v !== undefined)).map(Number);
  if (!vals.length) {
    container.innerHTML = `<div class="card chart-card"><h3>${escapeHtml(title)}</h3><p class="muted-note">No numeric values extracted yet.</p></div>`;
    return;
  }

  const minV = Math.min(0, ...vals);
  const maxV = Math.max(0, ...vals) || 10;
  const range = maxV - minV;
  const yPos = (v) => pad.top + ((maxV - v) / range) * plotH;
  const zeroY = yPos(0);

  const gridLines = [0, 0.25, 0.5, 0.75, 1].map((t) => {
    const val = minV + t * range;
    const y = yPos(val);
    return `
      <line x1="${pad.left}" y1="${y.toFixed(1)}" x2="${w - pad.right}" y2="${y.toFixed(1)}" stroke="var(--border)" stroke-dasharray="3 3" />
      <text x="${pad.left - 8}" y="${(y + 4).toFixed(1)}" text-anchor="end" fill="var(--ink-muted)" font-size="10.5">${compactAxisNum(val)}</text>
    `;
  }).join("");

  const groupW = plotW / categories.length;
  const barSlot = Math.min(28, (groupW * 0.76) / series.length);
  const groupContentW = barSlot * series.length;

  let barsSvg = "";
  categories.forEach((cat, cIdx) => {
    const gx = pad.left + cIdx * groupW + (groupW - groupContentW) / 2;
    const cx = pad.left + cIdx * groupW + groupW / 2;
    const shortCat = cat.length > 22 ? `${cat.slice(0, 20)}…` : cat;
    if (rotateLabels) {
      const ly = h - pad.bottom + 12;
      barsSvg += `<text x="${cx.toFixed(1)}" y="${ly}" text-anchor="end" transform="rotate(-28 ${cx.toFixed(1)} ${ly})" fill="var(--ink-muted)" font-size="10">${escapeHtml(shortCat)}</text>`;
    } else {
      barsSvg += `<text x="${cx.toFixed(1)}" y="${h - 14}" text-anchor="middle" fill="var(--ink-muted)" font-size="10.5">${escapeHtml(shortCat)}</text>`;
    }
    series.forEach((s, sIdx) => {
      const v = s.values[cIdx];
      if (v === null || v === undefined) return;
      const num = Number(v);
      const yTop = num >= 0 ? yPos(num) : zeroY;
      const barH = Math.max(2, Math.abs(yPos(num) - zeroY));
      const x = gx + sIdx * barSlot;
      const color = PALETTE[sIdx % PALETTE.length];
      barsSvg += `
        <rect x="${x.toFixed(1)}" y="${yTop.toFixed(1)}" width="${Math.max(4, barSlot - 2).toFixed(1)}" height="${barH.toFixed(1)}" rx="3" fill="${color}">
          <title>${escapeHtml(cat)} — ${escapeHtml(s.label)}: ${formatFiscalValue(num, unit)}</title>
        </rect>
      `;
    });
  });

  const legendHtml = series.map((s, sIdx) => `
    <button type="button" class="link-btn chart-legend-item" data-chart-ind="${escapeHtml(s.indicator_id || "")}" style="color:var(--ink)">
      <span class="swatch-box" style="background:${PALETTE[sIdx % PALETTE.length]}"></span>
      <span>${escapeHtml(s.label)}</span>
    </button>
  `).join("");

  container.innerHTML = `
    <div class="card chart-card">
      <h3>${escapeHtml(title)}</h3>
      <p class="chart-caption">${escapeHtml(caption || "Hover bars to inspect exact SFAR figures.")}</p>
      <div class="chart-svg-wrap">
        <svg viewBox="0 0 ${w} ${h}" width="${w}" height="${h}" preserveAspectRatio="xMidYMid meet" style="display:block; width:100%; height:auto" role="img" aria-label="${escapeHtml(title)}">
          ${gridLines}
          <line x1="${pad.left}" y1="${zeroY.toFixed(1)}" x2="${w - pad.right}" y2="${zeroY.toFixed(1)}" stroke="var(--border-strong)" stroke-width="1.2" />
          ${barsSvg}
        </svg>
      </div>
      <div class="chart-legend">${legendHtml}</div>
    </div>
  `;

  if (onSelectIndicator) {
    container.querySelectorAll("[data-chart-ind]").forEach((btn) => {
      if (btn.dataset.chartInd) {
        btn.addEventListener("click", () => onSelectIndicator(btn.dataset.chartInd));
      }
    });
  }
}

export function renderCompositionCard(container, { title, caption, items = [], unit = "INR_crore", onSelectIndicator }) {
  const valid = (items || []).filter((it) => it.value !== null && it.value !== undefined && Number(it.value) > 0);
  if (!valid.length) {
    container.innerHTML = `<div class="card chart-card"><h3>${escapeHtml(title)}</h3><p class="muted-note">No breakdown components extracted for this slice.</p></div>`;
    return;
  }

  const total = valid.reduce((acc, it) => acc + Number(it.value), 0);
  const cx = 86, cy = 86, r = 64, circ = 2 * Math.PI * r;
  let offset = 0;

  const segmentsSvg = valid.map((it, idx) => {
    const share = Number(it.value) / total;
    const len = share * circ;
    const seg = `
      <circle cx="${cx}" cy="${cy}" r="${r}" fill="none" stroke="${PALETTE[idx % PALETTE.length]}"
        stroke-width="24" stroke-dasharray="${len.toFixed(2)} ${circ.toFixed(2)}"
        stroke-dashoffset="${(-offset).toFixed(2)}" transform="rotate(-90 ${cx} ${cy})">
        <title>${escapeHtml(it.label)}: ${formatFiscalValue(it.value, unit)} (${(share * 100).toFixed(1)}%)</title>
      </circle>
    `;
    offset += len;
    return seg;
  }).join("");

  const rowsHtml = valid.map((it, idx) => {
    const pct = ((Number(it.value) / total) * 100).toFixed(1);
    const color = PALETTE[idx % PALETTE.length];
    return `
      <div style="display:flex; align-items:center; justify-content:space-between; gap:8px; padding-block:5px; border-block-end:1px solid var(--border)">
        <button type="button" class="link-btn" data-comp-ind="${escapeHtml(it.indicator_id)}" style="color:var(--ink); display:flex; align-items:center; gap:7px; text-align:start">
          <span class="swatch-box" style="background:${color}"></span>
          <span>${escapeHtml(it.label)}</span>
        </button>
        <div class="num" style="font-size:0.82rem; font-weight:700; white-space:nowrap">
          ${formatFiscalValue(it.value, unit)} <span style="color:var(--ink-muted); font-weight:500">(${pct}%)</span>
        </div>
      </div>
    `;
  }).join("");

  container.innerHTML = `
    <div class="card chart-card">
      <h3>${escapeHtml(title)}</h3>
      <p class="chart-caption">${escapeHtml(caption || "Click any component to inspect formula, trends & SFAR page.")}</p>
      <div style="display:grid; grid-template-columns:176px 1fr; gap:16px; align-items:center">
        <svg viewBox="0 0 172 172" style="width:172px; height:172px" role="img" aria-label="${escapeHtml(title)}">
          ${segmentsSvg}
          <text x="${cx}" y="${cy - 4}" text-anchor="middle" fill="var(--ink-muted)" font-size="10">TOTAL</text>
          <text x="${cx}" y="${cy + 14}" text-anchor="middle" fill="var(--ink)" font-weight="700" font-size="12.5">${compactAxisNum(total)} Cr</text>
        </svg>
        <div>${rowsHtml}</div>
      </div>
    </div>
  `;

  if (onSelectIndicator) {
    container.querySelectorAll("[data-comp-ind]").forEach((btn) => {
      btn.addEventListener("click", () => onSelectIndicator(btn.dataset.compInd));
    });
  }
}
