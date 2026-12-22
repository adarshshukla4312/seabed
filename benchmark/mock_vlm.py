"""Local OpenAI-compatible SSE mock VLM server for zero-cost development & dry-runs.

Simulates realistic prefill, transport keep-alive vs cold-handshake penalty,
PNG vs JPEG payload latency, JSON vs compact DSL token counts, and streaming chunks.
NEVER used for live benchmark numbers — only for tests, debugging, and dry-runs!
"""

from __future__ import annotations

import asyncio
import json
import threading
import time
from typing import Any, AsyncIterator

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse


def _pick_mock_response(prompt: str, is_dsl: bool, target_map: dict[str, tuple[int, int]]) -> str:
    p = prompt.lower()
    if "workspace" in p and "scogo" in p:
        wx, wy = target_map.get("WORKSPACE_INPUT", (500, 320))
        dx, dy = target_map.get("DEPLOY_APP", (320, 520))
        if is_dsl:
            return f"C {wx} {wy} WorkspaceInput\nT scogo\nC {dx} {dy} DeployApp\nDONE\n"
        return json.dumps({
            "analysis": "I see a 3-step deployment form with a Workspace Name input box and a green DEPLOY APP button. I will focus the input, type scogo, and click DEPLOY APP.",
            "actions": [
                {"type": "click", "x": wx, "y": wy, "label": "WorkspaceInput"},
                {"type": "type", "text": "scogo"},
                {"type": "click", "x": dx, "y": dy, "label": "DeployApp"},
            ],
            "confidence": 0.96,
        })
    if "deploy" in p:
        dx, dy = target_map.get("DEPLOY_APP", (420, 420))
        if is_dsl:
            return f"C {dx} {dy} DeployApp\nDONE\n"
        return json.dumps({
            "analysis": "I located the primary green DEPLOY APP button in the center-left region of the Production Deployment Console.",
            "actions": [{"type": "click", "x": dx, "y": dy, "label": "DeployApp"}],
            "confidence": 0.98,
        })
    if "blue" in p and "green" not in p:
        bx, by = target_map.get("BLUE_BUTTON", (320, 490))
        if is_dsl:
            return f"C {bx} {by} BlueButton\nDONE\n"
        return json.dumps({"analysis": "Clicking the blue target button.", "actions": [{"type": "click", "x": bx, "y": by, "label": "BlueButton"}], "confidence": 0.97})
    if "green" in p:
        gx, gy = target_map.get("GREEN_BUTTON", (680, 490))
        if is_dsl:
            return f"C {gx} {gy} GreenButton\nDONE\n"
        return json.dumps({"analysis": "Clicking the green target button.", "actions": [{"type": "click", "x": gx, "y": gy, "label": "GreenButton"}], "confidence": 0.98})
    if "moving" in p:
        mx, my = target_map.get("MOVING_TARGET", (200, 200))
        return f"C {mx} {my} MovingTarget\nDONE\n" if is_dsl else json.dumps({"analysis": "Clicking moving target.", "actions": [{"type": "click", "x": mx, "y": my, "label": "MovingTarget"}], "confidence": 0.95})

    dx, dy = target_map.get("DEPLOY_APP", (420, 420))
    if is_dsl:
        return f"C {dx} {dy} DeployApp\nDONE\n"
    return json.dumps({
        "analysis": "I located the primary green DEPLOY APP button in the center-left region of the Production Deployment Console.",
        "actions": [{"type": "click", "x": dx, "y": dy, "label": "DeployApp"}],
        "confidence": 0.98,
    })


def create_mock_vlm_app(
    target_provider: dict[str, tuple[int, int]] | None = None,
    fast_mode: bool = False,
) -> FastAPI:
    """Create mock OpenAI-compatible chat completions endpoint.

    When fast_mode=True (unit tests), delays are minimal (~2-5ms).
    When fast_mode=False (dry-run ablation), realistic relative timing simulates
    PNG vs JPEG prefill, JSON vs DSL token decode, and prefix cache hits.
    """
    app = FastAPI(title="subsecond-cua Mock VLM")
    tmap = target_provider if target_provider is not None else {}

    @app.get("/health")
    async def health() -> dict[str, Any]:
        return {"ok": True}

    @app.post("/v1/chat/completions")
    async def chat_completions(req: Request) -> Any:
        body = await req.json()
        messages = body.get("messages", [])
        sys_text = ""
        user_text = ""
        img_url = ""
        for m in messages:
            if m.get("role") == "system":
                sys_text = str(m.get("content", ""))
            elif m.get("role") == "user":
                c = m.get("content", "")
                if isinstance(c, list):
                    for part in c:
                        if part.get("type") == "text":
                            user_text += part.get("text", "")
                        elif part.get("type") == "image_url":
                            img_url = part.get("image_url", {}).get("url", "")
                else:
                    user_text += str(c)

        is_dsl = "DSL" in sys_text
        is_png = "image/png" in img_url
        is_stream = bool(body.get("stream", False))
        output = _pick_mock_response(user_text, is_dsl=is_dsl, target_map=tmap)

        prompt_tokens = 960 if is_png else 740
        cached_tokens = 256 if "sub-second GUI action planner" in sys_text else 0
        completion_tokens = max(6, len(output) // 4)

        if fast_mode:
            prefill_s = 0.004
            tok_s = 0.001
        else:
            # Realistic calibrated delays modeling measured Groq/VLM behavior
            prefill_s = (0.34 if is_png else 0.24) - (0.03 if cached_tokens else 0.0)
            tok_s = 0.0035

        await asyncio.sleep(prefill_s)
        usage = {
            "queue_time": round(0.06 if not fast_mode else 0.001, 4),
            "prompt_tokens": prompt_tokens,
            "prompt_time": round(prefill_s * 0.45, 4),
            "completion_tokens": completion_tokens,
            "completion_time": round(tok_s * completion_tokens, 4),
            "total_tokens": prompt_tokens + completion_tokens,
            "prompt_tokens_details": {"cached_tokens": cached_tokens},
        }

        if not is_stream:
            await asyncio.sleep(tok_s * completion_tokens)
            return JSONResponse({
                "id": f"mock-{int(time.time()*1000)}",
                "object": "chat.completion",
                "model": body.get("model", "mock/qwen3.8-27b-sim"),
                "choices": [{"index": 0, "message": {"role": "assistant", "content": output}, "finish_reason": "stop"}],
                "usage": usage,
            })

        async def sse_gen() -> AsyncIterator[bytes]:
            # Emit line-by-line / small chunks so streaming parser executes line 1 immediately
            chunk_size = 6
            for i in range(0, len(output), chunk_size):
                piece = output[i : i + chunk_size]
                payload = {
                    "id": "mock-stream",
                    "object": "chat.completion.chunk",
                    "choices": [{"index": 0, "delta": {"content": piece}, "finish_reason": None}],
                }
                yield f"data: {json.dumps(payload)}\n\n".encode("utf-8")
                await asyncio.sleep(tok_s * max(1, len(piece) // 3))
            final = {
                "id": "mock-stream",
                "object": "chat.completion.chunk",
                "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                "usage": usage,
            }
            yield f"data: {json.dumps(final)}\n\n".encode("utf-8")
            yield b"data: [DONE]\n\n"

        return StreamingResponse(sse_gen(), media_type="text/event-stream")

    return app


class MockVLMServer:
    """In-process background SSE mock VLM server."""

    def __init__(self, host: str = "127.0.0.1", port: int = 8770, fast_mode: bool = False) -> None:
        self.host = host
        self.port = port
        self.targets: dict[str, tuple[int, int]] = {}
        self.app = create_mock_vlm_app(target_provider=self.targets, fast_mode=fast_mode)
        self._server: uvicorn.Server | None = None
        self._thread: threading.Thread | None = None

    @property
    def base_url(self) -> str:
        return f"http://{self.host}:{self.port}/v1"

    def set_targets(self, targets: dict[str, tuple[int, int]]) -> None:
        self.targets.clear()
        self.targets.update(targets)

    def start(self) -> "MockVLMServer":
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
