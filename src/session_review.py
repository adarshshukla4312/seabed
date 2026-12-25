"""Read-only Seabed session reviewer & root-cause attribution helper.

Correlates session_<id>.jsonl (PhaseTrace), traces_<id>.jsonl (StepTrace),
and audio_<id>/manifest.jsonl (WAV clips + VAD + STT confidence).

Usage:
  .\\.venv\\Scripts\\python.exe -m src.session_review            # latest session
  .\\.venv\\Scripts\\python.exe -m src.session_review 20261223_200357
"""

from __future__ import annotations

import argparse
import json
import math
from collections import Counter
from pathlib import Path
from typing import Any


def _load_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    rows: list[dict[str, Any]] = []
    for ln in path.read_text(encoding="utf-8", errors="replace").splitlines():
        s = ln.strip()
        if not s:
            continue
        try:
            obj = json.loads(s)
            if isinstance(obj, dict):
                rows.append(obj)
        except json.JSONDecodeError:
            continue
    return rows


def _pct(values: list[float], pct: float) -> float:
    xs = sorted(v for v in values if v is not None and not math.isnan(v))
    if not xs:
        return 0.0
    if len(xs) == 1:
        return round(float(xs[0]), 1)
    k = (len(xs) - 1) * (pct / 100.0)
    lo, hi = math.floor(k), math.ceil(k)
    if lo == hi:
        return round(float(xs[int(k)]), 1)
    return round(float(xs[lo] * (hi - k) + xs[hi] * (k - lo)), 1)


def _resolve_session_id(log_dir: Path, target: str) -> str:
    if target:
        p = Path(target)
        stem = p.stem if p.suffix == ".jsonl" else target
        if stem.startswith("session_"):
            return stem[len("session_") :]
        if stem.startswith("traces_"):
            return stem[len("traces_") :]
        if stem.startswith("audio_"):
            return stem[len("audio_") :]
        return stem
    sessions = sorted(log_dir.glob("session_*.jsonl"), key=lambda x: x.stat().st_mtime, reverse=True)
    if not sessions:
        raise FileNotFoundError(f"No session_*.jsonl files found in {log_dir}")
    return sessions[0].stem[len("session_") :]


def _attribute_command(row: dict[str, Any], steps: list[dict[str, Any]], clip: dict[str, Any] | None) -> list[str]:
    flags: list[str] = []
    outcome = str(row.get("outcome") or "")
    if outcome in ("parse_error", "error") or outcome.startswith("http_"):
        flags.append(f"outcome={outcome}")
    if outcome == "cancelled":
        flags.append("barge_in_cancelled")
    if float(row.get("stt_ms") or 0.0) > 800.0:
        flags.append(f"slow_stt({row['stt_ms']:.0f}ms)")
    if float(row.get("llm_first_cmd_ms") or 0.0) > 900.0:
        flags.append(f"slow_llm({row['llm_first_cmd_ms']:.0f}ms)")
    alp = float(row.get("stt_avg_logprob") or 0.0)
    if alp != 0.0 and alp < -0.55:
        flags.append(f"low_stt_conf(avg_lp={alp:.2f})")
    nsp = float(row.get("stt_no_speech_prob") or 0.0)
    if nsp > 0.45:
        flags.append(f"high_no_speech({nsp:.2f})")
    for st in steps:
        hs = int(st.get("http_status") or 0)
        if hs == 429 or hs >= 500:
            flags.append(f"step{st.get('step_idx')}:http_{hs}({st.get('provider')}/{st.get('model')})")
        sf = st.get("flags") or {}
        if sf.get("auto_vision"):
            flags.append(f"step{st.get('step_idx')}:auto_vision(stuck={st.get('stuck_count', 0)})")
        if int(st.get("stuck_count") or 0) >= 2:
            flags.append(f"step{st.get('step_idx')}:stuck={st.get('stuck_count')}")
        for ast in st.get("action_statuses") or []:
            if ast in ("stale", "blocked", "failed", "unsupported"):
                flags.append(f"step{st.get('step_idx')}:act_{ast}")
        if st.get("error"):
            flags.append(f"step{st.get('step_idx')}:err")
    if clip and float(clip.get("speech_dur_ms") or 0.0) > 0 and float(clip.get("duration_ms") or 0.0) <= float(clip.get("speech_dur_ms") or 0.0) + 420.0:
        flags.append("tight_clip_onset")
    return flags


def format_review(log_dir: Path, session_id: str) -> str:
    sess_path = log_dir / f"session_{session_id}.jsonl"
    trace_path = log_dir / f"traces_{session_id}.jsonl"
    turn_path = log_dir / f"turn_decisions_{session_id}.jsonl"
    audio_dir = log_dir / f"audio_{session_id}"
    man_path = audio_dir / "manifest.jsonl"

    rows = _load_jsonl(sess_path)
    steps = _load_jsonl(trace_path)
    turns = _load_jsonl(turn_path)
    clips = _load_jsonl(man_path)

    steps_by_cmd: dict[int, list[dict[str, Any]]] = {}
    for st in steps:
        steps_by_cmd.setdefault(int(st.get("cmd_id") or 0), []).append(st)
    turns_by_cmd: dict[int, list[dict[str, Any]]] = {}
    for td in turns:
        turns_by_cmd.setdefault(int(td.get("cmd_id") or 0), []).append(td)
    clips_by_cmd: dict[int, dict[str, Any]] = {}
    for cl in clips:
        cid = int(cl.get("cmd_id") or 0)
        if cid > 0:
            clips_by_cmd[cid] = cl

    out_counts = Counter(str(r.get("outcome") or "unknown") for r in rows)
    clip_counts = Counter(str(c.get("event") or "unknown") for c in clips)
    ok_rows = [r for r in rows if r.get("outcome") == "ok"]
    within_800 = sum(1 for r in ok_rows if r.get("within_budget"))
    total_cost = sum(float(r.get("cost_usd") or 0.0) for r in rows)

    lines: list[str] = [
        f"=== SEABED SESSION REVIEW: {session_id} ===",
        f"  session : {sess_path} ({len(rows)} cmds)",
        f"  traces  : {trace_path} ({len(steps)} step traces)" + ("" if trace_path.exists() else " [missing - older run]"),
        f"  turns   : {turn_path} ({len(turns)} turn decisions)" + ("" if turn_path.exists() else " [missing - older run]"),
        f"  audio   : {audio_dir} ({len(clips)} clips)" + ("" if audio_dir.exists() else " [missing]"),
        f"  outcomes: {dict(out_counts)} | <=800ms: {within_800}/{len(ok_rows)} | cost=${total_cost:.6f}",
    ]
    if clips:
        lines.append(f"  clips   : {dict(clip_counts)}")
    if turns:
        td_counts = Counter(f"{t.get('kind')}:{t.get('choice')}" for t in turns)
        td_lats = [float(t.get("latency_ms") or 0.0) for t in turns if float(t.get("latency_ms") or 0.0) > 0]
        fail_opens = sum(1 for t in turns if t.get("fail_open"))
        lines.append(
            f"  turn_clf: {dict(td_counts)} | p50={_pct(td_lats, 50):.1f}ms p95={_pct(td_lats, 95):.1f}ms | fail_open={fail_opens}"
        )

    if ok_rows:
        lines.append("  latency (p50 / p95 ms):")
        for label, key in (
            ("vad_end", "vad_endpoint_ms"),
            ("stt", "stt_ms"),
            ("obs", "obs_wait_ms"),
            ("settle", "settle_total_ms"),
            ("llm_ttft", "llm_ttft_ms"),
            ("llm_1st", "llm_first_cmd_ms"),
            ("vision", "vision_fallback_ms"),
            ("exec", "exec_ms"),
            ("e2e_post", "e2e_post_vad_ms"),
            ("e2e_spch", "e2e_from_speech_end_ms"),
        ):
            vals = [float(r.get(key) or 0.0) for r in ok_rows]
            if any(v > 0 for v in vals) or key in ("stt", "llm_1st", "e2e_spch"):
                lines.append(f"    {label:9s}: p50={_pct(vals, 50):6.1f}  p95={_pct(vals, 95):6.1f}")

    attr_counter: Counter[str] = Counter()
    lines.append("\n--- COMMAND TIMELINE ---")
    for r in rows:
        cid = int(r.get("cmd_id") or 0)
        cst = steps_by_cmd.get(cid, [])
        cl = clips_by_cmd.get(cid)
        flags = _attribute_command(r, cst, cl)
        for fl in flags:
            attr_counter[fl.split("(", 1)[0]] += 1
        lines.append(
            f"[#{cid} {str(r.get('outcome','')).upper():13s}] "
            f"{r.get('transcript','')!r} -> {r.get('summary','')!r}"
        )
        lines.append(
            f"  steps={r.get('steps_executed',1)} e2e={float(r.get('e2e_from_speech_end_ms') or 0):.0f}ms "
            f"(vad={float(r.get('vad_endpoint_ms') or 0):.0f} stt={float(r.get('stt_ms') or 0):.0f} "
            f"llm={float(r.get('llm_first_cmd_ms') or 0):.0f} vis={float(r.get('vision_fallback_ms') or 0):.0f} "
            f"settle={float(r.get('settle_total_ms') or 0):.0f} exec={float(r.get('exec_ms') or 0):.0f}) "
            f"prov={r.get('provider')}/{r.get('model')} win={str(r.get('win_title',''))[:32]!r}"
        )
        if cl:
            lines.append(
                f"  audio: {cl.get('file')} event={cl.get('event')} dur={cl.get('duration_ms')}ms "
                f"rms={cl.get('rms')} conf={cl.get('stt_confidence') or {}}"
            )
        for td in turns_by_cmd.get(cid, []):
            fo = " FAIL_OPEN" if td.get("fail_open") else ""
            g_part = (
                f" gate={td.get('gate_top')}(ny={td.get('gate_not_yet')},{td.get('gate_ms')}ms)"
                if td.get("gate_top")
                else ""
            )
            ev_part = f" eval={td.get('eval_ms')}ms" if float(td.get("eval_ms") or 0.0) > 0 else ""
            sp_part = " SPEC" if td.get("spec_eot_hit") else ""
            lines.append(
                f"  turn_clf: {td.get('kind')}->{td.get('choice')} (conf={td.get('confidence')}, "
                f"ms={td.get('latency_ms')}{ev_part}, disp={td.get('disposition')}{g_part}{sp_part}{fo})"
            )
        if cst:
            for st in cst:
                raw_1 = " | ".join(ln.strip() for ln in str(st.get("raw_output") or "").splitlines() if ln.strip())[:100]
                tool_1 = " ".join(str(st.get("tool_notes") or "").split())[:90]
                sf = [
                    f"{k}={v}" if isinstance(v, str) else k
                    for k, v in (st.get("flags") or {}).items()
                    if v
                ]
                asts = [s for s in (st.get("action_statuses") or []) if s and s != "done"]
                lines.append(
                    f"    step {st.get('step_idx')}.{st.get('phase')}: {st.get('provider')}/{st.get('model')} "
                    f"http={st.get('http_status')} ttft={st.get('ttft_ms')}ms tot={st.get('llm_total_ms')}ms "
                    f"tok={st.get('prompt_tokens')}/{st.get('completion_tokens')} "
                    f"ui={st.get('ui_content_count')}/{st.get('ui_element_count')} "
                    f"raw={raw_1!r}"
                    + (f" tool={tool_1!r}" if tool_1 else "")
                    + (f" status={asts}" if asts else "")
                    + (f" flags={sf}" if sf else "")
                )
        elif r.get("raw_output"):
            raw_1 = " | ".join(ln.strip() for ln in str(r.get("raw_output") or "").splitlines() if ln.strip())[:100]
            lines.append(f"    raw={raw_1!r}")
        if flags:
            lines.append(f"  !! ATTRIBUTION: {', '.join(flags)}")

    if attr_counter:
        lines.append("\n--- ATTRIBUTION SUMMARY ---")
        for k, cnt in attr_counter.most_common():
            lines.append(f"  {cnt:2d}x  {k}")
    unattached = turns_by_cmd.get(0, [])
    if unattached:
        lines.append("\n--- HELD / STOP TURN DECISIONS ---")
        for td in unattached:
            fo = " FAIL_OPEN" if td.get("fail_open") else ""
            lines.append(
                f"  {td.get('kind')}->{td.get('choice')} (conf={td.get('confidence')}, "
                f"ms={td.get('latency_ms')}, disp={td.get('disposition')}{fo}) | {td.get('input_text', '')!r}"
            )
    return "\n".join(lines)


def main() -> None:
    p = argparse.ArgumentParser(description="Review & attribute a Seabed session log + step traces + audio manifest")
    p.add_argument("target", nargs="?", default="", help="Session ID or JSONL path (default: latest)")
    p.add_argument("--log-dir", default="results/desktop_sessions")
    args = p.parse_args()
    log_dir = Path(args.log_dir)
    sid = _resolve_session_id(log_dir, args.target)
    print(format_review(log_dir, sid))


if __name__ == "__main__":
    main()
