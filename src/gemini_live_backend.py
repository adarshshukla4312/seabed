"""Optional Native Gemini Live API Backend (gemini-live-1 / gemini-live-duplex-1 over v1beta WS).

Activated when GEMINI_API_KEY (or GOOGLE_AI_STUDIO_API) is configured and --gemini-live is enabled.
Streams live 16kHz PCM microphone audio + 1 FPS desktop JPEG (<48 KiB) to Gemini Live Interactions,
receives real-time transcripts & tool calls, executes desktop actions with Seabed HUD graphics,
and optionally plays back 24kHz voice responses (--speak).
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import time
from typing import Any

import cv2
import numpy as np

from src.audio_bargein import SAMPLE_RATE
from src.dsl import ParsedAction
from src.os_state import WindowsAppIndex, scan_foreground_uia
from src.perception import DesktopCaptureBackend
from src.session_logger import PhaseTrace, SessionPhaseLogger


def get_gemini_api_key() -> str:
    for name in ("GEMINI_API_KEY", "GOOGLE_AI_STUDIO_API", "GOOGLE_API_KEY"):
        val = os.environ.get(name, "").strip()
        if val:
            return val
    return ""


GEMINI_LIVE_TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "name": "launch_app",
        "description": "Launch or open a Windows application or web app (e.g. WhatsApp, Brave, Chrome, File Explorer, Notepad, YouTube, Settings, VS Code).",
        "parameters": {
            "type": "object",
            "properties": {"app_name": {"type": "string", "description": "Name of the app or URL to open"}},
            "required": ["app_name"],
        },
    },
    {
        "type": "function",
        "name": "click_element",
        "description": "Click a named button, tab, link, or input in the active Windows app using exact UIAutomation coordinates.",
        "parameters": {
            "type": "object",
            "properties": {"element_name": {"type": "string", "description": "Visible label of the UI element"}},
            "required": ["element_name"],
        },
    },
    {
        "type": "function",
        "name": "click_xy",
        "description": "Left-click normalized screen coordinates (0..1000 for both x and y) when an element is visual only.",
        "parameters": {
            "type": "object",
            "properties": {
                "x": {"type": "integer", "minimum": 0, "maximum": 1000},
                "y": {"type": "integer", "minimum": 0, "maximum": 1000},
                "label": {"type": "string"},
            },
            "required": ["x", "y"],
        },
    },
    {
        "type": "function",
        "name": "type_text",
        "description": "Type text into the currently focused field.",
        "parameters": {
            "type": "object",
            "properties": {
                "text": {"type": "string"},
                "press_enter": {"type": "boolean"},
            },
            "required": ["text"],
        },
    },
    {
        "type": "function",
        "name": "press_key",
        "description": "Press a keyboard key or shortcut combo (e.g. enter, esc, ctrl+t, ctrl+w, alt+tab, win+e, volume_up).",
        "parameters": {
            "type": "object",
            "properties": {"key_combo": {"type": "string"}},
            "required": ["key_combo"],
        },
    },
    {
        "type": "function",
        "name": "scroll",
        "description": "Scroll at the current mouse cursor.",
        "parameters": {
            "type": "object",
            "properties": {
                "direction": {"type": "string", "enum": ["up", "down"]},
                "amount": {"type": "integer"},
            },
            "required": ["direction"],
        },
    },
    {
        "type": "function",
        "name": "highlight_area",
        "description": "Draw a glowing Seabed HUD highlight box over normalized coordinates (0..1000) to guide the user visually.",
        "parameters": {
            "type": "object",
            "properties": {
                "x": {"type": "integer"},
                "y": {"type": "integer"},
                "width": {"type": "integer"},
                "height": {"type": "integer"},
                "label": {"type": "string"},
            },
            "required": ["x", "y", "width", "height", "label"],
        },
    },
]


class GeminiLiveRunner:
    """Streams live mic + 1 FPS desktop screen to Gemini Live 1 / Duplex 1 and executes tool calls."""

    def __init__(
        self,
        hud: Any,
        executor: Any,
        capture: DesktopCaptureBackend,
        app_index: WindowsAppIndex,
        duplex: bool = False,
        speak: bool = False,
        dry_run: bool = False,
        logger: SessionPhaseLogger | None = None,
    ) -> None:
        self.hud = hud
        self.executor = executor
        self.capture = capture
        self.app_index = app_index
        self.duplex = duplex
        self.speak = speak
        self.dry_run = dry_run
        self.logger = logger
        self._stop = asyncio.Event()
        self._win_rect = (0, 0, 1920, 1080)
        self._audio_out_q: asyncio.Queue[bytes] = asyncio.Queue(maxsize=128)
        self._last_speech_ns = 0
        self._last_user_tx = ""
        self._cmd_idx = 1

    def stop(self) -> None:
        self._stop.set()

    async def _exec_tool(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        t0 = time.perf_counter()
        self.hud.set_state("ACTING", f"GEMINI LIVE • {name}")
        if name == "launch_app":
            app = str(args.get("app_name") or "").strip()
            act = ParsedAction(kind="launch", text=app, raw=f"L {app}")
            res = await self.executor.execute(act, self._win_rect)
            ms = (time.perf_counter() - t0) * 1000
            self.hud.show_toast(f"Opened {app}", latency_ms=ms, tier="LIVE")
            return {"ok": res.ok, "error": res.error}

        if name == "click_element":
            target = str(args.get("element_name") or "").strip().lower()
            snap = await asyncio.to_thread(scan_foreground_uia, self.hud.get_own_pids(), 45, 220.0)
            match = next((el for el in snap.elements if el.name.lower() == target), None) or next(
                (el for el in snap.elements if target and target in el.name.lower()), None
            )
            if match is not None:
                if hasattr(self.executor, "set_next_highlight_rect"):
                    self.executor.set_next_highlight_rect(match.rect)
                l, top, w, h = self._win_rect
                nx = max(0, min(1000, int(round(((match.cx - l) / max(1, w)) * 1000))))
                ny = max(0, min(1000, int(round(((match.cy - top) / max(1, h)) * 1000))))
                act = ParsedAction(kind="click", x=nx, y=ny, label=match.name, raw=f"C #{match.idx}")
                res = await self.executor.execute(act, self._win_rect)
                ms = (time.perf_counter() - t0) * 1000
                self.hud.show_toast(f"Clicked {match.name}", latency_ms=ms, tier="LIVE+UIA")
                return {"ok": res.ok, "clicked": match.name}
            return {"ok": False, "error": f"Element '{target}' not found in UIA tree; use click_xy instead."}

        if name == "click_xy":
            x = int(args.get("x", 500))
            y = int(args.get("y", 500))
            lbl = str(args.get("label") or "")
            act = ParsedAction(kind="click", x=x, y=y, label=lbl, raw=f"C {x} {y} {lbl}")
            res = await self.executor.execute(act, self._win_rect)
            ms = (time.perf_counter() - t0) * 1000
            self.hud.show_toast(f"Clicked {lbl or f'({x},{y})'}", latency_ms=ms, tier="LIVE")
            return {"ok": res.ok}

        if name == "type_text":
            txt = str(args.get("text") or "")
            act = ParsedAction(kind="type", text=txt, raw=f"T {txt}")
            res = await self.executor.execute(act, self._win_rect)
            if args.get("press_enter"):
                await self.executor.execute(ParsedAction(kind="key", key="enter", raw="K enter"), self._win_rect)
            ms = (time.perf_counter() - t0) * 1000
            self.hud.show_toast(f"Typed {txt[:22]!r}", latency_ms=ms, tier="LIVE")
            return {"ok": res.ok}

        if name == "press_key":
            combo = str(args.get("key_combo") or "").strip().lower()
            res = await self.executor.execute(ParsedAction(kind="key", key=combo, raw=f"K {combo}"), self._win_rect)
            ms = (time.perf_counter() - t0) * 1000
            self.hud.show_toast(f"Pressed {combo}", latency_ms=ms, tier="LIVE")
            return {"ok": res.ok, "error": res.error}

        if name == "scroll":
            amt = int(args.get("amount", 480) or 480)
            dy = amt if args.get("direction", "down") == "down" else -amt
            res = await self.executor.execute(ParsedAction(kind="scroll", dy=dy, raw=f"S 0 0 {dy}"), self._win_rect)
            return {"ok": res.ok}

        if name == "highlight_area":
            l, t, w, h = self._win_rect
            rx = int(l + (int(args["x"]) / 1000.0) * w)
            ry = int(t + (int(args["y"]) / 1000.0) * h)
            rw = int((int(args["width"]) / 1000.0) * w)
            rh = int((int(args["height"]) / 1000.0) * h)
            self.hud.show_target((rx, ry, rx + rw, ry + rh), label=str(args.get("label") or ""))
            return {"ok": True}

        return {"ok": False, "error": f"Unknown tool: {name}"}

    async def run(self, audio_q: asyncio.Queue[np.ndarray]) -> None:
        from google import genai

        key = get_gemini_api_key()
        if not key:
            raise RuntimeError("No GEMINI_API_KEY configured")

        model = "gemini-live-duplex-1" if self.duplex else "gemini-live-1"
        thinking = "low" if self.duplex else "minimal"
        client = genai.Client(api_key=key, http_options={"api_version": "v1beta"})
        installed_list = ", ".join(self.app_index.installed_names(max_items=40))
        apps_clause = f" Installed Windows apps: {installed_list}." if installed_list else ""

        self.hud.set_state("THINKING", f"Connecting {model}...")
        interaction = client.interactions.create(
            model=model,
            store=False,
            system_instruction=(
                "You are Seabed, a real-time Windows 11 voice desktop agent. "
                "Execute user requests IMMEDIATELY via function tools while speaking briefly (under 8 words). "
                "Use launch_app with exact installed app names, or official https:// URLs for non-installed web apps."
                f"{apps_clause} "
                "Prefer click_element for labeled buttons/tabs, click_xy only for visual targets."
            ),
            tools=GEMINI_LIVE_TOOLS,
            generation_config={
                "thinking_level": thinking,
                "speech_config": [{"voice": "Fola", "language": "en-US"}],
            },
            api_version="v1beta",
        )

        # Grab initial win_rect
        snap0 = await self.capture.grab_frame(1, fmt="jpeg")
        self._win_rect = snap0.win_rect

        self.hud.set_state("LISTENING", f"GEMINI LIVE • {model}")
        async with client.aio.interactions.connect(interaction.id, api_version="v1beta") as session:
            async def _send_audio() -> None:
                while not self._stop.is_set():
                    try:
                        chunk = await asyncio.wait_for(audio_q.get(), timeout=0.25)
                    except asyncio.TimeoutError:
                        # Keepalive silence chunk for Duplex 1
                        pcm16 = b"\x00" * 640
                    else:
                        rms = float(np.sqrt(np.mean(chunk.astype(np.float32, copy=False) ** 2)))
                        if rms >= 0.012:
                            self._last_speech_ns = time.perf_counter_ns()
                        pcm16 = (np.clip(chunk, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()
                    await session.send({
                        "event_type": "input.audio.append",
                        "data": base64.b64encode(pcm16).decode("ascii"),
                    })

            async def _send_video() -> None:
                fid = 2
                while not self._stop.is_set():
                    try:
                        snap = await self.capture.grab_frame(fid, fmt="jpeg")
                        fid += 1
                        self._win_rect = snap.win_rect
                        small = cv2.resize(snap.bgr_full, (640, 360), interpolation=cv2.INTER_LINEAR)
                        ok, buf = cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, 60])
                        if ok and len(buf) < 47000:
                            await session.send({
                                "event_type": "input.video.append",
                                "mime_type": "image/jpeg",
                                "data": base64.b64encode(buf.tobytes()).decode("ascii"),
                            })
                    except Exception:
                        pass
                    await asyncio.sleep(1.0)

            async def _play_audio() -> None:
                if not self.speak:
                    return
                import sounddevice as sd

                with sd.RawOutputStream(samplerate=24000, channels=1, dtype="int16") as out_s:
                    while not self._stop.is_set():
                        try:
                            pcm = await asyncio.wait_for(self._audio_out_q.get(), timeout=0.2)
                            await asyncio.to_thread(out_s.write, pcm)
                        except asyncio.TimeoutError:
                            continue

            async def _recv_events() -> None:
                async for ev in session.receive():
                    if self._stop.is_set():
                        break
                    et = getattr(ev, "event_type", None) or (ev.get("event_type") if isinstance(ev, dict) else "")
                    d = ev if isinstance(ev, dict) else (ev.model_dump() if hasattr(ev, "model_dump") else {})
                    if et == "output.transcript.delta":
                        src = d.get("source", "")
                        txt = d.get("text", "")
                        if txt:
                            if src == "user":
                                self._last_user_tx = txt
                            self.hud.set_transcript(txt, "HEARING" if src == "user" else "THINKING")
                    elif et == "output.audio.append" and self.speak:
                        b64 = d.get("data", "")
                        if b64:
                            try:
                                self._audio_out_q.put_nowait(base64.b64decode(b64))
                            except asyncio.QueueFull:
                                pass
                    elif et == "output.interrupted":
                        while not self._audio_out_q.empty():
                            try:
                                self._audio_out_q.get_nowait()
                            except asyncio.QueueEmpty:
                                break
                        self.hud.set_state("LISTENING", f"GEMINI LIVE • {model}")
                    elif et == "function_call":
                        call_id = d.get("call_id", "")
                        name = d.get("name", "")
                        args = d.get("arguments") or {}
                        if isinstance(args, str):
                            try:
                                args = json.loads(args)
                            except json.JSONDecodeError:
                                args = {}
                        t_exec0 = time.perf_counter_ns()
                        res = await self._exec_tool(name, args)
                        t_exec1 = time.perf_counter_ns()
                        exec_ms = (t_exec1 - t_exec0) / 1_000_000.0
                        e2e_ms = (t_exec1 - self._last_speech_ns) / 1_000_000.0 if self._last_speech_ns else exec_ms
                        if self.logger is not None:
                            tr = self.logger.record(
                                PhaseTrace(
                                    cmd_id=self._cmd_idx,
                                    source="gemini_live",
                                    transcript=self._last_user_tx or f"{name}({args})",
                                    stt_engine="gemini_live",
                                    planner_mode="gemini_live",
                                    provider="gemini",
                                    model=model,
                                    llm_first_cmd_ms=max(0.0, e2e_ms - exec_ms),
                                    exec_ms=exec_ms,
                                    e2e_post_vad_ms=e2e_ms,
                                    e2e_from_speech_end_ms=e2e_ms,
                                    actions_executed=1 if res.get("ok") else 0,
                                    summary=f"{name}: {args}"[:36],
                                    outcome="ok" if res.get("ok") else "error",
                                    error=str(res.get("error") or ""),
                                )
                            )
                            self._cmd_idx += 1
                            print(self.logger.format_terminal(tr), flush=True)
                        await session.send({
                            "event_type": "function_result",
                            "call_id": call_id,
                            "name": name,
                            "is_error": not res.get("ok", False),
                            "result": res,
                        })
                        self.hud.set_state("LISTENING", f"GEMINI LIVE • {model}")
                    elif et == "error":
                        self.hud.set_state("ERROR", str(d.get("message") or d.get("code") or "Live API error")[:60])

            tasks = [
                asyncio.create_task(_send_audio()),
                asyncio.create_task(_send_video()),
                asyncio.create_task(_recv_events()),
                asyncio.create_task(_play_audio()),
            ]
            try:
                await self._stop.wait()
            finally:
                for t in tasks:
                    t.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
                try:
                    await session.complete()
                except Exception:
                    pass
