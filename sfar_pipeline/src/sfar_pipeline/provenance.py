"""Layer 6: Provenance compiler and standardized CAG citation generator."""

from __future__ import annotations

from sfar_pipeline.models import (
    ExtractedTable,
    ProvenanceRecord,
    ReportMetadata,
)


def build_table_provenance(table: ExtractedTable, meta: ReportMetadata) -> ProvenanceRecord:
    """Build a verifiable ProvenanceRecord + CAG citation string for an extracted table."""
    printed_span = (
        f"{table.printed_pages[0]}–{table.printed_pages[-1]}"
        if len(table.printed_pages) > 1
        else (table.printed_pages[0] if table.printed_pages else "—")
    )
    pdf_span = (
        f"{table.pdf_pages[0]}–{table.pdf_pages[-1]}"
        if len(table.pdf_pages) > 1
        else str(table.pdf_pages[0])
    )
    rep_tag = meta.report_number or f"SFAR {meta.financial_year}"
    citation = (
        f"Comptroller and Auditor General of India. State Finances Audit Report ({meta.state_or_ut}), "
        f"FY {meta.financial_year} ({rep_tag}). "
        f"{table.table_id_printed or table.caption}, "
        f"Printed p. {printed_span} (PDF p. {pdf_span})."
    )
    return ProvenanceRecord(
        target_type="TABLE",
        target_id=table.table_uid,
        chapter_no=table.chapter_no,
        section_no=table.section_no,
        table_or_appendix_id=table.table_id_printed,
        printed_page=printed_span,
        pdf_page=table.pdf_pages[0],
        bbox=table.bbox,
        footnotes=table.footnotes,
        source_line=table.source_line,
        citation_text=citation,
    )
