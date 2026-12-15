# SFAR Observatory — CAG State Finances Audit Report Pipeline & Interactive Dashboard

A modular, zero-regex, zero-LLM **7-layer extraction pipeline** and **dynamic data-driven governance dashboard** for Comptroller and Auditor General (CAG) **State Finances Audit Reports (SFAR / UTFAR)**.

## Architecture

- **`sfar_catalogue/`**: Authoritative seed ontology covering canonical fiscal indicators (`canonical_indicators.csv`), multi-state aliases (`indicator_aliases.csv`), 4-digit LMMH Major Head mappings (`lmmh_major_heads.csv`), 3-chapter ↔ 5-chapter crosswalk (`crosswalk_3ch_5ch.csv`), accounting validation rules (`math_validation_rules.csv`), and plain-English definitions (`glossary_terms.csv`).
- **`sfar_pipeline/src/sfar_pipeline/`**:
  - **Extraction & Validation**: `profiler.py`, `page_mapper.py`, `grammars.py` (Lark CFG), `catalogue.py` (`FlashText` + `RapidFuzz`), `table_extractor.py`, `chart_extractor.py`, `text_extractor.py`, `provenance.py`, `validator.py`, `storage.py` (DuckDB + JSON bundles).
  - **Dynamic API (`api/`)**: `indicator_aggregator.py`, `data_service.py`, `server.py` (FastAPI + PyMuPDF page/crop rendering).
  - **Interactive Dashboard (`dashboard/`)**: HTML/CSS/ES6-JS frontend with an interactive GeoJSON India coverage map (`36` States/UTs), top-to-leaf 6-pillar drill-downs, statistical SVG charts, cropped PDF figure galleries, Evidence Drawers, and a PDF Bounding-Box Viewer.

## Quickstart

```bash
cd sfar_pipeline
uv sync --python 3.12 --extra dev
pytest -q
```

### Ingest a State SFAR PDF
```bash
uv run sfar-extract ingest path/to/SFAR_State_2024-25.pdf
```

### Launch Dashboard
```bash
uv run sfar-dashboard --host 127.0.0.1 --port 8765
```
Open `http://127.0.0.1:8765/` in your browser.
