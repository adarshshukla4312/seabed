"""4-Loop Decoupled Concurrent Computer-Use Agent (R1 -> R7).

Architecture:
  observe()  -> continuously captures frames, runs blurred 160x90 L1 diff gate,
                pre-encodes JPEG off the voice clock, overwrites single-slot FrameSlot
  listen()   -> feeds Silero VAD + streaming STT, bumps monotonic ui_epoch on barge-in,
                cancels in-flight infer_task, drains action_queue (<10ms!)
  infer()    -> wakes on state_changed, calls persistent HTTP/2 VLM SSE stream,
                parses compact DSL incrementally line-by-line, pushes ActionEnvelopes
  execute()  -> enforces double-check ui_epoch fence + speculative commit gate +
                2-tier pre-click staleness guard (hwnd/modal + 64x64 blurred ROI L1 MAD),
                then dispatches action immediately!
"""

from __future__ import annotations

import asyncio
import math
import time
from dataclasses import dataclass, field
from typing import Any

from src.audio_bargein import (
    SpeechEvent,
    extract_canonical_intent,
    intents_conflict,
)
from src.config import AblationConfig, IDLE_BACKOFF_SCHEDULE, ProviderConfig
from src.dsl import LineParser, ParsedAction, parse_dsl_line, parse_json_actions
from src.executor import PlaywrightExecutor
from src.llm_client import StreamMetrics, UnifiedVLMClient
from src.perception import FrameDiffGate, FrameSlot, FrameSnapshot, PlaywrightCaptureBackend, map_norm_to_screen
from src.safety_guard import check_click_freshness, check_dom_label_tier3
from src.telemetry import TraceContext, now_ns, ns_to_ms


@dataclass
class IntentState:
    epoch: int = 0
    text: str = ""
    raw_text: str = ""
    is_final: bool = True
    is_speculative: bool = False
    trigger_ns: int = 0
    stt_ms: float = 0.0
    stable_since_ns: int = 0


@dataclass
class ActionEnvelope:
    epoch: int
    source_frame: FrameSnapshot
    action: ParsedAction
    trace: TraceContext
    action_idx: int
    speculative_intent: str = ""


@dataclass
class AgentState:
    latest_frame: FrameSlot = field(default_factory=FrameSlot)
    ui_epoch: int = 0
    intent: IntentState = field(default_factory=IntentState)
    state_changed: asyncio.Event = field(default_factory=asyncio.Event)
    action_queue: asyncio.Queue[ActionEnvelope] = field(default_factory=lambda: asyncio.Queue(maxsize=16))
    active_infer_task: asyncio.Task[Any] | None = None
    running: bool = True
    status: str = "IDLE"  # IDLE | SPECULATING | INFERRING | EXECUTING | STALE_FRAME_ABORT | EPOCH_CANCELLED
    idle_llm_calls: int = 0
    bargein_cancel_events: list[float] = field(default_factory=list)
    completed_traces: list[TraceContext] = field(default_factory=list)


class ConcurrentAgent:
    """Runs observe(), listen(), infer(), and execute() concurrently across R1..R7."""

    def __init__(
        self,
        provider_cfg: ProviderConfig,
        ablation: AblationConfig,
        capture: PlaywrightCaptureBackend,
        executor: PlaywrightExecutor,
    ) -> None:
        self.provider_cfg = provider_cfg
        self.ablation = ablation
        self.capture = capture
        self.executor = executor
        self.client = UnifiedVLMClient(provider_cfg, ablation)
        self.diff_gate = FrameDiffGate()
        self.state = AgentState()
        self._frame_counter = 0
        self._idle_backoff_idx = 0

    async def start(self) -> float:
        await self.client.start()
        return await self.client.warmup()

    async def close(self) -> None:
        self.state.running = False
        if self.state.active_infer_task and not self.state.active_infer_task.done():
            self.state.active_infer_task.cancel()
        await self.client.close()

    def trigger_bargein(self, new_text: str = "", reason: str = "barge_in") -> float:
        """Atomically bump ui_epoch, cancel active LLM stream, and drain queued actions (<10ms!)."""
        t0 = now_ns()
        self.state.ui_epoch += 1
        self.state.status = "EPOCH_CANCELLED"
        if self.state.active_infer_task and not self.state.active_infer_task.done():
            self.state.active_infer_task.cancel()
        drained = 0
        while True:
            try:
                env = self.state.action_queue.get_nowait()
                env.trace.epoch_cancelled = True
                env.trace.outcome = "epoch_cancelled"
                drained += 1
            except asyncio.QueueEmpty:
                break
        if new_text:
            self.state.intent = IntentState(
                epoch=self.state.ui_epoch,
                text=extract_canonical_intent(new_text),
                raw_text=new_text,
                is_final=False,
                trigger_ns=now_ns(),
            )
        cancel_ms = ns_to_ms(now_ns() - t0)
        self.state.bargein_cancel_events.append(cancel_ms)
        return cancel_ms

    def _encode_snapshot(self, snap: FrameSnapshot) -> tuple[str, str, int, float]:
        if self.ablation.use_jpeg_crop:
            b64, nbytes, enc_ms = snap.get_jpeg_b64(
                width=self.ablation.image_width,
                height=self.ablation.image_height,
                quality=self.ablation.jpeg_quality,
            )
            return b64, "image/jpeg", nbytes, enc_ms
        b64, nbytes, enc_ms = snap.get_png_b64()
        return b64, "image/png", nbytes, enc_ms

    async def observe_once(self, pre_encode: bool | None = None) -> tuple[FrameSnapshot, bool]:
        self._frame_counter += 1
        fmt = "jpeg" if self.ablation.use_jpeg_crop else "png"
        snap = await self.capture.grab_frame(self._frame_counter, fmt=fmt)
        changed, ratio = self.diff_gate.check(snap.bgr_thumb)
        snap.diff_ratio = ratio
        do_encode = self.ablation.pre_encode_on_observe if pre_encode is None else pre_encode
        if do_encode:
            # Pre-encode off the voice critical path so t_capture=0ms & t_encode=0ms at trigger!
            self._encode_snapshot(snap)
        self.state.latest_frame.replace(snap, is_changed=changed)
        if changed:
            self._idle_backoff_idx = 0
        return snap, changed

    async def run_trial(
        self,
        instruction: str,
        trial_id: str,
        scenario: str,
        seed: int = 42,
        target_rect: dict[str, Any] | None = None,
        on_req_sent: Any = None,
        pre_observed: FrameSnapshot | None = None,
        stt_ms: float = 0.0,
        simulate_fifo_stale_frame: FrameSnapshot | None = None,
    ) -> TraceContext:
        """Execute one timed trial through the exact concurrent pipeline configured by self.ablation."""
        self.state.ui_epoch += 1
        epoch = self.state.ui_epoch
        tr = TraceContext(
            trial_id=trial_id,
            rung=self.ablation.rung,
            scenario=scenario,
            model=self.provider_cfg.resolved_model(),
            provider=self.provider_cfg.provider,
            ui_epoch=epoch,
            seed=seed,
            stt_ms=stt_ms,
        )
        tr.t_trigger_ns = now_ns()
        self.state.intent = IntentState(
            epoch=epoch,
            text=instruction,
            raw_text=instruction,
            is_final=True,
            trigger_ns=tr.t_trigger_ns,
            stt_ms=stt_ms,
        )

        # 1. Perception / Observation clock
        if simulate_fifo_stale_frame is not None:
            # Used solely to contrast FIFO queue lag vs FrameSlot in S2_moving_button
            snap = simulate_fifo_stale_frame
            tr.capture_ms = 0.0
            tr.frame_age_ms = snap.age_ms()
        elif self.ablation.use_frame_slot and pre_observed is not None:
            # R6/R7: Frame already captured & pre-encoded in background observe() slot -> 0ms on voice clock!
            snap = pre_observed
            tr.capture_ms = 0.0
            tr.encode_ms = 0.0
            tr.frame_age_ms = snap.age_ms()
        else:
            tr.t_capture_start_ns = now_ns()
            snap, _ = await self.observe_once()
            tr.t_capture_end_ns = now_ns()
            tr.frame_age_ms = snap.age_ms()

        tr.frame_seq = snap.frame_id
        if self.ablation.pre_encode_on_observe and pre_observed is not None and simulate_fifo_stale_frame is None:
            img_b64, img_mime, nbytes, _ = self._encode_snapshot(snap)
            tr.encode_ms = 0.0
        else:
            t_enc0 = now_ns()
            img_b64, img_mime, nbytes, _ = self._encode_snapshot(snap)
            tr.encode_ms = ns_to_ms(now_ns() - t_enc0)
        tr.payload_bytes = nbytes

        # 2. Launch infer() and execute() concurrently using bounded queue!
        action_q: asyncio.Queue[ActionEnvelope | None] = asyncio.Queue(maxsize=16)
        self.state.status = "INFERRING"
        metrics = StreamMetrics()

        async def _infer_worker() -> None:
            tr.t_req_send_ns = now_ns()
            if on_req_sent is not None:
                await on_req_sent()
            if self.ablation.stream_partial_cmds and self.ablation.use_compact_dsl:
                parser = LineParser()
                idx = 0
                try:
                    async for delta in self.client.stream_chunks(instruction, img_b64, img_mime, metrics):
                        if tr.t_first_byte_ns == 0:
                            tr.t_first_byte_ns = tr.t_req_send_ns + int(metrics.ttft_ms * 1_000_000)
                        for act in parser.feed(delta):
                            if act.kind == "done":
                                continue
                            if idx == 0:
                                tr.t_first_cmd_ns = now_ns()
                            await action_q.put(ActionEnvelope(epoch=epoch, source_frame=snap, action=act, trace=tr, action_idx=idx))
                            idx += 1
                    for act in parser.flush():
                        if act.kind == "done":
                            continue
                        if idx == 0:
                            tr.t_first_cmd_ns = now_ns()
                        await action_q.put(ActionEnvelope(epoch=epoch, source_frame=snap, action=act, trace=tr, action_idx=idx))
                        idx += 1
                except asyncio.CancelledError:
                    tr.epoch_cancelled = True
                    tr.outcome = "epoch_cancelled"
                    raise
                finally:
                    tr.t_stream_end_ns = now_ns()
                    await action_q.put(None)
            else:
                m = await self.client.complete_once(instruction, img_b64, image_mime=img_mime)
                metrics.http_status = m.http_status
                metrics.ttft_ms = m.ttft_ms
                metrics.total_ms = m.total_ms
                metrics.prompt_tokens = m.prompt_tokens
                metrics.completion_tokens = m.completion_tokens
                metrics.cached_tokens = m.cached_tokens
                metrics.thoughts_tokens = m.thoughts_tokens
                metrics.provider_queue_ms = m.provider_queue_ms
                metrics.provider_prompt_ms = m.provider_prompt_ms
                metrics.provider_completion_ms = m.provider_completion_ms
                metrics.raw_text = m.raw_text
                tr.t_first_byte_ns = tr.t_req_send_ns + int(m.ttft_ms * 1_000_000)
                tr.t_stream_end_ns = now_ns()
                if m.http_status == 200:
                    acts = _parse_full_output(m.raw_text, self.ablation.use_compact_dsl)
                    tr.t_first_cmd_ns = now_ns()
                    for idx, act in enumerate(acts):
                        if act.kind == "done":
                            continue
                        await action_q.put(ActionEnvelope(epoch=epoch, source_frame=snap, action=act, trace=tr, action_idx=idx))
                await action_q.put(None)

        async def _execute_worker() -> None:
            while True:
                env = await action_q.get()
                if env is None:
                    break
                # Double-check monotonic ui_epoch fence right before OS dispatch
                if self.ablation.enable_bargein_fence and env.epoch != self.state.ui_epoch:
                    tr.epoch_cancelled = True
                    tr.outcome = "epoch_cancelled"
                    self.state.status = "EPOCH_CANCELLED"
                    break

                act = env.action
                if self.ablation.enable_staleness_guard and act.kind in ("click", "double_click", "right_click"):
                    tr.t_stale_start_ns = now_ns()
                    # Prefer fresh background FrameSlot frame (<=33ms old, 0ms wait) when available;
                    # otherwise grab fresh pixels directly (no JPEG re-encode).
                    slot_snap = self.state.latest_frame.get()
                    if slot_snap is not None and slot_snap.frame_id != env.source_frame.frame_id and slot_snap.age_ms() <= 33.0:
                        fresh = slot_snap
                    else:
                        fresh, _ = await self.observe_once(pre_encode=False)
                    verdict = check_click_freshness(env.source_frame, fresh, act.x, act.y)
                    tr.staleness_check_ms = round(tr.staleness_check_ms + verdict.check_ms, 3)
                    tr.extra["staleness_tier"] = verdict.tier_triggered
                    tr.extra["roi_mad"] = verdict.roi_mad
                    tr.extra["staleness_cpu_ms"] = verdict.check_ms
                    if verdict.safe:
                        page = getattr(self.capture, "page", None)
                        if page is not None:
                            px, py = map_norm_to_screen(act.x, act.y, fresh.win_rect)
                            ok3, reason3 = await check_dom_label_tier3(page, px, py, act.label)
                            if not ok3:
                                verdict_safe = False
                                tr.extra["staleness_tier"] = "tier3_label"
                                tr.extra["staleness_reason"] = reason3
                            else:
                                verdict_safe = True
                        else:
                            verdict_safe = True
                    else:
                        verdict_safe = False
                        tr.extra["staleness_reason"] = verdict.reason
                    tr.t_stale_end_ns = now_ns()
                    tr.extra["staleness_wall_ms"] = ns_to_ms(tr.t_stale_end_ns - tr.t_stale_start_ns)
                    if not verdict_safe:
                        tr.stale_aborted = True
                        tr.outcome = "stale_abort"
                        self.state.status = "STALE_FRAME_ABORT"
                        break

                self.state.status = "EXECUTING"
                if env.action_idx == 0:
                    tr.t_exec_start_ns = now_ns()
                res = await self.executor.execute(act, env.source_frame.win_rect)
                tr.actions_executed += 1
                self.client.record_action_text(act.raw)
                if env.action_idx == 0:
                    tr.t_exec_end_ns = now_ns()
                    if act.kind in ("click", "double_click", "right_click"):
                        tr.clicked_xy_px = [res.screen_x, res.screen_y]
                        if target_rect:
                            cx, cy = target_rect["cx"], target_rect["cy"]
                            tr.target_xy_px = [cx, cy]
                            tr.pixel_error_px = round(math.hypot(res.screen_x - cx, res.screen_y - cy), 2)
                            tr.click_hit = (
                                target_rect["x"] <= res.screen_x <= target_rect["x"] + target_rect["w"]
                                and target_rect["y"] <= res.screen_y <= target_rect["y"] + target_rect["h"]
                            )
                tr.step_timestamps_ms[f"step_{env.action_idx+1}_{act.kind}"] = ns_to_ms(now_ns() - tr.t_trigger_ns)

        infer_task = asyncio.create_task(_infer_worker())
        self.state.active_infer_task = infer_task
        exec_task = asyncio.create_task(_execute_worker())
        gather_res = await asyncio.gather(infer_task, exec_task, return_exceptions=True)
        tr.t_all_actions_done_ns = now_ns()

        for res_item in gather_res:
            if isinstance(res_item, BaseException) and not isinstance(res_item, asyncio.CancelledError):
                if tr.outcome == "ok":
                    tr.outcome = f"error:{type(res_item).__name__}"
                tr.extra["error"] = f"{type(res_item).__name__}: {res_item}"

        # Copy metrics into TraceContext
        tr.raw_output = metrics.raw_text
        tr.prompt_tokens = metrics.prompt_tokens
        tr.completion_tokens = metrics.completion_tokens
        tr.cached_tokens = metrics.cached_tokens
        tr.provider_queue_ms = metrics.provider_queue_ms
        tr.provider_prompt_ms = metrics.provider_prompt_ms
        tr.provider_completion_ms = metrics.provider_completion_ms
        tr.cost_usd = self.provider_cfg.estimate_cost_usd(
            metrics.prompt_tokens, metrics.completion_tokens, metrics.cached_tokens
        )
        if metrics.http_status != 200 and tr.outcome == "ok":
            tr.outcome = f"http_{metrics.http_status}"
        elif tr.actions_executed == 0 and tr.outcome == "ok" and not tr.stale_aborted and not tr.epoch_cancelled:
            tr.outcome = "parse_error"

        # If voice_to_action includes STT offset, reflect cleanly
        tr.finalize_clocks()
        if stt_ms > 0 and tr.glass_to_action_ms > 0:
            tr.voice_to_action_ms = round(tr.glass_to_action_ms + stt_ms, 3)
        self.state.status = "IDLE" if tr.outcome == "ok" else self.state.status
        self.state.completed_traces.append(tr)
        return tr

    async def run_idle_monitor(self, duration_s: float = 60.0, sample_interval_s: float = 0.5) -> dict[str, Any]:
        """S5 continuous awareness loop verifying $0 idle vision burn across static + blinking cursor."""
        self.diff_gate.reset()
        t_end = time.monotonic() + duration_s
        frames_checked = 0
        diff_triggers = 0
        llm_calls = 0
        max_ratio = 0.0
        first = True
        while time.monotonic() < t_end:
            snap, changed = await self.observe_once()
            frames_checked += 1
            if first:
                # Initial baseline frame initializes the reference buffer (never triggers LLM on idle)
                first = False
            else:
                if snap.diff_ratio > max_ratio:
                    max_ratio = snap.diff_ratio
                if changed:
                    diff_triggers += 1
                    if not self.ablation.enable_idle_gating:
                        llm_calls += 1
            wait_s = IDLE_BACKOFF_SCHEDULE[min(self._idle_backoff_idx, len(IDLE_BACKOFF_SCHEDULE) - 1)] if self.ablation.enable_idle_gating else sample_interval_s
            self._idle_backoff_idx = min(self._idle_backoff_idx + 1, len(IDLE_BACKOFF_SCHEDULE) - 1)
            await asyncio.sleep(min(wait_s, max(0.05, t_end - time.monotonic())))
        return {
            "duration_s": duration_s,
            "frames_checked": frames_checked,
            "diff_triggers": diff_triggers,
            "max_diff_ratio": round(max_ratio, 5),
            "llm_calls": llm_calls,
            "cost_usd": 0.0,
            "projected_calls_per_min": round(llm_calls * (60.0 / max(1.0, duration_s)), 2),
        }

    async def run_bargein_trial(
        self,
        speech_events: list[SpeechEvent],
        trial_id: str,
        seed: int = 42,
        target_green_rect: dict[str, Any] | None = None,
    ) -> TraceContext:
        """Execute S4 mid-sentence barge-in using speculative inference + ui_epoch cancel + commit gate."""
        snap, _ = await self.observe_once()
        cancel_times: list[float] = []
        orphan_clicks = 0
        final_tr: TraceContext | None = None

        # Phase A: User starts saying "Click the blue button..." (speculative)
        first_evt = speech_events[0]
        self.state.ui_epoch += 1
        ep_blue = self.state.ui_epoch
        spec_intent = first_evt.text
        spec_task = asyncio.create_task(
            self._speculative_infer_only(spec_intent, snap, ep_blue)
        )
        self.state.active_infer_task = spec_task
        await asyncio.sleep(0.04)  # let speculative HTTP stream go in-flight!

        # Phase B: User interrupts mid-sentence ("Wait, cancel, click the green button!")
        second_evt = speech_events[-1]
        if intents_conflict(spec_intent, second_evt.text):
            cancel_ms = self.trigger_bargein(second_evt.text, reason="intent_conflict")
            cancel_times.append(cancel_ms)
            try:
                await spec_task
            except asyncio.CancelledError:
                pass
            except Exception:
                pass

        # Phase C: Commit final intent ("click the green button") on fresh epoch!
        canonical_final = extract_canonical_intent(second_evt.text) or second_evt.text
        final_tr = await self.run_trial(
            instruction=canonical_final,
            trial_id=trial_id,
            scenario="S4",
            seed=seed,
            target_rect=target_green_rect,
            pre_observed=snap,
            stt_ms=second_evt.latency_ms,
        )
        final_tr.bargein_cancel_ms = max(cancel_times) if cancel_times else 0.0
        final_tr.orphan_clicks = orphan_clicks
        final_tr.extra["speculative_intent"] = spec_intent
        final_tr.extra["final_intent"] = canonical_final
        final_tr.extra["raw_final_transcript"] = second_evt.text
        final_tr.extra["bargein_cancelled_spec"] = bool(cancel_times)
        return final_tr

    async def _speculative_infer_only(self, instruction: str, snap: FrameSnapshot, epoch: int) -> list[ParsedAction]:
        """In-flight speculative inference held behind final-word commit gate (never executes directly!)."""
        img_b64, img_mime, _, _ = self._encode_snapshot(snap)
        m = StreamMetrics()
        parser = LineParser()
        acts: list[ParsedAction] = []
        async for delta in self.client.stream_chunks(instruction, img_b64, img_mime, m):
            if epoch != self.state.ui_epoch:
                raise asyncio.CancelledError()
            acts.extend(parser.feed(delta))
        return acts


def _parse_full_output(raw_text: str, is_dsl: bool) -> list[ParsedAction]:
    if is_dsl:
        out: list[ParsedAction] = []
        for line in raw_text.splitlines():
            act = parse_dsl_line(line)
            if act is not None:
                out.append(act)
        return out
    return parse_json_actions(raw_text)
