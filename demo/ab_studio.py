"""Dedicated Seabed Dual A/B Comparison & Review Studio Server.

Serves at http://127.0.0.1:8782/ with side-by-side live interactive sandboxes,
recorded animated GIF previews, review voting/notes persistence, and JSON/MD export.
"""

from __future__ import annotations

import uvicorn
from fastapi import FastAPI
from fastapi.responses import HTMLResponse, JSONResponse

from demo.ab_assets import load_reviews, load_summary, register_ab_routes, render_studio_page


def create_studio_app() -> FastAPI:
    app = FastAPI(title="Seabed A/B Comparison & Review Studio")

    @app.get("/", response_class=HTMLResponse)
    async def studio_index() -> HTMLResponse:
        return HTMLResponse(render_studio_page(load_reviews()))

    @app.get("/api/summary")
    async def summary() -> JSONResponse:
        return JSONResponse(load_summary())

    register_ab_routes(app)
    return app


if __name__ == "__main__":
    uvicorn.run(create_studio_app(), host="127.0.0.1", port=8782, log_level="info")
