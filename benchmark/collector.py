"""Local deterministic HTTP collector & static server for benchmark testbed S1-S6."""

from __future__ import annotations

import json
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse

TESTBED_HTML = Path(__file__).resolve().parent / "testbed" / "index.html"


def create_collector_app(log_path: Path | None = None) -> FastAPI:
    app = FastAPI(title="subsecond-cua Testbed Collector")
    events: deque[dict[str, Any]] = deque(maxlen=5000)
    lock = threading.Lock()
    state = {"modal_armed": False, "modal_delay_ms": 150}

    @app.get("/health")
    async def health() -> dict[str, Any]:
        return {"ok": True, "events": len(events)}

    @app.get("/")
    async def index() -> FileResponse:
        return FileResponse(TESTBED_HTML, media_type="text/html")

    @app.post("/log")
    async def log_event(req: Request) -> JSONResponse:
        payload = await req.json()
        payload["server_recv_ns"] = time.perf_counter_ns()
        with lock:
            events.append(payload)
            if log_path is not None:
                log_path.parent.mkdir(parents=True, exist_ok=True)
                with log_path.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(payload) + "\n")
        return JSONResponse({"ok": True})

    @app.get("/events")
    async def get_events(since: int = 0) -> JSONResponse:
        with lock:
            items = list(events)[since:]
        return JSONResponse({"total": len(events), "events": items})

    @app.post("/reset")
    async def reset() -> JSONResponse:
        with lock:
            events.clear()
            state["modal_armed"] = False
        return JSONResponse({"ok": True})

    @app.post("/arm-modal")
    async def arm_modal(delay_ms: int = 150) -> JSONResponse:
        state["modal_armed"] = True
        state["modal_delay_ms"] = delay_ms
        return JSONResponse({"ok": True, "delay_ms": delay_ms})

    @app.get("/modal-state")
    async def modal_state() -> JSONResponse:
        return JSONResponse(state)

    return app


class CollectorServer:
    """In-process background uvicorn server for deterministic benchmark runs."""

    def __init__(self, host: str = "127.0.0.1", port: int = 8765, log_path: Path | None = None) -> None:
        self.host = host
        self.port = port
        self.app = create_collector_app(log_path=log_path)
        self._server: uvicorn.Server | None = None
        self._thread: threading.Thread | None = None

    @property
    def base_url(self) -> str:
        return f"http://{self.host}:{self.port}"

    def start(self) -> "CollectorServer":
        cfg = uvicorn.Config(self.app, host=self.host, port=self.port, log_level="warning")
        self._server = uvicorn.Server(cfg)
        self._thread = threading.Thread(target=self._server.run, daemon=True)
        self._thread.start()
        deadline = time.time() + 5.0
        while time.time() < deadline:
            if self._server.started:
                break
            time.sleep(0.02)
        return self

    def stop(self) -> None:
        if self._server is not None:
            self._server.should_exit = True
        if self._thread is not None:
            self._thread.join(timeout=3.0)


if __name__ == "__main__":
    uvicorn.run(create_collector_app(), host="127.0.0.1", port=8765, log_level="info")
