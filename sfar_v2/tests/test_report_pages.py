from pathlib import Path

import pytest

from sfar_v2.catalogue import SFARCatalogue
from sfar_v2.config import PipelineConfig
from sfar_v2.models import PageMapEntry, ValidationStatus
from sfar_v2.table_extractor import extract_and_stitch_tables


ROOT = Path(__file__).resolve().parents[1]
REPORT_PAGES = [
    ("SFAR_Assam_2024_25.pdf", 21),
    ("SFAR_Karnataka_2024_25.pdf", 33),
    ("SFAR_Andhra_Pradesh_2022_23.pdf", 25),
    ("SFAR_Jharkhand_2022_23.pdf", 27),
    ("SFAR_Maharashtra_2023_24.pdf", 269),
]


@pytest.mark.parametrize(("filename", "pdf_page"), REPORT_PAGES)
def test_real_report_table_cells_keep_page_and_never_claim_verified(filename, pdf_page):
    pdf = ROOT / "validation_reports" / filename
    config = PipelineConfig.default()
    catalogue = SFARCatalogue(config.catalogue_dir)
    page_map = [PageMapEntry(pdf_page=pdf_page, page_type="body")]

    tables, _ = extract_and_stitch_tables(
        pdf,
        filename.removesuffix(".pdf"),
        page_map,
        set(),
        catalogue,
        config,
        pages_to_extract={pdf_page},
    )

    assert tables
    assert all(table.validation_status != ValidationStatus.HUMAN_VERIFIED for table in tables)
    assert all(cell.source_pdf_pages == [pdf_page] for table in tables for row in table.rows for cell in row)


def test_karnataka_split_columns_are_collapsed_to_the_reported_years():
    config = PipelineConfig.default()
    tables, _ = extract_and_stitch_tables(
        ROOT / "validation_reports" / "SFAR_Karnataka_2024_25.pdf",
        "SFAR_KA_2024_25",
        [PageMapEntry(pdf_page=33, page_type="body")],
        set(),
        SFARCatalogue(config.catalogue_dir),
        config,
        pages_to_extract={33},
    )
    table = next(table for table in tables if table.table_id_printed == "Table 1.5")
    revenue_receipts = next(row for row in table.rows if row[0].text_as_printed == "Revenue Receipts")

    assert len(table.headers) == 11
    assert [cell.text_as_printed for cell in revenue_receipts[1:]] == [
        "1,18,817",
        "1,33,214",
        "1,47,000",
        "1,64,979",
        "1,75,442",
        "1,56,716",
        "1,95,762",
        "2,29,080",
        "2,33,343",
        "2,58,153",
    ]


@pytest.mark.parametrize(
    ("filename", "pdf_page", "expected_columns", "row_label", "expected_values"),
    [
        (
            "SFAR_Andhra_Pradesh_2022_23.pdf",
            25,
            6,
            "Tax Revenue",
            ["1,06,365", "1,24,100", "1,16,202 (93.64)", "8.82"],
        ),
        (
            "SFAR_Jharkhand_2022_23.pdf",
            27,
            7,
            "Tax Revenue",
            ["49,024.26", "51,856.58", "56,521.63", "109.00", "14.36"],
        ),
        (
            "SFAR_Maharashtra_2023_24.pdf",
            269,
            7,
            "Tax revenue",
            ["337487.28", "362705.88", "373693.12", "103.03", "9.24"],
        ),
    ],
)
def test_legacy_and_new_report_tables_keep_their_printed_columns(
    filename, pdf_page, expected_columns, row_label, expected_values
):
    config = PipelineConfig.default()
    tables, _ = extract_and_stitch_tables(
        ROOT / "validation_reports" / filename,
        filename.removesuffix(".pdf"),
        [PageMapEntry(pdf_page=pdf_page, page_type="body")],
        set(),
        SFARCatalogue(config.catalogue_dir),
        config,
        pages_to_extract={pdf_page},
    )
    table = next(table for table in tables if table.table_id_printed == "Table 1.2")
    label_idx = next(
        (i, row)
        for row in table.rows
        for i, c in enumerate(row[:2])
        if c.text_as_printed == row_label
    )
    col_i, row = label_idx

    assert len(table.headers) == expected_columns
    assert [cell.text_as_printed for cell in row[col_i + 1 :] if cell.text_as_printed] == expected_values
