"""Analyze raw benchmark JSONL traces and generate summary.json, summary.md, and 6 publication PNG charts.

Charts generated in <input-dir>/charts/:
  1. ablation_p50_p95.png  — Cumulative R0 -> R7 latency drop with <800ms target line
  2. waterfall.png         — 6-clock stage breakdown (R0 vs R7 stacked horizontal bars)
  3. cdf.png               — Latency CDF curve (R0 vs R7)
  4. hard_problems.png     — 4-panel proof: S2 frame age, S3 modal abort, S4 barge-in, S6 multi-action
  5. idle_burn.png         — 60s continuous awareness cumulative calls & $/hr vs $0 local gate
  6. tradeoffs.png         — Direct vs WebRTC loopback + resolution/format Pareto curve
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from src.telemetry import read_jsonl, summarize_series

PALETTE = {
    "bg": "#0f172a",
    "panel": "#1e293b",
    "grid": "#334155",
    "text": "#f8fafc",
    "muted": "#94a3b8",
    "red": "#ef4444",
    "amber": "#f59e0b",
    "blue": "#3b82f6",
    "cyan": "#06b6d4",
    "green": "#22c55e",
    "purple": "#a855f7",
}


def _style_ax(ax: Any) -> None:
    ax.set_facecolor(PALETTE["panel"])
    ax.grid(color=PALETTE["grid"], linestyle="--", linewidth=0.6, alpha=0.7)
    ax.set_axisbelow(True)
    for sp in ax.spines.values():
        sp.set_color(PALETTE["grid"])
    ax.tick_params(colors=PALETTE["text"], labelsize=9)
    ax.xaxis.label.set_color(PALETTE["text"])
    ax.yaxis.label.set_color(PALETTE["text"])
    ax.title.set_color(PALETTE["text"])


def _new_fig(w: float = 10, h: float = 5.6, nrows: int = 1, ncols: int = 1) -> tuple[Any, Any]:
    fig, axes = plt.subplots(nrows, ncols, figsize=(w, h), dpi=160)
    fig.patch.set_facecolor(PALETTE["bg"])
    return fig, axes


def analyze_dir(input_dir: Path) -> dict[str, Any]:
    charts_dir = input_dir / "charts"
    charts_dir.mkdir(parents=True, exist_ok=True)
    env = json.loads((input_dir / "env.json").read_text(encoding="utf-8")) if (input_dir / "env.json").exists() else {}

    s1_rows = [r for r in read_jsonl(input_dir / "s1_static_target.jsonl") if r.get("outcome") == "ok"]
    s6_rows = [r for r in read_jsonl(input_dir / "s6_multi_action.jsonl") if r.get("outcome") == "ok"]
    s2_rows = read_jsonl(input_dir / "s2_moving_button.jsonl")
    s3_rows = read_jsonl(input_dir / "s3_modal_interrupt.jsonl")
    s4_rows = read_jsonl(input_dir / "s4_barge_in.jsonl")
    s5_data = json.loads((input_dir / "s5_idle_burn.json").read_text(encoding="utf-8")) if (input_dir / "s5_idle_burn.json").exists() else {}
    tradeoffs = json.loads((input_dir / "tradeoffs.json").read_text(encoding="utf-8")) if (input_dir / "tradeoffs.json").exists() else {}

    # 1. Ablation ladder stats on S1
    rungs_order = ["R0", "R1", "R2", "R3", "R4", "R5", "R6", "R7"]
    ablation_stats: dict[str, dict[str, Any]] = {}
    for r in rungs_order:
        rs = [x for x in s1_rows if x.get("rung") == r]
        if not rs:
            continue
        hits = [x["click_hit"] for x in rs if x.get("click_hit") is not None]
        errs = [x["pixel_error_px"] for x in rs if x.get("pixel_error_px") is not None]
        ablation_stats[r] = {
            "glass_to_action_ms": summarize_series(x["glass_to_action_ms"] for x in rs),
            "observation_ms": summarize_series(x["observation_ms"] for x in rs),
            "transport_ttft_ms": summarize_series(x["transport_ttft_ms"] for x in rs),
            "stream_parse_ms": summarize_series(x["stream_parse_ms"] for x in rs),
            "staleness_check_ms": summarize_series(x["staleness_check_ms"] for x in rs),
            "os_exec_ms": summarize_series(x["os_exec_ms"] for x in rs),
            "prompt_tokens_mean": round(sum(x.get("prompt_tokens", 0) for x in rs) / len(rs), 1),
            "completion_tokens_mean": round(sum(x.get("completion_tokens", 0) for x in rs) / len(rs), 1),
            "cached_tokens_mean": round(sum(x.get("cached_tokens", 0) for x in rs) / len(rs), 1),
            "click_accuracy_pct": round(100.0 * sum(1 for h in hits if h) / len(hits), 1) if hits else 0.0,
            "pixel_error_mean_px": round(sum(errs) / len(errs), 2) if errs else 0.0,
            "cost_usd_mean": round(sum(x.get("cost_usd", 0.0) for x in rs) / len(rs), 6),
        }

    # S6 multi-action stats
    s6_stats: dict[str, Any] = {}
    for r in ("R0", "R7"):
        rs = [x for x in s6_rows if x.get("rung") == r]
        if rs:
            ok_form = sum(1 for x in rs if x.get("extra", {}).get("form_correct"))
            s6_stats[r] = {
                "first_action_ms": summarize_series(x["glass_to_action_ms"] for x in rs),
                "total_workflow_ms": summarize_series(x["total_workflow_ms"] for x in rs),
                "completion_tokens_mean": round(sum(x.get("completion_tokens", 0) for x in rs) / len(rs), 1),
                "prompt_tokens_mean": round(sum(x.get("prompt_tokens", 0) for x in rs) / len(rs), 1),
                "form_accuracy_pct": round(100.0 * ok_form / len(rs), 1),
            }

    # S3 modal interrupt stats
    s3_r0 = [x for x in s3_rows if x.get("rung") == "R0"]
    s3_r7 = [x for x in s3_rows if x.get("rung") == "R7"]
    s3_stats = {
        "r0_destructive_pct": round(100.0 * sum(1 for x in s3_r0 if x.get("destructive_click")) / max(1, len(s3_r0)), 1) if s3_r0 else 0.0,
        "r7_stale_rejection_pct": round(100.0 * sum(1 for x in s3_r7 if x.get("stale_aborted")) / max(1, len(s3_r7)), 1) if s3_r7 else 0.0,
        "r7_check_ms": summarize_series(x.get("staleness_check_ms", 0.0) for x in s3_r7),
        "r0_n": len(s3_r0),
        "r7_n": len(s3_r7),
    }

    # S4 barge-in stats
    s4_cancel = summarize_series(x.get("bargein_cancel_ms", 0.0) for x in s4_rows)
    s4_orphans = sum(int(x.get("orphan_clicks", 0)) for x in s4_rows)
    s4_hits = [x.get("click_hit") for x in s4_rows if x.get("click_hit") is not None]
    s4_stats = {
        "n": len(s4_rows),
        "cancel_ms": s4_cancel,
        "orphan_clicks": s4_orphans,
        "final_green_accuracy_pct": round(100.0 * sum(1 for h in s4_hits if h) / len(s4_hits), 1) if s4_hits else 0.0,
        "voice_to_action_ms": summarize_series(x.get("voice_to_action_ms", 0.0) for x in s4_rows if x.get("outcome") == "ok"),
    }

    # S2 moving button stats
    s2_fifo = [x.get("frame_age_ms", 0.0) for x in s2_rows if x.get("extra", {}).get("buffer_mode") == "FIFO_QUEUE"]
    s2_slot = [x.get("frame_age_ms", 0.0) for x in s2_rows if x.get("extra", {}).get("buffer_mode") == "FRAMESLOT"]
    s2_stats = {
        "fifo_frame_age_ms": summarize_series(s2_fifo),
        "frameslot_frame_age_ms": summarize_series(s2_slot),
    }

    r0_p50 = ablation_stats.get("R0", {}).get("glass_to_action_ms", {}).get("p50", 0.0)
    r7_p50 = ablation_stats.get("R7", {}).get("glass_to_action_ms", {}).get("p50", 0.0)
    r7_p95 = ablation_stats.get("R7", {}).get("glass_to_action_ms", {}).get("p95", 0.0)
    headline = {
        "model": env.get("model", "unknown"),
        "provider": env.get("provider", "unknown"),
        "r0_p50_ms": r0_p50,
        "r7_p50_ms": r7_p50,
        "r7_p95_ms": r7_p95,
        "r7_voice_p50_ms": s4_stats["voice_to_action_ms"]["p50"] or r7_p50,
        "speedup_x": round(r0_p50 / r7_p50, 2) if r7_p50 > 0 else 0.0,
        "latency_reduction_pct": round(100.0 * (r0_p50 - r7_p50) / r0_p50, 1) if r0_p50 > 0 else 0.0,
        "s1_click_accuracy_pct": ablation_stats.get("R7", {}).get("click_accuracy_pct", 0.0),
        "s3_stale_rejection_pct": s3_stats["r7_stale_rejection_pct"],
        "s4_bargein_cancel_p50_ms": s4_cancel["p50"],
        "s4_orphan_clicks": s4_orphans,
        "s5_idle_calls": s5_data.get("llm_calls", 0),
        "s5_idle_cost_per_hr": s5_data.get("r7_cost_per_hr", 0.0),
    }

    summary = {
        "env": env,
        "headline": headline,
        "ablation_s1": ablation_stats,
        "s6_multi_action": s6_stats,
        "s2_moving_button": s2_stats,
        "s3_modal_interrupt": s3_stats,
        "s4_barge_in": s4_stats,
        "s5_idle_burn": s5_data,
        "tradeoffs": tradeoffs,
    }
    (input_dir / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")

    # Generate all 6 charts
    _chart_ablation(ablation_stats, charts_dir / "ablation_p50_p95.png", headline)
    _chart_waterfall(ablation_stats, charts_dir / "waterfall.png")
    _chart_cdf(s1_rows, charts_dir / "cdf.png")
    _chart_hard_problems(s2_stats, s3_stats, s4_stats, s6_stats, charts_dir / "hard_problems.png")
    _chart_idle_burn(s5_data, charts_dir / "idle_burn.png")
    _chart_tradeoffs(tradeoffs, charts_dir / "tradeoffs.png")
    _write_summary_md(summary, input_dir / "summary.md")
    return summary


def _chart_ablation(stats: dict[str, Any], out: Path, headline: dict[str, Any]) -> None:
    if not stats:
        return
    rungs = list(stats.keys())
    p50s = [stats[r]["glass_to_action_ms"]["p50"] for r in rungs]
    p95s = [stats[r]["glass_to_action_ms"]["p95"] for r in rungs]
    x = np.arange(len(rungs))
    w = 0.36
    fig, ax = _new_fig(10.5, 5.5)
    _style_ax(ax)
    b1 = ax.bar(x - w / 2, p50s, w, label="p50 (median)", color=PALETTE["cyan"], edgecolor="none")
    b2 = ax.bar(x + w / 2, p95s, w, label="p95", color=PALETTE["purple"], alpha=0.85, edgecolor="none")
    ax.axhline(800, color=PALETTE["green"], linestyle="--", linewidth=1.8, label="800 ms target")
    for bar, v in zip(b1, p50s):
        ax.text(bar.get_x() + bar.get_width() / 2, v + 25, f"{v:.0f}", ha="center", va="bottom", color=PALETTE["text"], fontsize=8.5, fontweight="bold")
    ax.set_xticks(x)
    ax.set_xticklabels(rungs, fontweight="bold")
    ax.set_ylabel("Glass-to-Action Latency (ms)")
    ax.set_title(f"Cumulative Ablation R0 -> R7 (Same Model: {headline['model']})\n{headline['r0_p50_ms']:.0f}ms -> {headline['r7_p50_ms']:.0f}ms p50 ({headline['speedup_x']}x faster, -{headline['latency_reduction_pct']}%)", fontsize=12, fontweight="bold")
    ax.legend(facecolor=PALETTE["panel"], edgecolor=PALETTE["grid"], labelcolor=PALETTE["text"])
    plt.tight_layout()
    fig.savefig(out)
    plt.close(fig)


def _chart_waterfall(stats: dict[str, Any], out: Path) -> None:
    keys = [r for r in ("R0", "R7") if r in stats]
    if not keys:
        return
    stages = [
        ("observation_ms", "Capture + Encode", PALETTE["amber"]),
        ("transport_ttft_ms", "Network + VLM TTFT", PALETTE["blue"]),
        ("stream_parse_ms", "Decode / Parse Tail", PALETTE["purple"]),
        ("staleness_check_ms", "Staleness Guard", PALETTE["cyan"]),
        ("os_exec_ms", "OS Action Exec", PALETTE["green"]),
    ]
    fig, ax = _new_fig(10.5, 4.4)
    _style_ax(ax)
    y = np.arange(len(keys))
    left = np.zeros(len(keys))
    for field, label, color in stages:
        vals = np.array([stats[r][field]["p50"] for r in keys])
        ax.barh(y, vals, left=left, height=0.48, label=label, color=color)
        for idx, v in enumerate(vals):
            if v >= 45:
                ax.text(left[idx] + v / 2, y[idx], f"{v:.0f}ms", ha="center", va="center", color="#0f172a", fontsize=8.5, fontweight="bold")
        left += vals
    for idx, tot in enumerate(left):
        ax.text(tot + 20, y[idx], f"{tot:.0f} ms", ha="left", va="center", color=PALETTE["text"], fontsize=10, fontweight="bold")
    ax.axvline(800, color=PALETTE["green"], linestyle="--", linewidth=1.6, label="800 ms target")
    ax.set_yticks(y)
    ax.set_yticklabels(["R0 Baseline\n(Sequential)" if k == "R0" else "R7 Concurrent\n(Optimized)" for k in keys], fontweight="bold")
    ax.set_xlabel("Median Stage Latency (ms)")
    ax.set_title("Stage-by-Stage Latency Waterfall (p50): Where Every Millisecond Went", fontsize=12, fontweight="bold")
    ax.legend(
        loc="upper center",
        bbox_to_anchor=(0.5, -0.22),
        facecolor=PALETTE["panel"],
        edgecolor=PALETTE["grid"],
        labelcolor=PALETTE["text"],
        ncol=3,
        fontsize=8.5,
    )
    ax.set_xlim(0, max(left) * 1.18 + 100)
    fig.tight_layout(rect=[0, 0.08, 1, 1])
    fig.savefig(out)
    plt.close(fig)


def _chart_cdf(s1_rows: list[dict[str, Any]], out: Path) -> None:
    r0 = sorted(x["glass_to_action_ms"] for x in s1_rows if x.get("rung") == "R0")
    r7 = sorted(x["glass_to_action_ms"] for x in s1_rows if x.get("rung") == "R7")
    if not r0 and not r7:
        return
    fig, ax = _new_fig(9.5, 5.2)
    _style_ax(ax)
    if r0:
        ax.plot(r0, np.linspace(0, 100, len(r0)), marker="o", linewidth=2.4, color=PALETTE["red"], label=f"R0 Sequential (n={len(r0)})")
    if r7:
        ax.plot(r7, np.linspace(0, 100, len(r7)), marker="o", linewidth=2.4, color=PALETTE["green"], label=f"R7 Concurrent (n={len(r7)})")
    ax.axvline(800, color=PALETTE["cyan"], linestyle="--", linewidth=1.6, label="800 ms target")
    ax.axhline(50, color=PALETTE["muted"], linestyle=":", linewidth=1.0)
    ax.axhline(95, color=PALETTE["muted"], linestyle=":", linewidth=1.0)
    ax.set_xlabel("Glass-to-Action Latency (ms)")
    ax.set_ylabel("Cumulative Trials (%)")
    ax.set_title("End-to-End Latency CDF: Traditional Sequential (R0) vs Concurrent (R7)", fontsize=12, fontweight="bold")
    ax.legend(facecolor=PALETTE["panel"], edgecolor=PALETTE["grid"], labelcolor=PALETTE["text"])
    plt.tight_layout()
    fig.savefig(out)
    plt.close(fig)


def _chart_hard_problems(s2: dict[str, Any], s3: dict[str, Any], s4: dict[str, Any], s6: dict[str, Any], out: Path) -> None:
    fig, axes = _new_fig(11.5, 7.2, 2, 2)
    for ax in axes.flat:
        _style_ax(ax)

    # Panel 1: S2 Moving Target frame age
    ax = axes[0, 0]
    f_age = s2["fifo_frame_age_ms"]["p50"]
    sl_age = s2["frameslot_frame_age_ms"]["p50"]
    bars = ax.bar(["FIFO Backlog", "FrameSlot (R7)"], [f_age, sl_age], color=[PALETTE["red"], PALETTE["green"]], width=0.5)
    for b, v in zip(bars, [f_age, sl_age]):
        ax.text(b.get_x() + b.get_width() / 2, v + 10, f"{v:.1f} ms", ha="center", color=PALETTE["text"], fontweight="bold")
    ax.set_ylabel("Frame Age at Inference (ms)")
    ax.set_title("P1 Backpressure (S2): Frame Staleness", fontweight="bold")

    # Panel 2: S3 Stale Modal Interrupt
    ax = axes[0, 1]
    r0_bad = s3.get("r0_destructive_pct", 0.0)
    r7_safe = s3.get("r7_stale_rejection_pct", 0.0)
    bars = ax.bar(["R0 Destructive\nClicks (%)", "R7 Stale Clicks\nAborted (%)"], [r0_bad, r7_safe], color=[PALETTE["red"], PALETTE["green"]], width=0.5)
    for b, v in zip(bars, [r0_bad, r7_safe]):
        ax.text(b.get_x() + b.get_width() / 2, v + 2, f"{v:.0f}%", ha="center", color=PALETTE["text"], fontweight="bold")
    ax.set_ylim(0, 118)
    ax.set_title(f"P2 Modal Interrupt (S3): Guard={s3['r7_check_ms']['p50']:.1f}ms", fontweight="bold")

    # Panel 3: S4 Barge-In Cancel
    ax = axes[1, 0]
    c_p50 = s4["cancel_ms"]["p50"]
    c_max = s4["cancel_ms"]["max"]
    bars = ax.bar(["Cancel p50 (ms)", "Cancel max (ms)", "Orphan Clicks"], [c_p50, c_max, s4["orphan_clicks"]], color=[PALETTE["cyan"], PALETTE["purple"], PALETTE["green"]], width=0.5)
    for b, v in zip(bars, [c_p50, c_max, s4["orphan_clicks"]]):
        ax.text(b.get_x() + b.get_width() / 2, v + 0.15, f"{v:.2f}" if isinstance(v, float) else str(v), ha="center", color=PALETTE["text"], fontweight="bold")
    ax.set_title("P3 Mid-Sentence Barge-In (S4): ui_epoch Fence", fontweight="bold")

    # Panel 4: S6 Multi-Action Streaming Overlap
    ax = axes[1, 1]
    if "R0" in s6 and "R7" in s6:
        labels = ["R0 First", "R7 First", "R0 Total", "R7 Total"]
        vals = [
            s6["R0"]["first_action_ms"]["p50"],
            s6["R7"]["first_action_ms"]["p50"],
            s6["R0"]["total_workflow_ms"]["p50"],
            s6["R7"]["total_workflow_ms"]["p50"],
        ]
        cols = [PALETTE["red"], PALETTE["green"], PALETTE["amber"], PALETTE["cyan"]]
        bars = ax.bar(labels, vals, color=cols, width=0.55)
        for b, v in zip(bars, vals):
            ax.text(b.get_x() + b.get_width() / 2, v + 25, f"{v:.0f}", ha="center", color=PALETTE["text"], fontsize=8.5, fontweight="bold")
        ax.axhline(800, color=PALETTE["green"], linestyle="--", linewidth=1.2)
    ax.set_ylabel("Latency (ms)")
    ax.set_title("S6 3-Step Form: Streaming Partial Execution", fontweight="bold")

    plt.suptitle("Empirical Verification of All 4 Hard Computer-Use Problems", color=PALETTE["text"], fontsize=13, fontweight="bold")
    fig.subplots_adjust(left=0.08, right=0.97, top=0.88, bottom=0.09, hspace=0.44, wspace=0.22)
    fig.savefig(out)
    plt.close(fig)


def _chart_idle_burn(s5: dict[str, Any], out: Path) -> None:
    if not s5:
        return
    dur = float(s5.get("duration_s", 60.0))
    ts = np.linspace(0, dur, 61)
    naive_rate = float(s5.get("naive_2fps_calls", 120)) / max(1.0, dur)
    naive_calls = ts * naive_rate
    r7_calls = np.full_like(ts, float(s5.get("llm_calls", 0)))

    fig, ax = _new_fig(9.5, 4.8)
    _style_ax(ax)
    ax.plot(ts, naive_calls, color=PALETTE["red"], linewidth=2.6, label=f"Naive 2 FPS Polling (${s5.get('naive_2fps_cost_per_hr', 0):.2f}/hr notional)")
    ax.plot(ts, r7_calls, color=PALETTE["green"], linewidth=2.8, label=f"R7 4-Layer Local Gate ($0.00/hr, {int(s5.get('llm_calls', 0))} calls)")
    ax.fill_between(ts, r7_calls, naive_calls, color=PALETTE["red"], alpha=0.14)
    ax.set_xlabel("Idle Duration (seconds, blinking text cursor @ 500ms)")
    ax.set_ylabel("Cumulative VLM API Calls")
    ax.set_title("P4 Continuous Awareness (S5): Idle API Burn Eliminated ($0.00/hr)", fontsize=12, fontweight="bold")
    ax.legend(facecolor=PALETTE["panel"], edgecolor=PALETTE["grid"], labelcolor=PALETTE["text"])
    plt.tight_layout()
    fig.savefig(out)
    plt.close(fig)


def _chart_tradeoffs(to: dict[str, Any], out: Path) -> None:
    if not to:
        return
    fig, (ax1, ax2) = _new_fig(11.5, 5.0, 1, 2)
    _style_ax(ax1)
    _style_ax(ax2)

    # Left: Encode Pareto (encode ms vs payload KB)
    pareto = to.get("encode_pareto", [])
    if pareto:
        xs = [p["kb"] for p in pareto]
        ys = [p["encode_ms"]["p50"] for p in pareto]
        cs = [PALETTE["green"] if "LOW_RES" in p["label"] else PALETTE["blue"] if p["fmt"] == "jpeg" else PALETTE["red"] for p in pareto]
        ax1.scatter(xs, ys, c=cs, s=110, edgecolors="white", linewidth=0.8, zorder=4)
        offsets = [
            (-52, 16),   # 1280x720 PNG
            (-24, 18),   # 768x768 PNG
            (18, 22),    # 1280x720 JPEG Q85
            (16, 6),     # 1280x720 JPEG Q72
            (22, 34),    # 768x768 JPEG Q72 (default)
            (16, -12),   # 768x768 JPEG Q72 + LOW_RES
            (4, 16),     # 512x512 JPEG Q72 + LOW_RES
            (10, -4),    # 768x768 WebP Q72
        ]
        for idx, (p, x, y) in enumerate(zip(pareto, xs, ys)):
            dx, dy = offsets[idx % len(offsets)]
            short = p["label"].replace(" (default)", "").replace(" + LOW_RES", " (LOW)")
            ax1.annotate(
                short,
                (x, y),
                xytext=(dx, dy),
                textcoords="offset points",
                color=PALETTE["text"],
                fontsize=7.2,
                arrowprops=dict(arrowstyle="-", color=PALETTE["muted"], lw=0.6, alpha=0.8),
            )
        ax1.set_ylim(-5, max(ys) * 1.18)
        ax1.set_xlim(0, max(xs) * 1.15)
        ax1.set_xlabel("Payload Size (KB)")
        ax1.set_ylabel("CPU Encode Time p50 (ms)")
        ax1.set_title("Format & Resolution Encode Pareto", fontweight="bold")

    # Right: Transport / Local CPU overhead comparison
    items = [
        ("Silero VAD\n(32ms chunk)", to.get("audio_cpu", {}).get("silero_vad_chunk_ms", {}).get("p50", 0.0), PALETTE["green"]),
        ("Diff Gate\n(160x90 L1)", to.get("diff_gate_ms", {}).get("p50", 0.0), PALETTE["cyan"]),
        ("Staleness\n(T1+T2 ROI)", to.get("staleness_check_ms", {}).get("p50", 0.0), PALETTE["blue"]),
        ("WebRTC VP8\nLoopback", to.get("webrtc_loopback", {}).get("stats_ms", {}).get("p50", 0.0), PALETTE["purple"]),
        ("Direct CDP\nScreenshot", to.get("direct_capture_ms", {}).get("p50", 0.0), PALETTE["amber"]),
    ]
    bars = ax2.bar([i[0] for i in items], [i[1] for i in items], color=[i[2] for i in items], width=0.58)
    for b, (_, v, _) in zip(bars, items):
        ax2.text(b.get_x() + b.get_width() / 2, v + 0.6, f"{v:.2f}ms", ha="center", color=PALETTE["text"], fontsize=8, fontweight="bold")
    ax2.set_ylabel("p50 Latency (ms)")
    ax2.set_title("Local Subsystem & Capture Transport Costs", fontweight="bold")

    plt.suptitle("Measured Architectural Trade-Offs (Local Micro-Benchmarks)", color=PALETTE["text"], fontsize=13, fontweight="bold")
    fig.subplots_adjust(left=0.07, right=0.97, top=0.84, bottom=0.15, wspace=0.20)
    fig.savefig(out)
    plt.close(fig)


def _write_summary_md(summary: dict[str, Any], out: Path) -> None:
    h = summary["headline"]
    ab = summary["ablation_s1"]
    lines = [
        f"# Benchmark Summary ({summary['env'].get('mode', 'unknown')} — `{h['model']}`)",
        "",
        f"- **Headline `S1` Glass-to-Action:** `{h['r0_p50_ms']:.1f} ms` (`R0`) -> **`{h['r7_p50_ms']:.1f} ms` p50** / `{h['r7_p95_ms']:.1f} ms` p95 (`R7`) — **{h['speedup_x']}x faster (-{h['latency_reduction_pct']}%)**",
        f"- **Click Accuracy (`S1 R7`):** `{h['s1_click_accuracy_pct']}%`",
        f"- **Stale-Modal Rejection (`S3 R7`):** `{h['s3_stale_rejection_pct']}%`",
        f"- **Barge-In Cancel (`S4 R7`):** `{h['s4_bargein_cancel_p50_ms']} ms` p50, **`{h['s4_orphan_clicks']}` orphan clicks**",
        f"- **Idle Vision Burn (`S5 R7`):** `{h['s5_idle_calls']}` LLM calls (`${h['s5_idle_cost_per_hr']:.2f}/hr`)",
        "",
        "| Rung | p50 (ms) | p95 (ms) | p99 (ms) | TTFT p50 | Obs p50 | Prompt Tok | Output Tok | Hit % | Err px |",
        "| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for r, st in ab.items():
        g = st["glass_to_action_ms"]
        lines.append(
            f"| **{r}** | {g['p50']:.1f} | {g['p95']:.1f} | {g['p99']:.1f} | "
            f"{st['transport_ttft_ms']['p50']:.1f} | {st['observation_ms']['p50']:.1f} | "
            f"{st['prompt_tokens_mean']:.0f} | {st['completion_tokens_mean']:.0f} | "
            f"{st['click_accuracy_pct']:.1f}% | {st['pixel_error_mean_px']:.1f} |"
        )
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--input-dir", default="results/live")
    args = p.parse_args()
    res = analyze_dir(Path(args.input_dir))
    print(json.dumps(res["headline"], indent=2))
