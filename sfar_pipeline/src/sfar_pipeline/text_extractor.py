"""Layers 4, 5 & 7: Findings, Replies/Rejoinders, Recommendations, Good Practices, and Glossary."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import pymupdf as fitz  # PyMuPDF

from sfar_pipeline.catalogue import SFARCatalogue
from sfar_pipeline.config import PipelineConfig
from sfar_pipeline.grammars import extract_cross_references, parse_section_heading
from sfar_pipeline.models import (
    BBox,
    FindingBlock,
    GlossaryEntryExtracted,
    PageMapEntry,
    ProvenanceRecord,
    RecommendationItem,
)

_REPLY_CUES = (
    "the government replied",
    "government replied",
    "department replied",
    "the department stated",
    "in reply,",
    "reply is awaited",
    "in the exit conference",
)

_REJOINDER_CUES = (
    "audit observed",
    "the reply is not acceptable",
    "the contention is not tenable",
    "audit reiterates",
    "however, audit",
)

_INLINE_REC_CUES = (
    "government should",
    "state should",
    "state needs to",
    "department should",
    "must ensure",
    "may consider",
    "needs to consider",
    "should avoid",
    "should ensure",
)


def _pillar_for_section(chapter_no: str, title: str, schema_version: str) -> str:
    low = title.lower()
    if any(k in low for k in ("receipt", "tax", "revenue", "grant", "arrears", "evasion")):
        return "RECEIPTS"
    if any(k in low for k in ("expenditure", "subsid", "guarantee", "capital", "incomplete", "spse", "discom", "local bodies")):
        return "EXPENDITURE"
    if any(k in low for k in ("deficit", "debt", "borrowing", "sustainability", "public account", "cash balance", "wma", "overdraft", "guarantee", "liabilit")):
        return "DEFICIT_DEBT"
    if schema_version == "3ch":
        if chapter_no == "2":
            return "BUDGET_CONTROL"
        if chapter_no == "3":
            return "ACCOUNT_QUALITY"
    else:
        if chapter_no == "3":
            return "BUDGET_CONTROL"
        if chapter_no == "4":
            return "ACCOUNT_QUALITY"
        if chapter_no == "5":
            return "EXPENDITURE"
    return "OVERVIEW"


def _split_observation_reply_rejoinder(full_text: str) -> tuple[str, Optional[str], Optional[str]]:
    """Split verbatim finding paragraphs using boilerplate discourse cues (zero regex)."""
    paras = [p.strip() for p in full_text.split("\n\n") if p.strip()]
    obs: list[str] = []
    replies: list[str] = []
    rejoinders: list[str] = []

    for p in paras:
        low = p.lower()
        if any(cue in low for cue in _REPLY_CUES):
            replies.append(p)
        elif any(cue in low for cue in _REJOINDER_CUES) and replies:
            rejoinders.append(p)
        else:
            obs.append(p)

    return (
        "\n\n".join(obs) if obs else full_text,
        "\n\n".join(replies) if replies else None,
        "\n\n".join(rejoinders) if rejoinders else None,
    )


def _is_valid_recommendation_text(text: str) -> bool:
    """Reject table-like numeric fragments, chart ticks, and table captions from recommendation records."""
    clean = " ".join(text.split())
    low = clean.lower()
    if len(clean) < 28:
        return False
    if low.startswith(("table ", "chart ", "appendix ", "chapter ", "chapter-", "no. source:", "source:")):
        return False
    tokens = clean.split()
    alpha_words = sum(1 for tok in tokens if any(c.isalpha() for c in tok) and len([c for c in tok if c.isalpha()]) >= 2)
    digit_tokens = sum(1 for tok in tokens if any(c.isdigit() for c in tok))
    if alpha_words < 5:
        return False
    if digit_tokens / max(len(tokens), 1) > 0.25:
        return False
    return True


def _split_recommendation_bullets(full_text: str) -> list[str]:
    """Split chapter-end recommendation blocks cleanly across bullet glyphs, roman/digit markers, or paragraphs."""
    normalized = full_text.replace("", "\n• ").replace("➢", "\n• ").replace("", "\n• ")
    for marker in (
        " (i) ", " (ii) ", " (iii) ", " (iv) ", " (v) ", " (vi) ",
        " i. ", " ii. ", " iii. ", " iv. ", " v. ", " vi. ",
        " 1. ", " 2. ", " 3. ", " 4. ", " 5. ", " 6. ",
    ):
        normalized = normalized.replace(marker, "\n• ")
    # Also split bare numbered items like ' 2 An appropriate...' or ' 3 Government should...'
    for d in (" 2 ", " 3 ", " 4 ", " 5 ", " 6 "):
        for starter in ("Government", "The ", "State ", "An ", "In ", "Department", "Finance"):
            normalized = normalized.replace(f"{d}{starter}", f"\n• {starter}")
    raw_chunks = [c.strip("• \t\n") for c in normalized.split("\n• ") if c.strip()]
    if len(raw_chunks) <= 1:
        raw_chunks = [p.strip("• \t\n") for p in normalized.split("\n\n") if p.strip()]
    out: list[str] = []
    for chunk in raw_chunks:
        c = " ".join(chunk.split())
        if len(c) > 650:
            # Break overly long paragraphs into individual recommendation sentences
            for sent in _split_sentences_simple(c):
                if any(cue in sent.lower() for cue in _INLINE_REC_CUES):
                    out.append(sent)
        else:
            out.append(c)
    return out


def _split_sentences_simple(text: str) -> list[str]:
    """Deterministic sentence splitter without regex."""
    sentences: list[str] = []
    buf: list[str] = []
    for ch in text:
        buf.append(ch)
        if ch == "." and len(buf) > 25:
            sent = " ".join("".join(buf).split())
            sentences.append(sent)
            buf = []
    tail = " ".join("".join(buf).split())
    if tail:
        sentences.append(tail)
    return sentences


def extract_findings_recommendations_glossary(
    pdf_path: Path,
    report_id: str,
    schema_version: str,
    page_map: list[PageMapEntry],
    running_headers: set[str],
    catalogue: SFARCatalogue,
    config: PipelineConfig,
    table_bboxes_by_page: dict[int, list[BBox]],
) -> tuple[list[FindingBlock], list[RecommendationItem], list[GlossaryEntryExtracted]]:
    """Extract Findings, Chapter-end & Inline Recommendations, and Glossary/Abbreviations."""
    page_lookup = {pm.pdf_page: pm for pm in page_map}
    findings: list[FindingBlock] = []
    recommendations: list[RecommendationItem] = []
    glossary: list[GlossaryEntryExtracted] = []

    current_sec: Optional[tuple[str, str, str, int, Optional[str], BBox]] = None
    current_paras: list[str] = []
    finding_seq = 0
    rec_seq = 0

    def _inside_table(pdf_page: int, bx0: float, by0: float, bx1: float, by1: float) -> bool:
        for tb in table_bboxes_by_page.get(pdf_page, []):
            if bx0 >= tb.x0 - 4 and bx1 <= tb.x1 + 4 and by0 >= tb.y0 - 4 and by1 <= tb.y1 + 4:
                return True
        return False

    def _flush_section() -> None:
        nonlocal finding_seq, rec_seq
        if current_sec is None:
            return
        chap_no, sec_no, sec_title, start_pdf_page, start_printed_page, start_bbox = current_sec
        full_text = "\n\n".join(current_paras).strip()
        if not full_text:
            return

        low_title = sec_title.lower()
        is_rec_section = "recommendation" in low_title
        is_good_practice = "good practice" in low_title

        if is_rec_section:
            for b_txt in _split_recommendation_bullets(full_text):
                clean_rec = " ".join(b_txt.split())
                if not _is_valid_recommendation_text(clean_rec):
                    continue
                rec_seq += 1
                inds = catalogue.extract_indicators_from_prose(clean_rec)
                if not inds:
                    # Fallback to chapter pillar default indicator hint
                    inds = [f"PILLAR:{_pillar_for_section(chap_no, clean_rec, schema_version)}"]
                rec_id = f"{report_id}_REC_{rec_seq:03d}"
                recommendations.append(
                    RecommendationItem(
                        rec_id=rec_id,
                        report_id=report_id,
                        chapter_no=chap_no,
                        section_no=sec_no,
                        rec_source="chapter_end",
                        rec_text=clean_rec,
                        linked_indicators=inds,
                        provenance=ProvenanceRecord(
                            target_type="RECOMMENDATION",
                            target_id=rec_id,
                            chapter_no=chap_no,
                            section_no=sec_no,
                            printed_page=start_printed_page,
                            pdf_page=start_pdf_page,
                            bbox=start_bbox,
                            citation_text=f"{report_id}, Ch. {chap_no}, Para {sec_no} (p. {start_printed_page or start_pdf_page}, PDF p. {start_pdf_page})",
                        ),
                    )
                )
            return

        if "conclusion" in low_title and len(full_text) < 120:
            return

        finding_seq += 1
        fid = f"{report_id}_FND_{finding_seq:03d}"
        pillar = _pillar_for_section(chap_no, sec_title, schema_version)
        obs, reply, rejoinder = _split_observation_reply_rejoinder(full_text)
        xrefs = extract_cross_references(full_text)
        inds = catalogue.extract_indicators_from_prose(f"{sec_title}. {full_text}")

        findings.append(
            FindingBlock(
                finding_id=fid,
                report_id=report_id,
                chapter_no=chap_no,
                section_no=sec_no,
                title=sec_title,
                pillar=pillar,
                observation_text=obs,
                govt_reply_text=reply,
                audit_rejoinder_text=rejoinder,
                is_good_practice=is_good_practice,
                referenced_tables=xrefs["tables"],
                referenced_appendices=xrefs["appendices"],
                referenced_paragraphs=xrefs["paragraphs"],
                linked_indicators=inds,
                provenance=ProvenanceRecord(
                    target_type="FINDING",
                    target_id=fid,
                    chapter_no=chap_no,
                    section_no=sec_no,
                    printed_page=start_printed_page,
                    pdf_page=start_pdf_page,
                    bbox=start_bbox,
                    citation_text=f"{report_id}, Ch. {chap_no}, Para {sec_no} '{sec_title}' (p. {start_printed_page or start_pdf_page}, PDF p. {start_pdf_page})",
                ),
            )
        )

        # Inline recommendation mining (zero regex)
        for sent in _split_sentences_simple(full_text):
            low_s = sent.lower()
            if any(cue in low_s for cue in _INLINE_REC_CUES) and _is_valid_recommendation_text(sent):
                rec_seq += 1
                rec_id = f"{report_id}_REC_{rec_seq:03d}"
                rec_inds = catalogue.extract_indicators_from_prose(sent) or inds
                recommendations.append(
                    RecommendationItem(
                        rec_id=rec_id,
                        report_id=report_id,
                        chapter_no=chap_no,
                        section_no=sec_no,
                        rec_source="inline",
                        rec_text=sent,
                        linked_indicators=rec_inds,
                        linked_findings=[fid],
                        provenance=ProvenanceRecord(
                            target_type="RECOMMENDATION",
                            target_id=rec_id,
                            chapter_no=chap_no,
                            section_no=sec_no,
                            printed_page=start_printed_page,
                            pdf_page=start_pdf_page,
                            bbox=start_bbox,
                            citation_text=f"{report_id}, Ch. {chap_no}, Para {sec_no} [inline] (p. {start_printed_page or start_pdf_page}, PDF p. {start_pdf_page})",
                        ),
                    )
                )

    with fitz.open(pdf_path) as doc:
        for idx, page in enumerate(doc):
            pdf_page = idx + 1
            pm = page_lookup.get(pdf_page)
            if not pm or pm.page_type in {"cover", "blank", "divider", "appendix"}:
                _flush_section()
                current_sec = None
                current_paras = []
                continue

            pw = float(page.rect.width)
            ph = float(page.rect.height)
            blocks = sorted(page.get_text("blocks"), key=lambda b: (b[1], b[0]))

            if pm.page_type == "back_matter":
                _flush_section()
                current_sec = None
                current_paras = []
                for blk in blocks:
                    _, y0, _, y1, text, *_ = blk
                    if y1 <= ph * config.header_band_ratio or y0 >= ph * config.footer_band_ratio:
                        continue
                    for line in str(text).splitlines():
                        clean = " ".join(line.split())
                        if ":" in clean and len(clean) > 10:
                            term, defn = clean.split(":", 1)
                            if 2 <= len(term.strip()) <= 60 and len(defn.strip()) >= 5:
                                glossary.append(
                                    GlossaryEntryExtracted(
                                        term=term.strip(),
                                        definition=defn.strip(),
                                        source_section=pm.running_header or "Back Matter",
                                        pdf_page=pdf_page,
                                    )
                                )
                continue

            if pm.page_type != "body":
                continue

            for blk in blocks:
                bx0, by0, bx1, by1, text, *_ = blk
                if by1 <= ph * config.header_band_ratio or by0 >= ph * config.footer_band_ratio:
                    continue
                norm = " ".join(str(text).split())
                if not norm or norm in running_headers:
                    continue
                if _inside_table(pdf_page, bx0, by0, bx1, by1):
                    continue

                # Check if first line starts a new numbered section heading or standalone Chapter/Recommendation/Conclusion heading
                first_line = " ".join(str(text).splitlines()[0].split())
                low_fl = first_line.lower()
                if len(first_line) <= 75 and (low_fl.startswith(("chapter ", "chapter-", "chapter:")) or low_fl in {"recommendations", "conclusion", "conclusions"}):
                    _flush_section()
                    if low_fl in {"recommendations", "conclusion", "conclusions"} and current_sec is not None:
                        chap_no = current_sec[0]
                        current_sec = (
                            chap_no,
                            f"{chap_no}.end",
                            first_line,
                            pdf_page,
                            pm.printed_page,
                            BBox(x0=bx0, y0=by0, x1=bx1, y1=by1, page_width=pw, page_height=ph),
                        )
                        rest_lines = str(text).splitlines()[1:]
                        current_paras = [" ".join(" ".join(rest_lines).split())] if rest_lines else []
                    else:
                        current_sec = None
                        current_paras = []
                    continue

                sec = parse_section_heading(first_line)
                if sec and len(first_line) <= 130:
                    _flush_section()
                    current_sec = (
                        sec.chapter_no,
                        sec.section_no,
                        sec.title,
                        pdf_page,
                        pm.printed_page,
                        BBox(x0=bx0, y0=by0, x1=bx1, y1=by1, page_width=pw, page_height=ph),
                    )
                    rest_lines = str(text).splitlines()[1:]
                    current_paras = [" ".join(" ".join(rest_lines).split())] if rest_lines else []
                elif current_sec is not None:
                    current_paras.append(norm)

        _flush_section()

    # Link chapter-end recommendations to findings from the same chapter that share indicators
    for rec in recommendations:
        if rec.rec_source == "chapter_end":
            for fnd in findings:
                if fnd.chapter_no == rec.chapter_no and set(fnd.linked_indicators) & set(rec.linked_indicators):
                    rec.linked_findings.append(fnd.finding_id)

    return findings, recommendations, glossary
