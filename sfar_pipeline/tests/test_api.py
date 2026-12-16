"""Integration and dynamic zero-hardcoding tests for the SFAR API and dashboard assets."""

from __future__ import annotations

import json
from pathlib import Path
import shutil

from fastapi.testclient import TestClient

from sfar_pipeline.api.server import create_app
from sfar_pipeline.config import PipelineConfig


def test_real_bundles_meta_geojson_and_overview() -> None:
    app = create_app(PipelineConfig.default())
    client = TestClient(app)

    meta_res = client.get("/api/meta")
    assert meta_res.status_code == 200
    meta = meta_res.json()
    state_codes = {s["state_code"] for s in meta["states"]}
    assert {"AP", "AS", "JH", "KA", "MH"}.issubset(state_codes)
    assert "2024-25" in meta["financial_years"]
    assert len(meta["pillars"]) == 6

    geo_res = client.get("/api/geojson")
    assert geo_res.status_code == 200
    geo = geo_res.json()
    assert len(geo["features"]) == 36
    has_data_codes = {
        f["properties"]["state_code"]
        for f in geo["features"]
        if f["properties"]["has_data"] is True
    }
    assert has_data_codes == state_codes

    ov_all = client.get("/api/overview?state=ALL&fy=ALL").json()
    assert ov_all["mode"] == "all_states"
    assert len(ov_all["map_states"]) >= 5
    assert len(ov_all["kpi_cards"]) >= 6

    for code in ("KA", "AS"):
        ov_st = client.get(f"/api/overview?state={code}&fy=2024-25").json()
        assert ov_st["mode"] == "single_state"
        assert ov_st["selected_state"]["state_code"] == code
        kpi_map = {k["indicator_id"]: k["primary_value"] for k in ov_st["kpi_cards"]}
        assert kpi_map["SFAR.REC.REV.TOTAL"] > 50000
        assert kpi_map["SFAR.EXP.REV.TOTAL"] > 50000
        assert kpi_map["SFAR.MACRO.GSDP"] > 500000


def test_pillars_indicator_table_search_and_pdf_render() -> None:
    app = create_app(PipelineConfig.default())
    client = TestClient(app)

    pil_res = client.get("/api/pillars/RECEIPTS?state=KA&fy=2024-25")
    assert pil_res.status_code == 200
    pil = pil_res.json()
    assert len(pil["indicators"]) >= 4
    assert len(pil["tables"]) >= 1

    ind_res = client.get("/api/indicators/SFAR.REC.REV.TOTAL?state=KA&fy=2024-25")
    assert ind_res.status_code == 200
    ind = ind_res.json()
    assert ind["primary_observation"]["latest_actual"] == 258153.0
    assert len(ind["state_comparisons"]) >= 2

    first_tbl_uid = pil["tables"][0]["table_uid"]
    tbl_res = client.get(f"/api/tables/{first_tbl_uid}")
    assert tbl_res.status_code == 200
    assert len(tbl_res.json()["rows"]) > 0

    srch = client.get("/api/search?q=Revenue").json()
    assert len(srch["indicators"]) >= 1

    png_res = client.get("/api/reports/SFAR_KA_2024_25/pages/1.png?dpi=100")
    assert png_res.status_code == 200
    assert png_res.content[:4] == b"\x89PNG"
    assert float(png_res.headers["X-Pdf-Width-Pt"]) > 100

    html_res = client.get("/")
    assert html_res.status_code == 200
    assert "SFAR Observatory" in html_res.text

    exp_res = client.get("/api/explorer?state=ALL&fy=ALL")
    assert exp_res.status_code == 200
    exp = exp_res.json()
    assert len(exp["tables"]) >= 250
    assert len(exp["pdf_charts"]) >= 100
    assert all(ch.get("report_id") for ch in exp["pdf_charts"])

    for pid in ("OVERVIEW", "RECEIPTS", "EXPENDITURE", "DEFICIT_DEBT", "BUDGET_CONTROL", "ACCOUNT_QUALITY"):
        p_data = client.get(f"/api/pillars/{pid}?state=ALL&fy=ALL").json()
        assert len(p_data["pillar_charts"]) >= 2
        assert all(c.get("report_id") for c in p_data["pdf_charts"])

    sample_chart = exp["pdf_charts"][0]
    bb = sample_chart["bbox"]
    crop_res = client.get(
        f"/api/reports/{sample_chart['report_id']}/crop.png",
        params={"pdf_page": sample_chart["pdf_page"], "x0": bb["x0"], "y0": bb["y0"], "x1": bb["x1"], "y1": bb["y1"], "dpi": 100},
    )
    assert crop_res.status_code == 200
    assert crop_res.content[:4] == b"\x89PNG"

    pdf_res = client.get(f"/api/reports/{sample_chart['report_id']}/pdf")
    assert pdf_res.status_code == 200
    assert "inline" in pdf_res.headers.get("content-disposition", "").lower()

    fnd_res = client.get("/api/findings?state=ALL&fy=ALL").json()
    assert fnd_res["count"] >= 100
    assert all(f.get("report_id") and (f.get("provenance") or {}).get("pdf_page", 0) >= 1 for f in fnd_res["items"])


def test_dynamic_discovery_with_new_state_bundle(tmp_path: Path) -> None:
    """Dropping any new state/year bundle dynamically updates meta, GeoJSON, and overview without code edits."""
    default_cfg = PipelineConfig.default()
    out_dir = tmp_path / "out"
    out_dir.mkdir(parents=True)

    # Copy one existing bundle as template and mutate purely into a synthetic 3rd state/FY
    src_bundle = json.loads((default_cfg.output_dir / "SFAR_AS_2024_25" / "report_bundle.json").read_text(encoding="utf-8"))
    src_bundle["metadata"]["report_id"] = "SFAR_MH_2025_26"
    src_bundle["metadata"]["state_code"] = "MH"
    src_bundle["metadata"]["state_or_ut"] = "Maharashtra"
    src_bundle["metadata"]["financial_year"] = "2025-26"
    src_bundle["validation_summary"]["report_id"] = "SFAR_MH_2025_26"
    for tbl in src_bundle["tables"]:
        tbl["report_id"] = "SFAR_MH_2025_26"
        tbl["table_uid"] = tbl["table_uid"].replace("SFAR_AS_2024_25", "SFAR_MH_2025_26")

    mh_dir = out_dir / "SFAR_MH_2025_26"
    mh_dir.mkdir()
    (mh_dir / "report_bundle.json").write_text(json.dumps(src_bundle), encoding="utf-8")

    cfg = PipelineConfig(catalogue_dir=default_cfg.catalogue_dir, output_dir=out_dir)
    client = TestClient(create_app(cfg))

    meta = client.get("/api/meta").json()
    assert [s["state_code"] for s in meta["states"]] == ["MH"]
    assert meta["financial_years"] == ["2025-26"]

    geo = client.get("/api/geojson").json()
    mh_feat = next(f for f in geo["features"] if f["properties"]["state_code"] == "MH")
    ka_feat = next(f for f in geo["features"] if f["properties"]["state_code"] == "KA")
    assert mh_feat["properties"]["has_data"] is True
    assert ka_feat["properties"]["has_data"] is False
