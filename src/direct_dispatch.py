"""Calibrated local direct-dispatch micro-policy (Phase 3 Two-Speed Architecture).

Synthesizes Kairo's calibrated local gating pattern with Kinglet's frozen 384-dim INT8 ONNX encoder:
  - Scores the normalized query embedding with a compact pure-NumPy L2-regularized softmax safety head
    (`direct_dispatch_head.npz`, ~6.5 KB, ~0.02 ms CPU, zero PyTorch).
  - Requires DUAL consensus between:
      1. The safety head (`quit_seabed`, `stop_task`, or `open_or_focus_app` >= calibrated threshold,
         rejecting negations, window ops like minimize/close/restart, questions, and compound clauses).
      2. Kinglet's candidate match (`sys:quit`, `sys:stop`, or `app:*`/`win:*` with high confidence).
  - When approved, Seabed executes immediately in ~1-20 ms with $0 cloud LLM latency/cost,
    falling through cleanly to GeneralPlanner for everything ambiguous, compound, or destructive.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import numpy as np

DEFAULT_HEAD_PATH = Path(".cache/models/kinglet_gate/direct_dispatch_head.npz")
DirectKind = Literal["quit", "stop", "app"]


def _canon_app_stem(raw: str) -> str:
    s = (raw or "").strip().lower()
    if s.endswith(".exe"):
        s = s[:-4]
    return " ".join(s.replace("_", " ").replace("-", " ").split())


def _aggregated_app_target_prob(kinglet_result: Any, top_choice: str, top_prob: float) -> tuple[float, str]:
    """Sum softmax probability across equivalent `app:<X>` and `win:<X>` candidates for the same app.

    When an app is already open, Kinglet places both `app:Brave` and `win:brave` in the same softmax,
    splitting ~0.99 mass (e.g. 0.62 + 0.38). Aggregating equivalent targets recovers true confidence.
    """
    raw_target = top_choice.split(":", 1)[1].strip() if ":" in top_choice else ""
    canon = _canon_app_stem(raw_target)
    if not canon:
        return top_prob, raw_target
    shortlist = list(getattr(kinglet_result, "shortlist", None) or [])
    if not shortlist:
        return top_prob, raw_target

    # Also learn the canonical app name from matching window detail suffix (e.g. '... - Brave').
    matched_stems: set[str] = {canon}
    preferred_target = raw_target
    if top_choice.startswith("win:"):
        for cand, _p in shortlist:
            if getattr(cand, "id", "") == top_choice:
                det = str(getattr(cand, "detail", "") or "")
                if " - " in det:
                    tail = _canon_app_stem(det.rsplit(" - ", 1)[-1])
                    if tail:
                        matched_stems.add(tail)
                elif det:
                    det_stem = _canon_app_stem(det)
                    if det_stem:
                        matched_stems.add(det_stem)
                break

    total_prob = 0.0
    seen_ids: set[str] = set()
    for cand, p in shortlist:
        cid = str(getattr(cand, "id", "") or "")
        if not cid or cid in seen_ids or not cid.startswith(("app:", "win:")):
            continue
        c_raw = cid.split(":", 1)[1].strip()
        c_stem = _canon_app_stem(c_raw)
        c_text_stem = _canon_app_stem(str(getattr(cand, "text", "") or ""))
        det = str(getattr(cand, "detail", "") or "")
        det_tail = _canon_app_stem(det.rsplit(" - ", 1)[-1]) if " - " in det else _canon_app_stem(det)
        c_stems = {s for s in (c_stem, c_text_stem, det_tail) if s}
        if c_stems & matched_stems:
            seen_ids.add(cid)
            total_prob += float(p)
            # Prefer clean installed `app:<Name>` display target over raw exe stem when both match.
            if cid.startswith("app:") and c_raw and top_choice.startswith("win:"):
                preferred_target = c_raw

    return max(top_prob, min(1.0, total_prob)), preferred_target


@dataclass(frozen=True)
class DirectDispatchDecision:
    action_kind: DirectKind
    target: str
    head_class: str
    head_prob: float
    gate_choice: str
    gate_prob: float
    latency_ms: float


class DirectDispatchPolicy:
    """Zero-PyTorch calibrated local safety verifier over Kinglet 384-dim embeddings."""

    def __init__(self, model_path: str | Path | None = None, threshold_override: float | None = None) -> None:
        env_p = os.environ.get("SEABED_DIRECT_DISPATCH_HEAD", "").strip()
        self.model_path = Path(model_path or env_p or DEFAULT_HEAD_PATH)
        self._threshold_override = threshold_override
        self._W: np.ndarray | None = None
        self._b: np.ndarray | None = None
        self._classes: tuple[str, ...] = ()
        self.threshold: float = 0.72
        self.meta: dict[str, Any] = {}
        self.load_ms: float = 0.0

    @property
    def available(self) -> bool:
        return self._W is not None and self._b is not None and bool(self._classes)

    def load(self) -> bool:
        if self.available:
            return True
        if not self.model_path.exists():
            return False
        t0 = time.perf_counter_ns()
        try:
            data = np.load(self.model_path, allow_pickle=False)
            W = np.asarray(data["W"], dtype=np.float32)
            b = np.asarray(data["b"], dtype=np.float32)
            meta = json.loads(str(data["meta_json"].item()))
            classes = tuple(str(c) for c in meta.get("classes", ()))
            if W.ndim != 2 or b.ndim != 1 or W.shape[1] != b.shape[0] or len(classes) != b.shape[0]:
                return False
            self._W = W
            self._b = b
            self._classes = classes
            base_th = float(meta.get("threshold", 0.72))
            self.threshold = float(self._threshold_override) if self._threshold_override is not None else base_th
            self.meta = dict(meta)
            self.load_ms = round((time.perf_counter_ns() - t0) / 1_000_000.0, 2)
            return True
        except Exception:
            self._W = None
            self._b = None
            self._classes = ()
            return False

    def score_vec(self, vec: np.ndarray) -> tuple[str, float, dict[str, float]] | None:
        if not self.available or vec is None:
            return None
        assert self._W is not None and self._b is not None
        x = np.asarray(vec, dtype=np.float32).reshape(-1)
        if x.shape[0] != self._W.shape[0]:
            return None
        logits = x @ self._W + self._b
        logits = logits - float(logits.max())
        ex = np.exp(logits)
        probs = ex / float(ex.sum())
        idx = int(probs.argmax())
        prob_map = {cls: round(float(probs[i]), 4) for i, cls in enumerate(self._classes)}
        return self._classes[idx], float(probs[idx]), prob_map

    def decide(
        self,
        query_text: str,
        kinglet_gate: Any,
        kinglet_result: Any,
        *,
        has_pending_question: bool = False,
        allow_app_launch: bool = True,
    ) -> DirectDispatchDecision | None:
        """Return a calibrated DirectDispatchDecision when dual consensus holds, else None."""
        if not self.available or has_pending_question or kinglet_gate is None or kinglet_result is None:
            return None
        tx = (query_text or "").strip()
        if not tx or "?" in tx:
            return None
        g_choice = str(getattr(kinglet_result, "top_choice", "") or "")
        g_prob = float(getattr(kinglet_result, "best_candidate_prob", 0.0) or 0.0)
        g_ny = float(getattr(kinglet_result, "not_yet_prob", 1.0) or 0.0)
        if not g_choice or g_choice.startswith("@"):
            return None

        t0 = time.perf_counter_ns()
        vec = kinglet_gate.encode_query(tx)
        if vec is None:
            return None
        scored = self.score_vec(vec)
        if scored is None:
            return None
        head_cls, head_prob, _pmap = scored
        ms = round((time.perf_counter_ns() - t0) / 1_000_000.0, 3)

        if head_cls == "defer" or head_prob < self.threshold:
            return None

        words = [w for w in tx.split() if w]
        if head_cls == "quit_seabed":
            if g_choice != "sys:quit" or g_ny > 0.15 or g_prob < 0.85 or len(words) < 2:
                return None
            return DirectDispatchDecision(
                action_kind="quit",
                target="",
                head_class=head_cls,
                head_prob=round(head_prob, 4),
                gate_choice=g_choice,
                gate_prob=round(g_prob, 4),
                latency_ms=ms,
            )
        if head_cls == "stop_task":
            if g_choice != "sys:stop" or g_ny > 0.15 or g_prob < 0.85:
                return None
            return DirectDispatchDecision(
                action_kind="stop",
                target="",
                head_class=head_cls,
                head_prob=round(head_prob, 4),
                gate_choice=g_choice,
                gate_prob=round(g_prob, 4),
                latency_ms=ms,
            )
        if head_cls == "open_or_focus_app" and allow_app_launch:
            if not g_choice.startswith(("app:", "win:")) or g_ny > 0.25:
                return None
            if len(words) > 5 or "," in tx:
                return None
            agg_prob, target = _aggregated_app_target_prob(kinglet_result, g_choice, g_prob)
            if agg_prob < 0.65 or not target:
                return None
            return DirectDispatchDecision(
                action_kind="app",
                target=target,
                head_class=head_cls,
                head_prob=round(head_prob, 4),
                gate_choice=g_choice,
                gate_prob=round(agg_prob, 4),
                latency_ms=ms,
            )
        return None
