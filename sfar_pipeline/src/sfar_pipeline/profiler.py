"""Stage 0: PDF Profiler, 3-Track Adaptive Router, and Running Header/Footer Detector."""

from __future__ import annotations

import hashlib
from collections import Counter
from pathlib import Path

import pymupdf as fitz  # PyMuPDF
import pikepdf

from sfar_pipeline.config import PipelineConfig
from sfar_pipeline.models import ExtractionTrack, PDFProfile, PageProfile


def _compute_sha256(pdf_path: Path) -> str:
    h = hashlib.sha256()
    with pdf_path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _count_tagged_tables(struct_root: pikepdf.Object) -> int:
    """Recursively count /S /Table nodes in /StructTreeRoot (cycle-safe)."""
    count = 0
    visited: set[tuple[int, int]] = set()
    stack: list[pikepdf.Object] = [struct_root]

    while stack:
        node = stack.pop()
        if not isinstance(node, pikepdf.Dictionary):
            continue
        objgen = node.objgen
        if objgen != (0, 0):
            if objgen in visited:
                continue
            visited.add(objgen)

        if node.get("/S") == pikepdf.Name("/Table"):
            count += 1

        kids = node.get("/K")
        if kids is None:
            continue
        if isinstance(kids, pikepdf.Array):
            for child in kids:
                if isinstance(child, pikepdf.Dictionary):
                    stack.append(child)
        elif isinstance(kids, pikepdf.Dictionary):
            stack.append(kids)
    return count


def profile_pdf(pdf_path: Path, config: PipelineConfig) -> PDFProfile:
    """Profile PDF internal encoding, tagging, outlines, rotation, and scanned pages."""
    sha256 = _compute_sha256(pdf_path)

    has_struct_tree = False
    tagged_table_count = 0
    has_outlines = False
    pdf_version = "1.7"

    with pikepdf.open(pdf_path) as pk_doc:
        pdf_version = pk_doc.pdf_version
        if "/StructTreeRoot" in pk_doc.Root:
            has_struct_tree = True
            tagged_table_count = _count_tagged_tables(pk_doc.Root.StructTreeRoot)
        if "/Outlines" in pk_doc.Root:
            outlines = pk_doc.Root.Outlines
            if isinstance(outlines, pikepdf.Dictionary) and "/First" in outlines:
                has_outlines = True

    page_profiles: list[PageProfile] = []
    landscape_pages: list[int] = []
    scanned_pages: list[int] = []

    with fitz.open(pdf_path) as doc:
        total_pages = len(doc)
        for idx, page in enumerate(doc):
            pdf_page_no = idx + 1
            rect = page.rect
            w = float(rect.width)
            h = float(rect.height)
            rot = int(page.rotation)
            is_landscape = w > h
            if is_landscape:
                landscape_pages.append(pdf_page_no)

            text = page.get_text("text")
            char_count = len(text.strip())
            images = page.get_images(full=False)
            image_count = len(images)
            is_scanned = char_count < config.min_searchable_chars_per_page and image_count > 0
            if is_scanned:
                scanned_pages.append(pdf_page_no)

            drawings_count = len(page.get_drawings())
            has_tables_hint = drawings_count >= 4

            page_profiles.append(
                PageProfile(
                    pdf_page=pdf_page_no,
                    width=w,
                    height=h,
                    rotation=rot,
                    is_landscape=is_landscape,
                    char_count=char_count,
                    image_count=image_count,
                    is_scanned=is_scanned,
                    has_tables_hint=has_tables_hint,
                )
            )

    non_blank_pages = [p for p in page_profiles if p.char_count > 0 or p.image_count > 0]
    scanned_ratio = (len(scanned_pages) / len(non_blank_pages)) if non_blank_pages else 0.0

    if scanned_ratio > 0.5:
        track = ExtractionTrack.TRACK_3_SCANNED
    elif has_struct_tree and tagged_table_count >= 10:
        track = ExtractionTrack.TRACK_1_TAGGED
    else:
        track = ExtractionTrack.TRACK_2_DIGITAL_UNTAGGED

    return PDFProfile(
        pdf_path=str(pdf_path),
        pdf_sha256=sha256,
        pdf_version=pdf_version,
        total_pages=total_pages,
        has_struct_tree=has_struct_tree,
        tagged_table_count=tagged_table_count,
        has_outlines=has_outlines,
        recommended_track=track,
        landscape_pages=landscape_pages,
        scanned_pages=scanned_pages,
        page_profiles=page_profiles,
    )


def detect_running_headers(doc: fitz.Document, header_band_ratio: float = 0.085) -> set[str]:
    """Identify repeated top-of-page running headers across >=3 pages (zero regex)."""
    counter: Counter[str] = Counter()
    for page in doc:
        h = float(page.rect.height)
        blocks = page.get_text("blocks")
        for blk in blocks:
            x0, y0, x1, y1, text, *_ = blk
            if y1 <= h * header_band_ratio:
                norm = " ".join(str(text).split())
                if len(norm) >= 4:
                    counter[norm] += 1
    return {txt for txt, freq in counter.items() if freq >= 3}
