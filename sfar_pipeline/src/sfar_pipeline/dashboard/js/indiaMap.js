/** Interactive GeoJSON -> SVG India States & UTs Map component (100% data-driven). */

import { escapeHtml, formatFiscalValue } from "./api.js";

const SVG_NS = "http://www.w3.org/2000/svg";
const METRIC_OPTIONS = [
  { id: "revenue_receipts", label: "Revenue Receipts", unit: "INR_crore" },
  { id: "total_expenditure", label: "Total Expenditure", unit: "INR_crore" },
  { id: "fiscal_deficit_gsdp_pct", label: "Fiscal Deficit (% GSDP)", unit: "percent" },
  { id: "gsdp", label: "GSDP", unit: "INR_crore" },
  { id: "verified_tables", label: "Verified Tables", unit: "count" },
];

function computeProjection(geojson) {
  let minLon = Infinity, maxLon = -Infinity, minLat = Infinity, maxLat = -Infinity;
  const walkCoords = (coords) => {
    if (typeof coords[0] === "number") {
      const [lon, lat] = coords;
      if (lon < minLon) minLon = lon;
      if (lon > maxLon) maxLon = lon;
      if (lat < minLat) minLat = lat;
      if (lat > maxLat) maxLat = lat;
      return;
    }
    for (const child of coords) walkCoords(child);
  };
  for (const feat of geojson.features) {
    walkCoords(feat.geometry.coordinates);
  }

  const centerLatRad = (((minLat + maxLat) / 2) * Math.PI) / 180;
  const cosLat = Math.cos(centerLatRad);
  const width = 540;
  const pad = 16;
  const spanLon = (maxLon - minLon) * cosLat;
  const spanLat = maxLat - minLat;
  const scale = (width - pad * 2) / Math.max(spanLon, 1e-6);
  const height = Math.round(spanLat * scale + pad * 2);

  const project = ([lon, lat]) => [
    Number(((lon - minLon) * cosLat * scale + pad).toFixed(2)),
    Number(((maxLat - lat) * scale + pad).toFixed(2)),
  ];

  const ringToPath = (ring) => {
    if (!ring.length) return "";
    const pts = ring.map(project);
    return `M${pts.map((p) => `${p[0]},${p[1]}`).join("L")}Z`;
  };

  const geometryToPath = (geom) => {
    if (geom.type === "Polygon") {
      return geom.coordinates.map(ringToPath).join("");
    }
    if (geom.type === "MultiPolygon") {
      return geom.coordinates.map((poly) => poly.map(ringToPath).join("")).join("");
    }
    return "";
  };

  return { width, height, geometryToPath };
}

function colorForValue(val, minVal, maxVal) {
  const isDark =
    document.documentElement.dataset.theme === "dark" ||
    (!document.documentElement.dataset.theme && window.matchMedia("(prefers-color-scheme: dark)").matches);
  const denom = Math.max(maxVal - minVal, 1e-6);
  const t =
    val === null || val === undefined || Number.isNaN(val) || maxVal === minVal
      ? 0.65
      : Math.min(1, Math.max(0.2, (val - minVal) / denom));
  if (isDark) {
    const g = Math.round(92 + t * 135);
    return `rgb(${g}, ${g}, ${g + 4})`;
  }
  const g = Math.round(115 - t * 92);
  return `rgb(${g}, ${g}, ${g + 4})`;
}

export function renderIndiaMap(container, {
  geojson,
  mapStates,
  selectedStateCode,
  activeMetricId = "revenue_receipts",
  onSelectState,
  onChangeMetric,
}) {
  const byCode = new Map((mapStates || []).map((s) => [s.state_code.toUpperCase(), s]));
  const metricMeta = METRIC_OPTIONS.find((m) => m.id === activeMetricId) || METRIC_OPTIONS[0];

  const getMetricVal = (st) => {
    if (!st) return null;
    if (activeMetricId === "verified_tables") return st.verified_tables ?? null;
    const raw = st.metrics?.[activeMetricId];
    return raw === null || raw === undefined ? null : Math.abs(Number(raw));
  };

  const vals = [...byCode.values()].map(getMetricVal).filter((v) => v !== null);
  const minVal = vals.length ? Math.min(...vals) : 0;
  const maxVal = vals.length ? Math.max(...vals) : 1;

  const { width, height, geometryToPath } = computeProjection(geojson);

  container.innerHTML = `
    <div class="map-card">
      <div class="map-card-top">
        <div>
          <h2 class="section-title" style="margin:0">India SFAR Coverage Map</h2>
          <p class="section-subtitle">Click any highlighted state to inspect its complete SFAR report</p>
        </div>
        <div class="metric-pills" role="group" aria-label="Map shading metric">
          ${METRIC_OPTIONS.map((m) => `
            <button type="button" class="pill-btn" data-map-metric="${m.id}" aria-pressed="${m.id === activeMetricId}">
              ${escapeHtml(m.label)}
            </button>
          `).join("")}
        </div>
      </div>

      <div class="india-map-stage">
        <svg class="india-map-svg" viewBox="0 0 ${width} ${height}" role="img" aria-label="Interactive map of India showing states with ingested SFAR reports">
          <g class="map-layer"></g>
        </svg>
        <div class="map-tooltip" hidden></div>
      </div>

      <div class="map-legend">
        <div style="display:flex; gap:12px; flex-wrap:wrap; align-items:center">
          <span class="legend-swatch">
            <span class="swatch-box" style="background:var(--ink)"></span>
            <span>Ingested (${byCode.size})</span>
          </span>
          <span class="legend-swatch">
            <span class="swatch-box" style="background:var(--map-inactive); border:1px solid var(--border-strong)"></span>
            <span>Not Ingested</span>
          </span>
        </div>
        ${selectedStateCode && selectedStateCode !== "ALL"
          ? `<button type="button" class="link-btn" data-reset-all-states>Reset to All Ingested States</button>`
          : `<span>Active metric: <strong>${escapeHtml(metricMeta.label)}</strong></span>`
        }
      </div>
    </div>
  `;

  const layer = container.querySelector(".map-layer");
  const tooltip = container.querySelector(".map-tooltip");
  const stage = container.querySelector(".india-map-stage");

  for (const feat of geojson.features) {
    const props = feat.properties || {};
    const code = String(props.state_code || "").toUpperCase();
    const stateData = byCode.get(code);
    const hasData = Boolean(stateData) || Boolean(props.has_data);
    const isSelected = selectedStateCode && selectedStateCode.toUpperCase() === code;

    const path = document.createElementNS(SVG_NS, "path");
    path.setAttribute("d", geometryToPath(feat.geometry));
    path.setAttribute("data-state-code", code);
    path.setAttribute("data-state-name", props.state_name || code);

    const classes = ["state-path", hasData ? "is-available" : "is-unavailable"];
    if (isSelected) classes.push("is-selected");
    path.setAttribute("class", classes.join(" "));

    if (hasData && stateData) {
      const mVal = getMetricVal(stateData);
      path.setAttribute("fill", colorForValue(mVal, minVal, maxVal));
      path.setAttribute("tabindex", "0");
      path.setAttribute("role", "button");
      path.setAttribute("aria-pressed", isSelected ? "true" : "false");
      path.setAttribute(
        "aria-label",
        `${props.state_name}: ${stateData.financial_year} SFAR ingested, click to filter dashboard`
      );
    } else {
      path.setAttribute("aria-disabled", "true");
    }

    const showTip = (clientX, clientY) => {
      const rect = stage.getBoundingClientRect();
      let left = clientX - rect.left + 14;
      let top = clientY - rect.top + 14;
      if (left + 230 > rect.width) left = Math.max(8, rect.width - 245);
      if (top + 120 > rect.height) top = Math.max(8, rect.height - 135);

      if (hasData && stateData) {
        tooltip.innerHTML = `
          <div style="font-weight:700; margin-bottom:4px">${escapeHtml(stateData.state_name)} (${escapeHtml(code)})</div>
          <div style="color:var(--ink-muted); font-size:0.74rem; margin-bottom:6px">
            ${escapeHtml(stateData.report_number || "CAG SFAR")} • FY ${escapeHtml(stateData.financial_year)}
          </div>
          <div style="display:grid; grid-template-columns:1fr auto; gap:3px 10px; font-size:0.76rem">
            <span>Revenue Receipts</span><strong class="num">${formatFiscalValue(stateData.metrics?.revenue_receipts, "INR_crore")}</strong>
            <span>Fiscal Deficit</span><strong class="num">${formatFiscalValue(stateData.metrics?.fiscal_deficit_gsdp_pct, "percent")} GSDP</strong>
            <span>Verified Tables</span><strong class="num">${stateData.verified_tables} / ${stateData.total_tables}</strong>
            <span>Audit Findings</span><strong class="num">${stateData.findings_count}</strong>
          </div>
          <div style="margin-top:6px; color:var(--accent); font-size:0.73rem; font-weight:600">
            ${isSelected ? "Click again to view All States" : "Click to inspect state report →"}
          </div>
        `;
      } else {
        tooltip.innerHTML = `
          <div style="font-weight:700">${escapeHtml(props.state_name || code)}</div>
          <div style="color:var(--ink-muted); font-size:0.75rem; margin-top:3px">
            No SFAR PDF ingested yet.<br/>Run <code>sfar-extract ingest &lt;pdf&gt;</code> to add.
          </div>
        `;
      }
      tooltip.style.left = `${left}px`;
      tooltip.style.top = `${top}px`;
      tooltip.hidden = false;
    };

    path.addEventListener("mousemove", (ev) => showTip(ev.clientX, ev.clientY));
    path.addEventListener("mouseenter", (ev) => showTip(ev.clientX, ev.clientY));
    path.addEventListener("mouseleave", () => {
      tooltip.hidden = true;
    });

    if (hasData) {
      const activate = () => {
        const next = isSelected ? "ALL" : code;
        onSelectState?.(next);
      };
      path.addEventListener("click", activate);
      path.addEventListener("keydown", (ev) => {
        if (ev.key === "Enter" || ev.key === " ") {
          ev.preventDefault();
          activate();
        }
      });
    }

    layer.appendChild(path);
  }

  container.querySelectorAll("[data-map-metric]").forEach((btn) => {
    btn.addEventListener("click", () => onChangeMetric?.(btn.dataset.mapMetric));
  });
  const resetBtn = container.querySelector("[data-reset-all-states]");
  if (resetBtn) {
    resetBtn.addEventListener("click", () => onSelectState?.("ALL"));
  }
}
