"""Seed catalogue loader and zero-regex, zero-LLM canonical indicator resolver."""

from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from flashtext import KeywordProcessor
from rapidfuzz import fuzz, process

from sfar_pipeline.grammars import parse_hoa_code


def normalize_label(text: str) -> str:
    """Normalize a financial label deterministically with simple singularization (no regex)."""
    out_chars: list[str] = []
    prev_space = True
    for ch in text.lower():
        if ch.isalnum():
            out_chars.append(ch)
            prev_space = False
        else:
            if not prev_space:
                out_chars.append(" ")
                prev_space = True
    raw_tokens = "".join(out_chars).strip().split()
    norm_tokens: list[str] = []
    for tok in raw_tokens:
        if len(tok) > 4 and tok.endswith("ies"):
            norm_tokens.append(tok[:-3] + "y")
        elif len(tok) > 4 and tok.endswith("s") and not tok.endswith("ss"):
            norm_tokens.append(tok[:-1])
        else:
            norm_tokens.append(tok)
    return " ".join(norm_tokens)


@dataclass(frozen=True)
class CanonicalMatch:
    indicator_id: str
    canonical_name: str
    pillar: str
    confidence: float
    match_method: str  # "lmmh_code" | "exact_alias" | "flashtext" | "fuzzy_rapidfuzz"


class SFARCatalogue:
    """Loads sfar_catalogue CSVs and resolves raw PDF labels/HoAs to canonical indicators."""

    def __init__(self, catalogue_dir: Path) -> None:
        self.catalogue_dir = catalogue_dir
        self.indicators: dict[str, dict[str, str]] = {}
        self.aliases_norm: dict[str, str] = {}
        self.lmmh_heads: dict[str, dict[str, str]] = {}
        self.math_rules: list[dict[str, str]] = []
        self.glossary: dict[str, dict[str, str]] = {}
        self.keyword_processor = KeywordProcessor(case_sensitive=False)
        self._load()

    def _read_csv(self, filename: str) -> list[dict[str, str]]:
        path = self.catalogue_dir / filename
        with path.open("r", encoding="utf-8", newline="") as fh:
            return list(csv.DictReader(fh))

    def _load(self) -> None:
        for row in self._read_csv("canonical_indicators.csv"):
            ind_id = row["indicator_id"]
            self.indicators[ind_id] = row
            norm_name = normalize_label(row["canonical_name"])
            if norm_name:
                self.aliases_norm[norm_name] = ind_id
                self.keyword_processor.add_keyword(row["canonical_name"], ind_id)

        for row in self._read_csv("indicator_aliases.csv"):
            ind_id = row["indicator_id"]
            alias = row["alias_text"]
            norm = normalize_label(row.get("normalized_alias") or alias)
            if norm and ind_id in self.indicators:
                self.aliases_norm[norm] = ind_id
                self.keyword_processor.add_keyword(alias, ind_id)

        for row in self._read_csv("lmmh_major_heads.csv"):
            self.lmmh_heads[row["major_head_code"]] = row

        self.math_rules = self._read_csv("math_validation_rules.csv")

        for row in self._read_csv("glossary_terms.csv"):
            self.glossary[row["term_id"]] = row

    def resolve_label(
        self,
        raw_label: str,
        pillar_hint: Optional[str] = None,
        fuzzy_threshold: float = 88.0,
    ) -> Optional[CanonicalMatch]:
        """Resolve a table row label or HoA string without regex or LLMs."""
        cleaned = raw_label.strip()
        if not cleaned:
            return None

        # 1. Deterministic LMMH 4-digit Major Head lookup
        hoa = parse_hoa_code(cleaned)
        if hoa is not None:
            major_code, _ = hoa
            if major_code in self.lmmh_heads:
                mh = self.lmmh_heads[major_code]
                ind_id = mh["linked_indicator_id"]
                ind = self.indicators.get(ind_id)
                if ind:
                    return CanonicalMatch(
                        indicator_id=ind_id,
                        canonical_name=ind["canonical_name"],
                        pillar=ind["pillar"],
                        confidence=1.0,
                        match_method="lmmh_code",
                    )

        # 2. Exact normalized dictionary match
        norm = normalize_label(cleaned)
        if norm in self.aliases_norm:
            ind_id = self.aliases_norm[norm]
            ind = self.indicators[ind_id]
            return CanonicalMatch(
                indicator_id=ind_id,
                canonical_name=ind["canonical_name"],
                pillar=ind["pillar"],
                confidence=1.0,
                match_method="exact_alias",
            )

        # 3. FlashText exact phrase extraction inside longer labels
        hits = self.keyword_processor.extract_keywords(cleaned)
        if hits:
            ind_id = hits[0]
            ind = self.indicators[ind_id]
            return CanonicalMatch(
                indicator_id=ind_id,
                canonical_name=ind["canonical_name"],
                pillar=ind["pillar"],
                confidence=0.95,
                match_method="flashtext",
            )

        # 4. RapidFuzz token_set_ratio constrained optionally by pillar
        candidates = {
            alias: ind_id
            for alias, ind_id in self.aliases_norm.items()
            if not pillar_hint or self.indicators[ind_id]["pillar"] == pillar_hint
        }
        if not candidates:
            candidates = self.aliases_norm

        best = process.extractOne(norm, list(candidates.keys()), scorer=fuzz.token_set_ratio)
        if best and best[1] >= fuzzy_threshold:
            matched_alias, score, _ = best
            ind_id = candidates[matched_alias]
            ind = self.indicators[ind_id]
            return CanonicalMatch(
                indicator_id=ind_id,
                canonical_name=ind["canonical_name"],
                pillar=ind["pillar"],
                confidence=round(score / 100.0, 3),
                match_method="fuzzy_rapidfuzz",
            )
        return None

    def extract_indicators_from_prose(self, text: str) -> list[str]:
        """Find all canonical indicator IDs mentioned in finding/recommendation prose."""
        hits = self.keyword_processor.extract_keywords(text)
        seen: list[str] = []
        for h in hits:
            if h not in seen:
                seen.append(h)
        return seen
