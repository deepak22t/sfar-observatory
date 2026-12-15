from pathlib import Path

from sfar_v2.config import PipelineConfig
from sfar_v2.models import BBox, ExtractedCell, ExtractedTable, ValidationStatus
from sfar_v2.table_extractor import _compare_with_pdfplumber
from sfar_v2.validator import validate_and_summarize


def _table() -> ExtractedTable:
    return ExtractedTable(
        table_uid="R_T001",
        report_id="R",
        caption="Table 1.1: Example",
        pdf_pages=[1],
        headers=["Label", "Value"],
        rows=[],
        engine_primary="pymupdf_find_tables",
        consensus_passed=True,
    )


def _config() -> PipelineConfig:
    return PipelineConfig(catalogue_dir=Path("catalogue"), output_dir=Path("output"))


def test_missing_unit_stays_unknown_instead_of_defaulting_to_crore():
    assert _table().unit_as_printed == "UNKNOWN"


def test_machine_checks_do_not_mark_a_table_human_verified():
    table = _table()
    validate_and_summarize("R", [table], [], [], _config())
    assert table.validation_status == ValidationStatus.NEEDS_REVIEW


def test_engine_agreement_without_numeric_evidence_is_not_consensus():
    passed, _ = _compare_with_pdfplumber(
        [["Category", "Description"]],
        [[["Category", "Description"]]],
        (0, 0, 100, 100),
        [(0, 0, 100, 100)],
    )
    assert passed is False


def test_other_table_on_same_page_cannot_satisfy_consensus():
    passed, note = _compare_with_pdfplumber(
        [["Revenue", "100"]],
        [[["Revenue", "100"]]],
        (0, 0, 100, 100),
        [(200, 200, 300, 300)],
    )
    assert passed is False
    assert "region" in note


def test_same_region_requires_identical_row_and_column_values():
    passed, note = _compare_with_pdfplumber(
        [["Revenue", "100"], ["Tax", "60"]],
        [[["Revenue", "100"], ["Tax", "61"]]],
        (0, 0, 100, 100),
        [(0, 0, 100, 100)],
    )
    assert passed is False
    assert "numeric mismatch" in note


def test_same_region_and_values_can_pass_machine_consensus():
    passed, note = _compare_with_pdfplumber(
        [["Revenue", "100.00"], ["Tax", "60"]],
        [[["Revenue", "100.00"], ["Tax", "60.00"]]],
        (0, 0, 100, 100),
        [(1, 1, 99, 99)],
    )
    assert passed is True
    assert "same-region" in note


def test_each_cell_retains_its_source_page():
    cell = ExtractedCell(row_idx=0, col_idx=1, text_as_printed="100", source_pdf_pages=[12])
    assert cell.source_pdf_pages == [12]


def test_each_cell_retains_its_source_box():
    box = BBox(x0=10, y0=20, x1=30, y1=40, page_width=100, page_height=100)
    cell = ExtractedCell(row_idx=0, col_idx=1, text_as_printed="100", bbox=box)
    assert cell.bbox.normalized["x0"] == 0.1
