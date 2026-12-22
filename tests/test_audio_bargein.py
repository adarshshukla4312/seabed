"""Unit tests for Silero VAD gate and intent divergence / barge-in detection."""

from __future__ import annotations

from pathlib import Path

from src.audio_bargein import (
    SileroVADGate,
    extract_canonical_intent,
    has_actionable_prefix,
    intents_conflict,
    iter_audio_chunks,
    load_pcm16_wav,
)


def test_intent_divergence_and_speculative_prefix() -> None:
    assert has_actionable_prefix("Click the blue button") is True
    assert has_actionable_prefix("uh um") is False
    assert intents_conflict("Click the blue button", "Click the blue button wait cancel click green") is True
    assert intents_conflict("Click the deploy app button", "Click the deploy app button please") is False
    assert "green" in extract_canonical_intent("Click blue wait, cancel, click the green button")


def test_silero_vad_triggers_on_speech_and_stays_silent_on_noise() -> None:
    vad = SileroVADGate(threshold=0.5, debounce_chunks=2)
    sil_path = Path("benchmark/replay_audio/silence_5s.wav")
    if sil_path.exists():
        sil, _ = load_pcm16_wav(sil_path)
        starts = 0
        for ch in iter_audio_chunks(sil[:16000]):
            _, _, edge = vad.process_chunk(ch)
            if edge == "start":
                starts += 1
        assert starts == 0

    vad.reset()
    sp_path = Path("benchmark/replay_audio/s1_click_deploy.wav")
    if sp_path.exists():
        sp, _ = load_pcm16_wav(sp_path)
        saw_start = False
        for ch in iter_audio_chunks(sp):
            _, _, edge = vad.process_chunk(ch)
            if edge == "start":
                saw_start = True
                break
        assert saw_start is True
        assert sum(vad.chunk_times_ms) / len(vad.chunk_times_ms) < 5.0
