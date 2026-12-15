"""Typed Pydantic data models for all 7 SFAR extraction layers and validation gates."""

from __future__ import annotations

from enum import Enum
from typing import Any, Optional

from pydantic import BaseModel, Field


class ExtractionTrack(str, Enum):
    TRACK_1_TAGGED = "track_1_tagged"
    TRACK_2_DIGITAL_UNTAGGED = "track_2_digital_untagged"
    TRACK_3_SCANNED = "track_3_scanned"


class ValidationStatus(str, Enum):
    NEEDS_REVIEW = "needs_review"
    QUARANTINED = "quarantined"
    HUMAN_VERIFIED = "human_verified"


class BBox(BaseModel):
    """PDF coordinates (top-left origin in points) and normalized [0..1] box."""

    x0: float
    y0: float
    x1: float
    y1: float
    page_width: float
    page_height: float

    @property
    def normalized(self) -> dict[str, float]:
        w = self.page_width or 1.0
        h = self.page_height or 1.0
        return {
            "x0": round(self.x0 / w, 5),
            "y0": round(self.y0 / h, 5),
            "x1": round(self.x1 / w, 5),
            "y1": round(self.y1 / h, 5),
        }


class PageProfile(BaseModel):
    pdf_page: int
    width: float
    height: float
    rotation: int
    is_landscape: bool
    char_count: int
    image_count: int
    is_scanned: bool
    has_tables_hint: bool


class PDFProfile(BaseModel):
    pdf_path: str
    pdf_sha256: str
    pdf_version: str
    total_pages: int
    has_struct_tree: bool
    tagged_table_count: int
    has_outlines: bool
    recommended_track: ExtractionTrack
    landscape_pages: list[int] = Field(default_factory=list)
    scanned_pages: list[int] = Field(default_factory=list)
    page_profiles: list[PageProfile] = Field(default_factory=list)


class ReportMetadata(BaseModel):
    report_id: str
    state_or_ut: str
    state_code: str
    financial_year: str
    report_number: Optional[str] = None
    schema_version: str  # "3ch" or "5ch"
    total_pages: int
    pdf_track: ExtractionTrack


class TOCEntry(BaseModel):
    level: int
    section_code: Optional[str] = None
    title: str
    printed_page: Optional[str] = None
    pdf_page: Optional[int] = None
    source: str  # "outlines" or "toc_page"


class PageMapEntry(BaseModel):
    pdf_page: int
    printed_page: Optional[str] = None
    page_type: str  # "cover", "front_matter", "blank", "divider", "body", "appendix", "back_matter"
    running_header: Optional[str] = None
    confidence: float = 1.0


class ProvenanceRecord(BaseModel):
    target_type: str  # "FACT", "TABLE", "FINDING", "RECOMMENDATION", "CHART"
    target_id: str
    chapter_no: Optional[str] = None
    section_no: Optional[str] = None
    table_or_appendix_id: Optional[str] = None
    row_label_printed: Optional[str] = None
    col_label_printed: Optional[str] = None
    printed_page: Optional[str] = None
    pdf_page: int
    bbox: Optional[BBox] = None
    footnotes: list[str] = Field(default_factory=list)
    source_line: Optional[str] = None
    citation_text: str = ""


class ExtractedCell(BaseModel):
    row_idx: int
    col_idx: int
    text_as_printed: str
    numeric_value: Optional[float] = None
    is_numeric: bool = False
    is_missing_marker: bool = False
    bbox: Optional[BBox] = None
    source_pdf_pages: list[int] = Field(default_factory=list)


class ExtractedTable(BaseModel):
    table_uid: str
    report_id: str
    table_id_printed: Optional[str] = None  # e.g. "Table 1.5", "Appendix 2.13"
    caption: str
    chapter_no: Optional[str] = None
    section_no: Optional[str] = None
    unit_as_printed: str = "UNKNOWN"
    unit_multiplier_to_cr: float = 1.0
    pdf_pages: list[int]
    printed_pages: list[str] = Field(default_factory=list)
    headers: list[str]
    rows: list[list[ExtractedCell]]
    source_line: Optional[str] = None
    footnotes: list[str] = Field(default_factory=list)
    engine_primary: str
    consensus_passed: bool = False
    consensus_note: str = ""
    validation_status: ValidationStatus = ValidationStatus.NEEDS_REVIEW
    validation_errors: list[str] = Field(default_factory=list)
    canonical_mappings: list[dict[str, Any]] = Field(default_factory=list)
    bbox: Optional[BBox] = None


class ChartExtraction(BaseModel):
    chart_uid: str
    chart_id_printed: str
    caption: str
    pdf_page: int
    printed_page: Optional[str] = None
    source_line: Optional[str] = None
    linked_table_id: Optional[str] = None
    extracted_labels: list[str] = Field(default_factory=list)
    is_raster_only: bool = False
    bbox: Optional[BBox] = None
    review_status: str = "needs_review"


class FindingBlock(BaseModel):
    finding_id: str
    report_id: str
    chapter_no: str
    section_no: str
    title: str
    pillar: str
    observation_text: str
    govt_reply_text: Optional[str] = None
    audit_rejoinder_text: Optional[str] = None
    is_good_practice: bool = False
    referenced_tables: list[str] = Field(default_factory=list)
    referenced_appendices: list[str] = Field(default_factory=list)
    referenced_paragraphs: list[str] = Field(default_factory=list)
    linked_indicators: list[str] = Field(default_factory=list)
    provenance: ProvenanceRecord
    review_status: str = "needs_review"


class RecommendationItem(BaseModel):
    rec_id: str
    report_id: str
    chapter_no: str
    section_no: str
    rec_source: str  # "chapter_end" or "inline"
    rec_text: str
    linked_indicators: list[str] = Field(default_factory=list)
    linked_findings: list[str] = Field(default_factory=list)
    provenance: ProvenanceRecord
    review_status: str = "needs_review"


class GlossaryEntryExtracted(BaseModel):
    term: str
    definition: str
    source_section: str
    pdf_page: int
    review_status: str = "needs_review"


class UnmappedAliasCandidate(BaseModel):
    raw_label: str
    normalized_label: str
    table_id: Optional[str] = None
    chapter_no: Optional[str] = None
    best_guess_indicator_id: Optional[str] = None
    fuzzy_score: float = 0.0
    pdf_page: int = 0


class ValidationSummary(BaseModel):
    report_id: str
    total_tables: int
    machine_check_passed_tables: int
    review_required_tables: int
    verified_tables: int
    quarantined_tables: int
    consensus_rate_pct: float
    math_pass_rate_pct: float
    cross_ref_issues: list[str] = Field(default_factory=list)
    unmapped_alias_count: int = 0
