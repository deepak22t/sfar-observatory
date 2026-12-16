/** Modular accessible SVG statistical charts (Orange / Black / White, zero external CDN/images). */

import { escapeHtml, formatFiscalValue } from "./api.js";

const PALETTE = [
  "var(--chart-1)",
  "var(--chart-2)",
  "var(--chart-3)",
  "var(--chart-4)",
  "var(--chart-5)",
  "var(--chart-6)",
];

function compactAxisNum(val, unit = "INR_crore") {
  const num = Number(val);
  if (unit === "percent" || unit === "pct") return `${num.toFixed(1)}%`;
  const abs = Math.abs(num);
  if (abs >= 100000) return `${(num / 100000).toFixed(1)}L`;
  if (abs >= 1000) return `${(num / 1000).toFixed(0)}k`;
  return Number.isInteger(num) ? String(num) : num.toFixed(1);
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

  const areaGradId = `sfar-grad-${Math.random().toString(36).slice(2, 8)}`;

  const gridLines = [0, 0.25, 0.5, 0.75, 1].map((t) => {
    const val = minV + t * range;
    const y = yPos(val);
    return `
      <line x1="${pad.left}" y1="${y.toFixed(1)}" x2="${w - pad.right}" y2="${y.toFixed(1)}" stroke="var(--border)" stroke-dasharray="3 3" />
      <text x="${pad.left - 8}" y="${(y + 4).toFixed(1)}" text-anchor="end" fill="var(--ink-muted)" font-size="10.5">${compactAxisNum(val, unit)}</text>
    `;
  }).join("");

  const xLabels = labels.map((lbl, idx) => {
    if (labels.length > 7 && idx % 2 === 1 && idx !== labels.length - 1) return "";
    return `<text x="${xPos(idx).toFixed(1)}" y="${h - 12}" text-anchor="middle" fill="var(--ink-muted)" font-size="10.5">${escapeHtml(lbl)}</text>`;
  }).join("");

  const zeroYVal = minV <= 0 && maxV >= 0 ? yPos(0) : h - pad.bottom;
  const zeroY = minV < 0 && maxV > 0 ? `<line x1="${pad.left}" y1="${zeroYVal.toFixed(1)}" x2="${w - pad.right}" y2="${zeroYVal.toFixed(1)}" stroke="var(--border-strong)" stroke-width="1.2" />` : "";

  const pathsHtml = series.map((s, sIdx) => {
    const color = PALETTE[sIdx % PALETTE.length];
    const pts = s.values
      .map((v, idx) => (v === null || v === undefined ? null : { x: xPos(idx), y: yPos(v), v, fy: labels[idx] }))
      .filter(Boolean);
    if (!pts.length) return "";
    const d = pts.map((p, i) => `${i === 0 ? "M" : "L"}${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(" ");
    const areaD = sIdx === 0 && pts.length >= 2
      ? `<path d="${d} L${pts[pts.length - 1].x.toFixed(1)},${zeroYVal.toFixed(1)} L${pts[0].x.toFixed(1)},${zeroYVal.toFixed(1)} Z" fill="url(#${areaGradId})" />`
      : "";
    const dots = pts.map((p) => `
      <circle cx="${p.x.toFixed(1)}" cy="${p.y.toFixed(1)}" r="3.8" fill="${color}" stroke="var(--surface)" stroke-width="1.5">
        <title>${escapeHtml(s.label)} (${escapeHtml(p.fy)}): ${formatFiscalValue(p.v, unit)}</title>
      </circle>
    `).join("");
    return `${areaD}<path d="${d}" fill="none" stroke="${color}" stroke-width="${sIdx === 0 ? "2.6" : "2.1"}" stroke-linecap="round" stroke-linejoin="round" />${dots}`;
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
      <p class="chart-caption">${escapeHtml(caption || "Hover points for exact SFAR values; click legend label for source evidence.")}</p>
      <div class="chart-svg-wrap">
        <svg viewBox="0 0 ${w} ${h}" width="${w}" height="${h}" preserveAspectRatio="xMidYMid meet" style="display:block; width:100%; height:auto" role="img" aria-label="${escapeHtml(title)}">
          <defs>
            <linearGradient id="${areaGradId}" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stop-color="#ea580c" stop-opacity="0.16" />
              <stop offset="100%" stop-color="#ea580c" stop-opacity="0" />
            </linearGradient>
          </defs>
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
      <text x="${pad.left - 8}" y="${(y + 4).toFixed(1)}" text-anchor="end" fill="var(--ink-muted)" font-size="10.5">${compactAxisNum(val, unit)}</text>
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

export function renderHorizontalBarChart(container, { title, caption, categories = [], series = [], unit = "INR_crore", onSelectIndicator }) {
  if (!categories.length || !series.length) {
    container.innerHTML = `<div class="card chart-card"><h3>${escapeHtml(title)}</h3><p class="muted-note">No records extracted for horizontal ranking.</p></div>`;
    return;
  }

  const allVals = series.flatMap((s) => s.values.filter((v) => v !== null && v !== undefined)).map(Number);
  if (!allVals.length) {
    container.innerHTML = `<div class="card chart-card"><h3>${escapeHtml(title)}</h3><p class="muted-note">No numeric values extracted yet.</p></div>`;
    return;
  }

  const barH = series.length > 1 ? 11 : 16;
  const rowStep = Math.max(28, series.length * (barH + 4) + 12);
  const w = 560;
  const pad = { top: 14, right: 64, bottom: 26, left: 162 };
  const h = pad.top + pad.bottom + categories.length * rowStep;
  const plotW = w - pad.left - pad.right;

  const minV = Math.min(0, ...allVals);
  const maxV = Math.max(0, ...allVals) || 10;
  const range = Math.max(maxV - minV, 1e-6);
  const xPos = (v) => pad.left + ((v - minV) / range) * plotW;
  const zeroX = xPos(0);

  const gridLines = [0, 0.25, 0.5, 0.75, 1].map((t) => {
    const val = minV + t * range;
    const x = xPos(val);
    return `
      <line x1="${x.toFixed(1)}" y1="${pad.top}" x2="${x.toFixed(1)}" y2="${h - pad.bottom}" stroke="var(--border)" stroke-dasharray="3 3" />
      <text x="${x.toFixed(1)}" y="${h - 8}" text-anchor="middle" fill="var(--ink-muted)" font-size="10">${compactAxisNum(val, unit)}</text>
    `;
  }).join("");

  let barsSvg = "";
  categories.forEach((cat, cIdx) => {
    const rowTop = pad.top + cIdx * rowStep + 4;
    const shortCat = cat.length > 26 ? `${cat.slice(0, 24)}…` : cat;
    const labelY = rowTop + (series.length * (barH + 3)) / 2 + 3;
    barsSvg += `<text x="${pad.left - 10}" y="${labelY.toFixed(1)}" text-anchor="end" fill="var(--ink)" font-size="10.5" font-weight="600">${escapeHtml(shortCat)}</text>`;
    series.forEach((s, sIdx) => {
      const v = s.values[cIdx];
      if (v === null || v === undefined) return;
      const num = Number(v);
      const xStart = num >= 0 ? zeroX : xPos(num);
      const barW = Math.max(2, Math.abs(xPos(num) - zeroX));
      const y = rowTop + sIdx * (barH + 3);
      const color = PALETTE[sIdx % PALETTE.length];
      barsSvg += `
        <rect x="${xStart.toFixed(1)}" y="${y.toFixed(1)}" width="${barW.toFixed(1)}" height="${barH}" rx="2.5" fill="${color}">
          <title>${escapeHtml(cat)} — ${escapeHtml(s.label)}: ${formatFiscalValue(num, unit)}</title>
        </rect>
      `;
      if (series.length === 1) {
        barsSvg += `<text x="${(xStart + barW + 6).toFixed(1)}" y="${(y + barH - 4).toFixed(1)}" fill="var(--ink-muted)" font-size="10" font-weight="600">${compactAxisNum(num, unit)}</text>`;
      }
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
      <p class="chart-caption">${escapeHtml(caption || "Extracted SFAR indicator bars; hover for exact printed numbers.")}</p>
      <div class="chart-svg-wrap">
        <svg viewBox="0 0 ${w} ${h}" width="${w}" height="${h}" preserveAspectRatio="xMidYMid meet" style="display:block; width:100%; height:auto" role="img" aria-label="${escapeHtml(title)}">
          ${gridLines}
          <line x1="${zeroX.toFixed(1)}" y1="${pad.top}" x2="${zeroX.toFixed(1)}" y2="${h - pad.bottom}" stroke="var(--border-strong)" stroke-width="1.2" />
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
      <div style="padding-block:5px; border-block-end:1px solid var(--border)">
        <div style="display:flex; align-items:center; justify-content:space-between; gap:8px">
          <button type="button" class="link-btn" data-comp-ind="${escapeHtml(it.indicator_id || "")}" style="color:var(--ink); display:flex; align-items:center; gap:7px; text-align:start">
            <span class="swatch-box" style="background:${color}"></span>
            <span>${escapeHtml(it.label)}</span>
          </button>
          <div class="num" style="font-size:0.8rem; font-weight:700; white-space:nowrap">
            ${formatFiscalValue(it.value, unit)} <span style="color:var(--ink-muted); font-weight:500">(${pct}%)</span>
          </div>
        </div>
        <div class="comp-bar-track"><div class="comp-bar-fill" style="width:${pct}%; background:${color}"></div></div>
      </div>
    `;
  }).join("");

  const centerText = unit === "INR_crore" ? `${compactAxisNum(total, unit)} Cr` : compactAxisNum(total, unit);
  container.innerHTML = `
    <div class="card chart-card">
      <h3>${escapeHtml(title)}</h3>
      <p class="chart-caption">${escapeHtml(caption || "Proportional breakdown from extracted SFAR data; click row for evidence.")}</p>
      <div style="display:grid; grid-template-columns:minmax(140px, 168px) minmax(0, 1fr); gap:14px; align-items:center">
        <svg viewBox="0 0 172 172" style="width:172px; height:172px" role="img" aria-label="${escapeHtml(title)}">
          ${segmentsSvg}
          <text x="${cx}" y="${cy - 4}" text-anchor="middle" fill="var(--ink-muted)" font-size="10">TOTAL</text>
          <text x="${cx}" y="${cy + 14}" text-anchor="middle" fill="var(--ink)" font-weight="700" font-size="12.5">${escapeHtml(centerText)}</text>
        </svg>
        <div>${rowsHtml}</div>
      </div>
    </div>
  `;

  if (onSelectIndicator) {
    container.querySelectorAll("[data-comp-ind]").forEach((btn) => {
      if (btn.dataset.compInd) {
        btn.addEventListener("click", () => onSelectIndicator(btn.dataset.compInd));
      }
    });
  }
}

/* ---------- Shared Accessible Interactive Chart Tooltip ---------- */
function getGlobalTooltipEl() {
  let el = document.getElementById("sfar-chart-tooltip");
  if (!el) {
    el = document.createElement("div");
    el.id = "sfar-chart-tooltip";
    el.className = "chart-tooltip";
    el.setAttribute("role", "tooltip");
    el.hidden = true;
    document.body.appendChild(el);
    document.addEventListener("keydown", (ev) => {
      if (ev.key === "Escape") el.hidden = true;
    });
  }
  return el;
}

export function attachChartTooltips(rootEl) {
  if (!rootEl) return;
  const tip = getGlobalTooltipEl();

  const positionTip = (ev, target) => {
    const pad = 12;
    const rect = tip.getBoundingClientRect();
    let x = ev && ev.clientX ? ev.clientX + 14 : target.getBoundingClientRect().left + target.getBoundingClientRect().width / 2;
    let y = ev && ev.clientY ? ev.clientY - rect.height - 14 : target.getBoundingClientRect().top - rect.height - 10;
    if (x + rect.width + pad > window.innerWidth) x = Math.max(pad, window.innerWidth - rect.width - pad);
    if (x < pad) x = pad;
    if (y < pad) y = (ev && ev.clientY ? ev.clientY + 18 : target.getBoundingClientRect().bottom + 8);
    tip.style.left = `${Math.round(x)}px`;
    tip.style.top = `${Math.round(y)}px`;
  };

  const showTip = (target, ev) => {
    const title = target.dataset.tipTitle || "";
    const val = target.dataset.tipValue || "";
    const meta = target.dataset.tipMeta || "";
    const extra = target.dataset.tipExtra || "";
    if (!title && !val) return;
    tip.innerHTML = `
      <div class="chart-tooltip-title">${escapeHtml(title)}</div>
      ${val ? `<div class="chart-tooltip-val num">${escapeHtml(val)}</div>` : ""}
      ${meta ? `<div class="chart-tooltip-meta">${escapeHtml(meta)}</div>` : ""}
      ${extra ? `<div class="chart-tooltip-extra">${escapeHtml(extra)}</div>` : ""}
    `;
    tip.hidden = false;
    positionTip(ev, target);
  };

  const hideTip = () => {
    tip.hidden = true;
  };

  rootEl.querySelectorAll("[data-tip-title]").forEach((node) => {
    node.addEventListener("pointerenter", (ev) => showTip(node, ev));
    node.addEventListener("pointermove", (ev) => { if (!tip.hidden) positionTip(ev, node); });
    node.addEventListener("pointerleave", hideTip);
    node.addEventListener("focusin", (ev) => showTip(node, ev));
    node.addEventListener("focusout", hideTip);
  });
}

/* ---------- Squarified Nested SVG Treemap (Parent Contains Children) ---------- */
function computeTreemapRects(items, x, y, w, h) {
  const valid = (items || []).filter((it) => Number(it.value) > 0);
  const total = valid.reduce((s, it) => s + Number(it.value), 0);
  if (!valid.length || total <= 0 || w <= 2 || h <= 2) return [];

  // Recursive binary-partition treemap (clean balanced split while preserving descending order)
  const out = [];
  function split(list, rx, ry, rw, rh) {
    if (!list.length) return;
    if (list.length === 1) {
      out.push({ item: list[0], x: rx, y: ry, w: rw, h: rh });
      return;
    }
    const sum = list.reduce((s, it) => s + Number(it.value), 0);
    let half = 0;
    let splitIdx = 1;
    let bestDiff = Infinity;
    for (let i = 1; i < list.length; i++) {
      half += Number(list[i - 1].value);
      const diff = Math.abs(half - sum / 2);
      if (diff < bestDiff) {
        bestDiff = diff;
        splitIdx = i;
      }
    }
    const leftList = list.slice(0, splitIdx);
    const rightList = list.slice(splitIdx);
    const leftSum = leftList.reduce((s, it) => s + Number(it.value), 0);
    const ratio = sum > 0 ? leftSum / sum : 0.5;
    if (rw >= rh) {
      const lw = rw * ratio;
      split(leftList, rx, ry, lw, rh);
      split(rightList, rx + lw, ry, rw - lw, rh);
    } else {
      const lh = rh * ratio;
      split(leftList, rx, ry, rw, lh);
      split(rightList, rx, ry + lh, rw, rh - lh);
    }
  }
  const sorted = [...valid].sort((a, b) => Number(b.value) - Number(a.value));
  split(sorted, x, y, w, h);
  return out;
}

const TREEMAP_CHILD_FILLS = ["#fff7ed", "#ffedd5", "#fed7aa", "#f4f4f5", "#e4e4e7", "#fdba74"];

export function renderNestedTreemap(container, { title, subtitle, items = [], unit = "INR_crore", onSelectIndicator }) {
  const valid = (items || []).filter((it) => Number(it.value) > 0);
  if (!valid.length) {
    container.innerHTML = `<div class="card chart-card"><h3>${escapeHtml(title || "Fiscal Architecture Treemap")}</h3><p class="muted-note">No positive ₹ Crore hierarchy available for treemap.</p></div>`;
    return;
  }

  const W = 920, H = 360;
  const parentRects = computeTreemapRects(valid, 4, 4, W - 8, H - 8);
  const svgParts = [];

  parentRects.forEach((pRect, pIdx) => {
    const p = pRect.item;
    const isDarkHeader = pIdx % 2 === 0;
    const hdrBg = isDarkHeader ? "#111111" : "#c2410c";
    const hdrH = Math.min(26, Math.max(18, pRect.h * 0.16));
    const pad = 4;
    const innerX = pRect.x + pad;
    const innerY = pRect.y + hdrH + pad;
    const innerW = Math.max(0, pRect.w - pad * 2);
    const innerH = Math.max(0, pRect.h - hdrH - pad * 2);

    const pTitleTrunc = pRect.w > 190 ? p.label : (p.label.length > 22 ? `${p.label.slice(0, 20)}..` : p.label);
    const pMeta = `${p.source_ref || "SFAR"}${p.pct_of_gsdp !== null && p.pct_of_gsdp !== undefined ? ` • ${p.pct_of_gsdp}% of GSDP` : ""}`;
    svgParts.push(`
      <g class="tm-parent">
        <rect x="${pRect.x.toFixed(1)}" y="${pRect.y.toFixed(1)}" width="${Math.max(1, pRect.w - 3).toFixed(1)}" height="${Math.max(1, pRect.h - 3).toFixed(1)}"
          rx="6" fill="#ffffff" stroke="${hdrBg}" stroke-width="2" />
        <rect x="${pRect.x.toFixed(1)}" y="${pRect.y.toFixed(1)}" width="${Math.max(1, pRect.w - 3).toFixed(1)}" height="${hdrH.toFixed(1)}"
          rx="5" fill="${hdrBg}" class="tm-clickable"
          tabindex="${p.indicator_id ? "0" : "-1"}" role="button"
          data-ind-id="${escapeHtml(p.indicator_id || "")}"
          data-tip-title="${escapeHtml(p.label)}"
          data-tip-value="${escapeHtml(formatFiscalValue(p.reported_value ?? p.value, unit))}"
          data-tip-meta="${escapeHtml(pMeta)}"
          data-tip-extra="${p.children && p.children.length ? `${p.children.length} nested sub-components` : "Top-level head"}" />
        ${pRect.w > 78 ? `
          <text x="${(pRect.x + 8).toFixed(1)}" y="${(pRect.y + hdrH - 7).toFixed(1)}" fill="#ffffff" font-size="11" font-weight="700" pointer-events="none">
            ${escapeHtml(pTitleTrunc)} ${pRect.w > 240 ? `(${escapeHtml(formatFiscalValue(p.reported_value ?? p.value, unit))})` : ""}
          </text>` : ""}
      </g>
    `);

    const kids = (p.children || []).filter((c) => Number(c.value) > 0);
    if (kids.length && innerW > 20 && innerH > 20) {
      const childRects = computeTreemapRects(kids, innerX, innerY, innerW - 3, innerH - 3);
      childRects.forEach((cRect, cIdx) => {
        const c = cRect.item;
        const fill = c.is_residual ? "#f8fafc" : TREEMAP_CHILD_FILLS[(cIdx + pIdx) % TREEMAP_CHILD_FILLS.length];
        const stroke = c.is_residual ? "#cbd5e1" : "#ea580c";
        const rw = Math.max(1, cRect.w - 3);
        const rh = Math.max(1, cRect.h - 3);
        const shareStr = c.share_of_parent_pct !== null && c.share_of_parent_pct !== undefined
          ? `${c.share_of_parent_pct}% of ${p.label}`
          : `${((Number(c.value) / Number(p.value)) * 100).toFixed(1)}% of ${p.label}`;
        const cMeta = `${shareStr}${c.source_ref ? ` • ${c.source_ref}` : ""}`;
        const showTitle = rw > 72 && rh > 28;
        const showVal = rw > 84 && rh > 44;
        const cNameShort = rw > 155 ? c.label : (c.label.length > 18 ? `${c.label.slice(0, 16)}..` : c.label);

        svgParts.push(`
          <g class="tm-child-group">
            <rect x="${cRect.x.toFixed(1)}" y="${cRect.y.toFixed(1)}" width="${rw.toFixed(1)}" height="${rh.toFixed(1)}"
              rx="4" fill="${fill}" stroke="${stroke}" stroke-width="${c.is_residual ? "1" : "1.25"}"
              ${c.is_residual ? 'stroke-dasharray="4 3"' : ""}
              class="${c.indicator_id ? "tm-clickable" : ""}"
              tabindex="${c.indicator_id ? "0" : "-1"}" role="${c.indicator_id ? "button" : "img"}"
              aria-label="${escapeHtml(`${c.label}: ${formatFiscalValue(c.value, unit)}, ${shareStr}`)}"
              data-ind-id="${escapeHtml(c.indicator_id || "")}"
              data-tip-title="${escapeHtml(c.label)}"
              data-tip-value="${escapeHtml(formatFiscalValue(c.value, unit))}"
              data-tip-meta="${escapeHtml(cMeta)}"
              data-tip-extra="${c.indicator_id ? "Click tile to open CAG analysis & PDF evidence" : "Unclassified sub-head balance inside parent total"}" />
            ${showTitle ? `
              <text x="${(cRect.x + 7).toFixed(1)}" y="${(cRect.y + 16).toFixed(1)}" fill="#111111" font-size="10.5" font-weight="700" pointer-events="none">
                ${escapeHtml(cNameShort)}
              </text>` : ""}
            ${showVal ? `
              <text x="${(cRect.x + 7).toFixed(1)}" y="${(cRect.y + 31).toFixed(1)}" fill="#c2410c" font-size="10" font-weight="600" pointer-events="none">
                ${escapeHtml(compactAxisNum(c.value, unit))} Cr (${c.share_of_parent_pct ?? ((Number(c.value) / Number(p.value)) * 100).toFixed(1)}%)
              </text>` : ""}
          </g>
        `);
      });
    } else if (innerW > 40 && innerH > 32) {
      svgParts.push(`
        <rect x="${innerX.toFixed(1)}" y="${innerY.toFixed(1)}" width="${(innerW - 3).toFixed(1)}" height="${(innerH - 3).toFixed(1)}"
          rx="4" fill="#fff7ed" stroke="#fed7aa" stroke-width="1" class="tm-clickable"
          data-ind-id="${escapeHtml(p.indicator_id || "")}"
          data-tip-title="${escapeHtml(p.label)}"
          data-tip-value="${escapeHtml(formatFiscalValue(p.value, unit))}"
          data-tip-meta="${escapeHtml(pMeta)}" />
        <text x="${(innerX + 10).toFixed(1)}" y="${(innerY + 22).toFixed(1)}" fill="#111111" font-size="11.5" font-weight="700" pointer-events="none">
          ${escapeHtml(formatFiscalValue(p.value, unit))}
        </text>
      `);
    }
  });

  container.innerHTML = `
    <div class="card chart-card" style="grid-column:1 / -1">
      <div style="display:flex; flex-wrap:wrap; justify-content:space-between; align-items:flex-end; gap:8px; margin-block-end:8px">
        <div>
          <h3>${escapeHtml(title)}</h3>
          <p class="chart-caption" style="margin-block-end:0">${escapeHtml(subtitle || "Area-proportional nested containment: every child tile sits directly inside its parent fiscal head. Hover for share %, click any tile for PDF provenance.")}</p>
        </div>
        <div style="display:flex; gap:10px; font-size:0.74rem; color:var(--ink-muted)">
          <span><span class="swatch-box" style="background:#111111; vertical-align:middle"></span> Parent Header</span>
          <span><span class="swatch-box" style="background:#fed7aa; border:1px solid #ea580c; vertical-align:middle"></span> Inside Sub-Component</span>
          <span><span class="swatch-box" style="background:#f8fafc; border:1px dashed #cbd5e1; vertical-align:middle"></span> Residual</span>
        </div>
      </div>
      <div class="chart-svg-wrap">
        <svg viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" role="img" aria-label="${escapeHtml(title)}">
          ${svgParts.join("")}
        </svg>
      </div>
    </div>
  `;
  attachChartTooltips(container);
  if (onSelectIndicator) {
    container.querySelectorAll("[data-ind-id]").forEach((el) => {
      if (el.dataset.indId) {
        el.addEventListener("click", () => onSelectIndicator(el.dataset.indId));
        el.addEventListener("keydown", (ev) => {
          if (ev.key === "Enter" || ev.key === " ") {
            ev.preventDefault();
            onSelectIndicator(el.dataset.indId);
          }
        });
      }
    });
  }
}

/* ---------- Fiscal Bridge Waterfall Chart (Receipts -> Expenditure -> Deficit) ---------- */
export function renderWaterfallChart(container, { title, subtitle, steps = [], unit = "INR_crore", onSelectIndicator }) {
  if (!steps.length) {
    container.innerHTML = "";
    return;
  }
  const W = 580, H = 285;
  const pad = { top: 24, right: 16, bottom: 52, left: 62 };
  const plotW = W - pad.left - pad.right;
  const plotH = H - pad.top - pad.bottom;

  const allPts = steps.flatMap((s) => [Number(s.start || 0), Number(s.end || 0), 0]);
  const rawMin = Math.min(...allPts);
  const rawMax = Math.max(...allPts);
  const yMin = rawMin < 0 ? rawMin * 1.15 : 0;
  const yMax = Math.max(rawMax * 1.12, 1);
  const span = Math.max(yMax - yMin, 1);
  const yOf = (v) => pad.top + ((yMax - v) / span) * plotH;
  const zeroY = yOf(0);

  const gridLines = [];
  for (let i = 0; i <= 4; i++) {
    const val = yMin + (i / 4) * span;
    const gy = yOf(val);
    gridLines.push(`
      <line x1="${pad.left}" y1="${gy.toFixed(1)}" x2="${W - pad.right}" y2="${gy.toFixed(1)}" stroke="var(--gridline)" stroke-width="1" />
      <text x="${pad.left - 8}" y="${(gy + 4).toFixed(1)}" text-anchor="end" fill="var(--ink-muted)" font-size="10.5">${escapeHtml(compactAxisNum(val, unit))}</text>
    `);
  }

  const slotW = plotW / steps.length;
  const barW = Math.min(54, slotW * 0.62);
  const barsSvg = steps.map((st, idx) => {
    const bx = pad.left + idx * slotW + (slotW - barW) / 2;
    const yStart = yOf(st.start);
    const yEnd = yOf(st.end);
    const topY = Math.min(yStart, yEnd);
    const rectH = Math.max(3, Math.abs(yEnd - yStart));
    let fill = "#111111";
    if (st.kind === "outflow") fill = "#ea580c";
    else if (st.kind === "subtotal") fill = "#374151";
    else if (st.kind === "deficit") fill = "#c2410c";

    const nextStep = steps[idx + 1];
    const connector = nextStep
      ? `<line x1="${(bx + barW).toFixed(1)}" y1="${yEnd.toFixed(1)}" x2="${(pad.left + (idx + 1) * slotW + (slotW - barW) / 2).toFixed(1)}" y2="${yEnd.toFixed(1)}" stroke="#9ca3af" stroke-dasharray="3 3" stroke-width="1" />`
      : "";

    const valLabelY = st.delta >= 0 ? topY - 6 : topY + rectH + 12;
    const tipMeta = `${st.source_ref || "SFAR"}${st.reported_deficit !== undefined ? ` • Reported Fiscal Deficit: ${formatFiscalValue(st.reported_deficit, unit)}` : ""}`;

    return `
      ${connector}
      <rect x="${bx.toFixed(1)}" y="${topY.toFixed(1)}" width="${barW.toFixed(1)}" height="${rectH.toFixed(1)}"
        rx="3" fill="${fill}" class="${st.indicator_id ? "tm-clickable" : ""}"
        tabindex="${st.indicator_id ? "0" : "-1"}" role="button"
        aria-label="${escapeHtml(`${st.label}: ${formatFiscalValue(st.delta, unit)}`)}"
        data-ind-id="${escapeHtml(st.indicator_id || "")}"
        data-tip-title="${escapeHtml(st.label)}"
        data-tip-value="${escapeHtml(`${st.delta >= 0 ? "+" : ""}${formatFiscalValue(st.delta, unit)}`)}"
        data-tip-meta="${escapeHtml(tipMeta)}"
        data-tip-extra="${st.indicator_id ? "Click bar for full breakdown & CAG PDF source" : ""}" />
      <text x="${(bx + barW / 2).toFixed(1)}" y="${valLabelY.toFixed(1)}" text-anchor="middle" fill="${st.kind === "outflow" || st.kind === "deficit" ? "#c2410c" : "#111111"}" font-size="9.5" font-weight="700">
        ${st.delta >= 0 ? "+" : ""}${escapeHtml(compactAxisNum(st.delta, unit))}
      </text>
      <text x="${(bx + barW / 2).toFixed(1)}" y="${H - 22}" text-anchor="middle" fill="var(--ink-secondary)" font-size="9.8" font-weight="600">
        ${escapeHtml(st.short_label || st.label)}
      </text>
    `;
  }).join("");

  container.innerHTML = `
    <div class="card chart-card">
      <h3>${escapeHtml(title)}</h3>
      <p class="chart-caption">${escapeHtml(subtitle || "Accounting flow bridge across SFAR Consolidated Fund heads.")}</p>
      <div class="chart-svg-wrap">
        <svg viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" role="img" aria-label="${escapeHtml(title)}">
          ${gridLines.join("")}
          <line x1="${pad.left}" y1="${zeroY.toFixed(1)}" x2="${W - pad.right}" y2="${zeroY.toFixed(1)}" stroke="#111111" stroke-width="1.2" />
          ${barsSvg}
        </svg>
      </div>
      <div class="chart-legend" style="margin-top:8px">
        <span class="legend-item"><span class="legend-swatch" style="background:#111111"></span>Inflows / Resources</span>
        <span class="legend-item"><span class="legend-swatch" style="background:#ea580c"></span>Outflows (Expenditure)</span>
        <span class="legend-item"><span class="legend-swatch" style="background:#c2410c"></span>Net Fiscal Deficit</span>
      </div>
    </div>
  `;
  attachChartTooltips(container);
  if (onSelectIndicator) {
    container.querySelectorAll("[data-ind-id]").forEach((el) => {
      if (el.dataset.indId) {
        el.addEventListener("click", () => onSelectIndicator(el.dataset.indId));
        el.addEventListener("keydown", (ev) => {
          if (ev.key === "Enter" || ev.key === " ") {
            ev.preventDefault();
            onSelectIndicator(el.dataset.indId);
          }
        });
      }
    });
  }
}

/* ---------- Frequency Distribution Histogram with Smoothed Density Overlay ---------- */
export function renderHistogramChart(container, { title, subtitle, bins = [], mean_value, median_value, total_observations, onSelectIndicator }) {
  if (!bins.length) {
    container.innerHTML = "";
    return;
  }
  const W = 560, H = 265;
  const pad = { top: 24, right: 18, bottom: 44, left: 44 };
  const plotW = W - pad.left - pad.right;
  const plotH = H - pad.top - pad.bottom;

  const maxCount = Math.max(...bins.map((b) => Number(b.count || 0)), 1);
  const yMax = Math.ceil(maxCount * 1.18);
  const yOf = (c) => pad.top + ((yMax - c) / yMax) * plotH;

  const gridLines = [];
  for (let i = 0; i <= 4; i++) {
    const val = Math.round((i / 4) * yMax);
    const gy = yOf(val);
    gridLines.push(`
      <line x1="${pad.left}" y1="${gy.toFixed(1)}" x2="${W - pad.right}" y2="${gy.toFixed(1)}" stroke="var(--gridline)" stroke-width="1" />
      <text x="${pad.left - 8}" y="${(gy + 4).toFixed(1)}" text-anchor="end" fill="var(--ink-muted)" font-size="10.5">${val}</text>
    `);
  }

  const binW = plotW / bins.length;
  const midPts = [];
  const barsSvg = bins.map((b, idx) => {
    const bx = pad.left + idx * binW;
    const by = yOf(b.count);
    const bh = Math.max(2, pad.top + plotH - by);
    midPts.push([bx + binW / 2, by]);

    // Highlight negative/under-realised or extreme bins in orange, core positive distribution in charcoal/black
    const isOrangeZone = b.min < 0 || b.max <= 90 || b.min >= 25 || b.min >= 110;
    const fill = isOrangeZone ? "#ea580c" : "#18181b";
    const sampleText = (b.samples || [])
      .map((s) => `${s.state_code} ${s.canonical_name} (${s.fy}: ${s.pct > 0 && b.min < 90 && b.max <= 25 ? `+${s.pct}` : s.pct}%)`)
      .join(" | ");
    const firstInd = b.samples && b.samples.length ? b.samples[0].indicator_id : "";

    return `
      <rect x="${(bx + 0.75).toFixed(1)}" y="${by.toFixed(1)}" width="${Math.max(4, binW - 1.5).toFixed(1)}" height="${bh.toFixed(1)}"
        fill="${fill}" fill-opacity="0.88" stroke="#ffffff" stroke-width="1"
        class="${firstInd ? "tm-clickable" : ""}"
        tabindex="0" role="button"
        aria-label="${escapeHtml(`Bin ${b.label}: ${b.count} observations (${b.share_pct}%)`)}"
        data-ind-id="${escapeHtml(firstInd || "")}"
        data-tip-title="${escapeHtml(`Range ${b.label}`)}"
        data-tip-value="${escapeHtml(`${b.count} observations (${b.share_pct}% of ${total_observations})`)}"
        data-tip-meta="${escapeHtml(sampleText || "No observations in this interval")}"
        data-tip-extra="${firstInd ? "Click bin to inspect top indicator" : ""}" />
      ${b.count > 0 ? `<text x="${(bx + binW / 2).toFixed(1)}" y="${(by - 5).toFixed(1)}" text-anchor="middle" fill="#111111" font-size="10" font-weight="700">${b.count}</text>` : ""}
      <text x="${(bx + binW / 2).toFixed(1)}" y="${H - 18}" text-anchor="middle" fill="var(--ink-secondary)" font-size="9.5" font-weight="600">${escapeHtml(b.label)}</text>
    `;
  }).join("");

  // Smooth density polyline curve across bin midpoints
  let curveD = "";
  if (midPts.length >= 2) {
    curveD = midPts.map((pt, i) => {
      if (i === 0) return `M${pt[0].toFixed(1)},${pt[1].toFixed(1)}`;
      const prev = midPts[i - 1];
      const cx = ((prev[0] + pt[0]) / 2).toFixed(1);
      return `C${cx},${prev[1].toFixed(1)} ${cx},${pt[1].toFixed(1)} ${pt[0].toFixed(1)},${pt[1].toFixed(1)}`;
    }).join(" ");
  }

  container.innerHTML = `
    <div class="card chart-card">
      <div style="display:flex; justify-content:space-between; align-items:flex-start; gap:8px">
        <div>
          <h3>${escapeHtml(title)}</h3>
          <p class="chart-caption">${escapeHtml(subtitle || "")}</p>
        </div>
        <div class="num" style="text-align:right; font-size:0.75rem; white-space:nowrap; color:var(--ink-secondary)">
          <div>Median: <strong style="color:#111111">${median_value}%</strong></div>
          <div>Mean: <strong style="color:#ea580c">${mean_value}%</strong></div>
        </div>
      </div>
      <div class="chart-svg-wrap">
        <svg viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" role="img" aria-label="${escapeHtml(title)}">
          ${gridLines.join("")}
          ${barsSvg}
          ${curveD ? `<path d="${curveD}" fill="none" stroke="#ea580c" stroke-width="2" stroke-dasharray="4 2" pointer-events="none" />` : ""}
          <line x1="${pad.left}" y1="${pad.top + plotH}" x2="${W - pad.right}" y2="${pad.top + plotH}" stroke="#111111" stroke-width="1.2" />
        </svg>
      </div>
    </div>
  `;
  attachChartTooltips(container);
  if (onSelectIndicator) {
    container.querySelectorAll("[data-ind-id]").forEach((el) => {
      if (el.dataset.indId) {
        el.addEventListener("click", () => onSelectIndicator(el.dataset.indId));
      }
    });
  }
}
