"""Interactive live desktop agent (text or live microphone voice) using Seabed's concurrent R7 stack.

Usage:
  .venv\\Scripts\\python.exe -m src.desktop_cli --voice           # live voice control via mic!
  .venv\\Scripts\\python.exe -m src.desktop_cli --voice --dry-run # test mic + voice safely without clicking
  .venv\\Scripts\\python.exe -m src.desktop_cli                   # interactive text prompt
  .venv\\Scripts\\python.exe -m src.desktop_cli --once "Click Start"
  .venv\\Scripts\\python.exe -m src.desktop_cli --list-mics       # list available microphones
"""

from __future__ import annotations

import argparse
import asyncio
import dataclasses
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
    GoogleCloudWebSTT,
    GroqWhisperSTT,
    MoonshineStreamingSTT,
    SAMPLE_RATE,
    VAD_CHUNK_SAMPLES,
    StreamingResampler,
    extract_canonical_intent,
    select_input_device,
    should_rescue_loud_bargein,
)
from src.concurrent_agent import ConcurrentAgent
from src.config import AblationConfig, ProviderConfig
from src.dsl import ParsedAction
from src.executor import ExecutionResult, LinuxX11Executor, Win32Executor
from src.general_planner import GeneralPlanner, SpeculativePlan, speculative_transcript_matches
from src.os_state import OSStateSlot, WindowsAppIndex
from src.os_tools import LocalSpeaker
from src.perception import DesktopCaptureBackend, map_norm_to_screen
from src.session_logger import PhaseTrace, SessionPhaseLogger

_PHASE_TRACE_FIELDS = frozenset(f.name for f in dataclasses.fields(PhaseTrace))


def build_phase_trace(res: Any, **kwargs: Any) -> PhaseTrace:
    """Construct PhaseTrace with optional PlanResult grounding & task fields safely."""
    extra = {
        "win_title": str(getattr(res, "win_title", "") or kwargs.get("win_title", "") or "") if res is not None else str(kwargs.get("win_title", "") or ""),
        "ui_element_count": int(getattr(res, "ui_element_count", 0) or 0) if res is not None else int(kwargs.get("ui_element_count", 0) or 0),
        "ui_content_count": int(getattr(res, "ui_content_count", 0) or 0) if res is not None else int(kwargs.get("ui_content_count", 0) or 0),
        "clicked_label": str(getattr(res, "clicked_label", "") or "") if res is not None else str(kwargs.get("clicked_label", "") or ""),
        "steps_executed": int(getattr(res, "steps_executed", kwargs.get("steps_executed", 1)) or 1) if res is not None else int(kwargs.get("steps_executed", 1) or 1),
        "goal": str(getattr(res, "goal", "") or kwargs.get("goal", "") or "") if res is not None else str(kwargs.get("goal", "") or ""),
        "settle_total_ms": float(getattr(res, "settle_total_ms", kwargs.get("settle_total_ms", 0.0)) or 0.0) if res is not None else float(kwargs.get("settle_total_ms", 0.0) or 0.0),
        "stt_no_speech_prob": float(kwargs.get("stt_no_speech_prob", 0.0) or 0.0),
        "stt_avg_logprob": float(kwargs.get("stt_avg_logprob", 0.0) or 0.0),
        "eot_choice": str(kwargs.get("eot_choice", "") or ""),
        "eot_conf": float(kwargs.get("eot_conf", 0.0) or 0.0),
        "eot_ms": float(kwargs.get("eot_ms", 0.0) or 0.0),
        "bargein_intent": str(kwargs.get("bargein_intent", "") or ""),
        "bargein_conf": float(kwargs.get("bargein_conf", 0.0) or 0.0),
        "bargein_ms": float(kwargs.get("bargein_ms", 0.0) or 0.0),
    }
    base = {k: v for k, v in kwargs.items() if k in _PHASE_TRACE_FIELDS}
    payload = {**base, **{k: v for k, v in extra.items() if k in _PHASE_TRACE_FIELDS}}
    return PhaseTrace(**payload)


class BackgroundScreenObserver:
    """Runs DesktopCaptureBackend + JPEG pre-encode on a dedicated thread (mss-safe, 0ms event-loop stall)."""

    def __init__(self, agent: ConcurrentAgent, monitor_index: int = 1, fps: float = 10.0) -> None:
        self.agent = agent
        self.monitor_index = int(monitor_index)
        self.fps = max(1.0, float(fps))
        self._stop_ev = threading.Event()
        self._first_frame = threading.Event()
        self._thread: threading.Thread | None = None
        self._frame_id = 0

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_ev.clear()
        self._thread = threading.Thread(target=self._run, name="screen-observer", daemon=True)
        self._thread.start()

    def wait_first_frame(self, timeout_s: float = 2.0) -> bool:
        return self._first_frame.wait(timeout=timeout_s)

    def stop(self) -> None:
        self._stop_ev.set()
        if self._thread is not None:
            self._thread.join(timeout=1.5)
            self._thread = None

    def _run(self) -> None:
        try:
            cap = DesktopCaptureBackend(monitor_index=self.monitor_index)
        except Exception:
            self._first_frame.set()
            return
        ab = self.agent.ablation
        interval = 1.0 / self.fps
        while not self._stop_ev.is_set():
            t0 = time.monotonic()
            try:
                self._frame_id += 1
                fmt = "jpeg" if ab.use_jpeg_crop else "png"
                snap = asyncio.run(cap.grab_frame(self._frame_id, fmt=fmt))
                changed, ratio = self.agent.diff_gate.check(snap.bgr_thumb)
                snap.diff_ratio = ratio
                if ab.pre_encode_on_observe:
                    if ab.use_jpeg_crop:
                        snap.get_jpeg_b64(width=ab.image_width, height=ab.image_height, quality=ab.jpeg_quality)
                    else:
                        snap.get_png_b64()
                self.agent.state.latest_frame.replace(snap, is_changed=changed)
                if not self._first_frame.is_set():
                    self._first_frame.set()
            except Exception:
                if not self._first_frame.is_set():
                    self._first_frame.set()
            # Always sleep >=20ms so CPU stays free for audio capture callbacks
            self._stop_ev.wait(max(0.02, interval - (time.monotonic() - t0)))


SYSTEM_PROMPT_DESKTOP = (
    "Windows 11 GUI desktop agent. Coords 0..1000 (x:left..right, y:top..bottom).\n"
    "Reply ONLY with DSL lines (no markdown):\n"
    "L <app>            (launch/open Windows app directly)\n"
    "C <x> <y> <label>  (left click VISIBLE element)\n"
    "D <x> <y> <label>  (double click)\n"
    "R <x> <y> <label>  (right click)\n"
    "T <text>           (type text)\n"
    "K <key>            (press key/combo: win, enter, esc, tab, win+e, alt+tab, ctrl+w, alt+f4)\n"
    "S <x> <y> <dy>     (scroll)\n"
    "W <ms>             (wait ms)\n"
    "DONE\n"
    "RULES:\n"
    "- To open/launch ANY app, ALWAYS use `L <app>` then `DONE`.\n"
    "- NEVER click coordinates for an app/icon that is NOT clearly visible in the screenshot."
)


class DryRunExecutor:
    """Logs planned actions and screen coordinates without sending OS input."""

    async def execute(self, action: ParsedAction, win_rect: tuple[int, int, int, int]) -> ExecutionResult:
        px, py = map_norm_to_screen(action.x, action.y, win_rect) if action.kind in ("click", "double_click", "right_click", "scroll") else (0, 0)
        if action.kind in ("click", "double_click", "right_click"):
            print(f"  [DRY-RUN] {action.kind.upper()} ({px}, {py}) norm=({action.x}, {action.y}) label={action.label!r}")
        elif action.kind == "type":
            print(f"  [DRY-RUN] TYPE {action.text!r}")
        elif action.kind == "key":
            print(f"  [DRY-RUN] KEY {action.key!r}")
        elif action.kind == "scroll":
            print(f"  [DRY-RUN] SCROLL ({px}, {py}) dy={action.dy}")
        elif action.kind == "wait":
            print(f"  [DRY-RUN] WAIT {action.ms}ms")
        elif action.kind == "launch":
            print(f"  [DRY-RUN] LAUNCH {action.text!r}")
        return ExecutionResult(ok=True, exec_ms=0.1, screen_x=px, screen_y=py, status="dry_run")


async def _background_observer(agent: ConcurrentAgent, fps: float, stop_ev: asyncio.Event) -> None:
    interval = 1.0 / max(1.0, fps)
    while not stop_ev.is_set():
        t0 = time.monotonic()
        try:
            await agent.observe_once()
        except Exception:
            pass
        dt = time.monotonic() - t0
        await asyncio.sleep(max(0.005, interval - dt))


async def _run_instruction(
    planner: GeneralPlanner,
    logger: SessionPhaseLogger,
    provider_cfg: ProviderConfig,
    instruction: str,
    idx: int,
    source: str = "text",
    stt_ms: float = 0.0,
    stt_engine: str = "text",
    t_last_speech_ns: int | None = None,
    t_vad_end_ns: int | None = None,
    speech_dur_ms: float = 0.0,
    vad_endpoint_ms: float = 0.0,
    spec_plan: SpeculativePlan | None = None,
    vad: EnergyVADGate | None = None,
    utt_mean_sb_rms: float = 0.0,
    speaker: LocalSpeaker | None = None,
    on_quit: Any = None,
    stt_confidence: dict[str, float] | None = None,
) -> None:
    snap_now = planner.os_slot.get()
    win_fallback = snap_now.win_title if snap_now is not None else ""
    sc = stt_confidence or {}
    stt_nsp = float(sc.get("no_speech_prob", 0.0) or 0.0)
    stt_alp = float(sc.get("avg_logprob", 0.0) or 0.0)
    try:
        res = await planner.commit_or_replan(
            spec_plan,
            instruction,
            idx,
            stt_ms=stt_ms,
            t_speech_end_ns=t_last_speech_ns,
            t_vad_end_ns=t_vad_end_ns,
        )
    except asyncio.CancelledError:
        tr = logger.record(
            build_phase_trace(
                None,
                cmd_id=idx,
                source=source,
                transcript=instruction,
                stt_engine=stt_engine,
                planner_mode="cancelled",
                provider=provider_cfg.provider,
                model=provider_cfg.resolved_model(),
                speech_dur_ms=speech_dur_ms,
                vad_endpoint_ms=vad_endpoint_ms,
                stt_ms=stt_ms,
                win_title=win_fallback,
                summary="Cancelled by barge-in",
                outcome="cancelled",
            )
        )
        print(logger.format_terminal(tr), flush=True)
        return
    if res.mode == "cancelled":
        tr = logger.record(
            build_phase_trace(
                res,
                cmd_id=idx,
                source=source,
                transcript=instruction,
                speculative_transcript=res.speculative_transcript,
                stt_engine=stt_engine,
                planner_mode="cancelled",
                provider=res.provider or provider_cfg.provider,
                model=res.model or provider_cfg.resolved_model(),
                speech_dur_ms=speech_dur_ms,
                vad_endpoint_ms=vad_endpoint_ms,
                stt_ms=stt_ms,
                win_title=win_fallback,
                summary=res.summary or "Cancelled by barge-in",
                outcome="cancelled",
            )
        )
        print(logger.format_terminal(tr), flush=True)
        return
    if vad is not None and (res.actions_executed > 0 or res.mode in ("stop", "quit", "ask")):
        vad.mark_action_done()
        if res.outcome in ("ok", "stopped", "awaiting_user") and res.mode != "ignored" and utt_mean_sb_rms > 0.0:
            vad.record_accepted_utterance(utt_mean_sb_rms)
    done_ns = res.first_action_done_ns or time.perf_counter_ns()
    e2e_pv = max(0.0, (done_ns - t_vad_end_ns) / 1_000_000.0) if t_vad_end_ns else res.total_ms
    e2e_sp = max(0.0, (done_ns - t_last_speech_ns) / 1_000_000.0) if t_last_speech_ns else e2e_pv
    tr = logger.record(
        build_phase_trace(
            res,
            cmd_id=idx,
            source=source,
            transcript=instruction,
            speculative_transcript=res.speculative_transcript,
            stt_engine=stt_engine,
            planner_mode=res.mode,
            provider=res.provider or provider_cfg.provider,
            model=res.model or provider_cfg.resolved_model(),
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
            e2e_post_vad_ms=e2e_pv,
            e2e_from_speech_end_ms=e2e_sp,
            provider_queue_ms=res.provider_queue_ms,
            provider_prompt_ms=res.provider_prompt_ms,
            provider_completion_ms=res.provider_completion_ms,
            prompt_tokens=res.prompt_tokens,
            completion_tokens=res.completion_tokens,
            cached_tokens=res.cached_tokens,
            cost_usd=res.cost_usd,
            win_title=win_fallback,
            stt_no_speech_prob=stt_nsp,
            stt_avg_logprob=stt_alp,
            actions_executed=res.actions_executed,
            summary=res.summary,
            outcome=res.outcome,
            error=res.error,
            raw_output=res.raw_output,
        )
    )
    print(logger.format_terminal(tr), flush=True)
    if res.mode == "stop":
        if hasattr(planner, "clear_task_state"):
            planner.clear_task_state()
        if speaker is not None:
            speaker.stop()
        return
    if res.mode == "quit":
        if hasattr(planner, "clear_task_state"):
            planner.clear_task_state()
        if speaker is not None:
            speaker.speak("Goodbye")
        if on_quit is not None:
            on_quit()
        return
    ask_q = str(getattr(res, "ask_question", "") or "")
    spoken = str(getattr(res, "spoken_text", "") or "")
    if res.mode == "ask" and ask_q:
        print(f"[ASK] {ask_q}", flush=True)
        if speaker is not None:
            speaker.speak(ask_q)
    elif spoken:
        print(f"[SAY] {spoken}", flush=True)
        if speaker is not None:
            speaker.speak(spoken)


def _list_microphones() -> None:
    import sounddevice as sd

    devs = sd.query_devices()
    default_in = sd.default.device[0]
    print("Available input microphones:")
    for i, d in enumerate(devs):
        if d["max_input_channels"] > 0:
            mark = " (DEFAULT)" if i == default_in else ""
            print(f"  [{i}] {d['name']} — {d['max_input_channels']}ch @ {int(d['default_samplerate'])}Hz{mark}")


def _resample_to_16k(chunk: np.ndarray, src_sr: int) -> np.ndarray:
    if src_sr == SAMPLE_RATE or chunk.size == 0:
        return chunk.astype(np.float32, copy=False)
    dst_len = max(1, int(round(chunk.size * SAMPLE_RATE / src_sr)))
    x_old = np.linspace(0.0, 1.0, num=chunk.size, endpoint=False)
    x_new = np.linspace(0.0, 1.0, num=dst_len, endpoint=False)
    return np.interp(x_new, x_old, chunk).astype(np.float32)


async def _run_voice_loop(
    agent: ConcurrentAgent,
    planner: GeneralPlanner,
    logger: SessionPhaseLogger,
    provider_cfg: ProviderConfig,
    args: argparse.Namespace,
) -> None:
    import os
    import sounddevice as sd

    stt_mode = args.stt
    if stt_mode == "auto":
        stt_mode = "groq" if os.environ.get("GROQ_API_KEY", "").strip() else "google"

    google_stt: GoogleCloudWebSTT | None = None
    groq_stt: GroqWhisperSTT | None = None
    whisper_stt: FasterWhisperSTT | None = None
    moon_stt: MoonshineStreamingSTT | None = None
    if stt_mode == "groq":
        print("[VOICE] Using Groq Whisper v3 cloud STT (HTTP/1.1 lossless PCM16)...")
        groq_stt = GroqWhisperSTT(language=args.lang)
        groq_stt.set_context_prompt(planner.app_index.installed_names(max_items=18))
        groq_stt.load()
        if args.speculate:
            try:
                moon_stt = MoonshineStreamingSTT(arch=args.stt_arch)
                moon_stt.load()
                print(f"[VOICE] Moonshine preview ready in {moon_stt.load_ms:.0f}ms (speculation ON)")
            except Exception:
                moon_stt = None
    elif stt_mode == "google":
        print(f"[VOICE] Using zero-key Google Online Cloud STT (lang={args.lang})...")
        google_stt = GoogleCloudWebSTT(language=args.lang)
        google_stt.load()
        if args.speculate:
            try:
                moon_stt = MoonshineStreamingSTT(arch=args.stt_arch)
                moon_stt.load()
            except Exception:
                moon_stt = None
    elif stt_mode == "whisper":
        print(f"[VOICE] Loading faster-whisper ({args.stt_model}, int8 CPU)...")
        whisper_stt = FasterWhisperSTT(model_size=args.stt_model)
        whisper_stt.load()
        print(f"[VOICE] faster-whisper ready in {whisper_stt.load_ms:.0f}ms")
    else:
        print(f"[VOICE] Loading Moonshine v2 ({args.stt_arch}) ONNX streaming STT on CPU...")
        moon_stt = MoonshineStreamingSTT(arch=args.stt_arch)
        moon_stt.load()
        print(f"[VOICE] Moonshine ready in {moon_stt.load_ms:.0f}ms")

    silence_chunks = max(6, int(round(args.silence_ms / 32.0)))
    bargein_chunks = max(6, int(round(args.bargein_ms / 32.0)))
    vad = EnergyVADGate(
        threshold=args.vad_threshold,
        silence_chunks=silence_chunks,
        bargein_chunks=bargein_chunks,
        echo_guard_ms=args.echo_guard_ms,
    )
    preview = AsyncMoonshinePreview(moon_stt) if moon_stt is not None else None
    rec_enabled = not bool(getattr(args, "no_record_audio", False))
    recorder = (
        AudioClipRecorder(log_dir=args.log_dir, session_id=logger.session_id)
        if rec_enabled
        else None
    )
    if recorder is not None:
        print(f"[VOICE] Recording ALWAYS ON -> {recorder.out_dir} | traces={logger.trace_path}")

    loop = asyncio.get_running_loop()
    audio_q: asyncio.Queue[np.ndarray] = asyncio.Queue(maxsize=128)

    dev, dev_info, cap_sr, cap_ch, cap_block = select_input_device(args.mic_device)
    resampler = StreamingResampler(cap_sr, SAMPLE_RATE)

    def _mic_cb(indata: np.ndarray, frames: int, time_info: Any, status: Any) -> None:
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
    print(f"[VOICE] Mic: {dev_info['name']} [{api_name}]{pair_note} ({cap_sr}Hz -> 16kHz FIR, stt={stt_mode})")

    active_task: asyncio.Task[Any] | None = None
    spec_plan: SpeculativePlan | None = None
    spec_draft = ""
    idx = 1
    quit_ev = asyncio.Event()
    tts_state = {"speaking": False}
    speaker = LocalSpeaker(
        enabled=bool(args.speak),
        on_speaking_change=lambda v: tts_state.__setitem__("speaking", bool(v)),
    )
    if hasattr(planner, "set_step_callback"):
        planner.set_step_callback(lambda cur, tot, desc: print(f"  [STEP {cur}/{tot}] {desc}", flush=True))

    try:
        with sd.InputStream(
            device=dev,
            samplerate=cap_sr,
            channels=cap_ch,
            dtype="float32",
            blocksize=cap_block,
            callback=_mic_cb,
        ):
            print("[VOICE] Calibrating room noise (0.5s)...", flush=True)
            cal_chunks: list[np.ndarray] = []
            for ci in range(16):
                try:
                    cal_chunks.append(await asyncio.wait_for(audio_q.get(), timeout=2.5 if ci == 0 else 0.5))
                except asyncio.TimeoutError:
                    break
            eff_thresh = vad.calibrate(cal_chunks)
            wake_note = f" (wake word: '{args.wake}')" if args.wake else ""
            print(
                f"[VOICE] Listening! threshold={eff_thresh:.4f} silence={args.silence_ms}ms "
                f"bargein={args.bargein_ms}ms echo_guard={args.echo_guard_ms}ms tts={bool(args.speak)} "
                f"speculative={bool(args.speculate)}{wake_note} — Ctrl+C to quit."
            )

            in_utt = False
            utt_seq = 0
            utt_bargein = False
            last_partial = ""
            pre_roll: list[np.ndarray] = list(cal_chunks[-16:])
            utt_chunks: list[np.ndarray] = []

            while not quit_ev.is_set():
                try:
                    chunk = await asyncio.wait_for(audio_q.get(), timeout=0.2)
                except asyncio.TimeoutError:
                    continue
                busy = active_task is not None and not active_task.done()
                _is_speech, _sb_rms, edge = vad.process_chunk(
                    chunk,
                    busy=busy,
                    self_speaking=tts_state["speaking"],
                )

                if not in_utt:
                    pre_roll.append(chunk)
                    if len(pre_roll) > 16:
                        pre_roll.pop(0)

                if edge == "start":
                    if spec_plan is not None:
                        planner.cancel_speculative(spec_plan)
                        spec_plan = None
                        spec_draft = ""
                    # Do NOT cancel active_task on transient onset; wait for sustained edge == "bargein"!
                    asyncio.create_task(planner.os_slot.refresh())
                    in_utt = True
                    utt_bargein = False
                    last_partial = ""
                    utt_chunks = list(pre_roll)
                    if preview is not None:
                        utt_seq = preview.start(pre_roll)
                    pre_roll.clear()
                    if not busy:
                        print("\n[MIC] Listening...", end="", flush=True)

                if edge == "bargein" and (busy or tts_state["speaking"]):
                    utt_bargein = True
                    speaker.stop()
                    if busy and active_task is not None:
                        if hasattr(planner, "save_interrupted_task"):
                            planner.save_interrupted_task()
                        cancel_ms = agent.trigger_bargein(reason="voice_barge_in")
                        active_task.cancel()
                        print(f"\n[BARGE-IN] Cancelled previous command in {cancel_ms:.3f}ms!")

                if in_utt:
                    utt_chunks.append(chunk)
                    if preview is not None:
                        preview.push(chunk, utt_seq)
                        tx = preview.latest_text(utt_seq)
                        if tx and tx != last_partial:
                            last_partial = tx
                            print(f"\r[MIC] {tx}   ", end="", flush=True)
                            if spec_plan is not None and vad.trailing_silence_ms() == 0.0 and tx != spec_draft:
                                planner.cancel_speculative(spec_plan)
                                spec_plan = None
                                spec_draft = ""
                    if (
                        args.speculate
                        and stt_mode == "moonshine"
                        and spec_plan is None
                        and vad.trailing_silence_ms() >= 160.0
                        and len(last_partial.split()) >= 2
                    ):
                        spec_draft = last_partial
                        spec_plan = planner.start_speculative(spec_draft)

                if edge == "end" and in_utt:
                    in_utt = False
                    t_vad_end_ns = time.perf_counter_ns()
                    t_last_speech_ns = vad.last_speech_ns or t_vad_end_ns
                    speech_dur_ms = vad.last_utterance_dur_ms
                    vad_endpoint_ms = vad.last_utterance_endpoint_ms
                    vad_metrics = dict(vad.last_utterance_metrics)
                    full_audio = np.concatenate(utt_chunks) if utt_chunks else np.zeros(1, dtype=np.float32)
                    utt_chunks.clear()
                    was_bargein = utt_bargein
                    utt_bargein = False

                    # Gate 1: reject ultra-short non-speech bursts before STT/LLM
                    if not vad.is_last_utterance_valid():
                        if preview is not None:
                            preview.stop_async(utt_seq)
                        if spec_plan is not None:
                            planner.cancel_speculative(spec_plan)
                            spec_plan = None
                            spec_draft = ""
                        if recorder is not None:
                            asyncio.create_task(
                                asyncio.to_thread(
                                    recorder.save_clip,
                                    full_audio,
                                    "rejected_noise",
                                    speech_dur_ms,
                                    vad_endpoint_ms,
                                    vad_metrics,
                                )
                            )
                        continue

                    # Gate 2: never let unconfirmed quiet chatter interrupt an actively executing command,
                    # EXCEPT rescue crisp loud commands whose plosive gaps missed sliding bargein_chunks.
                    still_busy = active_task is not None and not active_task.done()
                    if still_busy and not was_bargein:
                        if should_rescue_loud_bargein(vad_metrics):
                            was_bargein = True
                            speaker.stop()
                            if hasattr(planner, "save_interrupted_task"):
                                planner.save_interrupted_task()
                            cancel_ms = agent.trigger_bargein(reason="voice_loud_barge_in")
                            if active_task is not None:
                                active_task.cancel()
                            print(f"\n[BARGE-IN/RESCUE] Interrupted previous command in {cancel_ms:.3f}ms!")
                        else:
                            if preview is not None:
                                preview.stop_async(utt_seq)
                            if spec_plan is not None:
                                planner.cancel_speculative(spec_plan)
                                spec_plan = None
                                spec_draft = ""
                            if recorder is not None:
                                asyncio.create_task(
                                    asyncio.to_thread(
                                        recorder.save_clip,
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
                    if preview is not None:
                        if stt_mode == "moonshine" or args.speculate:
                            moon_draft, moon_ms = await preview.stop_and_finalize(utt_seq)
                        else:
                            preview.stop_async(utt_seq)

                    if args.speculate and moon_draft:
                        if spec_plan is None:
                            spec_draft = moon_draft
                            spec_plan = planner.start_speculative(spec_draft)
                        elif not speculative_transcript_matches(spec_draft, moon_draft):
                            planner.cancel_speculative(spec_plan)
                            spec_draft = moon_draft
                            spec_plan = planner.start_speculative(spec_draft)

                    cur_spec = spec_plan
                    spec_plan = None
                    spec_draft = ""

                    engine = stt_mode
                    stt_conf: dict[str, float] = {}
                    if stt_mode == "groq" and groq_stt is not None:
                        snap_ctx = planner.os_slot.get()
                        groq_stt.set_context_prompt(
                            planner.app_index.installed_names(max_items=18),
                            active_window_title=(snap_ctx.win_title if snap_ctx is not None else ""),
                        )
                        final_tx, fin_ms = await asyncio.to_thread(groq_stt.transcribe, full_audio)
                        stt_conf = dict(groq_stt.last_confidence or {})
                        engine = f"groq:{groq_stt.last_model_used}"
                    elif stt_mode == "google" and google_stt is not None:
                        try:
                            final_tx, fin_ms = await asyncio.wait_for(asyncio.to_thread(google_stt.transcribe, full_audio), timeout=4.5)
                        except Exception as exc:
                            print(f"\n[STT] Google Web Speech error: {exc}")
                            final_tx, fin_ms = "", 0.0
                    elif stt_mode == "whisper" and whisper_stt is not None:
                        final_tx, fin_ms = await asyncio.to_thread(whisper_stt.transcribe, full_audio)
                    else:
                        final_tx, fin_ms = moon_draft, moon_ms
                        engine = "moonshine"
                    final_tx = final_tx.strip()
                    if not final_tx:
                        planner.cancel_speculative(cur_spec)
                        if recorder is not None:
                            asyncio.create_task(
                                asyncio.to_thread(
                                    recorder.save_clip,
                                    full_audio,
                                    "stt_empty",
                                    speech_dur_ms,
                                    vad_endpoint_ms,
                                    vad_metrics,
                                    "",
                                    0,
                                    engine,
                                    fin_ms,
                                    stt_conf,
                                )
                            )
                        continue

                    print(f"\r[YOU/{engine}] {final_tx!r} (dur={speech_dur_ms:.0f}ms, stt={fin_ms:.0f}ms, vad={vad_endpoint_ms:.0f}ms)          ")
                    low = final_tx.lower()
                    if args.wake:
                        w = args.wake.lower().strip()
                        if w not in low:
                            planner.cancel_speculative(cur_spec)
                            if recorder is not None:
                                asyncio.create_task(
                                    asyncio.to_thread(
                                        recorder.save_clip,
                                        full_audio,
                                        "wake_ignored",
                                        speech_dur_ms,
                                        vad_endpoint_ms,
                                        vad_metrics,
                                        final_tx,
                                        0,
                                        engine,
                                        fin_ms,
                                        stt_conf,
                                    )
                                )
                            print(f"  [ignored — wake word '{args.wake}' not heard]")
                            continue
                        final_tx = final_tx[low.find(w) + len(w) :].strip(" ,.:;-")
                        if not final_tx:
                            planner.cancel_speculative(cur_spec)
                            continue

                    cmd = extract_canonical_intent(final_tx) or final_tx
                    cur_idx = idx
                    idx += 1
                    if recorder is not None:
                        asyncio.create_task(
                            asyncio.to_thread(
                                recorder.save_clip,
                                full_audio,
                                "barge_in" if was_bargein else "accepted",
                                speech_dur_ms,
                                vad_endpoint_ms,
                                vad_metrics,
                                final_tx,
                                cur_idx,
                                engine,
                                fin_ms,
                                stt_conf,
                            )
                        )
                    active_task = asyncio.create_task(
                        _run_instruction(
                            planner,
                            logger,
                            provider_cfg,
                            cmd,
                            cur_idx,
                            source="voice",
                            stt_ms=fin_ms,
                            stt_engine=engine,
                            t_last_speech_ns=t_last_speech_ns,
                            t_vad_end_ns=t_vad_end_ns,
                            speech_dur_ms=speech_dur_ms,
                            vad_endpoint_ms=vad_endpoint_ms,
                            spec_plan=cur_spec,
                            vad=vad,
                            utt_mean_sb_rms=float(vad_metrics.get("mean_sb_rms", 0.0) or 0.0),
                            speaker=speaker,
                            on_quit=quit_ev.set,
                            stt_confidence=stt_conf,
                        )
                    )
    finally:
        if spec_plan is not None:
            planner.cancel_speculative(spec_plan)
        speaker.close()
        if preview is not None:
            preview.close()
        if google_stt is not None:
            google_stt.close()
        if groq_stt is not None:
            groq_stt.close()


async def main_async(args: argparse.Namespace) -> None:
    if args.list_mics:
        _list_microphones()
        return

    provider_cfg = ProviderConfig.from_env(provider_override=args.provider or None)
    if args.model:
        provider_cfg = dataclasses.replace(provider_cfg, model=args.model)

    ablation = AblationConfig.for_rung("R7")
    ablation = dataclasses.replace(
        ablation,
        image_width=args.size or ablation.image_width,
        image_height=args.size or ablation.image_height,
        extra={**ablation.extra, "system_prompt": SYSTEM_PROMPT_DESKTOP},
    )

    app_index = WindowsAppIndex(preload_async=True)
    os_slot = OSStateSlot()
    logger = SessionPhaseLogger(log_dir=args.log_dir)
    capture = DesktopCaptureBackend(monitor_index=args.monitor)
    if args.dry_run:
        executor: Any = DryRunExecutor()
    elif sys.platform == "win32":
        executor = Win32Executor(app_index=app_index)
    else:
        executor = LinuxX11Executor()

    agent = ConcurrentAgent(provider_cfg, ablation, capture, executor)  # type: ignore[arg-type]
    planner = GeneralPlanner(agent=agent, os_slot=os_slot, app_index=app_index, executor=executor, step_logger=logger)
    print(
        f"[SEABED DESKTOP] provider={provider_cfg.provider} model={provider_cfg.resolved_model()} "
        f"img={ablation.image_width}x{ablation.image_height} monitor={args.monitor} dry_run={args.dry_run} voice={args.voice} "
        f"log={logger.log_path} traces={logger.trace_path}"
    )
    wu = await agent.start()
    print(f"[SEABED DESKTOP] Connection pool warm in {wu:.0f}ms")

    stop_ev = asyncio.Event()
    bg_obs = BackgroundScreenObserver(agent, monitor_index=args.monitor, fps=args.fps)
    bg_obs.start()
    await asyncio.gather(
        asyncio.to_thread(bg_obs.wait_first_frame, 2.0),
        os_slot.refresh(),
        return_exceptions=True,
    )

    try:
        if args.voice:
            await _run_voice_loop(agent, planner, logger, provider_cfg, args)
            return

        if args.once:
            now_ns = time.perf_counter_ns()
            await _run_instruction(planner, logger, provider_cfg, args.once, 1, t_last_speech_ns=now_ns, t_vad_end_ns=now_ns)
            return

        print("Type an instruction and press Enter (commands: 'clear', 'quit'):")
        idx = 1
        while True:
            try:
                line = await asyncio.to_thread(input, "\nseabed> ")
            except (EOFError, KeyboardInterrupt):
                break
            cmd = line.strip()
            if not cmd:
                continue
            if cmd.lower() in ("quit", "exit", "q"):
                break
            if cmd.lower() == "clear":
                agent.client.clear_history()
                print("  [Cleared action history]")
                continue
            now_ns = time.perf_counter_ns()
            await _run_instruction(planner, logger, provider_cfg, cmd, idx, t_last_speech_ns=now_ns, t_vad_end_ns=now_ns)
            idx += 1
    finally:
        stop_ev.set()
        bg_obs.stop()
        await planner.close()
        await agent.close()
        print("\n" + logger.format_summary(), flush=True)


def _parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Seabed live desktop computer-use agent (text or voice)")
    p.add_argument("--voice", action="store_true", help="Control with live microphone voice")
    p.add_argument("--stt", choices=["auto", "google", "groq", "moonshine", "whisper"], default="auto", help="STT engine (default: auto -> groq if key set else google online)")
    p.add_argument("--lang", default="en-IN", help="Online STT language tag (e.g. en-IN, en-US)")
    p.add_argument("--stt-model", default="base.en", help="faster-whisper model (tiny.en, base.en, small.en)")
    p.add_argument("--stt-arch", choices=["small", "medium"], default="small", help="Moonshine streaming model size")
    p.add_argument("--wake", default="", help="Optional wake word for voice mode (e.g. 'seabed')")
    p.add_argument("--vad-threshold", type=float, default=0.004, help="Minimum speech-band RMS threshold for speech onset")
    p.add_argument("--silence-ms", type=int, default=480, help="Silence duration (ms) to finalize utterance")
    p.add_argument("--bargein-ms", type=int, default=192, help="Sustained speech (ms) required to barge into active command")
    p.add_argument("--echo-guard-ms", type=int, default=220, help="Post-action cooldown (ms) suppressing launch/click echo")
    p.add_argument("--speak", action="store_true", help="Enable local TTS replies for SAY/ASK/QUIT in desktop_cli")
    p.add_argument("--record-audio", action="store_true", help="Deprecated no-op (audio recording is now ON by default)")
    p.add_argument("--no-record-audio", action="store_true", help="Disable saving 16kHz PCM16 mic clips + manifest.jsonl")
    p.add_argument("--speculate", action="store_true", help="Enable opt-in Moonshine speculative LLM pre-dispatch")
    p.add_argument("--no-speculate", action="store_true", help="Deprecated no-op (speculation is now opt-in via --speculate)")
    p.add_argument("--log-dir", default="results/desktop_sessions", help="Directory for per-phase JSONL session logs")
    p.add_argument("--mic-device", type=int, default=-1, help="Input microphone device index (-1 = default)")
    p.add_argument("--list-mics", action="store_true", help="List available microphones and exit")
    p.add_argument("--provider", default="", help="Override CUA_PROVIDER (default: from .env)")
    p.add_argument("--model", default="", help="Override CUA_MODEL (default: from .env)")
    p.add_argument("--monitor", type=int, default=1, help="Monitor index (1 = primary)")
    p.add_argument("--size", type=int, default=768, help="Encoded square JPEG size (e.g. 768 or 512)")
    p.add_argument("--fps", type=float, default=15.0, help="Background desktop capture FPS")
    p.add_argument("--dry-run", action="store_true", help="Preview planned actions without clicking/typing")
    p.add_argument("--once", default="", help="Run a single instruction and exit")
    return p.parse_args()


if __name__ == "__main__":
    try:
        asyncio.run(main_async(_parse_args()))
    except KeyboardInterrupt:
        print("\n[SEABED] Exited.")
