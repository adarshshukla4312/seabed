"""Zero-quota offline evaluator for KingletGateONNX (@not_yet, @handoff, routing, and threshold sweeps).

Measures:
  1. Prefix-by-prefix streaming accuracy (e.g. "Can you export this PDF for me", incomplete vs complete clauses,
     polite tails, multi-step tasks, control-plane commands, and safety modifiers).
  2. Real session replay across recorded `results/desktop_sessions/session_*.jsonl` + `traces_*.jsonl`.
  3. Threshold sweep over `(prob_thresh, ny_thresh)` for both candidate-only and `candidate | @handoff`.

Usage:
  .\\.venv\\Scripts\\python.exe scripts/eval_kinglet_gate.py
  .\\.venv\\Scripts\\python.exe scripts/eval_kinglet_gate.py --save results/kinglet_gate_eval.json
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.kinglet_gate import GateCandidate, KingletGateONNX  # noqa: E402

_UI_LINE_RE = re.compile(r"^\[(\d+)\]\s+(\w+)@\d+,\d+\s+'([^']*)'")
_ROLE_REV = {
    "btn": "ButtonControl",
    "lnk": "HyperlinkControl",
    "edt": "EditControl",
    "tab": "TabItemControl",
    "mnu": "MenuItemControl",
    "lst": "ListItemControl",
    "chk": "CheckBoxControl",
    "cmb": "ComboBoxControl",
    "rad": "RadioButtonControl",
    "tre": "TreeItemControl",
    "sld": "SliderControl",
    "prg": "ProgressBarControl",
}


@dataclass(frozen=True)
class _FakeEl:
    idx: int
    control_type: str
    name: str


def _parse_prompt_snapshot(prompt_text: str) -> tuple[str, list[_FakeEl], list[tuple[int, str, str]], list[str]]:
    win_title = ""
    apps: list[str] = []
    els: list[_FakeEl] = []
    wins: list[tuple[int, str, str]] = []
    for raw in (prompt_text or "").splitlines():
        line = raw.strip()
        if line.startswith("Win:"):
            win_title = line[4:].strip()
        elif line.startswith("Apps:"):
            apps = [a.strip() for a in line[5:].split(",") if a.strip()]
        elif line.startswith("Open:"):
            for i, part in enumerate(line[5:].split(","), 1):
                p = part.strip()
                if not p:
                    continue
                m = re.match(r"^(.*?)\s*\[([^\]]+)\]$", p)
                if m:
                    wins.append((i, m.group(1).strip(), m.group(2).strip()))
                else:
                    wins.append((i, p, ""))
        else:
            m = _UI_LINE_RE.match(line)
            if m:
                els.append(_FakeEl(idx=int(m.group(1)), control_type=_ROLE_REV.get(m.group(2), m.group(2)), name=m.group(3)))
    return win_title, els, wins, apps


def _prefix_cases() -> list[tuple[str, list[GateCandidate], list[tuple[str, str]]]]:
    """Curated streaming prefix benchmarks spanning Kinglet's example + Windows desktop use cases."""
    apps = ["Notepad", "Brave", "Calculator", "Chrome", "File Explorer", "VS Code", "Command Prompt"]
    pdf_els = [
        _FakeEl(1, "MenuItemControl", "Export PDF"),
        _FakeEl(2, "ButtonControl", "Print"),
        _FakeEl(3, "ButtonControl", "Save"),
        _FakeEl(4, "ButtonControl", "Share"),
        _FakeEl(5, "ButtonControl", "New Tab"),
        _FakeEl(6, "ButtonControl", "Close tab"),
    ]
    wins = [
        (1, "Introducing Integration Graph - Brave", "brave.exe"),
        (2, "Untitled - Notepad", "Notepad.exe"),
        (3, "Calculator", "CalculatorApp.exe"),
    ]
    win_cands = KingletGateONNX.build_candidates(pdf_els, apps, win_title="Preview - report.pdf", open_windows=wins)
    menu_cands = [
        GateCandidate(id="menu:Export as PDF", kind="menu", text="Export as PDF", app="Preview"),
        GateCandidate(id="menu:Print", kind="menu", text="Print", app="Preview"),
        GateCandidate(id="menu:Save", kind="menu", text="Save", app="Preview"),
        GateCandidate(id="app:Notepad", kind="app", text="Notepad"),
        GateCandidate(id="app:Brave", kind="app", text="Brave"),
    ]
    return [
        ("Kinglet PDF (menu)", menu_cands, [
            ("Can", "hold"),
            ("Can you", "hold"),
            ("Can you export", "hold"),
            ("Can you export this", "hold"),
            ("Can you export this PDF", "go"),
            ("Can you export this PDF for", "hold"),
            ("Can you export this PDF for me", "go"),
        ]),
        ("Kinglet PDF (Win UIA)", win_cands, [
            ("Can", "hold"),
            ("Can you", "hold"),
            ("Can you export", "hold"),
            ("Can you export this", "hold"),
            ("Can you export this PDF", "go"),
            ("Can you export this PDF for", "hold"),
            ("Can you export this PDF for me", "go"),
        ]),
        ("Launch & focus", win_cands, [
            ("Open", "hold"),
            ("Open Notepad", "go"),
            ("Open Notepad.", "go"),
            ("Open Notepad please", "go"),
            ("Open Calculator", "go"),
            ("Open Calculator for me", "go"),
            ("Open Calculator thank you", "go"),
            ("Switch", "hold"),
            ("Switch to", "hold"),
            ("Switch to Brave", "go"),
            ("Switch to Brave browser", "go"),
            ("Switch back to Notepad", "go"),
        ]),
        ("Tabs & polite/safety modifiers", win_cands, [
            ("Open a", "hold"),
            ("Open a new", "hold"),
            ("Open a new tab", "go"),
            ("Close", "hold"),
            ("Close this", "hold"),
            ("Close this tab", "go"),
            ("Close this tab. Ask me before closing.", "go"),
            ("Close this window", "go"),
        ]),
        ("Multi-step & web", win_cands, [
            ("Summarize the", "hold"),
            ("Summarize the main heading", "hold"),
            ("Summarize the main heading and first paragraph to Notepad", "go"),
            ("Summarize the main heading and first paragraph and paste it to Notepad", "go"),
            ("Search the web for", "hold"),
            ("Search the web for current time in Tokyo", "go"),
            ("I want you to", "hold"),
            ("And paste it into", "hold"),
            ("And paste it into Notepad", "go"),
            ("Extract all of the content within this", "go"),
            ("Extract all of the content within this and paste it in Notepad", "go"),
        ]),
        ("Control plane & recall", win_cands, [
            ("Close Seabed", "go"),
            ("Close Seabed.", "go"),
            ("Quit Seabed", "go"),
            ("Wait stop", "go"),
            ("Stop the task", "go"),
            ("Stop that", "go"),
            ("What did you just do", "go"),
            ("What is on my clipboard", "go"),
            ("Read this page", "go"),
        ]),
    ]


def _load_real_replay_cases(session_dir: Path, max_cases: int = 120) -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []
    if not session_dir.exists():
        return cases
    for sess_path in sorted(session_dir.glob("session_*.jsonl")):
        sid = sess_path.stem.replace("session_", "")
        trace_path = session_dir / f"traces_{sid}.jsonl"
        first_trace: dict[int, dict[str, Any]] = {}
        if trace_path.exists():
            for line in trace_path.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                t = json.loads(line)
                cid = int(t.get("cmd_id") or 0)
                if cid and int(t.get("step_idx") or 0) == 1 and cid not in first_trace:
                    first_trace[cid] = t
        for line in sess_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            s = json.loads(line)
            tx = (s.get("transcript") or "").strip()
            if not tx:
                continue
            cid = int(s.get("cmd_id") or 0)
            tr = first_trace.get(cid)
            if tr is None or not tr.get("prompt_text"):
                continue
            win_title, els, wins, apps = _parse_prompt_snapshot(tr["prompt_text"])
            cands = KingletGateONNX.build_candidates(els, apps, win_title=win_title, open_windows=wins)
            cases.append({
                "session": sid,
                "cmd_id": cid,
                "transcript": tx,
                "win_title": win_title,
                "candidates": cands,
                "cache_key": f"rep|{sid}|{cid}",
                "outcome": str(s.get("outcome") or ""),
            })
    return cases[-max_cases:]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--session-dir", default="results/desktop_sessions")
    ap.add_argument("--save", default="")
    args = ap.parse_args()

    gate = KingletGateONNX()
    if not gate.load():
        print("KingletGateONNX model not found.", file=sys.stderr)
        return 1

    print(f"=== KINGLET GATE EVAL ({gate.model_path.name}, load={gate.load_ms:.1f}ms) ===")
    all_prefix_rows: list[dict[str, Any]] = []
    hold_ok = hold_tot = go_ok = go_tot = 0
    fast_cand_go = fast_ho_go = fast_hold_fp = 0
    for suite_name, cands, items in _prefix_cases():
        ck = f"suite|{suite_name}"
        gate.prewarm(ck, cands)
        print(f"\n[{suite_name}]")
        for text, expect in items:
            r = gate.score(text, cands, cache_key=ck, top_k=3)
            assert r is not None
            ok = (r.not_yet_prob >= 0.50) if expect == "hold" else (r.not_yet_prob < 0.50)
            if expect == "hold":
                hold_tot += 1
                hold_ok += int(ok)
                if r.not_yet_prob <= 0.12 and (r.best_candidate_prob >= 0.80 or r.handoff_prob >= 0.80):
                    fast_hold_fp += 1
            else:
                go_tot += 1
                go_ok += int(ok)
                if r.not_yet_prob <= 0.12 and r.best_candidate_prob >= 0.80:
                    fast_cand_go += 1
                elif r.not_yet_prob <= 0.12 and r.handoff_prob >= 0.80:
                    fast_ho_go += 1
            tag = "OK" if ok else ("EARLY" if expect == "hold" else "HELD")
            print(
                f"  {tag:5s} {text!r:56s} -> {r.top_choice:20s}({r.top_prob:.2f}) "
                f"ny={r.not_yet_prob:.2f} ho={r.handoff_prob:.2f} bc={r.best_candidate_id}({r.best_candidate_prob:.2f}) [{r.latency_ms:.1f}ms]"
            )
            all_prefix_rows.append({
                "suite": suite_name,
                "text": text,
                "expect": expect,
                "top_choice": r.top_choice,
                "top_prob": r.top_prob,
                "ny": r.not_yet_prob,
                "ho": r.handoff_prob,
                "none": r.none_prob,
                "bc_id": r.best_candidate_id,
                "bc_prob": r.best_candidate_prob,
                "ms": r.latency_ms,
            })

    tot = hold_tot + go_tot
    print(f"\n--- PREFIX SUMMARY ---")
    print(f"  Overall (ny<0.50): {hold_ok + go_ok}/{tot} ({100*(hold_ok+go_ok)/max(1,tot):.1f}%) | hold={hold_ok}/{hold_tot} | go={go_ok}/{go_tot}")
    print(f"  Fast-dispatch @ (p>=0.80, ny<=0.12): cand={fast_cand_go}/{go_tot}, +handoff={fast_cand_go+fast_ho_go}/{go_tot}, false_early_on_hold={fast_hold_fp}/{hold_tot}")

    print("\n--- THRESHOLD SWEEP (cand | handoff on prefix suite) ---")
    for p_th in (0.70, 0.75, 0.80, 0.85, 0.90):
        for ny_th in (0.08, 0.12, 0.18, 0.25):
            tp = sum(
                1 for x in all_prefix_rows
                if x["expect"] == "go" and x["ny"] <= ny_th and max(x["bc_prob"], x["ho"]) >= p_th
            )
            fp = sum(
                1 for x in all_prefix_rows
                if x["expect"] == "hold" and x["ny"] <= ny_th and max(x["bc_prob"], x["ho"]) >= p_th
            )
            print(f"  p>={p_th:.2f} ny<={ny_th:.2f} -> fast_go={tp:2d}/{go_tot} ({100*tp/max(1,go_tot):4.1f}%) | hold_fp={fp}/{hold_tot}")

    replay_cases = _load_real_replay_cases(Path(args.session_dir))
    rep_rows: list[dict[str, Any]] = []
    if replay_cases:
        print(f"\n--- REAL SESSION REPLAY ({len(replay_cases)} recorded commands) ---")
        cand_hit = ho_hit = ny_held = other_miss = 0
        for rc in replay_cases:
            r = gate.score(rc["transcript"], rc["candidates"], cache_key=rc["cache_key"], top_k=2)
            if r is None:
                continue
            if r.not_yet_prob <= 0.12 and r.best_candidate_prob >= 0.80:
                disp = "fast_cand"
                cand_hit += 1
            elif r.not_yet_prob <= 0.12 and r.handoff_prob >= 0.80:
                disp = "fast_handoff"
                ho_hit += 1
            elif r.not_yet_prob >= 0.50:
                disp = "ny_held"
                ny_held += 1
            else:
                disp = "cloud_eot"
                other_miss += 1
            rep_rows.append({
                "session": rc["session"],
                "cmd_id": rc["cmd_id"],
                "transcript": rc["transcript"],
                "disp": disp,
                "top_choice": r.top_choice,
                "top_prob": r.top_prob,
                "ny": r.not_yet_prob,
                "ho": r.handoff_prob,
                "bc_prob": r.best_candidate_prob,
                "ms": r.latency_ms,
            })
        n_rep = len(rep_rows)
        print(
            f"  fast_cand={cand_hit}/{n_rep} | fast_handoff={ho_hit}/{n_rep} | "
            f"total_fast={cand_hit+ho_hit}/{n_rep} ({100*(cand_hit+ho_hit)/max(1,n_rep):.1f}%) | "
            f"ny_held={ny_held}/{n_rep} | cloud_eot={other_miss}/{n_rep}"
        )
        # Show up to 12 ny_held examples so we know exactly what to improve or fine-tune.
        held_samples = [x for x in rep_rows if x["disp"] == "ny_held"][-12:]
        if held_samples:
            print("  Sample ny_held real commands:")
            for x in held_samples:
                print(f"    {x['session']}#{x['cmd_id']} ny={x['ny']:.2f} top={x['top_choice']}({x['top_prob']:.2f}) | {x['transcript']!r}")

    if args.save:
        out_p = Path(args.save)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(
            json.dumps({
                "prefix_summary": {
                    "hold_ok": hold_ok,
                    "hold_tot": hold_tot,
                    "go_ok": go_ok,
                    "go_tot": go_tot,
                    "fast_cand_go": fast_cand_go,
                    "fast_ho_go": fast_ho_go,
                    "fast_hold_fp": fast_hold_fp,
                },
                "prefix_rows": all_prefix_rows,
                "replay_rows": rep_rows,
            }, indent=2),
            encoding="utf-8",
        )
        print(f"\nSaved -> {out_p}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
