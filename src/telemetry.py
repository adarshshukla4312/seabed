"""High-resolution 6-clock telemetry with append-only JSONL output and percentiles."""

from __future__ import annotations

import json
import math
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Iterable


def now_ns() -> int:
    return time.perf_counter_ns()


def ns_to_ms(delta_ns: int) -> float:
    return round(delta_ns / 1_000_000.0, 3)


@dataclass
class TraceContext:
    """Tracks one benchmark trial across all 6 pipeline clocks."""

    trial_id: str
    rung: str
    scenario: str
    model: str
    provider: str
    ui_epoch: int = 0
    frame_seq: int = 0
    seed: int = 42
    # Clock timestamps (perf_counter_ns)
    t_trigger_ns: int = 0
    t_capture_start_ns: int = 0
    t_capture_end_ns: int = 0
    t_encode_end_ns: int = 0
    t_stt_start_ns: int = 0
    t_stt_end_ns: int = 0
    t_req_send_ns: int = 0
    t_first_byte_ns: int = 0
    t_first_cmd_ns: int = 0
    t_stream_end_ns: int = 0
    t_stale_start_ns: int = 0
    t_stale_end_ns: int = 0
    t_exec_start_ns: int = 0
    t_exec_end_ns: int = 0
    t_all_actions_done_ns: int = 0
    # Direct override durations (ms) when measured outside contiguous spans (e.g., pre-encoded frame)
    capture_ms: float = 0.0
    encode_ms: float = 0.0
    queue_wait_ms: float = 0.0
    frame_age_ms: float = 0.0
    stt_ms: float = 0.0
    observation_ms: float = 0.0
    transport_ttft_ms: float = 0.0
    stream_parse_ms: float = 0.0
    staleness_check_ms: float = 0.0
    os_exec_ms: float = 0.0
    glass_to_action_ms: float = 0.0
    voice_to_action_ms: float = 0.0
    total_stream_ms: float = 0.0
    total_workflow_ms: float = 0.0
    # Provider internal timing (when returned, e.g. Groq usage)
    provider_queue_ms: float = 0.0
    provider_prompt_ms: float = 0.0
    provider_completion_ms: float = 0.0
    # Token & cost accounting
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cached_tokens: int = 0
    payload_bytes: int = 0
    cost_usd: float = 0.0
    # Outcome / safety / accuracy metrics
    outcome: str = "ok"  # ok | stale_abort | epoch_cancelled | error | wrong_target | idle_skipped
    stale_aborted: bool = False
    false_abort: bool = False
    epoch_cancelled: bool = False
    bargein_cancel_ms: float = 0.0
    orphan_clicks: int = 0
    destructive_click: bool = False
    click_hit: bool | None = None
    pixel_error_px: float | None = None
    target_xy_px: list[float] | None = None
    clicked_xy_px: list[float] | None = None
    raw_output: str = ""
    actions_executed: int = 0
    step_timestamps_ms: dict[str, float] = field(default_factory=dict)
    extra: dict[str, Any] = field(default_factory=dict)

    def finalize_clocks(self) -> "TraceContext":
        """Compute derived clock durations from recorded perf_counter_ns timestamps."""
        if self.t_capture_start_ns and self.t_capture_end_ns and self.capture_ms == 0.0:
            self.capture_ms = ns_to_ms(max(0, self.t_capture_end_ns - self.t_capture_start_ns))
        if self.t_capture_end_ns and self.t_encode_end_ns and self.encode_ms == 0.0:
            self.encode_ms = ns_to_ms(max(0, self.t_encode_end_ns - self.t_capture_end_ns))
        if self.observation_ms == 0.0:
            self.observation_ms = round(self.capture_ms + self.encode_ms + self.queue_wait_ms, 3)

        if self.t_stt_start_ns and self.t_stt_end_ns and self.stt_ms == 0.0:
            self.stt_ms = ns_to_ms(max(0, self.t_stt_end_ns - self.t_stt_start_ns))

        if self.t_req_send_ns and self.t_first_byte_ns and self.transport_ttft_ms == 0.0:
            self.transport_ttft_ms = ns_to_ms(max(0, self.t_first_byte_ns - self.t_req_send_ns))
        if self.t_first_byte_ns and self.t_first_cmd_ns and self.stream_parse_ms == 0.0:
            self.stream_parse_ms = ns_to_ms(max(0, self.t_first_cmd_ns - self.t_first_byte_ns))
        if self.t_req_send_ns and self.t_stream_end_ns and self.total_stream_ms == 0.0:
            self.total_stream_ms = ns_to_ms(max(0, self.t_stream_end_ns - self.t_req_send_ns))

        if self.t_stale_start_ns and self.t_stale_end_ns and self.staleness_check_ms == 0.0:
            self.staleness_check_ms = ns_to_ms(max(0, self.t_stale_end_ns - self.t_stale_start_ns))
        if self.t_exec_start_ns and self.t_exec_end_ns and self.os_exec_ms == 0.0:
            self.os_exec_ms = ns_to_ms(max(0, self.t_exec_end_ns - self.t_exec_start_ns))

        # Glass-to-action: trigger -> first action executed (excludes STT when comparing pure vision loop)
        end_ns = self.t_exec_end_ns or self.t_first_cmd_ns
        if self.t_trigger_ns and end_ns and self.glass_to_action_ms == 0.0:
            raw = ns_to_ms(max(0, end_ns - self.t_trigger_ns))
            self.glass_to_action_ms = round(max(0.0, raw - self.stt_ms), 3) if self.t_stt_start_ns else raw
        if self.t_trigger_ns and end_ns and self.voice_to_action_ms == 0.0:
            self.voice_to_action_ms = ns_to_ms(max(0, end_ns - self.t_trigger_ns))

        all_end = self.t_all_actions_done_ns or end_ns
        if self.t_trigger_ns and all_end and self.total_workflow_ms == 0.0:
            self.total_workflow_ms = ns_to_ms(max(0, all_end - self.t_trigger_ns))
        return self

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class JSONLWriter:
    """Append-only durable JSONL writer for benchmark traces."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def append(self, record: TraceContext | dict[str, Any]) -> None:
        data = record.to_dict() if isinstance(record, TraceContext) else record
        line = json.dumps(data, separators=(",", ":"), sort_keys=False)
        with self.path.open("a", encoding="utf-8") as f:
            f.write(line + "\n")


def read_jsonl(path: str | Path) -> list[dict[str, Any]]:
    p = Path(path)
    if not p.exists():
        return []
    rows: list[dict[str, Any]] = []
    with p.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def percentile(values: Iterable[float], pct: float) -> float:
    """Linear-interpolated percentile (0..100)."""
    xs = sorted(v for v in values if v is not None and not math.isnan(v))
    if not xs:
        return 0.0
    if len(xs) == 1:
        return round(float(xs[0]), 3)
    k = (len(xs) - 1) * (pct / 100.0)
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return round(float(xs[int(k)]), 3)
    val = xs[int(f)] * (c - k) + xs[int(c)] * (k - f)
    return round(float(val), 3)


def summarize_series(values: Iterable[float]) -> dict[str, float | int]:
    xs = sorted(float(v) for v in values if v is not None and not math.isnan(v))
    if not xs:
        return {"n": 0, "p50": 0.0, "p95": 0.0, "p99": 0.0, "min": 0.0, "max": 0.0, "mean": 0.0}
    return {
        "n": len(xs),
        "p50": percentile(xs, 50),
        "p95": percentile(xs, 95),
        "p99": percentile(xs, 99),
        "min": round(xs[0], 3),
        "max": round(xs[-1], 3),
        "mean": round(sum(xs) / len(xs), 3),
    }
