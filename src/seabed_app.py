"""Seabed — Real-Time Voice & Visual HUD Desktop Agent for Windows.

Unified dual-channel semantic OS architecture (zero regexes, zero hardcoded app/hotkey/site tables):
  - Continuous background FrameSlot (512x512 JPEG) + OSStateSlot (Windows UIAutomation tree)
  - VAD-onset speculative OSStateSlot refresh while the user is still speaking (0.0ms voice-clock obs)
  - Warm keep-alive raw-PCM online STT (Groq Whisper if key set, else zero-key Google Web Speech en-IN)
    with live Moonshine v2 partial preview captions on the floating HUD pill
  - ONE unified model-driven streaming planner (`GeneralPlanner`): streams compact DSL over semantic
    UI elements (`C #<id>`, `T`, `K`, `S`, `L`, `W`, `DONE`) with automatic `LOOK` vision escalation
  - Optional native Gemini Live 1 / Duplex 1 streaming AV backend when GEMINI_API_KEY is configured

Usage:
  .venv\\Scripts\\python.exe -m src.seabed_app                   # live voice + HUD (zero-key online STT en-IN!)
  .venv\\Scripts\\python.exe -m src.seabed_app --dry-run         # preview HUD graphics & plans without clicking
  .venv\\Scripts\\python.exe -m src.seabed_app --gemini-live     # Gemini Live 1 streaming AV (when GEMINI_API_KEY set)
  .venv\\Scripts\\python.exe -m src.seabed_app --stt groq        # Groq Whisper Turbo (~200ms, when GROQ_API_KEY set)
"""

from __future__ import annotations

import argparse
import asyncio
import dataclasses
import os
import sys
import threading
import time
from typing import Any

import numpy as np

from src.audio_bargein import (
    AsyncMoonshinePreview,
    AudioClipRecorder,
    EnergyVADGate,
    FasterWhisperSTT,
    GeminiLiveSTT,
    GeminiTranscribeSTT,
    GoogleCloudWebSTT,
    GroqWhisperSTT,
    MoonshineStreamingSTT,
    SAMPLE_RATE,
    StreamingResampler,
    select_input_device,
    should_rescue_loud_bargein,
)
from src.concurrent_agent import ConcurrentAgent
from src.config import AblationConfig, ProviderConfig
from src.desktop_cli import (
    BackgroundScreenObserver,
    DryRunExecutor,
    SYSTEM_PROMPT_DESKTOP,
    build_phase_trace,
)
from src.executor import LinuxX11Executor, Win32Executor
from src.gemini_live_backend import GeminiLiveRunner, get_gemini_api_key
from src.general_planner import GeneralPlanner, SpeculativePlan, speculative_transcript_matches
from src.os_state import OSStateSlot, WindowsAppIndex
from src.os_tools import LocalSpeaker
from src.perception import DesktopCaptureBackend
from src.seabed_hud import SeabedHUD
from src.session_logger import PhaseTrace, SessionPhaseLogger, TurnDecisionTrace
from src.turn_classifier import TurnClassifier, create_turn_classifier
from src.kinglet_gate import KingletGateONNX, normalize_gate_query
from src.direct_dispatch import DirectDispatchDecision, DirectDispatchPolicy
from src.smart_turn import SmartTurnONNX


def spec_eot_matches(draft_tx: str, final_tx: str, min_jaccard: float = 0.75) -> bool:
    """Return True when an in-flight speculative EOT decision on `draft_tx` is safe to reuse for `final_tx`.

    Matches on exact normalized text, OR when both utterances have >= 2 words, share the exact same
    trailing word (critical for EOT completeness), and achieve Jaccard token overlap >= min_jaccard.
    """
    a = normalize_gate_query(draft_tx)
    b = normalize_gate_query(final_tx)
    if not a or not b:
        return False
    if a == b:
        return True
    ta = [w.strip(".,!?;:\"'()") for w in a.lower().split() if w.strip(".,!?;:\"'()")]
    tb = [w.strip(".,!?;:\"'()") for w in b.lower().split() if w.strip(".,!?;:\"'()")]
    if len(ta) < 2 or len(tb) < 2:
        return False
    if ta[-1] != tb[-1]:
        return False
    sa, sb = set(ta), set(tb)
    union = sa | sb
    return bool(union and (len(sa & sb) / len(union)) >= min_jaccard)


_LIVE_HEDGE_DELAY_S = 0.65
_LIVE_HEDGE_TIMEOUT_S = 1.40


def compute_fused_silence_chunks(
    base_chunks: int,
    kinglet_res: Any,
    smart_turn_prob: float | None,
) -> int | None:
    """Fuse local acoustic prosody (Smart Turn v3.2) with semantic turn gate (Kinglet).

    High-confidence acoustic completion (>= 0.90) prevents frozen macOS Kinglet false-holds
    from stretching crisp Windows commands to 640 ms, while uncertain prosody (< 0.90) still
    honors Kinglet holds and low acoustic completion (< 0.35) stretches silence for mid-clause pauses.
    """
    k_ny = float(getattr(kinglet_res, "not_yet_prob", -1.0)) if kinglet_res is not None else -1.0
    if smart_turn_prob is not None:
        p = float(smart_turn_prob)
        if p >= 0.95 and (k_ny < 0.0 or k_ny <= 0.18):
            return max(7, int(round(224.0 / 32.0)))
        if p >= 0.90:
            return None
        if p < 0.35:
            return min(24, base_chunks + 6)
    if kinglet_res is not None:
        if k_ny >= 0.70:
            return min(24, base_chunks + 5)
        if kinglet_res.is_safe_short_silence(prob_thresh=0.85, ny_thresh=0.05):
            return max(6, int(round(256.0 / 32.0)))
    return None


def _compute_waveform_bars(chunk_16k: np.ndarray, n_bars: int = 18) -> list[float]:
    """Compute 18 smooth visual amplitude bars from a 32ms 16kHz audio chunk."""
    if chunk_16k.size < 32:
        return [0.08] * n_bars
    x = chunk_16k.astype(np.float32, copy=False)
    win = np.hanning(x.size).astype(np.float32)
    spec = np.abs(np.fft.rfft(x * win))
    bins = spec[2 : min(spec.size, 130)]
    if bins.size < n_bars:
        rms = float(np.sqrt(np.mean(x ** 2)))
        amp = min(1.0, rms * 18.0)
        return [max(0.08, amp * (0.65 + 0.35 * np.sin(i * 0.6))) for i in range(n_bars)]
    edges = np.linspace(0, bins.size, n_bars + 1, dtype=int)
    bars: list[float] = []
    for i in range(n_bars):
        seg = bins[edges[i] : max(edges[i] + 1, edges[i + 1])]
        val = float(np.mean(seg))
        bars.append(max(0.08, min(1.0, (val / 3.8) ** 0.72)))
    return bars


class SeabedController:
    """Runs mic capture, warm online STT, OSStateSlot, unified GeneralPlanner, and optional Gemini Live."""

    def __init__(self, args: argparse.Namespace, hud: SeabedHUD) -> None:
        self.args = args
        self.hud = hud
        self.lang = args.lang
        self.stt_mode = args.stt
        self._muted = False
        self._stop_requested = False
        self._loop: asyncio.AbstractEventLoop | None = None
        self._active_task: asyncio.Task[Any] | None = None
        self._live_runner: GeminiLiveRunner | None = None
        self._cmd_idx = 1
        self.logger = SessionPhaseLogger(log_dir=args.log_dir)

        self.app_index = WindowsAppIndex(preload_async=True)
        self.os_slot = OSStateSlot()
        self.provider_cfg = ProviderConfig.from_env(provider_override=args.provider or None)
        if args.model:
            self.provider_cfg = dataclasses.replace(self.provider_cfg, model=args.model)

        self.ablation = AblationConfig.for_rung("R7")
        self.ablation = dataclasses.replace(
            self.ablation,
            image_width=args.size,
            image_height=args.size,
            max_tokens_dsl=512,
            extra={
                **self.ablation.extra,
                "system_prompt": SYSTEM_PROMPT_DESKTOP,
            },
        )
        self.capture = DesktopCaptureBackend(monitor_index=args.monitor)
        if args.dry_run:
            self.executor: Any = DryRunExecutor()
        elif sys.platform == "win32":
            self.executor = Win32Executor(app_index=self.app_index, on_action_visual=self._on_visual)
        else:
            self.executor = LinuxX11Executor()
        self.agent = ConcurrentAgent(self.provider_cfg, self.ablation, self.capture, self.executor)
        self.planner = GeneralPlanner(
            agent=self.agent,
            os_slot=self.os_slot,
            app_index=self.app_index,
            executor=self.executor,
            skip_pids=self.hud.get_own_pids(),
            hud=self.hud,
            step_logger=self.logger,
        )

        self._google_stt = GoogleCloudWebSTT(language=self.lang)
        self._live_stt: GeminiLiveSTT | None = None
        self._live_stt_bargein = False
        tg_mode = str(getattr(args, "turn_gate", "auto") or "auto").lower()
        tp_req = str(getattr(args, "turn_provider", "auto") or "auto").lower()
        if tp_req == "auto" and tg_mode in ("drex", "gemini"):
            tp_req = tg_mode
        self._turn_clf = create_turn_classifier(
            provider=tp_req,
            model=str(getattr(args, "turn_model", "") or ""),
        )
        self._turn_gate_mode = tg_mode
        self._kinglet_gate = KingletGateONNX()
        self._direct_dispatch = DirectDispatchPolicy()
        self._smart_turn = SmartTurnONNX()
        self._open_windows_cache: list[tuple[int, str, str]] = []
        self._open_windows_cache_at: float = 0.0
        self._last_live_interim: str = ""
        if hasattr(self.planner, "set_element_ranker"):
            self.planner.set_element_ranker(self._rank_elements_for_prompt)
        self._gemini_stt: GeminiTranscribeSTT | None = None
        self._groq_stt: GroqWhisperSTT | None = None
        self._last_stt_conf: dict[str, float] = {}
        self._moon_preview: MoonshineStreamingSTT | None = None
        self._preview_worker: AsyncMoonshinePreview | None = None
        self._whisper_fb: FasterWhisperSTT | None = None
        self._vad: EnergyVADGate | None = None
        self._tts_speaking = False
        self.speaker = LocalSpeaker(
            enabled=not bool(getattr(args, "no_tts", False)),
            on_speaking_change=self._on_speaking_change,
        )
        if hasattr(self.planner, "set_step_callback"):
            self.planner.set_step_callback(self._on_step_progress)
        rec_enabled = not bool(getattr(args, "no_record_audio", False))
        self.recorder = (
            AudioClipRecorder(log_dir=args.log_dir, session_id=self.logger.session_id)
            if rec_enabled
            else None
        )
        if self.recorder is not None:
            print(f"[SEABED] Recording ALWAYS ON -> {self.recorder.out_dir} | traces={self.logger.trace_path}")

    def _on_speaking_change(self, speaking: bool) -> None:
        self._tts_speaking = bool(speaking)

    def _on_step_progress(self, cur: int, total: int, desc: str) -> None:
        self.hud.set_badge(f"STEP {cur}/{total} • {desc}"[:44])

    def _on_visual(
        self,
        kind: str,
        pos: tuple[int, int],
        rect: tuple[int, int, int, int] | None,
        label: str,
    ) -> None:
        if kind in ("click", "double_click", "right_click"):
            px, py = pos
            box = rect if rect is not None else (px - 32, py - 24, px + 32, py + 24)
            self.hud.show_target(box, label=label or kind.upper(), color="#22D3EE", duration_s=1.15)
            self.hud.animate_cursor(px, py, label="Seabed", duration_s=0.18)
            self.hud.show_click_ripple(px, py, color="#34D399")
        elif kind == "scroll":
            px, py = pos
            self.hud.show_click_ripple(px, py, color="#38BDF8")

    # ---------- Thread-safe callbacks from HUD ----------
    def request_mute(self, muted: bool) -> None:
        self._muted = muted
        if muted:
            self.hud.set_state("MUTED", "MIC MUTED • Click pill to type")
        else:
            self.hud.set_state("LISTENING", self._ready_badge())

    def request_stop(self) -> None:
        loop = self._loop
        if loop is None:
            return

        def _cancel() -> None:
            self.speaker.stop()
            self.hud.clear_response()
            if hasattr(self.planner, "clear_task_state"):
                self.planner.clear_task_state()
            if self._live_runner is not None:
                self._live_runner.stop()
            if self._active_task is not None and not self._active_task.done():
                self.agent.trigger_bargein(reason="hud_stop")
                self._active_task.cancel()

        loop.call_soon_threadsafe(_cancel)

    def request_text_command(self, text: str) -> None:
        loop = self._loop
        if loop is None or not text.strip():
            return

        def _submit() -> None:
            self.speaker.stop()
            if self._active_task is not None and not self._active_task.done():
                if hasattr(self.planner, "save_interrupted_task"):
                    self.planner.save_interrupted_task()
                self.agent.trigger_bargein(reason="text_bargein")
                self._active_task.cancel()
            idx = self._cmd_idx
            self._cmd_idx += 1
            now_ns = time.perf_counter_ns()
            self._active_task = asyncio.create_task(
                self._dispatch_command(
                    text.strip(),
                    idx,
                    source="text",
                    stt_ms=0.0,
                    stt_engine="text",
                    t_last_speech_ns=now_ns,
                    t_vad_end_ns=now_ns,
                )
            )

        loop.call_soon_threadsafe(_submit)

    def request_settings_reload(self, saved: dict[str, str]) -> None:
        if saved.get("STT_LANG"):
            self.lang = saved["STT_LANG"]
            self._google_stt.language = self.lang
            if self._gemini_stt is not None:
                self._gemini_stt.language = self.lang
        gemini_key = saved.get("GEMINI_API_KEY", "").strip()
        if gemini_key:
            self._gemini_stt = GeminiTranscribeSTT(api_key=gemini_key, language=self.lang)
            if self._turn_clf.provider == "gemini":
                self._turn_clf.api_key = gemini_key
            if self._live_stt is not None:
                self._live_stt.api_key = gemini_key
            else:
                self._live_stt = GeminiLiveSTT(api_key=gemini_key, on_interim=self._on_live_interim)
        nace_key = (saved.get("NACE_API_KEY") or saved.get("DREX_API_KEY") or "").strip()
        if nace_key and self._turn_clf.provider == "drex":
            self._turn_clf.api_key = nace_key
        groq_key = saved.get("GROQ_API_KEY", "").strip()
        if groq_key:
            self._groq_stt = GroqWhisperSTT(api_key=groq_key, language=self.lang)
        self.hud.set_state("LISTENING", self._ready_badge())

    def _on_live_interim(self, text: str) -> None:
        if not text:
            return
        self._last_live_interim = text
        busy = self._active_task is not None and not self._active_task.done()
        if not busy or self._live_stt_bargein:
            self.hud.set_transcript(text, "HEARING")

    def _rank_elements_for_prompt(self, query: str, snap: Any, top_k: int = 12) -> list[int]:
        """Shortlist live UIA elements with Kinglet while preserving ordered TabItem siblings intact."""
        if not self._kinglet_gate.available:
            return []
        g_elems = list(getattr(snap, "elements", None) or [])
        if len(g_elems) <= top_k:
            return []
        tabs = [el for el in g_elems if getattr(el, "control_type", "") == "TabItem"]
        kept_tab_ids: list[int] = []
        if tabs:
            if len(tabs) <= 10:
                kept_tab_ids = [el.idx for el in tabs]
            else:
                sel = [el for el in tabs if getattr(el, "is_selected", False)]
                sub = list(tabs[: max(1, 9 - len(sel))])
                for s in sel:
                    if s not in sub:
                        sub.append(s)
                if tabs[-1] not in sub:
                    sub.append(tabs[-1])
                sub.sort(key=lambda e: getattr(e, "cx", 0))
                kept_tab_ids = [el.idx for el in sub]
        non_tab_elems = [el for el in g_elems if getattr(el, "control_type", "") != "TabItem"]
        g_title = str(getattr(snap, "win_title", "") or "")
        g_key = f"rank|{getattr(snap, 'hwnd', 0)}|{g_title}|{len(non_tab_elems)}"
        cands = KingletGateONNX.build_candidates(non_tab_elems, [], win_title=g_title, include_system=False)
        ranked_non_tab: list[int] = []
        if cands:
            res = self._kinglet_gate.score(query, cands, cache_key=g_key, top_k=top_k)
            if res is not None:
                ranked_non_tab = [c.element_id for c, _p in res.shortlist if c.element_id > 0]
        # Preserve up to 2 Edit/ComboBox inputs alongside tabs + top ranked controls.
        input_ids = [el.idx for el in non_tab_elems if getattr(el, "control_type", "") in ("Edit", "ComboBox")][:2]
        out: list[int] = []
        seen: set[int] = set()
        for eid in kept_tab_ids + input_ids + ranked_non_tab:
            if eid > 0 and eid not in seen:
                seen.add(eid)
                out.append(eid)
        return out

    def _should_bypass_eot_for_pending_question(self, text: str) -> bool:
        """Bypass EOT only for crisp 1-2 word replies ('Yes', 'No', 'Cancel') to a pending ASK card."""
        if not (hasattr(self.planner, "has_pending_question") and self.planner.has_pending_question()):
            return False
        words = [w for w in (text or "").strip().split() if w]
        return len(words) <= 2

    def _score_kinglet_gate(self, query: str) -> Any:
        """Score a partial or finalized utterance against pre-warmed OS + app + window + UIA candidates."""
        if not self._kinglet_gate.available:
            return None
        snap_g = self.os_slot.get()
        g_elems = list(snap_g.elements) if snap_g is not None else []
        g_title = snap_g.win_title if snap_g is not None else ""
        g_apps = self.app_index.installed_names(max_items=40)
        g_wins = list(self._open_windows_cache)
        g_key = f"{getattr(snap_g, 'hwnd', 0)}|{g_title}|{len(g_elems)}|{len(g_apps)}|{len(g_wins)}"
        g_cands = KingletGateONNX.build_candidates(
            g_elems,
            g_apps,
            win_title=g_title,
            open_windows=g_wins,
            include_system=True,
        )
        return self._kinglet_gate.score(query, g_cands, cache_key=g_key, top_k=16)

    def _use_gemini_live_stt(self) -> bool:
        gemini_key = os.environ.get("GEMINI_API_KEY", "").strip()
        return bool(gemini_key and self.stt_mode in ("auto", "gemini-live"))

    def request_shutdown(self) -> None:
        self._stop_requested = True
        self.request_stop()

    def _active_stt_label(self) -> str:
        if self._use_gemini_live_stt():
            return "Gemini Live STT"
        if self.stt_mode == "gemini" or (self.stt_mode == "auto" and os.environ.get("GEMINI_API_KEY", "").strip()):
            return "Gemini Transcribe"
        if self.stt_mode == "groq" or (self.stt_mode == "auto" and os.environ.get("GROQ_API_KEY", "").strip()):
            return "Groq Whisper"
        if self.stt_mode == "whisper":
            return "Whisper local"
        if self.stt_mode == "moonshine":
            return "Moonshine local"
        return f"Online STT ({self.lang})"

    def _ready_badge(self) -> str:
        if self.args.gemini_live and get_gemini_api_key():
            return f"READY • Gemini Live ({'duplex' if self.args.duplex else 'live-1'})"
        return f"READY • {self._active_stt_label()} + {self.provider_cfg.provider}"

    # ---------- Async Background Thread ----------
    def start_thread(self) -> threading.Thread:
        t = threading.Thread(target=self._thread_main, daemon=True)
        t.start()
        return t

    def _thread_main(self) -> None:
        asyncio.run(self._async_main())

    def _prewarm_kinglet_gate(self, snap: Any) -> None:
        """Refresh open-window cache & pre-embed unseen UIA candidates off the voice critical path."""
        if not self._kinglet_gate.available:
            return
        now = time.monotonic()
        if (now - self._open_windows_cache_at) >= 1.5:
            try:
                from src.os_state import list_open_windows_with_exe

                self._open_windows_cache = list_open_windows_with_exe(self.hud.get_own_pids(), max_items=16)
                self._open_windows_cache_at = now
            except Exception:
                pass
        if snap is None:
            return
        g_elems = list(getattr(snap, "elements", None) or [])
        g_title = str(getattr(snap, "win_title", "") or "")
        g_apps = self.app_index.installed_names(max_items=40)
        g_wins = list(self._open_windows_cache)
        g_key = f"{getattr(snap, 'hwnd', 0)}|{g_title}|{len(g_elems)}|{len(g_apps)}|{len(g_wins)}"
        g_cands = KingletGateONNX.build_candidates(g_elems, g_apps, win_title=g_title, open_windows=g_wins)
        self._kinglet_gate.prewarm(g_key, g_cands)

    async def _background_observer(self, stop_ev: asyncio.Event) -> None:
        """Event-driven observer: refreshes OSStateSlot on WinEventHook focus/title updates and keeps Live STT warm."""
        last_uia_refresh = 0.0
        last_stt_check = 0.0
        ev_seq = self.os_slot.event_seq() if hasattr(self.os_slot, "event_seq") else 0
        while not stop_ev.is_set():
            t0 = time.monotonic()
            new_seq = self.os_slot.event_seq() if hasattr(self.os_slot, "event_seq") else ev_seq
            event_fired = new_seq > ev_seq
            ev_seq = new_seq
            if event_fired or self.os_slot.foreground_hwnd_changed() or (t0 - last_uia_refresh) >= 1.5:
                last_uia_refresh = t0
                try:
                    snap = await self.os_slot.refresh(self.hud.get_own_pids())
                    if self._turn_gate_mode in ("auto", "kinglet") and self._kinglet_gate.available:
                        await asyncio.to_thread(self._prewarm_kinglet_gate, snap)
                except Exception:
                    pass
            if (
                (t0 - last_stt_check) >= 2.0
                and self._use_gemini_live_stt()
                and self._live_stt is not None
                and not getattr(self._live_stt, "_in_turn", False)
            ):
                last_stt_check = t0
                try:
                    if self._live_stt._needs_reconnect():
                        await self._live_stt.connect()
                except Exception:
                    pass
            has_ev = bool(hasattr(self.os_slot, "has_event_monitor") and self.os_slot.has_event_monitor() is True)
            wait_s = 1.5 if has_ev else 0.15
            if has_ev and hasattr(self.os_slot, "wait_for_change"):
                ev_seq, _kind, _h = await self.os_slot.wait_for_change(
                    ev_seq, timeout_s=wait_s, skip_pids=self.hud.get_own_pids()
                )
            else:
                await asyncio.sleep(wait_s)

    async def _init_optional_preview_stt(self) -> None:
        """Warm streaming/online STT, ONNX gates, Moonshine drafts, and failover LLM pools concurrently."""
        gemini_key = os.environ.get("GEMINI_API_KEY", "").strip()
        groq_key = os.environ.get("GROQ_API_KEY", "").strip()

        async def _warm_failover() -> None:
            if not hasattr(self.planner, "prewarm_failover_clients"):
                return
            try:
                warmed = await self.planner.prewarm_failover_clients(max_text=1, max_vision=1)
                if warmed:
                    print(f"[PLANNER] Pre-warmed {warmed} failover HTTP pool(s)")
            except Exception as exc:
                print(f"[PLANNER] Failover warmup warning ({exc})")

        async def _warm_turn_clf() -> None:
            if not self._turn_clf.can_call():
                return
            try:
                await self._turn_clf.start()
                pw_ms = await self._turn_clf.prewarm()
                pw_note = f" (warm={pw_ms:.0f}ms)" if pw_ms > 0 else ""
                print(
                    f"[TURN] TurnClassifier={self._turn_clf.provider}/{self._turn_clf.model} "
                    f"strategy={self._turn_clf.eot_strategy} hold_th={self._turn_clf.default_hold_thresh:.2f}{pw_note}"
                )
            except Exception as exc:
                print(f"[TURN] TurnClassifier warmup warning ({exc})")

        async def _warm_kinglet() -> None:
            if self._turn_gate_mode not in ("auto", "kinglet"):
                return
            try:
                ok = await asyncio.to_thread(self._kinglet_gate.load)
                if ok:
                    print(f"[GATE] KingletGateONNX ({self._kinglet_gate.model_path.name}) ready in {self._kinglet_gate.load_ms:.0f}ms")
                    if not bool(getattr(self.args, "no_direct_dispatch", False)):
                        dd_ok = await asyncio.to_thread(self._direct_dispatch.load)
                        if dd_ok:
                            print(
                                f"[GATE] DirectDispatchPolicy ready in {self._direct_dispatch.load_ms:.1f}ms "
                                f"(th={self._direct_dispatch.threshold:.2f}, $0 LLM local fast-path)"
                            )
            except Exception as exc:
                print(f"[GATE] KingletGateONNX warmup warning ({exc})")

        async def _warm_smart_turn() -> None:
            if self._turn_gate_mode == "off" or bool(getattr(self.args, "no_smart_turn", False)):
                return
            try:
                st_ok = await asyncio.to_thread(self._smart_turn.load)
                if st_ok:
                    print(f"[GATE] SmartTurnONNX ({self._smart_turn.model_path.name}) ready in {self._smart_turn.load_ms:.0f}ms")
            except Exception as exc:
                print(f"[GATE] SmartTurnONNX warmup warning ({exc})")

        async def _warm_live_stt() -> None:
            if not self._use_gemini_live_stt():
                return
            try:
                if self._live_stt is None or self._live_stt.api_key != gemini_key:
                    self._live_stt = GeminiLiveSTT(api_key=gemini_key, on_interim=self._on_live_interim)
                self._live_stt.set_context_prompt(self.app_index.installed_names(max_items=60))
                await self._live_stt.connect()
                print(f"[STT] GeminiLiveSTT ready in {self._live_stt.connect_ms:.0f}ms")
            except Exception as exc:
                print(f"[STT] GeminiLiveSTT warmup warning ({exc}); will retry on speech onset")

        async def _warm_cloud_rest_stt() -> None:
            if self._use_gemini_live_stt():
                # Warm fast Groq Whisper Turbo (~200-400 ms) for parallel tail-hedging on Live WS stalls.
                if groq_key:
                    try:
                        if self._groq_stt is None or self._groq_stt.api_key != groq_key:
                            self._groq_stt = GroqWhisperSTT(
                                api_key=groq_key,
                                language=self.lang,
                                model="whisper-large-v3-turbo",
                            )
                        self._groq_stt.set_context_prompt(self.app_index.installed_names(max_items=36))
                        await asyncio.to_thread(self._groq_stt.load)
                    except Exception:
                        pass
                try:
                    if self._gemini_stt is None or self._gemini_stt.api_key != gemini_key:
                        self._gemini_stt = GeminiTranscribeSTT(api_key=gemini_key, language=self.lang)
                    self._gemini_stt.set_context_prompt(self.app_index.installed_names(max_items=36))
                    await asyncio.to_thread(self._gemini_stt.load)
                except Exception:
                    pass
            elif self.stt_mode == "gemini" or (self.stt_mode == "auto" and gemini_key):
                try:
                    if self._gemini_stt is None or self._gemini_stt.api_key != gemini_key:
                        self._gemini_stt = GeminiTranscribeSTT(api_key=gemini_key, language=self.lang)
                    self._gemini_stt.set_context_prompt(self.app_index.installed_names(max_items=36))
                    await asyncio.to_thread(self._gemini_stt.load)
                except Exception:
                    pass
            elif self.stt_mode == "groq" or (self.stt_mode == "auto" and groq_key):
                try:
                    if self._groq_stt is None or self._groq_stt.api_key != groq_key:
                        self._groq_stt = GroqWhisperSTT(api_key=groq_key, language=self.lang)
                    self._groq_stt.set_context_prompt(self.app_index.installed_names(max_items=36))
                    await asyncio.to_thread(self._groq_stt.load)
                except Exception:
                    pass
            elif self.stt_mode in ("auto", "google"):
                try:
                    await asyncio.to_thread(self._google_stt.load)
                except Exception:
                    pass

        async def _warm_moonshine() -> None:
            # Do not burn 356 MiB RAM / CPU running Moonshine drafts on live cloud STT turns:
            # real-world Indian-English testing showed 0.344 proxy WER and misheard app names.
            # Only load Moonshine if the user explicitly opts in via --stt moonshine or --speculate.
            if self.stt_mode != "moonshine" and not bool(getattr(self.args, "speculate", False)):
                return
            if bool(getattr(self.args, "no_local_preview", False)):
                return
            try:
                m = MoonshineStreamingSTT(arch="small")
                await asyncio.to_thread(m.load)
                self._moon_preview = m
                self._preview_worker = AsyncMoonshinePreview(m)
                print("[STT] Opt-in local Moonshine preview ready")
            except Exception:
                self._moon_preview = None
                self._preview_worker = None

        await asyncio.gather(
            _warm_live_stt(),
            _warm_kinglet(),
            _warm_smart_turn(),
            _warm_turn_clf(),
            _warm_failover(),
            _warm_cloud_rest_stt(),
            _warm_moonshine(),
            return_exceptions=True,
        )

    async def _finalize_stt(self, audio_16k: np.ndarray, *, prefer_groq: bool = False) -> tuple[str, float, str]:
        """Finalize speech utterance via warm keep-alive cloud STT with clean offline fallback."""
        self._last_stt_conf = {}
        mode = self.stt_mode
        gemini_key = os.environ.get("GEMINI_API_KEY", "").strip()
        groq_key = os.environ.get("GROQ_API_KEY", "").strip()
        snap_ctx = self.os_slot.get()
        ui_lbls = (
            [e.name for e in snap_ctx.elements if not e.is_chrome and e.name][:16]
            if snap_ctx is not None
            else []
        )
        app_names = self.app_index.installed_names(max_items=36)
        win_title_ctx = snap_ctx.win_title if snap_ctx is not None else ""

        async def _try_groq() -> tuple[str, float, str] | None:
            if not groq_key:
                return None
            try:
                want_model = "whisper-large-v3-turbo" if prefer_groq else "whisper-large-v3"
                if self._groq_stt is None or self._groq_stt.api_key != groq_key:
                    self._groq_stt = GroqWhisperSTT(api_key=groq_key, language=self.lang, model=want_model)
                elif prefer_groq and self._groq_stt.model != want_model:
                    self._groq_stt.model = want_model
                self._groq_stt.set_context_prompt(
                    app_names,
                    active_window_title=win_title_ctx,
                    ui_labels=ui_lbls,
                )
                tx, ms = await asyncio.to_thread(self._groq_stt.transcribe, audio_16k)
                self._last_stt_conf = dict(self._groq_stt.last_confidence or {})
                return tx, ms, f"groq:{self._groq_stt.last_model_used}"
            except Exception as exc:
                print(f"[STT] Groq failed ({exc}), falling back...")
                return None

        async def _try_gemini() -> tuple[str, float, str] | None:
            if not gemini_key:
                return None
            try:
                if self._gemini_stt is None or self._gemini_stt.api_key != gemini_key:
                    self._gemini_stt = GeminiTranscribeSTT(api_key=gemini_key, language=self.lang)
                self._gemini_stt.set_context_prompt(
                    app_names,
                    active_window_title=win_title_ctx,
                    ui_labels=ui_lbls,
                )
                tx, ms = await asyncio.to_thread(self._gemini_stt.transcribe, audio_16k)
                self._last_stt_conf = dict(self._gemini_stt.last_confidence or {})
                return tx, ms, f"gemini:{self._gemini_stt.last_model_used}"
            except Exception as exc:
                print(f"[STT] Gemini Transcribe failed ({exc}), falling back...")
                return None

        if prefer_groq:
            got_g = await _try_groq()
            if got_g is not None:
                return got_g
            got_m = await _try_gemini()
            if got_m is not None:
                return got_m
        elif mode in ("gemini", "gemini-live") or (mode == "auto" and gemini_key):
            got_m = await _try_gemini()
            if got_m is not None:
                return got_m
            got_g = await _try_groq()
            if got_g is not None:
                return got_g
        elif mode == "groq" or (mode == "auto" and groq_key):
            got_g = await _try_groq()
            if got_g is not None:
                return got_g

        # Prefer local English-only faster-whisper (0 quota, ~450ms) over Google Web Speech.
        if mode in ("auto", "whisper", "groq", "gemini", "gemini-live"):
            try:
                if self._whisper_fb is None:
                    self._whisper_fb = FasterWhisperSTT(model_size="base.en")
                self._whisper_fb.set_context_prompt(
                    app_names,
                    active_window_title=win_title_ctx,
                    ui_labels=ui_lbls,
                )
                tx, ms = await asyncio.to_thread(self._whisper_fb.transcribe, audio_16k)
                self._last_stt_conf = dict(self._whisper_fb.last_confidence or {})
                return tx, ms, "whisper"
            except Exception as exc:
                print(f"[STT] Local Whisper failed ({exc}), trying fallback...")

        if mode in ("auto", "google"):
            try:
                tx, ms = await asyncio.wait_for(asyncio.to_thread(self._google_stt.transcribe, audio_16k), timeout=4.0)
                return tx, ms, "google"
            except Exception as exc:
                print(f"[STT] Google Web Speech failed ({exc}), falling back to local...")

        if mode == "moonshine" or self._moon_preview is not None:
            try:
                if self._preview_worker is not None:
                    tx, ms = await self._preview_worker.transcribe_offline(audio_16k)
                    return tx, ms, "moonshine"
                m = self._moon_preview or MoonshineStreamingSTT(arch="small")
                if self._moon_preview is None:
                    await asyncio.to_thread(m.load)
                    self._moon_preview = m
                    self._preview_worker = AsyncMoonshinePreview(m)
                tx, ms = await self._preview_worker.transcribe_offline(audio_16k)
                return tx, ms, "moonshine"
            except Exception:
                pass

        if self._whisper_fb is None:
            self._whisper_fb = FasterWhisperSTT(model_size="base.en")
        tx, ms = await asyncio.to_thread(self._whisper_fb.transcribe, audio_16k)
        return tx, ms, "whisper"

    async def _finish_live_stt_hedged(
        self,
        tid: int,
        full_audio: np.ndarray,
        moon_draft: str = "",
        moon_ms: float = 0.0,
    ) -> tuple[str, float, str]:
        """Finish GeminiLiveSTT with parallel tail-hedging into Groq Whisper Turbo after _LIVE_HEDGE_DELAY_S.

        Healthy turns (~90%, 175-650 ms) finish before the hedge delay and spend 0 Groq STT calls.
        Stalled turns launch Groq Whisper Turbo in parallel at 0.65 s while keeping Live alive,
        cutting tail wait from ~2.1-2.8 s down to ~0.95 s without dumping en-IN onto local Moonshine.
        """
        t_start_ns = time.perf_counter_ns()
        live_timeout = _LIVE_HEDGE_TIMEOUT_S if os.environ.get("GROQ_API_KEY", "").strip() else 2.5

        async def _close_live_quietly() -> None:
            if self._live_stt is not None and hasattr(self._live_stt, "_close_session_only"):
                try:
                    await self._live_stt._close_session_only()
                except Exception:
                    pass

        async def _fallback_cloud_or_moon() -> tuple[str, float, str]:
            try:
                return await asyncio.wait_for(self._finalize_stt(full_audio, prefer_groq=True), timeout=5.0)
            except Exception as exc_r:
                if moon_draft:
                    self._last_stt_conf = {}
                    print(f"[STT] All cloud STT failed ({type(exc_r).__name__}), using Moonshine ({moon_ms:.0f}ms): {moon_draft!r}")
                    return moon_draft, moon_ms, "moonshine:offline_fallback"
                return "", 0.0, "stt_failed"

        if not tid or self._live_stt is None:
            return await _fallback_cloud_or_moon()

        live_task = asyncio.create_task(self._live_stt.finish_utterance(tid, timeout_s=live_timeout))
        hedge_delay = min(_LIVE_HEDGE_DELAY_S, live_timeout)
        done, _ = await asyncio.wait({live_task}, timeout=hedge_delay)
        if live_task in done:
            try:
                tx, stt_ms = live_task.result()
                self._last_stt_conf = {}
                return tx, stt_ms, f"gemini-live:{self._live_stt.last_model_used}"
            except asyncio.TimeoutError:
                print(f"[STT] GeminiLiveSTT timed out (>{live_timeout:.2f}s), recovering via fast cloud STT...")
            except Exception as exc:
                print(f"[STT] GeminiLiveSTT error ({type(exc).__name__}: {exc}), recovering via fast cloud STT...")
            return await _fallback_cloud_or_moon()

        # Tail hedge: Gemini Live crossed _LIVE_HEDGE_DELAY_S -> race Groq Whisper Turbo in parallel!
        hedge_task = asyncio.create_task(self._finalize_stt(full_audio, prefer_groq=True))
        try:
            done2, pending2 = await asyncio.wait(
                {live_task, hedge_task},
                timeout=5.0,
                return_when=asyncio.FIRST_COMPLETED,
            )
            if live_task in done2:
                try:
                    tx, stt_ms = live_task.result()
                    if not hedge_task.done():
                        hedge_task.cancel()
                    self._last_stt_conf = {}
                    return tx, stt_ms, f"gemini-live:{self._live_stt.last_model_used}"
                except Exception:
                    pass
                # Live failed; await already-running hedge_task.
                try:
                    tx_h, _ms_h, eng_h = await asyncio.wait_for(hedge_task, timeout=4.5)
                    tot_ms = round((time.perf_counter_ns() - t_start_ns) / 1_000_000.0, 2)
                    return tx_h, tot_ms, eng_h
                except Exception:
                    pass
            elif hedge_task in done2:
                try:
                    tx_h, _ms_h, eng_h = hedge_task.result()
                    if not live_task.done():
                        live_task.cancel()
                        asyncio.create_task(_close_live_quietly())
                    tot_ms = round((time.perf_counter_ns() - t_start_ns) / 1_000_000.0, 2)
                    print(f"[STT/HEDGE] {eng_h} beat stalled Live WS in {tot_ms:.0f}ms")
                    return tx_h, tot_ms, eng_h
                except Exception:
                    pass
                # Hedge failed; await still-running live_task.
                try:
                    tx, stt_ms = await asyncio.wait_for(live_task, timeout=max(0.2, live_timeout))
                    self._last_stt_conf = {}
                    return tx, stt_ms, f"gemini-live:{self._live_stt.last_model_used}"
                except Exception:
                    pass
            else:
                for p in pending2:
                    p.cancel()
                asyncio.create_task(_close_live_quietly())
        finally:
            for t in (live_task, hedge_task):
                if not t.done():
                    t.cancel()

        if moon_draft:
            self._last_stt_conf = {}
            print(f"[STT] All cloud STT failed/timed out, using Moonshine ({moon_ms:.0f}ms): {moon_draft!r}")
            return moon_draft, moon_ms, "moonshine:offline_fallback"
        return "", 0.0, "stt_failed"

    async def _execute_local_direct_dispatch(
        self,
        decision: DirectDispatchDecision,
        transcript: str,
        cmd_idx: int,
        *,
        stt_ms: float,
        stt_engine: str,
        t_last_speech_ns: int,
        t_vad_end_ns: int,
        speech_dur_ms: float,
        vad_endpoint_ms: float,
        utt_mean_sb_rms: float,
        stt_confidence: dict[str, float],
        gate_ms: float,
    ) -> bool:
        """Execute a calibrated local OS intent in ~1-20 ms with $0 cloud LLM cost."""
        t_e0 = time.perf_counter_ns()
        outcome = "ok"
        summary = ""
        err = ""
        snap_now = self.os_slot.get()
        win_title = snap_now.win_title if snap_now is not None else ""
        is_dry = bool(getattr(self.args, "dry_run", False))
        if decision.action_kind == "quit":
            outcome = "quit"
            summary = "Goodbye"
            if hasattr(self.planner, "clear_task_state"):
                self.planner.clear_task_state()
            self.hud.show_response("Closing Seabed.", kind="QUIT", duration_s=2.0)
            self.speaker.speak("Goodbye.")
            self.request_shutdown()
            self.hud.close()
        elif decision.action_kind == "stop":
            outcome = "stopped"
            summary = "Stopped"
            if hasattr(self.planner, "clear_task_state"):
                self.planner.clear_task_state()
            self.hud.show_response("Stopped", kind="STOP", duration_s=2.5)
        elif decision.action_kind == "app":
            raw_t = decision.target
            if is_dry:
                summary = f"[DRY-RUN] Open {raw_t}"[:36]
            else:
                from pathlib import Path as _Path
                import src.os_state as _os_state

                focused = False
                low_t = raw_t.lower()
                list_fn = getattr(_os_state, "list_open_windows_with_exe", None)
                focus_fn = getattr(_os_state, "focus_window_by_title", None)
                if list_fn is not None and focus_fn is not None:
                    try:
                        open_wins = await asyncio.to_thread(list_fn, self.hud.get_own_pids(), 16)
                        has_existing = any(
                            (exe and _Path(exe).stem.lower() == low_t)
                            or wt.lower() == low_t
                            or wt.lower().endswith(f" - {low_t}")
                            or low_t in wt.lower()
                            for _hw, wt, exe in open_wins
                        )
                    except Exception:
                        has_existing = False
                    if has_existing:
                        f_ok, matched, _f_err = await asyncio.to_thread(focus_fn, raw_t, self.hud.get_own_pids())
                        if f_ok:
                            focused = True
                            summary = f"Focused {matched or raw_t}"[:36]
                if not focused:
                    l_ok, disp_name, l_err = await asyncio.to_thread(self.app_index.launch, raw_t)
                    if not l_ok:
                        err = l_err
                        return False  # Fall through cleanly to GeneralPlanner on launch error
                    summary = f"Opened {disp_name or raw_t}"[:36]
            if hasattr(self.planner, "_record_turn_memory"):
                self.planner._record_turn_memory(transcript, summary, win_title)
            self.hud.show_response(summary, kind="ACT", duration_s=2.5)
            self.hud.set_state("LISTENING", self._ready_badge())
        else:
            return False

        sc = stt_confidence or {}
        stt_nsp = float(sc.get("no_speech_prob", 0.0) or 0.0)
        stt_alp = float(sc.get("avg_logprob", 0.0) or 0.0)
        if self._vad is not None:
            self._vad.mark_action_done()
            if outcome in ("ok", "stopped") and utt_mean_sb_rms > 0.0 and (stt_alp == 0.0 or stt_alp >= -0.75):
                self._vad.record_accepted_utterance(utt_mean_sb_rms)

        t_e1 = time.perf_counter_ns()
        exec_ms = round(max(0, t_e1 - t_e0) / 1_000_000.0, 3)
        e2e_post_ms = round(max(0, t_e1 - t_vad_end_ns) / 1_000_000.0, 2)
        e2e_spch_ms = round(max(0, t_e1 - t_last_speech_ns) / 1_000_000.0, 2)
        self.logger.record(
            PhaseTrace(
                cmd_id=cmd_idx,
                source="voice",
                transcript=transcript,
                stt_engine=stt_engine,
                planner_mode="local_direct_dispatch",
                stt_ms=round(stt_ms, 2),
                vad_endpoint_ms=round(vad_endpoint_ms, 2),
                speech_dur_ms=round(speech_dur_ms, 2),
                obs_wait_ms=0.0,
                prompt_build_ms=0.0,
                llm_ttft_ms=0.0,
                llm_first_cmd_ms=0.0,
                llm_total_ms=0.0,
                llm_after_stt_ms=0.0,
                exec_ms=exec_ms,
                e2e_post_vad_ms=e2e_post_ms,
                e2e_from_speech_end_ms=e2e_spch_ms,
                actions_executed=1,
                provider="local",
                model="kinglet_direct",
                outcome=outcome,
                summary=summary,
                error=err,
                cost_usd=0.0,
                win_title=win_title,
                steps_executed=1,
                stt_no_speech_prob=stt_nsp,
                stt_avg_logprob=stt_alp,
                eot_choice="complete",
                eot_conf=round(float(decision.head_prob), 4),
                eot_ms=round(gate_ms + decision.latency_ms, 2),
            )
        )
        print(
            f"[LOCAL-DIRECT] {decision.head_class} ({decision.head_prob:.3f}, "
            f"gate={decision.gate_choice}:{decision.gate_prob:.3f}, "
            f"exec={exec_ms:.1f}ms, e2e={e2e_spch_ms:.0f}ms, $0 LLM) -> {summary!r}"
        )
        return True

    async def _dispatch_command(
        self,
        cmd: str,
        idx: int,
        source: str = "voice",
        stt_ms: float = 0.0,
        stt_engine: str = "",
        t_last_speech_ns: int | None = None,
        t_vad_end_ns: int | None = None,
        speech_dur_ms: float = 0.0,
        vad_endpoint_ms: float = 0.0,
        spec_plan: SpeculativePlan | None = None,
        utt_mean_sb_rms: float = 0.0,
        stt_confidence: dict[str, float] | None = None,
        turn_meta: dict[str, Any] | None = None,
    ) -> None:
        self.hud.set_transcript(cmd, "THINKING")
        self.hud.set_badge(f"Planning #{idx}...")
        snap_now = self.os_slot.get()
        win_fallback = snap_now.win_title if snap_now is not None else ""
        sc = stt_confidence or {}
        tm = turn_meta or {}
        stt_nsp = float(sc.get("no_speech_prob", 0.0) or 0.0)
        stt_alp = float(sc.get("avg_logprob", 0.0) or 0.0)
        turn_fields = {
            "eot_choice": str(tm.get("eot_choice", "") or ""),
            "eot_conf": float(tm.get("eot_conf", 0.0) or 0.0),
            "eot_ms": float(tm.get("eot_ms", 0.0) or 0.0),
            "bargein_intent": str(tm.get("bargein_intent", "") or ""),
            "bargein_conf": float(tm.get("bargein_conf", 0.0) or 0.0),
            "bargein_ms": float(tm.get("bargein_ms", 0.0) or 0.0),
        }
        try:
            res = await self.planner.commit_or_replan(
                spec_plan,
                cmd,
                idx,
                stt_ms=stt_ms,
                t_speech_end_ns=t_last_speech_ns,
                t_vad_end_ns=t_vad_end_ns,
                gate_hint=str(tm.get("gate_hint", "") or ""),
            )
        except asyncio.CancelledError:
            c_prov = getattr(self.planner, "last_attempt_provider", "") or self.provider_cfg.provider
            c_mod = getattr(self.planner, "last_attempt_model", "") or self.provider_cfg.resolved_model()
            trace = self.logger.record(
                build_phase_trace(
                    None,
                    cmd_id=idx,
                    source=source,
                    transcript=cmd,
                    stt_engine=stt_engine,
                    planner_mode="cancelled",
                    provider=c_prov,
                    model=c_mod,
                    speech_dur_ms=speech_dur_ms,
                    vad_endpoint_ms=vad_endpoint_ms,
                    stt_ms=stt_ms,
                    win_title=win_fallback,
                    summary="Cancelled by barge-in",
                    outcome="cancelled",
                    **turn_fields,
                )
            )
            print(self.logger.format_terminal(trace), flush=True)
            return
        if res.mode == "cancelled":
            trace = self.logger.record(
                build_phase_trace(
                    res,
                    cmd_id=idx,
                    source=source,
                    transcript=cmd,
                    speculative_transcript=res.speculative_transcript,
                    stt_engine=stt_engine,
                    planner_mode="cancelled",
                    provider=res.provider or self.provider_cfg.provider,
                    model=res.model or self.provider_cfg.resolved_model(),
                    speech_dur_ms=speech_dur_ms,
                    vad_endpoint_ms=vad_endpoint_ms,
                    stt_ms=stt_ms,
                    win_title=win_fallback,
                    summary=res.summary or "Cancelled by barge-in",
                    outcome="cancelled",
                    **turn_fields,
                )
            )
            print(self.logger.format_terminal(trace), flush=True)
            return
        if self._vad is not None and (res.actions_executed > 0 or res.mode in ("stop", "quit", "ask")):
            self._vad.mark_action_done()
            # Only calibrate speaker EMA from executed ok/stopped commands with confident STT
            # (prevents quiet mishears like "Note bag." -> ASK from pulling thresholds down in noisy rooms).
            if (
                res.outcome in ("ok", "stopped")
                and res.mode != "ignored"
                and utt_mean_sb_rms > 0.0
                and (stt_alp == 0.0 or stt_alp >= -0.75)
            ):
                self._vad.record_accepted_utterance(utt_mean_sb_rms)

        done_ns = res.first_action_done_ns or time.perf_counter_ns()
        e2e_post_vad = max(0.0, (done_ns - t_vad_end_ns) / 1_000_000.0) if t_vad_end_ns else res.total_ms
        e2e_speech = max(0.0, (done_ns - t_last_speech_ns) / 1_000_000.0) if t_last_speech_ns else e2e_post_vad
        trace = self.logger.record(
            build_phase_trace(
                res,
                cmd_id=idx,
                source=source,
                transcript=cmd,
                speculative_transcript=res.speculative_transcript,
                stt_engine=stt_engine,
                planner_mode=res.mode,
                provider=res.provider or self.provider_cfg.provider,
                model=res.model or self.provider_cfg.resolved_model(),
                speech_dur_ms=speech_dur_ms,
                vad_endpoint_ms=vad_endpoint_ms,
                stt_ms=stt_ms,
                obs_wait_ms=res.obs_wait_ms,
                prompt_build_ms=res.prompt_build_ms,
                llm_ttft_ms=res.ttft_ms,
                llm_first_cmd_ms=res.first_cmd_ms,
                llm_total_ms=res.llm_total_ms,
                llm_after_stt_ms=res.llm_after_stt_ms,
                speculative_saved_ms=res.speculative_saved_ms,
                exec_ms=res.exec_ms,
                vision_fallback_ms=res.vision_fallback_ms,
                e2e_post_vad_ms=e2e_post_vad,
                e2e_from_speech_end_ms=e2e_speech,
                provider_queue_ms=res.provider_queue_ms,
                provider_prompt_ms=res.provider_prompt_ms,
                provider_completion_ms=res.provider_completion_ms,
                prompt_tokens=res.prompt_tokens,
                completion_tokens=res.completion_tokens,
                cached_tokens=res.cached_tokens,
                cost_usd=res.cost_usd,
                win_title=win_fallback,
                settle_total_ms=float(getattr(res, "settle_total_ms", 0.0) or 0.0),
                stt_no_speech_prob=stt_nsp,
                stt_avg_logprob=stt_alp,
                actions_executed=res.actions_executed,
                summary=res.summary,
                outcome=res.outcome,
                error=res.error,
                raw_output=res.raw_output,
                **turn_fields,
            )
        )
        print(self.logger.format_terminal(trace), flush=True)
        ask_q = str(getattr(res, "ask_question", "") or "")
        spoken = str(getattr(res, "spoken_text", "") or "")
        if res.mode == "stop":
            if hasattr(self.planner, "clear_task_state"):
                self.planner.clear_task_state()
            self.speaker.stop()
            self.hud.show_response(res.summary or "Stopped", kind="STOP", duration_s=4.0)
            self.hud.set_state("LISTENING", self._ready_badge())
            self.hud.set_transcript("Listening — say a command...", "LISTENING")
        elif res.mode == "quit":
            if hasattr(self.planner, "clear_task_state"):
                self.planner.clear_task_state()
            self.hud.show_response("Goodbye", kind="STOP", duration_s=2.5)
            self.speaker.speak("Goodbye")
            self.request_shutdown()
            self.hud.close()
        elif res.mode == "ask":
            q_txt = ask_q or res.summary or "Need your input."
            self.hud.show_response(q_txt, kind="ASK", duration_s=12.0)
            self.hud.set_state("LISTENING", "ASK • Awaiting reply")
            self.hud.set_transcript(q_txt[:34], "LISTENING")
            self.speaker.speak(q_txt)
        elif res.mode == "ignored" or trace.outcome == "ignored":
            self.hud.set_state("LISTENING", self._ready_badge())
            self.hud.set_transcript("Listening — say a command...", "LISTENING")
        elif trace.outcome == "ok":
            badge, color = self.logger.format_hud_badge(trace)
            self.hud.set_state("LISTENING", badge)
            self.hud.show_toast(trace.summary, latency_ms=trace.e2e_from_speech_end_ms, tier=res.mode.upper(), color=color)
            if spoken:
                self.hud.show_response(spoken, kind="SAY", duration_s=9.0)
                self.speaker.speak(spoken)
        else:
            err_txt = trace.error or trace.outcome
            self.hud.set_state("ERROR", err_txt[:55])
            self.hud.show_toast(err_txt[:40], tier="ERR", color="#F97316")

    async def _async_main(self) -> None:
        self._loop = asyncio.get_running_loop()
        stop_ev = asyncio.Event()
        spec_plan: SpeculativePlan | None = None
        spec_draft = ""
        live_gate_text = ""
        live_gate_at = 0.0
        live_gate_res: Any = None
        self.hud.set_state("THINKING", "Warming connection, UIA tree & apps...")
        try:
            wu = await self.agent.start()
            print(
                f"[SEABED] Connection pool warm in {wu:.0f}ms | provider={self.provider_cfg.provider} "
                f"({self.provider_cfg.resolved_model()}) | log={self.logger.log_path}"
            )
        except Exception as exc:
            print(f"[SEABED] Warmup warning: {exc}")

        if hasattr(self.os_slot, "start_events"):
            ev_ok = self.os_slot.start_events(self.hud.get_own_pids())
            if ev_ok:
                print("[OBS] Win32 SetWinEventHook bus active")
        bg_obs = BackgroundScreenObserver(self.agent, monitor_index=self.args.monitor, fps=self.args.fps)
        bg_obs.start()
        obs_task = asyncio.create_task(self._background_observer(stop_ev))
        prev_task = asyncio.create_task(self._init_optional_preview_stt())

        import sounddevice as sd

        audio_q: asyncio.Queue[np.ndarray] = asyncio.Queue(maxsize=128)
        dev, dev_info, cap_sr, cap_ch, cap_block = select_input_device(self.args.mic_device)
        resampler = StreamingResampler(cap_sr, SAMPLE_RATE)
        loop = self._loop

        def _mic_cb(indata: np.ndarray, frames: int, time_info: Any, status: Any) -> None:
            if self._muted:
                return
            mono = indata[:, 0] if indata.ndim == 2 and indata.shape[1] == 1 else indata.mean(axis=1)
            for frame_16k in resampler.push(mono):
                try:
                    loop.call_soon_threadsafe(audio_q.put_nowait, frame_16k)
                except asyncio.QueueFull:
                    pass

        apis = sd.query_hostapis()
        api_name = apis[int(dev_info.get("hostapi", 0))]["name"]
        matched_out = dev_info.get("_matched_output")
        pair_note = f" [paired w/ {matched_out}]" if matched_out else ""
        print(f"[SEABED] Mic: {dev_info['name']} [{api_name}]{pair_note} ({cap_sr}Hz -> 16kHz FIR) | STT={self._active_stt_label()}")
        if "headset" in str(dev_info.get("name") or "").lower() and cap_sr <= 16000:
            print("[SEABED] Note: Bluetooth HFP headset mic is narrowband (~3.4kHz cutoff). Pass --mic-device <idx> to use your wideband laptop mic array for crisper consonants.")
        try:
            with sd.InputStream(device=dev, samplerate=cap_sr, channels=cap_ch, dtype="float32", blocksize=cap_block, callback=_mic_cb):
                if self.args.gemini_live and get_gemini_api_key():
                    runner = GeminiLiveRunner(
                        hud=self.hud,
                        executor=self.executor,
                        capture=self.capture,
                        app_index=self.app_index,
                        duplex=self.args.duplex,
                        speak=self.args.speak,
                        dry_run=self.args.dry_run,
                        logger=self.logger,
                    )
                    self._live_runner = runner
                    await runner.run(audio_q)
                    return

                silence_chunks = max(6, int(round(self.args.silence_ms / 32.0)))
                bargein_chunks = max(6, int(round(self.args.bargein_ms / 32.0)))
                use_silero = not bool(getattr(self.args, "no_silero", False))
                vad = EnergyVADGate(
                    threshold=self.args.vad_threshold,
                    silence_chunks=silence_chunks,
                    bargein_chunks=bargein_chunks,
                    echo_guard_ms=self.args.echo_guard_ms,
                    use_silero=use_silero,
                    silero_auto_download=use_silero,
                )
                self._vad = vad

                cal_chunks: list[np.ndarray] = []
                for ci in range(16):
                    if self._stop_requested:
                        return
                    try:
                        # Allow up to 2.5s for Bluetooth HFP SCO wake-up on the first chunk.
                        cal_chunks.append(await asyncio.wait_for(audio_q.get(), timeout=2.5 if ci == 0 else 0.5))
                    except asyncio.TimeoutError:
                        break
                eff_th = vad.calibrate(cal_chunks)
                self.hud.set_state("LISTENING", self._ready_badge())
                self.hud.set_transcript("Listening — say a command...", "LISTENING")
                print(
                    f"[SEABED] Ready! threshold={eff_th:.4f} silero={'on' if vad._silero is not None else 'off'} "
                    f"silence={self.args.silence_ms}ms "
                    f"bargein={self.args.bargein_ms}ms echo_guard={self.args.echo_guard_ms}ms "
                    f"speculative={bool(self.args.speculate)}"
                )

                in_utt = False
                utt_seq = 0
                utt_bargein = False
                self._live_stt_bargein = False
                live_started = False
                live_turn_id = 0
                live_begin_task: asyncio.Task[int] | None = None
                live_pending_chunks: list[np.ndarray] = []
                last_partial = ""
                spec_eot_task: asyncio.Task[tuple[str, float, float, dict[str, Any]]] | None = None
                spec_eot_text = ""
                smart_turn_task: asyncio.Task[Any] | None = None
                smart_turn_fired = False
                smart_turn_res: Any = None
                hold_buf = ""
                hold_deadline = 0.0
                hold_meta: dict[str, Any] = {}
                pre_roll: list[np.ndarray] = list(cal_chunks[-16:])
                utt_chunks: list[np.ndarray] = []

                def _cancel_smart_turn() -> None:
                    nonlocal smart_turn_task, smart_turn_fired, smart_turn_res
                    if smart_turn_task is not None and not smart_turn_task.done():
                        smart_turn_task.cancel()
                    smart_turn_task = None
                    smart_turn_fired = False
                    smart_turn_res = None

                def _cancel_spec_eot() -> None:
                    nonlocal spec_eot_task, spec_eot_text
                    if spec_eot_task is not None and not spec_eot_task.done():
                        spec_eot_task.cancel()
                    spec_eot_task = None
                    spec_eot_text = ""

                def _launch_command(
                    tx_cmd: str,
                    *,
                    stt_ms_v: float,
                    engine_v: str,
                    t_last_ns: int,
                    t_end_ns: int,
                    s_dur_ms: float,
                    v_end_ms: float,
                    spec_v: SpeculativePlan | None,
                    sb_rms: float,
                    s_conf: dict[str, float],
                    t_meta: dict[str, Any] | None = None,
                ) -> None:
                    idx = self._cmd_idx
                    self._cmd_idx += 1
                    self._active_task = asyncio.create_task(
                        self._dispatch_command(
                            tx_cmd,
                            idx,
                            source="voice",
                            stt_ms=stt_ms_v,
                            stt_engine=engine_v,
                            t_last_speech_ns=t_last_ns,
                            t_vad_end_ns=t_end_ns,
                            speech_dur_ms=s_dur_ms,
                            vad_endpoint_ms=v_end_ms,
                            spec_plan=spec_v,
                            utt_mean_sb_rms=sb_rms,
                            stt_confidence=s_conf,
                            turn_meta=t_meta,
                        )
                    )

                async def _maybe_start_live_turn() -> None:
                    nonlocal live_started, live_turn_id, live_begin_task
                    if live_started or not self._use_gemini_live_stt():
                        return
                    # Defer activity_start until speech is sustained (>=5 voiced frames ~= 160ms),
                    # keeping brief pops/clicks off the WebSocket so they can never wedge turn state.
                    if vad.current_voiced_chunks < 5:
                        return
                    gemini_key = os.environ.get("GEMINI_API_KEY", "").strip()
                    if self._live_stt is None or self._live_stt.api_key != gemini_key:
                        self._live_stt = GeminiLiveSTT(api_key=gemini_key, on_interim=self._on_live_interim)
                    snap_ctx = self.os_slot.get()
                    ui_lbls = (
                        [e.name for e in snap_ctx.elements if not e.is_chrome and e.name][:20]
                        if snap_ctx is not None
                        else []
                    )
                    self._live_stt.set_context_prompt(
                        self.app_index.installed_names(max_items=60),
                        active_window_title=snap_ctx.win_title if snap_ctx is not None else "",
                        ui_labels=ui_lbls,
                    )
                    live_started = True
                    live_turn_id = 0
                    live_pending_chunks.clear()
                    live_begin_task = asyncio.create_task(
                        self._live_stt.begin_utterance(list(utt_chunks))
                    )

                async def _flush_live_pending() -> None:
                    nonlocal live_turn_id, live_begin_task
                    if live_begin_task is not None and live_begin_task.done():
                        try:
                            live_turn_id = live_begin_task.result()
                        except Exception as exc:
                            print(f"[STT] GeminiLiveSTT start failed ({exc}), will use REST fallback")
                            live_turn_id = 0
                        live_begin_task = None
                    if live_turn_id and self._live_stt is not None and live_pending_chunks:
                        batch = list(live_pending_chunks)
                        live_pending_chunks.clear()
                        try:
                            await self._live_stt.push_chunk(np.concatenate(batch), live_turn_id)
                        except Exception:
                            live_turn_id = 0

                async def _abort_live_turn() -> None:
                    nonlocal live_started, live_turn_id, live_begin_task
                    tid = live_turn_id
                    if live_begin_task is not None:
                        try:
                            tid = await live_begin_task
                        except Exception:
                            tid = 0
                        live_begin_task = None
                    live_started = False
                    live_turn_id = 0
                    live_pending_chunks.clear()
                    if tid and self._live_stt is not None:
                        try:
                            await self._live_stt.cancel_utterance(tid)
                        except Exception:
                            pass

                while not self._stop_requested:
                    try:
                        chunk = await asyncio.wait_for(audio_q.get(), timeout=0.2)
                    except asyncio.TimeoutError:
                        if hold_buf and not in_utt and hold_deadline > 0.0 and time.monotonic() >= hold_deadline:
                            cmd_tx = hold_buf
                            hm = dict(hold_meta)
                            hold_buf = ""
                            hold_deadline = 0.0
                            hold_meta.clear()
                            print(f"[TURN/FLUSH] grace expired -> {cmd_tx!r}")
                            _launch_command(
                                cmd_tx,
                                stt_ms_v=float(hm.get("stt_ms", 0.0)),
                                engine_v=str(hm.get("engine", "")),
                                t_last_ns=int(hm.get("t_last_speech_ns", time.perf_counter_ns())),
                                t_end_ns=int(hm.get("t_vad_end_ns", time.perf_counter_ns())),
                                s_dur_ms=float(hm.get("speech_dur_ms", 0.0)),
                                v_end_ms=float(hm.get("vad_endpoint_ms", 0.0)),
                                spec_v=None,
                                sb_rms=float(hm.get("mean_sb_rms", 0.0)),
                                s_conf=dict(hm.get("stt_conf") or {}),
                                t_meta=dict(hm.get("turn_meta") or {}),
                            )
                        continue
                    if self._muted:
                        continue

                    self.hud.set_waveform(_compute_waveform_bars(chunk))
                    busy = self._active_task is not None and not self._active_task.done()
                    _, _rms, edge = vad.process_chunk(
                        chunk,
                        busy=busy,
                        self_speaking=self._tts_speaking,
                    )

                    if not in_utt:
                        pre_roll.append(chunk)
                        if len(pre_roll) > 16:  # 512ms pre-roll protects opening syllable
                            pre_roll.pop(0)

                    if edge == "start":
                        _cancel_spec_eot()
                        _cancel_smart_turn()
                        if spec_plan is not None:
                            self.planner.cancel_speculative(spec_plan)
                            spec_plan = None
                            spec_draft = ""
                        # Do NOT cancel _active_task on transient onset; wait for sustained edge == "bargein"!
                        # Speculatively refresh OSStateSlot WHILE the user is still speaking (0.0ms on voice clock!)
                        asyncio.create_task(self.os_slot.refresh(self.hud.get_own_pids()))
                        in_utt = True
                        utt_bargein = False
                        self._live_stt_bargein = False
                        if hold_buf:
                            hold_deadline = 0.0  # pause grace timer while user continues speaking
                        live_started = False
                        live_turn_id = 0
                        live_pending_chunks.clear()
                        last_partial = ""
                        self._last_live_interim = ""
                        live_gate_text = ""
                        live_gate_at = 0.0
                        live_gate_res = None
                        vad.dynamic_silence_chunks = None
                        utt_chunks = list(pre_roll)
                        if self._use_gemini_live_stt():
                            await _maybe_start_live_turn()
                        if self._preview_worker is not None:
                            utt_seq = self._preview_worker.start(pre_roll)
                        pre_roll.clear()
                        if not busy:
                            self.hud.set_transcript("Hearing you...", "HEARING")

                    if edge == "bargein" and (busy or self._tts_speaking):
                        utt_bargein = True
                        self._live_stt_bargein = True
                        self.speaker.stop()
                        if busy and self._active_task is not None:
                            # Pause-on-speech, resolve-on-intent: freeze new OS side effects immediately
                            # without destroying context until STT + TurnClassifier finish.
                            if hasattr(self.planner, "pause_for_speech"):
                                self.planner.pause_for_speech()
                            if not self._turn_clf.can_call():
                                if hasattr(self.planner, "save_interrupted_task"):
                                    self.planner.save_interrupted_task()
                                c_ms = self.agent.trigger_bargein(reason="voice_barge_in")
                                self._active_task.cancel()
                                if hasattr(self.planner, "resume_from_speech"):
                                    self.planner.resume_from_speech()
                                self.hud.set_state("ABORTED", f"BARGE-IN • {c_ms:.2f}ms")
                                print(f"[BARGE-IN] Cancelled previous command in {c_ms:.3f}ms")
                        self.hud.set_transcript("Hearing you...", "HEARING")

                    if in_utt:
                        utt_chunks.append(chunk)
                        if self._use_gemini_live_stt():
                            if not live_started:
                                await _maybe_start_live_turn()
                            else:
                                live_pending_chunks.append(chunk)
                                await _flush_live_pending()
                        if self._preview_worker is not None:
                            self._preview_worker.push(chunk, utt_seq)
                            tx = self._preview_worker.latest_text(utt_seq)
                            if tx and tx != last_partial:
                                last_partial = tx
                                if (not self._use_gemini_live_stt()) and (not busy or utt_bargein):
                                    self.hud.set_transcript(tx, "HEARING")
                                # Cancel outdated mid-speech speculation if user resumed speaking
                                if spec_plan is not None and vad.trailing_silence_ms() == 0.0 and tx != spec_draft:
                                    self.planner.cancel_speculative(spec_plan)
                                    spec_plan = None
                                    spec_draft = ""

                        # Streaming mid-utterance Kinglet @not_yet polling (~2-3ms CPU, throttled >=90ms):
                        # 1) Adapts tail silence (256ms on safe complete commands vs 640ms mid-clause).
                        # 2) Confidence-gates opt-in --speculate so half-finished speech never wastes RPM.
                        # Prefer fresher cloud interim when present, else zero-RTT local Moonshine draft.
                        draft_src = (self._last_live_interim or last_partial) if self._use_gemini_live_stt() else last_partial
                        draft_clean = (
                            draft_src.strip()
                            if (
                                draft_src
                                and "**" not in draft_src
                                and "\n" not in draft_src
                                and not draft_src.lstrip().startswith("*")
                            )
                            else ""
                        )
                        if (
                            not busy
                            and draft_clean
                            and self._turn_gate_mode in ("auto", "kinglet")
                            and self._kinglet_gate.available
                            and not self._should_bypass_eot_for_pending_question(draft_clean)
                        ):
                            now_g = time.monotonic()
                            if draft_clean != live_gate_text and (now_g - live_gate_at) >= 0.09:
                                live_gate_text = draft_clean
                                live_gate_at = now_g
                                live_gate_res = self._score_kinglet_gate(draft_clean)
                                st_p = float(smart_turn_res.probability) if smart_turn_res is not None else None
                                vad.dynamic_silence_chunks = compute_fused_silence_chunks(
                                    silence_chunks, live_gate_res, st_p
                                )

                        # Acoustic prosody Smart Turn v3.2 ONNX (~26 ms CPU, fires once per silence pause).
                        # Fused symmetrically via compute_fused_silence_chunks().
                        if (
                            not busy
                            and self._turn_gate_mode != "off"
                            and self._smart_turn.available
                            and not bool(getattr(self.args, "no_smart_turn", False))
                        ):
                            sil_ms_now = vad.trailing_silence_ms()
                            if sil_ms_now == 0.0:
                                _cancel_smart_turn()
                            elif sil_ms_now >= 160.0 and not smart_turn_fired and len(utt_chunks) >= 8:
                                smart_turn_fired = True
                                aud_snap = np.concatenate(utt_chunks)
                                smart_turn_task = asyncio.create_task(asyncio.to_thread(self._smart_turn.score, aud_snap))
                            if smart_turn_task is not None and smart_turn_task.done():
                                try:
                                    smart_turn_res = smart_turn_task.result()
                                except Exception:
                                    smart_turn_res = None
                                smart_turn_task = None
                                if smart_turn_res is not None:
                                    vad.dynamic_silence_chunks = compute_fused_silence_chunks(
                                        silence_chunks, live_gate_res, float(smart_turn_res.probability)
                                    )

                        # Speculative tail-silence cloud EOT overlap: fires Drex/Gemini during the
                        # trailing silence window so RTT overlaps with silence + final STT.
                        if (
                            not busy
                            and draft_clean
                            and self._turn_gate_mode in ("auto", "drex", "gemini")
                            and self._turn_clf.can_call()
                            and self.stt_mode != "moonshine"
                            and not self._should_bypass_eot_for_pending_question(draft_clean)
                        ):
                            cand_draft = f"{hold_buf} {draft_clean}".strip() if hold_buf else draft_clean
                            k_fast = bool(live_gate_res is not None and live_gate_res.is_fast_complete(prob_thresh=0.80, ny_thresh=0.18))
                            if vad.trailing_silence_ms() == 0.0:
                                _cancel_spec_eot()
                            elif vad.trailing_silence_ms() >= 160.0 and not k_fast:
                                if spec_eot_task is None or normalize_gate_query(spec_eot_text) != normalize_gate_query(cand_draft):
                                    _cancel_spec_eot()
                                    spec_eot_text = cand_draft
                                    spec_eot_task = asyncio.create_task(self._turn_clf.classify_eot_detailed(cand_draft))

                        # Opt-in mid-speech speculation (confidence-gated by Kinglet when available)
                        if self.args.speculate and spec_plan is None and vad.trailing_silence_ms() >= 160.0:
                            if draft_clean and len(draft_clean.split()) >= 2:
                                gate_ok = (
                                    True
                                    if (self._turn_gate_mode == "off" or not self._kinglet_gate.available)
                                    else bool(live_gate_res is not None and live_gate_res.is_fast_complete(prob_thresh=0.70, ny_thresh=0.18))
                                )
                                if gate_ok:
                                    spec_draft = draft_clean
                                    spec_plan = self.planner.start_speculative(spec_draft)

                    if edge == "end" and in_utt:
                        in_utt = False
                        _cancel_smart_turn()
                        self._last_live_interim = ""
                        live_gate_text = ""
                        live_gate_at = 0.0
                        live_gate_res = None
                        vad.dynamic_silence_chunks = None
                        t_vad_end_ns = time.perf_counter_ns()
                        t_last_speech_ns = vad.last_speech_ns or t_vad_end_ns
                        speech_dur_ms = vad.last_utterance_dur_ms
                        vad_endpoint_ms = vad.last_utterance_endpoint_ms
                        vad_metrics = dict(vad.last_utterance_metrics)
                        full_audio = np.concatenate(utt_chunks) if utt_chunks else np.zeros(1, dtype=np.float32)
                        utt_chunks.clear()
                        was_bargein = utt_bargein
                        utt_bargein = False
                        self._live_stt_bargein = False

                        # Gate 1: reject ultra-short non-speech bursts before STT/LLM
                        if not vad.is_last_utterance_valid():
                            _cancel_spec_eot()
                            if hasattr(self.planner, "resume_from_speech"):
                                self.planner.resume_from_speech()
                            self._last_live_interim = ""
                            if self._use_gemini_live_stt():
                                await _abort_live_turn()
                            if self._preview_worker is not None:
                                self._preview_worker.stop_async(utt_seq)
                            if spec_plan is not None:
                                self.planner.cancel_speculative(spec_plan)
                                spec_plan = None
                                spec_draft = ""
                            if self.recorder is not None:
                                asyncio.create_task(
                                    asyncio.to_thread(
                                        self.recorder.save_clip,
                                        full_audio,
                                        "rejected_noise",
                                        speech_dur_ms,
                                        vad_endpoint_ms,
                                        vad_metrics,
                                    )
                                )
                            if not (self._active_task is not None and not self._active_task.done()):
                                self.hud.set_state("LISTENING", self._ready_badge())
                                self.hud.set_transcript("Listening — say a command...", "LISTENING")
                            continue

                        # Gate 2: never let unconfirmed quiet chatter interrupt an actively executing command,
                        # EXCEPT rescue crisp loud commands (e.g. "Stop it!") whose plosive gaps missed sliding bargein_chunks.
                        still_busy = self._active_task is not None and not self._active_task.done()
                        if still_busy and not was_bargein:
                            if should_rescue_loud_bargein(vad_metrics):
                                was_bargein = True
                                self.speaker.stop()
                                if hasattr(self.planner, "pause_for_speech"):
                                    self.planner.pause_for_speech()
                                if not self._turn_clf.can_call():
                                    if hasattr(self.planner, "save_interrupted_task"):
                                        self.planner.save_interrupted_task()
                                    c_ms = self.agent.trigger_bargein(reason="voice_loud_barge_in")
                                    self._active_task.cancel()
                                    if hasattr(self.planner, "resume_from_speech"):
                                        self.planner.resume_from_speech()
                                    self.hud.set_state("ABORTED", f"BARGE-IN • {c_ms:.2f}ms")
                                    print(f"[BARGE-IN/RESCUE] Interrupted active task in {c_ms:.3f}ms")
                            else:
                                if self._use_gemini_live_stt():
                                    await _abort_live_turn()
                                if self._preview_worker is not None:
                                    self._preview_worker.stop_async(utt_seq)
                                if spec_plan is not None:
                                    self.planner.cancel_speculative(spec_plan)
                                    spec_plan = None
                                    spec_draft = ""
                                if self.recorder is not None:
                                    asyncio.create_task(
                                        asyncio.to_thread(
                                            self.recorder.save_clip,
                                            full_audio,
                                            "ignored_busy_noise",
                                            speech_dur_ms,
                                            vad_endpoint_ms,
                                            vad_metrics,
                                        )
                                    )
                                continue

                        moon_draft = ""
                        moon_ms = 0.0
                        if self._preview_worker is not None:
                            if self.stt_mode == "moonshine" or self.args.speculate or self._use_gemini_live_stt():
                                moon_draft, moon_ms = await self._preview_worker.stop_and_finalize(utt_seq)
                            else:
                                self._preview_worker.stop_async(utt_seq)

                        # Speculative parallel LLM planning is opt-in (--speculate) to avoid wasting
                        # Groq RPM/TPM on local Moonshine small mishears during live mic capture.
                        if self.args.speculate and moon_draft:
                            if spec_plan is None:
                                spec_draft = moon_draft
                                spec_plan = self.planner.start_speculative(spec_draft)
                            elif not speculative_transcript_matches(spec_draft, moon_draft):
                                self.planner.cancel_speculative(spec_plan)
                                spec_draft = moon_draft
                                spec_plan = self.planner.start_speculative(spec_draft)

                        cur_spec = spec_plan
                        spec_plan = None
                        spec_draft = ""

                        if self.stt_mode == "moonshine" and moon_draft:
                            final_tx, stt_ms, engine = moon_draft, moon_ms, "moonshine"
                        elif self._use_gemini_live_stt() and self._live_stt is not None:
                            self.hud.set_state("THINKING", "Finalizing transcript...")
                            tid = live_turn_id
                            if live_begin_task is not None:
                                try:
                                    tid = await live_begin_task
                                except Exception as exc:
                                    print(f"[STT] GeminiLiveSTT connect failed ({type(exc).__name__}: {exc}), falling back...")
                                    tid = 0
                                live_begin_task = None
                            live_started = False
                            live_turn_id = 0
                            if tid and live_pending_chunks:
                                batch = list(live_pending_chunks)
                                live_pending_chunks.clear()
                                try:
                                    await self._live_stt.push_chunk(np.concatenate(batch), tid)
                                except Exception:
                                    tid = 0
                            live_pending_chunks.clear()
                            final_tx, stt_ms, engine = await self._finish_live_stt_hedged(
                                tid, full_audio, moon_draft=moon_draft, moon_ms=moon_ms
                            )
                        else:
                            self.hud.set_state("THINKING", f"Transcribing ({self._active_stt_label()})...")
                            final_tx, stt_ms, engine = await self._finalize_stt(full_audio)
                        final_tx = final_tx.strip()
                        if not final_tx:
                            _cancel_spec_eot()
                            if hasattr(self.planner, "resume_from_speech"):
                                self.planner.resume_from_speech()
                            self._last_live_interim = ""
                            self.planner.cancel_speculative(cur_spec)
                            if self.recorder is not None:
                                asyncio.create_task(
                                    asyncio.to_thread(
                                        self.recorder.save_clip,
                                        full_audio,
                                        "stt_empty",
                                        speech_dur_ms,
                                        vad_endpoint_ms,
                                        vad_metrics,
                                        "",
                                        0,
                                        engine,
                                        stt_ms,
                                        dict(self._last_stt_conf),
                                    )
                                )
                            self.hud.set_state("LISTENING", self._ready_badge())
                            self.hud.set_transcript("Listening — say a command...", "LISTENING")
                            continue

                        stt_conf = dict(self._last_stt_conf)
                        print(f"[YOU/{engine}] {final_tx!r} (dur={speech_dur_ms:.0f}ms, stt={stt_ms:.0f}ms, vad={vad_endpoint_ms:.0f}ms)")
                        if self.args.wake:
                            low = final_tx.lower()
                            w = self.args.wake.lower().strip()
                            if w not in low:
                                _cancel_spec_eot()
                                self.planner.cancel_speculative(cur_spec)
                                if self.recorder is not None:
                                    asyncio.create_task(
                                        asyncio.to_thread(
                                            self.recorder.save_clip,
                                            full_audio,
                                            "wake_ignored",
                                            speech_dur_ms,
                                            vad_endpoint_ms,
                                            vad_metrics,
                                            final_tx,
                                            0,
                                            engine,
                                            stt_ms,
                                            stt_conf,
                                        )
                                    )
                                self.hud.set_state("LISTENING", f"Ignored (say '{self.args.wake} ...')")
                                continue
                            final_tx = final_tx[low.find(w) + len(w) :].strip(" ,.:;-")
                            if not final_tx:
                                self.planner.cancel_speculative(cur_spec)
                                continue

                        # Semantic barge-in routing (hear words first instead of blind energy kill)
                        active_now = self._active_task is not None and not self._active_task.done()
                        turn_meta: dict[str, Any] = {}
                        if active_now and was_bargein and self._turn_clf.can_call():
                            _cancel_spec_eot()
                            goal_now = self.planner.active_goal() if hasattr(self.planner, "active_goal") else ""
                            intent, conf, cls_ms = await self._turn_clf.classify_bargein(goal_now, final_tx)
                            bi_meta = dict(getattr(self._turn_clf, "last_meta", {}) or {})
                            turn_meta.update({"bargein_intent": intent, "bargein_conf": conf, "bargein_ms": cls_ms})
                            bi_ev = float(bi_meta.get("eval_ms") or 0.0)
                            ev_tag = f", eval={bi_ev:.0f}ms" if bi_ev > 0 else ""
                            print(f"[TURN/BI] {intent} ({conf:.2f}, {cls_ms:.0f}ms{ev_tag}) | {final_tx!r}")
                            self.logger.record_turn_decision(
                                TurnDecisionTrace(
                                    cmd_id=0 if intent == "stop" else self._cmd_idx,
                                    kind="bargein",
                                    model=str(bi_meta.get("model") or self._turn_clf.model),
                                    input_text=final_tx,
                                    active_goal=goal_now,
                                    choice=intent,
                                    confidence=conf,
                                    latency_ms=cls_ms,
                                    http_status=int(bi_meta.get("http_status") or 0),
                                    fail_open=bool(bi_meta.get("fail_open")),
                                    error=str(bi_meta.get("error") or ""),
                                    disposition=intent,
                                    eval_ms=bi_ev,
                                    input_tokens=int(bi_meta.get("input_tokens") or 0),
                                    request_id=str(bi_meta.get("request_id") or ""),
                                )
                            )
                            if intent in ("stop", "stop_and_answer"):
                                recall_txt = (
                                    self.planner.last_run_recall()
                                    if (intent == "stop_and_answer" and hasattr(self.planner, "last_run_recall"))
                                    else ""
                                )
                                self.speaker.stop()
                                c_ms = self.agent.trigger_bargein(reason=f"semantic_{intent}")
                                self._active_task.cancel()
                                self._active_task = None
                                if hasattr(self.planner, "clear_task_state"):
                                    self.planner.clear_task_state()
                                if hasattr(self.planner, "resume_from_speech"):
                                    self.planner.resume_from_speech()
                                hold_buf = ""
                                hold_deadline = 0.0
                                if self.recorder is not None:
                                    asyncio.create_task(
                                        asyncio.to_thread(
                                            self.recorder.save_clip,
                                            full_audio,
                                            "barge_in_stop",
                                            speech_dur_ms,
                                            vad_endpoint_ms,
                                            vad_metrics,
                                            final_tx,
                                            0,
                                            engine,
                                            stt_ms,
                                            stt_conf,
                                        )
                                    )
                                reply = recall_txt or "Stopped"
                                self.hud.show_response(reply, kind="SAY" if recall_txt else "STOP", duration_s=5.0 if recall_txt else 3.5)
                                if recall_txt:
                                    self.speaker.speak(recall_txt)
                                self.hud.set_state("LISTENING", self._ready_badge())
                                self.hud.set_transcript("Listening — say a command...", "LISTENING")
                                print(f"[TURN/{intent.upper()}] Aborted active task in {c_ms:.3f}ms" + (f" | {recall_txt}" if recall_txt else ""))
                                continue
                            if intent in ("continue", "steer"):
                                if hasattr(self.planner, "steer_active_task"):
                                    self.planner.steer_active_task(final_tx, kind=intent)
                                c_ms = self.agent.trigger_bargein(reason=f"semantic_{intent}")
                                self._active_task.cancel()
                                if hasattr(self.planner, "resume_from_speech"):
                                    self.planner.resume_from_speech()
                                self.hud.set_state("THINKING", f"{intent.upper()} • Updating plan...")
                                print(f"[TURN/{intent.upper()}] Preserved progress & re-planning ({c_ms:.3f}ms)")
                            else:
                                c_ms = self.agent.trigger_bargein(reason="semantic_replace")
                                self._active_task.cancel()
                                self._active_task = None
                                if hasattr(self.planner, "clear_task_state"):
                                    self.planner.clear_task_state()
                                if hasattr(self.planner, "resume_from_speech"):
                                    self.planner.resume_from_speech()
                                self.hud.set_state("ABORTED", f"REPLACE • {c_ms:.2f}ms")
                                print(f"[TURN/REPLACE] Cancelled old task for new command ({c_ms:.3f}ms)")
                        else:
                            if hasattr(self.planner, "resume_from_speech"):
                                self.planner.resume_from_speech()

                        if (
                            not active_now
                            and self._turn_gate_mode != "off"
                            and self.stt_mode != "moonshine"
                            and not self._should_bypass_eot_for_pending_question(final_tx)
                        ):
                            # Local Kinglet INT8 ONNX gate (pre-warmed in background, ~2-4ms CPU lookup)
                            # runs first with OS-neutral query/role normalization and open-window candidates.
                            candidate_tx = f"{hold_buf} {final_tx}".strip() if hold_buf else final_tx
                            gate_res = None
                            if self._turn_gate_mode in ("auto", "kinglet") and self._kinglet_gate.available:
                                gate_res = self._score_kinglet_gate(candidate_tx)

                            g_top = gate_res.top_choice if gate_res is not None else ""
                            g_ny = float(gate_res.not_yet_prob) if gate_res is not None else 0.0
                            g_ms = float(gate_res.latency_ms) if gate_res is not None else 0.0
                            if (
                                gate_res is not None
                                and g_top in ("sys:quit", "sys:stop")
                                and float(gate_res.best_candidate_prob) >= 0.90
                                and g_ny <= 0.05
                            ):
                                if g_top == "sys:quit":
                                    turn_meta["gate_hint"] = (
                                        f"Local gate matched sys:quit ({gate_res.best_candidate_prob:.3f}) — "
                                        "if the user wants to close Seabed itself, emit QUIT (not FOCUS/alt+f4 on an Explorer folder)."
                                    )
                                else:
                                    turn_meta["gate_hint"] = (
                                        f"Local gate matched sys:stop ({gate_res.best_candidate_prob:.3f}) — "
                                        "if the user wants to stop the active task, emit STOP (not K ctrl+w/alt+f4)."
                                    )

                            fast_complete = bool(
                                gate_res is not None and gate_res.is_fast_complete(prob_thresh=0.80, ny_thresh=0.18)
                            )
                            kinglet_only_hold = bool(
                                self._turn_gate_mode == "kinglet"
                                and gate_res is not None
                                and gate_res.not_yet_prob >= 0.85
                            )
                            if fast_complete:
                                _cancel_spec_eot()
                                assert gate_res is not None
                                is_ho = gate_res.top_choice == "@handoff"
                                eot = "complete"
                                conf = float(max(gate_res.best_candidate_prob, gate_res.handoff_prob, 1.0 - gate_res.not_yet_prob))
                                eot_ms = g_ms
                                disp = "join" if hold_buf else ("fast_handoff" if is_ho else "fast_dispatch")
                                turn_meta.update({"eot_choice": eot, "eot_conf": conf, "eot_ms": eot_ms})
                                if hold_buf:
                                    final_tx = candidate_tx
                                    hold_buf = ""
                                    hold_deadline = 0.0
                                    hold_meta.clear()
                                # Phase 3 Two-Speed local fast-path: dual consensus between Kinglet and
                                # calibrated safety head executes quit/stop/app directly ($0 cloud LLM).
                                if (
                                    not bool(getattr(self.args, "no_direct_dispatch", False))
                                    and self._direct_dispatch.available
                                ):
                                    dd = self._direct_dispatch.decide(
                                        final_tx,
                                        self._kinglet_gate,
                                        gate_res,
                                        has_pending_question=self._should_bypass_eot_for_pending_question(final_tx)
                                        or bool(hasattr(self.planner, "has_pending_question") and self.planner.has_pending_question()),
                                    )
                                    if dd is not None:
                                        self.planner.cancel_speculative(cur_spec)
                                        cur_spec = None
                                        idx_dd = self._cmd_idx
                                        dd_ok = await self._execute_local_direct_dispatch(
                                            dd,
                                            final_tx,
                                            idx_dd,
                                            stt_ms=stt_ms,
                                            stt_engine=engine,
                                            t_last_speech_ns=t_last_speech_ns,
                                            t_vad_end_ns=t_vad_end_ns,
                                            speech_dur_ms=speech_dur_ms,
                                            vad_endpoint_ms=vad_endpoint_ms,
                                            utt_mean_sb_rms=float(vad_metrics.get("mean_sb_rms", 0.0) or 0.0),
                                            stt_confidence=stt_conf,
                                            gate_ms=g_ms,
                                        )
                                        if dd_ok:
                                            self._cmd_idx += 1
                                            self.logger.record_turn_decision(
                                                TurnDecisionTrace(
                                                    cmd_id=idx_dd,
                                                    kind="eot",
                                                    model="kinglet_direct",
                                                    input_text=final_tx,
                                                    choice="complete",
                                                    confidence=dd.head_prob,
                                                    latency_ms=round(g_ms + dd.latency_ms, 2),
                                                    disposition="local_direct_dispatch",
                                                    gate_top=dd.gate_choice,
                                                    gate_not_yet=g_ny,
                                                    gate_ms=g_ms,
                                                )
                                            )
                                            if self.recorder is not None:
                                                if dd.action_kind == "quit":
                                                    await asyncio.to_thread(
                                                        self.recorder.save_clip,
                                                        full_audio,
                                                        "accepted",
                                                        speech_dur_ms,
                                                        vad_endpoint_ms,
                                                        vad_metrics,
                                                        final_tx,
                                                        idx_dd,
                                                        engine,
                                                        stt_ms,
                                                        stt_conf,
                                                    )
                                                else:
                                                    asyncio.create_task(
                                                        asyncio.to_thread(
                                                            self.recorder.save_clip,
                                                            full_audio,
                                                            "accepted",
                                                            speech_dur_ms,
                                                            vad_endpoint_ms,
                                                            vad_metrics,
                                                            final_tx,
                                                            idx_dd,
                                                            engine,
                                                            stt_ms,
                                                            stt_conf,
                                                        )
                                                    )
                                            continue
                                self.logger.record_turn_decision(
                                    TurnDecisionTrace(
                                        cmd_id=self._cmd_idx,
                                        kind="eot",
                                        model=str(gate_res.model_used),
                                        input_text=candidate_tx,
                                        choice=eot,
                                        confidence=conf,
                                        latency_ms=eot_ms,
                                        disposition=disp,
                                        gate_top=g_top,
                                        gate_not_yet=g_ny,
                                        gate_ms=g_ms,
                                    )
                                )
                                tag = "TURN/FAST-HANDOFF" if is_ho else "TURN/FAST"
                                print(f"[{tag}] {g_top} ({conf:.2f}, ny={g_ny:.2f}, {g_ms:.1f}ms CPU — skipped cloud EOT) | {candidate_tx!r}")
                            elif kinglet_only_hold or (self._turn_gate_mode != "kinglet" and self._turn_clf.can_call()):
                                spec_hit = False
                                if kinglet_only_hold:
                                    _cancel_spec_eot()
                                    eot, conf, eot_ms = "hold", g_ny, g_ms
                                    eot_model = str(gate_res.model_used)  # type: ignore[union-attr]
                                    eot_meta: dict[str, Any] = {"p_hold": g_ny}
                                elif (
                                    spec_eot_task is not None
                                    and spec_eot_matches(spec_eot_text, candidate_tx)
                                ):
                                    t_wait0 = time.perf_counter_ns()
                                    eot, conf, _raw_ms, eot_meta = await spec_eot_task
                                    eot_ms = round((time.perf_counter_ns() - t_wait0) / 1_000_000.0, 2)
                                    spec_eot_task = None
                                    spec_eot_text = ""
                                    spec_hit = True
                                    eot_model = str(eot_meta.get("model") or self._turn_clf.model)
                                else:
                                    if spec_eot_task is not None and spec_eot_text:
                                        print(f"[TURN/SPEC-MISS] draft={spec_eot_text!r} vs final={candidate_tx!r}")
                                    _cancel_spec_eot()
                                    eot, conf, eot_ms, eot_meta = await self._turn_clf.classify_eot_detailed(candidate_tx)
                                    eot_model = str(eot_meta.get("model") or self._turn_clf.model)
                                p_hold_val = float(eot_meta.get("p_hold") if "p_hold" in eot_meta else (conf if eot == "hold" else 1.0 - conf))
                                hold_th = float(getattr(self._turn_clf, "default_hold_thresh", 0.65))
                                turn_meta.update({"eot_choice": eot, "eot_conf": conf, "eot_ms": eot_ms})
                                is_hold = (eot == "hold" and p_hold_val >= hold_th)
                                disp = "hold" if is_hold else ("join" if hold_buf else "dispatch")
                                self.logger.record_turn_decision(
                                    TurnDecisionTrace(
                                        cmd_id=0 if is_hold else self._cmd_idx,
                                        kind="eot",
                                        model=eot_model,
                                        input_text=candidate_tx,
                                        choice=eot,
                                        confidence=conf,
                                        latency_ms=eot_ms,
                                        http_status=int(eot_meta.get("http_status") or 0),
                                        fail_open=bool(eot_meta.get("fail_open")),
                                        error=str(eot_meta.get("error") or ""),
                                        disposition=disp,
                                        gate_top=g_top,
                                        gate_not_yet=g_ny,
                                        gate_ms=g_ms,
                                        eval_ms=float(eot_meta.get("eval_ms") or 0.0),
                                        p_hold=p_hold_val,
                                        input_tokens=int(eot_meta.get("input_tokens") or 0),
                                        request_id=str(eot_meta.get("request_id") or ""),
                                        spec_eot_hit=spec_hit,
                                    )
                                )
                                if is_hold:
                                    hold_buf = candidate_tx
                                    hold_deadline = time.monotonic() + 2.8
                                    hold_meta = {
                                        "stt_ms": stt_ms,
                                        "engine": engine,
                                        "t_last_speech_ns": t_last_speech_ns,
                                        "t_vad_end_ns": t_vad_end_ns,
                                        "speech_dur_ms": speech_dur_ms,
                                        "vad_endpoint_ms": vad_endpoint_ms,
                                        "mean_sb_rms": float(vad_metrics.get("mean_sb_rms", 0.0) or 0.0),
                                        "stt_conf": stt_conf,
                                        "turn_meta": dict(turn_meta),
                                    }
                                    if self.recorder is not None:
                                        asyncio.create_task(
                                            asyncio.to_thread(
                                                self.recorder.save_clip,
                                                full_audio,
                                                "held_clause",
                                                speech_dur_ms,
                                                vad_endpoint_ms,
                                                vad_metrics,
                                                final_tx,
                                                0,
                                                engine,
                                                stt_ms,
                                                stt_conf,
                                            )
                                        )
                                    self.hud.set_state("LISTENING", "FINISHING • Keep speaking...")
                                    self.hud.set_transcript(hold_buf[-44:], "HEARING")
                                    sp_tag = ", spec" if spec_hit else ""
                                    print(f"[TURN/HOLD] (pH={p_hold_val:.2f}, {eot_ms:.0f}ms{sp_tag}) {hold_buf!r}")
                                    continue
                                if hold_buf:
                                    sp_tag = ", spec" if spec_hit else ""
                                    print(f"[TURN/JOIN] ({conf:.2f}, {eot_ms:.0f}ms{sp_tag}) {candidate_tx!r}")
                                    final_tx = candidate_tx
                                    hold_buf = ""
                                    hold_deadline = 0.0
                                    hold_meta.clear()
                            else:
                                _cancel_spec_eot()
                        else:
                            _cancel_spec_eot()

                        idx = self._cmd_idx
                        if self.recorder is not None:
                            asyncio.create_task(
                                asyncio.to_thread(
                                    self.recorder.save_clip,
                                    full_audio,
                                    "barge_in" if was_bargein else "accepted",
                                    speech_dur_ms,
                                    vad_endpoint_ms,
                                    vad_metrics,
                                    final_tx,
                                    idx,
                                    engine,
                                    stt_ms,
                                    stt_conf,
                                )
                            )
                        _launch_command(
                            final_tx,
                            stt_ms_v=stt_ms,
                            engine_v=engine,
                            t_last_ns=t_last_speech_ns,
                            t_end_ns=t_vad_end_ns,
                            s_dur_ms=speech_dur_ms,
                            v_end_ms=vad_endpoint_ms,
                            spec_v=cur_spec,
                            sb_rms=float(vad_metrics.get("mean_sb_rms", 0.0) or 0.0),
                            s_conf=stt_conf,
                            t_meta=turn_meta,
                        )
        finally:
            stop_ev.set()
            bg_obs.stop()
            _cancel_spec_eot()
            _cancel_smart_turn()
            if spec_plan is not None:
                self.planner.cancel_speculative(spec_plan)
            if self._preview_worker is not None:
                self._preview_worker.close()
            obs_task.cancel()
            prev_task.cancel()
            self.speaker.close()
            self._google_stt.close()
            if self._live_stt is not None:
                await self._live_stt.close()
            await self._turn_clf.close()
            if self._gemini_stt is not None:
                self._gemini_stt.close()
            if self._groq_stt is not None:
                self._groq_stt.close()
            await asyncio.gather(obs_task, prev_task, return_exceptions=True)
            if hasattr(self.os_slot, "stop_events"):
                self.os_slot.stop_events()
            try:
                from src.os_state import shutdown_uia_workers

                shutdown_uia_workers()
            except Exception:
                pass
            await self.planner.close()
            await self.agent.close()
            print("\n" + self.logger.format_summary(), flush=True)


def _parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Seabed — Real-time voice & visual HUD desktop agent")
    p.add_argument("--stt", choices=["auto", "gemini-live", "gemini", "groq", "google", "moonshine", "whisper"], default="auto")
    p.add_argument("--lang", default="en-IN", help="Online STT language tag (e.g. en-IN, en-US)")
    p.add_argument("--wake", default="", help="Optional wake word (e.g. 'seabed')")
    p.add_argument("--vad-threshold", type=float, default=0.004, help="Minimum speech-band RMS threshold for speech onset")
    p.add_argument("--silence-ms", type=int, default=480, help="Silence duration (ms) before finalizing command")
    p.add_argument("--bargein-ms", type=int, default=192, help="Sustained speech (ms) required to barge into active command")
    p.add_argument("--echo-guard-ms", type=int, default=220, help="Post-action cooldown (ms) suppressing launch/click echo")
    p.add_argument("--no-silero", action="store_true", help="Disable Silero ONNX neural VAD scorer (use spectral EnergyVAD only)")
    p.add_argument("--no-local-preview", action="store_true", help="Disable parallel local Moonshine streaming drafts alongside cloud STT")
    p.add_argument("--no-smart-turn", action="store_true", help="Disable local Smart Turn v3.2 ONNX acoustic prosody silence tuning")
    p.add_argument("--no-direct-dispatch", action="store_true", help="Disable Phase 3 local direct-dispatch fast-path ($0 LLM)")
    p.add_argument("--turn-gate", choices=["auto", "kinglet", "drex", "gemini", "off"], default="auto", help="End-of-turn gate: local Kinglet INT8 ONNX + cloud TurnClassifier fallback (default: auto)")
    p.add_argument("--turn-provider", choices=["auto", "drex", "gemini"], default="auto", help="TurnClassifier cloud backend (default: auto prefers drex when NACE_API_KEY is set)")
    p.add_argument("--turn-model", default="", help="Override TurnClassifier model (default: drex-latest for drex, gemini-decision-1 for gemini)")
    p.add_argument("--record-audio", action="store_true", help="Deprecated no-op (audio recording is now ON by default)")
    p.add_argument("--no-record-audio", action="store_true", help="Disable saving 16kHz PCM16 mic clips + manifest.jsonl")
    p.add_argument("--speculate", action="store_true", help="Enable opt-in Moonshine speculative LLM pre-dispatch")
    p.add_argument("--no-speculate", action="store_true", help="Deprecated no-op (speculation is now opt-in via --speculate)")
    p.add_argument("--log-dir", default="results/desktop_sessions", help="Directory for per-phase JSONL session logs")
    p.add_argument("--mic-device", type=int, default=-1)
    p.add_argument("--provider", default="", help="Override CUA_PROVIDER from .env")
    p.add_argument("--model", default="", help="Override CUA_MODEL from .env")
    p.add_argument("--monitor", type=int, default=1)
    p.add_argument("--size", type=int, default=512, help="Vision fallback JPEG square size (default: 512)")
    p.add_argument("--fps", type=float, default=10.0)
    p.add_argument("--dry-run", action="store_true", help="Preview HUD & actions without clicking/typing")
    p.add_argument("--hud-variant", choices=["a", "b"], default="b", help="Floating HUD visual theme: a (Canopy Daylight) or b (Stratosphere Freefall)")
    p.add_argument("--gemini-live", action="store_true", help="Use native Gemini Live API (requires GEMINI_API_KEY)")
    p.add_argument("--duplex", action="store_true", help="Use gemini-live-duplex-1 with --gemini-live")
    p.add_argument("--speak", action="store_true", help="Play back Gemini Live voice replies")
    p.add_argument("--no-tts", action="store_true", help="Disable local TTS replies for SAY/ASK/QUIT")
    return p.parse_args()


def main() -> None:
    args = _parse_args()
    ctrl_holder: list[SeabedController] = []

    hud = SeabedHUD(
        on_submit_text=lambda t: ctrl_holder[0].request_text_command(t) if ctrl_holder else None,
        on_toggle_mute=lambda m: ctrl_holder[0].request_mute(m) if ctrl_holder else None,
        on_stop=lambda: ctrl_holder[0].request_stop() if ctrl_holder else None,
        on_close=lambda: ctrl_holder[0].request_shutdown() if ctrl_holder else None,
        on_settings_saved=lambda s: ctrl_holder[0].request_settings_reload(s) if ctrl_holder else None,
        initial_badge="Starting Seabed...",
        initial_settings={"STT_LANG": args.lang},
        variant=args.hud_variant,
    )
    ctrl = SeabedController(args, hud)
    ctrl_holder.append(ctrl)
    ctrl.start_thread()
    hud.run()


if __name__ == "__main__":
    main()
