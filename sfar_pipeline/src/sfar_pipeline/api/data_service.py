"""Dynamic, zero-hardcoding SFAR data service backing the dashboard API."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

import pymupdf as fitz  # PyMuPDF

from sfar_pipeline.api.indicator_aggregator import (
    IndicatorObservation,
    PILLAR_ORDER,
    ReconstructedTable,
    extract_indicator_observations,
    get_pillar_definitions,
    reconstruct_table,
)
from sfar_pipeline.catalogue import SFARCatalogue
from sfar_pipeline.config import PipelineConfig

_HEADLINE_INDICATOR_IDS: list[str] = [
    "SFAR.MACRO.GSDP",
    "SFAR.REC.REV.TOTAL",
    "SFAR.REC.REV.OWN_TAX",
    "SFAR.EXP.TOTAL",
    "SFAR.EXP.REV.TOTAL",
    "SFAR.EXP.CAP.OUTLAY",
    "SFAR.DEF.REVENUE",
    "SFAR.DEF.FISCAL",
    "SFAR.DEBT.OUTSTANDING_TOTAL",
    "SFAR.EXP.REV.COMMITTED",
]

_RECEIPT_COMPOSITION_IDS: list[str] = [
    "SFAR.REC.REV.OWN_TAX",
    "SFAR.REC.REV.OWN_NON_TAX",
    "SFAR.REC.REV.UNION_SHARE",
    "SFAR.REC.REV.GOI_GRANTS",
]

_EXPENSE_COMPOSITION_IDS: list[str] = [
    "SFAR.EXP.REV.SALARIES",
    "SFAR.EXP.REV.PENSIONS",
    "SFAR.EXP.REV.INTEREST",
    "SFAR.EXP.REV.SUBSIDIES",
    "SFAR.EXP.CAP.OUTLAY",
]

_PILLAR_KEYWORD_HINTS: dict[str, tuple[str, ...]] = {
    "RECEIPTS": ("receipt", "tax revenue", "own tax", "non-tax", "sgst", "gst", "excise", "stamp", "grants-in-aid", "union tax", "outstanding dues"),
    "EXPENDITURE": ("expenditure", "outlay", "committed", "salar", "pension", "subsid", "social sector", "economic sector", "off-budget", "metering", "discom", "power sector", "spse"),
    "DEFICIT_DEBT": ("deficit", "debt", "borrowing", "frbm", "guarantee", "liability", "liabilities", "fiscal indicator", "reserve fund", "maturity", "overdraft", "cash balance", "8673", "public account"),
    "BUDGET_CONTROL": ("appropriation", "grant", "supplementary", "savings", "excess", "surrender", "re-appropriation", "budget", "contingency", "charged", "voted", "disbursement", "provision"),
    "ACCOUNT_QUALITY": ("ac bill", "dc bill", "utilisation", "uc", "pd account", "personal deposit", "suspense", "remittance", "reconcil", "sna", "disclosure", "treasury", "quality of accounts", "public ledger", "pla"),
    "OVERVIEW": ("demograph", "gsdp", "gdp", "per capita", "macro", "snapshot", "assets and liabilities"),
}


_REC_CUES = (
    "should",
    "may consider",
    "must ensure",
    "needs to",
    "need to",
    "ought to",
    "recommended",
    "avoid",
    "expedite",
    "ensure",
    "review",
    "rationalize",
    "strengthen",
    "formulate",
    "mobiliz",
)


def _trim_chapter_bleed(text: str) -> str:
    """Stop recommendation/conclusion blobs cleanly on word boundaries when crossing chapters or tables."""
    s = " ".join((text or "").split()).strip()
    low = f" {s.lower()}"
    cut_markers = (
        " chapter-",
        " chapter i",
        " chapter ii",
        " chapter iii",
        " chapter iv",
        " chapter v",
        " chapter 1",
        " chapter 2",
        " chapter 3",
        " chapter 4",
        " chapter 5",
        " appendix ",
        " 3 financial ",
        " 4 quality ",
        " 2 budget",
        " 3.1 ",
        " 4.1 ",
        " 2.1 ",
        " table ",
    )
    earliest = len(s)
    for m in cut_markers:
        idx = low.find(m, 60)
        if 60 <= idx < earliest:
            earliest = idx - 1  # adjust for leading space in low
    return s[:earliest].strip()


def _strip_rec_prefix(s: str) -> str:
    out = s.strip("•➢ \t\n")
    for _ in range(4):
        parts = out.split(" ", 1)
        if len(parts) < 2:
            break
        head = parts[0].strip("().:-")
        if (
            head.lower() in {"no", "recommendation", "recommendations", "a", "b", "c", "d"}
            or head.lower() in {"i", "ii", "iii", "iv", "v", "vi", "vii", "viii"}
            or (len(head) <= 7 and all(ch.isdigit() or ch == "." for ch in head))
        ):
            out = parts[1].strip()
        else:
            break
    return out


def _strip_leading_source_noise(s: str) -> str:
    """Strip chart-axis/caption 'Source: Office of ...' or broken 'crore. ' lead-in fragments."""
    low = s.lower()
    src_idx = low.find("source:")
    if 0 <= src_idx <= 80:
        # Advance to the first capitalized clause after common Source attribution words
        after = s[src_idx + 7 :].strip()
        for cue in ("Since ", "The ", "State ", "Government ", "In ", "Accordingly", "However", "Cleaning ", "PD ", "To ", "All ", "Department"):
            pos = after.find(cue)
            if 0 <= pos <= 95:
                s = after[pos:].strip()
                break
    # Strip broken lowercase unit prefix like 'crore. In view of...'
    if s and s[0].islower():
        dot_pos = s.find(". ")
        if 0 < dot_pos <= 28:
            s = s[dot_pos + 2 :].strip()
    return s


def _clean_rec_text(raw_text: str) -> Optional[str]:
    """Validate and trim a single concise recommendation string (no chapter walls or table numbers)."""
    s = _strip_leading_source_noise(_strip_rec_prefix(raw_text))
    low = s.lower()
    if len(s) < 28 or low.startswith(("no. source:", "source:", "table ", "chart ", "appendix ", "chapter ", "chapter-", "this chapter")):
        return None
    if "list of major and minor heads" in low[:90] or "this chapter reviews" in low[:120]:
        return None
    tokens = s.split()
    alpha_words = sum(1 for t in tokens if sum(c.isalpha() for c in t) >= 2)
    digit_toks = sum(1 for t in tokens if any(c.isdigit() for c in t))
    if alpha_words < 5 or (digit_toks / max(len(tokens), 1)) > 0.25:
        return None
    return s


def _split_clean_recommendations(r: _ReportIndex, rec: dict[str, Any]) -> list[dict[str, Any]]:
    """Expand multi-bullet or chapter-bleeding recommendations into concise individual action items."""
    trimmed = _trim_chapter_bleed(rec.get("rec_text", ""))
    if not trimmed:
        return []

    marked = trimmed.replace("", "\n• ").replace("➢", "\n• ").replace("", "\n• ")
    for marker in (" (i) ", " (ii) ", " (iii) ", " (iv) ", " (v) ", " (vi) ", " i. ", " ii. ", " iii. ", " iv. ", " v. ", " vi. "):
        marked = marked.replace(marker, "\n• ")
    # Also split inline numbered bullets ' 2. ' or ' 2 Government...'
    for d in (" 2. ", " 3. ", " 4. ", " 5. ", " 6. "):
        marked = marked.replace(d, "\n• ")
    for d in (" 2 ", " 3 ", " 4 ", " 5 ", " 6 "):
        for starter in ("Government", "The ", "State ", "An ", "In "):
            marked = marked.replace(f"{d}{starter}", f"\n• {starter}")

    chunks = [c.strip() for c in marked.split("\n• ") if c.strip()]
    out: list[dict[str, Any]] = []
    seen_texts: set[str] = set()
    for c_idx, chunk in enumerate(chunks):
        # If single chunk is still long (> 420 chars), break out individual actionable sentences
        candidates = [chunk]
        if len(chunk) > 420:
            sents = [s.strip() for s in chunk.split(". ") if len(s.strip()) > 25]
            picked = [s + ("." if not s.endswith(".") else "") for s in sents if any(cue in s.lower() for cue in _REC_CUES)]
            candidates = picked[:4] if picked else [chunk[:380].rsplit(" ", 1)[0] + "…"]

        for cand in candidates:
            cleaned = _clean_rec_text(cand)
            if not cleaned:
                continue
            if len(cleaned) > 420:
                cleaned = cleaned[:415].rsplit(" ", 1)[0].rstrip(",;") + "…"
            dedup_key = cleaned[:80].lower()
            if dedup_key in seen_texts:
                continue
            seen_texts.add(dedup_key)
            out.append(
                {
                    "report_id": r.report_id,
                    "state_code": r.state_code,
                    "state_name": r.state_name,
                    "financial_year": r.financial_year,
                    "report_number": r.metadata.get("report_number"),
                    **rec,
                    "rec_id": f"{rec.get('rec_id', 'REC')}_{c_idx}" if len(candidates) > 1 or len(chunks) > 1 else rec.get("rec_id"),
                    "rec_text": cleaned,
                }
            )
    return out


def _extract_conclusions(
    reps: list[_ReportIndex],
    pillar_filter: Optional[str] = None,
) -> list[dict[str, Any]]:
    """Extract clean CAG Chapter Conclusions with concise summary bullet points."""
    out: list[dict[str, Any]] = []
    for r in reps:
        for f in r.bundle.get("findings", []):
            title_low = (f.get("title") or "").lower()
            if "conclusion" not in title_low:
                continue
            if pillar_filter and f.get("pillar") != pillar_filter:
                continue
            raw_obs = _trim_chapter_bleed(f.get("observation_text", ""))
            if not raw_obs:
                continue
            for stop_word in ("Recommendations", "Recommendation", "3.7 ", "2.9 ", "1.8 "):
                s_idx = raw_obs.find(stop_word, 80)
                if s_idx > 80:
                    raw_obs = raw_obs[:s_idx].strip()

            marked = raw_obs.replace("", "\n• ").replace("•", "\n• ")
            pts = [ _strip_rec_prefix(p) for p in marked.split("\n• ") if len(p.strip()) > 30 ]
            if len(pts) <= 1:
                # Split cleanly into first 3 concise sentences
                sents = [s.strip() + ("." if not s.strip().endswith(".") else "") for s in raw_obs.split(". ") if len(s.strip()) > 35]
                pts = sents[:3]
            clean_pts = [
                (p[:260].rsplit(" ", 1)[0] + "…" if len(p) > 265 else p)
                for p in pts[:6]
                if _clean_rec_text(p) or len(p) >= 40
            ]
            if not clean_pts:
                continue
            out.append(
                {
                    "conclusion_id": f.get("finding_id"),
                    "report_id": r.report_id,
                    "state_code": r.state_code,
                    "state_name": r.state_name,
                    "financial_year": r.financial_year,
                    "chapter_no": f.get("chapter_no"),
                    "section_no": f.get("section_no"),
                    "pillar": f.get("pillar"),
                    "title": f"Ch. {f.get('chapter_no')} Conclusion",
                    "summary_points": clean_pts,
                    "linked_indicators": f.get("linked_indicators") or [],
                    "provenance": f.get("provenance"),
                }
            )
    return out


def _parse_float_simple(text: str) -> Optional[float]:
    clean = (text or "").replace(",", "").replace("%", "").replace("₹", "").strip()
    if not clean:
        return None
    try:
        return float(clean)
    except ValueError:
        return None


def _infer_pillar_from_text(text: str, default_pillar: str = "OVERVIEW") -> str:
    low = text.lower()
    for pillar, kws in _PILLAR_KEYWORD_HINTS.items():
        if any(k in low for k in kws):
            return pillar
    return default_pillar


def _obs_to_dict(obs: IndicatorObservation, include_series: bool = True) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "report_id": obs.report_id,
        "state_code": obs.state_code,
        "state_or_ut": obs.state_or_ut,
        "financial_year": obs.financial_year,
        "indicator_id": obs.indicator_id,
        "canonical_name": obs.canonical_name,
        "pillar": obs.pillar,
        "unit": obs.unit,
        "unit_as_printed": obs.unit_as_printed,
        "raw_label": obs.raw_label,
        "match_method": obs.match_method,
        "confidence": obs.confidence,
        "validation_status": obs.validation_status,
        "table_uid": obs.table_uid,
        "table_id_printed": obs.table_id_printed,
        "caption": obs.caption,
        "chapter_no": obs.chapter_no,
        "section_no": obs.section_no,
        "pdf_page": obs.pdf_page,
        "printed_page": obs.printed_page,
        "bbox": obs.bbox,
        "source_line": obs.source_line,
        "footnotes": obs.footnotes,
        "latest_actual": obs.latest_actual,
        "prev_actual": obs.prev_actual,
        "latest_be": obs.latest_be,
        "latest_re": obs.latest_re,
        "pct_of_be": obs.pct_of_be,
        "pct_of_gsdp": obs.pct_of_gsdp,
        "yoy_pct": obs.yoy_pct,
        "cagr_pct": obs.cagr_pct,
    }
    if include_series:
        payload["series"] = obs.series
    return payload


class _ReportIndex:
    """In-memory normalized index for a single ingested SFAR report bundle."""

    def __init__(self, bundle_path: Path, bundle: dict[str, Any], catalogue: SFARCatalogue) -> None:
        self.bundle_path = bundle_path
        self.mtime_ns = bundle_path.stat().st_mtime_ns
        self.bundle = bundle
        self.metadata: dict[str, Any] = bundle["metadata"]
        self.profile: dict[str, Any] = bundle["profile"]
        self.report_id: str = self.metadata["report_id"]
        self.state_code: str = self.metadata["state_code"]
        self.state_name: str = self.metadata["state_or_ut"]
        self.financial_year: str = self.metadata["financial_year"]

        self.reconstructed_tables: list[ReconstructedTable] = [
            reconstruct_table(t, catalogue) for t in bundle.get("tables", [])
        ]
        self.tables_by_uid: dict[str, ReconstructedTable] = {
            t.table_uid: t for t in self.reconstructed_tables
        }
        self.best_indicators, self.all_provenances = extract_indicator_observations(
            bundle, self.reconstructed_tables, catalogue
        )

        # Assign every table a primary pillar dynamically via matched rows -> caption -> row-label scan -> chapter
        schema_ver = str(self.metadata.get("schema_version") or "3ch")
        self.table_pillar: dict[str, str] = {}
        for t in self.reconstructed_tables:
            counts: dict[str, int] = {}
            for r in t.rows:
                m = r.get("match")
                if m:
                    counts[m["pillar"]] = counts.get(m["pillar"], 0) + 1
            if counts:
                pillar = max(counts.items(), key=lambda kv: kv[1])[0]
            else:
                cap_guess = _infer_pillar_from_text(t.caption, "")
                if cap_guess:
                    pillar = cap_guess
                else:
                    row_blob = " ".join(r.get("label", "") for r in t.rows[:10])
                    row_guess = _infer_pillar_from_text(row_blob, "")
                    if row_guess:
                        pillar = row_guess
                    else:
                        eff_chap = t.chapter_no
                        if not eff_chap and t.table_id_printed:
                            tok = t.table_id_printed.split()[-1]
                            if "." in tok:
                                eff_chap = tok.split(".")[0]
                        if schema_ver == "5ch":
                            pillar = {"2": "EXPENDITURE", "3": "BUDGET_CONTROL", "4": "ACCOUNT_QUALITY", "5": "EXPENDITURE"}.get(eff_chap or "", "OVERVIEW")
                        else:
                            pillar = {"2": "BUDGET_CONTROL", "3": "ACCOUNT_QUALITY"}.get(eff_chap or "", "OVERVIEW")
                        if pillar == "OVERVIEW" and t.pdf_pages:
                            tpage = t.pdf_pages[0]
                            nearest = [
                                f for f in bundle.get("findings", [])
                                if (f.get("provenance") or {}).get("pdf_page", 99999) <= tpage
                            ]
                            if nearest:
                                pillar = nearest[-1].get("pillar") or "OVERVIEW"
            self.table_pillar[t.table_uid] = pillar

        # Assign every chart a pillar dynamically
        self.chart_pillar: dict[str, str] = {}
        for ch in bundle.get("charts", []):
            default_p = _infer_pillar_from_text(ch.get("caption") or "", "OVERVIEW")
            self.chart_pillar[ch["chart_uid"]] = default_p


class SFARDataService:
    """Discovers and queries all ingested SFAR reports and the seed catalogue."""

    def __init__(self, config: Optional[PipelineConfig] = None, geojson_path: Optional[Path] = None) -> None:
        self.config = config or PipelineConfig.default()
        self.catalogue = SFARCatalogue(self.config.catalogue_dir)
        self.geojson_path = geojson_path or (
            Path(__file__).resolve().parent.parent / "dashboard" / "assets" / "india_states.geojson"
        )
        self._reports: dict[str, _ReportIndex] = {}
        self._geojson_cache: Optional[dict[str, Any]] = None
        self.refresh()

    def refresh(self) -> None:
        """Scan output_dir dynamically for new or updated report_bundle.json files."""
        output_dir = self.config.output_dir
        if not output_dir.exists():
            self._reports.clear()
            return

        discovered: dict[str, Path] = {}
        for bundle_path in sorted(output_dir.glob("*/report_bundle.json")):
            discovered[bundle_path.parent.name] = bundle_path

        # Evict deleted reports
        for rid in list(self._reports.keys()):
            if rid not in discovered:
                del self._reports[rid]

        # Load new or modified reports
        for rid, bpath in discovered.items():
            mtime = bpath.stat().st_mtime_ns
            existing = self._reports.get(rid)
            if existing is not None and existing.mtime_ns == mtime:
                continue
            bundle = json.loads(bpath.read_text(encoding="utf-8"))
            self._reports[bundle["metadata"]["report_id"]] = _ReportIndex(bpath, bundle, self.catalogue)

    def get_geojson(self) -> dict[str, Any]:
        """Return India States/UTs GeoJSON enriched dynamically with current ingestion status."""
        self.refresh()
        if self._geojson_cache is None:
            self._geojson_cache = json.loads(self.geojson_path.read_text(encoding="utf-8"))

        state_summary: dict[str, list[_ReportIndex]] = {}
        for idx in self._reports.values():
            state_summary.setdefault(idx.state_code.upper(), []).append(idx)

        enriched_features = []
        for feat in self._geojson_cache.get("features", []):
            props = dict(feat.get("properties", {}))
            code = str(props.get("state_code", "")).upper()
            reps = sorted(state_summary.get(code, []), key=lambda r: r.financial_year, reverse=True)
            props["has_data"] = len(reps) > 0
            props["available_years"] = [r.financial_year for r in reps]
            props["latest_report_id"] = reps[0].report_id if reps else None
            props["report_count"] = len(reps)
            enriched_features.append(
                {
                    "type": "Feature",
                    "properties": props,
                    "geometry": feat["geometry"],
                }
            )
        return {"type": "FeatureCollection", "features": enriched_features}

    def _select_reports(
        self,
        state_code: Optional[str] = None,
        fy: Optional[str] = None,
    ) -> list[_ReportIndex]:
        """Resolve report(s) for optional state_code ('ALL' or code) and optional financial year."""
        self.refresh()
        reps = list(self._reports.values())
        if state_code and state_code.upper() != "ALL":
            code = state_code.upper()
            reps = [r for r in reps if r.state_code.upper() == code]

        if fy and fy.upper() != "ALL":
            filtered = [r for r in reps if r.financial_year == fy]
            if filtered:
                reps = filtered

        # If multiple years per state exist and fy isn't pinned, keep sorted by state then newest FY
        reps.sort(key=lambda r: (r.state_name, r.financial_year), reverse=False)
        return reps

    def _pick_latest_per_state(self, reps: list[_ReportIndex], fy: Optional[str]) -> list[_ReportIndex]:
        if fy and fy.upper() != "ALL":
            exact = [r for r in reps if r.financial_year == fy]
            if exact:
                return sorted(exact, key=lambda r: r.state_name)
        latest: dict[str, _ReportIndex] = {}
        for r in reps:
            cur = latest.get(r.state_code)
            if cur is None or r.financial_year > cur.financial_year:
                latest[r.state_code] = r
        return sorted(latest.values(), key=lambda r: r.state_name)

    def get_meta(self) -> dict[str, Any]:
        """Return all available states, FYs, pillars, and catalogue counts dynamically."""
        self.refresh()
        by_state: dict[str, dict[str, Any]] = {}
        all_fys: set[str] = set()
        for r in self._reports.values():
            all_fys.add(r.financial_year)
            entry = by_state.setdefault(
                r.state_code,
                {
                    "state_code": r.state_code,
                    "state_name": r.state_name,
                    "years": [],
                    "reports": [],
                },
            )
            entry["years"].append(r.financial_year)
            entry["reports"].append(
                {
                    "report_id": r.report_id,
                    "financial_year": r.financial_year,
                    "report_number": r.metadata.get("report_number"),
                    "schema_version": r.metadata.get("schema_version"),
                    "total_pages": r.metadata.get("total_pages"),
                    "validation_summary": r.bundle.get("validation_summary"),
                }
            )
        states = sorted(by_state.values(), key=lambda s: s["state_name"])
        for s in states:
            s["years"] = sorted(set(s["years"]), reverse=True)
            s["latest_fy"] = s["years"][0] if s["years"] else None

        years_sorted = sorted(all_fys, reverse=True)
        return {
            "states": states,
            "financial_years": years_sorted,
            "default_fy": years_sorted[0] if years_sorted else None,
            "pillars": get_pillar_definitions(),
            "indicator_names": {iid: row["canonical_name"] for iid, row in self.catalogue.indicators.items()},
            "catalogue_stats": {
                "indicators_count": len(self.catalogue.indicators),
                "glossary_count": len(self.catalogue.glossary),
                "math_rules_count": len(self.catalogue.math_rules),
                "reports_ingested": len(self._reports),
            },
        }

    def _clean_toc_entries(self, r: _ReportIndex) -> list[dict[str, Any]]:
        """Filter raw PDF filename/hash bookmarks and fall back to extracted section headings if needed."""
        raw_toc = r.bundle.get("toc", [])
        clean = [
            t
            for t in raw_toc
            if t.get("title")
            and not t["title"].lower().strip().endswith(".pdf")
            and not (len(t["title"].strip()) >= 32 and all(ch in "0123456789abcdefABCDEF" for ch in t["title"].strip()))
        ]
        if clean:
            return clean
        # Fallback: derive clean chapter/section jump points from extracted tables/findings
        derived: list[dict[str, Any]] = []
        seen_ch: set[str] = set()
        for f in r.bundle.get("findings", []):
            ch = str(f.get("chapter_no") or "")
            sec = str(f.get("section_no") or "")
            key = sec or ch
            if key and key not in seen_ch and f.get("provenance", {}).get("pdf_page"):
                seen_ch.add(key)
                derived.append(
                    {
                        "level": 1 if "." not in sec else 2,
                        "section_code": sec or f"Ch.{ch}",
                        "title": f.get("title") or f"Section {key}",
                        "printed_page": f["provenance"].get("printed_page"),
                        "pdf_page": f["provenance"]["pdf_page"],
                        "source": "derived_section",
                    }
                )
        return derived[:12]

    def _extract_state_economy_profile(self, r: _ReportIndex) -> dict[str, Any]:
        """Build state economic contribution to India's economy + Ch.1 demographic profile."""
        bi = r.best_indicators
        gsdp = bi.get("SFAR.MACRO.GSDP")
        india_gdp = bi.get("SFAR.MACRO.INDIA_GDP")
        share_pct = bi.get("SFAR.MACRO.GSDP_SHARE_INDIA_PCT")
        gsdp_g = bi.get("SFAR.MACRO.GSDP_GROWTH")
        india_g = bi.get("SFAR.MACRO.INDIA_GDP_GROWTH")
        pci = bi.get("SFAR.MACRO.PCI")
        india_pci = bi.get("SFAR.MACRO.INDIA_PCI")
        gsva = bi.get("SFAR.MACRO.GSVA_TOTAL")

        pci_mult = None
        if pci and india_pci and pci.latest_actual and india_pci.latest_actual and india_pci.latest_actual > 0:
            pci_mult = round(pci.latest_actual / india_pci.latest_actual, 2)

        # Extract State vs All-India socio-demographic indicators from Table 1.1 / Appendix 1.1
        demographics: list[dict[str, Any]] = []
        seen_demo: set[str] = set()
        demo_keys = (
            ("urban population", "Urban Population", "%"),
            ("literacy", "Literacy Rate", "%"),
            ("poverty line", "Below Poverty / MPI Poverty", "%"),
            ("infant mortality", "Infant Mortality Rate", "/1,000 births"),
            ("life expectancy", "Life Expectancy at Birth", "yrs"),
            ("sex ratio", "Sex Ratio", "/1,000 males"),
            ("population density", "Population Density", "per sq.km"),
        )
        for tbl in r.reconstructed_tables:
            cap_low = tbl.caption.lower()
            if "demographic" not in cap_low and (tbl.table_id_printed or "").lower() != "appendix 1.1":
                continue
            for row in tbl.rows:
                lbl_low = row["label"].lower()
                for substr, display_lbl, unit_hint in demo_keys:
                    if substr in lbl_low and display_lbl not in seen_demo:
                        vals = [v for _, v in sorted(row["numeric_by_col"].items())]
                        if not vals:
                            continue
                        seen_demo.add(display_lbl)
                        demographics.append(
                            {
                                "label": display_lbl,
                                "state_value": vals[0],
                                "india_value": vals[1] if len(vals) >= 2 else None,
                                "unit_hint": unit_hint,
                                "table_uid": tbl.table_uid,
                                "pdf_page": tbl.pdf_pages[0] if tbl.pdf_pages else 1,
                            }
                        )

        return {
            "state_code": r.state_code,
            "state_name": r.state_name,
            "financial_year": r.financial_year,
            "gsdp": _obs_to_dict(gsdp, include_series=False) if gsdp else None,
            "india_gdp": _obs_to_dict(india_gdp, include_series=False) if india_gdp else None,
            "share_in_india_gdp_pct": _obs_to_dict(share_pct, include_series=False) if share_pct else None,
            "gsdp_growth": _obs_to_dict(gsdp_g, include_series=False) if gsdp_g else None,
            "india_gdp_growth": _obs_to_dict(india_g, include_series=False) if india_g else None,
            "state_pci": _obs_to_dict(pci, include_series=False) if pci else None,
            "india_pci": _obs_to_dict(india_pci, include_series=False) if india_pci else None,
            "pci_multiple": pci_mult,
            "gsva": _obs_to_dict(gsva, include_series=False) if gsva else None,
            "demographics": demographics,
        }

    def _build_hierarchy_tree(
        self,
        reps: list[_ReportIndex],
        pillar_filter: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        """Build Level 1 -> Level 2 -> Level 3+ nested fiscal hierarchy directly from canonical taxonomy."""
        nodes_by_id: dict[str, dict[str, Any]] = {}
        ordered_ids: list[str] = []

        for ind_id, cat_row in self.catalogue.indicators.items():
            if pillar_filter and cat_row["pillar"] != pillar_filter:
                continue
            obs_list = [r.best_indicators[ind_id] for r in reps if ind_id in r.best_indicators]
            if not obs_list:
                continue
            primary = obs_list[0]
            if len(reps) > 1 and cat_row["unit"] == "INR_crore":
                vals = [o.latest_actual for o in obs_list if o.latest_actual is not None]
                display_val = round(sum(vals), 2) if vals else None
            elif len(reps) > 1 and cat_row["unit"] == "percent":
                vals = [o.latest_actual for o in obs_list if o.latest_actual is not None]
                display_val = round(sum(vals) / len(vals), 2) if vals else None
            else:
                display_val = primary.latest_actual

            src_ref = f"{primary.table_id_printed or 'SFAR'} • p.{primary.printed_page or primary.pdf_page}"
            nodes_by_id[ind_id] = {
                "indicator_id": ind_id,
                "canonical_name": cat_row["canonical_name"],
                "pillar": cat_row["pillar"],
                "parent_id": cat_row.get("parent_id") or None,
                "hierarchy_level": int(cat_row.get("hierarchy_level") or 1),
                "unit": cat_row["unit"],
                "plain_english_summary": cat_row["plain_english_summary"],
                "latest_actual": display_val,
                "yoy_pct": primary.yoy_pct if len(reps) == 1 else None,
                "pct_of_gsdp": primary.pct_of_gsdp if len(reps) == 1 else None,
                "latest_be": primary.latest_be if len(reps) == 1 else None,
                "pct_of_be": primary.pct_of_be if len(reps) == 1 else None,
                "share_of_parent_pct": None,
                "source_ref": src_ref,
                "report_id": primary.report_id,
                "pdf_page": primary.pdf_page,
                "table_uid": primary.table_uid,
                "bbox": primary.bbox,
                "state_comparisons": (
                    [
                        {
                            "state_code": o.state_code,
                            "state_or_ut": o.state_or_ut,
                            "value": o.latest_actual,
                            "pct_of_gsdp": o.pct_of_gsdp,
                            "report_id": o.report_id,
                            "pdf_page": o.pdf_page,
                        }
                        for o in sorted(obs_list, key=lambda x: abs(x.latest_actual or 0), reverse=True)
                    ]
                    if len(reps) > 1
                    else []
                ),
                "children": [],
            }
            ordered_ids.append(ind_id)

        roots: list[dict[str, Any]] = []
        for ind_id in ordered_ids:
            node = nodes_by_id[ind_id]
            pid = node.get("parent_id")
            visited = {ind_id}
            while pid and pid not in nodes_by_id and pid not in visited:
                visited.add(pid)
                cat_parent = self.catalogue.indicators.get(pid)
                pid = (cat_parent.get("parent_id") or None) if cat_parent else None
            if pid and pid in nodes_by_id and pid != ind_id:
                parent_node = nodes_by_id[pid]
                if (
                    parent_node["unit"] == "INR_crore"
                    and node["unit"] == "INR_crore"
                    and parent_node["latest_actual"] not in (None, 0)
                    and node["latest_actual"] is not None
                ):
                    node["share_of_parent_pct"] = round(
                        min(100.0, (abs(node["latest_actual"]) / abs(parent_node["latest_actual"])) * 100.0),
                        1,
                    )
                parent_node["children"].append(node)
            else:
                roots.append(node)
        for node in nodes_by_id.values():
            node["children"].sort(key=lambda ch: abs(ch.get("latest_actual") or 0), reverse=True)
        roots.sort(key=lambda n: (len(n["children"]) == 0, -abs(n.get("latest_actual") or 0)))
        return roots

    def _build_treemap_hierarchy(
        self,
        hierarchy_tree: list[dict[str, Any]],
        title: str,
    ) -> Optional[dict[str, Any]]:
        """Build geometric nested containment nodes (INR_crore positive flows) for SVG squarified treemap."""
        def _convert(node: dict[str, Any], exclude_ids: Optional[set[str]] = None) -> Optional[dict[str, Any]]:
            val = node.get("latest_actual")
            if node.get("unit") != "INR_crore" or val is None or float(val) <= 0:
                return None
            val_f = float(val)
            converted_children = []
            for ch in node.get("children") or []:
                if exclude_ids and ch.get("indicator_id") in exclude_ids:
                    continue
                c = _convert(ch)
                if c is not None:
                    converted_children.append(c)
            child_sum = sum(c["value"] for c in converted_children)
            if converted_children and child_sum < val_f * 0.985 and (val_f - child_sum) > 1.0:
                rem = round(val_f - child_sum, 2)
                converted_children.append(
                    {
                        "indicator_id": "",
                        "label": "Other / Residual Sub-heads",
                        "value": rem,
                        "share_of_parent_pct": round((rem / val_f) * 100.0, 1),
                        "yoy_pct": None,
                        "source_ref": node.get("source_ref"),
                        "report_id": node.get("report_id"),
                        "pdf_page": node.get("pdf_page"),
                        "is_residual": True,
                        "children": [],
                    }
                )
            return {
                "indicator_id": node["indicator_id"],
                "label": node["canonical_name"],
                "value": round(max(val_f, child_sum), 2),
                "reported_value": round(val_f, 2),
                "share_of_parent_pct": node.get("share_of_parent_pct"),
                "yoy_pct": node.get("yoy_pct"),
                "pct_of_gsdp": node.get("pct_of_gsdp"),
                "source_ref": node.get("source_ref"),
                "report_id": node.get("report_id"),
                "pdf_page": node.get("pdf_page"),
                "is_residual": False,
                "children": converted_children,
            }

        sector_ids = {"SFAR.EXP.SECTOR.GENERAL", "SFAR.EXP.SECTOR.SOCIAL", "SFAR.EXP.SECTOR.ECONOMIC"}
        items: list[dict[str, Any]] = []
        for root in hierarchy_tree:
            if root.get("indicator_id") == "SFAR.EXP.TOTAL":
                raw_kids = root.get("children") or []
                has_acct = any(k.get("indicator_id") not in sector_ids for k in raw_kids)
                has_sect = any(k.get("indicator_id") in sector_ids for k in raw_kids)
                main_conv = _convert(root, exclude_ids=sector_ids if (has_acct and has_sect) else None)
                if main_conv is not None:
                    items.append(main_conv)
                if has_acct and has_sect:
                    sect_children = [c for ch in raw_kids if ch.get("indicator_id") in sector_ids and (c := _convert(ch)) is not None]
                    if sect_children:
                        items.append({
                            "indicator_id": "SFAR.EXP.TOTAL",
                            "label": "Functional / Sectoral Expenditure Split",
                            "value": round(max(float(root.get("latest_actual") or 0), sum(c["value"] for c in sect_children)), 2),
                            "reported_value": round(float(root.get("latest_actual") or 0), 2),
                            "share_of_parent_pct": None,
                            "yoy_pct": root.get("yoy_pct"),
                            "pct_of_gsdp": root.get("pct_of_gsdp"),
                            "source_ref": root.get("source_ref"),
                            "report_id": root.get("report_id"),
                            "pdf_page": root.get("pdf_page"),
                            "is_residual": False,
                            "children": sect_children,
                        })
            else:
                conv = _convert(root)
                if conv is not None:
                    items.append(conv)
        if not items:
            return None
        with_children = [it for it in items if it["children"]]
        top_items = (with_children[:4] if len(with_children) >= 2 else items[:6])
        return {
            "title": title,
            "unit": "INR_crore",
            "total": round(sum(it["value"] for it in top_items), 2),
            "items": top_items,
        }

    def _build_fiscal_waterfall(self, r: _ReportIndex) -> Optional[dict[str, Any]]:
        """Build SFAR Consolidated Fund fiscal bridge: Non-Debt Receipts minus Expenditures -> Fiscal Balance."""
        def _obs(iid: str) -> Optional[IndicatorSeries]:
            o = r.best_indicators.get(iid)
            return o if (o and o.latest_actual is not None) else None

        rev_rec = _obs("SFAR.REC.REV.TOTAL")
        rev_exp = _obs("SFAR.EXP.REV.TOTAL")
        if not rev_rec or not rev_exp:
            return None

        non_debt_cap = _obs("SFAR.REC.CAP.NON_DEBT")
        cap_outlay = _obs("SFAR.EXP.CAP.OUTLAY")
        loans_adv = _obs("SFAR.EXP.LOANS_ADVANCES")
        fiscal_def = _obs("SFAR.DEF.FISCAL")

        def _ref(o: IndicatorSeries) -> str:
            return f"{o.table_id_printed or 'SFAR'} • p.{o.printed_page or o.pdf_page}"

        steps: list[dict[str, Any]] = []
        running = 0.0

        rr_val = float(rev_rec.latest_actual)
        steps.append({
            "label": "Revenue Receipts",
            "short_label": "Rev. Receipts",
            "kind": "inflow",
            "delta": round(rr_val, 2),
            "start": 0.0,
            "end": round(rr_val, 2),
            "indicator_id": rev_rec.indicator_id,
            "source_ref": _ref(rev_rec),
            "report_id": rev_rec.report_id,
            "pdf_page": rev_rec.pdf_page,
        })
        running = rr_val

        if non_debt_cap and float(non_debt_cap.latest_actual or 0) > 0:
            ndc_val = float(non_debt_cap.latest_actual)
            steps.append({
                "label": "Non-Debt Capital Receipts",
                "short_label": "Non-Debt Cap.",
                "kind": "inflow",
                "delta": round(ndc_val, 2),
                "start": round(running, 2),
                "end": round(running + ndc_val, 2),
                "indicator_id": non_debt_cap.indicator_id,
                "source_ref": _ref(non_debt_cap),
                "report_id": non_debt_cap.report_id,
                "pdf_page": non_debt_cap.pdf_page,
            })
            running += ndc_val

        steps.append({
            "label": "Total Non-Debt Resources",
            "short_label": "Resources",
            "kind": "subtotal",
            "delta": round(running, 2),
            "start": 0.0,
            "end": round(running, 2),
            "indicator_id": rev_rec.indicator_id,
            "source_ref": _ref(rev_rec),
            "report_id": rev_rec.report_id,
            "pdf_page": rev_rec.pdf_page,
        })

        re_val = abs(float(rev_exp.latest_actual))
        steps.append({
            "label": "Revenue Expenditure",
            "short_label": "Rev. Exp.",
            "kind": "outflow",
            "delta": round(-re_val, 2),
            "start": round(running, 2),
            "end": round(running - re_val, 2),
            "indicator_id": rev_exp.indicator_id,
            "source_ref": _ref(rev_exp),
            "report_id": rev_exp.report_id,
            "pdf_page": rev_exp.pdf_page,
        })
        running -= re_val

        if cap_outlay and abs(float(cap_outlay.latest_actual or 0)) > 0:
            co_val = abs(float(cap_outlay.latest_actual))
            steps.append({
                "label": "Capital Outlay",
                "short_label": "Cap. Outlay",
                "kind": "outflow",
                "delta": round(-co_val, 2),
                "start": round(running, 2),
                "end": round(running - co_val, 2),
                "indicator_id": cap_outlay.indicator_id,
                "source_ref": _ref(cap_outlay),
                "report_id": cap_outlay.report_id,
                "pdf_page": cap_outlay.pdf_page,
            })
            running -= co_val

        if loans_adv and abs(float(loans_adv.latest_actual or 0)) > 0:
            la_val = abs(float(loans_adv.latest_actual))
            steps.append({
                "label": "Loans & Advances (Net)",
                "short_label": "Loans & Adv.",
                "kind": "outflow",
                "delta": round(-la_val, 2),
                "start": round(running, 2),
                "end": round(running - la_val, 2),
                "indicator_id": loans_adv.indicator_id,
                "source_ref": _ref(loans_adv),
                "report_id": loans_adv.report_id,
                "pdf_page": loans_adv.pdf_page,
            })
            running -= la_val

        reported_fd = (-abs(float(fiscal_def.latest_actual)) if fiscal_def else round(running, 2))
        net_val = round(running, 2)
        steps.append({
            "label": "Fiscal Balance (Deficit)" if net_val < 0 else "Fiscal Balance (Surplus)",
            "short_label": "Fiscal Balance",
            "kind": "deficit" if net_val < 0 else "subtotal",
            "delta": net_val,
            "start": 0.0,
            "end": net_val,
            "reported_deficit": round(abs(reported_fd), 2),
            "indicator_id": (fiscal_def.indicator_id if fiscal_def else ""),
            "source_ref": (_ref(fiscal_def) if fiscal_def else _ref(rev_exp)),
            "report_id": (fiscal_def.report_id if fiscal_def else r.report_id),
            "pdf_page": (fiscal_def.pdf_page if fiscal_def else rev_exp.pdf_page),
        })

        return {
            "title": f"{r.state_name}: Consolidated Fund Fiscal Bridge ({r.financial_year})",
            "subtitle": "Step-by-step accounting flow from Non-Debt Receipts through Expenditures to Net Fiscal Balance",
            "unit": "INR_crore",
            "steps": steps,
        }

    def _build_yoy_histogram(
        self,
        reps: list[_ReportIndex],
        pillar_filter: Optional[str] = None,
        title: str = "Distribution of Annual Indicator Growth (% YoY)",
    ) -> Optional[dict[str, Any]]:
        """Frequency histogram across all multi-year YoY Actual transitions in INR Crore series."""
        edges = [
            ("< -5%", -999.0, -5.0),
            ("-5 to 0%", -5.0, 0.0),
            ("0 to 5%", 0.0, 5.0),
            ("5 to 10%", 5.0, 10.0),
            ("10 to 15%", 10.0, 15.0),
            ("15 to 25%", 15.0, 25.0),
            ("> 25%", 25.0, 999.0),
        ]
        buckets: list[list[dict[str, Any]]] = [[] for _ in edges]
        all_pcts: list[float] = []

        for r in reps:
            for iid, obs in r.best_indicators.items():
                if pillar_filter and obs.pillar != pillar_filter:
                    continue
                if obs.unit != "INR_crore":
                    continue
                actual_pts = sorted(
                    (s for s in obs.series if s["stage"] == "Actuals" and s["value"] is not None),
                    key=lambda s: s["fy"],
                )
                for idx in range(1, len(actual_pts)):
                    prev_v = float(actual_pts[idx - 1]["value"])
                    curr_v = float(actual_pts[idx]["value"])
                    if abs(prev_v) < 1e-6:
                        continue
                    pct = ((curr_v - prev_v) / abs(prev_v)) * 100.0
                    if pct < -95.0 or pct > 200.0:
                        continue
                    all_pcts.append(pct)
                    sample = {
                        "indicator_id": iid,
                        "canonical_name": obs.canonical_name,
                        "state_code": obs.state_code,
                        "fy": actual_pts[idx]["fy"],
                        "pct": round(pct, 1),
                    }
                    for b_i, (_, lo, hi) in enumerate(edges):
                        if (pct < hi and pct >= lo) or (b_i == len(edges) - 1 and pct >= lo):
                            buckets[b_i].append(sample)
                            break

        total = len(all_pcts)
        if total < 4:
            return None
        sorted_vals = sorted(all_pcts)
        mid = total // 2
        median_v = sorted_vals[mid] if total % 2 == 1 else (sorted_vals[mid - 1] + sorted_vals[mid]) / 2.0
        mean_v = sum(all_pcts) / total

        bins = []
        for (lbl, lo, hi), items in zip(edges, buckets):
            items_sorted = sorted(items, key=lambda x: abs(x["pct"]), reverse=True)
            bins.append({
                "label": lbl,
                "min": lo,
                "max": hi,
                "count": len(items),
                "share_pct": round((len(items) / total) * 100.0, 1),
                "samples": items_sorted[:4],
            })
        return {
            "title": title,
            "subtitle": f"Frequency across {total} multi-year actual transitions (Median {median_v:+.1f}%, Mean {mean_v:+.1f}%)",
            "unit": "count",
            "x_unit": "percent",
            "total_observations": total,
            "mean_value": round(mean_v, 1),
            "median_value": round(median_v, 1),
            "bins": bins,
        }

    def _build_be_realisation_histogram(
        self,
        reps: list[_ReportIndex],
        pillar_filter: Optional[str] = None,
        title: str = "Budget Realisation Frequency (Actual as % of BE)",
    ) -> Optional[dict[str, Any]]:
        """Frequency histogram of Actuals/Budget Estimate realisation ratios (CAG audit compliance signal)."""
        edges = [
            ("< 75%", 0.0, 75.0),
            ("75–90%", 75.0, 90.0),
            ("90–100%", 90.0, 100.0),
            ("100–110%", 100.0, 110.0),
            ("> 110%", 110.0, 999.0),
        ]
        buckets: list[list[dict[str, Any]]] = [[] for _ in edges]
        all_ratios: list[float] = []
        for r in reps:
            for iid, obs in r.best_indicators.items():
                if pillar_filter and obs.pillar != pillar_filter:
                    continue
                if obs.unit != "INR_crore" or obs.pct_of_be is None:
                    continue
                ratio = float(obs.pct_of_be)
                if ratio <= 0 or ratio > 250:
                    continue
                all_ratios.append(ratio)
                sample = {
                    "indicator_id": iid,
                    "canonical_name": obs.canonical_name,
                    "state_code": obs.state_code,
                    "fy": r.financial_year,
                    "pct": round(ratio, 1),
                }
                for b_i, (_, lo, hi) in enumerate(edges):
                    if (lo <= ratio < hi) or (b_i == len(edges) - 1 and ratio >= lo):
                        buckets[b_i].append(sample)
                        break

        total = len(all_ratios)
        if total < 4:
            return None
        sorted_vals = sorted(all_ratios)
        mid = total // 2
        median_v = sorted_vals[mid] if total % 2 == 1 else (sorted_vals[mid - 1] + sorted_vals[mid]) / 2.0
        mean_v = sum(all_ratios) / total

        return {
            "title": title,
            "subtitle": f"Spread across {total} budgeted heads — bars below 90% signal savings; above 100% signal excess expenditure",
            "unit": "count",
            "x_unit": "percent",
            "total_observations": total,
            "mean_value": round(mean_v, 1),
            "median_value": round(median_v, 1),
            "target_ref": 100.0,
            "bins": [
                {
                    "label": lbl,
                    "min": lo,
                    "max": hi,
                    "count": len(items),
                    "share_pct": round((len(items) / total) * 100.0, 1),
                    "samples": sorted(items, key=lambda x: abs(x["pct"] - 100.0), reverse=True)[:4],
                }
                for (lbl, lo, hi), items in zip(edges, buckets)
            ],
        }

    def get_overview(
        self,
        state_code: Optional[str] = None,
        fy: Optional[str] = None,
    ) -> dict[str, Any]:
        """Return dynamic Overview payload for either 'ALL' states or one selected state."""
        self.refresh()
        is_all = not state_code or state_code.upper() == "ALL"
        candidates = self._select_reports(None if is_all else state_code, fy)
        reps = self._pick_latest_per_state(candidates, fy)

        if not reps:
            return {
                "mode": "empty",
                "selected_state": None,
                "selected_fy": fy,
                "map_states": [],
                "kpi_cards": [],
                "charts": {},
                "pillar_summary": [],
                "recent_findings": [],
                "recent_recommendations": [],
                "data_quality": [],
            }

        selected_fy = fy if (fy and fy.upper() != "ALL") else "Latest Available"

        # Build per-state summaries across all active ingested states (or filtered FY)
        all_latest_reps = self._pick_latest_per_state(
            list(self._reports.values()),
            fy if (fy and fy.upper() != "ALL") else None,
        )
        map_states: list[dict[str, Any]] = []
        for r in all_latest_reps:
            val_sum = r.bundle.get("validation_summary", {})
            gsdp = r.best_indicators.get("SFAR.MACRO.GSDP")
            gsdp_g = r.best_indicators.get("SFAR.MACRO.GSDP_GROWTH")
            share_gdp = r.best_indicators.get("SFAR.MACRO.GSDP_SHARE_INDIA_PCT")
            pci = r.best_indicators.get("SFAR.MACRO.PCI")
            rr = r.best_indicators.get("SFAR.REC.REV.TOTAL")
            te = r.best_indicators.get("SFAR.EXP.TOTAL")
            fd = r.best_indicators.get("SFAR.DEF.FISCAL")
            capex = r.best_indicators.get("SFAR.EXP.CAP.OUTLAY")
            debt = r.best_indicators.get("SFAR.DEBT.OUTSTANDING_TOTAL")
            map_states.append(
                {
                    "state_code": r.state_code,
                    "state_name": r.state_name,
                    "report_id": r.report_id,
                    "financial_year": r.financial_year,
                    "report_number": r.metadata.get("report_number"),
                    "schema_version": r.metadata.get("schema_version"),
                    "total_pages": r.metadata.get("total_pages"),
                    "verified_tables": val_sum.get("machine_check_passed_tables") or val_sum.get("verified_tables", 0),
                    "human_verified_tables": val_sum.get("verified_tables", 0),
                    "total_tables": val_sum.get("total_tables", 0),
                    "consensus_rate_pct": val_sum.get("consensus_rate_pct", 0.0),
                    "findings_count": len(r.bundle.get("findings", [])),
                    "recommendations_count": len([rec for rec in r.bundle.get("recommendations", []) if _clean_rec_text(rec.get("rec_text", ""))]),
                    "charts_count": len(r.bundle.get("charts", [])),
                    "metrics": {
                        "gsdp": gsdp.latest_actual if gsdp else None,
                        "gsdp_growth_pct": gsdp_g.latest_actual if gsdp_g else None,
                        "share_in_india_gdp_pct": share_gdp.latest_actual if share_gdp else None,
                        "state_pci": pci.latest_actual if pci else None,
                        "revenue_receipts": rr.latest_actual if rr else None,
                        "total_expenditure": te.latest_actual if te else None,
                        "capital_outlay": capex.latest_actual if capex else None,
                        "fiscal_deficit": fd.latest_actual if fd else None,
                        "fiscal_deficit_gsdp_pct": fd.pct_of_gsdp if fd else None,
                        "outstanding_debt": debt.latest_actual if debt else None,
                        "debt_gsdp_pct": debt.pct_of_gsdp if debt else None,
                    },
                }
            )

        # Build headline KPI cards from available extracted indicators
        kpi_cards: list[dict[str, Any]] = []
        for ind_id in _HEADLINE_INDICATOR_IDS:
            cat_row = self.catalogue.indicators.get(ind_id)
            if not cat_row:
                continue
            state_obs = [r.best_indicators[ind_id] for r in reps if ind_id in r.best_indicators]
            if not state_obs:
                continue

            if len(reps) == 1:
                obs = state_obs[0]
                kpi_cards.append(
                    {
                        "indicator_id": ind_id,
                        "canonical_name": cat_row["canonical_name"],
                        "pillar": cat_row["pillar"],
                        "unit": cat_row["unit"],
                        "polarity": cat_row["polarity"],
                        "plain_english_summary": cat_row["plain_english_summary"],
                        "primary_value": obs.latest_actual,
                        "yoy_pct": obs.yoy_pct,
                        "cagr_pct": obs.cagr_pct,
                        "latest_be": obs.latest_be,
                        "latest_re": obs.latest_re,
                        "pct_of_be": obs.pct_of_be,
                        "pct_of_gsdp": obs.pct_of_gsdp,
                        "validation_status": obs.validation_status,
                        "sparkline": [
                            {"fy": s["fy"], "value": s["value"]}
                            for s in obs.series
                            if s["stage"] == "Actuals"
                        ],
                        "provenance": _obs_to_dict(obs, include_series=False),
                        "state_comparisons": [],
                    }
                )
            else:
                vals = [o.latest_actual for o in state_obs if o.latest_actual is not None]
                total_sum = round(sum(vals), 2) if vals else None
                kpi_cards.append(
                    {
                        "indicator_id": ind_id,
                        "canonical_name": cat_row["canonical_name"],
                        "pillar": cat_row["pillar"],
                        "unit": cat_row["unit"],
                        "polarity": cat_row["polarity"],
                        "plain_english_summary": cat_row["plain_english_summary"],
                        "primary_value": total_sum,
                        "state_count": len(state_obs),
                        "validation_status": "machine_verified" if all(o.validation_status in {"verified", "human_verified", "needs_review"} for o in state_obs) else "mixed",
                        "state_comparisons": [
                            {
                                "state_code": o.state_code,
                                "state_or_ut": o.state_or_ut,
                                "report_id": o.report_id,
                                "value": o.latest_actual,
                                "yoy_pct": o.yoy_pct,
                                "pct_of_gsdp": o.pct_of_gsdp,
                                "table_uid": o.table_uid,
                                "table_id_printed": o.table_id_printed,
                                "printed_page": o.printed_page,
                                "pdf_page": o.pdf_page,
                                "bbox": o.bbox,
                                "raw_label": o.raw_label,
                                "validation_status": o.validation_status,
                            }
                            for o in sorted(state_obs, key=lambda x: abs(x.latest_actual or 0), reverse=True)
                        ],
                        "provenance": _obs_to_dict(state_obs[0], include_series=False),
                    }
                )

        # Build charts dynamically
        charts_payload: dict[str, Any] = {}
        if len(reps) == 1:
            r = reps[0]
            trend_ids = ["SFAR.REC.REV.TOTAL", "SFAR.EXP.REV.TOTAL", "SFAR.EXP.CAP.OUTLAY", "SFAR.DEF.FISCAL"]
            all_trend_fys = sorted(
                {
                    s["fy"]
                    for iid in trend_ids
                    if iid in r.best_indicators
                    for s in r.best_indicators[iid].series
                    if s["stage"] == "Actuals"
                }
            )
            charts_payload["fiscal_trajectory"] = {
                "title": f"{r.state_name}: Multi-Year Fiscal Trajectory (Actuals)",
                "unit": "INR_crore",
                "labels": all_trend_fys,
                "series": [
                    {
                        "indicator_id": iid,
                        "label": self.catalogue.indicators[iid]["canonical_name"],
                        "values": [
                            next(
                                (s["value"] for s in r.best_indicators[iid].series if s["fy"] == fy_lbl and s["stage"] == "Actuals"),
                                None,
                            )
                            for fy_lbl in all_trend_fys
                        ],
                    }
                    for iid in trend_ids
                    if iid in r.best_indicators
                ],
            }
            charts_payload["receipts_composition"] = {
                "title": f"{r.state_name}: Sources of Revenue Receipts ({r.financial_year})",
                "unit": "INR_crore",
                "items": [
                    {
                        "indicator_id": iid,
                        "label": self.catalogue.indicators[iid]["canonical_name"],
                        "value": r.best_indicators[iid].latest_actual,
                        "yoy_pct": r.best_indicators[iid].yoy_pct,
                    }
                    for iid in _RECEIPT_COMPOSITION_IDS
                    if iid in r.best_indicators and r.best_indicators[iid].latest_actual is not None
                ],
            }
            charts_payload["expenditure_composition"] = {
                "title": f"{r.state_name}: Key Expenditure Components ({r.financial_year})",
                "unit": "INR_crore",
                "items": [
                    {
                        "indicator_id": iid,
                        "label": self.catalogue.indicators[iid]["canonical_name"],
                        "value": r.best_indicators[iid].latest_actual,
                        "yoy_pct": r.best_indicators[iid].yoy_pct,
                    }
                    for iid in _EXPENSE_COMPOSITION_IDS
                    if iid in r.best_indicators and r.best_indicators[iid].latest_actual is not None
                ],
            }
            be_items = [
                {
                    "indicator_id": iid,
                    "label": self.catalogue.indicators[iid]["canonical_name"],
                    "be": r.best_indicators[iid].latest_be,
                    "actual": r.best_indicators[iid].latest_actual,
                }
                for iid in _HEADLINE_INDICATOR_IDS
                if iid in r.best_indicators
                and r.best_indicators[iid].unit == "INR_crore"
                and r.best_indicators[iid].latest_be is not None
                and r.best_indicators[iid].latest_actual is not None
            ][:7]
            if be_items:
                charts_payload["be_vs_actual_headline"] = {
                    "title": f"{r.state_name}: Budget Estimate (BE) vs Actuals ({r.financial_year})",
                    "unit": "INR_crore",
                    "categories": [item["label"] for item in be_items],
                    "series": [
                        {
                            "indicator_id": be_items[0]["indicator_id"],
                            "label": "Budget Estimate (BE)",
                            "values": [item["be"] for item in be_items],
                        },
                        {
                            "indicator_id": be_items[0]["indicator_id"],
                            "label": "Audited Actuals",
                            "values": [item["actual"] for item in be_items],
                        },
                    ],
                }
            # Role in India's Economy: State GSDP Growth vs National GDP Growth + Per Capita benchmark
            gsdp_g = r.best_indicators.get("SFAR.MACRO.GSDP_GROWTH")
            gdp_g = r.best_indicators.get("SFAR.MACRO.INDIA_GDP_GROWTH")
            if gsdp_g or gdp_g:
                g_fys = sorted({
                    s["fy"]
                    for obs_x in (gsdp_g, gdp_g)
                    if obs_x
                    for s in obs_x.series
                    if s["stage"] == "Actuals"
                })
                if len(g_fys) >= 2:
                    charts_payload["economy_growth_benchmark"] = {
                        "title": f"{r.state_name} GSDP Growth vs India GDP Growth (% YoY)",
                        "unit": "percent",
                        "labels": g_fys,
                        "series": [
                            {
                                "indicator_id": obs_x.indicator_id,
                                "label": obs_x.canonical_name,
                                "values": [
                                    next((s["value"] for s in obs_x.series if s["fy"] == f_y and s["stage"] == "Actuals"), None)
                                    for f_y in g_fys
                                ],
                            }
                            for obs_x in (gsdp_g, gdp_g)
                            if obs_x
                        ],
                    }
            state_pci = r.best_indicators.get("SFAR.MACRO.PCI")
            india_pci = r.best_indicators.get("SFAR.MACRO.INDIA_PCI")
            if state_pci and state_pci.series:
                pci_fys = sorted({s["fy"] for s in state_pci.series if s["stage"] == "Actuals"})
                if pci_fys:
                    pci_series = [
                        {
                            "indicator_id": "SFAR.MACRO.PCI",
                            "label": f"{r.state_name} Per Capita Income (₹)",
                            "values": [next((s["value"] for s in state_pci.series if s["fy"] == f_y and s["stage"] == "Actuals"), None) for f_y in pci_fys],
                        }
                    ]
                    if india_pci and india_pci.series:
                        pci_series.append(
                            {
                                "indicator_id": "SFAR.MACRO.INDIA_PCI",
                                "label": "All-India Per Capita Income (₹)",
                                "values": [next((s["value"] for s in india_pci.series if s["fy"] == f_y and s["stage"] == "Actuals"), None) for f_y in pci_fys],
                            }
                        )
                    charts_payload["pci_benchmark"] = {
                        "title": f"{r.state_name}: Per Capita Income vs All-India Benchmark (₹)",
                        "unit": "INR",
                        "labels": pci_fys,
                        "series": pci_series,
                    }
        else:
            charts_payload["state_economy_comparison"] = {
                "title": f"State Economies Size (GSDP in ₹ Crore — {selected_fy})",
                "unit": "INR_crore",
                "categories": [r.state_name for r in sorted(reps, key=lambda x: (x.best_indicators.get("SFAR.MACRO.GSDP").latest_actual if x.best_indicators.get("SFAR.MACRO.GSDP") else 0), reverse=True)],
                "series": [
                    {
                        "indicator_id": "SFAR.MACRO.GSDP",
                        "label": "Gross State Domestic Product (GSDP)",
                        "values": [
                            r.best_indicators["SFAR.MACRO.GSDP"].latest_actual if "SFAR.MACRO.GSDP" in r.best_indicators else None
                            for r in sorted(reps, key=lambda x: (x.best_indicators.get("SFAR.MACRO.GSDP").latest_actual if x.best_indicators.get("SFAR.MACRO.GSDP") else 0), reverse=True)
                        ],
                    }
                ],
            }
            comp_ids = ["SFAR.REC.REV.TOTAL", "SFAR.EXP.REV.TOTAL", "SFAR.EXP.CAP.OUTLAY", "SFAR.DEF.FISCAL"]
            charts_payload["state_comparison"] = {
                "title": f"Cross-State Fiscal Aggregates Comparison ({selected_fy})",
                "unit": "INR_crore",
                "states": [r.state_name for r in reps],
                "state_codes": [r.state_code for r in reps],
                "series": [
                    {
                        "indicator_id": iid,
                        "label": self.catalogue.indicators[iid]["canonical_name"],
                        "values": [
                            r.best_indicators[iid].latest_actual if iid in r.best_indicators else None
                            for r in reps
                        ],
                    }
                    for iid in comp_ids
                ],
            }
            deficit_pct_ids = [
                "SFAR.DEF.FISCAL_GSDP_PCT",
                "SFAR.DEF.REVENUE_GSDP_PCT",
                "SFAR.DEBT.GSDP_PCT",
            ]
            if any(iid in r.best_indicators for r in reps for iid in deficit_pct_ids):
                charts_payload["deficit_gsdp_comparison"] = {
                    "title": f"Fiscal Deficit, Revenue Deficit & Debt (% of GSDP — {selected_fy})",
                    "unit": "percent",
                    "categories": [r.state_name for r in reps],
                    "series": [
                        {
                            "indicator_id": iid,
                            "label": self.catalogue.indicators[iid]["canonical_name"],
                            "values": [
                                r.best_indicators[iid].latest_actual if iid in r.best_indicators else None
                                for r in reps
                            ],
                        }
                        for iid in deficit_pct_ids
                        if any(iid in r.best_indicators for r in reps)
                    ],
                }
            mix_ids = ["SFAR.REC.REV.OWN_TAX", "SFAR.EXP.REV.COMMITTED", "SFAR.EXP.CAP.OUTLAY"]
            if any(iid in r.best_indicators for r in reps for iid in mix_ids):
                charts_payload["expenditure_mix_by_state"] = {
                    "title": f"Own Tax Revenue vs Committed Expenditure vs Capital Outlay ({selected_fy})",
                    "unit": "INR_crore",
                    "categories": [r.state_name for r in reps],
                    "series": [
                        {
                            "indicator_id": iid,
                            "label": self.catalogue.indicators[iid]["canonical_name"],
                            "values": [
                                r.best_indicators[iid].latest_actual if iid in r.best_indicators else None
                                for r in reps
                            ],
                        }
                        for iid in mix_ids
                        if any(iid in r.best_indicators for r in reps)
                    ],
                }
            # Cross-state multi-year Revenue Receipts comparison
            rr_fys = sorted(
                {
                    s["fy"]
                    for r in reps
                    if "SFAR.REC.REV.TOTAL" in r.best_indicators
                    for s in r.best_indicators["SFAR.REC.REV.TOTAL"].series
                    if s["stage"] == "Actuals"
                }
            )
            charts_payload["revenue_trends_by_state"] = {
                "title": "Revenue Receipts Multi-Year Trend by State",
                "unit": "INR_crore",
                "labels": rr_fys,
                "series": [
                    {
                        "indicator_id": "SFAR.REC.REV.TOTAL",
                        "state_code": r.state_code,
                        "label": f"{r.state_name} Revenue Receipts",
                        "values": [
                            next(
                                (s["value"] for s in r.best_indicators["SFAR.REC.REV.TOTAL"].series if s["fy"] == fy_lbl and s["stage"] == "Actuals"),
                                None,
                            )
                            for fy_lbl in rr_fys
                        ],
                    }
                    for r in reps
                    if "SFAR.REC.REV.TOTAL" in r.best_indicators
                ],
            }

        # Pillar summary counts dynamically aggregated across selected reports
        pillar_summary: list[dict[str, Any]] = []
        for p_def in get_pillar_definitions():
            pid = p_def["id"]
            mapped_cnt = len({ind_id for r in reps for ind_id, o in r.best_indicators.items() if o.pillar == pid})
            tbl_cnt = sum(1 for r in reps for t in r.reconstructed_tables if r.table_pillar.get(t.table_uid) == pid)
            fnd_cnt = sum(1 for r in reps for f in r.bundle.get("findings", []) if f.get("pillar") == pid)
            rec_cnt = sum(
                1
                for r in reps
                for rec in r.bundle.get("recommendations", [])
                if any(self.catalogue.indicators.get(iid, {}).get("pillar") == pid for iid in rec.get("linked_indicators", []))
                or (pid == "OVERVIEW" and not rec.get("linked_indicators"))
            )
            pillar_summary.append(
                {
                    **p_def,
                    "mapped_indicators_count": mapped_cnt,
                    "tables_count": tbl_cnt,
                    "findings_count": fnd_cnt,
                    "recommendations_count": rec_cnt,
                }
            )

        # Lifecycle audit activity chart (Findings & Actionable Recommendations across Lifecycle Stages)
        charts_payload["lifecycle_audit_summary"] = {
            "title": "Audit Findings & Recommendations Across Fiscal Lifecycle",
            "unit": "count",
            "categories": [p["short_label"] for p in pillar_summary],
            "series": [
                {
                    "indicator_id": "",
                    "label": "CAG Audit Findings",
                    "values": [p["findings_count"] for p in pillar_summary],
                },
                {
                    "indicator_id": "",
                    "label": "Formal Recommendations",
                    "values": [p["recommendations_count"] for p in pillar_summary],
                },
            ],
        }

        pdf_charts_preview = [
            {"report_id": r.report_id, "state_code": r.state_code, "state_name": r.state_name, "financial_year": r.financial_year, **ch}
            for r in reps
            for ch in r.bundle.get("charts", [])[:6]
        ]

        # Findings & Cleaned Recommendations + Data quality scorecard
        all_findings = []
        all_recs = []
        data_quality = []
        for r in reps:
            data_quality.append(
                {
                    "report_id": r.report_id,
                    "state_code": r.state_code,
                    "state_name": r.state_name,
                    "financial_year": r.financial_year,
                    "report_number": r.metadata.get("report_number"),
                    "total_pages": r.metadata.get("total_pages"),
                    **r.bundle.get("validation_summary", {}),
                }
            )
            for f in r.bundle.get("findings", []):
                all_findings.append(self._enrich_finding(r, f))
            for rec in r.bundle.get("recommendations", []):
                all_recs.extend(_split_clean_recommendations(r, rec))
        all_recs.sort(key=lambda item: (0 if item.get("rec_source") == "chapter_end" else 1, -len(item.get("linked_indicators") or [])))

        economy_profile = self._extract_state_economy_profile(reps[0]) if len(reps) == 1 else None
        hierarchy_tree = self._build_hierarchy_tree(reps)
        treemap_hierarchy = self._build_treemap_hierarchy(
            hierarchy_tree,
            title=(
                f"{reps[0].state_name}: Nested Fiscal Architecture ({reps[0].financial_year})"
                if len(reps) == 1
                else f"Consolidated Multi-State Fiscal Architecture ({selected_fy})"
            ),
        )
        if len(reps) == 1:
            wf = self._build_fiscal_waterfall(reps[0])
            if wf:
                charts_payload["fiscal_waterfall"] = wf
        yoy_hist = self._build_yoy_histogram(
            reps,
            title=(
                f"{reps[0].state_name}: YoY Growth Distribution Histogram"
                if len(reps) == 1
                else "All States: YoY Indicator Growth Histogram"
            ),
        )
        if yoy_hist:
            charts_payload["yoy_growth_histogram"] = yoy_hist
        be_hist = self._build_be_realisation_histogram(
            reps,
            title=(
                f"{reps[0].state_name}: Budget Realisation Frequency (Actual vs BE)"
                if len(reps) == 1
                else "All States: Budget Realisation Frequency (Actual vs BE)"
            ),
        )
        if be_hist:
            charts_payload["be_realisation_histogram"] = be_hist
        conclusions = _extract_conclusions(reps)

        return {
            "mode": "all_states" if is_all or len(reps) > 1 else "single_state",
            "selected_state": (
                None
                if (is_all or len(reps) > 1)
                else {
                    "state_code": reps[0].state_code,
                    "state_name": reps[0].state_name,
                    "report_id": reps[0].report_id,
                    "financial_year": reps[0].financial_year,
                    "report_number": reps[0].metadata.get("report_number"),
                    "schema_version": reps[0].metadata.get("schema_version"),
                    "total_pages": reps[0].metadata.get("total_pages"),
                    "toc": self._clean_toc_entries(reps[0]),
                }
            ),
            "economy_profile": economy_profile,
            "hierarchy_tree": hierarchy_tree,
            "treemap_hierarchy": treemap_hierarchy,
            "conclusions": conclusions,
            "selected_fy": selected_fy,
            "map_states": map_states,
            "kpi_cards": kpi_cards,
            "charts": charts_payload,
            "pdf_charts_preview": pdf_charts_preview,
            "pillar_summary": pillar_summary,
            "recent_findings": all_findings[:12],
            "recent_recommendations": all_recs[:10],
            "data_quality": data_quality,
        }

    def _enrich_finding(self, r: _ReportIndex, f: dict[str, Any]) -> dict[str, Any]:
        """Ensure report_id and clickable referenced_table_links are populated on every finding."""
        table_links = []
        seen_uids: set[str] = set()
        for ref in [*(f.get("referenced_tables") or []), *(f.get("referenced_appendices") or [])]:
            ref_norm = str(ref).strip().lower()
            matched_tbl = next(
                (
                    t
                    for t in r.reconstructed_tables
                    if t.table_id_printed
                    and (
                        t.table_id_printed.lower() == ref_norm
                        or t.table_id_printed.lower() == f"table {ref_norm}"
                        or t.table_id_printed.lower() == f"appendix {ref_norm}"
                        or t.table_id_printed.lower().endswith(f" {ref_norm}")
                    )
                ),
                None,
            )
            if matched_tbl and matched_tbl.table_uid not in seen_uids:
                seen_uids.add(matched_tbl.table_uid)
                table_links.append(
                    {
                        "label": matched_tbl.table_id_printed or str(ref),
                        "table_uid": matched_tbl.table_uid,
                        "pdf_page": matched_tbl.pdf_pages[0] if matched_tbl.pdf_pages else 1,
                        "bbox": matched_tbl.bbox,
                    }
                )
        return {
            "report_id": r.report_id,
            "state_code": r.state_code,
            "state_name": r.state_name,
            "financial_year": r.financial_year,
            "report_number": r.metadata.get("report_number"),
            "referenced_table_links": table_links,
            **f,
        }

    def get_pillar_view(
        self,
        pillar: str,
        state_code: Optional[str] = None,
        fy: Optional[str] = None,
    ) -> dict[str, Any]:
        """Return full top-to-leaf data for any of the 6 pillars."""
        self.refresh()
        pillar_upper = pillar.upper()
        if pillar_upper not in PILLAR_ORDER:
            raise KeyError(f"Unknown pillar: {pillar}")

        p_def = next(p for p in get_pillar_definitions() if p["id"] == pillar_upper)
        is_all = not state_code or state_code.upper() == "ALL"
        reps = self._pick_latest_per_state(self._select_reports(None if is_all else state_code, fy), fy)

        # Canonical indicators in this pillar ordered by hierarchy
        pillar_cat_rows = [
            row for row in self.catalogue.indicators.values() if row["pillar"] == pillar_upper
        ]
        pillar_cat_rows.sort(key=lambda r: (int(r.get("hierarchy_level") or 1), r["indicator_id"]))

        indicators_out: list[dict[str, Any]] = []
        for cat_row in pillar_cat_rows:
            iid = cat_row["indicator_id"]
            obs_list = [r.best_indicators[iid] for r in reps if iid in r.best_indicators]
            if not obs_list:
                continue
            indicators_out.append(
                {
                    "indicator_id": iid,
                    "canonical_name": cat_row["canonical_name"],
                    "parent_id": cat_row.get("parent_id") or None,
                    "hierarchy_level": int(cat_row.get("hierarchy_level") or 1),
                    "lmmh_major_head": cat_row.get("lmmh_major_head") or None,
                    "unit": cat_row["unit"],
                    "polarity": cat_row["polarity"],
                    "default_chart_type": cat_row.get("default_chart_type"),
                    "plain_english_summary": cat_row["plain_english_summary"],
                    "formula_or_definition": cat_row["formula_or_definition"],
                    "observations": [_obs_to_dict(o) for o in obs_list],
                }
            )

        # Catalogued indicators not yet matched numerically (still surfaced transparently for discoverability)
        unmatched_catalogue = [
            {
                "indicator_id": r["indicator_id"],
                "canonical_name": r["canonical_name"],
                "parent_id": r.get("parent_id") or None,
                "unit": r["unit"],
                "plain_english_summary": r["plain_english_summary"],
            }
            for r in pillar_cat_rows
            if not any(r["indicator_id"] in rep.best_indicators for rep in reps)
        ]

        # Build pillar comparison, multi-year trends & BE/RE/Actuals chart datasets from extracted indicators
        pillar_charts: dict[str, Any] = {}
        be_re_act_items = []
        for ind_entry in indicators_out:
            for obs in ind_entry["observations"]:
                if obs["unit"] == "INR_crore" and obs["latest_be"] is not None and obs["latest_actual"] is not None:
                    be_re_act_items.append(
                        {
                            "label": f"{ind_entry['canonical_name']} ({obs['state_code']})" if len(reps) > 1 else ind_entry["canonical_name"],
                            "indicator_id": ind_entry["indicator_id"],
                            "state_code": obs["state_code"],
                            "be": obs["latest_be"],
                            "re": obs["latest_re"],
                            "actual": obs["latest_actual"],
                            "pct_of_be": obs["pct_of_be"],
                        }
                    )
        pillar_charts["budget_vs_actual"] = be_re_act_items[:12]

        # Multi-year Actuals trajectory chart for any pillar with >=2 FY data points
        trend_series_candidates = []
        trend_fys_set: set[str] = set()
        for ind_entry in indicators_out:
            if ind_entry["unit"] != "INR_crore":
                continue
            for obs in ind_entry["observations"]:
                pts = [s for s in obs.get("series", []) if s["stage"] == "Actuals"]
                unique_fys = {s["fy"] for s in pts}
                if len(unique_fys) >= 2:
                    trend_fys_set.update(unique_fys)
                    trend_series_candidates.append(
                        {
                            "indicator_id": ind_entry["indicator_id"],
                            "label": f"{ind_entry['canonical_name']} ({obs['state_code']})" if len(reps) > 1 else ind_entry["canonical_name"],
                            "pts": {s["fy"]: s["value"] for s in pts},
                            "mag": abs(obs.get("latest_actual") or 0),
                        }
                    )
        if trend_series_candidates:
            trend_labels = sorted(trend_fys_set)
            trend_series_candidates.sort(key=lambda x: x["mag"], reverse=True)
            pillar_charts["multi_year_trends"] = {
                "title": f"{p_def['label']}: Multi-Year Actuals Trajectory",
                "unit": "INR_crore",
                "labels": trend_labels,
                "series": [
                    {
                        "indicator_id": item["indicator_id"],
                        "label": item["label"],
                        "values": [item["pts"].get(fy_lbl) for fy_lbl in trend_labels],
                    }
                    for item in trend_series_candidates[:5]
                ],
            }

        # Indicator comparison / magnitude bar chart (guarantees statistical visual on EVERY pillar)
        inr_inds = [
            ind_entry
            for ind_entry in indicators_out
            if ind_entry["unit"] == "INR_crore"
            and any(o.get("latest_actual") is not None for o in ind_entry["observations"])
        ][:8]
        if inr_inds:
            if len(reps) > 1:
                pillar_charts["indicator_comparison"] = {
                    "title": f"{p_def['label']}: State Comparison (₹ Crore)",
                    "unit": "INR_crore",
                    "categories": [ind["canonical_name"] for ind in inr_inds],
                    "series": [
                        {
                            "indicator_id": "",
                            "label": r.state_name,
                            "values": [
                                next((o["latest_actual"] for o in ind["observations"] if o["state_code"] == r.state_code), None)
                                for ind in inr_inds
                            ],
                        }
                        for r in reps
                    ],
                }
            else:
                pillar_charts["indicator_comparison"] = {
                    "title": f"{p_def['label']}: Extracted Indicators Magnitude (₹ Crore)",
                    "unit": "INR_crore",
                    "categories": [ind["canonical_name"] for ind in inr_inds],
                    "series": [
                        {
                            "indicator_id": inr_inds[0]["indicator_id"],
                            "label": f"{reps[0].state_name} ({reps[0].financial_year})",
                            "values": [ind["observations"][0]["latest_actual"] for ind in inr_inds],
                        }
                    ],
                }

        # Percentage / Ratio comparison bar chart (for Deficit % GSDP, Debt % GSDP, Own Tax %, etc.)
        pct_inds = [
            ind_entry
            for ind_entry in indicators_out
            if ind_entry["unit"] == "percent"
            and any(o.get("latest_actual") is not None for o in ind_entry["observations"])
        ][:8]
        if pct_inds:
            if len(reps) > 1:
                pillar_charts["ratio_comparison"] = {
                    "title": f"{p_def['label']}: Key Ratios & Percentages (%)",
                    "unit": "percent",
                    "categories": [ind["canonical_name"] for ind in pct_inds],
                    "series": [
                        {
                            "indicator_id": "",
                            "label": r.state_name,
                            "values": [
                                next((o["latest_actual"] for o in ind["observations"] if o["state_code"] == r.state_code), None)
                                for ind in pct_inds
                            ],
                        }
                        for r in reps
                    ],
                }
            else:
                pillar_charts["ratio_comparison"] = {
                    "title": f"{p_def['label']}: Key Ratios & Percentages (%)",
                    "unit": "percent",
                    "categories": [ind["canonical_name"] for ind in pct_inds],
                    "series": [
                        {
                            "indicator_id": pct_inds[0]["indicator_id"],
                            "label": f"{reps[0].state_name} ({reps[0].financial_year})",
                            "values": [ind["observations"][0]["latest_actual"] for ind in pct_inds],
                        }
                    ],
                }

        # Leaf sub-component composition donut+bar (for single-state or first selected state)
        leaf_items = [
            {
                "indicator_id": ind["indicator_id"],
                "label": ind["canonical_name"],
                "value": ind["observations"][0]["latest_actual"],
            }
            for ind in indicators_out
            if ind["unit"] == "INR_crore"
            and ind["hierarchy_level"] >= 2
            and ind["observations"][0].get("latest_actual") is not None
            and float(ind["observations"][0]["latest_actual"]) > 0
        ][:7]
        if len(reps) == 1 and len(leaf_items) >= 2:
            pillar_charts["component_breakdown"] = {
                "title": f"{reps[0].state_name}: {p_def['short_label']} Component Mix",
                "unit": "INR_crore",
                "items": leaf_items,
            }

        # Tables belonging to this pillar
        tables_out: list[dict[str, Any]] = []
        for r in reps:
            for t in r.reconstructed_tables:
                if r.table_pillar.get(t.table_uid) == pillar_upper:
                    mapped_ids = sorted({row["match"]["indicator_id"] for row in t.rows if row.get("match")})
                    tables_out.append(
                        {
                            "table_uid": t.table_uid,
                            "report_id": t.report_id,
                            "state_code": r.state_code,
                            "state_name": r.state_name,
                            "financial_year": r.financial_year,
                            "table_id_printed": t.table_id_printed,
                            "caption": t.caption,
                            "chapter_no": t.chapter_no,
                            "section_no": t.section_no,
                            "unit_as_printed": t.unit_as_printed,
                            "unit_multiplier_to_cr": t.unit_multiplier_to_cr,
                            "pdf_pages": t.pdf_pages,
                            "printed_pages": t.printed_pages,
                            "validation_status": t.validation_status,
                            "row_count": len(t.rows),
                            "mapped_indicators": mapped_ids,
                            "source_line": t.source_line,
                            "bbox": t.bbox,
                        }
                    )

        # Audit Verdict Breakdown by Chapter/State for this Fiscal Lifecycle Stage
        pillar_findings = [f for r in reps for f in r.bundle.get("findings", []) if f.get("pillar") == pillar_upper]
        if pillar_findings:
            group_keys = sorted({f"{r.state_name}" if len(reps) > 1 else f"Sec. {f.get('section_no') or f.get('chapter_no') or 'Audit'}" for r in reps for f in r.bundle.get("findings", []) if f.get("pillar") == pillar_upper})[:10]
            pillar_charts["audit_verdict_chart"] = {
                "title": f"{p_def['label']}: Audit Observations & Good Practices",
                "unit": "count",
                "categories": group_keys,
                "series": [
                    {
                        "indicator_id": "",
                        "label": "Audit Findings",
                        "values": [
                            sum(
                                1
                                for r in reps
                                for f in r.bundle.get("findings", [])
                                if f.get("pillar") == pillar_upper
                                and (r.state_name if len(reps) > 1 else f"Sec. {f.get('section_no') or f.get('chapter_no') or 'Audit'}") == gk
                            )
                            for gk in group_keys
                        ],
                    },
                    {
                        "indicator_id": "",
                        "label": "Good Practices",
                        "values": [
                            sum(
                                1
                                for r in reps
                                for f in r.bundle.get("findings", [])
                                if f.get("pillar") == pillar_upper
                                and f.get("is_good_practice")
                                and (r.state_name if len(reps) > 1 else f"Sec. {f.get('section_no') or f.get('chapter_no') or 'Audit'}") == gk
                            )
                            for gk in group_keys
                        ],
                    },
                ],
            }

        # PDF Charts & Findings & Cleaned Recommendations in this pillar
        pdf_charts_out = [
            {"report_id": r.report_id, "state_code": r.state_code, "state_name": r.state_name, "financial_year": r.financial_year, **ch}
            for r in reps
            for ch in r.bundle.get("charts", [])
            if r.chart_pillar.get(ch["chart_uid"]) == pillar_upper
        ]

        findings_out = [
            self._enrich_finding(r, f)
            for r in reps
            for f in r.bundle.get("findings", [])
            if f.get("pillar") == pillar_upper
        ]

        recs_out = []
        for r in reps:
            for rec in r.bundle.get("recommendations", []):
                if not (
                    any(self.catalogue.indicators.get(iid, {}).get("pillar") == pillar_upper for iid in rec.get("linked_indicators", []))
                    or (pillar_upper == "OVERVIEW" and not rec.get("linked_indicators"))
                ):
                    continue
                recs_out.extend(_split_clean_recommendations(r, rec))
        recs_out.sort(key=lambda item: (0 if item.get("rec_source") == "chapter_end" else 1, -len(item.get("linked_indicators") or [])))

        pillar_tree = self._build_hierarchy_tree(reps, pillar_filter=pillar_upper)
        yoy_hist = self._build_yoy_histogram(
            reps,
            pillar_filter=pillar_upper,
            title=f"{p_def['label']}: YoY Growth Distribution Histogram",
        )
        if yoy_hist:
            pillar_charts["yoy_growth_histogram"] = yoy_hist
        be_hist = self._build_be_realisation_histogram(
            reps,
            pillar_filter=pillar_upper,
            title=f"{p_def['label']}: Budget Realisation Frequency (Actual vs BE)",
        )
        if be_hist:
            pillar_charts["be_realisation_histogram"] = be_hist
        pillar_treemap = self._build_treemap_hierarchy(
            pillar_tree,
            title=f"{p_def['label']}: Nested Parent–Child Composition",
        )

        return {
            "pillar": p_def,
            "indicators": indicators_out,
            "hierarchy_tree": pillar_tree,
            "treemap_hierarchy": pillar_treemap,
            "unmatched_catalogue": unmatched_catalogue,
            "pillar_charts": pillar_charts,
            "tables": tables_out,
            "pdf_charts": pdf_charts_out,
            "conclusions": _extract_conclusions(reps, pillar_filter=pillar_upper),
            "findings": findings_out,
            "recommendations": recs_out,
        }

    def get_indicator_detail(
        self,
        indicator_id: str,
        state_code: Optional[str] = None,
        fy: Optional[str] = None,
    ) -> dict[str, Any]:
        """Return full Evidence Drawer payload for an indicator."""
        self.refresh()
        cat_row = self.catalogue.indicators.get(indicator_id)
        if not cat_row:
            raise KeyError(f"Unknown indicator_id: {indicator_id}")

        all_reps = self._pick_latest_per_state(list(self._reports.values()), fy)
        selected_reps = self._pick_latest_per_state(
            self._select_reports(None if (not state_code or state_code.upper() == "ALL") else state_code, fy),
            fy,
        )

        # Primary observation
        primary_obs: Optional[dict[str, Any]] = None
        all_occurrences: list[dict[str, Any]] = []
        for r in selected_reps:
            if indicator_id in r.best_indicators:
                if primary_obs is None:
                    primary_obs = _obs_to_dict(r.best_indicators[indicator_id])
            for prov in r.all_provenances.get(indicator_id, []):
                all_occurrences.append(
                    {
                        "report_id": r.report_id,
                        "state_code": r.state_code,
                        "state_name": r.state_name,
                        "financial_year": r.financial_year,
                        **prov,
                    }
                )

        # Cross-state comparison across all ingested states
        state_comparisons = []
        for r in all_reps:
            if indicator_id in r.best_indicators:
                state_comparisons.append(_obs_to_dict(r.best_indicators[indicator_id]))

        # Arithmetic validation rules involving this indicator
        related_rules = [
            rule
            for rule in self.catalogue.math_rules
            if indicator_id in rule.get("left_side_expression", "")
            or indicator_id in rule.get("right_side_expression", "")
        ]

        # Related findings and recommendations across selected reports
        related_findings = [
            self._enrich_finding(r, f)
            for r in selected_reps
            for f in r.bundle.get("findings", [])
            if indicator_id in f.get("linked_indicators", [])
        ]
        related_recs = []
        for r in selected_reps:
            for rec in r.bundle.get("recommendations", []):
                if indicator_id in rec.get("linked_indicators", []):
                    related_recs.extend(_split_clean_recommendations(r, rec))

        return {
            "catalogue": cat_row,
            "primary_observation": primary_obs,
            "state_comparisons": state_comparisons,
            "all_occurrences": all_occurrences,
            "math_rules": related_rules,
            "related_findings": related_findings,
            "related_recommendations": related_recs,
        }

    def get_table_detail(self, table_uid: str) -> dict[str, Any]:
        """Return reconstructed columns, rows, footnotes, and bounding boxes for one table."""
        self.refresh()
        for r in self._reports.values():
            tbl = r.tables_by_uid.get(table_uid)
            if tbl is not None:
                return {
                    "table_uid": tbl.table_uid,
                    "report_id": tbl.report_id,
                    "state_code": r.state_code,
                    "state_name": r.state_name,
                    "financial_year": r.financial_year,
                    "report_number": r.metadata.get("report_number"),
                    "table_id_printed": tbl.table_id_printed,
                    "caption": tbl.caption,
                    "chapter_no": tbl.chapter_no,
                    "section_no": tbl.section_no,
                    "unit_as_printed": tbl.unit_as_printed,
                    "unit_multiplier_to_cr": tbl.unit_multiplier_to_cr,
                    "pdf_pages": tbl.pdf_pages,
                    "printed_pages": tbl.printed_pages,
                    "validation_status": tbl.validation_status,
                    "validation_errors": tbl.validation_errors,
                    "source_line": tbl.source_line,
                    "footnotes": tbl.footnotes,
                    "bbox": tbl.bbox,
                    "columns": [
                        {
                            "col_idx": c.col_idx,
                            "label": c.raw_label,
                            "fy": c.fy,
                            "stage": c.stage,
                            "has_numeric_data": c.has_numeric_data,
                        }
                        for c in tbl.columns
                    ],
                    "rows": [
                        {
                            "row_idx": row["row_idx"],
                            "label": row["label"],
                            "match": row["match"],
                            "cells": [
                                {
                                    "col_idx": c["col_idx"],
                                    "text": c.get("text_as_printed", ""),
                                    "numeric_value": row["numeric_by_col"].get(c["col_idx"]),
                                    "bbox": c.get("bbox"),
                                }
                                for c in row["raw_cells"]
                            ],
                        }
                        for row in tbl.rows
                    ],
                }
        raise KeyError(f"Table not found: {table_uid}")

    def get_findings(
        self,
        state_code: Optional[str] = None,
        fy: Optional[str] = None,
        pillar: Optional[str] = None,
        q: Optional[str] = None,
        good_practice_only: bool = False,
    ) -> list[dict[str, Any]]:
        self.refresh()
        reps = self._pick_latest_per_state(
            self._select_reports(None if (not state_code or state_code.upper() == "ALL") else state_code, fy),
            fy,
        )
        q_low = (q or "").strip().lower()
        p_up = pillar.upper() if pillar and pillar.upper() != "ALL" else None
        out: list[dict[str, Any]] = []
        for r in reps:
            for f in r.bundle.get("findings", []):
                if p_up and f.get("pillar") != p_up:
                    continue
                if good_practice_only and not f.get("is_good_practice"):
                    continue
                if q_low:
                    blob = f"{f.get('title','')} {f.get('observation_text','')} {f.get('govt_reply_text','')}".lower()
                    if q_low not in blob:
                        continue
                out.append(self._enrich_finding(r, f))
        return out

    def get_recommendations(
        self,
        state_code: Optional[str] = None,
        fy: Optional[str] = None,
        pillar: Optional[str] = None,
        rec_source: Optional[str] = None,
        q: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        self.refresh()
        reps = self._pick_latest_per_state(
            self._select_reports(None if (not state_code or state_code.upper() == "ALL") else state_code, fy),
            fy,
        )
        q_low = (q or "").strip().lower()
        p_up = pillar.upper() if pillar and pillar.upper() != "ALL" else None
        out: list[dict[str, Any]] = []
        for r in reps:
            for rec in r.bundle.get("recommendations", []):
                if rec_source and rec_source.lower() != "all" and rec.get("rec_source") != rec_source:
                    continue
                if p_up:
                    linked_pillars = {
                        self.catalogue.indicators.get(iid, {}).get("pillar")
                        for iid in rec.get("linked_indicators", [])
                    }
                    if p_up not in linked_pillars:
                        continue
                for item in _split_clean_recommendations(r, rec):
                    if q_low and q_low not in item["rec_text"].lower():
                        continue
                    out.append(item)
        out.sort(key=lambda item: (0 if item.get("rec_source") == "chapter_end" else 1, -len(item.get("linked_indicators") or [])))
        return out

    def get_conclusions(
        self,
        state_code: Optional[str] = None,
        fy: Optional[str] = None,
        pillar: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        self.refresh()
        reps = self._pick_latest_per_state(
            self._select_reports(None if (not state_code or state_code.upper() == "ALL") else state_code, fy),
            fy,
        )
        p_up = pillar.upper() if pillar and pillar.upper() != "ALL" else None
        return _extract_conclusions(reps, pillar_filter=p_up)

    def get_explorer_data(
        self,
        state_code: Optional[str] = None,
        fy: Optional[str] = None,
    ) -> dict[str, Any]:
        """Return complete inventory of ALL extracted tables, PDF charts, TOC, quality, and crosswalk."""
        self.refresh()
        reps = self._pick_latest_per_state(
            self._select_reports(None if (not state_code or state_code.upper() == "ALL") else state_code, fy),
            fy,
        )
        all_tables: list[dict[str, Any]] = []
        all_charts: list[dict[str, Any]] = []
        report_inventories: list[dict[str, Any]] = []

        for r in reps:
            report_inventories.append(
                {
                    "report_id": r.report_id,
                    "state_code": r.state_code,
                    "state_name": r.state_name,
                    "financial_year": r.financial_year,
                    "report_number": r.metadata.get("report_number"),
                    "schema_version": r.metadata.get("schema_version"),
                    "total_pages": r.metadata.get("total_pages"),
                    "toc": r.bundle.get("toc", []),
                    "validation_summary": r.bundle.get("validation_summary", {}),
                    "mapped_indicators_count": len(r.best_indicators),
                }
            )
            for t in r.reconstructed_tables:
                mapped_ids = sorted({row["match"]["indicator_id"] for row in t.rows if row.get("match")})
                all_tables.append(
                    {
                        "table_uid": t.table_uid,
                        "report_id": r.report_id,
                        "state_code": r.state_code,
                        "state_name": r.state_name,
                        "financial_year": r.financial_year,
                        "pillar": r.table_pillar.get(t.table_uid, "OVERVIEW"),
                        "table_id_printed": t.table_id_printed,
                        "caption": t.caption,
                        "chapter_no": t.chapter_no,
                        "section_no": t.section_no,
                        "unit_as_printed": t.unit_as_printed,
                        "pdf_pages": t.pdf_pages,
                        "printed_pages": t.printed_pages,
                        "validation_status": t.validation_status,
                        "row_count": len(t.rows),
                        "mapped_indicators": mapped_ids,
                        "bbox": t.bbox,
                    }
                )
            for ch in r.bundle.get("charts", []):
                all_charts.append(
                    {
                        "report_id": r.report_id,
                        "state_code": r.state_code,
                        "state_name": r.state_name,
                        "financial_year": r.financial_year,
                        "pillar": r.chart_pillar.get(ch["chart_uid"], "OVERVIEW"),
                        **ch,
                    }
                )

        crosswalk_path = self.config.catalogue_dir / "crosswalk_3ch_5ch.csv"
        crosswalk = []
        if crosswalk_path.exists():
            import csv
            with crosswalk_path.open("r", encoding="utf-8", newline="") as fh:
                crosswalk = list(csv.DictReader(fh))

        return {
            "reports": report_inventories,
            "tables": all_tables,
            "pdf_charts": all_charts,
            "crosswalk": crosswalk,
            "math_rules": self.catalogue.math_rules,
        }

    def render_pdf_crop_png(
        self,
        report_id: str,
        pdf_page: int,
        x0: float,
        y0: float,
        x1: float,
        y1: float,
        dpi: int = 150,
    ) -> bytes:
        """Render a crisp cropped PNG of an exact figure/table region inside a PDF page."""
        pdf_path = self.get_pdf_path(report_id)
        safe_dpi = max(72, min(dpi, 240))
        with fitz.open(pdf_path) as doc:
            if pdf_page < 1 or pdf_page > len(doc):
                raise IndexError(f"PDF page {pdf_page} out of range (1..{len(doc)})")
            page = doc[pdf_page - 1]
            pr = page.rect
            pad = 8.0
            clip = fitz.Rect(
                max(pr.x0, min(x0, x1) - pad),
                max(pr.y0, min(y0, y1) - pad),
                min(pr.x1, max(x0, x1) + pad),
                min(pr.y1, max(y0, y1) + pad),
            )
            if clip.width < 10 or clip.height < 10:
                clip = pr
            pix = page.get_pixmap(dpi=safe_dpi, clip=clip, alpha=False)
            return pix.tobytes("png")

    def get_glossary(self, q: Optional[str] = None) -> list[dict[str, str]]:
        q_low = (q or "").strip().lower()
        items = list(self.catalogue.glossary.values())
        if q_low:
            items = [
                g
                for g in items
                if q_low in g.get("term", "").lower()
                or q_low in g.get("plain_english_definition", "").lower()
                or q_low in g.get("category", "").lower()
            ]
        return items

    def global_search(
        self,
        q: str,
        state_code: Optional[str] = None,
        fy: Optional[str] = None,
        limit: int = 30,
    ) -> dict[str, Any]:
        """Instant search across indicators, tables, findings, recommendations, and glossary."""
        self.refresh()
        term = q.strip().lower()
        if not term:
            return {"indicators": [], "tables": [], "findings": [], "recommendations": [], "glossary": []}

        reps = self._pick_latest_per_state(
            self._select_reports(None if (not state_code or state_code.upper() == "ALL") else state_code, fy),
            fy,
        )

        matched_inds = []
        for iid, row in self.catalogue.indicators.items():
            blob = f"{iid} {row['canonical_name']} {row['plain_english_summary']} {row.get('lmmh_major_head','')}".lower()
            if term in blob:
                has_extracted = any(iid in r.best_indicators for r in reps)
                matched_inds.append(
                    {
                        "indicator_id": iid,
                        "canonical_name": row["canonical_name"],
                        "pillar": row["pillar"],
                        "unit": row["unit"],
                        "has_extracted": has_extracted,
                    }
                )
        matched_inds.sort(key=lambda x: (not x["has_extracted"], x["canonical_name"]))

        matched_tables = []
        for r in reps:
            for t in r.reconstructed_tables:
                blob = f"{t.table_id_printed or ''} {t.caption}".lower()
                if term in blob:
                    matched_tables.append(
                        {
                            "table_uid": t.table_uid,
                            "report_id": r.report_id,
                            "state_code": r.state_code,
                            "state_name": r.state_name,
                            "table_id_printed": t.table_id_printed,
                            "caption": t.caption,
                            "pillar": r.table_pillar.get(t.table_uid, "OVERVIEW"),
                            "pdf_page": t.pdf_pages[0] if t.pdf_pages else 1,
                        }
                    )

        findings = self.get_findings(state_code=state_code, fy=fy, q=q)[:limit]
        recs = self.get_recommendations(state_code=state_code, fy=fy, q=q)[:limit]
        glossary = self.get_glossary(q=q)[:limit]

        return {
            "indicators": matched_inds[:limit],
            "tables": matched_tables[:limit],
            "findings": findings,
            "recommendations": recs,
            "glossary": glossary,
        }

    def get_pdf_path(self, report_id: str) -> Path:
        """Resolve local PDF path safely for an ingested report (with repo fallback)."""
        self.refresh()
        idx = self._reports.get(report_id)
        if idx is None:
            raise KeyError(f"Report not found: {report_id}")
        pdf_path = Path(idx.profile["pdf_path"])
        if pdf_path.exists():
            return pdf_path
        # Fallback to bundled validation_reports PDFs for portable repository clones
        repo_reports_dir = Path(__file__).resolve().parents[4] / "sfar_v2" / "validation_reports"
        if repo_reports_dir.exists():
            state_low = idx.state_name.lower()
            for cand in repo_reports_dir.glob("*.pdf"):
                if state_low in cand.name.lower():
                    return cand
        raise FileNotFoundError(f"Source PDF missing on disk: {pdf_path}")

    def render_pdf_page_png(
        self,
        report_id: str,
        pdf_page: int,
        dpi: int = 160,
    ) -> tuple[bytes, dict[str, float]]:
        """Render exact 1-based PDF page as crisp PNG plus page width/height metadata."""
        pdf_path = self.get_pdf_path(report_id)
        safe_dpi = max(72, min(dpi, 260))
        with fitz.open(pdf_path) as doc:
            if pdf_page < 1 or pdf_page > len(doc):
                raise IndexError(f"PDF page {pdf_page} out of range (1..{len(doc)})")
            page = doc[pdf_page - 1]
            rect = page.rect
            pix = page.get_pixmap(dpi=safe_dpi, alpha=False)
            png_bytes = pix.tobytes("png")
            return png_bytes, {
                "pdf_page": pdf_page,
                "total_pages": len(doc),
                "pdf_width_pt": float(rect.width),
                "pdf_height_pt": float(rect.height),
                "image_width_px": float(pix.width),
                "image_height_px": float(pix.height),
            }
