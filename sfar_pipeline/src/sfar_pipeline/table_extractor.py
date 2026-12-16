"""Layer 2: Dual-engine spatial consensus table extraction, multi-page stitching, and unit normalization."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import pymupdf as fitz  # PyMuPDF
import pdfplumber

from sfar_pipeline.catalogue import SFARCatalogue, normalize_label
from sfar_pipeline.config import PipelineConfig
from sfar_pipeline.grammars import (
    ParsedCaption,
    parse_caption,
    parse_indian_number,
    parse_section_heading,
    parse_unit_banner,
)
from sfar_pipeline.models import (
    BBox,
    ExtractedCell,
    ExtractedTable,
    PageMapEntry,
    UnmappedAliasCandidate,
    ValidationStatus,
)

_RATIO_LABEL_HINTS = (
    "rate of growth",
    "growth rate",
    "per cent",
    "percent",
    "percentage",
    "ratio",
    "buoyancy",
    "share of",
    "to gsdp",
    "to rr",
    "to be",
)


@dataclass
class _RawPageTable:
    pdf_page: int
    printed_page: Optional[str]
    page_width: float
    page_height: float
    bbox: BBox
    col_edges: list[float]
    rows_text: list[list[str]]
    cell_bboxes: list[list[Optional[BBox]]]
    caption: Optional[ParsedCaption]
    unit_info: Optional[tuple[str, float]]
    chapter_no: Optional[str]
    section_no: Optional[str]
    source_line: Optional[str]
    footnotes: list[str]
    consensus_passed: bool
    consensus_note: str


def _clean_cell_text(val: object) -> str:
    if val is None:
        return ""
    return " ".join(str(val).replace("\r", " ").split())


def _is_serial_token(txt: str) -> bool:
    s = txt.strip("().[] ")
    if not s:
        return True
    if s.isdigit() and len(s) <= 3:
        return True
    if len(s) <= 4 and all(ch in "ivxlcdmIVXLCDM" for ch in s):
        return True
    if len(s) == 1 and s.isalpha():
        return True
    return False


def _is_total_row_label(label: str) -> bool:
    norm = normalize_label(label)
    return norm.startswith("total") or norm.startswith("grand total") or norm.startswith("sub total") or norm.startswith("net ")


def _subcolumn_factor(headers: list[str]) -> int:
    """Detect a grid where every printed column was split into equal subcolumns."""
    occupied = [i for i, value in enumerate(headers) if _clean_cell_text(value)]
    if len(occupied) < 5:
        return 1

    gaps = [right - left for left, right in zip(occupied, occupied[1:]) if right - left > 1]
    if not gaps:
        return 1
    frequencies = {gap: gaps.count(gap) for gap in set(gaps)}
    factor = max(frequencies, key=lambda gap: (frequencies[gap], -gap))
    if frequencies[factor] < 3 or len(headers) % factor:
        return 1

    groups = [headers[i : i + factor] for i in range(0, len(headers), factor)]
    populated_groups = sum(any(_clean_cell_text(cell) for cell in group) for group in groups)
    sparse_groups = sum(sum(bool(_clean_cell_text(cell)) for cell in group) <= 2 for group in groups)
    if populated_groups < 5 or sparse_groups / len(groups) < 0.75:
        return 1
    return factor


def _header_row_count(rows: list[list[str]]) -> int:
    for index, row in enumerate(rows[:8]):
        numeric_cells = sum(parse_indian_number(cell)[0] is not None for cell in row[1:])
        if numeric_cells >= 2:
            return max(1, index)
    return 1


def _merge_header_rows(rows: list[list[str]]) -> list[str]:
    if not rows:
        return []
    width = max(map(len, rows))
    headers: list[str] = []
    for col in range(width):
        parts: list[str] = []
        for row in rows:
            text = _clean_cell_text(row[col]) if col < len(row) else ""
            if text and text not in parts:
                parts.append(text)
        header = " ".join(parts).replace(" .", ".").replace(" /", "/")
        headers.append(header)
    return headers


def _collapse_subcolumns(values: list[str], factor: int) -> list[str]:
    collapsed: list[str] = []
    for start in range(0, len(values), factor):
        parts: list[str] = []
        for value in values[start : start + factor]:
            clean = _clean_cell_text(value)
            if clean and clean not in parts:
                parts.append(clean)
        if len(parts) <= 1:
            collapsed.append(parts[0] if parts else "")
        elif all(all(char.isdigit() or char in ",.-+()₹" for char in part) for part in parts):
            collapsed.append("".join(parts))
        else:
            collapsed.append(" ".join(parts))
    return collapsed


def _collapse_subcolumn_boxes(
    rows: list[list[Optional[BBox]]], factor: int
) -> list[list[Optional[BBox]]]:
    collapsed_rows: list[list[Optional[BBox]]] = []
    for row in rows:
        collapsed_row: list[Optional[BBox]] = []
        for start in range(0, len(row), factor):
            boxes = [box for box in row[start : start + factor] if box is not None]
            if not boxes:
                collapsed_row.append(None)
                continue
            first = boxes[0]
            collapsed_row.append(
                BBox(
                    x0=min(box.x0 for box in boxes),
                    y0=min(box.y0 for box in boxes),
                    x1=max(box.x1 for box in boxes),
                    y1=max(box.y1 for box in boxes),
                    page_width=first.page_width,
                    page_height=first.page_height,
                )
            )
        collapsed_rows.append(collapsed_row)
    return collapsed_rows


def _stitch_wrapped_label_rows(
    rows: list[list[str]],
    boxes: list[list[Optional[BBox]]],
    source_pages: list[list[int]],
) -> tuple[list[list[str]], list[list[Optional[BBox]]], list[list[int]]]:
    stitched_rows: list[list[str]] = []
    stitched_boxes: list[list[Optional[BBox]]] = []
    stitched_pages: list[list[int]] = []

    for row, row_boxes, row_pages in zip(rows, boxes, source_pages):
        # Identify whether row carries label continuation in col 0 or col 1 with zero values in remaining cols
        label_col = 0
        if row and len(row) > 1 and _is_serial_token(row[0]) and row[1].strip():
            label_col = 1
        label = row[label_col].strip() if label_col < len(row) else ""
        has_values = any(
            value.strip()
            for c_idx, value in enumerate(row)
            if c_idx != label_col and not (c_idx == 0 and _is_serial_token(value))
        )
        words = label.split()
        looks_wrapped = bool(label) and (len(words) <= 5 or label[0].islower())
        is_subheader = any(
            k in label.lower()
            for k in ("growth", "rate of growth", "year-on-year", "buoyancy", "per cent", "percentage")
        )
        if (
            stitched_rows
            and looks_wrapped
            and not has_values
            and not is_subheader
            and label_col < len(stitched_rows[-1])
            and stitched_rows[-1][label_col].strip()
            and any(
                value.strip()
                for c_idx, value in enumerate(stitched_rows[-1])
                if c_idx != label_col and not (c_idx == 0 and _is_serial_token(value))
            )
        ):
            previous = stitched_rows[-1][label_col].rstrip()
            if previous.endswith("-"):
                stitched_rows[-1][label_col] = previous[:-1] + label.lstrip()
            else:
                stitched_rows[-1][label_col] = f"{previous} {label}".strip()

            old_box = stitched_boxes[-1][label_col] if label_col < len(stitched_boxes[-1]) else None
            new_box = row_boxes[label_col] if label_col < len(row_boxes) else None
            if old_box and new_box:
                stitched_boxes[-1][label_col] = BBox(
                    x0=min(old_box.x0, new_box.x0),
                    y0=min(old_box.y0, new_box.y0),
                    x1=max(old_box.x1, new_box.x1),
                    y1=max(old_box.y1, new_box.y1),
                    page_width=old_box.page_width,
                    page_height=old_box.page_height,
                )
            stitched_pages[-1][:] = sorted(set(stitched_pages[-1] + row_pages))
            continue

        stitched_rows.append(row)
        stitched_boxes.append(row_boxes)
        stitched_pages.append(row_pages)

    return stitched_rows, stitched_boxes, stitched_pages


def _table_above_metadata(
    page: fitz.Page,
    table_y0: float,
    running_headers: set[str],
    header_band_ratio: float,
) -> tuple[Optional[ParsedCaption], Optional[tuple[str, float]], Optional[str], Optional[str]]:
    """Inspect blocks immediately above a table to grab caption, unit banner, and section."""
    h = float(page.rect.height)
    blocks = sorted(page.get_text("blocks"), key=lambda b: (b[1], b[0]))
    caption: Optional[ParsedCaption] = None
    unit_info: Optional[tuple[str, float]] = None
    chapter_no: Optional[str] = None
    section_no: Optional[str] = None

    for blk in blocks:
        _, y0, _, y1, text, *_ = blk
        if y1 > table_y0 + 4:
            continue
        norm = " ".join(str(text).split())
        if not norm or (y1 <= h * header_band_ratio and norm in running_headers):
            continue

        first_line = " ".join(str(text).splitlines()[0].split()) if text else ""
        sec = parse_section_heading(first_line)
        if sec:
            chapter_no = sec.chapter_no
            section_no = sec.section_no

        if table_y0 - y1 <= 110:
            for line in str(text).splitlines():
                line_clean = " ".join(line.split())
                cap = parse_caption(line_clean)
                if cap and cap.kind in {"Table", "Appendix", "Statement"}:
                    caption = cap
                u = parse_unit_banner(line_clean)
                if u:
                    unit_info = u

    return caption, unit_info, chapter_no, section_no


def _table_below_metadata(
    page: fitz.Page,
    table_y1: float,
    footer_band_ratio: float,
) -> tuple[Optional[str], list[str]]:
    """Capture Source: line and small-font table footnotes right below a table."""
    h = float(page.rect.height)
    blocks = sorted(page.get_text("blocks"), key=lambda b: (b[1], b[0]))
    source_line: Optional[str] = None
    footnotes: list[str] = []

    for blk in blocks:
        _, y0, _, y1, text, *_ = blk
        if y0 < table_y1 - 2 or y0 >= h * footer_band_ratio:
            continue
        if y0 - table_y1 > 95:
            break
        for line in str(text).splitlines():
            clean = " ".join(line.split())
            if not clean:
                continue
            low = clean.lower()
            if low.startswith("source:") or low.startswith("source :"):
                source_line = clean
            elif clean[0] in {"*", "#", "^", "$"} or (source_line and len(clean) < 180):
                if not parse_caption(clean) and not parse_section_heading(clean):
                    footnotes.append(clean)
    return source_line, footnotes


def _compare_with_pdfplumber(
    fitz_rows: list[list[str]],
    plumber_tables: list[list[list[Optional[str]]]],
    fitz_bbox: tuple[float, float, float, float] | None = None,
    plumber_bboxes: list[tuple[float, float, float, float]] | None = None,
) -> tuple[bool, str]:
    """Compare the same table region and require both structure and cell values to agree."""
    if fitz_bbox is None or not plumber_tables or not plumber_bboxes:
        return False, "missing table region for spatial consensus"

    def overlap_ratio(a: tuple[float, ...], b: tuple[float, ...]) -> float:
        x0, y0 = max(a[0], b[0]), max(a[1], b[1])
        x1, y1 = min(a[2], b[2]), min(a[3], b[3])
        intersection = max(0.0, x1 - x0) * max(0.0, y1 - y0)
        area_a = max(0.0, a[2] - a[0]) * max(0.0, a[3] - a[1])
        area_b = max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])
        union = area_a + area_b - intersection
        return intersection / union if union else 0.0

    best_index = max(range(len(plumber_bboxes)), key=lambda i: overlap_ratio(fitz_bbox, plumber_bboxes[i]))
    region_match = overlap_ratio(fitz_bbox, plumber_bboxes[best_index])
    if region_match < 0.5:
        return False, f"no matching table region (overlap={region_match:.2f})"

    primary = [[_clean_cell_text(c) for c in row] for row in fitz_rows if any(_clean_cell_text(c) for c in row)]
    secondary = [
        [_clean_cell_text(c) for c in row]
        for row in plumber_tables[best_index]
        if any(_clean_cell_text(c) for c in row)
    ]
    if not primary or not secondary:
        return False, "empty extracted table"
    if len(primary) != len(secondary) or any(len(a) != len(b) for a, b in zip(primary, secondary)):
        return False, f"shape mismatch fitz={len(primary)} rows vs pdfplumber={len(secondary)} rows"

    numeric_cells = 0
    for r_i, (a_row, b_row) in enumerate(zip(primary, secondary)):
        for c_i, (a_cell, b_cell) in enumerate(zip(a_row, b_row)):
            a_value, _ = parse_indian_number(a_cell)
            b_value, _ = parse_indian_number(b_cell)
            if a_value is not None or b_value is not None:
                numeric_cells += 1
                if a_value is None or b_value is None or abs(a_value - b_value) > 0.02:
                    return False, f"numeric mismatch at row {r_i}, column {c_i}"
            elif " ".join(a_cell.casefold().split()) != " ".join(b_cell.casefold().split()):
                return False, f"text mismatch at row {r_i}, column {c_i}"

    if numeric_cells == 0:
        return False, "no numeric evidence for consensus"
    return True, f"same-region consensus ({numeric_cells} numeric cells, overlap={region_match:.2f})"


def _build_extracted_cells(
    rows_text: list[list[str]],
    cell_bboxes: list[list[Optional[BBox]]],
    unit_mult: float,
    is_count_or_pct_cols: dict[int, bool],
    source_pages_by_row: list[list[int]],
) -> list[list[ExtractedCell]]:
    out_rows: list[list[ExtractedCell]] = []
    for r_idx, row in enumerate(rows_text):
        out_row: list[ExtractedCell] = []
        for c_idx, txt in enumerate(row):
            bbox = cell_bboxes[r_idx][c_idx] if r_idx < len(cell_bboxes) and c_idx < len(cell_bboxes[r_idx]) else None
            if c_idx == 0 or ("-" in txt and not txt.strip().startswith("-") and not txt.strip().startswith("(-)")):
                val, miss = (None, False)
            else:
                val, miss = parse_indian_number(txt)
                if val is not None and not is_count_or_pct_cols.get(c_idx, False) and "%" not in txt:
                    val = round(val * unit_mult, 6)
            out_row.append(
                ExtractedCell(
                    row_idx=r_idx,
                    col_idx=c_idx,
                    text_as_printed=txt,
                    numeric_value=val,
                    is_numeric=val is not None,
                    is_missing_marker=miss,
                    bbox=bbox,
                    source_pdf_pages=source_pages_by_row[r_idx],
                )
            )
        out_rows.append(out_row)
    return out_rows


def _detect_non_monetary_columns(headers: list[str], unit_code: str) -> tuple[str, float, dict[int, bool]]:
    """Catch count-only / demographic / percentage tables so values aren't misscaled."""
    non_money: dict[int, bool] = {}
    for idx, h in enumerate(headers):
        low = h.lower()
        if any(k in low for k in ["no. of", "number of", "count", "sl. no", "sl no", "percentage", "%", "share", "days", "year", "national average"]):
            non_money[idx] = True
        else:
            non_money[idx] = False

    if headers and all(non_money.get(i, False) for i in range(len(headers))):
        return "count", 1.0, non_money
    mult = {"INR_crore": 1.0, "INR_lakh": 0.01, "INR_rupee": 1e-7}.get(unit_code, 1.0)
    return unit_code, mult, non_money


def _extract_descriptive_row_label(row: list[ExtractedCell]) -> str:
    """Return the descriptive label cell (skipping Sl. No. serial columns like '1.' or '(i)')."""
    if not row:
        return ""
    c0 = row[0].text_as_printed.strip()
    if c0 and not _is_serial_token(c0):
        return c0
    if len(row) > 1:
        c1 = row[1].text_as_printed.strip()
        if c1 and not _is_serial_token(c1):
            return c1
    return c0


def extract_and_stitch_tables(
    pdf_path: Path,
    report_id: str,
    page_map: list[PageMapEntry],
    running_headers: set[str],
    catalogue: SFARCatalogue,
    config: PipelineConfig,
    pages_to_extract: set[int] | None = None,
) -> tuple[list[ExtractedTable], list[UnmappedAliasCandidate]]:
    """Extract tables using Dual-Engine Spatial Consensus, stitch across pages, and map indicators."""
    page_lookup = {pm.pdf_page: pm for pm in page_map}
    raw_tables: list[_RawPageTable] = []

    with fitz.open(pdf_path) as fitz_doc, pdfplumber.open(pdf_path) as plumber_doc:
        for idx in range(len(fitz_doc)):
            pdf_page = idx + 1
            if pages_to_extract is not None and pdf_page not in pages_to_extract:
                continue
            pm = page_lookup.get(pdf_page)
            if pm and pm.page_type in {"cover", "blank", "divider", "front_matter"}:
                continue

            f_page = fitz_doc[idx]
            p_page = plumber_doc.pages[idx]
            pw = float(f_page.rect.width)
            ph = float(f_page.rect.height)

            finder = f_page.find_tables()
            if not finder or not finder.tables:
                continue

            plumber_found = p_page.find_tables()
            plumber_extracted = [table.extract() for table in plumber_found]
            plumber_bboxes = [table.bbox for table in plumber_found]

            for ftab in finder.tables:
                raw_grid = ftab.extract()
                cleaned_rows = [
                    [_clean_cell_text(c) for c in row]
                    for row in raw_grid
                    if any(_clean_cell_text(c) for c in row)
                ]
                if len(cleaned_rows) < 2 or len(cleaned_rows[0]) < 2:
                    continue

                tx0, ty0, tx1, ty1 = ftab.bbox
                tbbox = BBox(x0=tx0, y0=ty0, x1=tx1, y1=ty1, page_width=pw, page_height=ph)

                col_count = len(cleaned_rows[0])
                col_edges = [tx0 + (tx1 - tx0) * (c / col_count) for c in range(col_count + 1)]
                cell_bboxes: list[list[Optional[BBox]]] = []
                flat_cells = getattr(ftab, "cells", [])
                if len(flat_cells) == len(raw_grid) * col_count:
                    for r_i in range(len(raw_grid)):
                        if not any(_clean_cell_text(c) for c in raw_grid[r_i]):
                            continue
                        row_boxes: list[Optional[BBox]] = []
                        for c_i in range(col_count):
                            cb = flat_cells[r_i * col_count + c_i]
                            if cb:
                                row_boxes.append(BBox(x0=cb[0], y0=cb[1], x1=cb[2], y1=cb[3], page_width=pw, page_height=ph))
                            else:
                                row_boxes.append(None)
                        cell_bboxes.append(row_boxes)
                else:
                    cell_bboxes = [[None for _ in range(col_count)] for _ in cleaned_rows]

                caption, unit_info, chap, sec = _table_above_metadata(
                    f_page, ty0, running_headers, config.header_band_ratio
                )
                source_line, footnotes = _table_below_metadata(
                    f_page, ty1, config.footer_band_ratio
                )
                consensus_ok, consensus_note = _compare_with_pdfplumber(
                    cleaned_rows, plumber_extracted, ftab.bbox, plumber_bboxes
                )

                raw_tables.append(
                    _RawPageTable(
                        pdf_page=pdf_page,
                        printed_page=pm.printed_page if pm else None,
                        page_width=pw,
                        page_height=ph,
                        bbox=tbbox,
                        col_edges=col_edges,
                        rows_text=cleaned_rows,
                        cell_bboxes=cell_bboxes,
                        caption=caption,
                        unit_info=unit_info,
                        chapter_no=chap,
                        section_no=sec,
                        source_line=source_line,
                        footnotes=footnotes,
                        consensus_passed=consensus_ok,
                        consensus_note=consensus_note,
                    )
                )

    stitched_groups: list[list[_RawPageTable]] = []
    for rt in raw_tables:
        if (
            stitched_groups
            and rt.caption is None
            and rt.pdf_page == stitched_groups[-1][-1].pdf_page + 1
            and len(rt.rows_text[0]) == len(stitched_groups[-1][-1].rows_text[0])
            and abs(rt.bbox.x0 - stitched_groups[-1][-1].bbox.x0) <= config.x_alignment_tolerance_pt
        ):
            stitched_groups[-1].append(rt)
        else:
            stitched_groups.append([rt])

    extracted_tables: list[ExtractedTable] = []
    unmapped_candidates: list[UnmappedAliasCandidate] = []
    seen_norm_unmapped: set[str] = set()

    for idx, grp in enumerate(stitched_groups, start=1):
        first = grp[0]
        last = grp[-1]
        header_count = _header_row_count(first.rows_text)
        factor = max((_subcolumn_factor(row) for row in first.rows_text[:header_count]), default=1)
        raw_header_rows = first.rows_text[:header_count]
        if factor > 1:
            raw_header_rows = [_collapse_subcolumns(row, factor) for row in raw_header_rows]
        headers = _merge_header_rows(raw_header_rows)
        combined_rows_text = list(first.rows_text[header_count:])
        combined_bboxes = list(first.cell_bboxes[header_count:])
        source_pages_by_row = [[first.pdf_page] for _ in combined_rows_text]

        for cont in grp[1:]:
            cont_rows = cont.rows_text
            cont_boxes = cont.cell_bboxes
            cont_header_count = _header_row_count(cont_rows)
            raw_cont_header = cont_rows[:cont_header_count]
            if factor > 1:
                raw_cont_header = [_collapse_subcolumns(row, factor) for row in raw_cont_header]
            if cont_rows and [normalize_label(c) for c in _merge_header_rows(raw_cont_header)] == [normalize_label(h) for h in headers]:
                cont_rows = cont_rows[cont_header_count:]
                cont_boxes = cont_boxes[cont_header_count:]
            if cont_rows and not cont_rows[0][0] and combined_rows_text:
                prev_last = combined_rows_text[-1]
                for c_i in range(len(prev_last)):
                    if c_i < len(cont_rows[0]) and cont_rows[0][c_i]:
                        prev_last[c_i] = f"{prev_last[c_i]} {cont_rows[0][c_i]}".strip()
                cont_rows = cont_rows[1:]
                cont_boxes = cont_boxes[1:]
                source_pages_by_row[-1] = sorted(set(source_pages_by_row[-1] + [cont.pdf_page]))
            combined_rows_text.extend(cont_rows)
            combined_bboxes.extend(cont_boxes)
            source_pages_by_row.extend([[cont.pdf_page] for _ in cont_rows])

        if factor > 1:
            original_rows = combined_rows_text
            original_boxes = combined_bboxes
            combined_rows_text = [
                _collapse_subcolumns(row, factor) if len(row) % factor == 0 else row
                for row in original_rows
            ]
            collapsed_boxes = _collapse_subcolumn_boxes(original_boxes, factor)
            combined_bboxes = [
                collapsed_boxes[index] if len(row) % factor == 0 else row_boxes
                for index, (row, row_boxes) in enumerate(zip(original_rows, original_boxes))
            ]

        combined_rows_text, combined_bboxes, source_pages_by_row = _stitch_wrapped_label_rows(
            combined_rows_text, combined_bboxes, source_pages_by_row
        )

        unit_code_raw, _ = first.unit_info or ("UNKNOWN", 1.0)
        unit_code, unit_mult, non_money_cols = _detect_non_monetary_columns(headers, unit_code_raw)

        cells = _build_extracted_cells(
            combined_rows_text, combined_bboxes, unit_mult, non_money_cols, source_pages_by_row
        )

        table_id_printed = f"{first.caption.kind} {first.caption.code}" if first.caption else None
        caption_str = (
            f"{first.caption.kind} {first.caption.code}: {first.caption.title}".strip(": ")
            if first.caption
            else f"Untitled Table (PDF p. {first.pdf_page})"
        )
        table_uid = f"{report_id}_T{idx:03d}"

        mappings: list[dict[str, object]] = []
        for r_i, row in enumerate(cells):
            label = _extract_descriptive_row_label(row)
            if not label or len(label) < 4 or _is_serial_token(label) or _is_total_row_label(label):
                continue
            match = catalogue.resolve_label(label, fuzzy_threshold=max(config.fuzzy_match_threshold, 90.0))
            if match:
                ind_unit = catalogue.indicators.get(match.indicator_id, {}).get("unit", "INR_crore")
                is_ratio = any(k in label.lower() for k in _RATIO_LABEL_HINTS)
                if is_ratio and ind_unit in {"INR_crore", "INR", "crore", "count"}:
                    continue
                mappings.append(
                    {
                        "row_idx": r_i,
                        "raw_label": label,
                        "indicator_id": match.indicator_id,
                        "canonical_name": match.canonical_name,
                        "pillar": match.pillar,
                        "confidence": match.confidence,
                        "match_method": match.match_method,
                    }
                )
            else:
                norm = normalize_label(label)
                if norm and norm not in seen_norm_unmapped and any(c.is_numeric for c in row[1:]):
                    seen_norm_unmapped.add(norm)
                    unmapped_candidates.append(
                        UnmappedAliasCandidate(
                            raw_label=label,
                            normalized_label=norm,
                            table_id=table_id_printed,
                            chapter_no=first.chapter_no,
                            pdf_page=first.pdf_page,
                        )
                    )

        consensus_all = all(part.consensus_passed for part in grp)
        consensus_notes = "; ".join(part.consensus_note for part in grp if part.consensus_note)

        extracted_tables.append(
            ExtractedTable(
                table_uid=table_uid,
                report_id=report_id,
                table_id_printed=table_id_printed,
                caption=caption_str,
                chapter_no=first.chapter_no,
                section_no=first.section_no,
                unit_as_printed=unit_code,
                unit_multiplier_to_cr=unit_mult,
                pdf_pages=[p.pdf_page for p in grp],
                printed_pages=[p.printed_page for p in grp if p.printed_page],
                headers=headers,
                rows=cells,
                source_line=last.source_line or first.source_line,
                footnotes=last.footnotes or first.footnotes,
                engine_primary="pymupdf_find_tables",
                consensus_passed=consensus_all,
                consensus_note=consensus_notes,
                validation_status=ValidationStatus.NEEDS_REVIEW if consensus_all else ValidationStatus.QUARANTINED,
                canonical_mappings=mappings,
                bbox=first.bbox,
            )
        )

    return extracted_tables, unmapped_candidates
