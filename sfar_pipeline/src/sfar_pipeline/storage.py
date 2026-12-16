"""Persistence layer exporting JSON bundles, Exception QA CSVs, and DuckDB warehouse."""

from __future__ import annotations

import csv
import json
from pathlib import Path

import duckdb

from sfar_pipeline.models import (
    ChartExtraction,
    ExtractedTable,
    FindingBlock,
    GlossaryEntryExtracted,
    PDFProfile,
    PageMapEntry,
    ProvenanceRecord,
    RecommendationItem,
    ReportMetadata,
    TOCEntry,
    UnmappedAliasCandidate,
    ValidationStatus,
    ValidationSummary,
)


def persist_extraction_bundle(
    output_dir: Path,
    metadata: ReportMetadata,
    profile: PDFProfile,
    toc: list[TOCEntry],
    page_map: list[PageMapEntry],
    tables: list[ExtractedTable],
    table_provenances: list[ProvenanceRecord],
    charts: list[ChartExtraction],
    findings: list[FindingBlock],
    recommendations: list[RecommendationItem],
    glossary: list[GlossaryEntryExtracted],
    unmapped_aliases: list[UnmappedAliasCandidate],
    summary: ValidationSummary,
) -> Path:
    """Write report artifacts (JSON + CSV QA files + DuckDB warehouse) and return report dir."""
    report_dir = output_dir / metadata.report_id
    report_dir.mkdir(parents=True, exist_ok=True)

    bundle = {
        "metadata": metadata.model_dump(),
        "profile": profile.model_dump(exclude={"page_profiles"}),
        "toc": [t.model_dump() for t in toc],
        "page_map": [pm.model_dump() for pm in page_map],
        "validation_summary": summary.model_dump(),
        "tables": [t.model_dump() for t in tables],
        "table_provenances": [p.model_dump() for p in table_provenances],
        "charts": [c.model_dump() for c in charts],
        "findings": [f.model_dump() for f in findings],
        "recommendations": [r.model_dump() for r in recommendations],
        "glossary_extracted": [g.model_dump() for g in glossary],
    }

    (report_dir / "report_bundle.json").write_text(
        json.dumps(bundle, indent=2, ensure_ascii=False), encoding="utf-8"
    )

    # Export Quarantined Tables for Exception QA Workbench
    quarantined = [
        {
            "table_uid": t.table_uid,
            "table_id_printed": t.table_id_printed,
            "caption": t.caption,
            "pdf_pages": t.pdf_pages,
            "consensus_passed": t.consensus_passed,
            "consensus_note": t.consensus_note,
            "validation_errors": t.validation_errors,
        }
        for t in tables
        if t.validation_status == ValidationStatus.QUARANTINED
    ]
    (report_dir / "quarantined_tables.json").write_text(
        json.dumps(quarantined, indent=2, ensure_ascii=False), encoding="utf-8"
    )

    # Export Unmapped Aliases CSV for incremental alias growth
    alias_csv = report_dir / "unmapped_aliases.csv"
    with alias_csv.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["raw_label", "normalized_label", "table_id", "chapter_no", "pdf_page"])
        for ua in unmapped_aliases:
            writer.writerow([ua.raw_label, ua.normalized_label, ua.table_id or "", ua.chapter_no or "", ua.pdf_page])

    # Load into DuckDB warehouse
    db_path = output_dir / "sfar_warehouse.duckdb"
    with duckdb.connect(str(db_path)) as con:
        for tbl_name, expected_cols in (
            ("dim_report", 11),
            ("fact_table_cells", 14),
            ("fact_findings", 16),
            ("fact_recommendations", 12),
        ):
            existing = con.execute(
                "SELECT count(*) FROM information_schema.columns WHERE table_name = ?",
                [tbl_name],
            ).fetchone()[0]
            if existing and existing != expected_cols:
                con.execute(f"DROP TABLE IF EXISTS {tbl_name}")

        con.execute("""
            CREATE TABLE IF NOT EXISTS dim_report (
                report_id VARCHAR PRIMARY KEY,
                state_or_ut VARCHAR,
                state_code VARCHAR,
                financial_year VARCHAR,
                report_number VARCHAR,
                schema_version VARCHAR,
                total_pages INTEGER,
                pdf_track VARCHAR,
                source_pdf_path VARCHAR,
                source_pdf_sha256 VARCHAR,
                extraction_version VARCHAR
            )
        """)
        con.execute("DELETE FROM dim_report WHERE report_id = ?", [metadata.report_id])
        con.execute(
            "INSERT INTO dim_report VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                metadata.report_id,
                metadata.state_or_ut,
                metadata.state_code,
                metadata.financial_year,
                metadata.report_number,
                metadata.schema_version,
                metadata.total_pages,
                metadata.pdf_track.value,
                profile.pdf_path,
                profile.pdf_sha256,
                "2.0.0",
            ],
        )

        con.execute("""
            CREATE TABLE IF NOT EXISTS fact_table_cells (
                report_id VARCHAR,
                table_uid VARCHAR,
                table_id_printed VARCHAR,
                validation_status VARCHAR,
                row_idx INTEGER,
                col_idx INTEGER,
                row_label VARCHAR,
                col_header VARCHAR,
                text_as_printed VARCHAR,
                numeric_value DOUBLE,
                unit_as_printed VARCHAR,
                pdf_page INTEGER,
                source_pdf_pages_json VARCHAR,
                cell_bbox_json VARCHAR
            )
        """)
        con.execute("DELETE FROM fact_table_cells WHERE report_id = ?", [metadata.report_id])
        cell_rows = []
        for tab in tables:
            p0 = tab.pdf_pages[0]
            for r_i, row in enumerate(tab.rows):
                r_lbl = row[0].text_as_printed if row else ""
                for c_i, cell in enumerate(row):
                    c_hdr = tab.headers[c_i] if c_i < len(tab.headers) else f"col_{c_i}"
                    cell_rows.append(
                        (
                            metadata.report_id,
                            tab.table_uid,
                            tab.table_id_printed,
                            tab.validation_status.value,
                            r_i,
                            c_i,
                            r_lbl,
                            c_hdr,
                            cell.text_as_printed,
                            cell.numeric_value,
                            tab.unit_as_printed,
                            (cell.source_pdf_pages or tab.pdf_pages)[0] if (cell.source_pdf_pages or tab.pdf_pages) else p0,
                            json.dumps(cell.source_pdf_pages or tab.pdf_pages),
                            json.dumps(cell.bbox.model_dump()) if cell.bbox else None,
                        )
                    )
        if cell_rows:
            con.executemany("INSERT INTO fact_table_cells VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", cell_rows)

        con.execute("""
            CREATE TABLE IF NOT EXISTS fact_findings (
                finding_id VARCHAR PRIMARY KEY,
                report_id VARCHAR,
                chapter_no VARCHAR,
                section_no VARCHAR,
                title VARCHAR,
                pillar VARCHAR,
                is_good_practice BOOLEAN,
                pdf_page INTEGER,
                citation_text VARCHAR,
                observation_text VARCHAR,
                government_reply_text VARCHAR,
                audit_rejoinder_text VARCHAR,
                referenced_tables_json VARCHAR,
                linked_indicators_json VARCHAR,
                review_status VARCHAR,
                bbox_json VARCHAR
            )
        """)
        con.execute("DELETE FROM fact_findings WHERE report_id = ?", [metadata.report_id])
        if findings:
            con.executemany(
                "INSERT INTO fact_findings VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        f.finding_id,
                        f.report_id,
                        f.chapter_no,
                        f.section_no,
                        f.title,
                        f.pillar,
                        f.is_good_practice,
                        f.provenance.pdf_page,
                        f.provenance.citation_text,
                        f.observation_text,
                        f.govt_reply_text,
                        f.audit_rejoinder_text,
                        json.dumps(f.referenced_tables),
                        json.dumps(f.linked_indicators),
                        "needs_review",
                        json.dumps(f.provenance.bbox.model_dump()) if f.provenance.bbox else None,
                    )
                    for f in findings
                ],
            )

        con.execute("""
            CREATE TABLE IF NOT EXISTS fact_recommendations (
                rec_id VARCHAR PRIMARY KEY,
                report_id VARCHAR,
                chapter_no VARCHAR,
                section_no VARCHAR,
                rec_source VARCHAR,
                rec_text VARCHAR,
                linked_indicators_json VARCHAR,
                pdf_page INTEGER,
                citation_text VARCHAR,
                linked_findings_json VARCHAR,
                review_status VARCHAR,
                bbox_json VARCHAR
            )
        """)
        con.execute("DELETE FROM fact_recommendations WHERE report_id = ?", [metadata.report_id])
        if recommendations:
            con.executemany(
                "INSERT INTO fact_recommendations VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        r.rec_id,
                        r.report_id,
                        r.chapter_no,
                        r.section_no,
                        r.rec_source,
                        r.rec_text,
                        json.dumps(r.linked_indicators),
                        r.provenance.pdf_page,
                        r.provenance.citation_text,
                        json.dumps(r.linked_findings),
                        "needs_review",
                        json.dumps(r.provenance.bbox.model_dump()) if r.provenance.bbox else None,
                    )
                    for r in recommendations
                ],
            )

    return report_dir
