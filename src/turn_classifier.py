"""Semantic end-of-turn & barge-in classifier powered by Gemini Decisions API (`gemini-decision-1`).

Zero regexes and zero hardcoded word lists:
- `classify_eot(text)`: returns ("complete" | "hold", confidence, latency_ms) so mid-thought pauses
  hold briefly for the rest of the sentence instead of prematurely dispatching and self-cancelling.
- `classify_bargein(active_goal, new_text)`: returns ("stop" | "continue" | "steer" | "replace",
  confidence, latency_ms) so speaking while Seabed is busy preserves gathered READ/WIN/CLIP state
  on continuations/corrections instead of blindly killing the active task on raw 192ms mic energy.
"""

from __future__ import annotations

import os
import time
from typing import Any

import httpx

DECISIONS_URL = "https://generativelanguage.googleapis.com/v1beta/decisions"


class TurnClassifier:
    """Warm keep-alive HTTP/2 client for `gemini-decision-1` calibrated turn-taking decisions."""

    def __init__(self, api_key: str = "", model: str = "gemini-decision-1") -> None:
        self.api_key = (api_key or os.environ.get("GEMINI_API_KEY", "")).strip()
        self.model = model
        self._client: httpx.AsyncClient | None = None
        self.last_meta: dict[str, Any] = {}

    async def start(self) -> None:
        if not self.api_key or self._client is not None:
            return
        self._client = httpx.AsyncClient(
            http2=True,
            timeout=httpx.Timeout(1.8, connect=1.5),
            limits=httpx.Limits(max_keepalive_connections=2, max_connections=4, keepalive_expiry=120.0),
        )

    async def close(self) -> None:
        if self._client is not None:
            try:
                await self._client.aclose()
            except Exception:
                pass
            self._client = None

    async def _decide(self, text_input: str, q_id: str, instructions: str, criteria: dict[str, str]) -> tuple[str, float, float]:
        if not self.api_key:
            return "", 0.0, 0.0
        if self._client is None:
            await self.start()
        assert self._client is not None
        t0 = time.perf_counter_ns()
        resp = await self._client.post(
            DECISIONS_URL,
            headers={"x-goog-api-key": self.api_key, "Content-Type": "application/json"},
            json={
                "model": self.model,
                "input": text_input,
                "questions": {
                    q_id: {
                        "type": "choice",
                        "instructions": instructions,
                        "criteria": criteria,
                    }
                },
            },
        )
        ms = round((time.perf_counter_ns() - t0) / 1_000_000.0, 2)
        self.last_meta["http_status"] = int(resp.status_code)
        self.last_meta["latency_ms"] = ms
        if resp.status_code != 200:
            raise RuntimeError(f"Decisions API HTTP {resp.status_code}: {resp.text[:140]}")
        ans: dict[str, Any] = (resp.json().get("answers") or {}).get(q_id) or {}
        return str(ans.get("choice") or ""), float(ans.get("confidence") or 0.0), ms

    async def classify_eot(self, text: str) -> tuple[str, float, float]:
        """Classify whether `text` is a finished command ('complete') or cut off mid-thought ('hold')."""
        clean = (text or "").strip()
        self.last_meta = {
            "kind": "eot",
            "model": self.model,
            "input_text": clean[:240],
            "active_goal": "",
            "choice": "complete",
            "confidence": 1.0 if not clean else 0.0,
            "latency_ms": 0.0,
            "http_status": 0,
            "error": "",
            "fail_open": False,
        }
        if not clean:
            return "complete", 1.0, 0.0
        try:
            choice, conf, ms = await self._decide(
                clean,
                "turn",
                "Is this spoken desktop command finished and ready to execute, or did the speaker pause mid-sentence/mid-thought before finishing?",
                {
                    "complete": "A grammatically complete command, answer, or question ready to act on.",
                    "hold": "Cut off mid-sentence, trailing connector/preposition/article/verb, or clearly waiting for the rest of the thought.",
                },
            )
            if choice in ("complete", "hold"):
                self.last_meta.update({"choice": choice, "confidence": conf, "latency_ms": ms})
                return choice, conf, ms
            self.last_meta["fail_open"] = True
            self.last_meta["error"] = f"Unexpected choice: {choice!r}"
        except Exception as exc:
            self.last_meta["fail_open"] = True
            self.last_meta["error"] = f"{type(exc).__name__}: {exc}".strip(": ")[:180]
        return "complete", 0.0, float(self.last_meta.get("latency_ms") or 0.0)

    async def classify_bargein(self, active_goal: str, new_text: str) -> tuple[str, float, float]:
        """Classify how `new_text` relates to an in-flight `active_goal`."""
        new_clean = (new_text or "").strip()
        goal_clean = (active_goal or "").strip()
        self.last_meta = {
            "kind": "bargein",
            "model": self.model,
            "input_text": new_clean[:240],
            "active_goal": goal_clean[:240],
            "choice": "replace",
            "confidence": 0.0,
            "latency_ms": 0.0,
            "http_status": 0,
            "error": "",
            "fail_open": False,
        }
        if not new_clean or not goal_clean:
            return "replace", 0.0, 0.0
        try:
            choice, conf, ms = await self._decide(
                f"Active task: {goal_clean}\nNew spoken utterance: {new_clean}",
                "intent",
                "How does the new spoken utterance relate to the active task?",
                {
                    "continue": "Adds details, constraints, clarification, or the next clause of the same task without discarding progress.",
                    "replace": "An unrelated brand-new command replacing the active task.",
                    "steer": "Points out a mistake, wrong result, or missing content in the current task so it should adjust course.",
                    "stop": "Only tells the assistant to stop, abort, cancel, or quit with no follow-up question.",
                    "stop_and_answer": "Tells the assistant to stop AND asks what it just did or why.",
                },
            )
            if choice in ("stop", "stop_and_answer", "continue", "steer", "replace"):
                self.last_meta.update({"choice": choice, "confidence": conf, "latency_ms": ms})
                return choice, conf, ms
            self.last_meta["fail_open"] = True
            self.last_meta["error"] = f"Unexpected choice: {choice!r}"
        except Exception as exc:
            self.last_meta["fail_open"] = True
            self.last_meta["error"] = f"{type(exc).__name__}: {exc}".strip(": ")[:180]
        return "replace", 0.0, float(self.last_meta.get("latency_ms") or 0.0)
