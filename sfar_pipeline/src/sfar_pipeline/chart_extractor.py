"""Layer 3: Chart caption & vector label extractor with Table-First deduplication."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import pymupdf as fitz  # PyMuPDF

from sfar_pipeline.grammars import parse_caption
from sfar_pipeline.models import BBox, ChartExtraction, ExtractedTable, PageMapEntry


def extract_charts(
    pdf_path: Path,
    report_id: str,
    page_map: list[PageMapEntry],
    extracted_tables: list[ExtractedTable],
) -> list[ChartExtraction]:
    """Extract Chart X.Y metadata, vector labels, and link companion Tables."""
    page_lookup = {pm.pdf_page: pm for pm in page_map}
    charts: list[ChartExtraction] = []
    chart_seq = 0

    with fitz.open(pdf_path) as doc:
        for idx, page in enumerate(doc):
            pdf_page = idx + 1
            pm = page_lookup.get(pdf_page)
            if pm and pm.page_type in {"cover", "blank", "divider"}:
                continue

            pw = float(page.rect.width)
            ph = float(page.rect.height)
            blocks = sorted(page.get_text("blocks"), key=lambda b: (b[1], b[0]))

            for b_i, blk in enumerate(blocks):
                x0, y0, x1, y1, text, *_ = blk
                first_line = " ".join(str(text).splitlines()[0].split()) if text else ""
                cap = parse_caption(first_line)
                if not cap or cap.kind != "Chart":
                    continue

                chart_seq += 1
                chart_code = cap.code
                # Look for vector labels & Source line in nearby blocks below caption
                labels: list[str] = []
                source_line: Optional[str] = None
                box_y1 = min(ph, y1 + 260.0)

                for nb in blocks[b_i + 1 :]:
                    nx0, ny0, nx1, ny1, ntext, *_ = nb
                    if ny0 > box_y1:
                        break
                    for line in str(ntext).splitlines():
                        clean = " ".join(line.split())
                        if not clean:
                            continue
                        if clean.lower().startswith("source:"):
                            source_line = clean
                            break
                        if parse_caption(clean):
                            break
                        labels.append(clean)

                # Link companion Table by matching chart prefix or nearby page
                linked_table: Optional[str] = None
                for t in extracted_tables:
                    if t.table_id_printed and (
                        t.pdf_pages[0] == pdf_page or t.table_id_printed == f"Table {chart_code}"
                    ):
                        linked_table = t.table_id_printed
                        break

                is_raster = len(labels) == 0 and len(page.get_images(full=False)) > 0

                charts.append(
                    ChartExtraction(
                        chart_uid=f"{report_id}_C{chart_seq:03d}",
                        chart_id_printed=f"Chart {chart_code}",
                        caption=f"Chart {chart_code}: {cap.title}".strip(": "),
                        pdf_page=pdf_page,
                        printed_page=pm.printed_page if pm else None,
                        source_line=source_line,
                        linked_table_id=linked_table,
                        extracted_labels=labels[:40],
                        is_raster_only=is_raster,
                        bbox=BBox(x0=x0, y0=y0, x1=x1, y1=min(ph, y1 + 200.0), page_width=pw, page_height=ph),
                    )
                )

    return charts
