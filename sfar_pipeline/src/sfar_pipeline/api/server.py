"""FastAPI server exposing the dynamic SFAR API and serving the HTML/CSS/JS dashboard."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any, Optional

from fastapi import FastAPI, HTTPException, Query, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
import uvicorn

from sfar_pipeline.api.data_service import SFARDataService
from sfar_pipeline.config import PipelineConfig

_DASHBOARD_DIR = Path(__file__).resolve().parent.parent / "dashboard"


def create_app(config: Optional[PipelineConfig] = None) -> FastAPI:
    """Create the FastAPI application instance backed by SFARDataService."""
    service = SFARDataService(config=config)
    app = FastAPI(
        title="SFAR Governance Dashboard API",
        version="0.1.0",
        description="Modular, zero-hardcoding API over CAG State Finances Audit Reports (SFAR).",
    )
    app.state.sfar_service = service

    @app.get("/api/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/api/reload")
    def reload_bundles() -> dict[str, Any]:
        service.refresh()
        return {"status": "reloaded", "meta": service.get_meta()}

    @app.get("/api/meta")
    def get_meta() -> dict[str, Any]:
        return service.get_meta()

    @app.get("/api/geojson")
    def get_geojson() -> dict[str, Any]:
        return service.get_geojson()

    @app.get("/api/overview")
    def get_overview(
        state: Optional[str] = Query(default="ALL"),
        fy: Optional[str] = Query(default="ALL"),
    ) -> dict[str, Any]:
        return service.get_overview(state_code=state, fy=fy)

    @app.get("/api/pillars/{pillar}")
    def get_pillar(
        pillar: str,
        state: Optional[str] = Query(default="ALL"),
        fy: Optional[str] = Query(default="ALL"),
    ) -> dict[str, Any]:
        try:
            return service.get_pillar_view(pillar=pillar, state_code=state, fy=fy)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/indicators/{indicator_id}")
    def get_indicator(
        indicator_id: str,
        state: Optional[str] = Query(default="ALL"),
        fy: Optional[str] = Query(default="ALL"),
    ) -> dict[str, Any]:
        try:
            return service.get_indicator_detail(indicator_id=indicator_id, state_code=state, fy=fy)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/tables/{table_uid}")
    def get_table(table_uid: str) -> dict[str, Any]:
        try:
            return service.get_table_detail(table_uid=table_uid)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/findings")
    def get_findings(
        state: Optional[str] = Query(default="ALL"),
        fy: Optional[str] = Query(default="ALL"),
        pillar: Optional[str] = Query(default="ALL"),
        q: Optional[str] = Query(default=""),
        good_practice_only: bool = Query(default=False),
    ) -> dict[str, Any]:
        items = service.get_findings(
            state_code=state,
            fy=fy,
            pillar=pillar,
            q=q,
            good_practice_only=good_practice_only,
        )
        return {"count": len(items), "items": items}

    @app.get("/api/recommendations")
    def get_recommendations(
        state: Optional[str] = Query(default="ALL"),
        fy: Optional[str] = Query(default="ALL"),
        pillar: Optional[str] = Query(default="ALL"),
        rec_source: Optional[str] = Query(default="all"),
        q: Optional[str] = Query(default=""),
    ) -> dict[str, Any]:
        items = service.get_recommendations(
            state_code=state,
            fy=fy,
            pillar=pillar,
            rec_source=rec_source,
            q=q,
        )
        conclusions = service.get_conclusions(
            state_code=state,
            fy=fy,
            pillar=pillar,
        )
        return {"count": len(items), "items": items, "conclusions": conclusions}

    @app.get("/api/glossary")
    def get_glossary(q: Optional[str] = Query(default="")) -> dict[str, Any]:
        items = service.get_glossary(q=q)
        return {"count": len(items), "items": items}

    @app.get("/api/search")
    def search(
        q: str = Query(default=""),
        state: Optional[str] = Query(default="ALL"),
        fy: Optional[str] = Query(default="ALL"),
    ) -> dict[str, Any]:
        return service.global_search(q=q, state_code=state, fy=fy)

    @app.get("/api/reports/{report_id}/pages/{pdf_page}.png")
    def get_pdf_page_png(
        report_id: str,
        pdf_page: int,
        dpi: int = Query(default=160, ge=72, le=260),
    ) -> Response:
        try:
            png_bytes, meta = service.render_pdf_page_png(report_id=report_id, pdf_page=pdf_page, dpi=dpi)
        except (KeyError, FileNotFoundError, IndexError) as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

        headers = {
            "X-Pdf-Width-Pt": str(meta["pdf_width_pt"]),
            "X-Pdf-Height-Pt": str(meta["pdf_height_pt"]),
            "X-Image-Width-Px": str(meta["image_width_px"]),
            "X-Image-Height-Px": str(meta["image_height_px"]),
            "X-Total-Pages": str(int(meta["total_pages"])),
            "Access-Control-Expose-Headers": "X-Pdf-Width-Pt,X-Pdf-Height-Pt,X-Image-Width-Px,X-Image-Height-Px,X-Total-Pages",
        }
        return Response(content=png_bytes, media_type="image/png", headers=headers)

    @app.get("/api/explorer")
    def get_explorer(
        state: Optional[str] = Query(default="ALL"),
        fy: Optional[str] = Query(default="ALL"),
    ) -> dict[str, Any]:
        return service.get_explorer_data(state_code=state, fy=fy)

    @app.get("/api/reports/{report_id}/crop.png")
    def get_pdf_crop_png(
        report_id: str,
        pdf_page: int = Query(..., ge=1),
        x0: float = Query(...),
        y0: float = Query(...),
        x1: float = Query(...),
        y1: float = Query(...),
        dpi: int = Query(default=150, ge=72, le=240),
    ) -> Response:
        try:
            png_bytes = service.render_pdf_crop_png(
                report_id=report_id, pdf_page=pdf_page, x0=x0, y0=y0, x1=x1, y1=y1, dpi=dpi
            )
        except (KeyError, FileNotFoundError, IndexError) as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return Response(content=png_bytes, media_type="image/png")

    @app.get("/api/reports/{report_id}/pdf")
    def get_pdf_file(report_id: str) -> FileResponse:
        try:
            pdf_path = service.get_pdf_path(report_id)
        except (KeyError, FileNotFoundError) as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return FileResponse(
            path=pdf_path,
            media_type="application/pdf",
            headers={"Content-Disposition": f'inline; filename="{pdf_path.name}"'},
        )

    if (_DASHBOARD_DIR / "assets").exists():
        app.mount("/assets", StaticFiles(directory=str(_DASHBOARD_DIR / "assets")), name="assets")
    if (_DASHBOARD_DIR / "js").exists():
        app.mount("/js", StaticFiles(directory=str(_DASHBOARD_DIR / "js")), name="js")
    if (_DASHBOARD_DIR / "css").exists():
        app.mount("/css", StaticFiles(directory=str(_DASHBOARD_DIR / "css")), name="css")

    @app.get("/")
    def serve_index() -> FileResponse:
        index_path = _DASHBOARD_DIR / "index.html"
        if not index_path.exists():
            raise HTTPException(status_code=404, detail="Dashboard frontend not built yet.")
        return FileResponse(index_path, media_type="text/html")

    return app


app = create_app()


def main() -> None:
    parser = argparse.ArgumentParser(description="Serve the dynamic SFAR Governance Dashboard")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    uvicorn.run("sfar_pipeline.api.server:app", host=args.host, port=args.port, reload=False)


if __name__ == "__main__":
    main()
