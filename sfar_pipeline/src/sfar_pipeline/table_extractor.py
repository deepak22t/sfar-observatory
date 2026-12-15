"""Layer 2: Dual-engine consensus table extraction, multi-page stitching, and unit normalization."""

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


def _is_total_row_label(label: str) -> bool:
    norm = normalize_label(label)
    return norm.startswith("total") or norm.startswith("grand total") or norm.startswith("sub total") or norm.startswith("net ")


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

        # Only look within 110pt above the table for caption & unit banner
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
) -> tuple[bool, str]:
    """Compare PyMuPDF extracted grid against pdfplumber tables on the same page."""
    if not plumber_tables:
        return False, "pdfplumber found 0 tables on page"

    f_r = len(fitz_rows)
    f_c = len(fitz_rows[0]) if fitz_rows else 0

    best_note = "shape mismatch"
    for pt in plumber_tables:
        p_rows = [[_clean_cell_text(c) for c in row] for row in pt if any(_clean_cell_text(c) for c in row)]
        if not p_rows:
            continue
        p_r = len(p_rows)
        p_c = len(p_rows[0])
        if abs(p_r - f_r) <= 1 and p_c == f_c:
            # Verify numeric cells match on overlapping rows
            matches = 0
            total_num = 0
            for r_i in range(min(f_r, p_r)):
                for c_i in range(f_c):
                    fv, f_miss = parse_indian_number(fitz_rows[r_i][c_i])
                    pv, p_miss = parse_indian_number(p_rows[r_i][c_i])
                    if fv is not None or pv is not None:
                        total_num += 1
                        if fv is not None and pv is not None and abs(fv - pv) <= 0.02:
                            matches += 1
            if total_num == 0 or (matches / total_num) >= 0.95:
                return True, f"consensus ok ({matches}/{total_num} numeric cells matched)"
            best_note = f"numeric mismatch ({matches}/{total_num})"
        else:
            best_note = f"shape fitz=({f_r}x{f_c}) vs plumber=({p_r}x{p_c})"
    return False, best_note


def _build_extracted_cells(
    rows_text: list[list[str]],
    cell_bboxes: list[list[Optional[BBox]]],
    unit_mult: float,
    is_count_or_pct_cols: dict[int, bool],
) -> list[list[ExtractedCell]]:
    out_rows: list[list[ExtractedCell]] = []
    for r_idx, row in enumerate(rows_text):
        out_row: list[ExtractedCell] = []
        for c_idx, txt in enumerate(row):
            bbox = cell_bboxes[r_idx][c_idx] if r_idx < len(cell_bboxes) and c_idx < len(cell_bboxes[r_idx]) else None
            # Preserve HoA codes / year ranges (e.g. 4059-60-051, 2024-25, 5-10) as non-numeric!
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
                )
            )
        out_rows.append(out_row)
    return out_rows


def _detect_non_monetary_columns(headers: list[str], unit_code: str) -> tuple[str, float, dict[int, bool]]:
    """Catch count-only tables mislabeled as ₹ in crore (like Tables 2.4, 3.12, 3.14)."""
    non_money: dict[int, bool] = {}
    for idx, h in enumerate(headers):
        low = h.lower()
        if any(k in low for k in ["no. of", "number of", "count", "sl. no", "sl no", "percentage", "%", "share", "days", "year"]):
            non_money[idx] = True
        else:
            non_money[idx] = False

    if headers and all(non_money.get(i, False) for i in range(len(headers))):
        return "count", 1.0, non_money
    mult = {"INR_crore": 1.0, "INR_lakh": 0.01, "INR_rupee": 1e-7}.get(unit_code, 1.0)
    return unit_code, mult, non_money


def extract_and_stitch_tables(
    pdf_path: Path,
    report_id: str,
    page_map: list[PageMapEntry],
    running_headers: set[str],
    catalogue: SFARCatalogue,
    config: PipelineConfig,
) -> tuple[list[ExtractedTable], list[UnmappedAliasCandidate]]:
    """Extract tables using Dual-Engine Consensus, stitch across pages, and map indicators."""
    page_lookup = {pm.pdf_page: pm for pm in page_map}
    raw_tables: list[_RawPageTable] = []

    with fitz.open(pdf_path) as fitz_doc, pdfplumber.open(pdf_path) as plumber_doc:
        for idx in range(len(fitz_doc)):
            pdf_page = idx + 1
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

            plumber_extracted = p_page.extract_tables() or []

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

                # Derive approximate column edges and cell bboxes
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
                consensus_ok, consensus_note = _compare_with_pdfplumber(cleaned_rows, plumber_extracted)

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

    # -----------------------------------------------------------------------
    # Stateful Multi-Page Stitching
    # -----------------------------------------------------------------------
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
        headers = first.rows_text[0]
        combined_rows_text = list(first.rows_text[1:])
        combined_bboxes = list(first.cell_bboxes[1:])

        for cont in grp[1:]:
            cont_rows = cont.rows_text
            cont_boxes = cont.cell_bboxes
            # Strip repeated header row on continuation pages
            if cont_rows and [normalize_label(c) for c in cont_rows[0]] == [normalize_label(h) for h in headers]:
                cont_rows = cont_rows[1:]
                cont_boxes = cont_boxes[1:]
            # Handle mid-row page split (first column empty on first continuation row)
            if cont_rows and not cont_rows[0][0] and combined_rows_text:
                prev_last = combined_rows_text[-1]
                for c_i in range(len(prev_last)):
                    if c_i < len(cont_rows[0]) and cont_rows[0][c_i]:
                        prev_last[c_i] = f"{prev_last[c_i]} {cont_rows[0][c_i]}".strip()
                cont_rows = cont_rows[1:]
                cont_boxes = cont_boxes[1:]
            combined_rows_text.extend(cont_rows)
            combined_bboxes.extend(cont_boxes)

        unit_code_raw, _ = first.unit_info or ("INR_crore", 1.0)
        unit_code, unit_mult, non_money_cols = _detect_non_monetary_columns(headers, unit_code_raw)

        cells = _build_extracted_cells(combined_rows_text, combined_bboxes, unit_mult, non_money_cols)

        table_id_printed = f"{first.caption.kind} {first.caption.code}" if first.caption else None
        caption_str = (
            f"{first.caption.kind} {first.caption.code}: {first.caption.title}".strip(": ")
            if first.caption
            else f"Untitled Table (PDF p. {first.pdf_page})"
        )
        table_uid = f"{report_id}_T{idx:03d}"

        # Canonical indicator resolution for each row label
        mappings: list[dict[str, object]] = []
        for r_i, row in enumerate(cells):
            label = row[0].text_as_printed
            if not label or _is_total_row_label(label):
                continue
            match = catalogue.resolve_label(label, fuzzy_threshold=config.fuzzy_match_threshold)
            if match:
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
                validation_status=ValidationStatus.QUARANTINED,
                canonical_mappings=mappings,
                bbox=first.bbox,
            )
        )

    return extracted_tables, unmapped_candidates
