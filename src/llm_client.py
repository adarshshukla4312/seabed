"""Unified async VLM client supporting Native Gemini AI Studio, Groq, OpenRouter, Cloudflare, OpenAI-compat, and mock SSE.

Key features:
- Persistent HTTP/2 keep-alive pool with TCP_NODELAY and startup warmup (R1+) vs fresh cold HTTP/1.1 (R0)
- Static byte-identical prefix discipline + multi-turn screenshot pruning (R2+)
- Native Gemini mediaResolution=MEDIA_RESOLUTION_LOW & thinkingConfig.thinkingLevel=MINIMAL
- Incremental SSE streaming with clean CancelledError -> response.aclose() on barge-in (R5/R7)
- Captures usageMetadata / cachedContentTokenCount / provider queue_time / rate-limit headers
"""

from __future__ import annotations

import asyncio
import json
import socket
import time
from dataclasses import dataclass, field
from typing import Any, AsyncIterator

import httpx

from src.config import AblationConfig, ProviderConfig, default_reasoning_effort


@dataclass
class StreamMetrics:
    ttft_ms: float = 0.0
    total_ms: float = 0.0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cached_tokens: int = 0
    thoughts_tokens: int = 0
    provider_queue_ms: float = 0.0
    provider_prompt_ms: float = 0.0
    provider_completion_ms: float = 0.0
    http_status: int = 200
    retry_after_s: float = 0.0
    rate_limit_headers: dict[str, str] = field(default_factory=dict)
    raw_text: str = ""
    cancelled: bool = False


class RateLimitState:
    """Tracks provider rate-limit headers so benchmark harness paces STRICTLY outside timed trials."""

    def __init__(self) -> None:
        self.remaining_tokens: int | None = None
        self.limit_tokens: int | None = None
        self.remaining_requests: int | None = None
        self.reset_tokens_s: float = 0.0
        self.last_updated: float = 0.0

    def update_from_headers(self, headers: httpx.Headers | dict[str, str]) -> None:
        def _get(key: str) -> str:
            for k, v in headers.items():
                if k.lower() == key:
                    return str(v)
            return ""

        rem_t = _get("x-ratelimit-remaining-tokens")
        lim_t = _get("x-ratelimit-limit-tokens")
        rem_r = _get("x-ratelimit-remaining-requests")
        rst_t = _get("x-ratelimit-reset-tokens")
        if rem_t.isdigit():
            self.remaining_tokens = int(rem_t)
        if lim_t.isdigit():
            self.limit_tokens = int(lim_t)
        if rem_r.isdigit():
            self.remaining_requests = int(rem_r)
        if rst_t:
            self.reset_tokens_s = _parse_duration_s(rst_t)
        self.last_updated = time.monotonic()

    def recommended_wait_s(self, needed_tokens: int = 1100) -> float:
        if self.remaining_tokens is None:
            return 0.0
        elapsed = max(0.0, time.monotonic() - self.last_updated)
        if self.remaining_tokens >= needed_tokens:
            return 0.0
        return max(0.0, self.reset_tokens_s - elapsed + 0.6)


def _parse_duration_s(s: str) -> float:
    total = 0.0
    num = ""
    i = 0
    while i < len(s):
        ch = s[i]
        if ch.isdigit() or ch == ".":
            num += ch
            i += 1
        elif ch == "m" and i + 1 < len(s) and s[i + 1] == "s":
            total += float(num or 0) / 1000.0
            num = ""
            i += 2
        elif ch == "h":
            total += float(num or 0) * 3600.0
            num = ""
            i += 1
        elif ch == "m":
            total += float(num or 0) * 60.0
            num = ""
            i += 1
        elif ch == "s":
            total += float(num or 0)
            num = ""
            i += 1
        else:
            i += 1
    return total


def _make_socket_options(tcp_nodelay: bool) -> list[tuple[int, int, int]]:
    if not tcp_nodelay:
        return []
    return [(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)]


class UnifiedVLMClient:
    """Async VLM client supporting both cold R0 baseline and warm persistent HTTP/2 R1-R7."""

    def __init__(self, provider_cfg: ProviderConfig, ablation: AblationConfig) -> None:
        self.provider_cfg = provider_cfg
        self.ablation = ablation
        self.rate_limits = RateLimitState()
        self._client: httpx.AsyncClient | None = None
        self._pool_dirty: bool = False
        self._action_history: list[str] = []  # compact text-only history (old screenshots pruned!)

    async def start(self) -> None:
        if self.ablation.persistent_http2 and self._client is None:
            # Empirically on Cloudflare api.groq.com, persistent HTTP/1.1 + TCP_NODELAY is 4-7x faster
            # than Python h2 HTTP/2 (154-456ms vs 815-1367ms); Isoquant/Gemini keep HTTP/2 with _pool_dirty recovery.
            use_h2 = (
                self.provider_cfg.provider not in ("mock", "groq")
                and not self.ablation.extra.get("force_http1", False)
            )
            transport = httpx.AsyncHTTPTransport(
                http2=use_h2,
                retries=0,
                socket_options=_make_socket_options(self.ablation.tcp_nodelay),
            )
            self._client = httpx.AsyncClient(
                transport=transport,
                timeout=httpx.Timeout(self.provider_cfg.timeout_s, connect=10.0),
                limits=httpx.Limits(max_connections=8, max_keepalive_connections=4, keepalive_expiry=120.0),
            )

    async def _ensure_healthy_client(self) -> None:
        if not self.ablation.persistent_http2:
            return
        if self._pool_dirty:
            await self.close()
            self._pool_dirty = False
            await self.start()
        elif self._client is None:
            await self.start()

    async def close(self) -> None:
        if self._client is not None:
            try:
                await self._client.aclose()
            except Exception:
                pass
            self._client = None

    def record_action_text(self, line: str) -> None:
        self._action_history.append(line)
        if len(self._action_history) > 8:
            self._action_history = self._action_history[-8:]

    def clear_history(self) -> None:
        self._action_history.clear()

    def _build_headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json", "User-Agent": "seabed/1.0"}
        key = self.provider_cfg.get_api_key()
        if self.provider_cfg.provider != "gemini" and key:
            headers["Authorization"] = f"Bearer {key}"
        return headers

    def _gemini_url(self, stream: bool) -> str:
        base = self.provider_cfg.resolved_base_url()
        model = self.provider_cfg.resolved_model()
        key = self.provider_cfg.get_api_key()
        if stream:
            return f"{base}/models/{model}:streamGenerateContent?alt=sse&key={key}"
        return f"{base}/models/{model}:generateContent?key={key}"

    def _build_gemini_body(self, instruction: str, image_b64: str, image_mime: str, system_prompt: str | None = None) -> dict[str, Any]:
        # Static byte-identical prefix FIRST (never inject timestamps/UUIDs here!)
        contents: list[dict[str, Any]] = []
        if self.ablation.static_prefix_cache and self._action_history:
            contents.append({
                "role": "model",
                "parts": [{"text": "Recent actions:\n" + "\n".join(self._action_history)}],
            })
        contents.append({
            "role": "user",
            "parts": [
                {"text": instruction},
                {"inline_data": {"mime_type": image_mime, "data": image_b64}},
            ],
        })
        gen_cfg: dict[str, Any] = {
            "temperature": self.provider_cfg.temperature,
            "maxOutputTokens": self.ablation.max_tokens,
        }
        model = self.provider_cfg.resolved_model()
        if "2.5" in model:
            gen_cfg["thinkingConfig"] = {"thinkingBudget": 0}
        elif self.provider_cfg.thinking_level:
            gen_cfg["thinkingConfig"] = {"thinkingLevel": self.provider_cfg.thinking_level}
        if self.ablation.media_resolution and self.ablation.media_resolution != "MEDIA_RESOLUTION_UNSPECIFIED":
            gen_cfg["mediaResolution"] = self.ablation.media_resolution
        return {
            "system_instruction": {"parts": [{"text": system_prompt if system_prompt is not None else self.ablation.system_prompt}]},
            "contents": contents,
            "generationConfig": gen_cfg,
        }

    def _build_openai_body(
        self,
        instruction: str,
        image_b64: str,
        image_mime: str,
        stream: bool,
        system_prompt: str | None = None,
    ) -> dict[str, Any]:
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": system_prompt if system_prompt is not None else self.ablation.system_prompt},
        ]
        if self.ablation.static_prefix_cache and self._action_history:
            messages.append({
                "role": "assistant",
                "content": "Recent actions:\n" + "\n".join(self._action_history),
            })
        messages.append({
            "role": "user",
            "content": [
                {"type": "text", "text": instruction},
                {"type": "image_url", "image_url": {"url": f"data:{image_mime};base64,{image_b64}"}},
            ],
        })
        body: dict[str, Any] = {
            "model": self.provider_cfg.resolved_model(),
            "temperature": self.provider_cfg.temperature,
            "max_tokens": self.ablation.max_tokens,
            "stream": stream,
            "messages": messages,
        }
        if self.provider_cfg.provider in ("groq", "isoquant"):
            body["reasoning_effort"] = default_reasoning_effort(
                self.provider_cfg.resolved_model(), self.provider_cfg.reasoning_effort
            )
        if self.provider_cfg.provider == "openrouter":
            body["provider"] = {"sort": "latency"}
        if self.provider_cfg.provider in ("openrouter", "isoquant", "mock") and stream:
            body["stream_options"] = {"include_usage": True}
        return body

    async def warmup(self) -> float:
        """Send a tiny 1-token text-only warmup to establish TLS/HTTP2 socket & warm provider path."""
        if not self.ablation.warmup:
            return 0.0
        await self.start()
        t0 = time.perf_counter_ns()
        assert self._client is not None
        if self.provider_cfg.provider == "mock":
            try:
                await self._client.get(f"{self.provider_cfg.resolved_base_url().removesuffix('/v1')}/health")
            except Exception:
                pass
            return round((time.perf_counter_ns() - t0) / 1_000_000.0, 3)

        headers = self._build_headers()
        if self.provider_cfg.provider == "gemini":
            url = self._gemini_url(stream=False)
            gen_cfg: dict[str, Any] = {"maxOutputTokens": 1, "temperature": 0}
            if "2.5" in self.provider_cfg.resolved_model():
                gen_cfg["thinkingConfig"] = {"thinkingBudget": 0}
            elif self.provider_cfg.thinking_level:
                gen_cfg["thinkingConfig"] = {"thinkingLevel": self.provider_cfg.thinking_level}
            body: dict[str, Any] = {"contents": [{"parts": [{"text": "ok"}]}], "generationConfig": gen_cfg}
        else:
            url = f"{self.provider_cfg.resolved_base_url()}/chat/completions"
            body = {
                "model": self.provider_cfg.resolved_model(),
                "max_tokens": 1,
                "temperature": 0,
                "messages": [{"role": "user", "content": "ok"}],
            }
            if self.provider_cfg.provider in ("groq", "isoquant"):
                body["reasoning_effort"] = self.provider_cfg.reasoning_effort
        try:
            resp = await self._client.post(url, headers=headers, json=body)
            self.rate_limits.update_from_headers(resp.headers)
        except Exception:
            pass
        return round((time.perf_counter_ns() - t0) / 1_000_000.0, 3)

    async def complete_once(
        self,
        instruction: str,
        image_b64: str,
        image_mime: str = "image/png",
    ) -> StreamMetrics:
        """Non-streaming single request (used by R0..R4 where full response is awaited)."""
        t0 = time.perf_counter_ns()
        metrics = StreamMetrics()
        await self._ensure_healthy_client()
        use_pool = self.ablation.persistent_http2 and self._client is not None
        client = self._client if use_pool else httpx.AsyncClient(
            http2=False,
            timeout=httpx.Timeout(self.provider_cfg.timeout_s, connect=5.0),
        )
        try:
            if self.provider_cfg.provider == "gemini":
                url = self._gemini_url(stream=False)
                body = self._build_gemini_body(instruction, image_b64, image_mime)
            else:
                url = f"{self.provider_cfg.resolved_base_url()}/chat/completions"
                body = self._build_openai_body(instruction, image_b64, image_mime, stream=False)

            resp = await client.post(url, headers=self._build_headers(), json=body)
            metrics.http_status = resp.status_code
            self.rate_limits.update_from_headers(resp.headers)
            metrics.rate_limit_headers = {k: v for k, v in resp.headers.items() if "ratelimit" in k.lower()}
            if resp.status_code != 200:
                metrics.raw_text = resp.text[:400]
                metrics.total_ms = round((time.perf_counter_ns() - t0) / 1_000_000.0, 3)
                metrics.ttft_ms = metrics.total_ms
                return metrics

            data = resp.json()
            metrics.total_ms = round((time.perf_counter_ns() - t0) / 1_000_000.0, 3)
            metrics.ttft_ms = metrics.total_ms
            if self.provider_cfg.provider == "gemini":
                metrics.raw_text = _extract_gemini_text(data)
                _populate_gemini_usage(metrics, data.get("usageMetadata") or {})
            else:
                metrics.raw_text = (data.get("choices") or [{}])[0].get("message", {}).get("content") or ""
                _populate_usage(metrics, data.get("usage") or {})
            return metrics
        finally:
            if not use_pool:
                await client.aclose()

    async def complete_text_fast(
        self,
        system_prompt: str,
        user_prompt: str,
        max_tokens: int = 80,
    ) -> StreamMetrics:
        """Ultra-fast text-only completion (no image payload!) on the warm persistent client."""
        t0 = time.perf_counter_ns()
        metrics = StreamMetrics()
        await self._ensure_healthy_client()
        use_pool = self.ablation.persistent_http2 and self._client is not None
        client = self._client if use_pool else httpx.AsyncClient(
            http2=False,
            timeout=httpx.Timeout(self.provider_cfg.timeout_s, connect=10.0),
        )
        try:
            for attempt in range(2):
                try:
                    if self.provider_cfg.provider == "gemini":
                        url = self._gemini_url(stream=False)
                        gen_cfg: dict[str, Any] = {
                            "temperature": 0.0,
                            "maxOutputTokens": max_tokens,
                        }
                        model = self.provider_cfg.resolved_model()
                        if "2.5" in model:
                            gen_cfg["thinkingConfig"] = {"thinkingBudget": 0}
                        elif self.provider_cfg.thinking_level:
                            gen_cfg["thinkingConfig"] = {"thinkingLevel": self.provider_cfg.thinking_level}
                        body: dict[str, Any] = {
                            "system_instruction": {"parts": [{"text": system_prompt}]},
                            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
                            "generationConfig": gen_cfg,
                        }
                    else:
                        url = f"{self.provider_cfg.resolved_base_url()}/chat/completions"
                        body = {
                            "model": self.provider_cfg.resolved_model(),
                            "temperature": 0.0,
                            "max_tokens": max_tokens,
                            "stream": False,
                            "messages": [
                                {"role": "system", "content": system_prompt},
                                {"role": "user", "content": user_prompt},
                            ],
                        }
                        if self.provider_cfg.provider in ("groq", "isoquant"):
                            body["reasoning_effort"] = self.provider_cfg.reasoning_effort
                        elif self.provider_cfg.provider == "openrouter":
                            body["provider"] = {"sort": "latency"}

                    resp = await client.post(url, headers=self._build_headers(), json=body)
                    metrics.http_status = resp.status_code
                    self.rate_limits.update_from_headers(resp.headers)
                    metrics.rate_limit_headers = {k: v for k, v in resp.headers.items() if "ratelimit" in k.lower()}
                    if resp.status_code != 200:
                        metrics.raw_text = resp.text[:400]
                        metrics.total_ms = round((time.perf_counter_ns() - t0) / 1_000_000.0, 3)
                        metrics.ttft_ms = metrics.total_ms
                        return metrics
                    data = resp.json()
                    metrics.total_ms = round((time.perf_counter_ns() - t0) / 1_000_000.0, 3)
                    metrics.ttft_ms = metrics.total_ms
                    if self.provider_cfg.provider == "gemini":
                        metrics.raw_text = _extract_gemini_text(data)
                        _populate_gemini_usage(metrics, data.get("usageMetadata") or {})
                    else:
                        metrics.raw_text = (data.get("choices") or [{}])[0].get("message", {}).get("content") or ""
                        _populate_usage(metrics, data.get("usage") or {})
                    return metrics
                except (
                    httpx.RemoteProtocolError,
                    httpx.ReadError,
                    httpx.WriteError,
                    httpx.PoolTimeout,
                    httpx.ConnectError,
                    ValueError,
                ):
                    if attempt == 0 and use_pool:
                        await self.close()
                        await self.start()
                        assert self._client is not None
                        client = self._client
                        continue
                    raise
            return metrics
        finally:
            if not use_pool:
                await client.aclose()

    async def stream_text_fast(
        self,
        system_prompt: str,
        user_prompt: str,
        metrics: StreamMetrics,
        max_tokens: int = 96,
    ) -> AsyncIterator[str]:
        """Incremental SSE streaming text-only request (no image payload!) over warm persistent client."""
        t0 = time.perf_counter_ns()
        await self._ensure_healthy_client()
        use_pool = self.ablation.persistent_http2 and self._client is not None
        client = self._client if use_pool else httpx.AsyncClient(
            http2=False,
            timeout=httpx.Timeout(self.provider_cfg.timeout_s, connect=10.0),
        )
        is_gemini = self.provider_cfg.provider == "gemini"
        if is_gemini:
            url = self._gemini_url(stream=True)
            gen_cfg: dict[str, Any] = {"temperature": 0.0, "maxOutputTokens": max_tokens}
            model = self.provider_cfg.resolved_model()
            if "2.5" in model:
                gen_cfg["thinkingConfig"] = {"thinkingBudget": 0}
            elif self.provider_cfg.thinking_level:
                gen_cfg["thinkingConfig"] = {"thinkingLevel": self.provider_cfg.thinking_level}
            body: dict[str, Any] = {
                "system_instruction": {"parts": [{"text": system_prompt}]},
                "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
                "generationConfig": gen_cfg,
            }
        else:
            model_name = self.provider_cfg.resolved_model()
            eff_max_tokens = max(max_tokens, 640) if "gpt-oss" in model_name.lower() else max_tokens
            url = f"{self.provider_cfg.resolved_base_url()}/chat/completions"
            body = {
                "model": model_name,
                "temperature": 0.0,
                "max_tokens": eff_max_tokens,
                "stream": True,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
            }
            if self.provider_cfg.provider in ("groq", "isoquant"):
                body["reasoning_effort"] = default_reasoning_effort(
                    model_name, self.provider_cfg.reasoning_effort
                )
            if self.provider_cfg.provider == "openrouter":
                body["provider"] = {"sort": "latency"}
            if self.provider_cfg.provider in ("openrouter", "isoquant", "mock"):
                body["stream_options"] = {"include_usage": True}

        try:
            for attempt in range(2):
                try:
                    async with client.stream("POST", url, headers=self._build_headers(), json=body) as resp:
                        metrics.http_status = resp.status_code
                        ra = resp.headers.get("retry-after", "")
                        if ra:
                            try:
                                metrics.retry_after_s = max(0.0, float(ra))
                            except ValueError:
                                metrics.retry_after_s = 0.0
                        self.rate_limits.update_from_headers(resp.headers)
                        metrics.rate_limit_headers = {k: v for k, v in resp.headers.items() if "ratelimit" in k.lower()}
                        if resp.status_code != 200:
                            err_body = await resp.aread()
                            metrics.raw_text = err_body.decode("utf-8", "ignore")[:400]
                            metrics.total_ms = round((time.perf_counter_ns() - t0) / 1_000_000.0, 3)
                            return

                        acc: list[str] = []
                        async for raw_line in resp.aiter_lines():
                            line = raw_line.strip()
                            if not line.startswith("data: "):
                                continue
                            payload_s = line[6:].strip()
                            if payload_s == "[DONE]":
                                break
                            try:
                                j = json.loads(payload_s)
                            except json.JSONDecodeError:
                                continue
                            if is_gemini:
                                if j.get("usageMetadata"):
                                    _populate_gemini_usage(metrics, j["usageMetadata"])
                                delta = _extract_gemini_text(j)
                            else:
                                usage = j.get("usage") or (j.get("x_groq") or {}).get("usage")
                                if usage:
                                    _populate_usage(metrics, usage)
                                delta = ((j.get("choices") or [{}])[0].get("delta") or {}).get("content") or ""
                            if delta:
                                if metrics.ttft_ms == 0.0:
                                    metrics.ttft_ms = round((time.perf_counter_ns() - t0) / 1_000_000.0, 3)
                                acc.append(delta)
                                yield delta
                        metrics.raw_text = "".join(acc)
                    break
                except (
                    httpx.RemoteProtocolError,
                    httpx.ReadError,
                    httpx.WriteError,
                    httpx.PoolTimeout,
                    httpx.ConnectError,
                    ValueError,
                ):
                    if attempt == 0 and use_pool and metrics.ttft_ms == 0.0:
                        await self.close()
                        await self.start()
                        assert self._client is not None
                        client = self._client
                        continue
                    raise
        except asyncio.CancelledError:
            metrics.cancelled = True
            self._pool_dirty = True
            raise
        finally:
            metrics.total_ms = round((time.perf_counter_ns() - t0) / 1_000_000.0, 3)
            if not use_pool:
                await client.aclose()

    async def stream_chunks(
        self,
        instruction: str,
        image_b64: str,
        image_mime: str,
        metrics: StreamMetrics,
        system_prompt: str | None = None,
    ) -> AsyncIterator[str]:
        """Yield incremental text deltas from SSE stream; safely closes stream on cancellation."""
        t0 = time.perf_counter_ns()
        await self._ensure_healthy_client()
        use_pool = self.ablation.persistent_http2 and self._client is not None
        client = self._client if use_pool else httpx.AsyncClient(
            http2=False,
            timeout=httpx.Timeout(self.provider_cfg.timeout_s, connect=5.0),
        )
        is_gemini = self.provider_cfg.provider == "gemini"
        if is_gemini:
            url = self._gemini_url(stream=True)
            body = self._build_gemini_body(instruction, image_b64, image_mime, system_prompt=system_prompt)
        else:
            url = f"{self.provider_cfg.resolved_base_url()}/chat/completions"
            body = self._build_openai_body(instruction, image_b64, image_mime, stream=True, system_prompt=system_prompt)

        resp: httpx.Response | None = None
        try:
            for attempt in range(2):
                try:
                    async with client.stream("POST", url, headers=self._build_headers(), json=body) as resp:
                        metrics.http_status = resp.status_code
                        ra = resp.headers.get("retry-after", "")
                        if ra:
                            try:
                                metrics.retry_after_s = max(0.0, float(ra))
                            except ValueError:
                                metrics.retry_after_s = 0.0
                        self.rate_limits.update_from_headers(resp.headers)
                        metrics.rate_limit_headers = {k: v for k, v in resp.headers.items() if "ratelimit" in k.lower()}
                        if resp.status_code != 200:
                            err_body = await resp.aread()
                            metrics.raw_text = err_body.decode("utf-8", "ignore")[:400]
                            metrics.total_ms = round((time.perf_counter_ns() - t0) / 1_000_000.0, 3)
                            return

                        acc: list[str] = []
                        async for raw_line in resp.aiter_lines():
                            line = raw_line.strip()
                            if not line.startswith("data: "):
                                continue
                            payload_s = line[6:].strip()
                            if payload_s == "[DONE]":
                                break
                            try:
                                j = json.loads(payload_s)
                            except json.JSONDecodeError:
                                continue
                            if is_gemini:
                                if j.get("usageMetadata"):
                                    _populate_gemini_usage(metrics, j["usageMetadata"])
                                delta = _extract_gemini_text(j)
                            else:
                                usage = j.get("usage") or (j.get("x_groq") or {}).get("usage")
                                if usage:
                                    _populate_usage(metrics, usage)
                                delta = ((j.get("choices") or [{}])[0].get("delta") or {}).get("content") or ""
                            if delta:
                                if metrics.ttft_ms == 0.0:
                                    metrics.ttft_ms = round((time.perf_counter_ns() - t0) / 1_000_000.0, 3)
                                acc.append(delta)
                                yield delta
                        metrics.raw_text = "".join(acc)
                    break
                except (
                    httpx.RemoteProtocolError,
                    httpx.ReadError,
                    httpx.WriteError,
                    httpx.PoolTimeout,
                    httpx.ConnectError,
                    ValueError,
                ):
                    if attempt == 0 and use_pool and metrics.ttft_ms == 0.0:
                        # Recover cleanly if a previous barge-in left the socket/semaphore dirty
                        await self.close()
                        await self.start()
                        assert self._client is not None
                        client = self._client
                        continue
                    raise
        except asyncio.CancelledError:
            metrics.cancelled = True
            self._pool_dirty = True
            raise
        finally:
            metrics.total_ms = round((time.perf_counter_ns() - t0) / 1_000_000.0, 3)
            if not use_pool:
                await client.aclose()


def _extract_gemini_text(payload: dict[str, Any]) -> str:
    parts = (((payload.get("candidates") or [{}])[0]).get("content") or {}).get("parts") or []
    return "".join(str(p.get("text") or "") for p in parts if not p.get("thought"))


def _populate_gemini_usage(metrics: StreamMetrics, u: dict[str, Any]) -> None:
    metrics.prompt_tokens = int(u.get("promptTokenCount", metrics.prompt_tokens) or 0)
    metrics.completion_tokens = int(u.get("candidatesTokenCount", metrics.completion_tokens) or 0)
    metrics.cached_tokens = int(u.get("cachedContentTokenCount", metrics.cached_tokens) or 0)
    metrics.thoughts_tokens = int(u.get("thoughtsTokenCount", metrics.thoughts_tokens) or 0)


def _populate_usage(metrics: StreamMetrics, usage: dict[str, Any]) -> None:
    metrics.prompt_tokens = int(usage.get("prompt_tokens", metrics.prompt_tokens) or 0)
    metrics.completion_tokens = int(usage.get("completion_tokens", metrics.completion_tokens) or 0)
    ptd = usage.get("prompt_tokens_details") or {}
    metrics.cached_tokens = int(ptd.get("cached_tokens", metrics.cached_tokens) or 0)
    ctd = usage.get("completion_tokens_details") or {}
    metrics.thoughts_tokens = int(ctd.get("reasoning_tokens", metrics.thoughts_tokens) or 0)
    if "queue_time" in usage:
        metrics.provider_queue_ms = round(float(usage["queue_time"]) * 1000.0, 3)
    if "prompt_time" in usage:
        metrics.provider_prompt_ms = round(float(usage["prompt_time"]) * 1000.0, 3)
    if "completion_time" in usage:
        metrics.provider_completion_ms = round(float(usage["completion_time"]) * 1000.0, 3)
