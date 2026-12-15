"""Layer 1: Report metadata, TOC extraction (/Outlines + Lark CFG), and 3-signal page map."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import pymupdf as fitz  # PyMuPDF
import pikepdf

from sfar_pipeline.config import PipelineConfig
from sfar_pipeline.grammars import parse_page_number_token, parse_section_heading
from sfar_pipeline.models import (
    PDFProfile,
    PageMapEntry,
    ReportMetadata,
    TOCEntry,
)

INDIAN_STATES_AND_UTS: dict[str, tuple[str, str]] = {
    "andhra pradesh": ("AP", "State"),
    "arunachal pradesh": ("AR", "State"),
    "assam": ("AS", "State"),
    "bihar": ("BR", "State"),
    "chhattisgarh": ("CG", "State"),
    "chattisgarh": ("CG", "State"),
    "goa": ("GA", "State"),
    "gujarat": ("GJ", "State"),
    "haryana": ("HR", "State"),
    "himachal pradesh": ("HP", "State"),
    "jharkhand": ("JH", "State"),
    "karnataka": ("KA", "State"),
    "kerala": ("KL", "State"),
    "madhya pradesh": ("MP", "State"),
    "maharashtra": ("MH", "State"),
    "manipur": ("MN", "State"),
    "meghalaya": ("ML", "State"),
    "mizoram": ("MZ", "State"),
    "nagaland": ("NL", "State"),
    "odisha": ("OD", "State"),
    "punjab": ("PB", "State"),
    "rajasthan": ("RJ", "State"),
    "sikkim": ("SK", "State"),
    "tamil nadu": ("TN", "State"),
    "telangana": ("TS", "State"),
    "tripura": ("TR", "State"),
    "uttar pradesh": ("UP", "State"),
    "uttarakhand": ("UK", "State"),
    "west bengal": ("WB", "State"),
    "jammu and kashmir": ("JK", "UT"),
    "jammu & kashmir": ("JK", "UT"),
    "delhi": ("DL", "UT"),
    "puducherry": ("PY", "UT"),
}


def _find_state_and_fy(front_text: str, pdf_name: str) -> tuple[str, str, str, Optional[str]]:
    """Detect State/UT name, code, FY, and Report No. from front matter tokens (no regex)."""
    combined = f"{front_text}\n{pdf_name}".lower()
    found_state = "Unknown"
    found_code = "XX"
    for name, (code, _) in sorted(INDIAN_STATES_AND_UTS.items(), key=lambda kv: -len(kv[0])):
        if name in combined:
            found_state = name.title().replace("Chattisgarh", "Chhattisgarh")
            found_code = code
            break

    # Detect FY token like 2024-25 or 2024–25 via character check
    fy = "Unknown"
    normalized = combined.replace("–", "-").replace("—", "-")
    for tok in normalized.split():
        clean = tok.strip(".,;:()[]")
        if len(clean) == 7 and clean[4] == "-" and clean[:4].isdigit() and clean[5:].isdigit():
            y1 = int(clean[:4])
            y2 = int(clean[5:])
            if 2000 <= y1 <= 2035 and (y1 + 1) % 100 == y2:
                fy = clean
                break

    # Detect Report No. line
    report_no: Optional[str] = None
    for line in front_text.splitlines():
        low = line.lower().strip()
        if "report no." in low or "report no " in low:
            report_no = " ".join(line.split())
            break

    return found_state, found_code, fy, report_no


def extract_outlines_toc(pdf_path: Path) -> list[TOCEntry]:
    """Extract hierarchical TOC from PDF /Outlines bookmarks via pikepdf."""
    entries: list[TOCEntry] = []
    with pikepdf.open(pdf_path) as pk_doc:
        try:
            with pk_doc.open_outline() as outline:
                def walk(items: list[pikepdf.OutlineItem], level: int) -> None:
                    for item in items:
                        title = " ".join((item.title or "").split())
                        pdf_page: Optional[int] = None
                        if item.destination is not None:
                            try:
                                if isinstance(item.destination, pikepdf.Array) and len(item.destination) > 0:
                                    page_obj = item.destination[0]
                                    idx = pk_doc.pages.index(page_obj)
                                    pdf_page = idx + 1
                            except Exception:
                                pdf_page = None
                        sec = parse_section_heading(title)
                        entries.append(
                            TOCEntry(
                                level=level,
                                section_code=sec.section_no if sec else None,
                                title=title,
                                pdf_page=pdf_page,
                                source="outlines",
                            )
                        )
                        if item.children:
                            walk(item.children, level + 1)

                walk(outline.root, 1)
        except Exception:
            return []
    return entries


def extract_toc_from_pages(doc: fitz.Document, max_front_pages: int = 15) -> list[TOCEntry]:
    """Extract TOC entries from printed Table of Contents pages using Lark CFG (zero regex)."""
    entries: list[TOCEntry] = []
    in_toc = False

    for page_idx in range(min(max_front_pages, len(doc))):
        page = doc[page_idx]
        text = page.get_text("text")
        low = text.lower()
        if "table of contents" in low or "\ncontents\n" in low or low.strip().startswith("contents"):
            in_toc = True
        elif in_toc and ("preface" in low or "executive summary" in low) and len(text) > 1200:
            # Passed into actual Preface/Exec Summary body
            if "table of contents" not in low:
                break

        if not in_toc:
            continue

        for line in text.splitlines():
            clean = " ".join(line.replace(".", " ").split())
            if not clean:
                continue
            tokens = clean.split()
            printed_page = parse_page_number_token(tokens[-1]) if tokens else None
            title_part = " ".join(tokens[:-1]) if (printed_page and len(tokens) > 1) else clean
            sec = parse_section_heading(title_part)
            if sec:
                level = sec.section_no.count(".") + 1
                entries.append(
                    TOCEntry(
                        level=level,
                        section_code=sec.section_no,
                        title=sec.title,
                        printed_page=printed_page,
                        pdf_page=None,
                        source="toc_page",
                    )
                )
            elif printed_page and len(title_part) >= 4:
                entries.append(
                    TOCEntry(
                        level=1,
                        section_code=None,
                        title=title_part,
                        printed_page=printed_page,
                        pdf_page=None,
                        source="toc_page",
                    )
                )
    return entries


def build_page_map(
    doc: fitz.Document,
    config: PipelineConfig,
    running_headers: set[str],
) -> list[PageMapEntry]:
    """Build 3-signal Printed <-> PDF page map across every page without hardcoded offsets."""
    entries: list[PageMapEntry] = []
    seen_body_start = False
    seen_appendices = False

    for idx, page in enumerate(doc):
        pdf_page = idx + 1
        h = float(page.rect.height)
        text = page.get_text("text")
        blocks = page.get_text("blocks")

        running_header: Optional[str] = None
        footer_candidates: list[str] = []

        for blk in blocks:
            _, y0, _, y1, btext, *_ = blk
            norm = " ".join(str(btext).split())
            if not norm:
                continue
            if y1 <= h * config.header_band_ratio and norm in running_headers:
                running_header = norm
            if y0 >= h * config.footer_band_ratio:
                for tok in norm.split():
                    pnum = parse_page_number_token(tok)
                    if pnum is not None:
                        footer_candidates.append(pnum)

        printed_page = footer_candidates[-1] if footer_candidates else None
        if printed_page == "1":
            seen_body_start = True
        low_text = text.lower()
        low_hdr = (running_header or "").lower()
        if "glossary" in low_hdr or "abbreviations" in low_hdr or low_text.strip().startswith("glossary") or low_text.strip().startswith("abbreviations"):
            seen_back_matter = True
        else:
            seen_back_matter = False
        if "appendi" in low_hdr or ("appendices" in low_text and len(text.strip()) < 150):
            seen_appendices = True
        if any(k in low_hdr for k in ("overview of finances", "budgetary management", "financial reporting", "chapter ")):
            seen_body_start = True

        stripped_len = len(text.strip())
        if pdf_page <= 2:
            ptype = "cover"
        elif stripped_len == 0:
            ptype = "blank"
        elif stripped_len < 160 and printed_page is None:
            ptype = "divider"
        elif printed_page and not printed_page.isdigit():
            ptype = "front_matter"
        elif seen_back_matter:
            ptype = "back_matter"
        elif seen_appendices:
            ptype = "appendix"
        elif seen_body_start or (printed_page and printed_page.isdigit()):
            ptype = "body"
        else:
            ptype = "front_matter"

        entries.append(
            PageMapEntry(
                pdf_page=pdf_page,
                printed_page=printed_page,
                page_type=ptype,
                running_header=running_header,
                confidence=1.0 if printed_page else 0.7,
            )
        )
    return entries


def extract_metadata_and_map(
    pdf_path: Path,
    profile: PDFProfile,
    config: PipelineConfig,
    running_headers: set[str],
) -> tuple[ReportMetadata, list[TOCEntry], list[PageMapEntry]]:
    """Run Layer 1 extraction on the given SFAR PDF."""
    with fitz.open(pdf_path) as doc:
        front_text = "\n".join(doc[i].get_text("text") for i in range(min(8, len(doc))))
        state, code, fy, rep_no = _find_state_and_fy(front_text, pdf_path.name)

        outlines_toc = extract_outlines_toc(pdf_path) if profile.has_outlines else []
        page_toc = extract_toc_from_pages(doc)
        toc = outlines_toc if len(outlines_toc) >= len(page_toc) else page_toc

        # Detect 3-chapter vs 5-chapter schema from TOC + text
        toc_joined = " ".join(e.title.lower() for e in toc) + " " + front_text.lower()
        schema_version = "5ch" if ("chapter iv" in toc_joined or "chapter v" in toc_joined or "chapter 4" in toc_joined or "chapter 5" in toc_joined or "public sector enterprises" in toc_joined) else "3ch"

        page_map = build_page_map(doc, config, running_headers)

    report_id = f"SFAR_{code}_{fy}".replace("-", "_")
    metadata = ReportMetadata(
        report_id=report_id,
        state_or_ut=state,
        state_code=code,
        financial_year=fy,
        report_number=rep_no,
        schema_version=schema_version,
        total_pages=profile.total_pages,
        pdf_track=profile.recommended_track,
    )
    return metadata, toc, page_map
