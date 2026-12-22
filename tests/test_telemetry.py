"""Unit tests for 6-clock telemetry and percentile helpers."""

from __future__ import annotations

from pathlib import Path

from src.telemetry import JSONLWriter, TraceContext, percentile, read_jsonl, summarize_series


def test_trace_context_six_clocks() -> None:
    tr = TraceContext(trial_id="t1", rung="R7", scenario="S1", model="m", provider="mock")
    tr.t_trigger_ns = 1_000_000_000
    tr.t_capture_start_ns = 1_000_000_000
    tr.t_capture_end_ns = 1_004_000_000
    tr.t_encode_end_ns = 1_007_000_000
    tr.t_req_send_ns = 1_007_000_000
    tr.t_first_byte_ns = 1_257_000_000
    tr.t_first_cmd_ns = 1_297_000_000
    tr.t_stream_end_ns = 1_310_000_000
    tr.t_stale_start_ns = 1_297_000_000
    tr.t_stale_end_ns = 1_299_000_000
    tr.t_exec_start_ns = 1_299_000_000
    tr.t_exec_end_ns = 1_312_000_000
    tr.finalize_clocks()

    assert tr.capture_ms == 4.0
    assert tr.encode_ms == 3.0
    assert tr.observation_ms == 7.0
    assert tr.transport_ttft_ms == 250.0
    assert tr.stream_parse_ms == 40.0
    assert tr.staleness_check_ms == 2.0
    assert tr.os_exec_ms == 13.0
    assert tr.glass_to_action_ms == 312.0


def test_jsonl_roundtrip_and_percentiles(tmp_path: Path) -> None:
    p = tmp_path / "run.jsonl"
    w = JSONLWriter(p)
    for i in range(1, 101):
        w.append({"i": i, "ms": float(i * 10)})
    rows = read_jsonl(p)
    assert len(rows) == 100
    stats = summarize_series(r["ms"] for r in rows)
    assert stats["n"] == 100
    assert stats["p50"] == 505.0
    assert percentile([10, 20, 30], 50) == 20.0
