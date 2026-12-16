"""Gate 2: Deterministic mathematical roll-up, unit magnitude, and cross-ref validator."""

from __future__ import annotations

from sfar_pipeline.catalogue import normalize_label
from sfar_pipeline.config import PipelineConfig
from sfar_pipeline.models import (
    ExtractedTable,
    FindingBlock,
    UnmappedAliasCandidate,
    ValidationStatus,
    ValidationSummary,
)


def _is_total_row(row_label: str) -> bool:
    norm = normalize_label(row_label)
    if any(k in norm for k in ("fertility", "literacy", "mortality", "population", "area", "density", "ratio", "percentage", "gsdp")):
        return False
    return (
        norm == "total"
        or norm.startswith("total ")
        or norm.startswith("grand total")
        or norm.startswith("total-")
    )


def _is_subtotal_row(row_label: str) -> bool:
    norm = normalize_label(row_label)
    return norm.startswith("sub total") or norm.startswith("subtotal") or norm.startswith("total (") or norm.startswith("total -")


def validate_table_math(table: ExtractedTable, config: PipelineConfig) -> list[str]:
    """Validate vertical roll-ups and horizontal budget identities deterministically."""
    errors: list[str] = []
    if not table.rows or len(table.rows) < 2:
        return errors

    # 1. Vertical roll-up check against Grand Total / final Total row
    total_row_indices = [i for i, r in enumerate(table.rows) if _is_total_row(r[0].text_as_printed)]
    if total_row_indices:
        tot_idx = total_row_indices[-1]
        tot_row = table.rows[tot_idx]
        # Exclude subtotal rows and preceding total rows from leaf sum
        leaf_indices = [
            i
            for i in range(tot_idx)
            if not _is_total_row(table.rows[i][0].text_as_printed)
            and not _is_subtotal_row(table.rows[i][0].text_as_printed)
        ]
        if leaf_indices:
            for c_idx in range(1, len(tot_row)):
                printed_tot = tot_row[c_idx].numeric_value
                if printed_tot is None or printed_tot == 0:
                    continue
                leaf_vals = [table.rows[r_i][c_idx].numeric_value for r_i in leaf_indices if c_idx < len(table.rows[r_i])]
                numeric_leaves = [v for v in leaf_vals if v is not None]
                if not numeric_leaves:
                    continue
                calc_sum = sum(numeric_leaves)
                tol = max(0.5, abs(printed_tot) * (config.rollup_tolerance_pct / 100.0))
                if abs(calc_sum - printed_tot) > tol:
                    col_name = table.headers[c_idx] if c_idx < len(table.headers) else f"col_{c_idx}"
                    errors.append(
                        f"Vertical roll-up mismatch in '{col_name}': sum(leaves)={calc_sum:.2f} vs printed_total={printed_tot:.2f}"
                    )

    # 2. Horizontal appropriation check when Original + Supplementary + Total Provision columns exist
    hdr_norm = [normalize_label(h) for h in table.headers]
    orig_c = next((i for i, h in enumerate(hdr_norm) if "original" in h and "provision" in h), None)
    supp_c = next((i for i, h in enumerate(hdr_norm) if "supplementary" in h), None)
    totp_c = next((i for i, h in enumerate(hdr_norm) if "total provision" in h or "total grant" in h), None)

    if orig_c is not None and supp_c is not None and totp_c is not None:
        for r_i, row in enumerate(table.rows):
            o_v = row[orig_c].numeric_value
            s_v = row[supp_c].numeric_value
            t_v = row[totp_c].numeric_value
            if o_v is not None and s_v is not None and t_v is not None:
                if abs((o_v + s_v) - t_v) > max(0.2, abs(t_v) * 0.005):
                    errors.append(
                        f"Horizontal provision mismatch at row {r_i} ('{row[0].text_as_printed}'): {o_v} + {s_v} != {t_v}"
                    )

    # 3. Magnitude guard for unscaled raw Rupees in Crore-tagged tables (India GDP is ~3.3e7 cr, raw ₹ ~1e10)
    if table.unit_as_printed == "INR_crore":
        for row in table.rows:
            for cell in row[1:]:
                if cell.numeric_value is not None and abs(cell.numeric_value) > 100_000_000:
                    errors.append(
                        f"Magnitude alert in INR_crore table ({cell.text_as_printed}): possible raw Rupee value not scaled"
                    )
                    break

    return errors


def validate_and_summarize(
    report_id: str,
    tables: list[ExtractedTable],
    findings: list[FindingBlock],
    unmapped_aliases: list[UnmappedAliasCandidate],
    config: PipelineConfig,
) -> ValidationSummary:
    """Apply consensus + math gates to every table and verify cross-references."""
    machine_passed = 0
    quarantined = 0
    consensus_ok_count = 0
    math_ok_count = 0

    known_tables = {t.table_id_printed.split()[-1] for t in tables if t.table_id_printed and t.table_id_printed.startswith("Table")}
    known_apps = {t.table_id_printed.split()[-1] for t in tables if t.table_id_printed and t.table_id_printed.startswith("Appendix")}
    known_paras = {f.section_no for f in findings}

    for tab in tables:
        math_errs = validate_table_math(tab, config)
        tab.validation_errors = math_errs
        if tab.consensus_passed:
            consensus_ok_count += 1
        if not math_errs:
            math_ok_count += 1

        if tab.consensus_passed and not math_errs:
            tab.validation_status = ValidationStatus.NEEDS_REVIEW
            machine_passed += 1
        else:
            tab.validation_status = ValidationStatus.QUARANTINED
            quarantined += 1

    xref_issues: list[str] = []
    for fnd in findings:
        for tcode in fnd.referenced_tables:
            if known_tables and tcode not in known_tables:
                xref_issues.append(f"Para {fnd.section_no} references missing Table {tcode}")
        for acode in fnd.referenced_appendices:
            if known_apps and acode not in known_apps:
                xref_issues.append(f"Para {fnd.section_no} references missing Appendix {acode}")
        for pcode in fnd.referenced_paragraphs:
            if known_paras and pcode not in known_paras:
                xref_issues.append(f"Para {fnd.section_no} references missing Paragraph {pcode}")

    total = len(tables)
    return ValidationSummary(
        report_id=report_id,
        total_tables=total,
        machine_check_passed_tables=machine_passed,
        review_required_tables=total,
        verified_tables=0,
        quarantined_tables=quarantined,
        consensus_rate_pct=round((consensus_ok_count / total) * 100.0, 2) if total else 100.0,
        math_pass_rate_pct=round((math_ok_count / total) * 100.0, 2) if total else 100.0,
        cross_ref_issues=xref_issues[:100],
        unmapped_alias_count=len(unmapped_aliases),
    )
