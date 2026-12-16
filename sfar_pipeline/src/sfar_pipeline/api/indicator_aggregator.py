"""Generalized zero-regex table normalizer and multi-year indicator aggregator.

Interprets arbitrary extracted SFAR/UTFAR tables (`report_bundle.json`) regardless of
state, financial year, 3-chapter vs 5-chapter layout, or PDF column merge gaps.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

from sfar_pipeline.catalogue import SFARCatalogue, normalize_label
from sfar_pipeline.grammars import repair_comma_artifact

_PROVISIONAL_SUFFIXES = ("(pe)", "(ae)", "(fre)", "(re)", "(be)", "(p)", "(q)", "*")
_RATIO_KEYWORDS = (
    "rate of growth",
    "growth rate",
    "per cent",
    "percent",
    "percentage",
    "ratio",
    "share of",
    "buoyancy",
    "as % of",
    "to gsdp",
    "to rr",
    "to te",
    "to be",
)
_PILLAR_META: list[dict[str, str]] = [
    {
        "id": "OVERVIEW",
        "label": "Overview & Macro",
        "short_label": "Overview",
        "description": "Demographic profile, GSDP, Per Capita Income, sectoral GVA, and macro fiscal snapshot.",
    },
    {
        "id": "RECEIPTS",
        "label": "Receipts",
        "short_label": "Receipts",
        "description": "Revenue Receipts, Own-Tax & Non-Tax Revenue, Central Transfers, GST, Grants, and Capital Receipts.",
    },
    {
        "id": "EXPENDITURE",
        "label": "Expenditure",
        "short_label": "Expenditure",
        "description": "Revenue & Capital Expenditure, Committed Expenditure, Subsidies, Sectoral Outlays, and Off-Budget spending.",
    },
    {
        "id": "DEFICIT_DEBT",
        "label": "Fiscal Deficit & Debt",
        "short_label": "Deficit & Debt",
        "description": "Revenue/Fiscal/Primary Deficits, FRBM targets, Public Debt, Guarantees, Maturity & Debt Sustainability.",
    },
    {
        "id": "BUDGET_CONTROL",
        "label": "Budgetary Management",
        "short_label": "Budget Control",
        "description": "Original & Supplementary Grants, Savings, Excess Expenditure, Surrenders, Re-appropriations & Rush of Expenditure.",
    },
    {
        "id": "ACCOUNT_QUALITY",
        "label": "Quality of Accounts",
        "short_label": "Accounts Quality",
        "description": "AC/DC Bills, UCs Pending, PD Accounts, Suspense & Remittances, SNA, Reconciliations, and Transparency Disclosures.",
    },
]
PILLAR_ORDER = [p["id"] for p in _PILLAR_META]


def get_pillar_definitions() -> list[dict[str, str]]:
    """Return canonical pillar metadata in display order."""
    return list(_PILLAR_META)


def parse_fy_token(text: str) -> Optional[str]:
    """Extract canonical 'YYYY-YY' FY string from a token/cell without regex."""
    norm = text.replace("–", "-").replace("—", "-").strip()
    for part in norm.split():
        clean = part.strip(".,;:()[]{}+*$#@")
        if len(clean) == 7 and clean[4] == "-" and clean[:4].isdigit() and clean[5:].isdigit():
            y1 = int(clean[:4])
            y2 = int(clean[5:])
            if 1995 <= y1 <= 2040 and (y1 + 1) % 100 == y2:
                return clean
    return None


def parse_numeric_flexible(text: str, cell_numeric: Optional[float] = None) -> Optional[float]:
    """Parse SFAR numeric strings including provisional tags like '5,69,287 (PE)' or '-' markers."""
    raw = text.strip()
    if raw and "," in raw:
        repaired = repair_comma_artifact(raw)
        if repaired != raw:
            raw = repaired
            cell_numeric = None
    if cell_numeric is not None:
        return float(cell_numeric)
    if not raw or raw in {"-", "--", "---", "nil", "Nil", "NIL", "NA", "N.A.", "*"}:
        return None
    low = raw.lower()
    cleaned = raw
    for tag in _PROVISIONAL_SUFFIXES:
        idx = low.find(tag)
        if idx > 0:
            cleaned = cleaned[:idx].strip()
            low = cleaned.lower()
    negative = False
    if cleaned.startswith("(") and cleaned.endswith(")") and len(cleaned) > 2:
        negative = True
        cleaned = cleaned[1:-1].strip()
    cleaned = cleaned.replace(",", "").replace("₹", "").replace("%", "").strip()
    if not cleaned:
        return None
    try:
        val = float(cleaned)
        return -val if negative else val
    except ValueError:
        return None


def is_serial_marker(text: str) -> bool:
    """Detect whether a cell string is purely a table serial number like '1.', '(i)', 'a)'."""
    s = text.strip()
    if not s:
        return True
    core = s.strip("().[] ")
    if not core:
        return True
    if core.isdigit() and len(core) <= 3:
        return True
    roman_chars = set("ivxlcdmIVXLCDM")
    if len(core) <= 4 and all(ch in roman_chars for ch in core):
        return True
    if len(core) == 1 and core.isalpha():
        return True
    return False


def _strip_trailing_footnote_digits(label: str) -> str:
    """Remove trailing 1-2 digit superscript footnote markers like 'Salaries & Wages10'."""
    s = label.strip()
    if len(s) < 5:
        return s
    # Only strip when trailing digits immediately follow a letter (superscript style), not space-separated years
    i = len(s)
    while i > 0 and s[i - 1].isdigit():
        i -= 1
    digits_len = len(s) - i
    if 1 <= digits_len <= 2 and i > 3 and s[i - 1].isalpha():
        return s[:i].strip()
    return s


def _join_split_label_tokens(c0: str, c1: str) -> str:
    """Rejoin PDF-split prefix fragments like col0='S' + col1='alaries & Wages' or 'E P' + 'xpenditure on'."""
    t0 = " ".join(c0.split()).strip()
    t1 = " ".join(c1.split()).strip()
    if not t0 or is_serial_marker(t0):
        # Single-letter non-roman lowercase/uppercase split like 'S' in 'S' + 'alaries'
        if len(t0) == 1 and t0.isalpha() and t1 and t1[0].islower():
            return f"{t0}{t1}"
        return t1
    if not t1:
        return t0
    if t0.lower() == t1.lower():
        return t0
    # Typical PDF vertical sliver split: short col0 (<=3 chars) + col1 starting lowercase
    if len(t0) <= 3 and t1[0].islower():
        return f"{t0}{t1}"
    return f"{t0} {t1}".strip()


def _detect_stage(header_text: str) -> str:
    """Classify fiscal column stage from header text (no regex)."""
    low = header_text.lower()
    if "to gsdp" in low or "% of gsdp" in low or "percent of gsdp" in low or ("gsdp" in low and "%" in low):
        return "Pct_GSDP"
    if "to be" in low or "actuals to be" in low or "percentage of actuals" in low:
        return "Pct_BE"
    if "(be" in low or "budget estimate" in low or " be " in f" {low} " or low.endswith(" be"):
        return "BE"
    if "(re" in low or "revised estimate" in low or " re " in f" {low} " or low.endswith(" re"):
        return "RE"
    if "actual" in low:
        return "Actuals"
    if "increase" in low or "decrease" in low or "variation" in low or "growth" in low or "yoy" in low:
        return "Delta_Pct"
    return "Actuals"


@dataclass
class TableColumn:
    col_idx: int
    raw_label: str
    fy: Optional[str]
    stage: str
    has_numeric_data: bool


@dataclass
class ReconstructedTable:
    table_uid: str
    report_id: str
    table_id_printed: Optional[str]
    caption: str
    chapter_no: Optional[str]
    section_no: Optional[str]
    unit_as_printed: str
    unit_multiplier_to_cr: float
    pdf_pages: list[int]
    printed_pages: list[int]
    validation_status: str
    validation_errors: list[str]
    source_line: Optional[str]
    footnotes: list[str]
    bbox: Optional[dict[str, Any]]
    columns: list[TableColumn]
    label_col_idx: int
    rows: list[dict[str, Any]]


@dataclass
class IndicatorObservation:
    report_id: str
    state_code: str
    state_or_ut: str
    financial_year: str
    indicator_id: str
    canonical_name: str
    pillar: str
    unit: str
    unit_as_printed: str
    raw_label: str
    match_method: str
    confidence: float
    validation_status: str
    table_uid: str
    table_id_printed: Optional[str]
    caption: str
    chapter_no: Optional[str]
    section_no: Optional[str]
    pdf_page: int
    printed_page: Optional[int]
    bbox: Optional[dict[str, Any]]
    source_line: Optional[str]
    footnotes: list[str]
    series: list[dict[str, Any]] = field(default_factory=list)
    latest_actual: Optional[float] = None
    prev_actual: Optional[float] = None
    latest_be: Optional[float] = None
    latest_re: Optional[float] = None
    pct_of_be: Optional[float] = None
    pct_of_gsdp: Optional[float] = None
    yoy_pct: Optional[float] = None
    cagr_pct: Optional[float] = None
    score: float = 0.0


def _unit_compatible(label_text: str, subheader_text: str, caption_text: str, indicator_unit: str) -> bool:
    """Prevent ratio/growth/FRBM rows from overwriting currency indicators and vice-versa."""
    low = label_text.lower()
    sub_low = subheader_text.lower()
    cap_low = caption_text.lower()

    is_ratio_row = any(k in low for k in _RATIO_KEYWORDS)
    is_ratio_sub = any(k in sub_low for k in ("rate of growth", "growth", "buoyancy", "per cent", "percentage", "ratio"))
    is_frbm_target_tbl = ("frbm" in cap_low and "target" in cap_low) or ("compliance with provisions" in cap_low)

    if (is_ratio_row or is_ratio_sub or is_frbm_target_tbl) and indicator_unit in {"INR_crore", "INR", "crore", "count"}:
        return False
    if not is_ratio_row and not is_ratio_sub and indicator_unit == "percent":
        if not any(w in low for w in ("growth", "rate", "ratio", "buoyancy", "percent", "%", "share", "deficit")):
            return False
    return True


def _reject_compound_mismatch(raw_label: str, canonical_name: str, indicator_id: str, caption: str = "") -> bool:
    """Reject compound clauses where a parenthesized mention or generic 'Total' causes a false match."""
    low = raw_label.lower().strip()
    cap_low = caption.lower()
    if low in {"total", "sub total", "sub-total", "grand total"}:
        return True
    if "general services" in low and indicator_id == "SFAR.EXP.REV.INTEREST":
        return True
    if "(including " in low and indicator_id not in canonical_name:
        idx = low.find("(including ")
        outside = low[:idx].strip()
        if canonical_name.split("(")[0].strip().lower() not in outside:
            return True
    if "financing pattern" in low or "appropriation to contingency" in low:
        return True
    if low.startswith("net capital") and indicator_id == "SFAR.EXP.CAP.OUTLAY":
        return True
    if "interest receipts" in low and indicator_id == "SFAR.DEBT.DSA_INTEREST_TO_RR_PCT":
        return True
    if indicator_id == "SFAR.REC.REV.GOI_GRANTS" and "expenditure" in cap_low and "goi" not in low and "central" not in low:
        return True
    return False


def _match_row_label(
    merged_label: str,
    subheader_ctx: str,
    caption: str,
    catalogue: SFARCatalogue,
) -> Optional[dict[str, Any]]:
    """Resolve a cleaned row label to a canonical indicator cleanly without false positives."""
    cleaned = _strip_trailing_footnote_digits(merged_label)
    if len(cleaned) < 4 or is_serial_marker(cleaned):
        return None

    cleaned_low = cleaned.lower().strip()
    if cleaned_low in {"total", "sub total", "sub-total", "grand total"}:
        if "committed expenditure" in caption.lower():
            ind_row = catalogue.indicators.get("SFAR.EXP.REV.COMMITTED", {})
            if ind_row:
                return {
                    "indicator_id": "SFAR.EXP.REV.COMMITTED",
                    "canonical_name": ind_row["canonical_name"],
                    "pillar": ind_row["pillar"],
                    "confidence": 0.95,
                    "match_method": "contextual_total",
                }
        return None

    base_cleaned = cleaned.split("(")[0].strip() or cleaned
    cm = None
    if len(base_cleaned) >= 4 and base_cleaned != cleaned:
        base_cm = catalogue.resolve_label(base_cleaned, fuzzy_threshold=95.0)
        if base_cm is not None and (base_cm.match_method in {"exact_alias", "lmmh_code"} or base_cm.confidence >= 0.98):
            cm = base_cm
    if cm is None:
        cm = catalogue.resolve_label(cleaned, fuzzy_threshold=90.0)
    if cm is None:
        return None

    ind_row = catalogue.indicators.get(cm.indicator_id, {})
    ind_unit = ind_row.get("unit", "INR_crore")
    if not _unit_compatible(cleaned, subheader_ctx, caption, ind_unit):
        return None
    if _reject_compound_mismatch(cleaned, cm.canonical_name, cm.indicator_id, caption):
        return None

    # Guard length disparity on fuzzy/flashtext matches (ignoring parenthetical formula notes like '(Own Tax ...)')
    base_cleaned = cleaned.split("(")[0].strip() or cleaned
    norm_lbl = normalize_label(base_cleaned)
    norm_can = normalize_label(cm.canonical_name.split("(")[0])
    if cm.match_method == "fuzzy_rapidfuzz":
        if len(norm_lbl) > max(len(norm_can) * 2.1, 45) and cm.confidence < 0.99:
            return None

    return {
        "indicator_id": cm.indicator_id,
        "canonical_name": cm.canonical_name,
        "pillar": cm.pillar,
        "confidence": round(cm.confidence, 3),
        "match_method": cm.match_method,
    }


def reconstruct_table(
    raw_table: dict[str, Any],
    catalogue: SFARCatalogue,
) -> ReconstructedTable:
    """Reconstruct multi-row headers, logical columns, wrapped row labels, and safe indicator matches."""
    raw_rows: list[list[dict[str, Any]]] = raw_table.get("rows") or []
    raw_headers: list[str] = list(raw_table.get("headers") or [])
    caption = raw_table.get("caption") or f"Table on PDF p. {(raw_table.get('pdf_pages') or [1])[0]}"
    max_cols = max([len(raw_headers)] + [len(r) for r in raw_rows] + [0])

    while len(raw_headers) < max_cols:
        raw_headers.append("")

    # Identify top header continuation rows before first numeric data row
    header_subrows: list[int] = []
    for r_i, row in enumerate(raw_rows[:4]):
        num_count = sum(
            1
            for c in row
            if parse_numeric_flexible(c.get("text_as_printed", ""), c.get("numeric_value")) is not None
            and not parse_fy_token(c.get("text_as_printed", ""))
        )
        non_empty_texts = [c.get("text_as_printed", "").strip() for c in row if c.get("text_as_printed", "").strip()]
        if num_count == 0 and non_empty_texts:
            header_subrows.append(r_i)
        else:
            break

    col_header_parts: list[list[str]] = [[] for _ in range(max_cols)]
    for c_i in range(max_cols):
        h = " ".join(raw_headers[c_i].split())
        if h:
            col_header_parts[c_i].append(h)
        for r_i in header_subrows:
            if c_i < len(raw_rows[r_i]):
                t = " ".join(raw_rows[r_i][c_i].get("text_as_printed", "").split())
                if t:
                    col_header_parts[c_i].append(t)

    data_start = (header_subrows[-1] + 1) if header_subrows else 0
    col_has_numeric = [False] * max_cols
    for row in raw_rows[data_start:]:
        for c in row:
            ci = c.get("col_idx", 0)
            if ci < max_cols and parse_numeric_flexible(c.get("text_as_printed", ""), c.get("numeric_value")) is not None:
                col_has_numeric[ci] = True

    merged_headers: list[str] = [" ".join(parts).strip() for parts in col_header_parts]
    for c_i in range(max_cols):
        if col_has_numeric[c_i] and not merged_headers[c_i]:
            if c_i + 1 < max_cols and merged_headers[c_i + 1] and parse_fy_token(merged_headers[c_i + 1]):
                merged_headers[c_i] = merged_headers[c_i + 1]
            elif c_i - 1 >= 0 and merged_headers[c_i - 1] and parse_fy_token(merged_headers[c_i - 1]):
                merged_headers[c_i] = merged_headers[c_i - 1]
            elif c_i + 1 < max_cols and merged_headers[c_i + 1] and not col_has_numeric[c_i + 1]:
                merged_headers[c_i] = merged_headers[c_i + 1]
            elif c_i - 1 >= 0 and merged_headers[c_i - 1] and not col_has_numeric[c_i - 1]:
                merged_headers[c_i] = merged_headers[c_i - 1]

    # Forward-fill FY across contiguous stage columns & ratio-to-BE/GSDP columns
    last_fy: Optional[str] = None
    col_fys: list[Optional[str]] = []
    for c_i, h_text in enumerate(merged_headers):
        fy = parse_fy_token(h_text)
        stage_c = _detect_stage(h_text)
        if fy:
            last_fy = fy
        elif last_fy and (
            stage_c in {"BE", "RE", "Pct_BE", "Pct_GSDP"}
            or any(tok in h_text.lower() for tok in ("(be", "(re", "(actual", "budget", "revised"))
        ):
            fy = last_fy
        col_fys.append(fy)

    columns = [
        TableColumn(
            col_idx=c_i,
            raw_label=merged_headers[c_i] or f"Col {c_i + 1}",
            fy=col_fys[c_i],
            stage=_detect_stage(merged_headers[c_i]),
            has_numeric_data=col_has_numeric[c_i],
        )
        for c_i in range(max_cols)
    ]

    # Detect main label column
    label_col_idx = 0
    best_text_score = -1
    for c_i in range(min(3, max_cols)):
        text_rows = 0
        for row in raw_rows[data_start:]:
            if c_i < len(row):
                txt = row[c_i].get("text_as_printed", "").strip()
                if txt and not is_serial_marker(txt) and parse_numeric_flexible(txt, row[c_i].get("numeric_value")) is None:
                    text_rows += 1
        if text_rows > best_text_score:
            best_text_score = text_rows
            label_col_idx = c_i

    reconstructed_rows: list[dict[str, Any]] = []
    active_subheader = ""
    i = data_start
    while i < len(raw_rows):
        row = raw_rows[i]
        cells_by_col = {c["col_idx"]: c for c in row}
        c0_txt = cells_by_col.get(0, {}).get("text_as_printed", "")
        c1_txt = cells_by_col.get(1, {}).get("text_as_printed", "")
        c0_is_num = parse_numeric_flexible(c0_txt, cells_by_col.get(0, {}).get("numeric_value")) is not None

        # Reconstruct primary label cleanly across col0 + col1 fragments (e.g. 'S' + 'alaries & Wages')
        if not c0_is_num and (c0_txt.strip() or c1_txt.strip()):
            primary_txt = _join_split_label_tokens(c0_txt, c1_txt)
        else:
            primary_txt = " ".join(c1_txt.split()).strip()
            if not primary_txt or is_serial_marker(primary_txt):
                for c in row[:4]:
                    cand = " ".join(c.get("text_as_printed", "").split())
                    if cand and not is_serial_marker(cand) and parse_numeric_flexible(cand, c.get("numeric_value")) is None:
                        primary_txt = cand
                        break

        numeric_cells: dict[int, float] = {}
        for c in row:
            ci = c["col_idx"]
            val = parse_numeric_flexible(c.get("text_as_printed", ""), c.get("numeric_value"))
            if val is not None:
                if ci >= 1 and (not is_serial_marker(c.get("text_as_printed", "")) or c.get("is_numeric")):
                    numeric_cells[ci] = val

        # Look ahead 1 row for wrapped text continuation with NO numeric cells
        merged_label = primary_txt
        row_idx_val = row[0]["row_idx"] if row else i
        if i + 1 < len(raw_rows):
            nxt = raw_rows[i + 1]
            nxt_has_num = any(
                parse_numeric_flexible(c.get("text_as_printed", ""), c.get("numeric_value")) is not None
                for c in nxt
            )
            nxt_c0 = next((c.get("text_as_printed", "") for c in nxt if c["col_idx"] == 0), "")
            nxt_c1 = next((c.get("text_as_printed", "") for c in nxt if c["col_idx"] == 1), "")
            nxt_line = _join_split_label_tokens(nxt_c0, nxt_c1)
            nxt_low = nxt_line.lower() if nxt_line else ""
            is_subheader_nxt = any(k in nxt_low for k in ("growth", "rate of growth", "year-on-year", "buoyancy", "per cent", "percentage", "ratio"))
            if not nxt_has_num and nxt_line and merged_label and not is_subheader_nxt:
                # Special handling for split leading char like 'E P' + 'xpenditure on' + 'ensions'
                if merged_label.startswith("E P") and "xpenditure" in merged_label and nxt_line.lower().startswith("ensions"):
                    merged_label = merged_label.replace("E Pxpenditure", "Expenditure").strip() + " Pensions"
                elif nxt_line.lower() != merged_label.lower():
                    merged_label = f"{merged_label} {nxt_line}".strip()
                i += 1

        # Also clean common single-char PDF split artifacts ('E Pxpenditure', 'G DP', 'G SDP', 'G SVA', 'P er capita')
        if merged_label.startswith("E Pxpenditure"):
            merged_label = "Expenditure" + merged_label[len("E Pxpenditure"):]
        for broken, fixed in (
            ("G DP", "GDP"),
            ("G VA", "GVA"),
            ("G SDP", "GSDP"),
            ("G SVA", "GSVA"),
            ("P er capita", "Per capita"),
            ("G y rowth", "Growth"),
            ("G p rowth", "Growth"),
        ):
            if broken in merged_label:
                merged_label = merged_label.replace(broken, fixed)

        # Track section subheader if row has zero numeric values
        if not numeric_cells and merged_label:
            active_subheader = merged_label
            match_payload = None
        else:
            match_payload = _match_row_label(merged_label, active_subheader, caption, catalogue)

        reconstructed_rows.append(
            {
                "row_idx": row_idx_val,
                "label": merged_label,
                "subheader": active_subheader,
                "raw_cells": row,
                "numeric_by_col": numeric_cells,
                "match": match_payload,
            }
        )
        i += 1

    return ReconstructedTable(
        table_uid=raw_table["table_uid"],
        report_id=raw_table["report_id"],
        table_id_printed=raw_table.get("table_id_printed"),
        caption=caption,
        chapter_no=raw_table.get("chapter_no"),
        section_no=raw_table.get("section_no"),
        unit_as_printed=raw_table.get("unit_as_printed") or "INR_crore",
        unit_multiplier_to_cr=float(raw_table.get("unit_multiplier_to_cr") or 1.0),
        pdf_pages=list(raw_table.get("pdf_pages") or []),
        printed_pages=list(raw_table.get("printed_pages") or []),
        validation_status=raw_table.get("validation_status") or "quarantined",
        validation_errors=list(raw_table.get("validation_errors") or []),
        source_line=raw_table.get("source_line"),
        footnotes=list(raw_table.get("footnotes") or []),
        bbox=raw_table.get("bbox"),
        columns=columns,
        label_col_idx=label_col_idx,
        rows=reconstructed_rows,
    )


def _infer_numeric_fy_series(
    row: dict[str, Any],
    tbl: ReconstructedTable,
    canonical_unit: str,
    mult: float,
    report_fy: str,
) -> tuple[dict[tuple[str, str], dict[str, Any]], bool]:
    """Map numeric columns in a row to (fy, stage) using FY headers, or fallback cleanly for non-FY tables."""
    col_by_idx = {c.col_idx: c for c in tbl.columns}
    series_by_key: dict[tuple[str, str], dict[str, Any]] = {}
    has_explicit_fy = False

    for col_idx, raw_val in row["numeric_by_col"].items():
        col = col_by_idx.get(col_idx)
        if not col or not col.fy:
            continue
        has_explicit_fy = True
        val = round(raw_val * mult, 2) if (col.stage in {"Actuals", "BE", "RE"} and canonical_unit == "INR_crore") else round(raw_val, 2)
        key = (col.fy, col.stage)
        if key not in series_by_key:
            cell_bbox = next((rc.get("bbox") for rc in row["raw_cells"] if rc["col_idx"] == col_idx), None)
            series_by_key[key] = {
                "fy": col.fy,
                "stage": col.stage,
                "value": val,
                "col_label": col.raw_label,
                "bbox": cell_bbox or tbl.bbox,
            }

    if not series_by_key:
        # Non-FY tables (e.g. Demographic Table 1.1, Ch.2 Budget Control, Ch.3 Accounts Quality):
        # capture primary numeric columns against report_fy so no extracted indicator is silently dropped.
        ordered_cols = sorted(row["numeric_by_col"].items(), key=lambda kv: kv[0])
        preferred_order = sorted(
            ordered_cols,
            key=lambda kv: (
                0
                if any(
                    k in (col_by_idx.get(kv[0]).raw_label.lower() if col_by_idx.get(kv[0]) else "")
                    for k in ("actual", "amount", "state", "total", "saving", "excess", "closing", "be", "provision")
                )
                else 1,
                kv[0],
            ),
        )
        for rank_idx, (col_idx, raw_val) in enumerate(preferred_order):
            col = col_by_idx.get(col_idx)
            col_lbl = col.raw_label if col else f"Col {col_idx + 1}"
            stage_name = "Actuals" if rank_idx == 0 else (col_lbl[:24] if col_lbl else f"Col_{col_idx + 1}")
            val = round(raw_val * mult, 2) if canonical_unit == "INR_crore" else round(raw_val, 2)
            cell_bbox = next((rc.get("bbox") for rc in row["raw_cells"] if rc["col_idx"] == col_idx), None)
            series_by_key[(report_fy, stage_name)] = {
                "fy": report_fy,
                "stage": stage_name,
                "value": val,
                "col_label": col_lbl,
                "bbox": cell_bbox or tbl.bbox,
            }

    return series_by_key, has_explicit_fy


def extract_indicator_observations(
    bundle: dict[str, Any],
    reconstructed_tables: list[ReconstructedTable],
    catalogue: SFARCatalogue,
) -> tuple[dict[str, IndicatorObservation], dict[str, list[dict[str, Any]]]]:
    """Aggregate best verified + provenance-backed observations per canonical indicator for one report."""
    meta = bundle["metadata"]
    report_id = meta["report_id"]
    state_code = meta["state_code"]
    state_name = meta["state_or_ut"]
    report_fy = meta["financial_year"]

    candidates: dict[str, list[IndicatorObservation]] = {}
    all_provenances: dict[str, list[dict[str, Any]]] = {}

    for tbl in reconstructed_tables:
        caption_low = tbl.caption.lower()
        is_snapshot = "snapshot" in caption_low
        is_trend = any(w in caption_low for w in ("trend", "summary", "component", "highlight", "overview"))
        if any(w in caption_low for w in ("buoyancy", "compliance with provisions")):
            skip_inr_only = True
        else:
            skip_inr_only = False

        for row in tbl.rows:
            match = row.get("match")
            if not match:
                continue
            ind_id = match["indicator_id"]
            row_low = row["label"].lower()
            if ind_id in {"SFAR.MACRO.GSDP_GROWTH", "SFAR.MACRO.INDIA_GDP_GROWTH"}:
                if "gsdp" not in row_low and "gsva" not in row_low and "gdp" not in row_low and "gsdp" not in caption_low and "gdp" not in caption_low:
                    continue
            if ind_id == "SFAR.MACRO.GSDP_SHARE_INDIA_PCT" and "gsdp" not in row_low and "gdp" not in row_low:
                continue
            if ind_id in {"SFAR.MACRO.PCI", "SFAR.MACRO.INDIA_PCI"} and "capita" not in row_low and "pci" not in row_low:
                continue
            ind_meta = catalogue.indicators.get(ind_id, {})
            canonical_unit = ind_meta.get("unit", "INR_crore")
            if skip_inr_only and canonical_unit == "INR_crore":
                continue

            if not row["numeric_by_col"]:
                continue

            mult = tbl.unit_multiplier_to_cr if canonical_unit == "INR_crore" else 1.0
            series_by_key, has_explicit_fy = _infer_numeric_fy_series(row, tbl, canonical_unit, mult, report_fy)
            if not series_by_key:
                continue

            actuals_series = sorted(
                [v for v in series_by_key.values() if v["stage"] == "Actuals"],
                key=lambda item: item["fy"],
            )
            latest_actual = None
            prev_actual = None
            latest_be = None
            latest_re = None
            pct_of_be = None
            pct_of_gsdp = None

            actuals_by_fy = {item["fy"]: item["value"] for item in actuals_series}
            if report_fy in actuals_by_fy:
                latest_actual = actuals_by_fy[report_fy]
            elif actuals_series:
                latest_actual = actuals_series[-1]["value"]

            prior_fys = sorted(fy for fy in actuals_by_fy if fy < report_fy)
            if prior_fys:
                prev_actual = actuals_by_fy[prior_fys[-1]]
            elif len(actuals_series) >= 2:
                prev_actual = actuals_series[-2]["value"]

            for v in series_by_key.values():
                if v["fy"] == report_fy or not any(x["fy"] == report_fy for x in series_by_key.values()):
                    if v["stage"] == "BE" and latest_be is None:
                        latest_be = v["value"]
                    elif v["stage"] == "RE" and latest_re is None:
                        latest_re = v["value"]
                    elif v["stage"] == "Pct_BE" and pct_of_be is None:
                        pct_of_be = v["value"]
                    elif v["stage"] == "Pct_GSDP" and pct_of_gsdp is None:
                        pct_of_gsdp = v["value"]

            if latest_actual is None and latest_re is None and latest_be is None:
                continue

            yoy_pct = None
            if latest_actual is not None and prev_actual not in (None, 0):
                yoy_pct = round(((latest_actual - prev_actual) / abs(prev_actual)) * 100.0, 2)

            cagr_pct = None
            if len(actuals_series) >= 3:
                v_start = actuals_series[0]["value"]
                v_end = actuals_series[-1]["value"]
                n_periods = len(actuals_series) - 1
                if v_start > 0 and v_end > 0 and n_periods > 0:
                    cagr_pct = round((((v_end / v_start) ** (1.0 / n_periods)) - 1.0) * 100.0, 2)

            if pct_of_be is None and latest_actual is not None and latest_be not in (None, 0):
                pct_of_be = round((latest_actual / latest_be) * 100.0, 2)

            # Structural priority score (purely data/metadata signals, zero state/table hardcoding)
            score = 0.0
            if tbl.validation_status in {"verified", "human_verified", "needs_review"}:
                score += 24.0
            if tbl.validation_status in {"verified", "human_verified"}:
                score += 4.0
            if match["match_method"] == "exact_alias":
                score += 26.0
            elif match["match_method"] == "flashtext":
                score += 14.0
            elif match["match_method"] == "lmmh_code":
                # Individual Major Head rows (e.g. 4225 SC/ST Welfare) are sub-components, not aggregate totals
                score -= 22.0
            else:
                score += 8.0 * match["confidence"]
            if report_fy in actuals_by_fy:
                score += 60.0
            if is_snapshot:
                score += 18.0
            elif is_trend:
                score += 12.0
            if tbl.table_id_printed:
                score += 8.0
            if has_explicit_fy:
                score += 24.0
            score += min(len(actuals_series), 10) * 1.5
            if latest_be is not None:
                score += 10.0
            if tbl.chapter_no == "1":
                score += 4.0
            raw_low = row["label"].lower()
            if ind_id == "SFAR.REC.REV.GOI_GRANTS":
                if "goi" in raw_low or "government of india" in raw_low or "central" in raw_low or "contribution" in raw_low:
                    score += 20.0
                elif "from" not in raw_low:
                    score -= 20.0

            pdf_page = tbl.pdf_pages[0] if tbl.pdf_pages else 1
            printed_page = tbl.printed_pages[0] if tbl.printed_pages else None

            obs = IndicatorObservation(
                report_id=report_id,
                state_code=state_code,
                state_or_ut=state_name,
                financial_year=report_fy,
                indicator_id=ind_id,
                canonical_name=match["canonical_name"],
                pillar=match["pillar"],
                unit=canonical_unit,
                unit_as_printed=tbl.unit_as_printed,
                raw_label=row["label"],
                match_method=match["match_method"],
                confidence=match["confidence"],
                validation_status=tbl.validation_status,
                table_uid=tbl.table_uid,
                table_id_printed=tbl.table_id_printed,
                caption=tbl.caption,
                chapter_no=tbl.chapter_no,
                section_no=tbl.section_no,
                pdf_page=pdf_page,
                printed_page=printed_page,
                bbox=tbl.bbox,
                source_line=tbl.source_line,
                footnotes=tbl.footnotes,
                series=sorted(series_by_key.values(), key=lambda x: (x["fy"], x["stage"])),
                latest_actual=latest_actual,
                prev_actual=prev_actual,
                latest_be=latest_be,
                latest_re=latest_re,
                pct_of_be=pct_of_be,
                pct_of_gsdp=pct_of_gsdp,
                yoy_pct=yoy_pct,
                cagr_pct=cagr_pct,
                score=score,
            )
            candidates.setdefault(ind_id, []).append(obs)
            all_provenances.setdefault(ind_id, []).append(
                {
                    "table_uid": tbl.table_uid,
                    "table_id_printed": tbl.table_id_printed,
                    "caption": tbl.caption,
                    "chapter_no": tbl.chapter_no,
                    "section_no": tbl.section_no,
                    "pdf_page": pdf_page,
                    "printed_page": printed_page,
                    "raw_label": row["label"],
                    "match_method": match["match_method"],
                    "confidence": match["confidence"],
                    "validation_status": tbl.validation_status,
                    "latest_actual": latest_actual,
                    "series_count": len(actuals_series),
                    "bbox": tbl.bbox,
                }
            )

    best_by_indicator: dict[str, IndicatorObservation] = {}
    for ind_id, obs_list in candidates.items():
        # Filter out % growth sub-rows inside the same table when full-scale (>500 Cr) values also exist
        if any(o.unit == "INR_crore" and o.latest_actual is not None and abs(o.latest_actual) >= 500 for o in obs_list):
            obs_list = [
                o for o in obs_list
                if o.latest_actual is None or abs(o.latest_actual) >= 50
                or not any(
                    other.table_uid == o.table_uid and other.latest_actual is not None and abs(other.latest_actual) >= 500
                    for other in obs_list
                )
            ]
        obs_list.sort(key=lambda o: o.score, reverse=True)
        winner = obs_list[0]
        # Cross-enrich BE/RE/Pct_GSDP and multi-year trend points from peer consistent tables
        winner_actual_fys = {s["fy"] for s in winner.series if s["stage"] == "Actuals"}
        winner_map = {s["fy"]: s["value"] for s in winner.series if s["stage"] == "Actuals"}

        for alt in obs_list[1:]:
            if alt.validation_status not in {"verified", "human_verified", "needs_review"} and winner.validation_status in {"verified", "human_verified", "needs_review"}:
                continue
            alt_actuals = [s for s in alt.series if s["stage"] == "Actuals"]
            overlap = [s["fy"] for s in alt_actuals if s["fy"] in winner_actual_fys]
            compatible = True
            for fy in overlap:
                a_val = next(s["value"] for s in alt_actuals if s["fy"] == fy)
                w_val = winner_map[fy]
                if w_val and abs(a_val - w_val) / max(abs(w_val), 1.0) > 0.05:
                    compatible = False
                    break
            if not compatible:
                continue

            if winner.latest_be is None and alt.latest_be is not None:
                winner.latest_be = alt.latest_be
            if winner.latest_re is None and alt.latest_re is not None:
                winner.latest_re = alt.latest_re
            if winner.pct_of_be is None and alt.pct_of_be is not None:
                winner.pct_of_be = alt.pct_of_be
            if winner.pct_of_gsdp is None and alt.pct_of_gsdp is not None:
                winner.pct_of_gsdp = alt.pct_of_gsdp

            if len(alt_actuals) > len(winner_actual_fys):
                existing_keys = {(s["fy"], s["stage"]) for s in winner.series}
                for s in alt_actuals:
                    if (s["fy"], "Actuals") not in existing_keys:
                        winner.series.append(s)
                        winner_actual_fys.add(s["fy"])
                        winner_map[s["fy"]] = s["value"]
                winner.series.sort(key=lambda x: (x["fy"], x["stage"]))
                expanded_actuals = [s for s in winner.series if s["stage"] == "Actuals"]
                if len(expanded_actuals) >= 3:
                    vs, ve = expanded_actuals[0]["value"], expanded_actuals[-1]["value"]
                    if vs > 0 and ve > 0:
                        winner.cagr_pct = round((((ve / vs) ** (1.0 / (len(expanded_actuals) - 1))) - 1.0) * 100.0, 2)

        best_by_indicator[ind_id] = winner

    # Enrich missing % of GSDP consistently from extracted SFAR.MACRO.GSDP for INR_crore series
    gsdp_obs = best_by_indicator.get("SFAR.MACRO.GSDP")
    if gsdp_obs and gsdp_obs.latest_actual and gsdp_obs.latest_actual > 0:
        gsdp_val = gsdp_obs.latest_actual
        for ind_id, obs in best_by_indicator.items():
            if ind_id not in {"SFAR.MACRO.GSDP", "SFAR.MACRO.INDIA_GDP"} and obs.pct_of_gsdp is None and obs.unit == "INR_crore" and obs.latest_actual is not None:
                obs.pct_of_gsdp = round((obs.latest_actual / gsdp_val) * 100.0, 2)

    # Helper to derive YoY % growth series when only the level indicator (e.g. GSDP or India GDP) was extracted
    def _derive_yoy_growth(source_id: str, target_id: str) -> None:
        if target_id in best_by_indicator or source_id not in best_by_indicator:
            return
        src = best_by_indicator[source_id]
        pts = sorted([s for s in src.series if s["stage"] == "Actuals"], key=lambda x: x["fy"])
        if len(pts) < 2:
            return
        g_series = []
        for idx in range(1, len(pts)):
            prev_v, cur_v = pts[idx - 1]["value"], pts[idx]["value"]
            if prev_v and prev_v > 0:
                g_series.append({
                    "fy": pts[idx]["fy"],
                    "stage": "Actuals",
                    "value": round(((cur_v - prev_v) / prev_v) * 100.0, 2),
                    "col_label": pts[idx]["fy"],
                    "bbox": src.bbox,
                })
        if not g_series:
            return
        cat_row = catalogue.indicators.get(target_id, {})
        best_by_indicator[target_id] = IndicatorObservation(
            report_id=src.report_id,
            state_code=src.state_code,
            state_or_ut=src.state_or_ut,
            financial_year=src.financial_year,
            indicator_id=target_id,
            canonical_name=cat_row.get("canonical_name", target_id),
            pillar=cat_row.get("pillar", "OVERVIEW"),
            unit="percent",
            unit_as_printed="percent",
            raw_label=f"Derived YoY from {src.raw_label}",
            match_method="derived_yoy",
            confidence=0.95,
            validation_status=src.validation_status,
            table_uid=src.table_uid,
            table_id_printed=src.table_id_printed,
            caption=src.caption,
            chapter_no=src.chapter_no,
            section_no=src.section_no,
            pdf_page=src.pdf_page,
            printed_page=src.printed_page,
            bbox=src.bbox,
            source_line=src.source_line,
            footnotes=src.footnotes,
            series=g_series,
            latest_actual=g_series[-1]["value"],
            prev_actual=g_series[-2]["value"] if len(g_series) >= 2 else None,
            score=src.score - 1.0,
        )

    _derive_yoy_growth("SFAR.MACRO.GSDP", "SFAR.MACRO.GSDP_GROWTH")
    _derive_yoy_growth("SFAR.MACRO.INDIA_GDP", "SFAR.MACRO.INDIA_GDP_GROWTH")

    # Derive State Share in India's GDP (%) = GSDP / India GDP * 100
    india_obs = best_by_indicator.get("SFAR.MACRO.INDIA_GDP")
    if gsdp_obs and india_obs and "SFAR.MACRO.GSDP_SHARE_INDIA_PCT" not in best_by_indicator:
        g_map = {s["fy"]: s["value"] for s in gsdp_obs.series if s["stage"] == "Actuals"}
        i_map = {s["fy"]: s["value"] for s in india_obs.series if s["stage"] == "Actuals"}
        common_fys = sorted(set(g_map.keys()) & set(i_map.keys()))
        share_series = [
            {
                "fy": fy_k,
                "stage": "Actuals",
                "value": round((g_map[fy_k] / i_map[fy_k]) * 100.0, 2),
                "col_label": fy_k,
                "bbox": gsdp_obs.bbox,
            }
            for fy_k in common_fys
            if i_map[fy_k] and i_map[fy_k] > 0
        ]
        if share_series or (gsdp_obs.latest_actual and india_obs.latest_actual and india_obs.latest_actual > 0):
            latest_share = share_series[-1]["value"] if share_series else round((gsdp_obs.latest_actual / india_obs.latest_actual) * 100.0, 2)
            prev_share = share_series[-2]["value"] if len(share_series) >= 2 else None
            cat_row = catalogue.indicators.get("SFAR.MACRO.GSDP_SHARE_INDIA_PCT", {})
            best_by_indicator["SFAR.MACRO.GSDP_SHARE_INDIA_PCT"] = IndicatorObservation(
                report_id=gsdp_obs.report_id,
                state_code=gsdp_obs.state_code,
                state_or_ut=gsdp_obs.state_or_ut,
                financial_year=gsdp_obs.financial_year,
                indicator_id="SFAR.MACRO.GSDP_SHARE_INDIA_PCT",
                canonical_name=cat_row.get("canonical_name", "State Share in India's GDP (%)"),
                pillar="OVERVIEW",
                unit="percent",
                unit_as_printed="percent",
                raw_label="GSDP / India GDP",
                match_method="derived_ratio",
                confidence=0.98,
                validation_status=gsdp_obs.validation_status,
                table_uid=india_obs.table_uid,
                table_id_printed=india_obs.table_id_printed,
                caption=india_obs.caption,
                chapter_no=india_obs.chapter_no,
                section_no=india_obs.section_no,
                pdf_page=india_obs.pdf_page,
                printed_page=india_obs.printed_page,
                bbox=india_obs.bbox,
                source_line=india_obs.source_line,
                footnotes=india_obs.footnotes,
                series=share_series,
                latest_actual=latest_share,
                prev_actual=prev_share,
                score=india_obs.score - 0.5,
            )

    return best_by_indicator, all_provenances
