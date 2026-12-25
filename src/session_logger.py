"""Per-phase latency telemetry & append-only JSONL session logger for Seabed."""

from __future__ import annotations

import json
import math
from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

BUDGET_TARGET_MS = 800.0


def _pct(values: Iterable[float], pct: float) -> float:
    xs = sorted(v for v in values if v is not None and not math.isnan(v))
    if not xs:
        return 0.0
    if len(xs) == 1:
        return round(float(xs[0]), 1)
    k = (len(xs) - 1) * (pct / 100.0)
    lo = math.floor(k)
    hi = math.ceil(k)
    if lo == hi:
        return round(float(xs[int(k)]), 1)
    return round(float(xs[lo] * (hi - k) + xs[hi] * (k - lo)), 1)


@dataclass
class PhaseTrace:
    """Exact per-phase breakdown for a single voice, text, or Gemini Live command."""

    ts_utc: str = ""
    cmd_id: int = 0
    source: str = "voice"  # "voice" | "text" | "gemini_live"
    transcript: str = ""
    speculative_transcript: str = ""
    stt_engine: str = ""
    planner_mode: str = ""  # semantic_spec_hit | semantic_spec_miss | semantic | vision | ignored | stop | quit | ask | gemini_live | cancelled | error
    provider: str = ""
    model: str = ""
    # Per-phase durations (ms)
    speech_dur_ms: float = 0.0
    vad_endpoint_ms: float = 0.0
    stt_ms: float = 0.0
    obs_wait_ms: float = 0.0
    prompt_build_ms: float = 0.0
    llm_ttft_ms: float = 0.0
    llm_first_cmd_ms: float = 0.0
    llm_total_ms: float = 0.0
    llm_after_stt_ms: float = 0.0
    speculative_saved_ms: float = 0.0
    exec_ms: float = 0.0
    vision_fallback_ms: float = 0.0
    # End-to-end & budget
    e2e_post_vad_ms: float = 0.0
    e2e_from_speech_end_ms: float = 0.0
    budget_target_ms: float = BUDGET_TARGET_MS
    within_budget: bool = False
    within_post_vad_budget: bool = False
    bottleneck_phase: str = ""
    bottleneck_ms: float = 0.0
    # Provider internal & token accounting
    provider_queue_ms: float = 0.0
    provider_prompt_ms: float = 0.0
    provider_completion_ms: float = 0.0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cached_tokens: int = 0
    cost_usd: float = 0.0
    # Grounding & task metadata
    win_title: str = ""
    ui_element_count: int = 0
    ui_content_count: int = 0
    clicked_label: str = ""
    steps_executed: int = 1
    goal: str = ""
    settle_total_ms: float = 0.0
    stt_no_speech_prob: float = 0.0
    stt_avg_logprob: float = 0.0
    eot_choice: str = ""
    eot_conf: float = 0.0
    eot_ms: float = 0.0
    bargein_intent: str = ""
    bargein_conf: float = 0.0
    bargein_ms: float = 0.0
    # Result
    actions_executed: int = 0
    summary: str = ""
    outcome: str = "ok"
    error: str = ""
    raw_output: str = ""

    def finalize(self) -> "PhaseTrace":
        if not self.ts_utc:
            self.ts_utc = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
        float_fields = (
            "speech_dur_ms",
            "vad_endpoint_ms",
            "stt_ms",
            "obs_wait_ms",
            "prompt_build_ms",
            "llm_ttft_ms",
            "llm_first_cmd_ms",
            "llm_total_ms",
            "llm_after_stt_ms",
            "speculative_saved_ms",
            "exec_ms",
            "vision_fallback_ms",
            "e2e_post_vad_ms",
            "e2e_from_speech_end_ms",
            "budget_target_ms",
            "provider_queue_ms",
            "provider_prompt_ms",
            "provider_completion_ms",
        )
        for name in float_fields:
            setattr(self, name, round(max(0.0, float(getattr(self, name) or 0.0)), 1))

        ok = self.outcome == "ok"
        self.within_budget = bool(ok and self.e2e_from_speech_end_ms <= self.budget_target_ms)
        self.within_post_vad_budget = bool(ok and self.e2e_post_vad_ms <= self.budget_target_ms)

        if self.outcome == "ignored":
            self.bottleneck_phase = "ignored"
            self.bottleneck_ms = 0.0
            return self
        if self.outcome == "cancelled":
            self.bottleneck_phase = "cancelled"
            self.bottleneck_ms = 0.0
            return self
        if self.outcome in ("stopped", "quit", "awaiting_user"):
            self.bottleneck_phase = self.outcome
            self.bottleneck_ms = 0.0
            return self

        # Critical-path bottleneck across phases
        is_spec_hit = self.planner_mode == "semantic_spec_hit"
        llm_crit = self.llm_after_stt_ms if is_spec_hit else (self.llm_first_cmd_ms or self.llm_ttft_ms)
        candidates = {
            "vad": self.vad_endpoint_ms,
            "stt": self.stt_ms,
            "obs": self.obs_wait_ms,
            "llm": llm_crit,
            "vision": self.vision_fallback_ms,
            "exec": self.exec_ms,
        }
        phase, ms = max(candidates.items(), key=lambda kv: kv[1])
        if ms <= 0.0:
            self.bottleneck_phase = "error" if self.outcome != "ok" else "none"
            self.bottleneck_ms = 0.0
        else:
            self.bottleneck_phase = phase
            self.bottleneck_ms = round(ms, 1)
        return self


@dataclass
class StepTrace:
    """Full per-step model & tool trace inside a single- or multi-step command (including failovers)."""

    ts_utc: str = ""
    cmd_id: int = 0
    step_idx: int = 1
    phase: str = "semantic"  # semantic | vision | semantic_failover | vision_failover
    provider: str = ""
    model: str = ""
    http_status: int = 0
    retry_after_s: float = 0.0
    win_title: str = ""
    ui_element_count: int = 0
    ui_content_count: int = 0
    goal: str = ""
    stuck_count: int = 0
    # Per-step timings (ms)
    settle_ms: float = 0.0
    obs_wait_ms: float = 0.0
    prompt_build_ms: float = 0.0
    som_encode_ms: float = 0.0
    ttft_ms: float = 0.0
    first_cmd_ms: float = 0.0
    llm_total_ms: float = 0.0
    exec_ms: float = 0.0
    vis_ms: float = 0.0
    # Token & cost accounting
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cached_tokens: int = 0
    thoughts_tokens: int = 0
    cost_usd: float = 0.0
    # Exact I/O for root-cause attribution
    prompt_chars: int = 0
    prompt_text: str = ""
    raw_output: str = ""
    actions: list[str] = field(default_factory=list)
    action_statuses: list[str] = field(default_factory=list)
    tool_notes: str = ""
    clicked_label: str = ""
    flags: dict[str, bool] = field(default_factory=dict)
    error: str = ""

    def finalize(self) -> "StepTrace":
        if not self.ts_utc:
            self.ts_utc = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
        for name in (
            "retry_after_s",
            "settle_ms",
            "obs_wait_ms",
            "prompt_build_ms",
            "som_encode_ms",
            "ttft_ms",
            "first_cmd_ms",
            "llm_total_ms",
            "exec_ms",
            "vis_ms",
        ):
            setattr(self, name, round(max(0.0, float(getattr(self, name) or 0.0)), 1))
        if len(self.prompt_text) > 3500:
            self.prompt_text = self.prompt_text[:3497] + "..."
        if len(self.tool_notes) > 800:
            self.tool_notes = self.tool_notes[:797] + "..."
        return self


@dataclass
class TurnDecisionTrace:
    """Recorded semantic end-of-turn or barge-in decision from TurnClassifier."""

    ts_utc: str = ""
    cmd_id: int = 0
    kind: str = ""  # "eot" | "bargein"
    model: str = ""
    input_text: str = ""
    active_goal: str = ""
    choice: str = ""
    confidence: float = 0.0
    latency_ms: float = 0.0
    http_status: int = 0
    fail_open: bool = False
    error: str = ""
    disposition: str = ""  # "hold" | "join" | "dispatch" | "fast_dispatch" | "stop" | "continue" | "steer" | "replace"
    gate_top: str = ""
    gate_not_yet: float = 0.0
    gate_ms: float = 0.0
    eval_ms: float = 0.0
    p_hold: float = 0.0
    input_tokens: int = 0
    request_id: str = ""
    spec_eot_hit: bool = False

    def finalize(self) -> "TurnDecisionTrace":
        if not self.ts_utc:
            self.ts_utc = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
        self.confidence = round(max(0.0, float(self.confidence or 0.0)), 4)
        self.latency_ms = round(max(0.0, float(self.latency_ms or 0.0)), 1)
        if len(self.input_text) > 240:
            self.input_text = self.input_text[:237] + "..."
        if len(self.active_goal) > 240:
            self.active_goal = self.active_goal[:237] + "..."
        return self


class SessionPhaseLogger:
    """Persists every PhaseTrace, StepTrace, and TurnDecisionTrace to JSONL and formats summaries."""

    def __init__(self, log_dir: str | Path = "results/desktop_sessions", session_id: str = "") -> None:
        self.log_dir = Path(log_dir)
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self.session_id = session_id or datetime.now().strftime("%Y%m%d_%H%M%S")
        self.log_path = self.log_dir / f"session_{self.session_id}.jsonl"
        self.trace_path = self.log_dir / f"traces_{self.session_id}.jsonl"
        self.turn_path = self.log_dir / f"turn_decisions_{self.session_id}.jsonl"
        self.traces: list[PhaseTrace] = []
        self.step_traces: list[StepTrace] = []
        self.turn_traces: list[TurnDecisionTrace] = []

    def record(self, trace: PhaseTrace) -> PhaseTrace:
        trace.finalize()
        self.traces.append(trace)
        line = json.dumps(asdict(trace), separators=(",", ":"), ensure_ascii=False)
        with self.log_path.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
            f.flush()
        return trace

    def record_step(self, step: StepTrace) -> StepTrace:
        step.finalize()
        self.step_traces.append(step)
        line = json.dumps(asdict(step), separators=(",", ":"), ensure_ascii=False)
        with self.trace_path.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
            f.flush()
        return step

    def record_turn_decision(self, td: TurnDecisionTrace) -> TurnDecisionTrace:
        td.finalize()
        self.turn_traces.append(td)
        line = json.dumps(asdict(td), separators=(",", ":"), ensure_ascii=False)
        with self.turn_path.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
            f.flush()
        return td

    def format_terminal(self, trace: PhaseTrace) -> str:
        mode_tag = (trace.planner_mode or "unknown").upper()
        if trace.outcome == "ignored":
            return (
                f"[#{trace.cmd_id} IGNORED] {trace.transcript!r} -> {trace.summary or 'Ignored'} "
                f"(vad={trace.vad_endpoint_ms:.0f}ms stt={trace.stt_ms:.0f}ms llm={trace.llm_total_ms:.0f}ms "
                f"tok={trace.prompt_tokens}/{trace.completion_tokens} ${trace.cost_usd:.6f})"
            )
        if trace.outcome == "cancelled":
            win_part = f" win={trace.win_title[:32]!r}" if trace.win_title else ""
            return (
                f"[#{trace.cmd_id} CANCELLED] {trace.transcript!r} -> {trace.summary or 'Cancelled'} "
                f"(vad={trace.vad_endpoint_ms:.0f}ms stt={trace.stt_ms:.0f}ms{win_part})"
            )
        if trace.outcome in ("stopped", "quit", "awaiting_user"):
            tag = "ASK" if trace.outcome == "awaiting_user" else trace.outcome.upper()
            win_part = f" win={trace.win_title[:32]!r}" if trace.win_title else ""
            return (
                f"[#{trace.cmd_id} {tag}] {trace.transcript!r} -> {trace.summary or tag} "
                f"(steps={trace.steps_executed} vad={trace.vad_endpoint_ms:.0f}ms stt={trace.stt_ms:.0f}ms{win_part})"
            )
        if trace.outcome != "ok":
            err = trace.error or trace.outcome
            return f"[#{trace.cmd_id} {mode_tag} ERR] {trace.transcript!r} -> {err}"

        budget_tag = (
            f"OK <={trace.budget_target_ms:.0f}ms"
            if trace.within_budget
            else f"OVER >{trace.budget_target_ms:.0f}ms"
        )
        stt_part = f"stt={trace.stt_ms:.0f}ms({trace.stt_engine})" if trace.stt_engine else f"stt={trace.stt_ms:.0f}ms"
        if trace.planner_mode == "semantic_spec_hit":
            llm_part = (
                f"llm={trace.llm_first_cmd_ms:.0f}ms"
                f"(after_stt={trace.llm_after_stt_ms:.0f}ms,saved={trace.speculative_saved_ms:.0f}ms)"
            )
        else:
            llm_part = f"llm={trace.llm_first_cmd_ms:.0f}ms(ttft={trace.llm_ttft_ms:.0f}ms)"
        vis_part = f" vis={trace.vision_fallback_ms:.0f}ms" if trace.vision_fallback_ms > 0 else ""
        ui_part = f" ui={trace.ui_content_count}/{trace.ui_element_count}" if trace.ui_element_count > 0 else ""
        return (
            f"[#{trace.cmd_id} {mode_tag}] {trace.transcript!r} -> {trace.summary}\n"
            f"  E2E={trace.e2e_from_speech_end_ms:.0f}ms [{budget_tag}] (post_vad={trace.e2e_post_vad_ms:.0f}ms) | "
            f"vad={trace.vad_endpoint_ms:.0f}ms {stt_part} obs={trace.obs_wait_ms:.0f}ms {llm_part}{vis_part} "
            f"exec={trace.exec_ms:.0f}ms{ui_part} | bottleneck={trace.bottleneck_phase}({trace.bottleneck_ms:.0f}ms) | "
            f"tok={trace.prompt_tokens}/{trace.completion_tokens} ${trace.cost_usd:.6f}"
        )

    def format_hud_badge(self, trace: PhaseTrace) -> tuple[str, str]:
        if trace.outcome == "ignored":
            return "IGNORED • Ambient speech", "#94A3B8"
        if trace.outcome == "cancelled":
            return "CANCELLED • Barge-in", "#F43F5E"
        if trace.outcome in ("stopped", "quit"):
            return f"{trace.outcome.upper()} • Voice control", "#F43F5E"
        if trace.outcome == "awaiting_user":
            return "ASK • Awaiting reply", "#F59E0B"
        ms = trace.e2e_from_speech_end_ms
        if ms <= trace.budget_target_ms:
            color = "#34D399"  # green <= 800ms
        elif ms <= 1200.0:
            color = "#F59E0B"  # amber 800-1200ms
        else:
            color = "#F43F5E"  # rose > 1200ms

        if trace.planner_mode == "semantic_spec_hit":
            llm_s = f"{trace.llm_after_stt_ms:.0f}*"
        else:
            llm_s = f"{trace.llm_first_cmd_ms:.0f}"
        if trace.source == "voice":
            badge = f"{ms:.0f}ms • v{trace.vad_endpoint_ms:.0f} s{trace.stt_ms:.0f} l{llm_s} e{trace.exec_ms:.0f}"
        else:
            badge = f"{ms:.0f}ms • o{trace.obs_wait_ms:.0f} l{llm_s} e{trace.exec_ms:.0f}"
        return badge[:44], color

    def format_summary(self) -> str:
        n = len(self.traces)
        if n == 0:
            return f"[SEABED LOG] No commands recorded. Log: {self.log_path}"
        ok_traces = [t for t in self.traces if t.outcome == "ok"]
        ignored_traces = [t for t in self.traces if t.outcome == "ignored"]
        cancelled_traces = [t for t in self.traces if t.outcome == "cancelled"]
        control_traces = [t for t in self.traces if t.outcome in ("stopped", "quit", "awaiting_user")]
        error_traces = [t for t in self.traces if t.outcome not in ("ok", "ignored", "cancelled", "stopped", "quit", "awaiting_user")]
        local_dd_traces = [t for t in self.traces if t.planner_mode == "local_direct_dispatch"]
        timed_traces = [t for t in self.traces if t.outcome == "ok" or t.planner_mode == "local_direct_dispatch"]
        ok_n = len(ok_traces)
        timed_n = len(timed_traces)
        e2e_vals = [t.e2e_from_speech_end_ms for t in timed_traces if t.e2e_from_speech_end_ms > 0]
        pv_vals = [t.e2e_post_vad_ms for t in timed_traces if t.e2e_post_vad_ms > 0]
        stt_vals = [t.stt_ms for t in timed_traces if t.stt_ms > 0]
        llm_vals = [t.llm_ttft_ms for t in ok_traces if t.llm_ttft_ms > 0]
        exec_vals = [t.exec_ms for t in timed_traces if t.exec_ms > 0]
        vad_vals = [t.vad_endpoint_ms for t in timed_traces if t.vad_endpoint_ms > 0]
        td_vals = [float(t.latency_ms) for t in self.turn_traces if float(t.latency_ms or 0.0) > 0]
        sub_1s_pv = sum(1 for v in pv_vals if v <= 1000.0)
        sub_1s_sp = sum(1 for v in e2e_vals if v <= 1000.0)
        total_cost = sum(t.cost_usd for t in self.traces)
        bn_counts = Counter(t.bottleneck_phase for t in ok_traces if t.bottleneck_phase)
        top_bn = f"{bn_counts.most_common(1)[0][0]} ({bn_counts.most_common(1)[0][1]}/{ok_n})" if bn_counts else "n/a"
        gate_part = f" gate={_pct(td_vals, 50):.1f}" if td_vals else ""
        return "\n".join([
            f"=== Seabed Run Summary ({self.session_id}) ===",
            f"  Commands         : {n} total | {ok_n} ok | {len(local_dd_traces)} local $0 | {len(cancelled_traces)} barge-in | {len(control_traces)} ctrl | {len(ignored_traces)} ignored | {len(error_traces)} err",
            f"  E2E post-VAD     : p50={_pct(pv_vals, 50):.0f}ms | p95={_pct(pv_vals, 95):.0f}ms | "
            f"min={min(pv_vals, default=0.0):.0f}ms | max={max(pv_vals, default=0.0):.0f}ms",
            f"  E2E speech-end   : p50={_pct(e2e_vals, 50):.0f}ms | p95={_pct(e2e_vals, 95):.0f}ms | "
            f"min={min(e2e_vals, default=0.0):.0f}ms | max={max(e2e_vals, default=0.0):.0f}ms",
            f"  Sub-1s turns     : post-VAD {sub_1s_pv}/{len(pv_vals)} ({100.0 * sub_1s_pv / max(1, len(pv_vals)):.0f}%) | "
            f"speech-end {sub_1s_sp}/{len(e2e_vals)} ({100.0 * sub_1s_sp / max(1, len(e2e_vals)):.0f}%)",
            f"  Phase p50 (ms)   : vad={_pct(vad_vals, 50):.0f} stt={_pct(stt_vals, 50):.0f}{gate_part} "
            f"llm_ttft={_pct(llm_vals, 50):.0f} exec={_pct(exec_vals, 50):.0f}",
            f"  Top bottleneck   : {top_bn}",
            f"  Est. total cost  : ${total_cost:.6f}",
            f"  Full trace cmd   : python -m src.session_review {self.session_id}",
        ])
