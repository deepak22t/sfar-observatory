# SFAR Core Seed Catalogue

This directory holds the **lightweight, deterministic seed catalogue** for building a State-wise, multi-year **CAG State Finances Audit Report (SFAR)** analytics and provenance dashboard—designed to work **without LLM APIs and without brittle regex**.

## Files Included

| File | Purpose |
|---|---|
| `canonical_indicators.csv` | Master hierarchy tree of **130 core SFAR KPIs** across all 6 dashboard pillars (`OVERVIEW`, `RECEIPTS`, `EXPENDITURE`, `DEFICIT_DEBT`, `BUDGET_CONTROL`, `ACCOUNT_QUALITY`), covering 2024–25 3-chapter, UTFAR, and legacy 5-chapter (SPSE/DISCOM/WMA/PPP) indicators with formulas, units, polarity, and chart types. |
| `indicator_aliases.csv` | Seed mapping of **105 cross-state and cross-year naming variations** (`alias_text` -> `indicator_id`). Designed as an **append-only self-expanding registry** as new state PDFs are ingested. |
| `lmmh_major_heads.csv` | Standard Indian Government **LMMH 4-digit Major Head** lookup (**79 entries**, `0005`–`8999`) linking account heads directly to Fund Part, Sector, and Canonical Indicator IDs. |
| `crosswalk_3ch_5ch.csv` | Structural crosswalk (**7 mappings**) aligning both **2024–25 3-Chapter SFARs** and **Legacy 5-Chapter SFARs** into the unified 6-pillar dashboard + knowledge base. |
| `math_validation_rules.csv` | **16 deterministic accounting identity and unit-guardrail rules** (`SUM(rows) == Total`, Revenue/Fiscal/Primary Deficit equations, raw `₹` vs `₹ crore` magnitude guard) to quarantine faulty extractions before publishing. |
| `glossary_terms.csv` | **32 beginner-friendly plain-English definitions** for non-finance users, grounded in SFAR Preface, Basis & Approach, Chapters 1–3, legacy Ch. 4–5, and LMMH. |

## How the Self-Expanding Catalogue Works
1. **Static Seed (Already Here):** Core indicators, LMMH Major Heads, 3ch/5ch crosswalk, math identities, and glossary.
2. **Dynamic Auto-Discovery (Per State PDF Ingested):** State-specific entities (Grant numbers, named schemes, PD accounts, SPSEs, Autonomous Bodies, Audit Paragraphs, Recommendations, and exact PDF `page_no` + `bbox` provenance) are registered automatically into your database during ingestion—no pre-cataloguing needed.
3. **Incremental Alias Growth:** When a new state/year PDF introduces an unseen label, `LMMH + rapidfuzz` proposes a match to `canonical_indicators.csv`. Once approved in your exception queue, append it to `indicator_aliases.csv` so all future states/years resolve automatically.
