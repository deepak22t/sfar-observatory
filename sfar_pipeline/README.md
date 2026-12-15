# SFAR 7-Layer Extraction Pipeline

Modular, **zero-regex, zero-LLM** Python pipeline implementing the generalized CAG State Finances Audit Report (SFAR / UTFAR) extraction architecture against `../sfar_catalogue/`.

## Setup

```powershell
cd sfar_pipeline
uv sync --python 3.12 --extra dev
```

## Run Unit Tests

```powershell
uv run pytest
```

## CLI Usage

```powershell
# Inspect PDF track, /StructTreeRoot, /Outlines, rotation, and scanned pages
uv run sfar-extract profile "path/to/SFAR.pdf"

# Run full 7-layer extraction + math/consensus validation -> output/<report_id>/ + sfar_warehouse.duckdb
uv run sfar-extract ingest "path/to/SFAR.pdf"

# Batch ingest a directory of multi-state / multi-year SFAR PDFs
uv run sfar-extract batch "path/to/pdfs/"
```
