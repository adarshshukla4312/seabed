"""Unified Model-Driven Agentic Desktop Planner (Semantic + Tools + Vision + Multi-Step Steering).

Every natural-language command flows through ONE general streaming planner — zero regexes,
zero hardcoded hotkey tables, zero phonetic hacks, zero hardcoded website dictionaries:
  - Channel A (Semantic Streaming): Streams compact DSL actions over the live UIAutomation scene tree
    and dynamic Windows Start Menu app list (`C #<id>`, `T`, `K`, `S`, `L`, `W`, `READ`, `CLIP`,
    `GETCLIP`, `WIN`, `FOCUS`, `CALC`, `SH`, `SAY`, `ASK`, `NEXT`, `LOOK`, `STOP`, `QUIT`, `IGNORE`, `DONE`).
    Single-step commands finish in 1 LLM call (0 extra overhead).
  - Multi-Step Observe-Plan-Act Loop: When the model emits `NEXT` or an observation tool (`LOOK`,
    `READ`, `GETCLIP`, `WIN`, `CALC`, `SH`), Seabed waits adaptively for the UI to settle, refreshes
    state, feeds results into a bounded scratchpad, and plans the next step (up to `max_steps=12`)
    with automatic Set-of-Marks Vision escalation and stuck detection.
  - Voice Steering & Control Plane: `save_interrupted_task()` preserves in-flight `TaskState` on
    barge-in cancel (expiring after 90s idle) so the next spoken utterance seamlessly steers it,
    answers an `ASK`, confirms a pending shell command, stops (`STOP`), or quits (`QUIT`).
  - Speculative Commit Gate: Buffers streaming Channel A draft plans with zero OS side effects
    until the finalized transcript matches.
  - Fast Model-Level Failover: Tries primary -> `groq:openai/gpt-oss-20b` -> `groq:openai/gpt-oss-120b`
    -> `isoquant:deepseek-v4.1-flash` -> `gemini:gemini-3.5-flash-lite` with per-`(provider, model)`
    cooldowns, automatically skipping text-only models during Vision escalation.
"""

from __future__ import annotations

import asyncio
import dataclasses
import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from src.concurrent_agent import ConcurrentAgent
from src.config import (
    FAST_FAILOVER_MODELS,
    ProviderConfig,
    default_reasoning_effort,
    model_supports_vision,
)
from src.dsl import MAX_KEY_REPEAT, LineParser, ParsedAction, parse_dsl_line
from src.llm_client import StreamMetrics, UnifiedVLMClient
from src.os_state import (
    OSStateSlot,
    OSStateSnapshot,
    WindowsAppIndex,
    is_modal_elements,
    render_som_jpeg,
)
from src.os_tools import (
    clipboard_get,
    clipboard_set,
    run_safe_shell,
    safe_calc,
)

SYSTEM_PROMPT_GENERAL = (
    "Seabed Win11 DSL (no markdown; ONE cmd per line — NEVER put NEXT or DONE on the same line as an action, and NEVER write `+ DONE`):\n"
    "C #<id> click UI (`[#id] role@x,y 'name'`, 0..99) | D #<id> dbl-click | R #<id> right-click\n"
    "T <text> type (1 line; use \\n for newline, ex: T A\\nB — never bare prose lines) | K <combo> [n<=12] press/repeat key n TIMES (not secs)\n"
    "S <dy> scroll (+down/-up 480; never time-seek) | W <ms<=500>\n"
    "L <app_or_url> exact Installed Apps name or https:// URL\n"
    "READ (no args) read screen text -> next (use directly when doc=yes, content=0 to summarize/read — never click a tab!) | CLIP <text> copy (1 line; ex: CLIP Title\\nPara) | GETCLIP read clipboard -> next\n"
    "WIN list windows -> next | FOCUS <title_or_exe> focus window | WINOP minimize|maximize|restore [title_or_exe] window state\n"
    "CALC <expr> math -> next | SH <cmd> safe PowerShell -> next\n"
    "SAY <msg> brief answer (put DONE or NEXT on the next line) | ASK <q> pause & ask user\n"
    "LOOK sole line for screenshot (missing visual target, or absolute time with no sld/prg)\n"
    "NEXT continue multi-step (own line) | STOP abort active task only (never close a tab/window for 'stop'; dialogs: Cancel/K esc)\n"
    "QUIT exit Seabed assistant itself (NOT in Open:; NEVER FOCUS a folder named 'seabed' or K alt+f4 to close Seabed!) | IGNORE ambient chatter | DONE only when ENTIRE goal is satisfied\n"
    "Rules:\n"
    "- Never click Chrome: Min/Max/Restore/Close (use WINOP minimize|maximize|restore, K ctrl+w, or K alt+f4), invent ctrl+<num> tab keys when content=0 -> LOOK alone, or spam raw C <x> <y>.\n"
    "- Ordinals (1st/2nd/nth): count ONLY matching items in UI:.\n"
    "- Never hallucinate keys/secrets/numbers/URLs for CLIP/T/SAY; use visible UI:/Notes:/clipboard only. Redact secrets in SAY.\n"
    "- Bare app/site -> ONLY `L <name_or_url>` then `DONE` on the next line. Single-step cmd (incl. 1 key press, 1 WINOP, or 1 scroll `S 480`) -> action then `DONE` on the next line. Multi-step (including `L <app>` followed by another task like typing/calculating/copying) -> step then `NEXT` on the next line (NEVER emit bare `L <app>` alone for a compound task!). After Create/Save/Close-confirm dialog (`Done`/`OK`/`Close all`) -> click then `DONE` on the next line.\n"
    "- Switch window -> if target is in Open:, emit FOCUS <title_or_exe> directly (NEVER L <app> for an already-open window!). Never relaunch an open URL; if guessed URL fails, `L https://www.google.com/search?q=<q>` or ASK.\n"
    "- Pending question:/Active goal:/Notes: stay active even if another app has focus. Short replies ('yes'/'no'/'not right now') answer Pending question: — emit `SAY Okay...` then `DONE` (or act) instead of IGNORE.\n"
    "- Copy/paste page text: emit `READ` first, then copy the requested text directly with `CLIP <exact text>` (do NOT run K ctrl+a/ctrl+c on a webpage after `READ` or click the address bar). Verify [CLIPBOARD] after CLIP/ctrl+c; paste with K ctrl+v once (never double-paste!) instead of re-typing long text. Ask confirmations with ASK (never SAY ...?). If Steps done already gave the answer -> DONE.\n"
    "- Seek math: n=PRESS COUNT (l/j=10s, right/left=5s; +60s -> K l 6). Close tab -> K ctrl+w then DONE; close active app window -> K alt+f4 then DONE (only when user names that window/app, not Seabed).\n"
    "- Avoid repeating clicks, scrolls, pastes, or READ on unchanged/mismatched text."
)

SYSTEM_PROMPT_SOM_VISION = (
    "Seabed Win11 Set-of-Marks agent (no markdown, ONE DSL command per line). "
    "Cyan/slate boxes and #<id> tags are overlay annotations added by Seabed — NOT selected/highlighted page text or keyboard focus! "
    "ALWAYS cross-check the UI: label before emitting `C #<id>` (or D/R #<id>)! "
    "Fallback `C <x> <y>` (0..1000) ONLY if no tag covers the target.\n"
    "NEVER click Chrome: (Minimize/Restore/Close/tabs) during a modal/dialog, or destructive buttons (Revoke/Delete/Remove/Cancel) unless explicitly asked. "
    "Do NOT click the address/search bar before K ctrl+a/ctrl+c when you want page content — use READ and verify the [CLIPBOARD] note.\n"
    "Use WIN then FOCUS <title_or_exe> to switch to another open window, or WINOP minimize|maximize|restore [title] for window state.\n"
    "For questions (what/how/why/status), answer accurately from what is ACTUALLY visible via `SAY <msg>` then `DONE` instead of clicking buttons. Ask user confirmation via `ASK <q>` (never `SAY ...?`). If Steps done already shows you gave that answer, emit `DONE`.\n"
    "For multi-step goals, emit the next step then `NEXT` on its own line (do NOT stop early with bare C #<id> when more steps remain! Do NOT emit NEXT after clicking Done/Create/Save on a single-item task — emit DONE).\n"
    "Also: T <text>, K <combo> [n<=12], S <dy>, L <app_or_url>, READ, CLIP <text>, GETCLIP, WIN, FOCUS <title>, WINOP minimize|maximize|restore [title], CALC <expr>, SH <cmd>, SAY <msg>, ASK <q>, NEXT, STOP, QUIT, IGNORE, DONE.\n"
    "Output DSL only."
)

_DESTRUCTIVE_CLICK_VERBS = (
    "revoke",
    "delete",
    "erase",
    "destroy",
    "terminate",
    "unsubscribe",
    "deactivate",
    "wipe",
    "format",
    "remove",
    "discard",
    "overwrite",
)
_WINDOW_CLOSE_LABELS = ("close all", "close window", "quit", "exit")
_CAPTION_BUTTON_LABELS = frozenset({"minimize", "maximize", "restore", "close"})
_FOCUS_KEYS = frozenset({"alt+tab", "alt+esc", "alt+shift+tab", "esc", "escape", "ctrl+w", "alt+f4"})
_REPEAT_GUARD_KEYS = _FOCUS_KEYS | frozenset({"ctrl+a", "ctrl+c"})
_TRANSIENT_TITLES = ("", "untitled", "new tab", "loading", "loading...")
_REPLACEABLE_NOTE_TAGS = frozenset({"READ", "WINDOWS", "CLIPBOARD"})


_SECRET_PREFIX_RE = re.compile(
    r"\b(?:sk-[A-Za-z0-9_-]{12,}|AIza[A-Za-z0-9_-]{16,}|AQ\.[A-Za-z0-9._-]{16,}|iq_[A-Za-z0-9_-]{16,}|gsk_[A-Za-z0-9_-]{16,}|ghp_[A-Za-z0-9]{16,}|xox[baprs]-[A-Za-z0-9-]{16,})"
)
_HIGH_ENTROPY_TOKEN_RE = re.compile(r"\b(?=[A-Za-z0-9._-]*\d)(?=[A-Za-z0-9._-]*[A-Z])(?=[A-Za-z0-9._-]*[a-z])[A-Za-z0-9._-]{28,}\b")


def redact_secrets_for_speech(text: str) -> str:
    """Redact API keys/opaque high-entropy tokens before displaying or speaking via SAY."""
    if not text:
        return text

    def _mask(m: re.Match[str]) -> str:
        tok = m.group(0)
        return f"[redacted …{tok[-4:]}]" if len(tok) > 8 else "[redacted]"

    out = _SECRET_PREFIX_RE.sub(_mask, text)
    out = _HIGH_ENTROPY_TOKEN_RE.sub(_mask, out)
    return out


def _matches_destructive_verb(label: str) -> str | None:
    """Return matched irreversible action verb in `label`, if any."""
    lbl_low = (label or "").lower()
    if not lbl_low:
        return None
    for verb in _DESTRUCTIVE_CLICK_VERBS:
        if re.search(rf"\b{verb}\w*\b", lbl_low):
            return verb
    return None


def _requires_click_confirmation(
    label: str,
    goal: str,
    pending_question: str = "",
    destructive_approved: bool = False,
) -> str | None:
    """Return matched irreversible verb when `label` still needs one task-scoped user confirmation."""
    if destructive_approved:
        return None
    verb = _matches_destructive_verb(label)
    if verb is None:
        return None
    lbl_low = (label or "").lower()
    if pending_question and lbl_low[:20] in pending_question.lower():
        return None
    return verb


def _is_transient_window_title(title: str) -> bool:
    t = (title or "").strip().lower()
    if not t:
        return True
    for base in ("untitled", "new tab", "loading"):
        if t == base or t.startswith(base + " -") or t.startswith(base + "..."):
            return True
    return False

MAX_ACTIONS_PER_TURN = 12
MAX_IDENTICAL_SCROLL = 3
MAX_IDENTICAL_TYPE = 1
MAX_TASK_STEPS = 16
TASK_CONTEXT_TTL_S = 90.0
SCRATCHPAD_MAX_CHARS = 2400
CLAUSE_MERGE_TTL_S = 12.0
_OBS_KINDS = frozenset({"read", "getclip", "win_list", "calc", "shell"})

_EDGE_FILLERS = frozenset({"please", "a", "an", "the"})
_NON_WORD_RE = re.compile(r"[^a-z0-9\s]+")
_PLACEHOLDER_RE = re.compile(r"^\s*<[^>\n]{2,80}>\s*$")


def _is_placeholder_arg(text: str) -> bool:
    s = (text or "").strip()
    return bool(s) and bool(_PLACEHOLDER_RE.match(s))


def _try_import_os_state_helpers() -> tuple[Any, Any, Any]:
    """Import optional Wave-3 helpers from src.os_state gracefully."""
    import src.os_state as _os_state

    return (
        getattr(_os_state, "extract_visible_text", None),
        getattr(_os_state, "list_open_windows", None),
        getattr(_os_state, "focus_window_by_title", None),
    )


def speculative_transcript_matches(draft: str, final: str) -> bool:
    """Strict general commit-gate check (zero hardcoded app/command word lists)."""
    d_toks = _NON_WORD_RE.sub(" ", (draft or "").lower()).split()
    f_toks = _NON_WORD_RE.sub(" ", (final or "").lower()).split()
    if not d_toks or not f_toks:
        return False
    if d_toks == f_toks:
        return True
    if len(d_toks) >= 2 and len(f_toks) >= 2:
        d_core = [t for i, t in enumerate(d_toks) if not ((i == 0 or i == len(d_toks) - 1) and t in _EDGE_FILLERS)]
        f_core = [t for i, t in enumerate(f_toks) if not ((i == 0 or i == len(f_toks) - 1) and t in _EDGE_FILLERS)]
        if d_core and d_core == f_core:
            return True
    return False


class _RepeatGuard:
    """Per-turn safety cap preventing degenerate streaming loops (e.g. 24x S 480 or K l 12 x13)."""

    def __init__(self) -> None:
        self.clicked_ids: set[int] = set()
        self.scroll_counts: dict[tuple[int, int, int], int] = {}
        self.type_counts: dict[str, int] = {}
        self.key_counts: dict[str, int] = {}
        self.total_actions: int = 0
        self._last_scroll_key: tuple[int, int, int] | None = None
        self._consec_scroll: int = 0
        self._last_key: str | None = None
        self._consec_key: int = 0
        self.stop_stream: bool = False

    def allow(self, act: ParsedAction) -> tuple[bool, ParsedAction]:
        if self.total_actions >= MAX_ACTIONS_PER_TURN:
            self.stop_stream = True
            return False, act
        if act.kind == "click" and act.element_id > 0:
            if act.element_id in self.clicked_ids:
                return False, act
        elif act.kind == "scroll":
            self._last_key = None
            self._consec_key = 0
            sk = (act.x, act.y, act.dy)
            if sk == self._last_scroll_key:
                self._consec_scroll += 1
            else:
                self._last_scroll_key = sk
                self._consec_scroll = 1
            if self._consec_scroll > MAX_IDENTICAL_SCROLL:
                self.stop_stream = True
                return False, act
            if self.scroll_counts.get(sk, 0) >= MAX_IDENTICAL_SCROLL:
                return False, act
            return True, act
        elif act.kind == "type":
            if self.type_counts.get(act.text, 0) >= MAX_IDENTICAL_TYPE:
                return False, act
        elif act.kind == "key":
            k = act.key.lower()
            if k == self._last_key:
                self._consec_key += 1
            else:
                self._last_key = k
                self._consec_key = 1
            if self._consec_key > 1:
                self.stop_stream = True
                return False, act
            rem = MAX_KEY_REPEAT - self.key_counts.get(k, 0)
            if rem <= 0:
                return False, act
            rep = max(1, min(MAX_KEY_REPEAT, int(getattr(act, "repeat", 1) or 1)))
            if rep > rem:
                act = dataclasses.replace(act, repeat=rem)
        if act.kind != "scroll":
            self._last_scroll_key = None
            self._consec_scroll = 0
        if act.kind != "key":
            self._last_key = None
            self._consec_key = 0
        return True, act

    def record(self, act: ParsedAction) -> None:
        self.total_actions += 1
        if act.kind == "click" and act.element_id > 0:
            self.clicked_ids.add(act.element_id)
        elif act.kind == "scroll":
            sk = (act.x, act.y, act.dy)
            self.scroll_counts[sk] = self.scroll_counts.get(sk, 0) + 1
        elif act.kind == "type":
            self.type_counts[act.text] = self.type_counts.get(act.text, 0) + 1
        elif act.kind == "key":
            k = act.key.lower()
            rep = max(1, min(MAX_KEY_REPEAT, int(getattr(act, "repeat", 1) or 1)))
            self.key_counts[k] = self.key_counts.get(k, 0) + rep


def _format_recent_entry(instruction: str, act: ParsedAction, label: str = "") -> str:
    cmd = " ".join((instruction or "").split())[:28]
    raw = act.raw.strip() or act.kind
    lbl = " ".join((label or "").split())[:20]
    if lbl and act.kind in ("click", "double_click", "right_click", "launch"):
        return f'"{cmd}" -> {raw} ({lbl})'
    return f'"{cmd}" -> {raw}'


@dataclass
class TaskState:
    goal: str = ""
    step: int = 0
    max_steps: int = MAX_TASK_STEPS
    history: list[str] = field(default_factory=list)
    scratchpad: str = ""
    pending_question: str = ""
    pending_shell_cmd: str = ""
    last_signature: str = ""
    stuck_count: int = 0
    updated_at: float = field(default_factory=time.monotonic)
    vision_next: bool = False
    spoken_parts: list[str] = field(default_factory=list)
    launched_urls: set[str] = field(default_factory=set)
    last_read_text: str = ""
    read_unchanged_count: int = 0
    last_win_list: str = ""
    awaiting_destructive_confirm: bool = False
    destructive_approved: bool = False
    last_spoken_norm: str = ""
    last_click_sig: tuple[str, str, str] = ("", "", "")
    last_key_sig: tuple[str, str, str] = ("", "", "")
    empty_next_count: int = 0
    initial_hwnd: int = 0
    prev_hwnd: int = 0
    prev_win_title: str = ""
    milestones: list[str] = field(default_factory=list)

    def add_milestone(self, summary: str) -> None:
        s = " ".join((summary or "").split())[:48]
        if not s:
            return
        if self.milestones and self.milestones[-1] == s:
            return
        self.milestones.append(s)
        if len(self.milestones) > 6:
            # Preserve any state-changing destructive/create/copy/launch milestone if list overflows.
            kept = [m for m in self.milestones[:-1] if any(k in m.lower() for k in ("delete", "revoke", "create", "copy", "opened ", "submit", "save"))]
            tail = self.milestones[-3:]
            merged: list[str] = []
            for item in kept[-2:] + tail:
                if item not in merged:
                    merged.append(item)
            self.milestones = merged[-5:]

    def add_history(self, entry: str) -> None:
        s = " ".join((entry or "").split())[:100]
        if s:
            self.history.append(s)
            if len(self.history) > 10:
                self.history = self.history[-10:]
        self.updated_at = time.monotonic()

    def add_note(self, tag: str, content: str) -> str:
        body = (content or "").strip()
        if not body:
            return ""
        max_body = 1800 if tag == "READ" else 1000
        chunk = f"[{tag}] {body[:max_body]}"
        if tag == "SYSTEM" and chunk in self.scratchpad.splitlines():
            self.updated_at = time.monotonic()
            return ""
        if tag in _REPLACEABLE_NOTE_TAGS and self.scratchpad:
            # Replace previous snapshot block of the same tag instead of piling up identical copies.
            blocks: list[str] = []
            cur: list[str] = []
            for ln in self.scratchpad.splitlines():
                if ln.startswith("[") and "]" in ln[:16]:
                    if cur:
                        blocks.append("\n".join(cur))
                    cur = [ln]
                else:
                    cur.append(ln)
            if cur:
                blocks.append("\n".join(cur))
            prefix = f"[{tag}]"
            blocks = [b for b in blocks if not b.startswith(prefix)]
            blocks.append(chunk)
            combined = "\n".join(blocks).strip()
        else:
            combined = f"{self.scratchpad}\n{chunk}".strip() if self.scratchpad else chunk
        if len(combined) > SCRATCHPAD_MAX_CHARS:
            combined = "..." + combined[-(SCRATCHPAD_MAX_CHARS - 3) :]
        self.scratchpad = combined
        self.updated_at = time.monotonic()
        return chunk

    def format_context(self) -> str:
        lines: list[str] = []
        if self.goal:
            lines.append(f"Active goal: {self.goal} (step {self.step}/{self.max_steps})")
        if self.pending_question:
            lines.append(f"Pending question: {self.pending_question}")
        if self.pending_shell_cmd:
            lines.append(f"Pending shell awaiting confirmation: {self.pending_shell_cmd}")
        if self.history:
            lines.append("Steps done: " + " | ".join(self.history[-6:]))
        if self.scratchpad:
            lines.append("Notes:\n" + self.scratchpad)
        return "\n".join(lines)

    def is_expired(self, now: float | None = None) -> bool:
        ref = time.monotonic() if now is None else now
        return (ref - self.updated_at) > TASK_CONTEXT_TTL_S

    def copy(self) -> "TaskState":
        return TaskState(
            goal=self.goal,
            step=self.step,
            max_steps=self.max_steps,
            history=list(self.history),
            scratchpad=self.scratchpad,
            pending_question=self.pending_question,
            pending_shell_cmd=self.pending_shell_cmd,
            last_signature=self.last_signature,
            stuck_count=self.stuck_count,
            updated_at=self.updated_at,
            vision_next=False,
            spoken_parts=list(self.spoken_parts),
            launched_urls=set(self.launched_urls),
            last_read_text=self.last_read_text,
            read_unchanged_count=self.read_unchanged_count,
            last_win_list=self.last_win_list,
            awaiting_destructive_confirm=self.awaiting_destructive_confirm,
            destructive_approved=self.destructive_approved,
            last_spoken_norm=self.last_spoken_norm,
            last_click_sig=self.last_click_sig,
            last_key_sig=self.last_key_sig,
            empty_next_count=self.empty_next_count,
            initial_hwnd=self.initial_hwnd,
            prev_hwnd=self.prev_hwnd,
            prev_win_title=self.prev_win_title,
            milestones=list(self.milestones),
        )


@dataclass
class PlanResult:
    mode: str  # "semantic" | "semantic_spec_hit" | "semantic_spec_miss" | "vision" | "ignored" | "stop" | "quit" | "ask" | "cancelled" | "error"
    actions_executed: int = 0
    obs_wait_ms: float = 0.0
    prompt_build_ms: float = 0.0
    ttft_ms: float = 0.0
    first_cmd_ms: float = 0.0
    llm_total_ms: float = 0.0
    llm_after_stt_ms: float = 0.0
    speculative_saved_ms: float = 0.0
    exec_ms: float = 0.0
    vision_fallback_ms: float = 0.0
    total_ms: float = 0.0
    first_action_done_ns: int = 0
    provider_queue_ms: float = 0.0
    provider_prompt_ms: float = 0.0
    provider_completion_ms: float = 0.0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cached_tokens: int = 0
    cost_usd: float = 0.0
    raw_output: str = ""
    summary: str = ""
    speculative_transcript: str = ""
    provider: str = ""
    model: str = ""
    outcome: str = "ok"
    error: str = ""
    ui_element_count: int = 0
    ui_content_count: int = 0
    clicked_label: str = ""
    win_title: str = ""
    steps_executed: int = 1
    goal: str = ""
    spoken_text: str = ""
    ask_question: str = ""
    settle_total_ms: float = 0.0


def _snap_counts(snap: OSStateSnapshot | None) -> tuple[int, int]:
    if snap is None:
        return 0, 0
    elems = getattr(snap, "elements", None) or ()
    return len(elems), int(getattr(snap, "content_count", 0) or 0)


def _snap_title(snap: OSStateSnapshot | None) -> str:
    return str(getattr(snap, "win_title", "") or "")[:80] if snap is not None else ""


def _snap_signature(snap: OSStateSnapshot | None) -> str:
    """Stable UI signature immune to tab-bar count drift (duplicate tabs adding +1 Close button)."""
    if snap is None:
        return ""
    elems = getattr(snap, "elements", None) or ()
    addr_vals = "|".join(
        (getattr(e, "value", "") or "")[:48].lower()
        for e in elems
        if getattr(e, "control_type", "") in ("Edit", "ComboBox") and getattr(e, "value", "")
    )
    content_names = "|".join(
        (getattr(e, "name", "") or "")[:18]
        for e in elems
        if not getattr(e, "is_chrome", False)
    )[:140]
    return f"{_snap_title(snap)}::{addr_vals}::{content_names}"


def _is_sole_done_or_ignore(raw_output: str) -> bool:
    lines = [ln.strip() for ln in (raw_output or "").splitlines() if ln.strip() and not ln.strip().startswith("```")]
    if not lines:
        return False
    parsed = [parse_dsl_line(ln) for ln in lines]
    return all(a is not None and a.kind in ("done", "ignore") for a in parsed)


@dataclass
class SpeculativePlan:
    draft_instruction: str
    snap: OSStateSnapshot
    desktop_rect: tuple[int, int, int, int]
    t_start_ns: int
    obs_wait_ms: float = 0.0
    prompt_build_ms: float = 0.0
    metrics: StreamMetrics = field(default_factory=StreamMetrics)
    actions: list[ParsedAction] = field(default_factory=list)
    need_vision: bool = False
    ignored: bool = False
    saw_done: bool = False
    saw_next: bool = False
    first_cmd_ns: int = 0
    done_event: asyncio.Event = field(default_factory=asyncio.Event)
    action_available: asyncio.Event = field(default_factory=asyncio.Event)
    task: asyncio.Task[None] | None = None
    provider: str = ""
    model: str = ""
    prompt_text: str = ""
    error: str = ""
    cancelled: bool = False


@dataclass
class _StepOutcome:
    actions_executed: int = 0
    first_summary: str = ""
    clicked_label: str = ""
    last_err: str = ""
    exec_ms: float = 0.0
    first_cmd_ns: int = 0
    first_action_done_ns: int = 0
    need_vision: bool = False
    saw_ignore: bool = False
    saw_done: bool = False
    saw_next: bool = False
    saw_obs: bool = False
    saw_stop: bool = False
    saw_quit: bool = False
    saw_ask: bool = False
    ask_question: str = ""
    spoken_parts: list[str] = field(default_factory=list)
    needs_verify: bool = False
    settle_s: float = 0.0
    used_vision: bool = False
    vis_ms: float = 0.0
    provider: str = ""
    model: str = ""
    metrics: StreamMetrics = field(default_factory=StreamMetrics)
    cost_usd: float = 0.0
    step_actions: list[str] = field(default_factory=list)
    action_statuses: list[str] = field(default_factory=list)
    tool_notes_added: list[str] = field(default_factory=list)
    duplicate_blocked: bool = False
    closed_window_action: bool = False
    pre_focus_text_len: int = -1
    pre_focus_hwnd: int = 0
    exec_via: str = ""
    cancelled: bool = False
    error: str = ""


def _summarize_action(act: ParsedAction, label: str = "") -> str:
    if act.kind == "launch":
        return f"Opened {label or act.text}"[:36]
    if act.kind in ("click", "double_click", "right_click"):
        verb = act.kind.replace("_", " ").title()
        return f"{verb} {label or act.label or f'#{act.element_id}'}"[:36]
    if act.kind == "type":
        return f"Typed {act.text[:22]!r}"
    if act.kind == "key":
        rep = int(getattr(act, "repeat", 1) or 1)
        return f"Key {act.key} x{rep}" if rep > 1 else f"Key {act.key}"
    if act.kind == "scroll":
        return "Scrolled down" if act.dy > 0 else "Scrolled up"
    if act.kind == "read":
        return "Read screen text"
    if act.kind == "clip":
        return "Copied to clipboard"
    if act.kind == "getclip":
        return "Read clipboard"
    if act.kind == "win_list":
        return "Listed open windows"
    if act.kind == "focus":
        return f"Focused {label or act.text}"[:36]
    if act.kind == "win_op":
        verb = {"minimize": "Minimized", "maximize": "Maximized", "restore": "Restored"}.get(act.key, act.key.title())
        return f"{verb} {label or act.text or 'window'}"[:36]
    if act.kind == "calc":
        return f"Calc {act.text[:24]}"
    if act.kind == "shell":
        return f"Shell {act.text[:24]}"
    if act.kind == "say":
        return act.text[:48]
    if act.kind == "ask":
        return f"Ask: {act.text[:42]}"
    if act.kind == "stop":
        return "Stopped"
    if act.kind == "quit":
        return "Goodbye"
    return "Done"


class GeneralPlanner:
    """Unified model-driven agentic planner with OS tools, multi-step loop, steering & vision escalation."""

    def __init__(
        self,
        agent: ConcurrentAgent,
        os_slot: OSStateSlot,
        app_index: WindowsAppIndex,
        executor: Any,
        skip_pids: set[int] | None = None,
        hud: Any | None = None,
        step_logger: Any | None = None,
    ) -> None:
        self.agent = agent
        self.os_slot = os_slot
        self.app_index = app_index
        self.executor = executor
        self.skip_pids = skip_pids or set()
        self.hud = hud
        self.step_logger = step_logger
        self._fallback_clients: dict[tuple[str, str], UnifiedVLMClient] = {}
        self._model_cooldown: dict[tuple[str, str], float] = {}
        self._ewma_ttft_ms: dict[tuple[str, str], float] = {}
        self._hedge_enabled: bool = True
        self._active_task: TaskState | None = None
        self._last_task: TaskState | None = None
        self._pending_bargein_clauses: list[tuple[float, str]] = []
        self._recent_turns: list[tuple[float, str, str, str]] = []  # (ts_mono, user_cmd, summary, win_title)
        self._step_cb: Callable[[int, int, str], None] | None = None
        self._speech_pause_ev: asyncio.Event = asyncio.Event()
        self._speech_pause_ev.set()
        self._element_ranker: Callable[[str, OSStateSnapshot, int], list[int]] | None = None
        self._open_win_cache: tuple[float, str] = (0.0, "")
        self._static_sys_cache: tuple[tuple[str, ...], str] = ((), "")
        self._pending_gate_hint: str = ""
        self.last_attempt_provider: str = ""
        self.last_attempt_model: str = ""

    def set_element_ranker(self, ranker: Callable[[str, OSStateSnapshot, int], list[int]] | None) -> None:
        self._element_ranker = ranker

    def pause_for_speech(self) -> None:
        """Hold new side-effectful OS actions while foreground barge-in speech is being resolved."""
        self._speech_pause_ev.clear()

    def resume_from_speech(self) -> None:
        """Release the speech pause gate once the utterance resolves as noise or re-plans."""
        self._speech_pause_ev.set()

    def is_speech_paused(self) -> bool:
        return not self._speech_pause_ev.is_set()

    async def _wait_if_paused(self) -> None:
        if not self._speech_pause_ev.is_set():
            await self._speech_pause_ev.wait()

    def set_step_logger(self, step_logger: Any | None) -> None:
        self.step_logger = step_logger

    def _record_step_trace(
        self,
        *,
        cmd_id: int,
        step_idx: int,
        phase: str,
        out: _StepOutcome,
        snap: OSStateSnapshot | None,
        task: TaskState,
        prompt_text: str,
        tool_notes: str,
        settle_ms: float = 0.0,
        obs_wait_ms: float = 0.0,
        prompt_build_ms: float = 0.0,
        som_encode_ms: float = 0.0,
        first_cmd_ms: float = 0.0,
        auto_vision: bool = False,
    ) -> None:
        if self.step_logger is None or not hasattr(self.step_logger, "record_step"):
            return
        try:
            from src.session_logger import StepTrace

            el_n, content_n = _snap_counts(snap)
            m = out.metrics
            self.step_logger.record_step(
                StepTrace(
                    cmd_id=int(cmd_id),
                    step_idx=int(step_idx),
                    phase=phase,
                    provider=out.provider,
                    model=out.model,
                    http_status=int(m.http_status or 0),
                    retry_after_s=float(m.retry_after_s or 0.0),
                    win_title=_snap_title(snap),
                    ui_element_count=el_n,
                    ui_content_count=content_n,
                    goal=task.goal,
                    stuck_count=task.stuck_count,
                    settle_ms=settle_ms,
                    obs_wait_ms=obs_wait_ms,
                    prompt_build_ms=prompt_build_ms,
                    som_encode_ms=som_encode_ms,
                    ttft_ms=float(m.ttft_ms or 0.0),
                    first_cmd_ms=first_cmd_ms,
                    llm_total_ms=float(m.total_ms or 0.0),
                    exec_ms=float(out.exec_ms or 0.0),
                    vis_ms=float(out.vis_ms or 0.0),
                    prompt_tokens=int(m.prompt_tokens or 0),
                    completion_tokens=int(m.completion_tokens or 0),
                    cached_tokens=int(m.cached_tokens or 0),
                    thoughts_tokens=int(m.thoughts_tokens or 0),
                    cost_usd=float(out.cost_usd or 0.0),
                    prompt_chars=len(prompt_text),
                    prompt_text=prompt_text,
                    raw_output=(m.raw_text or "").strip(),
                    actions=list(out.step_actions),
                    action_statuses=list(out.action_statuses),
                    tool_notes=tool_notes,
                    clicked_label=out.clicked_label,
                    flags={
                        "saw_next": bool(out.saw_next),
                        "saw_obs": bool(out.saw_obs),
                        "saw_done": bool(out.saw_done),
                        "saw_ignore": bool(out.saw_ignore),
                        "saw_stop": bool(out.saw_stop),
                        "saw_quit": bool(out.saw_quit),
                        "saw_ask": bool(out.saw_ask),
                        "need_vision": bool(out.need_vision),
                        "auto_vision": bool(auto_vision),
                        "cancelled": bool(out.cancelled),
                        "exec_via": out.exec_via,
                    },
                    error=out.error or out.last_err,
                )
            )
        except Exception:
            pass

    # ---------- Voice Steering & Control Plane ----------
    def set_step_callback(self, cb: Callable[[int, int, str], None] | None) -> None:
        self._step_cb = cb

    def _emit_step(self, step: int, max_steps: int, label: str) -> None:
        if self._step_cb is not None:
            try:
                self._step_cb(step, max_steps, label)
            except Exception:
                pass
        if self.hud is not None:
            try:
                self.hud.set_badge(f"STEP {step}/{max_steps} • {label[:32]}")
            except Exception:
                pass

    def save_interrupted_task(self) -> None:
        """Snapshot in-flight TaskState on barge-in, preserving pre-action spoken clauses too."""
        t = self._active_task
        if t is None:
            return
        now = time.monotonic()
        if t.history or t.scratchpad or t.pending_question or t.pending_shell_cmd or t.awaiting_destructive_confirm:
            snap = t.copy()
            snap.updated_at = now
            self._last_task = snap
        elif t.goal:
            # Multi-clause spoken command paused >480ms before step 1 acted -> keep clause so
            # the continuation utterance doesn't lose the first half of the instruction.
            self._pending_bargein_clauses = [
                (ts, g) for ts, g in self._pending_bargein_clauses if (now - ts) <= CLAUSE_MERGE_TTL_S
            ][-3:]
            if not self._pending_bargein_clauses or self._pending_bargein_clauses[-1][1] != t.goal:
                self._pending_bargein_clauses.append((now, t.goal))

    def clear_task_state(self) -> None:
        """Clear active, interrupted, and recent conversation state (STOP / QUIT / explicit reset)."""
        self._active_task = None
        self._last_task = None
        self._pending_bargein_clauses.clear()
        self._recent_turns.clear()
        self._speech_pause_ev.set()

    def active_goal(self) -> str:
        """Return the currently running task goal (if any) for semantic barge-in routing."""
        if self._active_task is not None and self._active_task.goal:
            return self._active_task.goal
        return ""

    def has_pending_question(self) -> bool:
        """True when an unanswered ASK/confirmation question is still fresh on the last task."""
        t = self._last_task
        if t is None:
            return False
        if (time.monotonic() - t.updated_at) > TASK_CONTEXT_TTL_S:
            return False
        return bool(t.pending_question or t.pending_shell_cmd or t.awaiting_destructive_confirm)

    def last_run_recall(self) -> str:
        """Return a short honest summary of the active/most-recent task's executed steps."""
        t = self._active_task or self._last_task
        if t is not None and t.milestones:
            chain = " -> ".join(t.milestones[-5:])
            return f"Stopped. So far I did: {chain}."
        if t is not None and t.history:
            chain = " -> ".join(t.history[-4:])
            return f"Stopped. Recent steps: {chain}."
        return "Stopped. I hadn't completed any actions yet."

    def steer_active_task(self, addition: str, kind: str = "continue") -> None:
        """Preserve in-flight progress (`READ`/`WINDOWS`/`CLIP`/`history`) and attach a continuation/correction."""
        t = self._active_task
        if t is None:
            return
        add = " ".join((addition or "").split()).strip()
        snap = t.copy()
        snap.updated_at = time.monotonic()
        if add:
            if kind == "continue" and add.lower() not in snap.goal.lower():
                snap.goal = f"{snap.goal} {add}".strip()
            tag = "STEER" if kind == "steer" else "CONTINUE"
            snap.add_note("SYSTEM", f"User added ({tag}): {add}. Keep prior gathered context/notes and adjust.")
            snap.add_history(f"user({tag.lower()}): {add[:60]}")
        self._last_task = snap

    def _record_turn_memory(self, user_cmd: str, summary: str, win_title: str) -> None:
        cmd = " ".join((user_cmd or "").split())[:80]
        if not cmd:
            return
        self._recent_turns.append((time.monotonic(), cmd, " ".join((summary or "").split())[:120], win_title[:36]))
        if len(self._recent_turns) > 4:
            self._recent_turns = self._recent_turns[-4:]

    def _format_recent_turns(self) -> str:
        now = time.monotonic()
        alive = [(cmd, summ, wt) for ts, cmd, summ, wt in self._recent_turns if (now - ts) <= 120.0]
        if not alive:
            return ""
        lines = [f'- "{cmd}" -> {summ}' + (f" [{wt}]" if wt else "") for cmd, summ, wt in alive[-3:]]
        return "Recent turns:\n" + "\n".join(lines)

    def has_active_context(self) -> bool:
        """True if an unexpired interrupted task, pending question, or pending shell confirm exists."""
        for ts in (self._active_task, self._last_task):
            if ts is not None and not ts.is_expired():
                if ts.goal or ts.pending_question or ts.pending_shell_cmd:
                    return True
        return False

    def _is_dry_run(self, dry_run: bool = False) -> bool:
        return bool(
            dry_run
            or getattr(self.executor, "is_dry_run", False)
            or type(self.executor).__name__ == "DryRunExecutor"
        )

    # ---------- Provider & Model Failover ----------
    def _primary_key(self) -> tuple[str, str]:
        return (self.agent.provider_cfg.provider, self.agent.provider_cfg.resolved_model())

    def _mark_cooldown(
        self,
        prov: str,
        model: str = "",
        retry_after_s: float = 0.0,
        error_text: str = "",
    ) -> None:
        # Honor Retry-After header OR "try again in <dur>" in 429 body (up to 1800s) so
        # daily-exhausted models stop wasting ~175ms on every command.
        parsed_s = 0.0
        if retry_after_s <= 0 and error_text:
            m = re.search(r"try again in\s+([0-9hms.\s]+)", error_text, flags=re.IGNORECASE)
            if m:
                from src.llm_client import _parse_duration_s

                parsed_s = _parse_duration_s(m.group(1).replace(" ", ""))
        hint_s = retry_after_s if retry_after_s > 0 else parsed_s
        wait_s = min(1800.0, max(15.0, hint_s if hint_s > 0 else 20.0))
        key = (prov, model or ProviderConfig.from_env(provider_override=prov).resolved_model())
        self._model_cooldown[key] = time.monotonic() + wait_s

    def _is_cooled_down(self, prov: str, model: str = "") -> bool:
        key = (prov, model or ProviderConfig.from_env(provider_override=prov).resolved_model())
        return time.monotonic() < self._model_cooldown.get(key, 0.0)

    def _candidate_specs(self, include_primary: bool = True, require_vision: bool = False) -> list[tuple[str, str, str]]:
        """Return ordered (provider, model, reasoning_effort) candidates skipping cooldowns & incompatible models."""
        primary_prov = self.agent.provider_cfg.provider
        primary_model = self.agent.provider_cfg.resolved_model()
        primary_re = default_reasoning_effort(primary_model, self.agent.provider_cfg.reasoning_effort)
        order: list[tuple[str, str, str]] = []
        seen: set[tuple[str, str]] = set()

        def _add(prov: str, model: str, re_eff: str, supports_vis: bool) -> None:
            if require_vision and not supports_vis:
                return
            key = (prov, model)
            if key in seen:
                return
            if prov == primary_prov and model == primary_model:
                seen.add(key)
                order.append((prov, model, re_eff))
                return
            try:
                cfg = ProviderConfig.from_env(provider_override=prov, model_override=model, reasoning_effort=re_eff)
                if cfg.get_api_key():
                    seen.add(key)
                    order.append((prov, model, re_eff))
            except Exception:
                return

        if include_primary:
            _add(primary_prov, primary_model, primary_re, model_supports_vision(primary_model))
        for prov, model, re_eff, vis_ok in FAST_FAILOVER_MODELS:
            _add(prov, model, re_eff, vis_ok)

        healthy = [c for c in order if not self._is_cooled_down(c[0], c[1])]
        return healthy if healthy else order

    def _candidate_providers(self, include_primary: bool = True) -> list[str]:
        out: list[str] = []
        for prov, _m, _r in self._candidate_specs(include_primary=include_primary):
            if prov not in out:
                out.append(prov)
        return out

    def _failover_order(self) -> list[str]:
        primary = self.agent.provider_cfg.provider
        return [p for p in self._candidate_providers(include_primary=False) if p != primary]

    async def _get_client(self, prov: str, model: str, re_eff: str = "none") -> UnifiedVLMClient:
        if prov == self.agent.provider_cfg.provider and model == self.agent.provider_cfg.resolved_model():
            return self.agent.client
        key = (prov, model)
        cl = self._fallback_clients.get(key)
        if cl is None:
            cfg = ProviderConfig.from_env(provider_override=prov, model_override=model, reasoning_effort=re_eff)
            cl = UnifiedVLMClient(cfg, self.agent.ablation)
            await cl.start()
            self._fallback_clients[key] = cl
        return cl

    async def _get_fallback_client(self, prov: str) -> UnifiedVLMClient:
        cfg = ProviderConfig.from_env(provider_override=prov)
        return await self._get_client(prov, cfg.resolved_model(), cfg.reasoning_effort)

    async def prewarm_failover_clients(self, max_text: int = 1, max_vision: int = 1) -> int:
        """Pre-warm top healthy text and vision failover HTTP pools so 429/503/hedges skip cold TLS setup."""
        warmed = 0
        primary = self._primary_key()
        text_specs = [c for c in self._candidate_specs(include_primary=False, require_vision=False) if c[:2] != primary][:max_text]
        vis_specs = [c for c in self._candidate_specs(include_primary=False, require_vision=True) if c[:2] != primary][:max_vision]
        seen: set[tuple[str, str]] = set()
        for prov, model, re_eff in text_specs + vis_specs:
            key = (prov, model)
            if key in seen:
                continue
            seen.add(key)
            try:
                await self._get_client(prov, model, re_eff)
                warmed += 1
            except Exception:
                continue
        return warmed

    def _record_ewma_ttft(self, prov: str, model: str, ttft_ms: float) -> None:
        if ttft_ms <= 0:
            return
        key = (prov, model)
        prev = self._ewma_ttft_ms.get(key)
        self._ewma_ttft_ms[key] = ttft_ms if prev is None else (0.7 * prev + 0.3 * ttft_ms)

    def _hedge_delay_s(self, prov: str, model: str) -> float:
        ewma_ms = self._ewma_ttft_ms.get((prov, model), 450.0)
        return max(0.90, min(2.20, (2.0 * ewma_ms) / 1000.0))

    async def close(self) -> None:
        for cl in self._fallback_clients.values():
            try:
                await cl.close()
            except Exception:
                pass
        self._fallback_clients.clear()

    # ---------- Prompt & Helper Utilities ----------
    def _cached_open_windows_line(self) -> str:
        now = time.monotonic()
        ts, cached = self._open_win_cache
        if (now - ts) < 1.0:
            return cached
        line = ""
        try:
            import src.os_state as _os_state

            fn = getattr(_os_state, "list_open_windows_with_exe", None)
            if fn is not None:
                wins = fn(self.skip_pids, 10)
                if wins:
                    line = "Open: " + ", ".join(
                        f"{t[:38]} [{exe}]" if exe else f"{t[:38]}" for _h, t, exe in wins
                    )
        except Exception:
            line = ""
        self._open_win_cache = (now, line)
        return line

    def _semantic_system_prompt(self) -> str:
        """Return byte-stable system prompt with session-static Installed Apps pinned ahead of volatile state."""
        installed = tuple(self.app_index.installed_names(max_items=36))
        cached_apps, cached_prompt = self._static_sys_cache
        if cached_prompt and cached_apps == installed:
            return cached_prompt
        if installed:
            prompt = f"{SYSTEM_PROMPT_GENERAL}\nInstalled Apps: {', '.join(installed)}"
        else:
            prompt = SYSTEM_PROMPT_GENERAL
        self._static_sys_cache = (installed, prompt)
        return prompt

    def _build_prompt(
        self,
        snap: OSStateSnapshot,
        instruction: str,
        task: TaskState | None = None,
        gate_hint: str = "",
    ) -> str:
        prompt_snap = snap
        max_els = 32
        if self._element_ranker is not None and len(snap.elements) > 14 and not is_modal_elements(snap.elements):
            try:
                ranked_ids = self._element_ranker(instruction, snap, 12)
                if ranked_ids:
                    keep = set(ranked_ids)
                    filtered = [el for el in snap.elements if el.idx in keep]
                    if filtered:
                        prompt_snap = dataclasses.replace(snap, elements=filtered)
                        max_els = min(32, max(12, len(filtered)))
            except Exception:
                prompt_snap = snap
        base = prompt_snap.format_for_prompt(
            installed_apps=[],
            recent_actions=self.agent.client._action_history,
            max_elements=max_els,
        )
        parts: list[str] = [base]
        open_line = self._cached_open_windows_line()
        if open_line:
            parts.append(open_line)
        rt = self._format_recent_turns()
        if rt:
            parts.append(rt)
        if task is not None:
            ctx = task.format_context()
            if ctx:
                parts.append(ctx)
        hint_line = (gate_hint or self._pending_gate_hint or "").strip()
        if hint_line and (task is None or task.step <= 1):
            parts.append(f"Control hint: {hint_line}")
        parts.append(f"Cmd: {instruction}")
        return "\n\n".join(parts)

    async def _smart_settle(
        self,
        settle_s: float,
        prev_title: str,
        launched_url: bool,
        prev_hwnd: int = 0,
        launched_app: bool = False,
    ) -> tuple[OSStateSnapshot | None, float, float]:
        """Adaptive settle: wake on Win32 SetWinEventHook transitions when active, else poll cleanly."""
        t_s0 = time.perf_counter_ns()
        has_ev = bool(
            hasattr(self.os_slot, "has_event_monitor")
            and self.os_slot.has_event_monitor() is True
            and hasattr(self.os_slot, "wait_for_change")
        )
        ev_seq = self.os_slot.event_seq() if has_ev else 0
        if not launched_url and not launched_app and settle_s < 0.6:
            if has_ev:
                await self.os_slot.wait_for_change(ev_seq, timeout_s=max(0.05, settle_s), skip_pids=self.skip_pids)
            else:
                await asyncio.sleep(settle_s)
            settle_ms = (time.perf_counter_ns() - t_s0) / 1_000_000.0
            t_o0 = time.perf_counter_ns()
            try:
                cur = await self.os_slot.refresh(self.skip_pids)
            except Exception:
                cur = None
            obs_ms = (time.perf_counter_ns() - t_o0) / 1_000_000.0
            return cur, settle_ms, obs_ms

        max_wait_s = 3.5 if launched_url else (1.8 if launched_app else max(0.7, settle_s))
        deadline = time.monotonic() + max_wait_s
        first_wait_s = min(0.45, settle_s) if not launched_app else min(0.35, max(0.18, settle_s))
        if has_ev:
            ev_seq, _kind, _h = await self.os_slot.wait_for_change(ev_seq, timeout_s=first_wait_s, skip_pids=self.skip_pids)
        else:
            await asyncio.sleep(first_wait_s)
        cur: OSStateSnapshot | None = None
        obs_ms = 0.0
        while True:
            t_o0 = time.perf_counter_ns()
            try:
                cur = await self.os_slot.refresh(self.skip_pids)
            except Exception:
                cur = None
            obs_ms += (time.perf_counter_ns() - t_o0) / 1_000_000.0
            title = _snap_title(cur)
            cur_hwnd = int(getattr(cur, "hwnd", 0) or 0)
            _el_n, content_n = _snap_counts(cur)
            if launched_url:
                # SPAs update <title> before body hydrates; require real content elements before finishing settle.
                loaded = bool(cur is not None and not _is_transient_window_title(title) and content_n >= 4)
            elif launched_app:
                # Never finish settle while the previous window (e.g. Brave with content>=4) still holds focus.
                # Once a newly launched app takes foreground focus (e.g. 'Untitled - Notepad'), it is ready immediately
                # unless its title is empty or literally 'Loading...'.
                t_low = title.strip().lower()
                app_loading = (not t_low) or t_low in ("loading", "loading...") or t_low.startswith("loading...")
                switched = bool((prev_hwnd and cur_hwnd and cur_hwnd != prev_hwnd) or (title and title != prev_title))
                loaded = bool(cur is not None and switched and not app_loading)
            else:
                loaded = bool(
                    cur is not None
                    and not _is_transient_window_title(title)
                    and (title != prev_title or content_n >= 4)
                )
            if loaded or time.monotonic() >= deadline:
                break
            poll_wait_s = 0.20 if launched_app else 0.25
            if has_ev:
                ev_seq, _kind, _h = await self.os_slot.wait_for_change(ev_seq, timeout_s=poll_wait_s, skip_pids=self.skip_pids)
            else:
                await asyncio.sleep(poll_wait_s)
        total_ms = (time.perf_counter_ns() - t_s0) / 1_000_000.0
        return cur, max(0.0, total_ms - obs_ms), obs_ms

    async def _maybe_verify_state(self, should_verify: bool, instruction: str, summary: str) -> str:
        if not should_verify:
            return summary
        await asyncio.sleep(0.18)
        try:
            fresh = await self.os_slot.refresh(self.skip_pids)
        except Exception:
            return summary
        vals = [
            f"{el.name}: {el.value}" if el.name else el.value
            for el in (getattr(fresh, "elements", None) or ())
            if getattr(el, "control_type", "") in ("Slider", "ProgressBar") and getattr(el, "value", "")
        ]
        if not vals:
            return summary
        state_txt = vals[0][:64]
        self.agent.client.record_action_text(f'"{instruction[:20]}" state -> {state_txt}')
        return f"{summary} ({state_txt})"[:88]

    def _resolve_action(
        self,
        act: ParsedAction,
        snap: OSStateSnapshot,
        full_rect: tuple[int, int, int, int],
    ) -> tuple[ParsedAction, tuple[int, int, int, int] | None, str]:
        if act.kind in ("click", "double_click", "right_click") and act.element_id > 0:
            el = snap.element_by_id(act.element_id)
            if el is None:
                return act, None, ""
            left, top, w, h = full_rect
            nx = max(0, min(1000, int(round(((el.cx - left) / max(1, w)) * 1000))))
            ny = max(0, min(1000, int(round(((el.cy - top) / max(1, h)) * 1000))))
            resolved = ParsedAction(
                kind=act.kind,
                x=nx,
                y=ny,
                label=el.name,
                element_id=el.idx,
                repeat=act.repeat,
                raw=act.raw,
            )
            return resolved, el.rect, el.name
        return act, None, act.label

    def _make_ignored_result(
        self,
        metrics: StreamMetrics,
        t0_ns: int,
        obs_wait_ms: float,
        prompt_build_ms: float,
        prov: str,
        model: str,
        cost: float,
        snap: OSStateSnapshot | None,
        spec_transcript: str = "",
        goal: str = "",
    ) -> PlanResult:
        el_count, content_count = _snap_counts(snap)
        return PlanResult(
            mode="ignored",
            actions_executed=0,
            obs_wait_ms=obs_wait_ms,
            prompt_build_ms=prompt_build_ms,
            ttft_ms=metrics.ttft_ms,
            first_cmd_ms=metrics.ttft_ms,
            llm_total_ms=metrics.total_ms,
            llm_after_stt_ms=metrics.ttft_ms,
            total_ms=(time.perf_counter_ns() - t0_ns) / 1_000_000.0,
            provider_queue_ms=metrics.provider_queue_ms,
            provider_prompt_ms=metrics.provider_prompt_ms,
            provider_completion_ms=metrics.provider_completion_ms,
            prompt_tokens=metrics.prompt_tokens,
            completion_tokens=metrics.completion_tokens,
            cached_tokens=metrics.cached_tokens,
            cost_usd=cost,
            raw_output=metrics.raw_text.strip(),
            summary="Ignored",
            speculative_transcript=spec_transcript,
            provider=prov,
            model=model,
            outcome="ignored",
            ui_element_count=el_count,
            ui_content_count=content_count,
            win_title=_snap_title(snap),
            steps_executed=1,
            goal=goal,
        )

    def _init_task_for_command(self, instruction: str) -> TaskState:
        """Start a fresh TaskState or attach unexpired interrupted/pending/clause context for steering."""
        now = time.monotonic()
        clauses = [g for ts, g in self._pending_bargein_clauses if (now - ts) <= CLAUSE_MERGE_TTL_S]
        self._pending_bargein_clauses.clear()
        merged_inst = instruction
        if clauses and instruction.strip().lower() not in ("stop", "quit", "exit", "cancel"):
            parts: list[str] = []
            for c in clauses + [instruction]:
                cs = c.strip()
                if cs and (not parts or cs not in parts[-1]):
                    parts.append(cs)
            merged_inst = " ".join(parts)

        prev = self._last_task
        self._last_task = None
        if prev is not None and not prev.is_expired() and (
            prev.goal or prev.pending_question or prev.pending_shell_cmd
        ):
            task = prev.copy()
            task.goal = prev.goal or merged_inst
            task.step = 0
            task.stuck_count = 0
            task.last_signature = ""
            task.spoken_parts = []
            task.add_history(f'user: "{merged_inst[:80]}"')
            self._active_task = task
            return task
        task = TaskState(goal=merged_inst)
        self._active_task = task
        return task

    # ---------- Tool & Action Execution ----------
    async def _execute_one_action(
        self,
        act: ParsedAction,
        snap: OSStateSnapshot,
        desktop_rect: tuple[int, int, int, int],
        instruction: str,
        task: TaskState,
        guard: _RepeatGuard,
        outcome: _StepOutcome,
        dry_run: bool,
        allow_coord_click: bool = False,
        source_frame: Any | None = None,
    ) -> tuple[bool, bool]:
        """Execute one parsed action/tool. Returns (handled_ok, escalate_to_vision)."""
        def _note(tag: str, content: str) -> None:
            chunk = task.add_note(tag, content)
            if chunk:
                outcome.tool_notes_added.append(chunk)
        if act.kind == "done":
            outcome.saw_done = True
            return True, False
        if act.kind == "next":
            outcome.saw_next = True
            return True, False
        if act.kind == "stop":
            outcome.saw_stop = True
            return True, False
        if act.kind == "quit":
            outcome.saw_quit = True
            return True, False
        if act.kind == "ignore":
            if outcome.actions_executed == 0 and not outcome.saw_obs and not outcome.spoken_parts:
                outcome.saw_ignore = True
            return True, False
        if act.kind == "look":
            if outcome.actions_executed == 0 and not outcome.saw_obs and not allow_coord_click:
                outcome.need_vision = True
                return False, True
            if not allow_coord_click:
                outcome.need_vision = True
            return True, False
        if act.kind == "say":
            msg = redact_secrets_for_speech(act.text.strip())
            if msg:
                norm_msg = " ".join(re.findall(r"[a-z0-9]+", msg.lower()))
                is_dup = bool(
                    norm_msg
                    and task.last_spoken_norm
                    and (
                        norm_msg == task.last_spoken_norm
                        or (len(norm_msg) >= 24 and norm_msg[:40] == task.last_spoken_norm[:40])
                    )
                )
                if is_dup:
                    outcome.duplicate_blocked = True
                    outcome.saw_done = True
                    outcome.action_statuses.append("blocked")
                    task.stuck_count += 1
                    _note(
                        "SYSTEM",
                        "Already told the user that answer. Emit DONE instead of repeating SAY.",
                    )
                    outcome.step_actions.append("SKIP_DUP_SAY")
                    return True, False
                task.last_spoken_norm = norm_msg
                outcome.spoken_parts.append(msg)
                task.spoken_parts.append(msg)
                task.add_history(f"SAY {msg[:44]}")
                if not outcome.first_summary:
                    outcome.first_summary = _summarize_action(ParsedAction(kind="say", text=msg, raw=act.raw))
                outcome.step_actions.append(f"SAY {msg[:24]}")
            return True, False
        if act.kind == "ask":
            q = act.text.strip() or "Could you clarify what you'd like me to do?"
            outcome.saw_ask = True
            outcome.ask_question = q
            outcome.first_summary = f"Ask: {q[:42]}"
            outcome.step_actions.append(f"ASK {q[:24]}")
            return True, False

        if outcome.first_cmd_ns == 0:
            outcome.first_cmd_ns = time.perf_counter_ns()

        # Observation / OS tool commands
        if act.kind in _OBS_KINDS or act.kind in ("clip", "focus", "win_op"):
            t_e0 = time.perf_counter_ns()
            is_dry = self._is_dry_run(dry_run)
            if act.kind == "read":
                import src.os_state as _os_state

                read_title = ""
                extract_wt_fn = getattr(_os_state, "extract_visible_text_with_title", None)
                if extract_wt_fn is not None:
                    read_title, text = await asyncio.to_thread(extract_wt_fn, self.skip_pids, 2400, 260.0)
                    if not (text or "").strip() and task.launched_urls:
                        # Newly launched browser tabs can still be painting their first DOM frame.
                        await asyncio.sleep(0.55)
                        read_title, text = await asyncio.to_thread(extract_wt_fn, self.skip_pids, 2400, 260.0)
                else:
                    extract_fn, _, _ = _try_import_os_state_helpers()
                    text = await asyncio.to_thread(extract_fn, self.skip_pids, 2400, 260.0) if extract_fn is not None else ""
                snap_t = _snap_title(snap)
                mismatch = bool(
                    read_title
                    and snap_t
                    and read_title.lower()[:18] not in snap_t.lower()
                    and snap_t.lower()[:18] not in read_title.lower()
                )
                norm_read = " ".join((text or "").split())
                if mismatch:
                    _note(
                        "READ",
                        f"[WINDOW '{read_title[:48]}' != expected '{snap_t[:48]}'] Focus changed before reading — call WIN then FOCUS '{snap_t[:36]}' or retry.",
                    )
                    task.add_history(f"READ_MISMATCH ({read_title[:24]})")
                    outcome.action_statuses.append("stale")
                elif norm_read and norm_read == task.last_read_text:
                    task.read_unchanged_count += 1
                    outcome.duplicate_blocked = True
                    task.stuck_count += 1
                    _note(
                        "SYSTEM",
                        "Screen text is unchanged since the previous READ. Do NOT call READ again; "
                        "click a control, LOOK, SAY the answer, or ASK the user.",
                    )
                    task.add_history("READ (unchanged)")
                    outcome.action_statuses.append("blocked")
                    if task.read_unchanged_count >= 2:
                        outcome.need_vision = True
                else:
                    task.last_read_text = norm_read
                    task.read_unchanged_count = 0
                    label_hdr = f"[{read_title[:48]}] " if read_title else ""
                    short_hint = (
                        "\n(Short screen text — if the requested heading/paragraph is below the fold, scroll `S 480` and `READ` again.)"
                        if (0 < len(text) < 320)
                        else ""
                    )
                    _note("READ", f"{label_hdr}{text}{short_hint}" if text else f"{label_hdr}(no visible text)")
                    task.add_history(f"READ ({len(text)} chars)")
                    outcome.action_statuses.append("done")
                outcome.saw_obs = True
                outcome.actions_executed += 1
                outcome.step_actions.append("READ")
            elif act.kind == "getclip":
                if is_dry:
                    txt = "(dry-run clipboard skipped)"
                else:
                    ok, txt, err = await asyncio.to_thread(clipboard_get, 1200)
                    txt = txt if ok else f"error: {err}"
                _note("CLIPBOARD", txt or "(empty)")
                task.add_history("GETCLIP")
                outcome.action_statuses.append("dry_run" if is_dry else "done")
                outcome.saw_obs = True
                outcome.actions_executed += 1
                outcome.step_actions.append("GETCLIP")
            elif act.kind == "clip":
                if _is_placeholder_arg(act.text):
                    outcome.saw_next = True
                    outcome.action_statuses.append("blocked")
                    task.add_history("SKIP_PLACEHOLDER CLIP")
                    return True, False
                if is_dry:
                    task.add_history(f"[DRY-RUN] CLIP ({len(act.text)} chars)")
                    outcome.actions_executed += 1
                    outcome.action_statuses.append("dry_run")
                else:
                    ok, err = await asyncio.to_thread(clipboard_set, act.text)
                    if ok:
                        outcome.actions_executed += 1
                        outcome.action_statuses.append("done")
                        task.add_history(f"CLIP ({len(act.text)} chars)")
                        task.add_milestone("Copied to clipboard")
                        _note("CLIPBOARD", f"Updated clipboard ({len(act.text)} chars): {act.text[:160]}")
                    else:
                        outcome.last_err = err
                        outcome.action_statuses.append("failed")
                        _note("CLIP_ERR", err)
                outcome.step_actions.append("CLIP")
            elif act.kind == "win_list":
                import src.os_state as _os_state

                list_exe_fn = getattr(_os_state, "list_open_windows_with_exe", None)
                if list_exe_fn is not None:
                    wins_exe = await asyncio.to_thread(list_exe_fn, self.skip_pids, 20)
                    formatted = ", ".join(
                        f"{t[:40]} [{exe}]" if exe else f"{t[:40]}" for _h, t, exe in wins_exe
                    ) or "(none)"
                    w_cnt = len(wins_exe)
                else:
                    _, list_fn, _ = _try_import_os_state_helpers()
                    wins = await asyncio.to_thread(list_fn, self.skip_pids, 20) if list_fn is not None else []
                    formatted = ", ".join(f"{t[:40]}" for _h, t in wins) or "(none)"
                    w_cnt = len(wins)
                if formatted == task.last_win_list and formatted != "(none)":
                    outcome.duplicate_blocked = True
                    task.stuck_count += 1
                    _note(
                        "SYSTEM",
                        "Window list is unchanged since the previous WIN. Use FOCUS <title_or_exe> or act on the active window.",
                    )
                    task.add_history("WIN (unchanged)")
                    outcome.action_statuses.append("blocked")
                else:
                    task.last_win_list = formatted
                    _note("WINDOWS", formatted)
                    task.add_history(f"WIN ({w_cnt})")
                    outcome.action_statuses.append("done")
                outcome.saw_obs = True
                outcome.actions_executed += 1
                outcome.step_actions.append("WIN")
            elif act.kind == "focus":
                cur_t = _snap_title(snap).lower()
                q_low = act.text.strip().lower()
                if not is_dry and cur_t and q_low and (q_low in cur_t or cur_t in q_low):
                    hist_tag = f"ALREADY_FOCUSED {_snap_title(snap)[:24]}"
                    if task.history and task.history[-1] == hist_tag:
                        # Only block when the model repeats self-FOCUS in a loop on the same window.
                        outcome.duplicate_blocked = True
                        task.stuck_count += 1
                        _note(
                            "SYSTEM",
                            f"Repeated FOCUS on already-active '{_snap_title(snap)}'. Stop calling FOCUS — act on this window or emit DONE.",
                        )
                        task.add_history(f"SKIP_DUP FOCUS {act.text[:20]}")
                        outcome.action_statuses.append("blocked")
                    else:
                        # First self-FOCUS is a harmless no-op (already on target window): record 'done'
                        # so it never triggers spurious parse_error, stuck_count++, or auto_vision.
                        outcome.actions_executed += 1
                        outcome.action_statuses.append("done")
                        _note(
                            "SYSTEM",
                            f"Already focused on '{_snap_title(snap)}'. Act on this window directly now, or emit DONE if switching was the entire goal.",
                        )
                        task.add_history(hist_tag)
                        if not outcome.first_summary:
                            outcome.first_summary = f"Already on {_snap_title(snap)[:28]}"
                elif is_dry:
                    task.add_history(f"[DRY-RUN] FOCUS {act.text[:24]}")
                    outcome.actions_executed += 1
                    outcome.action_statuses.append("dry_run")
                    outcome.settle_s = max(outcome.settle_s, 0.3)
                else:
                    _, _, focus_fn = _try_import_os_state_helpers()
                    if focus_fn is None:
                        outcome.last_err = "focus_window_by_title unavailable"
                        outcome.action_statuses.append("unsupported")
                    else:
                        ok, matched, err = await asyncio.to_thread(focus_fn, act.text, self.skip_pids)
                        if ok:
                            outcome.actions_executed += 1
                            outcome.action_statuses.append("done")
                            outcome.settle_s = max(outcome.settle_s, 0.35)
                            task.add_history(f"FOCUS {matched[:24]}")
                            if not outcome.first_summary:
                                outcome.first_summary = _summarize_action(act, matched)
                            # Allow Windows to finish transferring keyboard focus before a same-step K/T (e.g. FOCUS Notepad | K ctrl+v).
                            await asyncio.sleep(0.18)
                        else:
                            outcome.last_err = err
                            outcome.action_statuses.append("failed")
                            _note("FOCUS_ERR", err)
                outcome.step_actions.append(f"FOCUS {act.text[:18]}")
            elif act.kind == "win_op":
                if is_dry:
                    task.add_history(f"[DRY-RUN] WINOP {act.key} {act.text[:20]}".strip())
                    outcome.actions_executed += 1
                    outcome.action_statuses.append("dry_run")
                    outcome.settle_s = max(outcome.settle_s, 0.25)
                else:
                    import src.os_state as _os_state

                    await self._wait_if_paused()
                    winop_fn = getattr(_os_state, "window_state_op", None)
                    if winop_fn is None:
                        outcome.last_err = "window_state_op unavailable"
                        outcome.action_statuses.append("unsupported")
                    else:
                        ok, matched, err = await asyncio.to_thread(winop_fn, act.key, act.text, self.skip_pids)
                        if ok:
                            outcome.actions_executed += 1
                            outcome.action_statuses.append("done")
                            outcome.settle_s = max(outcome.settle_s, 0.25)
                            self._open_win_cache = (0.0, "")
                            summ_w = _summarize_action(act, matched)
                            task.add_history(f"WINOP {act.key} {matched[:24]}")
                            task.add_milestone(summ_w)
                            if not outcome.first_summary:
                                outcome.first_summary = summ_w
                        else:
                            outcome.last_err = err
                            outcome.action_statuses.append("failed")
                            _note("WINOP_ERR", err)
                outcome.step_actions.append(f"WINOP {act.key}")
            elif act.kind == "calc":
                if _is_placeholder_arg(act.text):
                    outcome.saw_next = True
                    task.add_history("SKIP_PLACEHOLDER CALC")
                    return True, False
                ok, res_txt = safe_calc(act.text)
                _note("CALC", f"{act.text} = {res_txt}" if ok else f"{act.text} -> error: {res_txt}")
                task.add_history(f"CALC {act.text[:20]}={res_txt[:16]}")
                outcome.action_statuses.append("done" if ok else "failed")
                outcome.saw_obs = True
                outcome.actions_executed += 1
                outcome.step_actions.append(f"CALC {act.text[:18]}")
                if not outcome.first_summary:
                    outcome.first_summary = f"{act.text} = {res_txt}"[:48] if ok else f"Calc err: {res_txt[:36]}"
            elif act.kind == "shell":
                if is_dry:
                    _note("SHELL", f"[DRY-RUN] skipped: {act.text}")
                    task.add_history(f"[DRY-RUN] SH {act.text[:24]}")
                    outcome.action_statuses.append("dry_run")
                    outcome.saw_obs = True
                    outcome.actions_executed += 1
                    outcome.step_actions.append(f"SH {act.text[:18]}")
                else:
                    await self._wait_if_paused()
                    ok, needs_confirm, out_txt = await asyncio.to_thread(run_safe_shell, act.text, 8.0, 1200)
                    if needs_confirm:
                        task.pending_shell_cmd = act.text
                        q = f"Confirm running shell command: {act.text[:60]}? ({out_txt[:40]})"
                        outcome.saw_ask = True
                        outcome.ask_question = q
                        outcome.first_summary = f"Ask: {q[:42]}"
                        outcome.action_statuses.append("blocked")
                        _note("SHELL_BLOCKED", f"{act.text} -> {out_txt}")
                        outcome.step_actions.append("SH_BLOCKED")
                    else:
                        _note("SHELL", out_txt or ("(ok, no output)" if ok else "(failed)"))
                        task.add_history(f"SH {act.text[:22]} ({'ok' if ok else 'err'})")
                        outcome.action_statuses.append("done" if ok else "failed")
                        outcome.saw_obs = True
                        outcome.actions_executed += 1
                        outcome.step_actions.append(f"SH {act.text[:18]}")
            t_e1 = time.perf_counter_ns()
            outcome.exec_ms += (t_e1 - t_e0) / 1_000_000.0
            if outcome.first_action_done_ns == 0:
                outcome.first_action_done_ns = t_e1
            if not outcome.first_summary:
                outcome.first_summary = _summarize_action(act)
            guard.record(act)
            return True, False

        # GUI actions (C/D/R/T/K/S/L/W)
        if act.kind == "type" and _is_placeholder_arg(act.text):
            outcome.saw_next = True
            task.add_history("SKIP_PLACEHOLDER T")
            return True, False
        if act.kind in ("click", "double_click", "right_click") and act.label.upper() in ("NEXT", "DONE"):
            # Handle inline trailing control word emitted on the same line (e.g. "C #2 NEXT").
            if act.label.upper() == "NEXT":
                outcome.saw_next = True
            else:
                outcome.saw_done = True
            act = dataclasses.replace(act, label="")
        if act.kind in ("click", "double_click", "right_click") and act.element_id == 0 and not allow_coord_click:
            return (False, True) if outcome.actions_executed == 0 else (True, False)
        allowed, act = guard.allow(act)
        if not allowed:
            return True, False
        resolved, rect, lbl = self._resolve_action(act, snap, desktop_rect)
        if act.kind in ("click", "double_click", "right_click") and act.element_id > 0 and rect is None:
            return (False, True) if outcome.actions_executed == 0 else (True, False)
        # Task-level confirmation guard for irreversible clicks:
        # 1. Always ask ONCE per TaskState before the first destructive click (even if "delete" was in goal).
        # 2. If the user just answered our confirmation prompt and the LLM proceeded to emit a destructive click,
        #    promote approval for this task so inner modal confirms ("Revoke key") and multi-item deletes don't nag.
        if resolved.kind in ("click", "double_click") and lbl:
            if _matches_destructive_verb(lbl) is not None and task.awaiting_destructive_confirm:
                task.destructive_approved = True
                task.awaiting_destructive_confirm = False
                task.pending_question = ""
            bad_verb = _requires_click_confirmation(
                lbl,
                task.goal,
                task.pending_question,
                destructive_approved=task.destructive_approved,
            )
            if bad_verb is not None:
                task.awaiting_destructive_confirm = True
                outcome.saw_ask = True
                outcome.ask_question = f"Confirm clicking '{lbl[:48]}'?"
                outcome.first_summary = f"Ask: {outcome.ask_question[:42]}"
                outcome.step_actions.append(f"GUARD_ASK {bad_verb}")
                return True, False
        # Guard K alt+f4 against accidentally closing a DIFFERENT window revealed mid-task (e.g. host IDE after browser closed).
        if resolved.kind == "key" and resolved.key.lower() == "alt+f4":
            cur_hwnd = int(getattr(snap, "hwnd", 0) or 0)
            if task.initial_hwnd and cur_hwnd and cur_hwnd != task.initial_hwnd and not task.destructive_approved:
                wt_lbl = (_snap_title(snap) or "this window")[:44]
                task.awaiting_destructive_confirm = True
                outcome.saw_ask = True
                outcome.ask_question = f"Confirm closing '{wt_lbl}'?"
                outcome.first_summary = f"Ask: {outcome.ask_question[:42]}"
                outcome.step_actions.append("GUARD_ASK alt+f4_new_win")
                return True, False
        # Task-level identical-state click/key loop guard (blocks e.g. 3x Reload, 10x alt+tab, 2x esc loops).
        cur_sig = _snap_signature(snap)
        win_low = _snap_title(snap).lower()
        click_sig_key = (win_low, (lbl or "").strip().lower(), cur_sig)
        key_sig_key = (win_low, resolved.key.lower(), cur_sig) if resolved.kind == "key" else ("", "", "")
        if (
            resolved.kind in ("click", "double_click")
            and lbl
            and task.last_click_sig == click_sig_key
            and task.stuck_count >= 1
        ):
            outcome.duplicate_blocked = True
            outcome.saw_next = True
            outcome.action_statuses.append("blocked")
            task.stuck_count += 1
            el_dup = snap.element_by_id(resolved.element_id) if resolved.element_id > 0 else None
            if el_dup is not None and getattr(el_dup, "control_type", "") in ("Edit", "Document"):
                dup_msg = (
                    f"Already clicked input '{lbl[:36]}' (caret focus may not change the UI tree). "
                    "Type (`T ...`) or paste (`K ctrl+v`) instead of clicking it again."
                )
            else:
                dup_msg = (
                    f"Clicking '{lbl[:36]}' did not change the page. Do NOT click it again; try a different action, close tab (K ctrl+w), LOOK, or ASK."
                )
            _note("SYSTEM", dup_msg)
            task.add_history(f"SKIP_DUP_CLICK {lbl[:24]}")
            outcome.step_actions.append(f"SKIP_DUP_CLICK {lbl[:20]}")
            return True, False
        if (
            resolved.kind == "key"
            and resolved.key.lower() in _REPEAT_GUARD_KEYS
            and task.last_key_sig == key_sig_key
            and task.stuck_count >= 1
        ):
            outcome.duplicate_blocked = True
            outcome.saw_next = True
            outcome.action_statuses.append("blocked")
            task.stuck_count += 1
            k_low = resolved.key.lower()
            if "tab" in k_low:
                hint = "Use WIN then FOCUS <title> to switch to a named window instead of repeating alt+tab."
            elif k_low in ("ctrl+a", "ctrl+c"):
                hint = (
                    f"Repeating {resolved.key} did not change the UI or clipboard. "
                    "Focus may be on the wrong control (e.g. address bar); use READ to inspect page content, check [CLIPBOARD], or switch focus."
                )
            else:
                hint = "Repeating that key did not change the UI; click a control, LOOK, or ASK the user."
            _note("SYSTEM", hint)
            task.add_history(f"SKIP_DUP_KEY {resolved.key}")
            outcome.step_actions.append(f"SKIP_DUP_KEY {resolved.key}")
            return True, False
        # Pre-click freshness precondition (Kinglet/OpenDive contract + Seabed safety_guard ROI diff):
        # never click after the foreground window changed or the target ROI mutated mid-inference.
        if resolved.kind in ("click", "double_click", "right_click") and not self._is_dry_run(dry_run):
            live_snap = self.os_slot.get() if self.os_slot is not None else None
            snap_hwnd = int(getattr(snap, "hwnd", 0) or 0)
            live_hwnd = int(getattr(live_snap, "hwnd", 0) or 0) if live_snap is not None else 0
            if snap_hwnd and live_hwnd and live_hwnd != snap_hwnd:
                outcome.last_err = f"Stale click target: window changed ({_snap_title(snap)} -> {_snap_title(live_snap)})"
                outcome.action_statuses.append("stale")
                _note(
                    "SYSTEM",
                    f"Active window changed from '{_snap_title(snap)}' to '{_snap_title(live_snap)}' before clicking; re-observe before acting.",
                )
                task.add_history(f"STALE_CLICK {lbl[:24] or f'#{resolved.element_id}'}")
                outcome.step_actions.append(f"STALE_CLICK {lbl[:20] or f'#{resolved.element_id}'}")
                outcome.saw_next = True
                return True, False
            if source_frame is not None and hasattr(self.agent, "state"):
                cur_frame = self.agent.state.latest_frame.get()
                if cur_frame is not None and cur_frame is not source_frame:
                    from src.safety_guard import check_click_freshness

                    verdict = check_click_freshness(source_frame, cur_frame, resolved.x, resolved.y)
                    if not verdict.safe:
                        outcome.last_err = f"Stale vision click: {verdict.reason}"
                        outcome.action_statuses.append("stale")
                        _note(
                            "SYSTEM",
                            f"Screen changed under target before clicking ({verdict.reason}); re-observe before acting.",
                        )
                        task.add_history(f"STALE_ROI {verdict.tier_triggered}")
                        outcome.step_actions.append(f"STALE_ROI {verdict.tier_triggered}")
                        outcome.saw_next = True
                        return True, False
        # Pass through Seabed's own HUD pill when a click target lies underneath it;
        # when UIA pattern-first is eligible, defer pill hiding into Win32Executor so
        # pattern dispatch never flickers the pill.
        target_el_obj = (
            snap.element_by_id(resolved.element_id)
            if resolved.kind in ("click", "double_click", "right_click") and resolved.element_id > 0
            else None
        )
        can_pattern_click = bool(
            resolved.kind == "click"
            and target_el_obj is not None
            and getattr(target_el_obj, "runtime_id", ())
            and int(getattr(snap, "hwnd", 0) or 0) > 0
        )
        hide_pill_for_click = False
        defer_pill_hide = False
        if resolved.kind in ("click", "double_click", "right_click") and self.hud is not None and hasattr(self.hud, "is_point_in_pill"):
            wl, wt, ww, wh = desktop_rect
            px_chk = int(wl + (resolved.x / 1000.0) * ww)
            py_chk = int(wt + (resolved.y / 1000.0) * wh)
            if self.hud.is_point_in_pill(px_chk, py_chk):
                if not self._is_dry_run(dry_run) and hasattr(self.hud, "set_pill_hidden"):
                    if can_pattern_click and hasattr(self.executor, "set_pointer_guard"):
                        defer_pill_hide = True
                    else:
                        hide_pill_for_click = bool(self.hud.set_pill_hidden(True))
                if not hide_pill_for_click and not defer_pill_hide and not self._is_dry_run(dry_run):
                    outcome.last_err = "Target covered by Seabed HUD pill"
                    outcome.action_statuses.append("blocked")
                    _note("SYSTEM", "Target coordinates are covered by Seabed's own control pill; use keyboard shortcut (e.g. K ctrl+l) instead.")
                    outcome.step_actions.append("BLOCKED_PILL")
                    outcome.saw_next = True
                    return True, False
        if rect is not None and hasattr(self.executor, "set_next_highlight_rect"):
            self.executor.set_next_highlight_rect(rect)
        if hasattr(self.executor, "set_next_target_element"):
            self.executor.set_next_target_element(
                target_el_obj,
                hwnd=int(getattr(snap, "hwnd", 0) or 0),
            )
        if defer_pill_hide and hasattr(self.executor, "set_pointer_guard"):
            self.executor.set_pointer_guard(
                lambda: bool(self.hud.set_pill_hidden(True)),
                lambda: self.hud.set_pill_hidden(False),
            )
        if self.hud is not None and not outcome.first_summary:
            self.hud.set_state("ACTING", _summarize_action(resolved, lbl))

        # Guard Chrome window caption buttons (Minimize/Maximize/Restore/Close) from accidental clicks
        # (e.g. clicking window 'Close' when the user only asked to close a tab via K ctrl+w).
        if resolved.kind in ("click", "double_click") and resolved.element_id > 0:
            el_cap = snap.element_by_id(resolved.element_id)
            if (
                el_cap is not None
                and bool(getattr(el_cap, "is_chrome", False))
                and (getattr(el_cap, "name", "") or "").strip().lower() in _CAPTION_BUTTON_LABELS
            ):
                outcome.duplicate_blocked = True
                outcome.saw_next = True
                outcome.action_statuses.append("blocked")
                task.stuck_count += 1
                _note(
                    "SYSTEM",
                    f"Blocked clicking window caption button '{lbl}'. Use K ctrl+w to close a tab or K alt+f4 to close the active window.",
                )
                task.add_history(f"BLOCKED_CAPTION {lbl[:20]}")
                outcome.step_actions.append(f"BLOCKED_CAPTION {lbl[:16]}")
                return True, False
        # Task-level duplicate URL launch guard (stops infinite duplicate-tab loops like 7x L same URL).
        if act.kind == "launch":
            raw_target = act.text.strip().strip('"').strip("'")
            low_target = raw_target.lower()
            if low_target.startswith(("http://", "https://")):
                url_norm = low_target.rstrip("/")
                if url_norm in task.launched_urls:
                    outcome.duplicate_blocked = True
                    outcome.saw_next = True
                    outcome.action_statuses.append("blocked")
                    task.stuck_count += 1
                    _note(
                        "SYSTEM",
                        f"Already opened {raw_target} (current window: {_snap_title(snap) or 'unknown'}). "
                        "Do NOT relaunch the same URL. Use https://www.google.com/search?q=<query>, READ/LOOK, or ASK.",
                    )
                    task.add_history(f"SKIP_DUP_URL {raw_target[:36]}")
                    outcome.step_actions.append(f"SKIP_DUP {raw_target[:24]}")
                    return True, False
            elif not self._is_dry_run(dry_run):
                # Focus-before-launch OS semantics (like macOS `open -a`): if a matching app window is
                # already open and the goal does not ask for a new/another window, focus it cleanly.
                goal_low = (task.goal or instruction or "").lower()
                wants_new_win = any(tok in goal_low for tok in ("new window", "another window", "second window"))
                if not wants_new_win:
                    import src.os_state as _os_state

                    list_wins_fn = getattr(_os_state, "list_open_windows_with_exe", None)
                    focus_fn = getattr(_os_state, "focus_window_by_title", None)
                    if list_wins_fn is not None and focus_fn is not None:
                        try:
                            from pathlib import Path as _Path

                            open_wins = await asyncio.to_thread(list_wins_fn, self.skip_pids, 16)
                            has_existing = any(
                                (exe and _Path(exe).stem.lower() == low_target)
                                or wt.lower() == low_target
                                or wt.lower().endswith(f" - {low_target}")
                                for _hw, wt, exe in open_wins
                            )
                        except Exception:
                            has_existing = False
                        if has_existing:
                            await self._wait_if_paused()
                            t_f0 = time.perf_counter_ns()
                            f_ok, matched, _f_err = await asyncio.to_thread(focus_fn, raw_target, self.skip_pids)
                            if f_ok:
                                outcome.exec_ms += (time.perf_counter_ns() - t_f0) / 1_000_000.0
                                outcome.actions_executed += 1
                                outcome.action_statuses.append("done")
                                outcome.settle_s = max(outcome.settle_s, 0.35)
                                if outcome.first_action_done_ns == 0:
                                    outcome.first_action_done_ns = time.perf_counter_ns()
                                summ_one = f"Focused {matched or raw_target}"[:36]
                                if not outcome.first_summary:
                                    outcome.first_summary = summ_one
                                task.add_history(f"FOCUS_EXISTING {matched[:24]}")
                                task.add_milestone(summ_one)
                                outcome.step_actions.append(f"FOCUS_EXISTING {raw_target[:18]}")
                                await asyncio.sleep(0.18)
                                return True, False

        # Capture focused editable/document char count before paste/type so post-action deltas
        # confirm success even when the window title does not change.
        if (
            not self._is_dry_run(dry_run)
            and (resolved.kind == "type" or (resolved.kind == "key" and resolved.key.lower() == "ctrl+v"))
        ):
            try:
                import src.os_state as _os_state

                rfl_fn = getattr(_os_state, "read_focused_text_length", None)
                if rfl_fn is not None:
                    pre_len, _pre_ct = await asyncio.to_thread(rfl_fn, self.skip_pids)
                    outcome.pre_focus_text_len = int(pre_len)
                    outcome.pre_focus_hwnd = int(getattr(snap, "hwnd", 0) or 0)
            except Exception:
                pass

        await self._wait_if_paused()
        t_e0 = time.perf_counter_ns()
        try:
            if hide_pill_for_click:
                await asyncio.sleep(0.035)
            res = await self.executor.execute(resolved, desktop_rect)
        finally:
            if hide_pill_for_click and self.hud is not None and hasattr(self.hud, "set_pill_hidden"):
                self.hud.set_pill_hidden(False)
            if defer_pill_hide and hasattr(self.executor, "set_pointer_guard"):
                self.executor.set_pointer_guard(None, None)
        t_e1 = time.perf_counter_ns()
        outcome.exec_ms += (t_e1 - t_e0) / 1_000_000.0
        res_status = str(getattr(res, "status", "") or ("done" if res.ok else "failed"))
        outcome.action_statuses.append(res_status)
        via_val = str(getattr(res, "exec_via", "") or "")
        if via_val:
            outcome.exec_via = via_val
        if res.ok:
            outcome.actions_executed += 1
            guard.record(resolved)
            if resolved.kind == "launch":
                raw_l = resolved.text.strip().strip('"').strip("'").lower()
                if raw_l.startswith(("http://", "https://")):
                    task.launched_urls.add(raw_l.rstrip("/"))
                outcome.settle_s = max(outcome.settle_s, 0.7)
            elif resolved.kind in ("click", "double_click") or (
                resolved.kind == "key"
                and (resolved.key.lower() in ("enter", "return") or resolved.key.lower() in _FOCUS_KEYS or resolved.key.lower().startswith("win+"))
            ):
                outcome.settle_s = max(outcome.settle_s, 0.35)
            if resolved.kind in ("click", "double_click") and lbl:
                lbl_l = lbl.strip().lower()
                if any(tok in lbl_l for tok in _WINDOW_CLOSE_LABELS):
                    outcome.closed_window_action = True
            elif resolved.kind == "key" and resolved.key.lower() == "alt+f4":
                outcome.closed_window_action = True
            if resolved.kind in ("click", "double_click", "right_click") and resolved.element_id > 0:
                el_obj = snap.element_by_id(resolved.element_id)
                if el_obj is not None and getattr(el_obj, "control_type", "") in ("Slider", "ProgressBar"):
                    outcome.needs_verify = True
            elif resolved.kind == "key" and int(getattr(resolved, "repeat", 1) or 1) >= 2:
                outcome.needs_verify = True
            if not outcome.clicked_label and resolved.kind in ("click", "double_click", "right_click"):
                outcome.clicked_label = lbl or resolved.label
            if outcome.first_action_done_ns == 0:
                outcome.first_action_done_ns = t_e1
            entry = _format_recent_entry(instruction, resolved, lbl)
            self.agent.client.record_action_text(entry)
            task.add_history(entry)
            summ_one = _summarize_action(resolved, lbl)
            task.add_milestone(summ_one)
            if resolved.kind in ("click", "double_click") and lbl:
                task.last_click_sig = click_sig_key
            elif resolved.kind == "key":
                task.last_key_sig = key_sig_key
                if resolved.key.lower() in ("ctrl+c", "ctrl+x") and not self._is_dry_run(dry_run):
                    await asyncio.sleep(0.06)
                    c_ok, c_txt, _c_err = await asyncio.to_thread(clipboard_get, 400)
                    if c_ok and c_txt.strip():
                        _note(
                            "CLIPBOARD",
                            f"({len(c_txt)} chars after {resolved.key}): {c_txt[:360]}",
                        )
                    else:
                        _note(
                            "CLIPBOARD",
                            f"(empty after {resolved.key} — nothing copied; focus content or use READ)",
                        )
                    outcome.saw_obs = True
            outcome.step_actions.append(resolved.raw or resolved.kind)
            if not outcome.first_summary:
                outcome.first_summary = summ_one
        else:
            outcome.last_err = res.error
        if resolved.kind in ("type", "key"):
            await asyncio.sleep(0.02)
        return True, False

    # ---------- Single Step Runners (Semantic & Vision) ----------
    async def _run_semantic_step(
        self,
        instruction: str,
        snap: OSStateSnapshot,
        desktop_rect: tuple[int, int, int, int],
        task: TaskState,
        dry_run: bool,
        cmd_id: int = 0,
        settle_ms: float = 0.0,
        obs_wait_ms: float = 0.0,
    ) -> _StepOutcome:
        t_p0 = time.perf_counter_ns()
        user_prompt = self._build_prompt(snap, instruction, task=task)
        p_build_ms = (time.perf_counter_ns() - t_p0) / 1_000_000.0
        candidates = self._candidate_specs(include_primary=True, require_vision=False)
        last_out = _StepOutcome()
        sys_prompt = self._semantic_system_prompt()
        max_tok = max(96, int(self.agent.ablation.max_tokens))

        async def _consume_stream(
            client: UnifiedVLMClient,
            prov: str,
            model: str,
            attempt_i: int,
            *,
            initial_deltas: list[str] | None = None,
            stream_iter: Any | None = None,
            metrics_override: StreamMetrics | None = None,
            t_req_ns: int = 0,
        ) -> _StepOutcome:
            out = _StepOutcome(provider=prov, model=client.provider_cfg.resolved_model())
            if metrics_override is not None:
                out.metrics = metrics_override
            self.last_attempt_provider = prov
            self.last_attempt_model = out.model
            parser = LineParser()
            guard = _RepeatGuard()
            metrics = out.metrics
            phase = "semantic" if attempt_i == 0 else "semantic_failover"
            req_start = t_req_ns or time.perf_counter_ns()

            async def _handle_delta(delta: str) -> bool:
                for act in parser.feed(delta):
                    _ok, esc = await self._execute_one_action(
                        act, snap, desktop_rect, instruction, task, guard, out, dry_run=dry_run
                    )
                    if (
                        esc
                        or out.saw_ignore
                        or out.saw_stop
                        or out.saw_quit
                        or out.saw_ask
                        or out.saw_next
                        or out.saw_obs
                        or out.saw_done
                        or guard.stop_stream
                    ):
                        return True
                return (
                    out.need_vision
                    or out.saw_ignore
                    or out.saw_stop
                    or out.saw_quit
                    or out.saw_ask
                    or out.saw_next
                    or out.saw_obs
                    or out.saw_done
                    or guard.stop_stream
                )

            try:
                stopped = False
                if initial_deltas:
                    for d0 in initial_deltas:
                        if await _handle_delta(d0):
                            stopped = True
                            break
                if not stopped:
                    if stream_iter is None:
                        stream_iter = client.stream_text_fast(sys_prompt, user_prompt, metrics, max_tokens=max_tok)
                    async for delta in stream_iter:
                        if await _handle_delta(delta):
                            stopped = True
                            break
                if not stopped:
                    for act in parser.flush():
                        _ok, esc = await self._execute_one_action(
                            act, snap, desktop_rect, instruction, task, guard, out, dry_run=dry_run
                        )
                        if (
                            esc
                            or out.saw_ignore
                            or out.saw_stop
                            or out.saw_quit
                            or out.saw_ask
                            or out.saw_next
                            or out.saw_obs
                            or out.saw_done
                            or guard.stop_stream
                        ):
                            break
            except asyncio.CancelledError:
                out.cancelled = True
                self._record_step_trace(
                    cmd_id=cmd_id, step_idx=task.step, phase=phase, out=out, snap=snap, task=task,
                    prompt_text=user_prompt, tool_notes="", settle_ms=settle_ms, obs_wait_ms=obs_wait_ms,
                    prompt_build_ms=p_build_ms,
                )
                return out
            except Exception as exc:
                out.error = str(exc)
                self._record_step_trace(
                    cmd_id=cmd_id, step_idx=task.step, phase=phase, out=out, snap=snap, task=task,
                    prompt_text=user_prompt, tool_notes="", settle_ms=settle_ms, obs_wait_ms=obs_wait_ms,
                    prompt_build_ms=p_build_ms,
                )
                return out

            f_cmd_ms = max(0.0, (out.first_cmd_ns - req_start) / 1_000_000.0) if out.first_cmd_ns else float(metrics.ttft_ms or 0.0)
            tool_delta = "\n".join(out.tool_notes_added).strip()
            if metrics.http_status in (429,) or metrics.http_status >= 500:
                if metrics.http_status == 429:
                    self._mark_cooldown(prov, model, metrics.retry_after_s, metrics.raw_text)
                self._record_step_trace(
                    cmd_id=cmd_id, step_idx=task.step, phase=phase, out=out, snap=snap, task=task,
                    prompt_text=user_prompt, tool_notes="", settle_ms=settle_ms, obs_wait_ms=obs_wait_ms,
                    prompt_build_ms=p_build_ms, first_cmd_ms=f_cmd_ms,
                )
                return out

            if out.first_cmd_ns:
                metrics.ttft_ms = metrics.ttft_ms or f_cmd_ms
            self._record_ewma_ttft(prov, model, float(metrics.ttft_ms or f_cmd_ms or 0.0))
            out.cost_usd = client.provider_cfg.estimate_cost_usd(
                metrics.prompt_tokens, metrics.completion_tokens, metrics.cached_tokens
            )
            self._record_step_trace(
                cmd_id=cmd_id, step_idx=task.step, phase=phase, out=out, snap=snap, task=task,
                prompt_text=user_prompt, tool_notes=tool_delta, settle_ms=settle_ms, obs_wait_ms=obs_wait_ms,
                prompt_build_ms=p_build_ms, first_cmd_ms=f_cmd_ms,
            )
            return out

        # EWMA-gated hedged tail race (only fires secondary if primary yields 0 tokens past delay threshold;
        # race resolves strictly BEFORE any action executes so side effects never duplicate).
        tried_keys: set[tuple[str, str]] = set()
        if self._hedge_enabled and len(candidates) >= 2:
            p0, m0, r0 = candidates[0]
            p1, m1, r1 = candidates[1]
            c0 = None
            c1 = None
            try:
                c0 = await self._get_client(p0, m0, r0)
            except Exception:
                c0 = None
            try:
                if (p1, m1) in self._fallback_clients:
                    c1 = self._fallback_clients[(p1, m1)]
            except Exception:
                c1 = None
            if c0 is not None and c1 is not None:
                delay_s = self._hedge_delay_s(p0, m0)
                t0_ns = time.perf_counter_ns()
                met0 = StreamMetrics()
                it0 = c0.stream_text_fast(sys_prompt, user_prompt, met0, max_tokens=max_tok).__aiter__()
                t_anext0 = asyncio.create_task(it0.__anext__())

                async def _drain_loser(task_l: asyncio.Task[Any], iter_l: Any) -> None:
                    task_l.cancel()
                    try:
                        await task_l
                    except (asyncio.CancelledError, StopAsyncIteration, Exception):
                        pass
                    if hasattr(iter_l, "aclose"):
                        try:
                            await iter_l.aclose()
                        except Exception:
                            pass

                try:
                    done, _ = await asyncio.wait({t_anext0}, timeout=delay_s)
                    if done:
                        first_d0 = t_anext0.result()
                        tried_keys.add((p0, m0))
                        out0 = await _consume_stream(
                            c0, p0, m0, 0,
                            initial_deltas=[first_d0], stream_iter=it0, metrics_override=met0, t_req_ns=t0_ns,
                        )
                        if not out0.error and out0.metrics.http_status != 429 and out0.metrics.http_status < 500:
                            return out0
                        last_out = out0
                    else:
                        # Primary stalled past EWMA hedge threshold — race pre-warmed secondary to first delta.
                        t1_ns = time.perf_counter_ns()
                        met1 = StreamMetrics()
                        it1 = c1.stream_text_fast(sys_prompt, user_prompt, met1, max_tokens=max_tok).__aiter__()
                        t_anext1 = asyncio.create_task(it1.__anext__())
                        done2, pending2 = await asyncio.wait({t_anext0, t_anext1}, return_when=asyncio.FIRST_COMPLETED)
                        for p_task in pending2:
                            await _drain_loser(p_task, it1 if p_task is t_anext1 else it0)
                        winner_task = next(iter(done2))
                        if winner_task is t_anext1:
                            tried_keys.add((p1, m1))
                            try:
                                first_d1 = winner_task.result()
                                out1 = await _consume_stream(
                                    c1, p1, m1, 1,
                                    initial_deltas=[first_d1], stream_iter=it1, metrics_override=met1, t_req_ns=t1_ns,
                                )
                                if not out1.error and out1.metrics.http_status != 429 and out1.metrics.http_status < 500:
                                    return out1
                                last_out = out1
                            except StopAsyncIteration:
                                pass
                            except Exception:
                                pass
                        else:
                            tried_keys.add((p0, m0))
                            try:
                                first_d0 = winner_task.result()
                                out0 = await _consume_stream(
                                    c0, p0, m0, 0,
                                    initial_deltas=[first_d0], stream_iter=it0, metrics_override=met0, t_req_ns=t0_ns,
                                )
                                if not out0.error and out0.metrics.http_status != 429 and out0.metrics.http_status < 500:
                                    return out0
                                last_out = out0
                            except StopAsyncIteration:
                                pass
                            except Exception:
                                pass
                except StopAsyncIteration:
                    tried_keys.add((p0, m0))
                except asyncio.CancelledError:
                    await _drain_loser(t_anext0, it0)
                    return _StepOutcome(provider=p0, model=c0.provider_cfg.resolved_model(), cancelled=True)
                except Exception as exc:
                    await _drain_loser(t_anext0, it0)
                    tried_keys.add((p0, m0))
                    last_out = _StepOutcome(provider=p0, model=c0.provider_cfg.resolved_model(), error=str(exc))

        for attempt_i, (prov, model, re_eff) in enumerate(candidates):
            if (prov, model) in tried_keys:
                continue
            try:
                client = await self._get_client(prov, model, re_eff)
            except Exception:
                continue
            out = await _consume_stream(client, prov, model, attempt_i)
            if out.cancelled:
                return out
            if out.error or out.metrics.http_status in (429,) or out.metrics.http_status >= 500:
                last_out = out
                continue
            return out

        return last_out

    async def _run_vision_step(
        self,
        instruction: str,
        snap: OSStateSnapshot | None,
        task: TaskState,
        dry_run: bool,
        cmd_id: int = 0,
        settle_ms: float = 0.0,
        obs_wait_ms: float = 0.0,
        auto_vision: bool = False,
    ) -> _StepOutcome:
        t_vis0 = time.perf_counter_ns()
        frame_snap = self.agent.state.latest_frame.get()
        if frame_snap is None:
            frame_snap, _ = await self.agent.observe_once()
        desktop_rect = frame_snap.win_rect

        som_snap = snap if (snap is not None and snap.elements) else self.os_slot.get()
        all_som_elems = list(som_snap.elements) if som_snap is not None else []
        modal_active = bool(som_snap is not None and is_modal_elements(all_som_elems))
        som_elems = [e for e in all_som_elems if not e.is_chrome] if modal_active else all_som_elems
        ctx = task.format_context()

        if som_elems and hasattr(frame_snap, "bgr_full") and frame_snap.bgr_full is not None:
            img_b64, _nbytes, som_enc_ms = render_som_jpeg(
                frame_snap.bgr_full, desktop_rect, som_elems, max_width=768, quality=76, max_marks=40
            )
            sys_prompt = SYSTEM_PROMPT_SOM_VISION
            if self.hud is not None:
                self.hud.set_badge("Visual SoM check (768px)...")
            ui_legend = (
                som_snap.format_for_prompt(installed_apps=[], max_elements=32, hide_chrome_on_modal=True)
                if som_snap is not None
                else ""
            )
            rt = self._format_recent_turns()
            v_parts = [p for p in (ui_legend, rt, ctx, f"Cmd: {instruction}\n(Match #<id> tags on screenshot with UI: labels above.)") if p]
            mode_prompt = "\n\n".join(v_parts)
        else:
            img_b64, _mime, _nbytes, som_enc_ms = self.agent._encode_snapshot(frame_snap)
            sys_prompt = self.agent.ablation.system_prompt
            if self.hud is not None:
                self.hud.set_badge(f"Visual check ({self.agent.ablation.image_width}x{self.agent.ablation.image_height})...")
            rt = self._format_recent_turns()
            v_parts = [p for p in (rt, ctx, f"Cmd: {instruction}") if p]
            mode_prompt = "\n\n".join(v_parts)

        # Explicitly skip text-only models (e.g. gpt-oss-*) for Vision escalation!
        candidates = self._candidate_specs(include_primary=True, require_vision=True)
        last_out = _StepOutcome(used_vision=True)

        for attempt_i, (prov, model, re_eff) in enumerate(candidates):
            try:
                client = await self._get_client(prov, model, re_eff)
            except Exception:
                continue
            out = _StepOutcome(used_vision=True, provider=prov, model=client.provider_cfg.resolved_model())
            self.last_attempt_provider = prov
            self.last_attempt_model = out.model
            parser = LineParser()
            guard = _RepeatGuard()
            metrics = out.metrics
            use_snap = som_snap if som_snap is not None else OSStateSnapshot(win_rect=desktop_rect)
            phase = "vision" if attempt_i == 0 else "vision_failover"
            t_req_ns = time.perf_counter_ns()
            try:
                async for delta in client.stream_chunks(
                    mode_prompt,
                    img_b64,
                    "image/jpeg",
                    metrics,
                    system_prompt=sys_prompt,
                ):
                    for act in parser.feed(delta):
                        await self._execute_one_action(
                            act,
                            use_snap,
                            desktop_rect,
                            instruction,
                            task,
                            guard,
                            out,
                            dry_run=dry_run,
                            allow_coord_click=True,
                            source_frame=frame_snap,
                        )
                        if (
                            out.saw_ignore
                            or out.saw_stop
                            or out.saw_quit
                            or out.saw_ask
                            or out.saw_next
                            or out.saw_obs
                            or out.saw_done
                            or guard.stop_stream
                        ):
                            break
                    if (
                        out.saw_ignore
                        or out.saw_stop
                        or out.saw_quit
                        or out.saw_ask
                        or out.saw_next
                        or out.saw_obs
                        or out.saw_done
                        or guard.stop_stream
                    ):
                        break
                if not (
                    out.saw_ignore
                    or out.saw_stop
                    or out.saw_quit
                    or out.saw_ask
                    or out.saw_next
                    or out.saw_obs
                    or out.saw_done
                    or guard.stop_stream
                ):
                    for act in parser.flush():
                        await self._execute_one_action(
                            act,
                            use_snap,
                            desktop_rect,
                            instruction,
                            task,
                            guard,
                            out,
                            dry_run=dry_run,
                            allow_coord_click=True,
                            source_frame=frame_snap,
                        )
                        if (
                            out.saw_ignore
                            or out.saw_stop
                            or out.saw_quit
                            or out.saw_ask
                            or out.saw_next
                            or out.saw_obs
                            or out.saw_done
                            or guard.stop_stream
                        ):
                            break
            except asyncio.CancelledError:
                out.cancelled = True
                out.vis_ms = (time.perf_counter_ns() - t_vis0) / 1_000_000.0
                self._record_step_trace(
                    cmd_id=cmd_id, step_idx=task.step, phase=phase, out=out, snap=use_snap, task=task,
                    prompt_text=mode_prompt, tool_notes="", settle_ms=settle_ms, obs_wait_ms=obs_wait_ms,
                    som_encode_ms=float(som_enc_ms or 0.0), auto_vision=auto_vision,
                )
                return out
            except Exception as exc:
                out.error = str(exc)
                self._record_step_trace(
                    cmd_id=cmd_id, step_idx=task.step, phase=phase, out=out, snap=use_snap, task=task,
                    prompt_text=mode_prompt, tool_notes="", settle_ms=settle_ms, obs_wait_ms=obs_wait_ms,
                    som_encode_ms=float(som_enc_ms or 0.0), auto_vision=auto_vision,
                )
                last_out = out
                continue

            f_cmd_ms = max(0.0, (out.first_cmd_ns - t_req_ns) / 1_000_000.0) if out.first_cmd_ns else float(metrics.ttft_ms or 0.0)
            tool_delta = "\n".join(out.tool_notes_added).strip()
            if metrics.http_status in (429,) or metrics.http_status >= 500:
                if metrics.http_status == 429:
                    self._mark_cooldown(prov, model, metrics.retry_after_s, metrics.raw_text)
                self._record_step_trace(
                    cmd_id=cmd_id, step_idx=task.step, phase=phase, out=out, snap=use_snap, task=task,
                    prompt_text=mode_prompt, tool_notes="", settle_ms=settle_ms, obs_wait_ms=obs_wait_ms,
                    som_encode_ms=float(som_enc_ms or 0.0), first_cmd_ms=f_cmd_ms, auto_vision=auto_vision,
                )
                last_out = out
                continue

            out.vis_ms = (time.perf_counter_ns() - t_vis0) / 1_000_000.0
            out.cost_usd = client.provider_cfg.estimate_cost_usd(
                metrics.prompt_tokens, metrics.completion_tokens, metrics.cached_tokens
            )
            self._record_step_trace(
                cmd_id=cmd_id, step_idx=task.step, phase=phase, out=out, snap=use_snap, task=task,
                prompt_text=mode_prompt, tool_notes=tool_delta, settle_ms=settle_ms, obs_wait_ms=obs_wait_ms,
                som_encode_ms=float(som_enc_ms or 0.0), first_cmd_ms=f_cmd_ms, auto_vision=auto_vision,
            )
            return out

        last_out.vis_ms = (time.perf_counter_ns() - t_vis0) / 1_000_000.0
        return last_out

    def _result_from_step(
        self,
        step_out: _StepOutcome,
        snap: OSStateSnapshot | None,
        task: TaskState,
        t0_ns: int,
        t_cmd_start_ns: int,
        obs_wait_ms: float,
        prompt_build_ms: float,
        tot_tokens: tuple[int, int, int, float],
        tot_actions: int,
        tot_exec_ms: float,
        tot_vis_ms: float,
        first_action_done_ns: int,
        first_cmd_ms: float,
        first_ttft_ms: float,
        first_summary: str,
        first_clicked: str,
        spec_transcript: str = "",
        mode_override: str = "",
    ) -> PlanResult:
        el_count, content_count = _snap_counts(snap)
        win_title = _snap_title(snap)
        p_tok, c_tok, cached_tok, cost = tot_tokens
        now_ns = time.perf_counter_ns()
        m = step_out.metrics
        raw_out = m.raw_text.strip()
        if step_out.spoken_parts:
            spoken = " ".join(s.strip() for s in step_out.spoken_parts if s.strip()).strip()
        elif tot_actions == 0:
            spoken = " ".join(s.strip() for s in task.spoken_parts if s.strip()).strip()
        else:
            spoken = ""
        spoken = redact_secrets_for_speech(spoken)
        prov = step_out.provider or self.agent.provider_cfg.provider
        model = step_out.model or self.agent.provider_cfg.resolved_model()

        if step_out.cancelled:
            self.save_interrupted_task()
            return PlanResult(
                mode="cancelled",
                outcome="epoch_cancelled",
                provider=prov,
                model=model,
                total_ms=(now_ns - t0_ns) / 1_000_000.0,
                ui_element_count=el_count,
                ui_content_count=content_count,
                win_title=win_title,
                steps_executed=max(1, task.step),
                goal=task.goal,
            )

        if step_out.saw_quit:
            self.clear_task_state()
            return PlanResult(
                mode="quit",
                actions_executed=tot_actions,
                obs_wait_ms=obs_wait_ms,
                prompt_build_ms=prompt_build_ms,
                ttft_ms=first_ttft_ms or m.ttft_ms,
                first_cmd_ms=first_cmd_ms or m.ttft_ms,
                llm_total_ms=m.total_ms,
                llm_after_stt_ms=first_cmd_ms or m.ttft_ms,
                exec_ms=tot_exec_ms,
                vision_fallback_ms=tot_vis_ms,
                total_ms=(now_ns - t0_ns) / 1_000_000.0,
                first_action_done_ns=first_action_done_ns or now_ns,
                prompt_tokens=p_tok,
                completion_tokens=c_tok,
                cached_tokens=cached_tok,
                cost_usd=cost,
                raw_output=raw_out,
                summary="Goodbye",
                speculative_transcript=spec_transcript,
                provider=prov,
                model=model,
                outcome="quit",
                ui_element_count=el_count,
                ui_content_count=content_count,
                clicked_label=first_clicked,
                win_title=win_title,
                steps_executed=max(1, task.step),
                goal=task.goal,
                spoken_text=spoken or "Goodbye",
            )

        if step_out.saw_stop:
            self.clear_task_state()
            return PlanResult(
                mode="stop",
                actions_executed=tot_actions,
                obs_wait_ms=obs_wait_ms,
                prompt_build_ms=prompt_build_ms,
                ttft_ms=first_ttft_ms or m.ttft_ms,
                first_cmd_ms=first_cmd_ms or m.ttft_ms,
                llm_total_ms=m.total_ms,
                llm_after_stt_ms=first_cmd_ms or m.ttft_ms,
                exec_ms=tot_exec_ms,
                vision_fallback_ms=tot_vis_ms,
                total_ms=(now_ns - t0_ns) / 1_000_000.0,
                first_action_done_ns=first_action_done_ns or now_ns,
                prompt_tokens=p_tok,
                completion_tokens=c_tok,
                cached_tokens=cached_tok,
                cost_usd=cost,
                raw_output=raw_out,
                summary="Stopped",
                speculative_transcript=spec_transcript,
                provider=prov,
                model=model,
                outcome="stopped",
                ui_element_count=el_count,
                ui_content_count=content_count,
                clicked_label=first_clicked,
                win_title=win_title,
                steps_executed=max(1, task.step),
                goal=task.goal,
                spoken_text=spoken or "Stopped",
            )

        if not step_out.saw_ask and spoken.rstrip().endswith("?"):
            # If the model used SAY ...? instead of ASK, preserve the active task and await the user's answer.
            step_out.saw_ask = True
            step_out.ask_question = spoken

        if step_out.saw_ask:
            task.pending_question = step_out.ask_question
            task.updated_at = time.monotonic()
            self._last_task = task.copy()
            self._active_task = None
            return PlanResult(
                mode="ask",
                actions_executed=tot_actions,
                obs_wait_ms=obs_wait_ms,
                prompt_build_ms=prompt_build_ms,
                ttft_ms=first_ttft_ms or m.ttft_ms,
                first_cmd_ms=first_cmd_ms or m.ttft_ms,
                llm_total_ms=m.total_ms,
                llm_after_stt_ms=first_cmd_ms or m.ttft_ms,
                exec_ms=tot_exec_ms,
                vision_fallback_ms=tot_vis_ms,
                total_ms=(now_ns - t0_ns) / 1_000_000.0,
                first_action_done_ns=first_action_done_ns or now_ns,
                prompt_tokens=p_tok,
                completion_tokens=c_tok,
                cached_tokens=cached_tok,
                cost_usd=cost,
                raw_output=raw_out,
                summary=f"Ask: {step_out.ask_question[:42]}",
                speculative_transcript=spec_transcript,
                provider=prov,
                model=model,
                outcome="awaiting_user",
                ui_element_count=el_count,
                ui_content_count=content_count,
                clicked_label=first_clicked,
                win_title=win_title,
                steps_executed=max(1, task.step),
                goal=task.goal,
                spoken_text=step_out.ask_question,
                ask_question=step_out.ask_question,
            )

        if tot_actions == 0 and spoken:
            self._record_turn_memory(task.goal, f"SAY: {spoken[:44]}", win_title)
            self._active_task = None
            return PlanResult(
                mode=mode_override or ("vision" if tot_vis_ms > 0 else "semantic"),
                actions_executed=0,
                obs_wait_ms=obs_wait_ms,
                prompt_build_ms=prompt_build_ms,
                ttft_ms=first_ttft_ms or m.ttft_ms,
                first_cmd_ms=first_cmd_ms or m.ttft_ms,
                llm_total_ms=m.total_ms,
                llm_after_stt_ms=first_cmd_ms or m.ttft_ms,
                exec_ms=tot_exec_ms,
                vision_fallback_ms=tot_vis_ms,
                total_ms=(now_ns - t0_ns) / 1_000_000.0,
                first_action_done_ns=now_ns,
                prompt_tokens=p_tok,
                completion_tokens=c_tok,
                cached_tokens=cached_tok,
                cost_usd=cost,
                raw_output=raw_out,
                summary=spoken[:48],
                speculative_transcript=spec_transcript,
                provider=prov,
                model=model,
                outcome="ok",
                ui_element_count=el_count,
                ui_content_count=content_count,
                win_title=win_title,
                steps_executed=max(1, task.step),
                goal=task.goal,
                spoken_text=spoken,
            )

        if tot_actions == 0 and m.http_status != 200:
            self._active_task = None
            return PlanResult(
                mode="error",
                outcome=f"http_{m.http_status}",
                error=step_out.error or raw_out[:200],
                raw_output=raw_out,
                vision_fallback_ms=tot_vis_ms,
                provider=prov,
                model=model,
                total_ms=(now_ns - t0_ns) / 1_000_000.0,
                ui_element_count=el_count,
                ui_content_count=content_count,
                win_title=win_title,
                steps_executed=max(1, task.step),
                goal=task.goal,
            )

        if tot_actions == 0 and step_out.error:
            self._active_task = None
            return PlanResult(
                mode="error",
                outcome="error",
                error=step_out.error,
                provider=prov,
                model=model,
                total_ms=(now_ns - t0_ns) / 1_000_000.0,
                ui_element_count=el_count,
                ui_content_count=content_count,
                win_title=win_title,
                steps_executed=max(1, task.step),
                goal=task.goal,
            )

        if tot_actions == 0 and (step_out.saw_ignore or step_out.saw_done or _is_sole_done_or_ignore(raw_out)):
            self._active_task = None
            return self._make_ignored_result(
                m,
                t0_ns,
                obs_wait_ms,
                prompt_build_ms,
                prov,
                model,
                cost,
                snap,
                spec_transcript=spec_transcript,
                goal=task.goal,
            )

        self._active_task = None
        done_ns = first_action_done_ns or now_ns
        mode = mode_override or ("vision" if tot_vis_ms > 0 else "semantic")
        outcome = "ok" if tot_actions > 0 else "parse_error"
        final_sum = first_summary or (spoken[:48] if spoken else ("Done" if outcome == "ok" else outcome))
        if outcome == "ok":
            turn_sum = " -> ".join(task.milestones[-4:]) if task.milestones else final_sum
            self._record_turn_memory(task.goal, turn_sum, win_title)
        return PlanResult(
            mode=mode,
            actions_executed=tot_actions,
            obs_wait_ms=obs_wait_ms,
            prompt_build_ms=prompt_build_ms,
            ttft_ms=first_ttft_ms or m.ttft_ms,
            first_cmd_ms=first_cmd_ms or max(0.0, (step_out.first_cmd_ns - t_cmd_start_ns) / 1_000_000.0) if step_out.first_cmd_ns else m.ttft_ms,
            llm_total_ms=m.total_ms,
            llm_after_stt_ms=first_cmd_ms or m.ttft_ms,
            exec_ms=tot_exec_ms,
            vision_fallback_ms=tot_vis_ms,
            total_ms=(done_ns - t0_ns) / 1_000_000.0,
            first_action_done_ns=done_ns,
            provider_queue_ms=m.provider_queue_ms,
            provider_prompt_ms=m.provider_prompt_ms,
            provider_completion_ms=m.provider_completion_ms,
            prompt_tokens=p_tok,
            completion_tokens=c_tok,
            cached_tokens=cached_tok,
            cost_usd=cost,
            raw_output=raw_out,
            summary=final_sum,
            speculative_transcript=spec_transcript,
            provider=prov,
            model=model,
            outcome=outcome,
            error=step_out.last_err,
            ui_element_count=el_count,
            ui_content_count=content_count,
            clicked_label=first_clicked,
            win_title=win_title,
            steps_executed=max(1, task.step),
            goal=task.goal,
            spoken_text=spoken,
        )

    # ---------- Speculative Planning ----------
    def start_speculative(self, draft_instruction: str) -> SpeculativePlan:
        """Start buffering a streaming Channel A plan from a draft transcript (ZERO OS side effects!)."""
        t_start_ns = time.perf_counter_ns()
        snap = self.os_slot.get()
        frame_snap = self.agent.state.latest_frame.get()
        desktop_rect = frame_snap.win_rect if frame_snap is not None else (snap.win_rect if snap is not None else (0, 0, 1920, 1080))
        if snap is None:
            snap = OSStateSnapshot(ts_mono_ns=time.perf_counter_ns(), win_rect=desktop_rect)

        candidates = self._candidate_specs(include_primary=True, require_vision=False)
        spec_prov = self.agent.provider_cfg.provider
        spec_model = self.agent.provider_cfg.resolved_model()
        spec_re = default_reasoning_effort(spec_model, self.agent.provider_cfg.reasoning_effort)
        if candidates:
            spec_prov, spec_model, spec_re = candidates[0]

        spec = SpeculativePlan(
            draft_instruction=draft_instruction,
            snap=snap,
            desktop_rect=desktop_rect,
            t_start_ns=t_start_ns,
            provider=spec_prov,
            model=spec_model,
        )

        async def _stream_into_buffer() -> None:
            parser = LineParser()
            try:
                if self.os_slot.get() is None or self.os_slot.get().age_ms() > 2500.0:  # type: ignore[union-attr]
                    t_o0 = time.perf_counter_ns()
                    fresh = await self.os_slot.refresh(self.skip_pids)
                    spec.obs_wait_ms = (time.perf_counter_ns() - t_o0) / 1_000_000.0
                    spec.snap = fresh
                    if frame_snap is None:
                        spec.desktop_rect = fresh.win_rect

                t_p0 = time.perf_counter_ns()
                user_prompt = self._build_prompt(spec.snap, draft_instruction)
                spec.prompt_text = user_prompt
                spec.prompt_build_ms = (time.perf_counter_ns() - t_p0) / 1_000_000.0

                spec_client = await self._get_client(spec.provider, spec.model, spec_re)
                async for delta in spec_client.stream_text_fast(
                    self._semantic_system_prompt(),
                    user_prompt,
                    spec.metrics,
                    max_tokens=max(96, int(self.agent.ablation.max_tokens)),
                ):
                    for act in parser.feed(delta):
                        if act.kind == "done":
                            spec.saw_done = True
                            continue
                        if act.kind == "next":
                            spec.saw_next = True
                            continue
                        if act.kind == "ignore":
                            if not spec.actions:
                                spec.ignored = True
                                spec.action_available.set()
                                return
                            continue
                        if act.kind == "look":
                            if not spec.actions:
                                spec.need_vision = True
                            spec.action_available.set()
                            return
                        if spec.first_cmd_ns == 0:
                            spec.first_cmd_ns = time.perf_counter_ns()
                        spec.actions.append(act)
                        spec.action_available.set()

                for act in parser.flush():
                    if act.kind == "done":
                        spec.saw_done = True
                        continue
                    if act.kind == "next":
                        spec.saw_next = True
                        continue
                    if act.kind == "ignore":
                        if not spec.actions:
                            spec.ignored = True
                            spec.action_available.set()
                            return
                        continue
                    if act.kind == "look":
                        if not spec.actions:
                            spec.need_vision = True
                        spec.action_available.set()
                        return
                    if spec.first_cmd_ns == 0:
                        spec.first_cmd_ns = time.perf_counter_ns()
                    spec.actions.append(act)
                    spec.action_available.set()
            except asyncio.CancelledError:
                spec.cancelled = True
                raise
            except Exception as exc:
                spec.error = str(exc)
            finally:
                spec.done_event.set()
                spec.action_available.set()

        spec.task = asyncio.create_task(_stream_into_buffer())
        return spec

    def cancel_speculative(self, spec: SpeculativePlan | None) -> None:
        if spec is None:
            return
        spec.cancelled = True
        if spec.task is not None and not spec.task.done():
            spec.task.cancel()

    # ---------- Main Entry Points ----------
    async def commit_or_replan(
        self,
        spec: SpeculativePlan | None,
        final_instruction: str,
        idx: int,
        stt_ms: float = 0.0,
        t_speech_end_ns: int | None = None,
        t_vad_end_ns: int | None = None,
        dry_run: bool = False,
        gate_hint: str = "",
    ) -> PlanResult:
        self._pending_gate_hint = gate_hint or ""
        t_commit_ns = time.perf_counter_ns()
        try:
            return await self._commit_or_replan_inner(
                spec,
                final_instruction,
                idx,
                stt_ms=stt_ms,
                t_speech_end_ns=t_speech_end_ns,
                t_vad_end_ns=t_vad_end_ns,
                dry_run=dry_run,
                t_commit_ns=t_commit_ns,
            )
        finally:
            self._pending_gate_hint = ""

    async def _commit_or_replan_inner(
        self,
        spec: SpeculativePlan | None,
        final_instruction: str,
        idx: int,
        stt_ms: float = 0.0,
        t_speech_end_ns: int | None = None,
        t_vad_end_ns: int | None = None,
        dry_run: bool = False,
        t_commit_ns: int = 0,
    ) -> PlanResult:
        t_commit_ns = t_commit_ns or time.perf_counter_ns()
        t0_ns = t_speech_end_ns if t_speech_end_ns is not None else (t_vad_end_ns if t_vad_end_ns is not None else t_commit_ns)

        can_use_spec = (
            spec is not None
            and not spec.cancelled
            and not self.has_active_context()
            and speculative_transcript_matches(spec.draft_instruction, final_instruction)
        )
        if can_use_spec and spec is not None:
            task = self._init_task_for_command(final_instruction)
            task.step = 1
            guard = _RepeatGuard()
            step_out = _StepOutcome(
                provider=spec.provider or self.agent.provider_cfg.provider,
                model=spec.model or self.agent.provider_cfg.resolved_model(),
                metrics=spec.metrics,
            )
            cursor = 0
            try:
                while True:
                    while cursor < len(spec.actions):
                        _ok, esc = await self._execute_one_action(
                            spec.actions[cursor],
                            spec.snap,
                            spec.desktop_rect,
                            final_instruction,
                            task,
                            guard,
                            step_out,
                            dry_run=dry_run,
                        )
                        cursor += 1
                        if esc or step_out.saw_stop or step_out.saw_quit or step_out.saw_ask or guard.stop_stream:
                            break
                    if guard.stop_stream:
                        self.cancel_speculative(spec)
                        break
                    if step_out.need_vision or (spec.need_vision and step_out.actions_executed == 0):
                        step_out.need_vision = True
                        break
                    if step_out.saw_stop or step_out.saw_quit or step_out.saw_ask:
                        break
                    if spec.ignored and step_out.actions_executed == 0:
                        step_out.saw_ignore = True
                        break
                    if spec.done_event.is_set() and cursor >= len(spec.actions):
                        break
                    spec.action_available.clear()
                    if spec.done_event.is_set() or cursor < len(spec.actions):
                        continue
                    await spec.action_available.wait()
            except asyncio.CancelledError:
                self.cancel_speculative(spec)
                self.save_interrupted_task()
                return PlanResult(
                    mode="cancelled",
                    outcome="epoch_cancelled",
                    total_ms=(time.perf_counter_ns() - t0_ns) / 1_000_000.0,
                    ui_element_count=_snap_counts(spec.snap)[0],
                    ui_content_count=_snap_counts(spec.snap)[1],
                    win_title=_snap_title(spec.snap),
                    steps_executed=1,
                    goal=task.goal,
                )

            step_out.saw_done = step_out.saw_done or spec.saw_done
            step_out.saw_next = step_out.saw_next or spec.saw_next
            step_out.cost_usd = self.agent.provider_cfg.estimate_cost_usd(
                spec.metrics.prompt_tokens, spec.metrics.completion_tokens, spec.metrics.cached_tokens
            )
            if step_out.need_vision or step_out.saw_next or step_out.saw_obs:
                # Continue smoothly in multi-step loop from step 2 (or Vision for step 1).
                return await self._continue_task_loop(
                    final_instruction=final_instruction,
                    task=task,
                    snap=spec.snap,
                    t0_ns=t0_ns,
                    t_cmd_start_ns=t_commit_ns,
                    obs_wait_ms=spec.obs_wait_ms,
                    prompt_build_ms=spec.prompt_build_ms,
                    first_step=step_out,
                    dry_run=dry_run,
                    spec_transcript=spec.draft_instruction,
                    spec_hit=True,
                )

            if spec.error and step_out.actions_executed == 0 and not step_out.spoken_parts:
                self._active_task = None
                return PlanResult(
                    mode="error",
                    outcome="error",
                    error=spec.error,
                    speculative_transcript=spec.draft_instruction,
                    provider=step_out.provider,
                    model=step_out.model,
                    total_ms=(time.perf_counter_ns() - t0_ns) / 1_000_000.0,
                    ui_element_count=_snap_counts(spec.snap)[0],
                    ui_content_count=_snap_counts(spec.snap)[1],
                    win_title=_snap_title(spec.snap),
                    steps_executed=1,
                    goal=task.goal,
                )

            if step_out.actions_executed == 0 and not step_out.spoken_parts and (
                spec.metrics.http_status in (429,) or spec.metrics.http_status >= 500
            ):
                if spec.metrics.http_status == 429:
                    self._mark_cooldown(
                        step_out.provider,
                        step_out.model,
                        spec.metrics.retry_after_s,
                        spec.metrics.raw_text,
                    )
                self._record_step_trace(
                    cmd_id=idx,
                    step_idx=1,
                    phase="semantic_spec",
                    out=step_out,
                    snap=spec.snap,
                    task=task,
                    prompt_text=spec.prompt_text,
                    tool_notes="",
                    obs_wait_ms=spec.obs_wait_ms,
                    prompt_build_ms=spec.prompt_build_ms,
                )
                res = await self.execute_command(
                    final_instruction,
                    idx,
                    stt_ms=stt_ms,
                    t_speech_end=t0_ns / 1_000_000_000.0,
                    dry_run=dry_run,
                )
                res.speculative_transcript = spec.draft_instruction
                return res

            first_cmd_ms = max(0.0, (spec.first_cmd_ns - spec.t_start_ns) / 1_000_000.0) if spec.first_cmd_ns else spec.metrics.ttft_ms
            self._record_step_trace(
                cmd_id=idx,
                step_idx=1,
                phase="semantic_spec",
                out=step_out,
                snap=spec.snap,
                task=task,
                prompt_text=spec.prompt_text,
                tool_notes="\n".join(step_out.tool_notes_added).strip(),
                obs_wait_ms=spec.obs_wait_ms,
                prompt_build_ms=spec.prompt_build_ms,
                first_cmd_ms=first_cmd_ms,
            )
            res = self._result_from_step(
                step_out=step_out,
                snap=spec.snap,
                task=task,
                t0_ns=t0_ns,
                t_cmd_start_ns=t_commit_ns,
                obs_wait_ms=spec.obs_wait_ms,
                prompt_build_ms=spec.prompt_build_ms,
                tot_tokens=(spec.metrics.prompt_tokens, spec.metrics.completion_tokens, spec.metrics.cached_tokens, step_out.cost_usd),
                tot_actions=step_out.actions_executed,
                tot_exec_ms=step_out.exec_ms,
                tot_vis_ms=step_out.vis_ms,
                first_action_done_ns=step_out.first_action_done_ns,
                first_cmd_ms=first_cmd_ms,
                first_ttft_ms=spec.metrics.ttft_ms,
                first_summary=step_out.first_summary,
                first_clicked=step_out.clicked_label,
                spec_transcript=spec.draft_instruction,
                mode_override="semantic_spec_hit" if step_out.actions_executed > 0 else "",
            )
            if res.mode == "semantic_spec_hit" and spec.first_cmd_ns:
                res.llm_after_stt_ms = max(0.0, (spec.first_cmd_ns - t_commit_ns) / 1_000_000.0)
                res.speculative_saved_ms = max(0.0, first_cmd_ms - res.llm_after_stt_ms)
            return res

        had_spec = spec is not None
        spec_draft = spec.draft_instruction if spec is not None else ""
        if had_spec:
            self.cancel_speculative(spec)

        res = await self.execute_command(
            final_instruction,
            idx,
            stt_ms=stt_ms,
            t_speech_end=t0_ns / 1_000_000_000.0,
            dry_run=dry_run,
        )
        if had_spec and res.mode == "semantic":
            res.mode = "semantic_spec_miss"
            res.speculative_transcript = spec_draft
        return res

    async def _continue_task_loop(
        self,
        final_instruction: str,
        task: TaskState,
        snap: OSStateSnapshot,
        t0_ns: int,
        t_cmd_start_ns: int,
        obs_wait_ms: float,
        prompt_build_ms: float,
        first_step: _StepOutcome,
        dry_run: bool,
        spec_transcript: str = "",
        spec_hit: bool = False,
        cmd_id: int = 0,
    ) -> PlanResult:
        """Drive step 2..max_steps (and step 1 Vision escalation) until DONE/STOP/QUIT/ASK/stuck/cap."""
        p_tok = first_step.metrics.prompt_tokens
        c_tok = first_step.metrics.completion_tokens
        cached_tok = first_step.metrics.cached_tokens
        cost = first_step.cost_usd
        tot_actions = first_step.actions_executed
        tot_exec_ms = first_step.exec_ms
        tot_vis_ms = first_step.vis_ms
        tot_settle_ms = 0.0
        first_done_ns = first_step.first_action_done_ns
        first_cmd_ms = max(0.0, (first_step.first_cmd_ns - t_cmd_start_ns) / 1_000_000.0) if first_step.first_cmd_ns else first_step.metrics.ttft_ms
        first_ttft_ms = first_step.metrics.ttft_ms
        first_summary = first_step.first_summary
        first_clicked = first_step.clicked_label
        last_step = first_step
        cur_snap = snap

        # Handle step-1 immediate Vision escalation
        if first_step.need_vision and first_step.actions_executed == 0:
            self._emit_step(task.step, task.max_steps, "Visual SoM check")
            vis_out = await self._run_vision_step(
                final_instruction, cur_snap, task, dry_run=dry_run, cmd_id=cmd_id, auto_vision=False,
            )
            p_tok += vis_out.metrics.prompt_tokens
            c_tok += vis_out.metrics.completion_tokens
            cached_tok += vis_out.metrics.cached_tokens
            cost += vis_out.cost_usd
            tot_actions += vis_out.actions_executed
            tot_exec_ms += vis_out.exec_ms
            tot_vis_ms += vis_out.vis_ms
            if first_done_ns == 0 and vis_out.first_action_done_ns:
                first_done_ns = vis_out.first_action_done_ns
            if not first_summary and vis_out.first_summary:
                first_summary = vis_out.first_summary
            if not first_clicked and vis_out.clicked_label:
                first_clicked = vis_out.clicked_label
            last_step = vis_out
            if (
                vis_out.cancelled
                or vis_out.saw_stop
                or vis_out.saw_quit
                or vis_out.saw_ask
                or (not vis_out.saw_next and not vis_out.saw_obs)
            ):
                if vis_out.needs_verify:
                    first_summary = await self._maybe_verify_state(True, final_instruction, first_summary or "Done")
                res = self._result_from_step(
                    last_step, cur_snap, task, t0_ns, t_cmd_start_ns, obs_wait_ms, prompt_build_ms,
                    (p_tok, c_tok, cached_tok, cost), tot_actions, tot_exec_ms, tot_vis_ms,
                    first_done_ns, first_cmd_ms, first_ttft_ms, first_summary, first_clicked,
                    spec_transcript=spec_transcript,
                )
                res.settle_total_ms = tot_settle_ms
                return res

        # Multi-step observe -> plan -> act loop
        if task.initial_hwnd == 0:
            task.initial_hwnd = int(getattr(snap, "hwnd", 0) or 0)
        task.prev_hwnd = int(getattr(cur_snap, "hwnd", 0) or 0)
        task.prev_win_title = _snap_title(cur_snap)
        task.last_signature = _snap_signature(cur_snap)
        empty_done_retries = 0
        while task.step < task.max_steps:
            # Wait adaptively for UI transition / page load before re-scanning
            step_settle_ms = 0.0
            step_obs_ms = 0.0
            # Detect both direct `L https://...` and browser address-bar `T <domain/url>` + `K enter`
            typed_url = any(
                a.startswith("T ") and "." in a[2:] and " " not in a[2:].strip()
                for a in last_step.step_actions
            ) and any(a.lower() == "k enter" for a in last_step.step_actions)
            launched_now = any(a.startswith("L http") for a in last_step.step_actions) or typed_url
            launched_app_now = any(
                a.startswith("L ") and not a.startswith("L http") for a in last_step.step_actions
            )
            empty_next = bool(
                last_step.saw_next
                and last_step.actions_executed == 0
                and not last_step.saw_obs
                and not last_step.spoken_parts
                and not last_step.duplicate_blocked
            )
            if empty_next:
                task.empty_next_count += 1
                task.stuck_count += 1
                if task.empty_next_count >= 2:
                    break
                task.add_note(
                    "SYSTEM",
                    "Empty NEXT did nothing. Emit a real action, SAY an answer, ASK the user, or DONE.",
                )
            else:
                task.empty_next_count = 0

            prev_hwnd = task.prev_hwnd
            prev_t = task.prev_win_title
            if last_step.settle_s > 0 or last_step.needs_verify or (last_step.saw_next and not last_step.saw_obs):
                fresh, step_settle_ms, step_obs_ms = await self._smart_settle(
                    max(0.18, last_step.settle_s),
                    prev_t,
                    launched_url=launched_now,
                    prev_hwnd=prev_hwnd,
                    launched_app=launched_app_now,
                )
                tot_settle_ms += step_settle_ms
                if fresh is not None:
                    cur_snap = fresh
                new_hwnd = int(getattr(cur_snap, "hwnd", 0) or 0)
                new_t = _snap_title(cur_snap)
                win_changed = bool(
                    (prev_hwnd and new_hwnd and new_hwnd != prev_hwnd)
                    or (new_t != prev_t)
                )
                # Window-close boundary guard: if a close action closed the window and exposed an unrelated app, STOP cleanly!
                if last_step.closed_window_action and win_changed:
                    break
                # Record post-paste/type confirmation delta (title update OR focused ValuePattern/TextPattern char-count delta)
                # to prevent double-pasting or silently missed focus.
                did_paste_or_type = any(
                    a.lower().startswith(("k ctrl+v", "t ")) for a in (last_step.step_actions or [])
                )
                did_ctrl_v = any(a.lower().startswith("k ctrl+v") for a in (last_step.step_actions or []))
                if did_paste_or_type and new_t and new_t != prev_t and prev_hwnd == new_hwnd:
                    task.add_note(
                        "SYSTEM",
                        f"Paste/type succeeded (window title updated to '{new_t[:48]}'). Do NOT paste again; emit DONE if the goal is complete.",
                    )
                elif (
                    did_paste_or_type
                    and not self._is_dry_run(dry_run)
                    and prev_hwnd == new_hwnd
                    and last_step.pre_focus_text_len >= 0
                ):
                    try:
                        import src.os_state as _os_state

                        rfl_fn = getattr(_os_state, "read_focused_text_length", None)
                        if rfl_fn is not None:
                            post_len, _post_ct = await asyncio.to_thread(rfl_fn, self.skip_pids)
                            if post_len > last_step.pre_focus_text_len:
                                delta_c = post_len - last_step.pre_focus_text_len
                                task.add_note(
                                    "SYSTEM",
                                    f"Paste/type succeeded (focused field grew {last_step.pre_focus_text_len} -> {post_len} chars, +{delta_c}). Do NOT paste again; emit DONE if the goal is complete.",
                                )
                            elif did_ctrl_v and post_len == last_step.pre_focus_text_len:
                                task.add_note(
                                    "SYSTEM",
                                    f"Paste did NOT change focused field length ({post_len} chars). Verify focus is inside an editable field before retrying.",
                                )
                    except Exception:
                        pass
                # Unexpected foreground switch guard: invalidate prior approval & warn model not to reuse old #<id>s.
                intentional_switch = any(
                    a.startswith(("L ", "FOCUS ", "WIN", "WINOP ")) or "tab" in a.lower()
                    for a in last_step.step_actions
                )
                if win_changed and not intentional_switch and not last_step.closed_window_action and not did_paste_or_type:
                    task.destructive_approved = False
                    task.add_note(
                        "SYSTEM",
                        f"Active window changed from '{prev_t or 'dialog'}' to '{new_t or 'window'}'. Do NOT reuse prior #<id> numbers.",
                    )
                task.prev_hwnd = new_hwnd
                task.prev_win_title = new_t
                new_sig = _snap_signature(cur_snap)
                if last_step.duplicate_blocked or empty_next:
                    pass
                elif not last_step.saw_obs and new_sig == task.last_signature:
                    task.stuck_count += 1
                else:
                    task.stuck_count = 0
                # Keep Vision sticky on the same window when UIA did not change after a vision step
                # (e.g. canvas/WebGL/custom-drawn surfaces), avoiding a redundant semantic->LOOK bounce.
                task.vision_next = bool(
                    last_step.used_vision
                    and last_step.saw_next
                    and not win_changed
                    and new_sig == task.last_signature
                )
                task.last_signature = new_sig
            elif not last_step.duplicate_blocked and not empty_next:
                task.stuck_count = 0
                task.vision_next = False

            # Auto-escalate to Vision on stuck==2, genuinely opaque non-document empty UIA (doc=no, content==0), or sticky visual surface.
            # Empty document canvases (doc=yes, content=0 like Untitled - Notepad) are ready for T/ctrl+v/READ without a 5s vision step.
            _el_n, content_n = _snap_counts(cur_snap)
            modal_now = bool(cur_snap is not None and is_modal_elements(cur_snap.elements))
            has_doc = bool(getattr(cur_snap, "has_document", False))
            did_text_workflow_step = any(
                a.startswith(("CLIP", "FOCUS", "WIN", "WINOP", "READ", "K ctrl+v", "K ctrl+c", "K ctrl+w", "K alt+f4"))
                for a in (last_step.step_actions or [])
            )
            auto_vis = bool(
                task.stuck_count == 2
                or (content_n == 0 and not has_doc and not last_step.saw_obs and not modal_now and not did_text_workflow_step)
            )
            use_vision = last_step.need_vision or task.vision_next or auto_vis
            if task.stuck_count >= 3:
                task.pending_question = f"I seem stuck on '{task.goal[:40]}'. How should I proceed?"
                task.updated_at = time.monotonic()
                self._last_task = task.copy()
                self._active_task = None
                return PlanResult(
                    mode="ask",
                    actions_executed=tot_actions,
                    obs_wait_ms=obs_wait_ms,
                    prompt_build_ms=prompt_build_ms,
                    ttft_ms=first_ttft_ms,
                    first_cmd_ms=first_cmd_ms,
                    exec_ms=tot_exec_ms,
                    vision_fallback_ms=tot_vis_ms,
                    total_ms=(time.perf_counter_ns() - t0_ns) / 1_000_000.0,
                    first_action_done_ns=first_done_ns or time.perf_counter_ns(),
                    prompt_tokens=p_tok,
                    completion_tokens=c_tok,
                    cached_tokens=cached_tok,
                    cost_usd=cost,
                    summary=f"Ask: {task.pending_question[:42]}",
                    provider=last_step.provider or self.agent.provider_cfg.provider,
                    model=last_step.model or self.agent.provider_cfg.resolved_model(),
                    outcome="awaiting_user",
                    ui_element_count=_snap_counts(cur_snap)[0],
                    ui_content_count=content_n,
                    clicked_label=first_clicked,
                    win_title=_snap_title(cur_snap),
                    steps_executed=task.step,
                    goal=task.goal,
                    spoken_text=task.pending_question,
                    ask_question=task.pending_question,
                    settle_total_ms=tot_settle_ms,
                )

            task.step += 1
            step_lbl = "Visual SoM check" if use_vision else (last_step.first_summary or "Planning next step")
            self._emit_step(task.step, task.max_steps, step_lbl)
            frame_snap = self.agent.state.latest_frame.get()
            desktop_rect = frame_snap.win_rect if frame_snap is not None else cur_snap.win_rect

            if use_vision:
                step_out = await self._run_vision_step(
                    final_instruction, cur_snap, task, dry_run=dry_run,
                    cmd_id=cmd_id, settle_ms=step_settle_ms, obs_wait_ms=step_obs_ms, auto_vision=auto_vis,
                )
            else:
                step_out = await self._run_semantic_step(
                    final_instruction, cur_snap, desktop_rect, task, dry_run=dry_run,
                    cmd_id=cmd_id, settle_ms=step_settle_ms, obs_wait_ms=step_obs_ms,
                )

            p_tok += step_out.metrics.prompt_tokens
            c_tok += step_out.metrics.completion_tokens
            cached_tok += step_out.metrics.cached_tokens
            cost += step_out.cost_usd
            tot_actions += step_out.actions_executed
            tot_exec_ms += step_out.exec_ms
            tot_vis_ms += step_out.vis_ms
            if first_done_ns == 0 and step_out.first_action_done_ns:
                first_done_ns = step_out.first_action_done_ns
            if step_out.first_summary:
                first_summary = step_out.first_summary
            if not first_clicked and step_out.clicked_label:
                first_clicked = step_out.clicked_label
            last_step = step_out

            if step_out.cancelled or step_out.saw_stop or step_out.saw_quit or step_out.saw_ask:
                break
            if (
                not step_out.saw_ignore
                and not step_out.need_vision
                and not step_out.saw_obs
                and not step_out.saw_next
                and step_out.actions_executed == 0
                and not step_out.spoken_parts
                and (step_out.saw_done or not (step_out.metrics.raw_text or "").strip())
                and empty_done_retries < 2
            ):
                empty_done_retries += 1
                task.stuck_count += 1
                task.add_note(
                    "SYSTEM",
                    "Bare DONE or empty response did nothing. Emit the required action "
                    "(e.g. READ, S 480, FOCUS <app>, T/CLIP, SAY, or ASK) — use IGNORE only for ambient chatter.",
                )
                task.add_history("RETRY_EMPTY_DONE")
                if empty_done_retries >= 2:
                    task.vision_next = True
                continue
            if step_out.saw_done and not step_out.saw_next:
                break
            if step_out.saw_ignore and step_out.actions_executed == 0 and not step_out.spoken_parts:
                break
            if step_out.need_vision and step_out.actions_executed == 0:
                continue
            if not (step_out.saw_next or step_out.saw_obs):
                break

        if last_step.needs_verify and not (last_step.cancelled or last_step.saw_stop or last_step.saw_quit):
            first_summary = await self._maybe_verify_state(True, final_instruction, first_summary or "Done")

        mode_ov = "semantic_spec_hit" if (spec_hit and tot_vis_ms == 0 and tot_actions > 0) else ""
        res = self._result_from_step(
            last_step, cur_snap, task, t0_ns, t_cmd_start_ns, obs_wait_ms, prompt_build_ms,
            (p_tok, c_tok, cached_tok, cost), tot_actions, tot_exec_ms, tot_vis_ms,
            first_done_ns, first_cmd_ms, first_ttft_ms, first_summary, first_clicked,
            spec_transcript=spec_transcript,
            mode_override=mode_ov,
        )
        res.settle_total_ms = tot_settle_ms
        return res

    async def execute_command(
        self,
        instruction: str,
        idx: int,
        stt_ms: float = 0.0,
        t_speech_end: float | None = None,
        dry_run: bool = False,
    ) -> PlanResult:
        t0_ns = int(t_speech_end * 1_000_000_000) if t_speech_end is not None else time.perf_counter_ns()
        t_cmd_start_ns = time.perf_counter_ns()

        # 1. Read freshest OSStateSnapshot (0.0ms if observer/VAD-onset refreshed it!)
        obs_wait_ms = 0.0
        snap = self.os_slot.get()
        if snap is None or snap.age_ms() > 2500.0:
            t_o0 = time.perf_counter_ns()
            snap = await self.os_slot.refresh(self.skip_pids)
            obs_wait_ms = (time.perf_counter_ns() - t_o0) / 1_000_000.0

        frame_snap = self.agent.state.latest_frame.get()
        desktop_rect = frame_snap.win_rect if frame_snap is not None else snap.win_rect

        task = self._init_task_for_command(instruction)
        task.step = 1
        if task.initial_hwnd == 0:
            task.initial_hwnd = int(getattr(snap, "hwnd", 0) or 0)
        task.prev_hwnd = int(getattr(snap, "hwnd", 0) or 0)
        task.prev_win_title = _snap_title(snap)
        t_p0 = time.perf_counter_ns()
        _ = self._build_prompt(snap, instruction, task=task)
        prompt_build_ms = (time.perf_counter_ns() - t_p0) / 1_000_000.0

        try:
            step_out = await self._run_semantic_step(
                instruction, snap, desktop_rect, task, dry_run=dry_run, cmd_id=idx, obs_wait_ms=obs_wait_ms,
            )
        finally:
            self._pending_gate_hint = ""

        is_noop_done = (
            not step_out.cancelled
            and not step_out.saw_stop
            and not step_out.saw_quit
            and not step_out.saw_ask
            and not step_out.saw_ignore
            and not step_out.need_vision
            and not step_out.saw_obs
            and not step_out.saw_next
            and step_out.actions_executed == 0
            and not step_out.spoken_parts
            and (step_out.saw_done or not (step_out.metrics.raw_text or "").strip())
        )
        if is_noop_done:
            task.add_note(
                "SYSTEM",
                "Bare DONE or empty response did nothing. Emit the required action "
                "(e.g. READ, S 480, FOCUS <app>, T/CLIP, SAY, or ASK) — use IGNORE only for ambient chatter.",
            )
            task.add_history("RETRY_EMPTY_DONE")
            step_out.saw_next = True
        elif (
            not step_out.cancelled
            and not step_out.saw_stop
            and not step_out.saw_quit
            and not step_out.saw_ask
            and not step_out.saw_ignore
            and not step_out.saw_done
            and not step_out.saw_next
            and not step_out.saw_obs
            and not step_out.need_vision
            and step_out.actions_executed == 1
            and any(a.startswith(("L ", "FOCUS ")) for a in (step_out.step_actions or []))
        ):
            # Structural compound-goal guard: if step 1 only launched/focused an app WITHOUT emitting DONE,
            # and the user's instruction contains additional work beyond a bare launch/switch, settle and
            # continue to step 2 instead of silently exiting halfway through the request.
            inst_low = f" {(instruction or '').strip().lower()} "
            inst_words = [w for w in inst_low.split() if w]
            has_compound = (
                len(inst_words) >= 5
                or " and " in inst_low
                or " then " in inst_low
                or "," in (instruction or "")
            )
            if has_compound:
                step_out.saw_next = True

        if step_out.need_vision or step_out.saw_next or step_out.saw_obs:
            return await self._continue_task_loop(
                final_instruction=instruction,
                task=task,
                snap=snap,
                t0_ns=t0_ns,
                t_cmd_start_ns=t_cmd_start_ns,
                obs_wait_ms=obs_wait_ms,
                prompt_build_ms=prompt_build_ms,
                first_step=step_out,
                dry_run=dry_run,
                cmd_id=idx,
            )

        first_summary = await self._maybe_verify_state(
            step_out.needs_verify and not (step_out.cancelled or step_out.saw_stop or step_out.saw_quit),
            instruction,
            step_out.first_summary,
        )
        first_cmd_ms = max(0.0, (step_out.first_cmd_ns - t_cmd_start_ns) / 1_000_000.0) if step_out.first_cmd_ns else step_out.metrics.ttft_ms
        return self._result_from_step(
            step_out=step_out,
            snap=snap,
            task=task,
            t0_ns=t0_ns,
            t_cmd_start_ns=t_cmd_start_ns,
            obs_wait_ms=obs_wait_ms,
            prompt_build_ms=prompt_build_ms,
            tot_tokens=(
                step_out.metrics.prompt_tokens,
                step_out.metrics.completion_tokens,
                step_out.metrics.cached_tokens,
                step_out.cost_usd,
            ),
            tot_actions=step_out.actions_executed,
            tot_exec_ms=step_out.exec_ms,
            tot_vis_ms=step_out.vis_ms,
            first_action_done_ns=step_out.first_action_done_ns,
            first_cmd_ms=first_cmd_ms,
            first_ttft_ms=step_out.metrics.ttft_ms,
            first_summary=first_summary,
            first_clicked=step_out.clicked_label,
        )
