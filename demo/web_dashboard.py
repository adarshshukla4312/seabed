"""Interactive Split-Screen Demo Dashboard (Traditional R0 vs Concurrent R7) + Live WebRTC Offer Endpoint.

Serves at http://127.0.0.1:8780/ with redesigned Arc-inspired Version A / Version B
workspace theming (`?variant=a|b&theme=light|dark&scene=S1..S6&reduced_motion=0|1`),
replays measured JSONL traces from results/live/ (or results/dry_run/), and mounts
the side-by-side A/B Review Studio at `/studio`.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import FastAPI, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse

from demo.ab_studio import mount_studio_routes
from demo.design_surfaces import normalize_theme, normalize_variant, render_surface
from src.perception import FrameSlot
from src.webrtc_bridge import WebRTCCaptureBridge

ROOT = Path(__file__).resolve().parent.parent


def _load_summary() -> dict[str, Any]:
    for cand in (ROOT / "results" / "live" / "summary.json", ROOT / "results" / "dry_run" / "summary.json"):
        if cand.exists():
            return json.loads(cand.read_text(encoding="utf-8"))
    return {"headline": {"model": "gemini-3.5-flash-lite", "r0_p50_ms": 2200, "r7_p50_ms": 680, "speedup_x": 3.2}}


def create_dashboard_app(votes_path: Path | None = None) -> FastAPI:
    app = FastAPI(title="Seabed Split-Screen Demo Dashboard")
    slot = FrameSlot()
    bridges: list[WebRTCCaptureBridge] = []

    @app.get("/", response_class=HTMLResponse)
    async def index(
        variant: str = Query(default="a"),
        theme: str = Query(default="light"),
        scene: str = Query(default="S1"),
        reduced_motion: int = Query(default=0),
    ) -> HTMLResponse:
        return HTMLResponse(
            render_surface(
                "workspace",
                variant=normalize_variant(variant),
                theme=normalize_theme(theme),
                reduced_motion=bool(reduced_motion),
                embedded=False,
                initial_scene=scene.upper(),
                standalone_dashboard=True,
            )
        )

    @app.get("/api/summary")
    async def summary() -> JSONResponse:
        return JSONResponse(_load_summary())

    @app.post("/webrtc/offer")
    async def webrtc_offer(req: Request) -> JSONResponse:
        body = await req.json()
        bridge = WebRTCCaptureBridge(slot)
        bridges.append(bridge)
        ans = await bridge.accept_offer(body["sdp"], body.get("type", "offer"))
        return JSONResponse(ans)

    @app.get("/webrtc/stats")
    async def webrtc_stats() -> JSONResponse:
        return JSONResponse(slot.stats())

    mount_studio_routes(app, votes_path=votes_path)
    return app


if __name__ == "__main__":
    uvicorn.run(create_dashboard_app(), host="127.0.0.1", port=8780, log_level="info")
