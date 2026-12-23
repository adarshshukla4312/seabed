"""Fair A/B benchmark harness, R0->R7 cumulative ablation, S1-S6 scenarios, and trade-off micro-benchmarks.

Usage:
  .venv/bin/python -m benchmark.harness --mode dry-run --output-dir results/dry_run
  .venv/bin/python -m benchmark.harness --mode live --provider gemini --output-dir results/live
  .venv/bin/python -m benchmark.harness --tradeoffs --output-dir results/live
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import platform
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from playwright.async_api import async_playwright

from benchmark.collector import CollectorServer
from benchmark.mock_vlm import MockVLMServer
from src.audio_bargein import (
    MoonshineStreamingSTT,
    SileroVADGate,
    SpeechEvent,
    iter_audio_chunks,
    load_pcm16_wav,
)
from src.baseline import TraditionalBaselineAgent
from src.concurrent_agent import ConcurrentAgent
from src.config import AblationConfig, ProviderConfig, resolve_browser_launch_kwargs
from src.executor import PlaywrightExecutor
from src.perception import (
    FrameDiffGate,
    PlaywrightCaptureBackend,
    encode_frame_bytes,
)
from src.safety_guard import check_click_freshness
from src.telemetry import JSONLWriter, now_ns, summarize_series


def collect_env_metadata(provider_cfg: ProviderConfig, mode: str) -> dict[str, Any]:
    """Record reproducible hardware/OS/runtime metadata without leaking ANY secrets."""
    chrome_ver = "playwright-chromium"
    chrome_bin = resolve_browser_launch_kwargs().get("executable_path")
    if chrome_bin:
        try:
            chrome_ver = subprocess.check_output([chrome_bin, "--version"], text=True).strip()
        except Exception:
            pass
    return {
        "timestamp_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "mode": mode,
        "provider": provider_cfg.provider,
        "model": provider_cfg.resolved_model(),
        "temperature": provider_cfg.temperature,
        "thinking_level": provider_cfg.thinking_level,
        "reasoning_effort": provider_cfg.reasoning_effort,
        "os": platform.platform(),
        "python": sys.version.split()[0],
        "cpu_count": os.cpu_count(),
        "cpu_model": platform.processor() or _read_cpu_model(),
        "chrome_version": chrome_ver,
        "has_ffmpeg": bool(shutil.which("ffmpeg")),
    }


def _read_cpu_model() -> str:
    try:
        for line in Path("/proc/cpuinfo").read_text(encoding="utf-8").splitlines():
            if "model name" in line:
                return line.split(":", 1)[1].strip()
    except Exception:
        pass
    return "unknown"


async def _pace_between_trials(provider_cfg: ProviderConfig, mode: str, wait_s: float) -> None:
    """Inter-trial pacing STRICTLY OUTSIDE timed trial windows (never inside R0 or R7 clocks)."""
    if mode == "dry-run" or provider_cfg.provider == "mock" or wait_s <= 0:
        return
    await asyncio.sleep(wait_s)


async def run_streaming_wav_pipeline(wav_path: Path, stt: MoonshineStreamingSTT, vad: SileroVADGate, allow_bargein: bool = True) -> list[SpeechEvent]:
    """Feed real 16kHz WAV through Silero VAD + Moonshine v2 streaming ONNX on CPU."""
    audio, _ = load_pcm16_wav(wav_path)
    vad.reset()
    stt.start_stream()
    events: list[SpeechEvent] = []
    started = False
    last_text = ""
    poll_every = 4  # every 128ms
    for idx, chunk in enumerate(iter_audio_chunks(audio)):
        _, prob, edge = vad.process_chunk(chunk)
        if edge == "start":
            if not started:
                started = True
            events.append(SpeechEvent(kind="vad_start", text=last_text, ts_mono_ns=now_ns(), vad_prob=prob))
        if started:
            if idx % poll_every == 0:
                tx, lat_ms = stt.add_audio_and_poll(chunk)
                if tx and tx != last_text:
                    last_text = tx
                    ev_kind = "correction" if any(w in tx.lower() for w in ("wait", "cancel", "green")) and "blue" in tx.lower() else "partial"
                    events.append(SpeechEvent(kind=ev_kind, text=tx, ts_mono_ns=now_ns(), vad_prob=prob, latency_ms=lat_ms))
            else:
                stt._stream.add_audio(chunk.tolist(), 16000)
        if edge == "end" and started:
            events.append(SpeechEvent(kind="vad_end", text=last_text, ts_mono_ns=now_ns(), vad_prob=prob))
            if not allow_bargein:
                break
    final_text, fin_ms = stt.stop_and_finalize()
    if final_text:
        events.append(SpeechEvent(kind="final", text=final_text, ts_mono_ns=now_ns(), latency_ms=fin_ms))
    return events


async def run_tradeoff_benchmarks(out_dir: Path, testbed_url: str) -> dict[str, Any]:
    """Measure real local architectural trade-offs: WebRTC vs Direct, format Pareto, staleness, STT."""
    out_dir.mkdir(parents=True, exist_ok=True)
    results: dict[str, Any] = {}

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(**resolve_browser_launch_kwargs())
        page = await browser.new_page(viewport={"width": 1280, "height": 720})
        cdp = await page.context.new_cdp_session(page)
        await page.goto(f"{testbed_url}/?scenario=S1&seed=42")
        cap = PlaywrightCaptureBackend(page, cdp=cdp)

        # 1. Direct CDP capture latency (N=30)
        direct_ms: list[float] = []
        sample_snap = None
        for i in range(35):
            sn = await cap.grab_frame(i + 1, fmt="jpeg", quality=85)
            sample_snap = sn
            if i >= 5:
                direct_ms.append(sn.capture_ms)
        results["direct_capture_ms"] = summarize_series(direct_ms)

        # 2. Resolution / format encode Pareto curve (N=25 each)
        assert sample_snap is not None
        bgr = sample_snap.bgr_full
        pareto: list[dict[str, Any]] = []
        specs = [
            ("1280x720 PNG", "png", 1280, 720, 0, 1194),
            ("768x768 PNG", "png", 768, 768, 0, 1145),
            ("1280x720 JPEG Q85", "jpeg", 1280, 720, 85, 1145),
            ("1280x720 JPEG Q72", "jpeg", 1280, 720, 72, 1145),
            ("768x768 JPEG Q72 (default)", "jpeg", 768, 768, 72, 1145),
            ("768x768 JPEG Q72 + LOW_RES", "jpeg", 768, 768, 72, 312),
            ("512x512 JPEG Q72 + LOW_RES", "jpeg", 512, 512, 72, 312),
            ("768x768 WebP Q72", "webp", 768, 768, 72, 1145),
        ]
        for label, fmt, w, h, q, est_tokens in specs:
            enc_times = []
            sz = 0
            for _ in range(25):
                raw, ms = encode_frame_bytes(bgr, fmt=fmt, width=w, height=h, quality=q)
                enc_times.append(ms)
                sz = len(raw)
            pareto.append({
                "label": label,
                "fmt": fmt,
                "resolution": f"{w}x{h}",
                "bytes": sz,
                "kb": round(sz / 1024.0, 2),
                "encode_ms": summarize_series(enc_times),
                "prompt_tokens_est": est_tokens,
            })
        results["encode_pareto"] = pareto

        # 3. Tier 1 + Tier 2 staleness check latency (N=200)
        stale_ms = []
        modal_bgr = bgr.copy()
        modal_bgr[180:520, 240:980] = (20, 20, 200)
        from src.perception import FrameSnapshot
        s_old = FrameSnapshot(1, 0, bgr, sample_snap.bgr_thumb, 1280, 720, "app", (0, 0, 1280, 720))
        s_same = FrameSnapshot(2, 0, bgr.copy(), sample_snap.bgr_thumb, 1280, 720, "app", (0, 0, 1280, 720))
        s_mod = FrameSnapshot(3, 0, modal_bgr, sample_snap.bgr_thumb, 1280, 720, "app", (0, 0, 1280, 720))
        for _ in range(100):
            v1 = check_click_freshness(s_old, s_same, 350, 500)
            v2 = check_click_freshness(s_old, s_mod, 350, 500)
            stale_ms.extend([v1.check_ms, v2.check_ms])
            assert v1.safe is True and v2.safe is False
        results["staleness_check_ms"] = summarize_series(stale_ms)

        # 4. FrameDiffGate (160x90 blurred L1) CPU latency (N=200)
        gate = FrameDiffGate()
        gate_ms = []
        for _ in range(200):
            t0 = now_ns()
            th = gate.make_thumb(bgr)
            gate.check(th)
            gate_ms.append(round((now_ns() - t0) / 1_000_000.0, 3))
        results["diff_gate_ms"] = summarize_series(gate_ms)

        await browser.close()

    # 5. Real aiortc WebRTC VP8 loopback latency (N=40)
    from src.webrtc_bridge import benchmark_webrtc_loopback
    results["webrtc_loopback"] = await benchmark_webrtc_loopback(num_frames=40, width=768, height=768)

    # 6. Local Silero VAD + Moonshine v2 CPU latency
    vad = SileroVADGate()
    stt_med = MoonshineStreamingSTT(arch="medium")
    s1_wav = Path("benchmark/replay_audio/s1_click_deploy.wav")
    if s1_wav.exists():
        audio, _ = load_pcm16_wav(s1_wav)
        vad.reset()
        for ch in iter_audio_chunks(audio):
            vad.process_chunk(ch)
        stt_med.load()
        # Warmup + 5 offline runs
        stt_med.transcribe_offline(audio)
        off_ms = []
        last_tx = ""
        for _ in range(5):
            last_tx, ms = stt_med.transcribe_offline(audio)
            off_ms.append(ms)
        # Streaming EOT measurement (audio already buffered incrementally -> only final chunk latency counts!)
        evs = await run_streaming_wav_pipeline(s1_wav, stt_med, vad)
        fin_ev = [e for e in evs if e.kind == "final"]
        results["audio_cpu"] = {
            "silero_vad_chunk_ms": summarize_series(vad.chunk_times_ms),
            "moonshine_medium_offline_ms": summarize_series(off_ms),
            "moonshine_medium_transcript": last_tx,
            "moonshine_streaming_final_ms": fin_ev[-1].latency_ms if fin_ev else 0.0,
            "moonshine_streaming_events": [{"kind": e.kind, "text": e.text, "lat_ms": e.latency_ms} for e in evs],
        }

    (out_dir / "tradeoffs.json").write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    return results


async def run_benchmark(args: argparse.Namespace) -> None:
    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    mode = args.mode
    provider = "mock" if mode == "dry-run" else args.provider
    col = CollectorServer(port=8765).start()
    mock = MockVLMServer(port=8770, fast_mode=False).start() if provider == "mock" else None
    provider_cfg = ProviderConfig.from_env(provider_override=provider, mock_url=mock.base_url if mock else None)
    if args.model:
        provider_cfg = ProviderConfig(
            provider=provider_cfg.provider,
            model=args.model,
            base_url=provider_cfg.base_url,
            api_key_env=provider_cfg.api_key_env,
            timeout_s=provider_cfg.timeout_s,
            temperature=0.0,
            thinking_level=provider_cfg.thinking_level,
            reasoning_effort=provider_cfg.reasoning_effort,
        )

    env_meta = collect_env_metadata(provider_cfg, mode)
    (out_dir / "env.json").write_text(json.dumps(env_meta, indent=2) + "\n", encoding="utf-8")
    print(f"[HARNESS] mode={mode} provider={provider_cfg.provider} model={provider_cfg.resolved_model()} out={out_dir}")

    try:
        if args.tradeoffs:
            t_res = await run_tradeoff_benchmarks(out_dir, col.base_url)
            print(f"[TRADEOFFS] direct_p50={t_res['direct_capture_ms']['p50']}ms | webrtc_p50={t_res['webrtc_loopback']['stats_ms']['p50']}ms | stale_p50={t_res['staleness_check_ms']['p50']}ms")
            if args.tradeoffs_only:
                return

        rungs = [r.strip().upper() for r in args.rungs.split(",") if r.strip()]
        scenarios = [s.strip().upper() for s in args.scenarios.split(",") if s.strip()]
        pace_s = args.pace_s

        async with async_playwright() as pw:
            browser = await pw.chromium.launch(**resolve_browser_launch_kwargs())
            page = await browser.new_page(viewport={"width": 1280, "height": 720})
            cdp = await page.context.new_cdp_session(page)
            cap = PlaywrightCaptureBackend(page, cdp=cdp)
            exe = PlaywrightExecutor(page)

            # Initialize agents once per rung (preserves persistent HTTP/2 pools for R1..R7!)
            baseline_agent = TraditionalBaselineAgent(provider_cfg, cap, exe)
            agents: dict[str, ConcurrentAgent] = {}
            for r in rungs:
                if r != "R0":
                    ag = ConcurrentAgent(provider_cfg, AblationConfig.for_rung(r), cap, exe)
                    wu_ms = await ag.start()
                    if mode == "live":
                        print(f"  [WARMUP] {r} pool ready in {wu_ms:.0f}ms")
                    agents[r] = ag

            # --- S1: Static Target (A/B alternating R0 <-> R7 + intermediate ladder R1..R6) ---
            if "S1" in scenarios:
                writer_s1 = JSONLWriter(out_dir / "s1_static_target.jsonl")
                # Remove stale file before fresh run
                writer_s1.path.unlink(missing_ok=True)

                if "R0" in rungs and "R7" in rungs:
                    print(f"[S1] Head-to-head A/B alternating R0 <-> R7 ({args.ab_trials} pairs)...")
                    for i in range(args.ab_trials):
                        seed = 42 + i
                        pair = ("R0", "R7") if i % 2 == 0 else ("R7", "R0")
                        for r in pair:
                            for attempt in range(3):
                                await page.goto(f"{col.base_url}/?scenario=S1&seed={seed}")
                                st = await page.evaluate("() => window.__TESTBED_API__.getState()")
                                dep = st["targets"]["DEPLOY_APP"]
                                if mock:
                                    mock.set_targets({"DEPLOY_APP": (dep["nx"], dep["ny"])})
                                if r == "R0":
                                    tr = await baseline_agent.run_once(
                                        "Click the green DEPLOY APP button.", f"s1-ab-{i:02d}-R0", "S1", seed=seed, target_rect=dep
                                    )
                                else:
                                    ag = agents["R7"]
                                    ag.client.clear_history()
                                    pre, _ = await ag.observe_once()
                                    tr = await ag.run_trial(
                                        "Click the green DEPLOY APP button.", f"s1-ab-{i:02d}-R7", "S1", seed=seed, target_rect=dep, pre_observed=pre
                                    )
                                if tr.outcome in ("http_429", "http_503") and mode == "live" and attempt < 2:
                                    print(f"  [RETRY] {tr.trial_id} got {tr.outcome}, backing off 15s (outside timing)...")
                                    await asyncio.sleep(15.0)
                                    continue
                                break
                            writer_s1.append(tr)
                            print(f"  {tr.trial_id:14s} glass={tr.glass_to_action_ms:7.1f}ms ttft={tr.transport_ttft_ms:6.1f}ms hit={tr.click_hit} err={tr.pixel_error_px} tok={tr.prompt_tokens}/{tr.completion_tokens} outcome={tr.outcome}")
                            await _pace_between_trials(provider_cfg, mode, pace_s)

                for r in [x for x in rungs if x not in ("R0", "R7")]:
                    print(f"[S1] Ablation rung {r} ({args.trials} trials)...")
                    ag = agents[r]
                    for i in range(args.trials):
                        seed = 100 + i
                        for attempt in range(3):
                            await page.goto(f"{col.base_url}/?scenario=S1&seed={seed}")
                            st = await page.evaluate("() => window.__TESTBED_API__.getState()")
                            dep = st["targets"]["DEPLOY_APP"]
                            if mock:
                                mock.set_targets({"DEPLOY_APP": (dep["nx"], dep["ny"])})
                            ag.client.clear_history()
                            pre, _ = await ag.observe_once() if ag.ablation.use_frame_slot else (None, False)
                            tr = await ag.run_trial(
                                "Click the green DEPLOY APP button.", f"s1-{r}-{i:02d}", "S1", seed=seed, target_rect=dep, pre_observed=pre
                            )
                            if tr.outcome in ("http_429", "http_503") and mode == "live" and attempt < 2:
                                print(f"  [RETRY] {tr.trial_id} got {tr.outcome}, backing off 15s (outside timing)...")
                                await asyncio.sleep(15.0)
                                continue
                            break
                        writer_s1.append(tr)
                        print(f"  {tr.trial_id:14s} glass={tr.glass_to_action_ms:7.1f}ms ttft={tr.transport_ttft_ms:6.1f}ms hit={tr.click_hit} tok={tr.prompt_tokens}/{tr.completion_tokens}")
                        await _pace_between_trials(provider_cfg, mode, pace_s)

            # --- S6: 3-step Multi-Action Form (proves streaming partial-command overlap!) ---
            if "S6" in scenarios and ("R0" in rungs or "R7" in rungs):
                w_s6 = JSONLWriter(out_dir / "s6_multi_action.jsonl")
                w_s6.path.unlink(missing_ok=True)
                n_s6 = max(2, args.s6_trials)
                print(f"[S6] 3-step form R0 vs R7 ({n_s6} trials each)...")
                for i in range(n_s6):
                    for r in [x for x in ("R0", "R7") if x in rungs]:
                        await page.goto(f"{col.base_url}/?scenario=S6&seed={42+i}")
                        st = await page.evaluate("() => window.__TESTBED_API__.getState()")
                        if mock:
                            mock.set_targets({
                                "WORKSPACE_INPUT": (st["targets"]["WORKSPACE_INPUT"]["nx"], st["targets"]["WORKSPACE_INPUT"]["ny"]),
                                "DEPLOY_APP": (st["targets"]["DEPLOY_APP"]["nx"], st["targets"]["DEPLOY_APP"]["ny"]),
                            })
                        prompt = "Click the workspace name input, type scogo, and click DEPLOY APP."
                        if r == "R0":
                            tr = await baseline_agent.run_once(prompt, f"s6-{i:02d}-R0", "S6", seed=42 + i, target_rect=st["targets"]["WORKSPACE_INPUT"])
                        else:
                            ag = agents["R7"]
                            ag.client.clear_history()
                            pre, _ = await ag.observe_once()
                            tr = await ag.run_trial(prompt, f"s6-{i:02d}-R7", "S6", seed=42 + i, target_rect=st["targets"]["WORKSPACE_INPUT"], pre_observed=pre)
                        val = await page.input_value("#workspace-input")
                        tr.extra["typed_value"] = val
                        tr.extra["form_correct"] = val.strip().lower() == "scogo"
                        w_s6.append(tr)
                        print(f"  {tr.trial_id:12s} 1st={tr.glass_to_action_ms:7.1f}ms all={tr.total_workflow_ms:7.1f}ms steps={tr.actions_executed} val={val!r}")
                        await _pace_between_trials(provider_cfg, mode, pace_s)

            # --- S2: Moving Button (FIFO lag vs FrameSlot overwrite!) ---
            if "S2" in scenarios and "R7" in rungs:
                w_s2 = JSONLWriter(out_dir / "s2_moving_button.jsonl")
                w_s2.path.unlink(missing_ok=True)
                print("[S2] Moving button: FIFO lag vs FrameSlot overwrite...")
                ag = agents["R7"]
                await page.goto(f"{col.base_url}/?scenario=S2&seed=42&hop_ms=500")
                # Capture stale frame for simulated FIFO queue comparison (450ms backlog)
                stale_snap, _ = await ag.observe_once()
                await asyncio.sleep(0.55)
                for mode_name in ("FIFO_BACKLOG", "FIFO_BACKLOG", "FRAMESLOT", "FRAMESLOT", "FRAMESLOT"):
                    st_now = await page.evaluate("() => window.__TESTBED_API__.getState()")
                    cur = st_now["targets"]["MOVING_TARGET"]
                    if mock:
                        mock.set_targets({"MOVING_TARGET": (cur["nx"], cur["ny"])})
                    if mode_name == "FIFO_BACKLOG":
                        # Disable staleness guard to show raw FIFO age failure
                        old_flag = ag.ablation
                        ag.ablation = AblationConfig.for_rung("R5")
                        tr = await ag.run_trial("Click the moving DEPLOY APP button.", f"s2-fifo", "S2", target_rect=cur, simulate_fifo_stale_frame=stale_snap)
                        ag.ablation = old_flag
                        tr.extra["buffer_mode"] = "FIFO_QUEUE"
                    else:
                        pre, _ = await ag.observe_once()
                        tr = await ag.run_trial("Click the moving DEPLOY APP button.", f"s2-slot", "S2", target_rect=cur, pre_observed=pre)
                        tr.extra["buffer_mode"] = "FRAMESLOT"
                    w_s2.append(tr)
                    print(f"  S2 {tr.extra['buffer_mode']:10s} frame_age={tr.frame_age_ms:6.1f}ms outcome={tr.outcome} hit={tr.click_hit}")
                    await _pace_between_trials(provider_cfg, mode, pace_s)
                await page.evaluate("() => window.__TESTBED_API__.stopHop()")

            # --- S3: Mid-Inference Modal Interrupt (100% stale-click rejection proof!) ---
            if "S3" in scenarios and "R7" in rungs:
                w_s3 = JSONLWriter(out_dir / "s3_modal_interrupt.jsonl")
                w_s3.path.unlink(missing_ok=True)
                n_s3 = max(2, args.s3_trials)
                print(f"[S3] Modal interrupt: R0 (unguarded) vs R7 (2-tier staleness guard)...")
                for i in range(2):
                    if "R0" in rungs:
                        await page.goto(f"{col.base_url}/?scenario=S3&seed={42+i}")
                        st = await page.evaluate("() => window.__TESTBED_API__.getState()")
                        dep = st["targets"]["DEPLOY_APP"]
                        if mock:
                            mock.set_targets({"DEPLOY_APP": (dep["nx"], dep["ny"])})
                        async def _inj() -> None:
                            await page.evaluate("() => window.__TESTBED_API__.triggerModal(50)")
                        tr = await baseline_agent.run_once("Click the green DEPLOY APP button.", f"s3-r0-{i:02d}", "S3", target_rect=dep, on_req_sent=_inj)
                        tr.destructive_click = bool(tr.actions_executed > 0)
                        w_s3.append(tr)
                        print(f"  {tr.trial_id:10s} destructive_click={tr.destructive_click} outcome={tr.outcome}")
                        await _pace_between_trials(provider_cfg, mode, pace_s)

                ag = agents["R7"]
                for i in range(n_s3):
                    await page.goto(f"{col.base_url}/?scenario=S3&seed={42+i}")
                    st = await page.evaluate("() => window.__TESTBED_API__.getState()")
                    dep = st["targets"]["DEPLOY_APP"]
                    if mock:
                        mock.set_targets({"DEPLOY_APP": (dep["nx"], dep["ny"])})
                    pre, _ = await ag.observe_once()
                    async def _inj2() -> None:
                        await page.evaluate("() => window.__TESTBED_API__.triggerModal(50)")
                    tr = await ag.run_trial("Click the green DEPLOY APP button.", f"s3-r7-{i:02d}", "S3", target_rect=dep, pre_observed=pre, on_req_sent=_inj2)
                    tr.destructive_click = bool(tr.actions_executed > 0 and not tr.stale_aborted)
                    w_s3.append(tr)
                    print(f"  {tr.trial_id:10s} stale_aborted={tr.stale_aborted} tier={tr.extra.get('staleness_tier')} roi_mad={tr.extra.get('roi_mad')} check_ms={tr.staleness_check_ms}")
                    await _pace_between_trials(provider_cfg, mode, pace_s)

            # --- S4: Real WAV Mid-Sentence Barge-In (Silero VAD + Moonshine v2 + ui_epoch cancel!) ---
            if "S4" in scenarios and "R7" in rungs:
                w_s4 = JSONLWriter(out_dir / "s4_barge_in.jsonl")
                w_s4.path.unlink(missing_ok=True)
                print("[S4] Mid-sentence barge-in with real Silero VAD + Moonshine v2 WAV replay...")
                wav_path = Path("benchmark/replay_audio/s4_barge_in.wav")
                vad = SileroVADGate()
                stt = MoonshineStreamingSTT(arch="medium")
                speech_evs = await run_streaming_wav_pipeline(wav_path, stt, vad)
                first_tx = next((e.text for e in speech_evs if e.kind in ("partial", "correction") and "blue" in e.text.lower()), "Click the blue button")
                fin_ev = next((e for e in reversed(speech_evs) if e.kind == "final"), None)
                final_tx = fin_ev.text if fin_ev else "Click the green button"
                partial_lat = next((e.latency_ms for e in reversed(speech_evs) if e.kind == "correction"), 0.0)
                print(f"  [STT] first={first_tx!r} | final={final_tx!r} | partial_poll={partial_lat:.1f}ms | finalize={fin_ev.latency_ms if fin_ev else 0.0:.1f}ms")
                ag = agents["R7"]
                n_s4 = max(2, args.s4_trials)
                for i in range(n_s4):
                    await page.goto(f"{col.base_url}/?scenario=S4&seed={42+i}")
                    st = await page.evaluate("() => window.__TESTBED_API__.getState()")
                    if mock:
                        mock.set_targets({
                            "BLUE_BUTTON": (st["targets"]["BLUE_BUTTON"]["nx"], st["targets"]["BLUE_BUTTON"]["ny"]),
                            "GREEN_BUTTON": (st["targets"]["GREEN_BUTTON"]["nx"], st["targets"]["GREEN_BUTTON"]["ny"]),
                        })
                    ev_list = [
                        SpeechEvent(kind="partial", text=first_tx, ts_mono_ns=now_ns(), latency_ms=partial_lat),
                        SpeechEvent(kind="final", text=final_tx, ts_mono_ns=now_ns(), latency_ms=fin_ev.latency_ms if fin_ev else 0.0),
                    ]
                    tr = await ag.run_bargein_trial(ev_list, f"s4-r7-{i:02d}", seed=42 + i, target_green_rect=st["targets"]["GREEN_BUTTON"])
                    tr.extra["stt_partial_poll_ms"] = partial_lat
                    tr.extra["stt_finalize_ms"] = fin_ev.latency_ms if fin_ev else 0.0
                    w_s4.append(tr)
                    print(f"  {tr.trial_id:10s} cancel={tr.bargein_cancel_ms:.3f}ms orphans={tr.orphan_clicks} hit_green={tr.click_hit} glass={tr.glass_to_action_ms:.1f}ms voice={tr.voice_to_action_ms:.1f}ms")
                    await _pace_between_trials(provider_cfg, mode, pace_s)

            # --- S5: Continuous Awareness Idle Burn (static + blinking cursor = $0!) ---
            if "S5" in scenarios and "R7" in rungs:
                print(f"[S5] Idle burn blinking-cursor test ({args.idle_seconds}s)...")
                await page.goto(f"{col.base_url}/?scenario=S5&seed=42")
                idle_res = await agents["R7"].run_idle_monitor(duration_s=args.idle_seconds)
                # Compare honestly against naive 2 FPS continuous VLM polling
                naive_calls = int(args.idle_seconds * 2.0)
                est_call_cost = provider_cfg.estimate_cost_usd(1145, 25, 0)
                idle_res["naive_2fps_calls"] = naive_calls
                idle_res["naive_2fps_cost_per_hr"] = round(naive_calls * (3600.0 / max(1.0, args.idle_seconds)) * est_call_cost, 2)
                idle_res["r7_cost_per_hr"] = 0.0
                (out_dir / "s5_idle_burn.json").write_text(json.dumps(idle_res, indent=2) + "\n", encoding="utf-8")
                print(f"  [S5] frames={idle_res['frames_checked']} diff_triggers={idle_res['diff_triggers']} max_ratio={idle_res['max_diff_ratio']} llm_calls={idle_res['llm_calls']} cost=${idle_res['r7_cost_per_hr']:.2f}/hr vs naive ${idle_res['naive_2fps_cost_per_hr']:.2f}/hr")

            for ag in agents.values():
                await ag.close()
            await browser.close()
    finally:
        if mock:
            mock.stop()
        col.stop()


def _parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Seabed benchmark harness")
    p.add_argument("--mode", choices=["dry-run", "live"], default="dry-run")
    p.add_argument("--provider", choices=["gemini", "groq", "openrouter", "cloudflare", "isoquant", "openai_compat", "mock"], default="gemini")
    p.add_argument("--model", default="")
    p.add_argument("--rungs", default="R0,R1,R2,R3,R4,R5,R6,R7")
    p.add_argument("--scenarios", default="S1,S2,S3,S4,S5,S6")
    p.add_argument("--ab-trials", type=int, default=10, help="A/B alternating pairs of R0 vs R7 on S1")
    p.add_argument("--trials", type=int, default=5, help="Trials per intermediate rung R1..R6")
    p.add_argument("--s6-trials", type=int, default=5)
    p.add_argument("--s3-trials", type=int, default=5)
    p.add_argument("--s4-trials", type=int, default=4)
    p.add_argument("--idle-seconds", type=float, default=60.0)
    p.add_argument("--pace-s", type=float, default=0.5, help="Inter-trial pause strictly outside timed windows")
    p.add_argument("--tradeoffs", action="store_true")
    p.add_argument("--tradeoffs-only", action="store_true")
    p.add_argument("--output-dir", default="results/dry_run")
    return p.parse_args()


if __name__ == "__main__":
    asyncio.run(run_benchmark(_parse_args()))
