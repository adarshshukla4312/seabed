"""Compact line-oriented Action DSL, incremental streaming parser, and JSON baseline parser."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Literal

ActionKind = Literal[
    "click",
    "double_click",
    "right_click",
    "type",
    "key",
    "scroll",
    "wait",
    "launch",
    "look",
    "read",
    "clip",
    "getclip",
    "win_list",
    "focus",
    "calc",
    "shell",
    "say",
    "ask",
    "next",
    "stop",
    "quit",
    "ignore",
    "done",
]
MAX_KEY_REPEAT = 12


@dataclass(frozen=True)
class ParsedAction:
    kind: ActionKind
    x: int = 0
    y: int = 0
    label: str = ""
    text: str = ""
    key: str = ""
    dy: int = 0
    ms: int = 0
    element_id: int = 0
    repeat: int = 1
    raw: str = ""


def _clamp_coord(val: int | float | str) -> int:
    try:
        n = int(round(float(val)))
    except (TypeError, ValueError):
        return 0
    return max(0, min(1000, n))


_CMD_ID_RE = re.compile(r"^([CDR])\s+#(\d+)(?:\s+(.*))?$", re.IGNORECASE)
_CMD_COORD_RE = re.compile(r"^([CDR])\s+(-?\d+(?:\.\d+)?)\s+(-?\d+(?:\.\d+)?)(?:\s+(.*))?$", re.IGNORECASE)
_CMD_SCROLL_1_RE = re.compile(r"^S\s+(-?\d+)$", re.IGNORECASE)
_CMD_SCROLL_RE = re.compile(r"^S\s+(-?\d+(?:\.\d+)?)\s+(-?\d+(?:\.\d+)?)\s+(-?\d+)$", re.IGNORECASE)
_CMD_WAIT_RE = re.compile(r"^W\s+(\d+)$", re.IGNORECASE)
_CMD_LAUNCH_RE = re.compile(r"^L\s+(.+)$", re.IGNORECASE)
_CMD_TYPE_RE = re.compile(r"^T\s(.*)$", re.IGNORECASE)
_CMD_KEY_RE = re.compile(r"^K\s+(\S+)(?:\s+[xX]?(\d+))?$", re.IGNORECASE)
_CMD_CLIP_RE = re.compile(r"^CLIP:?\s+(.+)$", re.IGNORECASE)
_CMD_FOCUS_RE = re.compile(r"^FOCUS:?\s+(.+)$", re.IGNORECASE)
_CMD_CALC_RE = re.compile(r"^CALC:?\s+(.+)$", re.IGNORECASE)
_CMD_SHELL_RE = re.compile(r"^SH:?\s+(.+)$", re.IGNORECASE)
_CMD_SAY_RE = re.compile(r"^SAY:?\s+(.+)$", re.IGNORECASE)
_CMD_ASK_RE = re.compile(r"^ASK:?\s+(.+)$", re.IGNORECASE)


def parse_dsl_line(line: str) -> ParsedAction | None:
    """Parse a single line of the compact Action DSL."""
    s = line.strip()
    if not s or s.startswith("#") or s.startswith("```"):
        return None
    up = s.upper()
    if up == "DONE":
        return ParsedAction(kind="done", raw=s)
    if up == "LOOK":
        return ParsedAction(kind="look", raw=s)
    if up == "READ":
        return ParsedAction(kind="read", raw=s)
    if up == "GETCLIP":
        return ParsedAction(kind="getclip", raw=s)
    if up == "WIN":
        return ParsedAction(kind="win_list", raw=s)
    if up == "NEXT":
        return ParsedAction(kind="next", raw=s)
    if up == "STOP":
        return ParsedAction(kind="stop", raw=s)
    if up == "QUIT":
        return ParsedAction(kind="quit", raw=s)
    if up in ("IGNORE", "NOOP"):
        return ParsedAction(kind="ignore", raw=s)

    m = _CMD_ID_RE.match(s)
    if m:
        op = m.group(1).upper()
        kind: ActionKind = {"C": "click", "D": "double_click", "R": "right_click"}[op]
        return ParsedAction(
            kind=kind,
            element_id=int(m.group(2)),
            label=(m.group(3) or "").strip(),
            raw=s,
        )

    m = _CMD_COORD_RE.match(s)
    if m:
        op = m.group(1).upper()
        kind: ActionKind = {"C": "click", "D": "double_click", "R": "right_click"}[op]
        return ParsedAction(
            kind=kind,
            x=_clamp_coord(m.group(2)),
            y=_clamp_coord(m.group(3)),
            label=(m.group(4) or "").strip(),
            raw=s,
        )

    m = _CMD_TYPE_RE.match(s)
    if m:
        txt = m.group(1)
        if len(txt) >= 2 and txt[0] == '"' and txt[-1] == '"':
            txt = txt[1:-1]
        return ParsedAction(kind="type", text=txt, raw=s)

    m = _CMD_KEY_RE.match(s)
    if m:
        rep = max(1, min(MAX_KEY_REPEAT, int(m.group(2)))) if m.group(2) else 1
        return ParsedAction(kind="key", key=m.group(1).lower(), repeat=rep, raw=s)

    m = _CMD_SCROLL_1_RE.match(s)
    if m:
        return ParsedAction(kind="scroll", x=0, y=0, dy=int(m.group(1)), raw=s)

    m = _CMD_SCROLL_RE.match(s)
    if m:
        return ParsedAction(
            kind="scroll",
            x=_clamp_coord(m.group(1)),
            y=_clamp_coord(m.group(2)),
            dy=int(m.group(3)),
            raw=s,
        )

    m = _CMD_WAIT_RE.match(s)
    if m:
        return ParsedAction(kind="wait", ms=min(10000, max(0, int(m.group(1)))), raw=s)

    m = _CMD_LAUNCH_RE.match(s)
    if m:
        return ParsedAction(kind="launch", text=m.group(1).strip().strip('"'), raw=s)

    for pat, kind in (
        (_CMD_CLIP_RE, "clip"),
        (_CMD_FOCUS_RE, "focus"),
        (_CMD_CALC_RE, "calc"),
        (_CMD_SHELL_RE, "shell"),
        (_CMD_SAY_RE, "say"),
        (_CMD_ASK_RE, "ask"),
    ):
        m = pat.match(s)
        if m:
            txt = m.group(1).strip()
            if kind in ("clip", "focus", "say", "ask") and len(txt) >= 2 and txt[0] == '"' and txt[-1] == '"':
                txt = txt[1:-1]
            if kind == "clip":
                txt = txt.replace("\\n", "\n")
            return ParsedAction(kind=kind, text=txt, raw=s)  # type: ignore[arg-type]

    return None


class LineParser:
    """Incremental streaming parser emitting complete commands the instant '\\n' arrives."""

    def __init__(self) -> None:
        self._buf = ""
        self.all_text = ""

    def feed(self, chunk: str) -> list[ParsedAction]:
        if not chunk:
            return []
        self.all_text += chunk
        self._buf += chunk.replace("\r\n", "\n").replace("\r", "\n")
        actions: list[ParsedAction] = []
        while "\n" in self._buf:
            line, self._buf = self._buf.split("\n", 1)
            act = parse_dsl_line(line)
            if act is not None:
                actions.append(act)
        return actions

    def flush(self) -> list[ParsedAction]:
        if not self._buf.strip():
            self._buf = ""
            return []
        line = self._buf
        self._buf = ""
        act = parse_dsl_line(line)
        return [act] if act is not None else []


def parse_json_actions(raw_text: str) -> list[ParsedAction]:
    """Parse baseline R0 JSON response (tolerates markdown code fences)."""
    s = raw_text.strip()
    if s.startswith("```"):
        s = re.sub(r"^```(?:json)?\s*", "", s)
        s = re.sub(r"\s*```$", "", s)
    # Extract outermost JSON object if extra prose appeared
    start = s.find("{")
    end = s.rfind("}")
    if start != -1 and end != -1 and end > start:
        s = s[start : end + 1]
    data = json.loads(s)
    items = data.get("actions", [])
    if not isinstance(items, list):
        return []
    out: list[ParsedAction] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        t = str(item.get("type", "")).lower()
        if t in ("click", "double_click", "right_click"):
            out.append(
                ParsedAction(
                    kind=t,  # type: ignore[arg-type]
                    x=_clamp_coord(item.get("x", 0)),
                    y=_clamp_coord(item.get("y", 0)),
                    label=str(item.get("label", "")),
                    raw=json.dumps(item),
                )
            )
        elif t == "type":
            out.append(ParsedAction(kind="type", text=str(item.get("text", "")), raw=json.dumps(item)))
        elif t == "key":
            out.append(ParsedAction(kind="key", key=str(item.get("key", "")).lower(), raw=json.dumps(item)))
        elif t == "scroll":
            out.append(
                ParsedAction(
                    kind="scroll",
                    x=_clamp_coord(item.get("x", 500)),
                    y=_clamp_coord(item.get("y", 500)),
                    dy=int(item.get("dy", -300)),
                    raw=json.dumps(item),
                )
            )
        elif t == "wait":
            out.append(ParsedAction(kind="wait", ms=int(item.get("ms", 100)), raw=json.dumps(item)))
    return out


# Optional zero-LLM local reflex fast-path (ALWAYS disabled during VLM benchmarks; reported separately!)
_REFLEX_PATTERNS: list[tuple[re.Pattern[str], ParsedAction]] = [
    (re.compile(r"^(?:press\s+)?enter$"), ParsedAction(kind="key", key="enter", raw="reflex:enter")),
    (re.compile(r"^(?:press\s+)?escape$|^esc$"), ParsedAction(kind="key", key="escape", raw="reflex:escape")),
    (re.compile(r"^scroll\s+down$"), ParsedAction(kind="scroll", x=500, y=500, dy=400, raw="reflex:scroll_down")),
    (re.compile(r"^scroll\s+up$"), ParsedAction(kind="scroll", x=500, y=500, dy=-400, raw="reflex:scroll_up")),
    (re.compile(r"^copy$"), ParsedAction(kind="key", key="ctrl+c", raw="reflex:copy")),
    (re.compile(r"^paste$"), ParsedAction(kind="key", key="ctrl+v", raw="reflex:paste")),
    (re.compile(r"^close\s+tab$"), ParsedAction(kind="key", key="ctrl+w", raw="reflex:close_tab")),
]


def match_reflex_command(utterance: str) -> ParsedAction | None:
    norm = re.sub(r"[^a-z0-9\s]", "", utterance.lower()).strip()
    for pat, act in _REFLEX_PATTERNS:
        if pat.match(norm):
            return act
    return None
