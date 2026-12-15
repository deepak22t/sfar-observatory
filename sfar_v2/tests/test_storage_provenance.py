import json

import duckdb

from sfar_v2.models import (
    BBox,
    ExtractedCell,
    ExtractedTable,
    ExtractionTrack,
    FindingBlock,
    PDFProfile,
    ProvenanceRecord,
    RecommendationItem,
    ReportMetadata,
    ValidationStatus,
    ValidationSummary,
)
from sfar_v2.storage import persist_extraction_bundle


def test_warehouse_keeps_source_hash_page_bbox_unit_and_review_status(tmp_path):
    metadata = ReportMetadata(
        report_id="SFAR_TT_2024_25",
        state_or_ut="Test State",
        state_code="TT",
        financial_year="2024-25",
        schema_version="3ch",
        total_pages=1,
        pdf_track=ExtractionTrack.TRACK_2_DIGITAL_UNTAGGED,
    )
    profile = PDFProfile(
        pdf_path="source.pdf",
        pdf_sha256="a" * 64,
        pdf_version="1.7",
        total_pages=1,
        has_struct_tree=False,
        tagged_table_count=0,
        has_outlines=False,
        recommended_track=ExtractionTrack.TRACK_2_DIGITAL_UNTAGGED,
    )
    bbox = BBox(x0=10, y0=20, x1=30, y1=40, page_width=100, page_height=100)
    table = ExtractedTable(
        table_uid="T1",
        report_id=metadata.report_id,
        caption="Table 1.1: Example",
        pdf_pages=[12],
        headers=["Metric", "Value"],
        rows=[[
            ExtractedCell(row_idx=0, col_idx=0, text_as_printed="Revenue", source_pdf_pages=[12]),
            ExtractedCell(
                row_idx=0,
                col_idx=1,
                text_as_printed="100",
                numeric_value=100,
                is_numeric=True,
                bbox=bbox,
                source_pdf_pages=[12],
            ),
        ]],
        engine_primary="test",
        validation_status=ValidationStatus.NEEDS_REVIEW,
    )
    provenance = ProvenanceRecord(target_type="FINDING", target_id="F1", pdf_page=12)
    finding = FindingBlock(
        finding_id="F1",
        report_id=metadata.report_id,
        chapter_no="1",
        section_no="1.1",
        title="Revenue",
        pillar="RECEIPTS",
        observation_text="Receipts were below estimate.",
        govt_reply_text="The department replied.",
        audit_rejoinder_text="Audit did not accept the reply.",
        provenance=provenance,
    )
    recommendation = RecommendationItem(
        rec_id="R1",
        report_id=metadata.report_id,
        chapter_no="1",
        section_no="1.1",
        rec_source="inline",
        rec_text="The department should improve tracking.",
        provenance=ProvenanceRecord(target_type="RECOMMENDATION", target_id="R1", pdf_page=12),
    )
    summary = ValidationSummary(
        report_id=metadata.report_id,
        total_tables=1,
        machine_check_passed_tables=0,
        review_required_tables=1,
        verified_tables=0,
        quarantined_tables=1,
        consensus_rate_pct=0,
        math_pass_rate_pct=100,
    )

    persist_extraction_bundle(
        tmp_path,
        metadata,
        profile,
        [],
        [],
        [table],
        [],
        [],
        [finding],
        [recommendation],
        [],
        [],
        summary,
    )

    with duckdb.connect(str(tmp_path / "sfar_warehouse.duckdb"), read_only=True) as con:
        cell = con.execute(
            "SELECT validation_status, unit_as_printed, source_pdf_pages_json, cell_bbox_json "
            "FROM fact_table_cells WHERE table_uid = 'T1' AND col_idx = 1"
        ).fetchone()
        report = con.execute(
            "SELECT source_pdf_sha256, extraction_version FROM dim_report WHERE report_id = ?",
            [metadata.report_id],
        ).fetchone()
        text_fields = con.execute(
            "SELECT observation_text, government_reply_text, audit_rejoinder_text, review_status "
            "FROM fact_findings WHERE finding_id = 'F1'"
        ).fetchone()
        rec_review = con.execute(
            "SELECT review_status FROM fact_recommendations WHERE rec_id = 'R1'"
        ).fetchone()

    assert cell[0] == "needs_review"
    assert cell[1] == "UNKNOWN"
    assert json.loads(cell[2]) == [12]
    assert json.loads(cell[3])["x0"] == 10
    assert report == ("a" * 64, "2.0.0")
    assert text_fields == (
        "Receipts were below estimate.",
        "The department replied.",
        "Audit did not accept the reply.",
        "needs_review",
    )
    assert rec_review == ("needs_review",)
