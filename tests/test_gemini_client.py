"""Unit tests for native Gemini payload formatting, SSE parsing, and usageMetadata extraction."""

from __future__ import annotations

from src.config import AblationConfig, ProviderConfig
from src.llm_client import StreamMetrics, UnifiedVLMClient, _extract_gemini_text, _populate_gemini_usage


def test_gemini_body_includes_media_resolution_in_r3_plus() -> None:
    pc = ProviderConfig(provider="gemini", model="gemini-3.5-flash-lite")
    c0 = UnifiedVLMClient(pc, AblationConfig.for_rung("R0"))
    b0 = c0._build_gemini_body("Click deploy", "AAAA", "image/png")
    assert "mediaResolution" not in b0["generationConfig"]
    assert b0["generationConfig"]["thinkingConfig"] == {"thinkingLevel": "MINIMAL"}

    c7 = UnifiedVLMClient(pc, AblationConfig.for_rung("R7"))
    b7 = c7._build_gemini_body("Click deploy", "BBBB", "image/jpeg")
    assert b7["generationConfig"]["mediaResolution"] == "MEDIA_RESOLUTION_LOW"
    assert b7["generationConfig"]["thinkingConfig"] == {"thinkingLevel": "MINIMAL"}
    assert "DSL" in b7["system_instruction"]["parts"][0]["text"]


def test_gemini_text_and_usage_extraction() -> None:
    chunk = {
        "candidates": [{"content": {"parts": [{"text": "thinking...", "thought": True}, {"text": "C 325 521 Deploy\n"}]}}],
        "usageMetadata": {"promptTokenCount": 312, "candidatesTokenCount": 14, "cachedContentTokenCount": 128, "thoughtsTokenCount": 0},
    }
    assert _extract_gemini_text(chunk) == "C 325 521 Deploy\n"
    m = StreamMetrics()
    _populate_gemini_usage(m, chunk["usageMetadata"])
    assert m.prompt_tokens == 312
    assert m.completion_tokens == 14
    assert m.cached_tokens == 128
    assert m.thoughts_tokens == 0
