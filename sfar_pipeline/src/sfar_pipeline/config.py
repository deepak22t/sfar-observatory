"""Configuration constants and paths for the SFAR extraction pipeline."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class PipelineConfig:
    """Immutable configuration controlling extraction, consensus, and validation."""

    catalogue_dir: Path
    output_dir: Path
    header_band_ratio: float = 0.085
    footer_band_ratio: float = 0.935
    rollup_tolerance_pct: float = 0.5
    fuzzy_match_threshold: float = 88.0
    magnitude_guard_multiplier: float = 10.0
    x_alignment_tolerance_pt: float = 18.0
    min_searchable_chars_per_page: int = 40

    @classmethod
    def default(cls, workspace_root: Path | None = None) -> "PipelineConfig":
        root = workspace_root or Path(__file__).resolve().parents[3]
        return cls(
            catalogue_dir=root / "sfar_catalogue",
            output_dir=root / "sfar_pipeline" / "output",
        )
