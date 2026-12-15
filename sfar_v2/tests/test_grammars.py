"""Unit tests for zero-regex Lark Context-Free Grammars."""

from sfar_v2.grammars import (
    extract_cross_references,
    parse_caption,
    parse_hoa_code,
    parse_indian_number,
    parse_page_number_token,
    parse_section_heading,
    parse_unit_banner,
)


def test_parse_indian_numbers_and_markers() -> None:
    assert parse_indian_number("₹ 1,77,446.69") == (177446.69, False)
    assert parse_indian_number("(-)22,843") == (-22843.0, False)
    assert parse_indian_number("(5.51)") == (-5.51, False)
    assert parse_indian_number("17,82,75,26,236.00") == (17827526236.0, False)
    assert parse_indian_number("Nil") == (None, True)
    assert parse_indian_number("-") == (None, True)
    assert parse_indian_number("5-10") == (None, False)


def test_parse_captions_and_sections() -> None:
    cap1 = parse_caption("Table 1.6 (a): Irregularities in collection of Revenue")
    assert cap1 is not None
    assert cap1.kind == "Table"
    assert cap1.code == "1.6(a)"

    cap2 = parse_caption("Appendix 2.13")
    assert cap2 is not None
    assert cap2.kind == "Appendix"
    assert cap2.code == "2.13"

    sec = parse_section_heading("2.5.3.1 Grant 10 - Social Welfare")
    assert sec is not None
    assert sec.chapter_no == "2"
    assert sec.section_no == "2.5.3.1"
    assert "Grant 10" in sec.title


def test_caption_keeps_colon_after_kind_and_does_not_consume_title_letter() -> None:
    parsed = parse_caption("Table: 1.2: Actual Financial Results vis-à-vis Budget estimates")
    assert parsed is not None
    assert parsed.code == "1.2"
    assert parsed.title.startswith("Actual Financial Results")


def test_parse_unit_banners_and_hoa_and_pages() -> None:
    assert parse_unit_banner("(₹ in crore)") == ("INR_crore", 1.0)
    assert parse_unit_banner("(Amount in ₹)") == ("INR_rupee", 1e-7)
    assert parse_unit_banner("(in per cent)") == ("percent", 1.0)

    hoa = parse_hoa_code("4059-60-051-0-04-132 Capital Expenses")
    assert hoa == ("4059", "4059-60-051-0-04-132")

    assert parse_page_number_token("xix") == "xix"
    assert parse_page_number_token("158") == "158"
    assert parse_page_number_token("(2)") == "2"
    assert parse_page_number_token("2024-25") is None


def test_extract_cross_references() -> None:
    txt = "As shown in Table 1.5 and Appendix 2.13 (Reference Paragraph 3.5.2)."
    xrefs = extract_cross_references(txt)
    assert xrefs["tables"] == ["1.5"]
    assert xrefs["appendices"] == ["2.13"]
    assert xrefs["paragraphs"] == ["3.5.2"]
