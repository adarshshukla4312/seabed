"""Local CPU Kinglet bi-encoder gate powered by pure onnxruntime + tokenizers (Apache-2.0, zero torch).

Runs the fine-tuned `sahilmahendrakar/Kinglet-2B/gate` (`all-MiniLM-L6-v2`, INT8 ONNX ~23 MB) in ~3-6ms/query:
- Caches normalized candidate embeddings per foreground screen/app signature (0ms on unchanged screens).
- Scores live Windows UIA elements + Start Menu apps alongside Kinglet's three calibrated special options:
  `@not_yet` (unfinished clause), `@handoff` (multi-step / complex planning), `@none` (no listed action fits).
- Provides fast semantic top-K UIA element ranking (shortlisting) AND zero-RTT end-of-turn / routing signals.
"""

from __future__ import annotations

import json
import math
import re
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

_QUERY_PUNCT_RE = re.compile(r"[^\w\s']")
_WS_RE = re.compile(r"\s+")
_ROLE_MAP = {
    "button": "button",
    "hyperlink": "link",
    "edit": "text field",
    "document": "document",
    "menuitem": "menu item",
    "tabitem": "tab",
    "listitem": "list item",
    "combobox": "dropdown",
    "checkbox": "checkbox",
    "radiobutton": "radio button",
    "treeitem": "tree item",
    "slider": "slider",
    "progressbar": "progress bar",
    "toolbar": "toolbar",
    "splitbutton": "button",
    "menubutton": "menu button",
}


def normalize_gate_query(text: str) -> str:
    """Normalize ASR transcripts to Kinglet's lowercase, punctuation-free streaming format."""
    cleaned = _QUERY_PUNCT_RE.sub(" ", (text or "").lower())
    return _WS_RE.sub(" ", cleaned).strip()


def normalize_uia_role(control_type: str) -> str:
    """Map Windows UIA ControlType names (e.g. ButtonControl) to neutral role labels."""
    raw = (control_type or "").strip()
    if not raw:
        return ""
    if raw.endswith("Control"):
        raw = raw[:-7]
    key = raw.lower()
    return _ROLE_MAP.get(key, re.sub(r"(?<!^)(?=[A-Z])", " ", raw).lower().strip())

NOT_YET = "@not_yet"
HANDOFF = "@handoff"
NONE = "@none"
SPECIALS = (NOT_YET, HANDOFF, NONE)
SPECIAL_TEXT = {
    NOT_YET: "Wait: the instruction is not finished yet",
    HANDOFF: "Hand off: this needs planning or several steps, not one direct action",
    NONE: "None of these: the instruction is finished but no listed action does it",
}

DEFAULT_MODEL_PATH = Path(".cache/models/kinglet_gate/kinglet_gate_int8.onnx")
DEFAULT_FP32_PATH = Path(".cache/models/kinglet_gate/kinglet_gate_fp32.onnx")
DEFAULT_META_PATH = Path(".cache/models/kinglet_gate/meta.json")
DEFAULT_TOKENIZER_PATH = Path(".cache/models/minilm_tok/tokenizer.json")

_SAFE_SHORT_SILENCE_PREFIXES = ("app:", "win:")
_SAFE_SHORT_SILENCE_IDS = frozenset({"sys:quit", "sys:stop", "sys:recall", "sys:read", "sys:clipboard"})


@dataclass(frozen=True)
class GateCandidate:
    id: str
    kind: str  # "app" | "window" | "element" | "system" | "route" | "key" | "menu" | "tab"
    text: str
    app: str = ""
    detail: str = ""
    element_id: int = 0

    def render(self) -> str:
        head = {
            "app": "Open app",
            "window": "Switch to window",
            "system": "System",
            "menu": "Menu",
            "route": "Action",
            "element": "On screen",
            "tab": "Switch to tab",
            "key": "Press",
        }.get(self.kind, self.kind)
        s = f"{head}: {self.text}"
        if self.app and self.kind not in ("app", "window"):
            s += f" [{self.app}]"
        if self.detail:
            s += f" ({self.detail})"
        return s


# Universal OS-level desktop primitives (Kinglet's system/route/key families) for gate turn-completion only.
# These NEVER execute directly without GeneralPlanner seeing the full transcript & safety modifiers.
UNIVERSAL_OS_CANDIDATES: tuple[GateCandidate, ...] = (
    GateCandidate(id="sys:quit", kind="system", text="Quit Seabed"),
    GateCandidate(id="sys:stop", kind="system", text="Stop active task"),
    GateCandidate(id="sys:recall", kind="system", text="What did you just do"),
    GateCandidate(id="sys:read", kind="route", text="Read visible page text"),
    GateCandidate(id="sys:clipboard", kind="route", text="Read clipboard text"),
    GateCandidate(id="sys:close_tab", kind="key", text="Close current tab"),
    GateCandidate(id="sys:close_window", kind="key", text="Close active window"),
    GateCandidate(id="sys:new_tab", kind="key", text="Open a new tab"),
)


@dataclass
class GateResult:
    top_choice: str
    top_prob: float
    not_yet_prob: float
    handoff_prob: float
    none_prob: float
    best_candidate_id: str
    best_candidate_prob: float
    shortlist: list[tuple[GateCandidate, float]] = field(default_factory=list)
    latency_ms: float = 0.0
    screen_cached: bool = False
    model_used: str = ""

    def is_fast_complete(
        self,
        prob_thresh: float = 0.80,
        ny_thresh: float = 0.12,
        total_complete_ny: float = 0.05,
    ) -> bool:
        """Return True when the gate is confident the utterance is finished.

        Succeeds either when a single candidate/@handoff clears `prob_thresh` with low `@not_yet`,
        or when total non-wait probability mass (`1 - not_yet_prob`) is >= `1 - total_complete_ny`
        (e.g. >= 0.95) across split complete choices (such as `sys:new_tab` + `@handoff`).
        """
        if self.not_yet_prob <= ny_thresh and (
            self.best_candidate_prob >= prob_thresh or self.handoff_prob >= prob_thresh
        ):
            return True
        return self.top_choice != NOT_YET and self.not_yet_prob <= total_complete_ny

    def is_safe_short_silence(self, prob_thresh: float = 0.85, ny_thresh: float = 0.05) -> bool:
        """Allow shrinking VAD tail silence ONLY on unambiguous, non-destructive commands."""
        if self.not_yet_prob > ny_thresh or self.best_candidate_prob < prob_thresh:
            return False
        cid = self.top_choice
        return cid.startswith(_SAFE_SHORT_SILENCE_PREFIXES) or cid in _SAFE_SHORT_SILENCE_IDS


class KingletGateONNX:
    """Zero-torch CPU ONNX runtime for Kinglet's fine-tuned MiniLM bi-encoder gate."""

    def __init__(
        self,
        model_path: str | Path | None = None,
        meta_path: str | Path | None = None,
        tokenizer_path: str | Path | None = None,
        max_option_tokens: int = 24,
        max_query_tokens: int = 40,
    ) -> None:
        if model_path is not None:
            self.model_path = Path(model_path)
        elif DEFAULT_MODEL_PATH.exists():
            self.model_path = DEFAULT_MODEL_PATH
        else:
            self.model_path = DEFAULT_FP32_PATH
        self.meta_path = Path(meta_path) if meta_path is not None else DEFAULT_META_PATH
        self.tokenizer_path = Path(tokenizer_path) if tokenizer_path is not None else DEFAULT_TOKENIZER_PATH
        self.max_option_tokens = int(max_option_tokens)
        self.max_query_tokens = int(max_query_tokens)
        self.scale: float = 20.0
        self._sess: Any = None
        self._tok: Any = None
        self._special_vecs: np.ndarray | None = None
        self._lock = threading.Lock()
        self._vec_cache: OrderedDict[str, np.ndarray] = OrderedDict()
        self._vec_cache_max: int = 2048
        self._cache_key: str = ""
        self._cache_cands: list[GateCandidate] = []
        self._cache_vecs: np.ndarray | None = None
        self.available: bool = False
        self.load_ms: float = 0.0

    def load(self) -> bool:
        if self._sess is not None:
            return True
        if not self.model_path.exists() or not self.tokenizer_path.exists():
            return False
        t0 = time.perf_counter_ns()
        try:
            import onnxruntime as ort
            from tokenizers import Tokenizer

            if self.meta_path.exists():
                meta = json.loads(self.meta_path.read_text(encoding="utf-8"))
                self.scale = float(meta.get("scale", 20.0) or 20.0)
                self.max_option_tokens = int(meta.get("max_option_tokens", self.max_option_tokens))
                self.max_query_tokens = int(meta.get("max_query_tokens", self.max_query_tokens))

            tok = Tokenizer.from_file(str(self.tokenizer_path))
            tok.enable_padding(pad_id=0, pad_token="[PAD]")
            self._tok = tok

            opts = ort.SessionOptions()
            opts.inter_op_num_threads = 1
            opts.intra_op_num_threads = 2
            opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
            self._sess = ort.InferenceSession(
                str(self.model_path),
                providers=["CPUExecutionProvider"],
                sess_options=opts,
            )
            self._special_vecs = self._embed([SPECIAL_TEXT[s] for s in SPECIALS], self.max_option_tokens)
            self.available = True
            self.load_ms = round((time.perf_counter_ns() - t0) / 1_000_000.0, 2)
            return True
        except Exception:
            self._sess = None
            self._tok = None
            self.available = False
            return False

    def _embed(self, texts: list[str], max_len: int) -> np.ndarray:
        assert self._sess is not None and self._tok is not None
        if not texts:
            return np.zeros((0, 384), dtype=np.float32)
        self._tok.enable_truncation(max_length=max_len)
        encs = self._tok.encode_batch(texts)
        ids = np.array([e.ids for e in encs], dtype=np.int64)
        mask = np.array([e.attention_mask for e in encs], dtype=np.int64)
        out = self._sess.run(None, {"input_ids": ids, "attention_mask": mask})[0]
        return np.asarray(out, dtype=np.float32)

    def encode_query(self, text: str) -> np.ndarray | None:
        """Return the L2-normalized 384-dim query vector from the loaded ONNX encoder (~1.5 ms CPU)."""
        if self._sess is None or self._tok is None:
            return None
        q_norm = normalize_gate_query(text)
        if not q_norm:
            return None
        key = f"q::{q_norm}"
        with self._lock:
            cached = self._vec_cache.get(key)
            if cached is not None:
                self._vec_cache.move_to_end(key)
                return cached
        try:
            vec = self._embed([q_norm], self.max_query_tokens)[0]
        except Exception:
            return None
        with self._lock:
            self._vec_cache[key] = vec
            self._vec_cache.move_to_end(key)
            while len(self._vec_cache) > self._vec_cache_max:
                self._vec_cache.popitem(last=False)
        return vec

    def _ensure_screen(self, cache_key: str, candidates: list[GateCandidate]) -> tuple[bool, list[GateCandidate], np.ndarray]:
        if cache_key and cache_key == self._cache_key and self._cache_vecs is not None:
            return True, self._cache_cands, self._cache_vecs
        if not candidates:
            vecs = np.zeros((0, 384), dtype=np.float32)
            self._cache_key = cache_key
            self._cache_cands = []
            self._cache_vecs = vecs
            return False, self._cache_cands, vecs

        rendered = [c.render() for c in candidates]
        missing_texts: list[str] = []
        missing_seen: set[str] = set()
        for r in rendered:
            if r not in self._vec_cache and r not in missing_seen:
                missing_seen.add(r)
                missing_texts.append(r)

        all_cached = len(missing_texts) == 0
        if missing_texts:
            new_vecs = self._embed(missing_texts, self.max_option_tokens)
            for txt, vec in zip(missing_texts, new_vecs):
                self._vec_cache[txt] = vec
                self._vec_cache.move_to_end(txt)
            while len(self._vec_cache) > self._vec_cache_max:
                self._vec_cache.popitem(last=False)

        vecs = np.stack([self._vec_cache[r] for r in rendered], axis=0).astype(np.float32, copy=False)
        for r in rendered:
            if r in self._vec_cache:
                self._vec_cache.move_to_end(r)
        self._cache_key = cache_key
        self._cache_cands = list(candidates)
        self._cache_vecs = vecs
        return all_cached, self._cache_cands, vecs

    def prewarm(self, cache_key: str, candidates: list[GateCandidate]) -> float:
        """Pre-embed unseen candidate strings off the voice critical path."""
        if not self.available and not self.load():
            return 0.0
        t0 = time.perf_counter_ns()
        with self._lock:
            self._ensure_screen(cache_key, candidates)
        return round((time.perf_counter_ns() - t0) / 1_000_000.0, 2)

    @staticmethod
    def build_candidates(
        elements: list[Any],
        installed_apps: list[str],
        win_title: str = "",
        max_elements: int = 80,
        max_apps: int = 40,
        open_windows: list[tuple[int, str, str]] | None = None,
        include_system: bool = True,
    ) -> list[GateCandidate]:
        """Build OS-neutral Kinglet candidates from live Windows UIA, open windows, apps, and OS primitives."""
        out: list[GateCandidate] = []
        app_tag = (win_title.split(" - ")[-1].strip()[:24] if win_title else "")
        if include_system:
            out.extend(UNIVERSAL_OS_CANDIDATES)
        for app in installed_apps[:max_apps]:
            nm = (app or "").strip()
            if nm:
                out.append(GateCandidate(id=f"app:{nm}", kind="app", text=nm))
        if open_windows:
            seen_wins: set[str] = set()
            for _hwnd, w_title, exe in open_windows[:16]:
                wt = (w_title or "").strip()[:48]
                exe_stem = Path(exe).stem if exe else ""
                # Put app/exe name first so long tab titles do not dilute matching on "Switch to Brave".
                main_txt = exe_stem if exe_stem else wt
                detail = wt if (exe_stem and wt and wt.lower() != exe_stem.lower()) else ""
                key = f"{main_txt}|{detail}".lower()
                if not main_txt or key in seen_wins:
                    continue
                seen_wins.add(key)
                out.append(GateCandidate(id=f"win:{exe_stem or wt[:20]}", kind="window", text=main_txt, detail=detail))
        for el in elements[:max_elements]:
            nm = (getattr(el, "name", "") or "").strip()
            if not nm:
                continue
            role = normalize_uia_role(getattr(el, "control_type", "") or "")
            idx = int(getattr(el, "idx", 0) or 0)
            out.append(
                GateCandidate(
                    id=f"el:{idx}",
                    kind="element",
                    text=nm[:64],
                    app=app_tag,
                    detail=role,
                    element_id=idx,
                )
            )
        return out

    def score(
        self,
        query: str,
        candidates: list[GateCandidate],
        cache_key: str = "",
        top_k: int = 16,
    ) -> GateResult | None:
        if not self.available and not self.load():
            return None
        q_clean = normalize_gate_query(query)
        if not q_clean:
            return None
        t0 = time.perf_counter_ns()
        with self._lock:
            cached, cands, cand_vecs = self._ensure_screen(cache_key, candidates)
            assert self._special_vecs is not None
            q_vec = self._embed([q_clean], self.max_query_tokens)[0]

        all_vecs = np.vstack([cand_vecs, self._special_vecs]) if len(cands) else self._special_vecs
        logits = self.scale * (all_vecs @ q_vec)
        logits = logits - float(np.max(logits))
        exp = np.exp(logits)
        probs = exp / float(np.sum(exp))

        n_c = len(cands)
        ny_p = float(probs[n_c + 0])
        ho_p = float(probs[n_c + 1])
        no_p = float(probs[n_c + 2])

        best_idx = int(np.argmax(probs))
        if best_idx < n_c:
            top_choice = cands[best_idx].id
        else:
            top_choice = SPECIALS[best_idx - n_c]
        top_prob = float(probs[best_idx])

        shortlist: list[tuple[GateCandidate, float]] = []
        best_c_id = ""
        best_c_prob = 0.0
        if n_c > 0:
            c_probs = probs[:n_c]
            order = np.argsort(-c_probs)[: max(1, int(top_k))]
            shortlist = [(cands[int(i)], float(c_probs[int(i)])) for i in order]
            best_c_id = shortlist[0][0].id
            best_c_prob = shortlist[0][1]

        ms = round((time.perf_counter_ns() - t0) / 1_000_000.0, 2)
        return GateResult(
            top_choice=top_choice,
            top_prob=round(top_prob, 4),
            not_yet_prob=round(ny_p, 4),
            handoff_prob=round(ho_p, 4),
            none_prob=round(no_p, 4),
            best_candidate_id=best_c_id,
            best_candidate_prob=round(best_c_prob, 4),
            shortlist=shortlist,
            latency_ms=ms,
            screen_cached=cached,
            model_used=self.model_path.stem,
        )

    def rank_element_ids(
        self,
        query: str,
        elements: list[Any],
        win_title: str = "",
        cache_key: str = "",
        top_k: int = 16,
    ) -> list[int]:
        """Return top-K semantically relevant UIA element `idx` values for prompt compaction."""
        cands = self.build_candidates(elements, [], win_title=win_title, max_elements=len(elements), max_apps=0)
        res = self.score(query, cands, cache_key=cache_key, top_k=top_k)
        if res is None:
            return [int(getattr(e, "idx", 0) or 0) for e in elements[:top_k]]
        return [c.element_id for c, _p in res.shortlist if c.element_id > 0]
