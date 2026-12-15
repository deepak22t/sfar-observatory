"""Unit tests for SFARCatalogue canonical indicator resolution."""

from sfar_pipeline.catalogue import SFARCatalogue
from sfar_pipeline.config import PipelineConfig


def test_catalogue_resolution_methods() -> None:
    cfg = PipelineConfig.default()
    cat = SFARCatalogue(cfg.catalogue_dir)

    m_lmmh = cat.resolve_label("4059-60-051-0-04-132")
    assert m_lmmh is not None
    assert m_lmmh.match_method == "lmmh_code"
    assert m_lmmh.indicator_id == "SFAR.EXP.CAP.OUTLAY"

    m_exact = cat.resolve_label("State's Own Tax Revenue")
    assert m_exact is not None
    assert m_exact.indicator_id == "SFAR.REC.REV.OWN_TAX"

    m_flash = cat.resolve_label("Pending status of Unadjusted Temporary Advances in 2024-25")
    assert m_flash is not None
    assert m_flash.indicator_id == "SFAR.QUAL.TEMP_ADVANCES_TA_BILLS"

    m_fuzzy = cat.resolve_label("Ways and Means Advance from RBI", pillar_hint="DEFICIT_DEBT")
    assert m_fuzzy is not None
    assert m_fuzzy.indicator_id == "SFAR.DEBT.WMA_DAYS_AMOUNT"
