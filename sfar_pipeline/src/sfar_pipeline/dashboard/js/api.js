/** Thin API client and Indian fiscal formatting utilities. */

export function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

const _inFormatter = new Intl.NumberFormat("en-IN", { maximumFractionDigits: 2 });
const _inIntFormatter = new Intl.NumberFormat("en-IN", { maximumFractionDigits: 0 });

export function formatFiscalValue(value, unit = "INR_crore") {
  if (value === null || value === undefined || Number.isNaN(Number(value))) {
    return "—";
  }
  const num = Number(value);
  if (unit === "percent" || unit === "pct") {
    return `${_inFormatter.format(num)}%`;
  }
  if (unit === "INR_crore") {
    const abs = Math.abs(num);
    const formatted = abs >= 1000 ? _inIntFormatter.format(num) : _inFormatter.format(num);
    return `₹ ${formatted} Cr`;
  }
  if (unit === "INR") {
    return `₹ ${_inIntFormatter.format(num)}`;
  }
  return _inFormatter.format(num);
}

export function formatSignedPct(value) {
  if (value === null || value === undefined || Number.isNaN(Number(value))) {
    return "";
  }
  const num = Number(value);
  const sign = num > 0 ? "+" : "";
  return `${sign}${num.toFixed(2)}%`;
}

export function unitLabel(unit) {
  if (unit === "INR_crore") return "₹ Crore";
  if (unit === "percent") return "Per cent (%)";
  if (unit === "INR") return "₹ (Rupees)";
  return unit || "";
}

export function buildPdfCropUrl(reportId, pdfPage, bbox, dpi = 140) {
  if (!reportId || !bbox) return null;
  const y0 = bbox.y0 ?? bbox.top;
  const y1 = bbox.y1 ?? bbox.bottom;
  if (y0 === undefined || y1 === undefined || bbox.x0 === undefined || bbox.x1 === undefined) {
    return null;
  }
  const pg = bbox.page ?? pdfPage ?? 1;
  return `/api/reports/${encodeURIComponent(reportId)}/crop.png?pdf_page=${encodeURIComponent(pg)}&x0=${bbox.x0}&y0=${y0}&x1=${bbox.x1}&y1=${y1}&dpi=${dpi}`;
}

async function fetchJson(url, options = {}) {
  const res = await fetch(url, options);
  if (!res.ok) {
    let msg = `Request failed (${res.status})`;
    try {
      const body = await res.json();
      if (body?.detail) msg = body.detail;
    } catch {
      // ignore non-json body
    }
    throw new Error(msg);
  }
  return res.json();
}

export const api = {
  getMeta: () => fetchJson("/api/meta"),
  reload: () => fetchJson("/api/reload", { method: "POST" }),
  getGeoJson: () => fetchJson("/api/geojson"),
  getOverview: (state = "ALL", fy = "ALL") =>
    fetchJson(`/api/overview?state=${encodeURIComponent(state)}&fy=${encodeURIComponent(fy)}`),
  getPillar: (pillar, state = "ALL", fy = "ALL") =>
    fetchJson(`/api/pillars/${encodeURIComponent(pillar)}?state=${encodeURIComponent(state)}&fy=${encodeURIComponent(fy)}`),
  getIndicator: (indicatorId, state = "ALL", fy = "ALL") =>
    fetchJson(`/api/indicators/${encodeURIComponent(indicatorId)}?state=${encodeURIComponent(state)}&fy=${encodeURIComponent(fy)}`),
  getTable: (tableUid) =>
    fetchJson(`/api/tables/${encodeURIComponent(tableUid)}`),
  getFindings: ({ state = "ALL", fy = "ALL", pillar = "ALL", q = "", goodPracticeOnly = false } = {}) =>
    fetchJson(`/api/findings?state=${encodeURIComponent(state)}&fy=${encodeURIComponent(fy)}&pillar=${encodeURIComponent(pillar)}&q=${encodeURIComponent(q)}&good_practice_only=${goodPracticeOnly}`),
  getRecommendations: ({ state = "ALL", fy = "ALL", pillar = "ALL", recSource = "all", q = "" } = {}) =>
    fetchJson(`/api/recommendations?state=${encodeURIComponent(state)}&fy=${encodeURIComponent(fy)}&pillar=${encodeURIComponent(pillar)}&rec_source=${encodeURIComponent(recSource)}&q=${encodeURIComponent(q)}`),
  getGlossary: (q = "") =>
    fetchJson(`/api/glossary?q=${encodeURIComponent(q)}`),
  getExplorer: (state = "ALL", fy = "ALL") =>
    fetchJson(`/api/explorer?state=${encodeURIComponent(state)}&fy=${encodeURIComponent(fy)}`),
  search: (q, state = "ALL", fy = "ALL") =>
    fetchJson(`/api/search?q=${encodeURIComponent(q)}&state=${encodeURIComponent(state)}&fy=${encodeURIComponent(fy)}`),
};
