"""Unit tests for deterministic mathematical roll-up and unit magnitude gates."""

from sfar_v2.config import PipelineConfig
from sfar_v2.models import ExtractedCell, ExtractedTable, ValidationStatus
from sfar_v2.validator import validate_and_summarize, validate_table_math


def _cell(r: int, c: int, txt: str, val: float | None = None) -> ExtractedCell:
    return ExtractedCell(
        row_idx=r,
        col_idx=c,
        text_as_printed=txt,
        numeric_value=val,
        is_numeric=val is not None,
    )


def test_vertical_rollup_pass_and_subtotal_exclusion() -> None:
    cfg = PipelineConfig.default()
    tab = ExtractedTable(
        table_uid="T1",
        report_id="R1",
        table_id_printed="Table 1.5",
        caption="Table 1.5: Revenue Receipts",
        pdf_pages=[10],
        headers=["Component", "2024-25"],
        rows=[
            [_cell(0, 0, "Own Tax"), _cell(0, 1, "100.00", 100.0)],
            [_cell(1, 0, "Non Tax"), _cell(1, 1, "50.00", 50.0)],
            [_cell(2, 0, "Sub Total State Own"), _cell(2, 1, "150.00", 150.0)],
            [_cell(3, 0, "Central Transfers"), _cell(3, 1, "50.00", 50.0)],
            [_cell(4, 0, "Total"), _cell(4, 1, "200.00", 200.0)],
        ],
        engine_primary="test",
        consensus_passed=True,
    )
    assert validate_table_math(tab, cfg) == []
    summary = validate_and_summarize("R1", [tab], [], [], cfg)
    assert tab.validation_status == ValidationStatus.NEEDS_REVIEW
    assert summary.machine_check_passed_tables == 1
    assert summary.verified_tables == 0
    assert summary.review_required_tables == 1


def test_vertical_rollup_failure_and_unit_guard_quarantine() -> None:
    cfg = PipelineConfig.default()
    tab = ExtractedTable(
        table_uid="T2",
        report_id="R1",
        table_id_printed="Appendix 2.13",
        caption="Appendix 2.13: Misclassification",
        unit_as_printed="INR_crore",
        pdf_pages=[162],
        headers=["Head", "Amount"],
        rows=[
            [_cell(0, 0, "4059-60-051"), _cell(0, 1, "17,82,75,26,236.00", 17827526236.0)],
            [_cell(1, 0, "Total"), _cell(1, 1, "100.00", 100.0)],
        ],
        engine_primary="test",
        consensus_passed=True,
    )
    errs = validate_table_math(tab, cfg)
    assert len(errs) >= 2
    validate_and_summarize("R1", [tab], [], [], cfg)
    assert tab.validation_status == ValidationStatus.QUARANTINED
