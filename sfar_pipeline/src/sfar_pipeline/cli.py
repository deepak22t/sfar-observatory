"""CLI orchestrator for profiling and ingesting SFAR/UTFAR PDFs across all 7 layers."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import pymupdf as fitz  # PyMuPDF

from sfar_pipeline.catalogue import SFARCatalogue
from sfar_pipeline.chart_extractor import extract_charts
from sfar_pipeline.config import PipelineConfig
from sfar_pipeline.models import ValidationSummary
from sfar_pipeline.page_mapper import extract_metadata_and_map
from sfar_pipeline.profiler import detect_running_headers, profile_pdf
from sfar_pipeline.provenance import build_table_provenance
from sfar_pipeline.storage import persist_extraction_bundle
from sfar_pipeline.text_extractor import extract_findings_recommendations_glossary
from sfar_pipeline.table_extractor import extract_and_stitch_tables
from sfar_pipeline.validator import validate_and_summarize


def run_ingestion(pdf_path: Path, config: PipelineConfig) -> tuple[Path, ValidationSummary]:
    """Execute the full 8-stage 7-layer extraction pipeline on one SFAR PDF."""
    catalogue = SFARCatalogue(config.catalogue_dir)
    profile = profile_pdf(pdf_path, config)

    with fitz.open(pdf_path) as doc:
        running_headers = detect_running_headers(doc, config.header_band_ratio)

    metadata, toc, page_map = extract_metadata_and_map(pdf_path, profile, config, running_headers)
    tables, unmapped_aliases = extract_and_stitch_tables(
        pdf_path, metadata.report_id, page_map, running_headers, catalogue, config
    )
    table_provenances = [build_table_provenance(t, metadata) for t in tables]
    charts = extract_charts(pdf_path, metadata.report_id, page_map, tables)

    table_bboxes_by_page: dict[int, list] = {}
    for t in tables:
        if t.bbox is not None:
            for pno in t.pdf_pages:
                table_bboxes_by_page.setdefault(pno, []).append(t.bbox)

    findings, recommendations, glossary = extract_findings_recommendations_glossary(
        pdf_path,
        metadata.report_id,
        metadata.schema_version,
        page_map,
        running_headers,
        catalogue,
        config,
        table_bboxes_by_page,
    )

    summary = validate_and_summarize(metadata.report_id, tables, findings, unmapped_aliases, config)
    report_dir = persist_extraction_bundle(
        config.output_dir,
        metadata,
        profile,
        toc,
        page_map,
        tables,
        table_provenances,
        charts,
        findings,
        recommendations,
        glossary,
        unmapped_aliases,
        summary,
    )
    return report_dir, summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Generalized Zero-Regex SFAR 7-Layer Extractor")
    sub = parser.add_subparsers(dest="command", required=True)

    p_prof = sub.add_parser("profile", help="Profile a PDF without full extraction")
    p_prof.add_argument("pdf", type=Path)

    p_ing = sub.add_parser("ingest", help="Run full 7-layer extraction + validation on one PDF")
    p_ing.add_argument("pdf", type=Path)
    p_ing.add_argument("--out", type=Path, default=None)

    p_batch = sub.add_parser("batch", help="Ingest all *.pdf files inside a folder")
    p_batch.add_argument("folder", type=Path)
    p_batch.add_argument("--out", type=Path, default=None)

    args = parser.parse_args()
    cfg = PipelineConfig.default()

    if args.command == "profile":
        prof = profile_pdf(args.pdf, cfg)
        print(json.dumps(prof.model_dump(exclude={"page_profiles"}), indent=2))
        return

    if getattr(args, "out", None):
        cfg = PipelineConfig(catalogue_dir=cfg.catalogue_dir, output_dir=args.out)

    if args.command == "ingest":
        rdir, summary = run_ingestion(args.pdf, cfg)
        print(f"Saved extraction bundle to: {rdir}")
        print(json.dumps(summary.model_dump(), indent=2))
    elif args.command == "batch":
        for pdf in sorted(args.folder.glob("*.pdf")):
            rdir, summary = run_ingestion(pdf, cfg)
            print(f"[{pdf.name}] -> {rdir} | verified={summary.verified_tables}/{summary.total_tables}")


if __name__ == "__main__":
    main()
