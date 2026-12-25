"""Interactive Split-Screen Demo Dashboard (R0 vs Concurrent R7), A/B Studio & WebRTC Endpoint.

Serves at http://127.0.0.1:8780/ and replays real measured JSONL traces from results/live/
(fallback results/dry_run/) with dual /hue design identities (?variant=a|b),
plus /studio, /preview/*, and /api/ab/* routes.
"""

from __future__ import annotations

from typing import Any

import uvicorn
from fastapi import FastAPI, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse

from demo.ab_assets import (
    load_reviews,
    load_summary,
    register_ab_routes,
    render_dashboard_page,
    render_studio_page,
)
from src.perception import FrameSlot


def create_dashboard_app() -> FastAPI:
    app = FastAPI(title="Seabed Split-Screen Demo Dashboard & A/B Studio")
    slot = FrameSlot()
    bridges: list[Any] = []

    @app.get("/", response_class=HTMLResponse)
    async def index(
        variant: str = Query(default="b"),
        theme: str | None = Query(default=None),
    ) -> HTMLResponse:
        v = "a" if variant.lower() == "a" else "b"
        t = theme.lower() if theme and theme.lower() in ("light", "dark") else None
        return HTMLResponse(render_dashboard_page(variant=v, theme=t))

    @app.get("/studio", response_class=HTMLResponse)
    async def studio() -> HTMLResponse:
        return HTMLResponse(render_studio_page(load_reviews()))

    @app.get("/api/summary")
    async def summary() -> JSONResponse:
        return JSONResponse(load_summary())

    @app.post("/webrtc/offer")
    async def webrtc_offer(req: Request) -> JSONResponse:
        try:
            from src.webrtc_bridge import WebRTCCaptureBridge
        except Exception as exc:
            return JSONResponse(
                {"error": f"WebRTC capture bridge unavailable (aiortc not installed): {exc}"},
                status_code=503,
            )
        body = await req.json()
        bridge = WebRTCCaptureBridge(slot)
        bridges.append(bridge)
        ans = await bridge.accept_offer(body["sdp"], body.get("type", "offer"))
        return JSONResponse(ans)

    @app.get("/webrtc/stats")
    async def webrtc_stats() -> JSONResponse:
        return JSONResponse(slot.stats())

    register_ab_routes(app)
    return app


if __name__ == "__main__":
    uvicorn.run(create_dashboard_app(), host="127.0.0.1", port=8780, log_level="info")
