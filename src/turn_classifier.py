"""Semantic end-of-turn & barge-in classifier supporting Drex (`drex-latest` / `drex-max-v2.5`) and Gemini Decisions.

Zero regexes and zero hardcoded word/phrase tables:
- `provider="drex"` (used by `seabed_app.py` when `NACE_API_KEY`/`DREX_API_KEY` is set):
  - Calls `POST https://drex.nace.ai/v1/systemone` over persistent HTTP/1.1 keep-alive (3x lower p95 tail than HTTP/2).
  - Defaults to `model="drex-latest"` so mixed fleet rollouts never fail with `422 unknown model`; logs `served_model`
    (`drex-max-v2.5` or `drex-max-v2`), `evaluation_time_ms`, `request_id`, and `input_tokens`.
  - Uses aligned `score_p3` EOT evaluation (structured JSON context + 4-level ordinal readiness rubric;
    `p_hold = 1 - P(level_3)`), calibrated on held-out unseen utterances (`89/90 = 98.9%` at `p_hold >= 0.70`
    and `0.825`, Brier `0.0189`, ~25 ms server compute). Also supports `eot_strategy="noul"` (`89/90` at `0.825`,
    Brier `0.0167`) and `"choice"` for clean A/B comparisons.
  - Uses 5-class `choice` for barge-in (`40/40 = 100%` on unseen holdout, ~25 ms server compute).
  - Never attaches a hosted Nace API key to a custom non-Nace host unless `DREX_SEND_AUTH=1`.
- `provider="gemini"` (library default when `provider` is omitted, preserving backwards compatibility):
  - Calls `https://generativelanguage.googleapis.com/v1beta/decisions` over HTTP/2 (`gemini-decision-1`).
"""

from __future__ import annotations

import os
import time
from typing import Any
from urllib.parse import urlparse

import httpx

GEMINI_DECISIONS_URL = "https://generativelanguage.googleapis.com/v1beta/decisions"
DECISIONS_URL = GEMINI_DECISIONS_URL  # Backwards-compatible alias

DEFAULT_DREX_BASE_URL = "https://drex.nace.ai"
TRUSTED_DREX_HOSTS = frozenset({"drex.nace.ai", "console.nace.ai"})

EOT_CONTEXT = (
    "Voice command to a desktop OS assistant (ASR transcript may lack punctuation). "
    "Bare transitive verbs (missing their target), trailing demonstratives/determiners/adjectives, "
    "and trailing prepositions/conjunctions/modals mean the speaker paused and will continue."
)

EOT_SCORE_CRITERIA = [
    "Mid-clause cutoff ending on a conjunction, preposition, article, modal, or phrase opener",
    "Missing a required target, object, demonstrative referent, or noun after the verb",
    "Borderline short phrase that sounds like the speaker paused before continuing",
    "Complete standalone command, intransitive action, reply, or question ready to execute now",
]

EOT_NOUL_INSTRUCTIONS = (
    "Is `utterance` already complete and ready to execute without waiting for any more words?"
)
EOT_NOUL_CRITERIA = {
    "true": (
        "All required arguments/targets are present (or the action needs none), or it is a standalone "
        "confirmation, cancel/stop signal, or complete question."
    ),
    "false": (
        "Cut off mid-thought, missing the target/object of a transitive verb, or trailing off on a "
        "determiner, demonstrative, adjective, preposition, modal, or conjunction."
    ),
}

EOT_CHOICE_INSTRUCTIONS = (
    "Is this spoken desktop command finished and ready to execute, or did the speaker "
    "pause mid-sentence/mid-thought before finishing?"
)
EOT_CHOICE_CRITERIA = {
    "complete": "A grammatically complete command, answer, or question ready to act on.",
    "hold": (
        "Cut off mid-sentence, trailing connector/preposition/article/verb, "
        "or clearly waiting for the rest of the thought."
    ),
}

BARGEIN_INSTRUCTIONS = "How does the new spoken utterance relate to the active task?"
BARGEIN_CRITERIA = {
    "continue": (
        "Adds details, constraints, clarification, or the next clause of the "
        "same task without discarding progress."
    ),
    "replace": "An unrelated brand-new command replacing the active task.",
    "steer": (
        "Points out a mistake, wrong result, or missing content in the current "
        "task so it should adjust course."
    ),
    "stop": "Only tells the assistant to stop, abort, cancel, or quit with no follow-up question.",
    "stop_and_answer": "Tells the assistant to stop AND asks what it just did or why.",
}
VALID_BARGEIN_CHOICES = frozenset(BARGEIN_CRITERIA.keys())


def resolve_drex_api_key() -> str:
    return (os.environ.get("NACE_API_KEY") or os.environ.get("DREX_API_KEY") or "").strip()


def resolve_drex_base_url(base_url: str = "") -> str:
    raw = (
        base_url
        or os.environ.get("DREX_BASE_URL")
        or os.environ.get("NACE_BASE_URL")
        or DEFAULT_DREX_BASE_URL
    ).strip()
    return raw.rstrip("/")


def is_trusted_drex_url(url: str) -> bool:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    return parsed.scheme == "https" and host in TRUSTED_DREX_HOSTS


def create_turn_classifier(
    provider: str = "auto",
    model: str = "",
    *,
    base_url: str = "",
    eot_strategy: str = "",
) -> "TurnClassifier":
    """Build a TurnClassifier from explicit CLI/env settings.

    In `auto` mode, prefers Drex when `NACE_API_KEY`/`DREX_API_KEY` is configured,
    else falls back to Gemini when `GEMINI_API_KEY` is configured.
    """
    env_prov = (os.environ.get("TURN_CLASSIFIER_PROVIDER") or "").strip().lower()
    req_prov = (provider or "auto").strip().lower()
    if req_prov == "auto":
        req_prov = env_prov or "auto"

    drex_key = resolve_drex_api_key()
    gemini_key = os.environ.get("GEMINI_API_KEY", "").strip()

    if req_prov == "auto":
        chosen = "drex" if drex_key else ("gemini" if gemini_key else "drex")
    elif req_prov in ("drex", "gemini"):
        chosen = req_prov
    else:
        raise ValueError(f"Unsupported turn classifier provider: {provider!r} (expected auto|drex|gemini)")

    resolved_model = (model or "").strip()
    if not resolved_model:
        env_model = (os.environ.get("TURN_CLASSIFIER_MODEL") or "").strip()
        if env_model:
            low_m = env_model.lower()
            compatible = not (
                (chosen == "drex" and low_m.startswith("gemini"))
                or (chosen == "gemini" and low_m.startswith("drex"))
            )
            if compatible:
                resolved_model = env_model
    if not resolved_model:
        resolved_model = "drex-latest" if chosen == "drex" else "gemini-decision-1"

    resolved_key = drex_key if chosen == "drex" else gemini_key
    resolved_strategy = (eot_strategy or os.environ.get("DREX_EOT_STRATEGY") or "").strip().lower()
    if not resolved_strategy:
        resolved_strategy = "score_p3" if chosen == "drex" else "choice"

    return TurnClassifier(
        api_key=resolved_key,
        model=resolved_model,
        provider=chosen,
        base_url=base_url,
        eot_strategy=resolved_strategy,
    )


class TurnClassifier:
    """Warm keep-alive client for calibrated turn-taking and barge-in decisions."""

    def __init__(
        self,
        api_key: str = "",
        model: str = "",
        *,
        provider: str = "",
        base_url: str = "",
        eot_strategy: str = "",
        timeout_s: float = 1.8,
        connect_timeout_s: float = 1.5,
    ) -> None:
        prov = (provider or os.environ.get("TURN_CLASSIFIER_PROVIDER") or "gemini").strip().lower()
        if prov not in ("drex", "gemini"):
            raise ValueError(f"Unsupported TurnClassifier provider: {prov!r}")
        self.provider: str = prov
        self.base_url: str = resolve_drex_base_url(base_url) if prov == "drex" else GEMINI_DECISIONS_URL
        if api_key:
            self.api_key = api_key.strip()
        else:
            self.api_key = resolve_drex_api_key() if prov == "drex" else os.environ.get("GEMINI_API_KEY", "").strip()
        self.model: str = (model or ("drex-latest" if prov == "drex" else "gemini-decision-1")).strip()
        strat = (eot_strategy or ("score_p3" if prov == "drex" else "choice")).strip().lower()
        if strat not in ("score_p3", "noul", "choice"):
            raise ValueError(f"Unsupported eot_strategy: {strat!r} (expected score_p3|noul|choice)")
        self.eot_strategy: str = strat
        self.timeout_s = float(timeout_s)
        self.connect_timeout_s = float(connect_timeout_s)
        # Empirically validated operating points (EOT holdout 90: Drex score_p3 = 89/90 @ 0.70 and 0.825).
        self.default_hold_thresh: float = 0.70 if (prov == "drex" and strat == "score_p3") else (0.825 if (prov == "drex" and strat == "noul") else 0.65)
        self._client: httpx.AsyncClient | None = None
        self.last_meta: dict[str, Any] = {}

    def _endpoint_url(self) -> str:
        if self.provider == "drex":
            return f"{self.base_url}/v1/systemone"
        return GEMINI_DECISIONS_URL

    def _auth_headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.provider == "drex":
            headers["X-Nace-Client"] = "seabed-turn-classifier/1"
            send_auth = is_trusted_drex_url(self.base_url) or os.environ.get("DREX_SEND_AUTH") == "1"
            if self.api_key and send_auth:
                headers["Authorization"] = f"Bearer {self.api_key}"
        elif self.api_key:
            headers["x-goog-api-key"] = self.api_key
        return headers

    def can_call(self) -> bool:
        """Return True when this classifier has what it needs to issue requests."""
        if self.provider == "drex":
            return bool(self.api_key) or not is_trusted_drex_url(self.base_url)
        return bool(self.api_key)

    async def start(self) -> None:
        if not self.can_call() or self._client is not None:
            return
        timeout = httpx.Timeout(self.timeout_s, connect=self.connect_timeout_s)
        limits = httpx.Limits(max_keepalive_connections=4, max_connections=8, keepalive_expiry=120.0)
        if self.provider == "drex":
            # HTTP/1.1 avoids Python h2 Cloudflare tail spikes (>3x lower p95 RTT measured).
            transport = httpx.AsyncHTTPTransport(http2=False, retries=0, limits=limits)
            self._client = httpx.AsyncClient(transport=transport, timeout=timeout)
        else:
            self._client = httpx.AsyncClient(http2=True, timeout=timeout, limits=limits)

    async def prewarm(self) -> float:
        """Warm DNS/TCP/TLS keep-alive pool without incurring inference cost on Drex."""
        if not self.can_call():
            return 0.0
        if self._client is None:
            await self.start()
        assert self._client is not None
        if self.provider != "drex":
            return 0.0
        t0 = time.perf_counter_ns()
        try:
            headers = {k: v for k, v in self._auth_headers().items() if k != "Content-Type"}
            await self._client.get(f"{self.base_url}/v1/models", headers=headers)
        except Exception:
            pass
        return round((time.perf_counter_ns() - t0) / 1_000_000.0, 2)

    async def close(self) -> None:
        if self._client is not None:
            try:
                await self._client.aclose()
            except Exception:
                pass
            self._client = None

    async def _post_questions(
        self,
        state_input: Any,
        questions: dict[str, Any],
        meta: dict[str, Any],
    ) -> tuple[dict[str, Any], float]:
        if self._client is None:
            await self.start()
        assert self._client is not None
        if self.provider == "drex":
            payload: dict[str, Any] = {
                "model": self.model,
                "state": state_input,
                "questions": questions,
            }
        else:
            payload = {
                "model": self.model,
                "input": state_input,
                "questions": questions,
            }

        t0 = time.perf_counter_ns()
        resp = await self._client.post(
            self._endpoint_url(),
            headers=self._auth_headers(),
            json=payload,
        )
        ms = round((time.perf_counter_ns() - t0) / 1_000_000.0, 2)
        meta["http_status"] = int(resp.status_code)
        meta["latency_ms"] = ms
        if resp.status_code != 200:
            req_id = ""
            try:
                req_id = str(resp.headers.get("x-request-id") or "")
            except Exception:
                pass
            if req_id:
                meta["request_id"] = req_id
            raise RuntimeError(f"{self.provider.capitalize()} Decisions HTTP {resp.status_code} ({req_id or 'no-req-id'})")

        body: dict[str, Any] = resp.json() or {}
        if self.provider == "drex":
            served = str(body.get("model") or "")
            req_id = str(body.get("request_id") or "")
            ev_ms = float(body.get("evaluation_time_ms") or 0.0)
            usage = body.get("usage") or {}
            in_tok = int(usage.get("input_tokens") or 0)
            if served:
                meta["model"] = served
                meta["served_model"] = served
                if self.model and self.model != "drex-latest" and served != self.model:
                    meta["model_mismatch"] = True
            if req_id:
                meta["request_id"] = req_id
            meta["eval_ms"] = round(ev_ms, 2)
            meta["input_tokens"] = in_tok
        else:
            usage = body.get("usage") or {}
            meta["input_tokens"] = int(usage.get("total_input_tokens") or usage.get("total_tokens") or 0)

        return dict(body.get("answers") or {}), ms

    def _build_eot_request(self, clean: str) -> tuple[Any, dict[str, Any], str]:
        if self.provider == "drex" and self.eot_strategy == "score_p3":
            return (
                {"utterance": clean, "context": EOT_CONTEXT},
                {
                    "readiness": {
                        "type": "score",
                        "instructions": "Rate how complete and ready to execute `utterance` is right now.",
                        "criteria": EOT_SCORE_CRITERIA,
                    }
                },
                "readiness",
            )
        if self.provider == "drex" and self.eot_strategy == "noul":
            return (
                {"utterance": clean, "context": EOT_CONTEXT},
                {
                    "complete": {
                        "type": "noul",
                        "instructions": EOT_NOUL_INSTRUCTIONS,
                        "criteria": EOT_NOUL_CRITERIA,
                    }
                },
                "complete",
            )
        return (
            clean,
            {
                "turn": {
                    "type": "choice",
                    "instructions": EOT_CHOICE_INSTRUCTIONS,
                    "criteria": EOT_CHOICE_CRITERIA,
                }
            },
            "turn",
        )

    def _parse_eot_answer(self, answers: dict[str, Any], q_id: str, meta: dict[str, Any]) -> tuple[str, float]:
        ans: dict[str, Any] = answers.get(q_id) or {}
        if q_id == "readiness":
            probs = ans.get("probabilities") or {}
            if "3" not in probs:
                return "", 0.0
            p_complete = max(0.0, min(1.0, float(probs["3"])))
            p_hold = max(0.0, min(1.0, 1.0 - p_complete))
            meta["probabilities"] = {str(k): float(v) for k, v in probs.items()}
            meta["readiness_score"] = float(ans.get("score") or 0.0)
            meta["p_hold"] = round(p_hold, 4)
            return ("hold", p_hold) if p_hold >= 0.50 else ("complete", p_complete)
        if q_id == "complete":
            if "noul" not in ans:
                return "", 0.0
            p_complete = max(0.0, min(1.0, float(ans["noul"])))
            p_hold = max(0.0, min(1.0, 1.0 - p_complete))
            meta["probabilities"] = {"complete": p_complete, "hold": p_hold}
            meta["p_hold"] = round(p_hold, 4)
            return ("hold", p_hold) if p_hold >= 0.50 else ("complete", p_complete)

        choice = str(ans.get("choice") or "")
        conf = float(ans.get("confidence") or 0.0)
        probs = ans.get("probabilities") or {}
        if probs:
            meta["probabilities"] = {str(k): float(v) for k, v in probs.items()}
            if "hold" in probs:
                meta["p_hold"] = round(max(0.0, min(1.0, float(probs["hold"]))), 4)
        elif choice in ("hold", "complete"):
            p_h = conf if choice == "hold" else (1.0 - conf)
            meta["p_hold"] = round(max(0.0, min(1.0, p_h)), 4)
        return choice, conf

    async def classify_eot_detailed(self, text: str) -> tuple[str, float, float, dict[str, Any]]:
        """Classify EOT and return `(choice, confidence, latency_ms, meta)` without cross-call races."""
        clean = (text or "").strip()
        meta: dict[str, Any] = {
            "kind": "eot",
            "provider": self.provider,
            "eot_strategy": self.eot_strategy,
            "model": self.model,
            "served_model": "",
            "input_text": clean[:240],
            "active_goal": "",
            "choice": "complete",
            "confidence": 1.0 if not clean else 0.0,
            "p_hold": 0.0,
            "latency_ms": 0.0,
            "eval_ms": 0.0,
            "input_tokens": 0,
            "request_id": "",
            "http_status": 0,
            "error": "",
            "fail_open": False,
        }
        if not clean:
            self.last_meta = dict(meta)
            return "complete", 1.0, 0.0, meta
        if not self.can_call():
            meta["fail_open"] = True
            meta["error"] = "missing_api_key"
            self.last_meta = dict(meta)
            return "complete", 0.0, 0.0, meta
        try:
            state_in, questions, q_id = self._build_eot_request(clean)
            answers, ms = await self._post_questions(state_in, questions, meta)
            choice, conf = self._parse_eot_answer(answers, q_id, meta)
            if choice in ("complete", "hold"):
                meta.update({"choice": choice, "confidence": conf, "latency_ms": ms})
                self.last_meta = dict(meta)
                return choice, conf, ms, meta
            meta["fail_open"] = True
            meta["error"] = f"Unexpected choice: {choice!r}"
        except Exception as exc:
            meta["fail_open"] = True
            meta["error"] = f"{type(exc).__name__}: {exc}".strip(": ")[:180]
        self.last_meta = dict(meta)
        return "complete", 0.0, float(meta.get("latency_ms") or 0.0), meta

    async def classify_eot(self, text: str) -> tuple[str, float, float]:
        """Classify whether `text` is a finished command ('complete') or cut off mid-thought ('hold')."""
        choice, conf, ms, _meta = await self.classify_eot_detailed(text)
        return choice, conf, ms

    async def classify_bargein(self, active_goal: str, new_text: str) -> tuple[str, float, float]:
        """Classify how `new_text` relates to an in-flight `active_goal`."""
        new_clean = (new_text or "").strip()
        goal_clean = (active_goal or "").strip()
        meta: dict[str, Any] = {
            "kind": "bargein",
            "provider": self.provider,
            "model": self.model,
            "served_model": "",
            "input_text": new_clean[:240],
            "active_goal": goal_clean[:240],
            "choice": "replace",
            "confidence": 0.0,
            "latency_ms": 0.0,
            "eval_ms": 0.0,
            "input_tokens": 0,
            "request_id": "",
            "http_status": 0,
            "error": "",
            "fail_open": False,
        }
        if not new_clean or not goal_clean:
            self.last_meta = dict(meta)
            return "replace", 0.0, 0.0
        if not self.can_call():
            meta["fail_open"] = True
            meta["error"] = "missing_api_key"
            self.last_meta = dict(meta)
            return "replace", 0.0, 0.0
        try:
            answers, ms = await self._post_questions(
                f"Active task: {goal_clean}\nNew spoken utterance: {new_clean}",
                {
                    "intent": {
                        "type": "choice",
                        "instructions": BARGEIN_INSTRUCTIONS,
                        "criteria": BARGEIN_CRITERIA,
                    }
                },
                meta,
            )
            ans: dict[str, Any] = answers.get("intent") or {}
            choice = str(ans.get("choice") or "")
            conf = float(ans.get("confidence") or 0.0)
            probs = ans.get("probabilities") or {}
            if probs:
                meta["probabilities"] = {str(k): float(v) for k, v in probs.items()}
            if choice in VALID_BARGEIN_CHOICES:
                meta.update({"choice": choice, "confidence": conf, "latency_ms": ms})
                self.last_meta = dict(meta)
                return choice, conf, ms
            meta["fail_open"] = True
            meta["error"] = f"Unexpected choice: {choice!r}"
        except Exception as exc:
            meta["fail_open"] = True
            meta["error"] = f"{type(exc).__name__}: {exc}".strip(": ")[:180]
        self.last_meta = dict(meta)
        return "replace", 0.0, float(meta.get("latency_ms") or 0.0)
