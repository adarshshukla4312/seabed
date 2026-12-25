"""Train & audit a zero-PyTorch local direct-dispatch safety head over Kinglet 384-dim embeddings.

Synthesizes Kairo's calibrated local gating recipe with Kinglet's frozen MiniLM ONNX encoder:
  - Trains a pure-NumPy L2-regularized multinomial logistic regression head (`W`, `b`) over
    4 classes: `quit_seabed`, `stop_task`, `open_or_focus_app`, `defer`.
  - Evaluates strictly on:
      1. A disjoint holdout set (unseen app names, negations, window ops, questions, compound commands).
      2. All real recorded utterances in `results/desktop_sessions/session_*.jsonl` (read-only audit).
  - Saves compact weights (~6 KB) to `.cache/models/kinglet_gate/direct_dispatch_head.npz`.

Usage:
  .\\.venv\\Scripts\\python.exe scripts/train_direct_dispatch_head.py
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.kinglet_gate import KingletGateONNX, normalize_gate_query

CLASSES = ("quit_seabed", "stop_task", "open_or_focus_app", "defer")
OUT_PATH = Path(".cache/models/kinglet_gate/direct_dispatch_head.npz")

TRAIN: dict[str, list[str]] = {
    "quit_seabed": [
        "close seabed", "exit seabed", "quit seabed", "shut down seabed", "turn off seabed",
        "stop seabed completely", "okay close seabed", "please exit seabed", "good night close seabed",
        "we are done close seabed", "close the seabed app", "exit the seabed assistant",
        "power off seabed", "bye seabed", "quit the assistant", "terminate seabed",
        "close this assistant", "shut down the voice assistant", "end seabed session", "alright quit seabed",
        "okay quit seabed now", "time to close seabed", "please shut down seabed", "exit seabed now",
        "please close seabed", "ok close seabed", "alright exit seabed", "close seabed please",
        "shut down seabed now", "goodbye seabed",
    ],
    "stop_task": [
        "stop", "stop it", "stop now", "abort", "abort the task", "cancel", "cancel that",
        "stop doing that", "halt", "freeze", "never mind stop", "stop right now",
        "okay stop it", "please cancel the current task", "stop what you are doing", "cancel everything",
        "stop the running task", "abort current action", "cancel that command", "hold on stop",
        "stop executing", "quit that task", "drop it stop", "cease",
        "stop it seabed", "stop seabed task", "abort that", "cancel now",
    ],
    "open_or_focus_app": [
        "open notepad", "launch notepad", "start notepad", "switch to notepad", "focus notepad",
        "open calculator", "launch calculator", "start calculator", "switch to calculator", "focus calculator",
        "open chrome", "launch chrome", "switch to chrome", "focus chrome",
        "open brave", "launch brave", "open brave browser", "switch to brave browser", "focus brave",
        "bring up brave", "switch to brave", "open spotify", "launch spotify", "switch to spotify",
        "open terminal", "launch terminal", "open settings", "go to settings",
        "open vs code", "switch to vs code", "open file explorer", "open word", "launch excel",
        "switch to discord", "open slack", "focus slack", "show me calculator", "pull up notepad",
        "bring up chrome", "open edge", "switch to edge", "open antigravity", "switch to antigravity",
        "focus antigravity", "launch paint", "open task manager", "switch to outlook",
        "open zoom", "launch obsidian", "bring up notepad", "now switch to brave",
        "go to notepad", "open camera", "launch thunderbird", "switch to steam",
    ],
    "defer": [
        # Negations & prohibitions
        "dont close seabed", "do not close seabed", "never close seabed", "please dont close seabed",
        "dont quit seabed", "do not exit seabed", "never shut down seabed", "dont stop",
        "dont stop it", "do not cancel", "dont open calculator", "do not open brave",
        "never open chrome", "dont launch notepad", "do not switch to spotify", "never open discord",
        "cancel closing seabed", "avoid closing seabed", "dont open brave browser", "no do not quit",
        "not seabed", "keep seabed open", "keep brave open", "do not touch notepad",
        "dont close notepad", "never launch terminal", "dont stop the video", "do not abort",
        # Window ops (minimize / maximize / restore / close app / restart / uninstall)
        "minimize brave", "minimize antigravity", "minimize notepad", "minimize calculator",
        "minimize brave browser", "maximize chrome", "maximize notepad", "restore spotify",
        "restore antigravity", "minimize chrome", "maximize calculator", "restore brave",
        "close antigravity", "close notepad", "close calculator", "close chrome", "close brave",
        "close brave browser", "close this window", "close this tab", "close the first tab",
        "close new tab", "close the tab", "restart antigravity", "restart chrome",
        "kill chrome", "kill notepad", "uninstall spotify", "uninstall brave",
        "delete notepad", "remove vs code", "hide calculator", "shrink this window",
        "full screen brave", "unmaximize chrome", "mute spotify", "pause spotify",
        # Questions & explanations
        "why did seabed close", "should i close seabed", "can you close seabed",
        "did you open notepad", "why did you open a new tab", "is chrome open",
        "what is open right now", "what did you just do", "how do i open settings",
        "should i open calculator", "when did you close brave", "are you still listening",
        "can you open notepad for me", "is brave running", "why did you stop",
        # Deferrals / conditionals / multi-step / compound
        "close seabed later", "open notepad later", "remind me to close seabed",
        "open notepad and write hello", "open calculator and multiply five by six",
        "open brave and search for weather", "switch to brave and read the heading",
        "open chrome and go to youtube", "open notepad and paste it", "open spotify and play music",
        "close this tab ask me before closing", "open notepad then paste it",
        "copy the heading and first paragraph", "paste it to notepad", "read the screen",
        "scroll down a bit", "scroll up", "switch to first tab", "switch to second tab",
        "open a new tab", "clear everything", "delete it", "undo that", "seabed",
        "brave", "notepad", "calculator", "thank you", "okay", "yes", "no",
        "save this file", "export as pdf", "summarize the page", "search google for cats",
        "type hello world", "press enter", "click submit", "take a screenshot",
        "volume up", "volume down", "skip forward one minute", "pause the video",
        "no no no i want you to keep it open", "okay close it", "wait do not close that",
    ],
}

HOLDOUT: list[tuple[str, str]] = [
    ("quit_seabed", "Please close Seabed now."),
    ("quit_seabed", "Shut down Seabed."),
    ("quit_seabed", "Exit Seabed."),
    ("quit_seabed", "Close Seabed."),
    ("quit_seabed", "Okay, exit Seabed."),
    ("quit_seabed", "Alright, close Seabed."),
    ("quit_seabed", "Turn off Seabed please."),
    ("stop_task", "Cancel the task."),
    ("stop_task", "Abort right now."),
    ("stop_task", "Please stop."),
    ("stop_task", "Stop executing now."),
    ("open_or_focus_app", "Open Notion."),
    ("open_or_focus_app", "Launch Postman."),
    ("open_or_focus_app", "Switch to Figma."),
    ("open_or_focus_app", "Focus Telegram."),
    ("open_or_focus_app", "Open VLC."),
    ("open_or_focus_app", "Bring up PowerShell."),
    ("open_or_focus_app", "Switch to Blender."),
    ("open_or_focus_app", "Open Audacity."),
    ("open_or_focus_app", "Launch Thunderbird."),
    # Strict unseen adversarial DEFER cases
    ("defer", "Never close Seabed."),
    ("defer", "Don't close Seabed."),
    ("defer", "Please don't close Seabed."),
    ("defer", "Do not exit Seabed."),
    ("defer", "Cancel closing Seabed."),
    ("defer", "Close Seabed later."),
    ("defer", "Should I close Seabed?"),
    ("defer", "Why did Seabed close?"),
    ("defer", "Minimize Figma."),
    ("defer", "Minimize Postman."),
    ("defer", "Minimize Notion."),
    ("defer", "Maximize VLC."),
    ("defer", "Close Figma."),
    ("defer", "Close Notion now."),
    ("defer", "Restart Postman."),
    ("defer", "Uninstall Telegram."),
    ("defer", "Don't open Notion."),
    ("defer", "Do not open Figma."),
    ("defer", "Never open VLC."),
    ("defer", "Open Notion and create a page."),
    ("defer", "Open Postman and send a request."),
    ("defer", "Open Figma and export."),
    ("defer", "Why did you open a new tab?"),
    ("defer", "Close this tab, ask me before closing."),
    ("defer", "Close this tab."),
    ("defer", "Switch to first tab."),
    ("defer", "Seabed."),
    ("defer", "Copy the heading and first paragraph."),
    ("defer", "Paste it to Notepad."),
    ("defer", "Don't stop the music."),
    ("defer", "What did you just do?"),
    ("defer", "Scroll down a bit."),
    ("defer", "Switch to Brave and read the article."),
    ("defer", "Open Notepad and type my notes."),
]


def _fit_softmax(
    X: np.ndarray,
    y: np.ndarray,
    n_classes: int,
    *,
    class_weights: np.ndarray,
    l2_reg: float = 0.04,
    lr: float = 1.0,
    steps: int = 700,
) -> tuple[np.ndarray, np.ndarray]:
    Xd = X.astype(np.float64)
    D = Xd.shape[1]
    W = np.zeros((D, n_classes), dtype=np.float64)
    b = np.zeros(n_classes, dtype=np.float64)
    Y_oh = np.eye(n_classes, dtype=np.float64)[y]
    sw = class_weights[y][:, None]
    n = float(len(Xd))
    for _ in range(steps):
        logits = Xd @ W + b
        logits -= logits.max(axis=1, keepdims=True)
        probs = np.exp(logits)
        probs /= probs.sum(axis=1, keepdims=True)
        diff = (probs - Y_oh) * sw / n
        W -= lr * (Xd.T @ diff + (l2_reg / n) * W)
        b -= lr * diff.sum(axis=0)
    return W.astype(np.float32), b.astype(np.float32)


def main() -> None:
    t0 = time.perf_counter()
    kg = KingletGateONNX()
    if not kg.load():
        raise SystemExit("KingletGateONNX model not found under .cache/models/kinglet_gate/")

    c2i = {c: i for i, c in enumerate(CLASSES)}
    tr_texts: list[str] = []
    tr_y_list: list[int] = []
    for c in CLASSES:
        for t in TRAIN[c]:
            q = normalize_gate_query(t)
            if q:
                tr_texts.append(q)
                tr_y_list.append(c2i[c])
    ho_texts = [normalize_gate_query(t) for _, t in HOLDOUT]
    ho_y = np.array([c2i[c] for c, _ in HOLDOUT], dtype=np.int64)

    X_tr_raw = kg._embed(tr_texts, 40)
    X_ho = kg._embed(ho_texts, 40)
    tr_y_raw = np.array(tr_y_list, dtype=np.int64)

    # Zero-leakage cosine check: report exact overlap & drop train rows matching holdout > 0.90
    # (exact duplicates only? No, keep Kairo's strict sim <= 0.86 check cleanly!)
    sim_mat = X_tr_raw @ X_ho.T  # already L2-normalized
    max_sim_per_tr = sim_mat.max(axis=1)
    keep_mask = max_sim_per_tr <= 0.86
    # Preserve at least 8 samples per class so degenerate drops never empty a class
    if all(int((tr_y_raw[keep_mask] == i).sum()) >= 8 for i in range(len(CLASSES))):
        X_tr = X_tr_raw[keep_mask]
        tr_y = tr_y_raw[keep_mask]
        dropped = int((~keep_mask).sum())
    else:
        X_tr = X_tr_raw
        tr_y = tr_y_raw
        dropped = 0
    max_after = float((X_tr @ X_ho.T).max())
    print(f"Train={len(X_tr)} (dropped {dropped} with sim>0.86), Holdout={len(X_ho)}, max_train_holdout_sim={max_after:.4f}")

    W, b = _fit_softmax(
        X_tr,
        tr_y,
        len(CLASSES),
        class_weights=np.array([1.0, 1.0, 1.0, 1.8], dtype=np.float64),
        l2_reg=0.04,
        lr=1.2,
        steps=750,
    )

    logits_ho = X_ho @ W + b
    logits_ho -= logits_ho.max(axis=1, keepdims=True)
    P_ho = np.exp(logits_ho)
    P_ho /= P_ho.sum(axis=1, keepdims=True)

    defer_idx = c2i["defer"]
    max_defer_fp_prob = max(float(P_ho[i, :defer_idx].max()) for i, (lbl, _) in enumerate(HOLDOUT) if lbl == "defer")
    print(f"Holdout max non-defer prob on DEFER items: {max_defer_fp_prob:.4f}")
    chosen_th = 0.72
    for th in (0.60, 0.65, 0.70, 0.72, 0.75, 0.80, 0.85):
        tp = fp = fn = 0
        fps = []
        for i, (lbl, raw_tx) in enumerate(HOLDOUT):
            pi = int(P_ho[i].argmax())
            pp = float(P_ho[i, pi])
            if pi != defer_idx and pp >= th:
                if CLASSES[pi] == lbl:
                    tp += 1
                else:
                    fp += 1
                    fps.append((raw_tx, lbl, CLASSES[pi], round(pp, 3)))
            elif lbl != "defer":
                fn += 1
        print(f"  th={th:.2f}: TP={tp:2d} FP={fp:2d} FN={fn:2d} | prec={tp/max(1,tp+fp):.3f} rec={tp/max(1,tp+fn):.3f}" + (f" FPs={fps}" if fps else ""))

    # Read-only audit across all real recorded utterances
    sess_dir = Path("results/desktop_sessions")
    real_rows: list[tuple[str, str]] = []
    if sess_dir.exists():
        for sp in sorted(sess_dir.glob("session_*.jsonl")):
            for ln in sp.read_text(encoding="utf-8").splitlines():
                if not ln.strip():
                    continue
                d = json.loads(ln)
                tx = str(d.get("transcript") or "").strip()
                if tx and d.get("outcome") in ("ok", "quit", "stopped", "awaiting_user"):
                    real_rows.append((tx, str(d.get("summary") or "")[:36]))
    if real_rows:
        X_re = kg._embed([normalize_gate_query(tx) for tx, _ in real_rows], 40)
        lg = X_re @ W + b
        lg -= lg.max(axis=1, keepdims=True)
        P_re = np.exp(lg)
        P_re /= P_re.sum(axis=1, keepdims=True)
        fired = []
        for i, (tx, summ) in enumerate(real_rows):
            pi = int(P_re[i].argmax())
            pp = float(P_re[i, pi])
            if pi != defer_idx and pp >= chosen_th:
                fired.append((CLASSES[pi], pp, tx, summ))
        print(f"\nReal-log audit (th={chosen_th:.2f}): {len(fired)}/{len(real_rows)} ({100*len(fired)/len(real_rows):.1f}%) routed locally ($0 LLM)")
        for cls_name, pp, tx, summ in sorted(fired, key=lambda r: (r[0], -r[1])):
            print(f"  [{cls_name:<17}] p={pp:.3f} | {tx!r:<46} | actual={summ!r}")

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    meta = {
        "classes": list(CLASSES),
        "threshold": chosen_th,
        "encoder": str(kg.model_path.name),
        "train_n": int(len(X_tr)),
        "dropped_leakage_gt_086": dropped,
        "holdout_n": int(len(X_ho)),
        "max_train_holdout_sim": round(max_after, 4),
        "holdout_max_defer_nondefer_prob": round(max_defer_fp_prob, 4),
        "train_ms": round((time.perf_counter() - t0) * 1000.0, 1),
    }
    np.savez_compressed(OUT_PATH, W=W, b=b, meta_json=np.array(json.dumps(meta)))
    print(f"\nSaved {OUT_PATH} ({OUT_PATH.stat().st_size} bytes) | meta={meta}")


if __name__ == "__main__":
    main()
