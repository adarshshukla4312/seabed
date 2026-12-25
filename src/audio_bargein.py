"""Real local Silero VAD + Moonshine v2 Streaming STT + monotonic ui_epoch barge-in fence.

Solves Problem 3 (mid-sentence instruction changes):
- Debounced Silero VAD speech onset (2 x 32ms chunks = 64ms) rejects mouse clicks/coughs
- Moonshine v2 streaming ONNX CPU STT produces interim partial transcripts with 0ms network RTT
- Any barge-in / correction ("wait", "cancel", "no", or target revision) atomically bumps ui_epoch,
  cancels in-flight inference HTTP/2 stream, drains action_queue, and records cancel latency in ms
- Speculative inference commit gate holds physical execution until final transcript matches
"""

from __future__ import annotations

import asyncio
import json
import re
import threading
import time
import wave
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterator

import numpy as np

from src.config import VAD_DEBOUNCE_CHUNKS

SAMPLE_RATE = 16000
VAD_CHUNK_SAMPLES = 512  # 32ms @ 16kHz

_CORRECTION_TOKENS = {"wait", "cancel", "stop", "no", "sorry", "actually", "nevermind", "hold", "instead"}
_TARGET_COLORS = {"blue", "green", "red", "yellow", "submit", "deploy", "cancel", "settings", "logs", "input"}


def load_pcm16_wav(path: str | Path) -> tuple[np.ndarray, int]:
    """Load a mono 16-bit PCM WAV into float32 array in [-1, 1]."""
    with wave.open(str(path), "rb") as w:
        sr = w.getframerate()
        nch = w.getnchannels()
        frames = w.readframes(w.getnframes())
    arr = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
    if nch > 1:
        arr = arr.reshape(-1, nch).mean(axis=1)
    return arr, sr


def iter_audio_chunks(audio: np.ndarray, chunk_samples: int = VAD_CHUNK_SAMPLES) -> Iterator[np.ndarray]:
    for i in range(0, len(audio), chunk_samples):
        chunk = audio[i : i + chunk_samples]
        if len(chunk) < chunk_samples:
            padded = np.zeros(chunk_samples, dtype=np.float32)
            padded[: len(chunk)] = chunk
            yield padded
        else:
            yield chunk


def extract_canonical_intent(text: str) -> str:
    """Normalize speech transcript to detect barge-in divergence and final intent."""
    low = re.sub(r"[^a-z0-9\s]", " ", text.lower()).strip()
    words = [w for w in low.split() if w]
    if not words:
        return ""
    # If a correction cue appears ("wait, cancel, click green"), keep clause after last correction
    last_corr = -1
    for i, w in enumerate(words):
        if w in _CORRECTION_TOKENS:
            last_corr = i
    tail = words[last_corr + 1 :] if last_corr >= 0 else words
    return " ".join(tail) if tail else " ".join(words)


def intents_conflict(speculative_text: str, final_text: str) -> bool:
    """Return True if the final spoken intent diverges from what speculative inference targeted."""
    s_norm = extract_canonical_intent(speculative_text)
    f_norm = extract_canonical_intent(final_text)
    if not s_norm or not f_norm:
        return bool(s_norm != f_norm)
    s_words = set(s_norm.split())
    f_words = set(f_norm.split())
    # Hard conflict if explicit target color/button switched
    s_targets = s_words & _TARGET_COLORS
    f_targets = f_words & _TARGET_COLORS
    if s_targets and f_targets and s_targets != f_targets:
        return True
    # Conflict if any correction word appeared after speculative dispatch
    if any(w in _CORRECTION_TOKENS for w in final_text.lower().split()) and s_targets != f_targets:
        return True
    return False


def has_actionable_prefix(text: str) -> bool:
    """True when an interim transcript names an action verb + target (safe to speculate)."""
    words = set(re.sub(r"[^a-z0-9\s]", " ", text.lower()).split())
    has_verb = bool(words & {"click", "press", "tap", "type", "open", "scroll", "select"})
    has_target = bool(words & (_TARGET_COLORS | {"button", "app", "workspace", "field", "box", "tab"}))
    return has_verb and has_target


@dataclass
class SpeechEvent:
    kind: str  # "vad_start" | "partial" | "correction" | "final" | "vad_end"
    text: str
    ts_mono_ns: int
    vad_prob: float = 0.0
    latency_ms: float = 0.0


class SileroVADGate:
    """Low-latency ONNX Silero VAD chunk gate (~0.35ms per 32ms chunk on CPU)."""

    def __init__(self, threshold: float = 0.5, debounce_chunks: int = VAD_DEBOUNCE_CHUNKS) -> None:
        self.threshold = threshold
        self.debounce_chunks = debounce_chunks
        self._model = None
        self._torch = None
        self._consec_speech = 0
        self._consec_silence = 0
        self.in_speech = False
        self.chunk_times_ms: list[float] = []

    def load(self) -> None:
        if self._model is not None:
            return
        import torch
        from silero_vad import load_silero_vad

        self._torch = torch
        self._model = load_silero_vad(onnx=True)

    def reset(self) -> None:
        self._consec_speech = 0
        self._consec_silence = 0
        self.in_speech = False
        if self._model is not None and hasattr(self._model, "reset_states"):
            self._model.reset_states()

    def process_chunk(self, chunk_f32: np.ndarray) -> tuple[bool, float, str]:
        """Process 512 float32 samples (32ms). Returns (is_speech, prob, edge)."""
        self.load()
        assert self._model is not None and self._torch is not None
        t0 = time.perf_counter_ns()
        tensor = self._torch.from_numpy(chunk_f32.astype(np.float32, copy=False))
        prob = float(self._model(tensor, SAMPLE_RATE).item())
        self.chunk_times_ms.append(round((time.perf_counter_ns() - t0) / 1_000_000.0, 3))

        edge = ""
        if prob >= self.threshold:
            self._consec_speech += 1
            self._consec_silence = 0
            if not self.in_speech and self._consec_speech >= self.debounce_chunks:
                self.in_speech = True
                edge = "start"
        else:
            self._consec_silence += 1
            self._consec_speech = 0
            if self.in_speech and self._consec_silence >= 10:  # ~320ms silence ends utterance
                self.in_speech = False
                edge = "end"
        return self.in_speech, round(prob, 4), edge


class SileroOnnxScorer:
    """Pure onnxruntime + NumPy Silero VAD scorer (~0.37ms per 32ms chunk on CPU, zero torch)."""

    MODEL_URL = "https://raw.githubusercontent.com/snakers4/silero-vad/master/src/silero_vad/data/silero_vad.onnx"
    DEFAULT_PATH = Path(".cache/models/silero_vad.onnx")

    def __init__(self, model_path: str | Path | None = None, auto_download: bool = False) -> None:
        self.model_path = Path(model_path) if model_path is not None else self.DEFAULT_PATH
        self.auto_download = bool(auto_download)
        self._sess: Any = None
        self._state: np.ndarray = np.zeros((2, 1, 128), dtype=np.float32)
        self._ctx: np.ndarray = np.zeros((1, 64), dtype=np.float32)
        self._sr: np.ndarray = np.array(SAMPLE_RATE, dtype=np.int64)
        self.available: bool = False

    def load(self) -> bool:
        if self._sess is not None:
            return True
        if not self.model_path.exists():
            if not self.auto_download:
                return False
            try:
                import httpx

                self.model_path.parent.mkdir(parents=True, exist_ok=True)
                with httpx.stream("GET", self.MODEL_URL, timeout=20.0, follow_redirects=True) as resp:
                    resp.raise_for_status()
                    tmp = self.model_path.with_suffix(".tmp")
                    with tmp.open("wb") as f:
                        for chunk in resp.iter_bytes():
                            f.write(chunk)
                    tmp.replace(self.model_path)
            except Exception:
                return False
        try:
            import onnxruntime as ort

            opts = ort.SessionOptions()
            opts.inter_op_num_threads = 1
            opts.intra_op_num_threads = 1
            self._sess = ort.InferenceSession(
                str(self.model_path),
                providers=["CPUExecutionProvider"],
                sess_options=opts,
            )
            self.reset()
            self.available = True
            return True
        except Exception:
            self._sess = None
            self.available = False
            return False

    def reset(self) -> None:
        self._state = np.zeros((2, 1, 128), dtype=np.float32)
        self._ctx = np.zeros((1, 64), dtype=np.float32)

    def score(self, chunk_f32: np.ndarray) -> float:
        if not self.available and not self.load():
            return -1.0
        assert self._sess is not None
        x = chunk_f32.astype(np.float32, copy=False).reshape(-1)
        if x.size != VAD_CHUNK_SAMPLES:
            if x.size < VAD_CHUNK_SAMPLES:
                x = np.pad(x, (0, VAD_CHUNK_SAMPLES - x.size))
            else:
                x = x[:VAD_CHUNK_SAMPLES]
        inp = np.concatenate([self._ctx, x[None, :]], axis=1).astype(np.float32, copy=False)
        out, self._state = self._sess.run(None, {"input": inp, "state": self._state, "sr": self._sr})
        self._ctx = inp[:, -64:]
        return float(out[0, 0])


class EnergyVADGate:
    """Spectral speech-band + adaptive hysteresis VAD with sample-clock timing and 2-tier barge-in.

    Pure-NumPy DSP (~0.04ms per 32ms chunk on CPU, zero external downloads):
    - Measures RMS, noise floor, and hysteresis in the 250-3400Hz speech band (ignores <220Hz hum/rumble/bumps)
    - Rejects broadband flat noise (fans), HF hiss (>3800Hz), and impulsive clicks (high flatness + crest factor)
    - Tracks true audio-sample clock for exact speech_dur_ms and vad_endpoint_ms regardless of OS scheduling jitter
    - Enforces minimum utterance duration/voiced frames at edge=="end" so short pops never hit STT/LLM
    - Separates idle onset (debounce_chunks) from active-command barge-in (higher SNR + bargein_chunks)
    """

    def __init__(
        self,
        threshold: float = 0.004,
        debounce_chunks: int = max(3, VAD_DEBOUNCE_CHUNKS),  # >=96ms onset rejects clicks/pops
        silence_chunks: int = 16,  # ~512ms natural pause tolerance avoids mid-sentence cutoffs
        sample_rate: int = SAMPLE_RATE,
        bargein_chunks: int = 9,  # ~288ms sustained voiced speech required to barge into active command
        bargein_snr_mult: float = 5.5,
        bargein_min_thresh: float = 0.0,
        bargein_speech_ratio: float = 0.55,  # speaker-relative EMA multiplier blocks quiet mutters
        min_speech_ms: float = 250.0,
        min_voiced_chunks: int = 6,
        echo_guard_ms: float = 220.0,
        use_silero: bool = False,
        silero_model_path: str | Path | None = None,
        silero_auto_download: bool = False,
    ) -> None:
        self.min_threshold = float(threshold)
        self.debounce_chunks = max(1, int(debounce_chunks))
        self.silence_chunks = max(2, int(silence_chunks))
        self.sample_rate = int(sample_rate)
        self.bargein_chunks = max(self.debounce_chunks, int(bargein_chunks))
        self.bargein_snr_mult = float(bargein_snr_mult)
        self._bargein_min_thresh = float(bargein_min_thresh) if bargein_min_thresh > 0 else max(self.min_threshold * 1.8, 0.0072)
        self.bargein_speech_ratio = max(0.0, float(bargein_speech_ratio))
        self.min_speech_ms = float(min_speech_ms)
        self.min_voiced_chunks = max(1, int(min_voiced_chunks))
        self.echo_guard_ms = max(0.0, float(echo_guard_ms))

        self._noise_floor = max(0.00025, self.min_threshold * 0.25)
        self._speech_rms_ema: float = 0.0
        self._consec_speech = 0
        self._consec_silence = 0
        self.dynamic_silence_chunks: int | None = None
        self._bargein_win: deque[int] = deque(maxlen=self.bargein_chunks + 4)
        self.bargein_fired = False
        self.in_speech = False
        self._echo_guard_until_ns = 0

        # Sample clock (exact audio time) + wall clock (for latency telemetry)
        self._sample_idx = 0
        self._last_chunk_samples = VAD_CHUNK_SAMPLES
        self._onset_start_sample = 0
        self._onset_start_wall_ns = 0
        self.speech_start_sample = 0
        self.last_speech_sample = 0
        self.speech_start_ns: int = 0
        self.last_speech_ns: int = 0

        # Current utterance stats
        self._utt_voiced_chunks = 0
        self._utt_total_chunks = 0
        self._utt_sb_rms: list[float] = []
        self._utt_sb_ratios: list[float] = []
        self._utt_sb_flats: list[float] = []
        self._utt_zcrs: list[float] = []
        self._utt_silero_probs: list[float] = []
        self._silero: SileroOnnxScorer | None = (
            SileroOnnxScorer(model_path=silero_model_path, auto_download=silero_auto_download)
            if use_silero
            else None
        )
        if self._silero is not None:
            if not self._silero.load():
                self._silero = None

        # Saved stats for the most recently ended utterance
        self.last_utterance_dur_ms: float = 0.0
        self.last_utterance_endpoint_ms: float = 0.0
        self.last_utterance_wall_endpoint_ms: float = 0.0
        self.last_utterance_voiced_chunks: int = 0
        self.last_utterance_bargein: bool = False
        self.last_utterance_metrics: dict[str, Any] = {}
        self.chunk_times_ms: list[float] = []

        # Cached spectral masks for 512-sample chunks
        self._win_cache: dict[int, tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, float]] = {}
        self._get_spectral_params(VAD_CHUNK_SAMPLES)

    @property
    def current_voiced_chunks(self) -> int:
        return self._utt_voiced_chunks

    def _get_spectral_params(self, n: int) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, float]:
        cached = self._win_cache.get(n)
        if cached is not None:
            return cached
        win = np.hanning(n).astype(np.float32)
        freqs = np.fft.rfftfreq(n, 1.0 / self.sample_rate)
        low_m = (freqs >= 50.0) & (freqs < 220.0)
        sb_m = (freqs >= 250.0) & (freqs <= 3400.0)
        hi_m = (freqs >= 3800.0) & (freqs <= 7800.0)
        scale = float(2.0 / (max(1, n) * max(1e-12, float(np.sum(win ** 2)))))
        params = (win, low_m, sb_m, hi_m, scale)
        self._win_cache[n] = params
        return params

    def _extract_features(self, chunk_f32: np.ndarray) -> tuple[float, float, float, float, float, float, float]:
        x = chunk_f32.astype(np.float32, copy=False)
        n = x.size
        if n < 16:
            return 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0
        rms = float(np.sqrt(np.mean(x ** 2)))
        peak = float(np.max(np.abs(x)))
        crest = peak / (rms + 1e-9)
        zcr = float(np.mean(x[:-1] * x[1:] < 0.0))

        win, low_m, sb_m, hi_m, scale = self._get_spectral_params(n)
        mag2 = np.abs(np.fft.rfft(x * win)) ** 2
        e_low = float(np.sum(mag2[low_m])) * scale
        e_sb = float(np.sum(mag2[sb_m])) * scale
        e_hi = float(np.sum(mag2[hi_m])) * scale
        sb_rms = float(np.sqrt(max(0.0, e_sb)))
        tot = e_low + e_sb + e_hi + 1e-12
        sb_ratio = e_sb / tot
        hf_ratio = e_hi / (e_sb + e_hi + 1e-12)
        sb_bins = mag2[sb_m]
        if sb_bins.size > 0:
            sb_pos = sb_bins + 1e-12
            mean_p = float(np.mean(sb_pos))
            sb_flat = float(np.exp(np.mean(np.log(sb_pos))) / max(1e-12, mean_p))
            sb_flat = min(1.0, max(0.0, sb_flat))
        else:
            sb_flat = 1.0
        return rms, sb_rms, sb_ratio, hf_ratio, sb_flat, zcr, crest

    def thresholds(self) -> tuple[float, float, float]:
        # Mild speaker-relative onset floor (capped at 0.015) rejects faint 0.003-0.010 background chatter
        # once real commands (typically 0.030-0.085) calibrate the speaker EMA.
        sp_floor = min(0.015, self._speech_rms_ema * 0.28) if self._speech_rms_ema > 0.0 else 0.0
        start_thresh = max(self.min_threshold, self._noise_floor * 4.0, sp_floor)
        # Keep threshold tracks start_thresh so distant room voices cannot hold the gate open after user finishes.
        keep_thresh = max(self.min_threshold * 0.65, self._noise_floor * 2.4, start_thresh * 0.55)
        bargein_thresh = max(
            self._bargein_min_thresh,
            self._noise_floor * self.bargein_snr_mult,
            self._speech_rms_ema * self.bargein_speech_ratio,
        )
        return start_thresh, keep_thresh, bargein_thresh

    def record_accepted_utterance(self, mean_sb_rms: float | None = None) -> float:
        """Update speaker-relative active speech EMA only from confirmed non-ignored commands."""
        raw = self.last_utterance_metrics.get("mean_sb_rms", 0.0) if mean_sb_rms is None else float(mean_sb_rms)
        if raw <= self.min_threshold * 1.5:
            return self._speech_rms_ema
        val = min(raw, 0.35)
        if self._speech_rms_ema <= 0.0:
            self._speech_rms_ema = val
        else:
            self._speech_rms_ema = 0.70 * self._speech_rms_ema + 0.30 * val
        return self._speech_rms_ema

    def mark_action_done(self, guard_ms: float | None = None) -> None:
        ms = self.echo_guard_ms if guard_ms is None else max(0.0, float(guard_ms))
        if ms > 0:
            self._echo_guard_until_ns = time.perf_counter_ns() + int(ms * 1_000_000.0)

    def in_echo_guard(self, now_ns: int | None = None) -> bool:
        if self._echo_guard_until_ns <= 0:
            return False
        ref = now_ns if now_ns is not None else time.perf_counter_ns()
        return ref < self._echo_guard_until_ns

    def reset(self) -> None:
        self._consec_speech = 0
        self._consec_silence = 0
        self.dynamic_silence_chunks = None
        self._bargein_win.clear()
        self.bargein_fired = False
        self.in_speech = False
        self.speech_start_sample = 0
        self.last_speech_sample = 0
        self.speech_start_ns = 0
        self.last_speech_ns = 0
        self._utt_voiced_chunks = 0
        self._utt_total_chunks = 0
        self._utt_sb_rms.clear()
        self._utt_sb_ratios.clear()
        self._utt_sb_flats.clear()
        self._utt_zcrs.clear()
        self._utt_silero_probs.clear()
        if self._silero is not None:
            self._silero.reset()

    def trailing_silence_ms(self) -> float:
        if not self.in_speech:
            return 0.0
        chunk_ms = self._last_chunk_samples * 1000.0 / max(1, self.sample_rate)
        return self._consec_silence * chunk_ms

    def is_last_utterance_valid(self) -> bool:
        m = self.last_utterance_metrics or {}
        mean_sb = float(m.get("mean_sb_rms", 0.0) or 0.0)
        max_sb = float(m.get("max_sb_rms", 0.0) or 0.0)
        start_th = float(m.get("start_thresh", self.min_threshold) or self.min_threshold)
        noise_fl = float(m.get("noise_floor", self._noise_floor) or self._noise_floor)
        sb_ratio = float(m.get("median_sb_ratio", 0.0) or 0.0)
        sb_flat = float(m.get("median_sb_flat", 1.0) or 1.0)
        sil_max = float(m.get("silero_max_prob", 0.0) or 0.0)
        sil_voiced = int(m.get("silero_voiced_chunks", 0) or 0)
        # When Silero ONNX confirms real human speech across >=8 frames (~256ms), require near-field
        # proximity relative to noise floor & calibrated speaker EMA so distant room voices are rejected
        # while low-gain headsets (before EMA warms up) still pass cleanly.
        ema = float(m.get("speech_rms_ema", 0.0) or 0.0)
        if ema > 0.0:
            ema_floor = min(0.018, ema * 0.50)
            sil_near_floor = max(start_th, noise_fl * 4.0, ema_floor)
            near_field_ok = (mean_sb >= sil_near_floor) or (
                max_sb >= max(0.040, ema * 1.15) and mean_sb >= max(self.min_threshold, noise_fl * 3.0)
            )
        else:
            sil_near_floor = max(start_th, noise_fl * 4.0)
            near_field_ok = mean_sb >= sil_near_floor or max_sb >= 0.040
        if sil_max >= 0.85 and sil_voiced >= 8 and self.last_utterance_dur_ms >= self.min_speech_ms and near_field_ok:
            return True
        # Allow sustained multi-word speech sitting cleanly above the room noise floor even at lower mic gain.
        sustained_clear_speech = (
            self.last_utterance_dur_ms >= 1000.0
            and self.last_utterance_voiced_chunks >= 18
            and mean_sb >= max(start_th * 1.8, noise_fl * 8.0)
            and sb_ratio >= 0.55
            and sb_flat <= 0.08
        )
        # Reject short distant background room chatter before STT even before EMA warms up.
        if (mean_sb > 0.0 or max_sb > 0.0) and mean_sb < 0.018 and max_sb < 0.040 and not sustained_clear_speech:
            return False
        if (
            self.last_utterance_dur_ms >= self.min_speech_ms
            and self.last_utterance_voiced_chunks >= self.min_voiced_chunks
        ):
            return True
        # Rescue crisp, loud, clearly voiced monosyllables (e.g. "Yes", "No", "Stop", "Go")
        # whose active speech spans 160-249ms and sits far above ambient noise.
        ema = float(m.get("speech_rms_ema", 0.0) or 0.0)
        loud_floor = max(0.028, start_th * 2.0, ema * 0.50)
        return (
            self.last_utterance_dur_ms >= 160.0
            and self.last_utterance_voiced_chunks >= 5
            and mean_sb >= loud_floor
            and sb_ratio >= 0.60
            and sb_flat <= 0.12
        )

    def calibrate(self, chunks: list[np.ndarray]) -> float:
        if not chunks:
            start_thresh, _, _ = self.thresholds()
            return start_thresh
        sb_vals = [self._extract_features(c)[1] for c in chunks]
        self._noise_floor = max(0.00025, float(np.median(sb_vals)))
        start_thresh, _, _ = self.thresholds()
        return start_thresh

    def process_chunk(self, chunk_f32: np.ndarray, busy: bool = False, self_speaking: bool = False) -> tuple[bool, float, str]:
        t0 = time.perf_counter_ns()
        chunk_len = int(chunk_f32.size)
        self._last_chunk_samples = max(1, chunk_len)
        chunk_start_sample = self._sample_idx
        self._sample_idx += chunk_len
        chunk_end_sample = self._sample_idx

        _rms, sb_rms, sb_ratio, hf_ratio, sb_flat, zcr, crest = self._extract_features(chunk_f32)
        now_ns = time.perf_counter_ns()
        self.chunk_times_ms.append(round((now_ns - t0) / 1_000_000.0, 3))

        start_thresh, keep_thresh, bargein_thresh = self.thresholds()
        eff_start_thresh = max(start_thresh, bargein_thresh) if self_speaking else start_thresh
        onset_spec_ok = (
            sb_ratio >= 0.32
            and hf_ratio <= 0.45
            and sb_flat <= 0.35
            and 0.015 <= zcr <= 0.42
            and not (crest > 7.5 and sb_flat > 0.25)
        )
        keep_spec_ok = (
            sb_ratio >= 0.22
            and hf_ratio <= 0.60
            and sb_flat <= 0.42
            and 0.01 <= zcr <= 0.48
        )
        sil_prob = self._silero.score(chunk_f32) if self._silero is not None else -1.0
        guard_active = (not self.in_speech) and self.in_echo_guard(now_ns)
        if sil_prob >= 0.0:
            # Hybrid neural VAD + near-field energy gate: honors --vad-threshold, speaker-relative
            # start/keep floors, and self_speaking TTS gating so distant room voices neither trigger
            # phantom turns nor stretch real command tails to 10+ seconds.
            sil_onset_floor = max(eff_start_thresh, self._noise_floor * 3.0)
            sil_keep_floor = max(keep_thresh, self._noise_floor * 2.0)
            onset_active = (not guard_active) and sil_prob >= 0.50 and sb_rms >= sil_onset_floor
            keep_active = sil_prob >= 0.35 and sb_rms >= sil_keep_floor
            bargein_active = sil_prob >= 0.65 and sb_rms >= bargein_thresh
        else:
            onset_active = (not guard_active) and (sb_rms >= eff_start_thresh) and onset_spec_ok
            keep_active = (sb_rms >= keep_thresh) and keep_spec_ok
            bargein_active = (sb_rms >= bargein_thresh) and onset_spec_ok

        edge = ""
        if not self.in_speech:
            if onset_active:
                if self._consec_speech == 0:
                    self._onset_start_sample = chunk_start_sample
                    self._onset_start_wall_ns = now_ns
                    self._utt_voiced_chunks = 0
                    self._utt_total_chunks = 0
                    self._utt_sb_rms.clear()
                    self._utt_sb_ratios.clear()
                    self._utt_sb_flats.clear()
                    self._utt_zcrs.clear()
                    self._utt_silero_probs.clear()
                    self._bargein_win.clear()
                    self.bargein_fired = False
                self._consec_speech += 1
                self._consec_silence = 0
                self._utt_voiced_chunks += 1
                self._utt_total_chunks += 1
                self._utt_sb_rms.append(sb_rms)
                self._utt_sb_ratios.append(sb_ratio)
                self._utt_sb_flats.append(sb_flat)
                self._utt_zcrs.append(zcr)
                if sil_prob >= 0.0:
                    self._utt_silero_probs.append(sil_prob)
                self.last_speech_sample = chunk_end_sample
                self.last_speech_ns = now_ns
                self._bargein_win.append(1 if bargein_active else 0)
                if self._consec_speech >= self.debounce_chunks:
                    self.in_speech = True
                    self.speech_start_sample = self._onset_start_sample
                    self.speech_start_ns = self._onset_start_wall_ns
                    edge = "start"
            else:
                # Track ambient noise floor smoothly when idle:
                # - Quiet non-onset audio updates normally
                # - Spectrally non-speech steady noise (e.g. fan spin-up, hum) adapts slowly upward
                if sb_rms < start_thresh * 0.9:
                    self._noise_floor = max(0.00025, 0.96 * self._noise_floor + 0.04 * sb_rms)
                elif not onset_spec_ok and crest < 6.0:
                    self._noise_floor = max(0.00025, 0.98 * self._noise_floor + 0.02 * min(sb_rms, 0.05))
                self._consec_speech = 0
                self._bargein_win.clear()
                self._consec_silence += 1
        else:
            self._utt_total_chunks += 1
            if keep_active:
                self._consec_silence = 0
                self.last_speech_sample = chunk_end_sample
                self.last_speech_ns = now_ns
                self._utt_sb_rms.append(sb_rms)
                self._utt_sb_ratios.append(sb_ratio)
                self._utt_sb_flats.append(sb_flat)
                self._utt_zcrs.append(zcr)
                if sil_prob >= 0.0:
                    self._utt_silero_probs.append(sil_prob)
                if onset_active:
                    self._utt_voiced_chunks += 1
            else:
                self._consec_silence += 1

            # Sustained speaker-relative voiced barge-in (also lets intentional speech cut TTS output!)
            if (busy or self_speaking) and not self.bargein_fired:
                self._bargein_win.append(1 if bargein_active else 0)
                if sum(self._bargein_win) >= self.bargein_chunks:
                    self.bargein_fired = True
                    edge = "bargein"

            eff_silence = (
                self.dynamic_silence_chunks
                if self.dynamic_silence_chunks is not None
                else self.silence_chunks
            )
            if self._consec_silence >= eff_silence:
                self.dynamic_silence_chunks = None
                sr_ms = 1000.0 / max(1, self.sample_rate)
                self.last_utterance_dur_ms = round(
                    max(0.0, (self.last_speech_sample - self.speech_start_sample) * sr_ms), 1
                )
                self.last_utterance_endpoint_ms = round(
                    max(0.0, (chunk_end_sample - self.last_speech_sample) * sr_ms), 1
                )
                self.last_utterance_wall_endpoint_ms = round(
                    max(0.0, (now_ns - self.last_speech_ns) / 1_000_000.0), 1
                )
                self.last_utterance_voiced_chunks = self._utt_voiced_chunks
                self.last_utterance_bargein = self.bargein_fired
                mean_sb = float(np.mean(self._utt_sb_rms)) if self._utt_sb_rms else 0.0
                med_sb = float(np.median(self._utt_sb_rms)) if self._utt_sb_rms else 0.0
                self.last_utterance_metrics = {
                    "noise_floor": round(self._noise_floor, 5),
                    "start_thresh": round(start_thresh, 5),
                    "keep_thresh": round(keep_thresh, 5),
                    "bargein_thresh": round(bargein_thresh, 5),
                    "speech_rms_ema": round(self._speech_rms_ema, 5),
                    "mean_sb_rms": round(mean_sb, 5),
                    "median_sb_rms": round(med_sb, 5),
                    "max_sb_rms": round(max(self._utt_sb_rms, default=0.0), 5),
                    "median_sb_ratio": round(float(np.median(self._utt_sb_ratios)) if self._utt_sb_ratios else 0.0, 3),
                    "median_sb_flat": round(float(np.median(self._utt_sb_flats)) if self._utt_sb_flats else 0.0, 3),
                    "median_zcr": round(float(np.median(self._utt_zcrs)) if self._utt_zcrs else 0.0, 3),
                    "silero_max_prob": round(max(self._utt_silero_probs, default=0.0), 3),
                    "silero_voiced_chunks": sum(1 for p in self._utt_silero_probs if p >= 0.50),
                    "voiced_chunks": self._utt_voiced_chunks,
                    "total_chunks": self._utt_total_chunks,
                    "sample_endpoint_ms": self.last_utterance_endpoint_ms,
                    "wall_endpoint_ms": self.last_utterance_wall_endpoint_ms,
                }
                self.in_speech = False
                self._consec_speech = 0
                self._consec_silence = 0
                self._bargein_win.clear()
                self.bargein_fired = False
                edge = "end"

        return self.in_speech, round(sb_rms, 5), edge


class MoonshineStreamingSTT:
    """Local CPU streaming STT using Moonshine v2 ONNX (0ms network RTT, MIT $0)."""

    def __init__(self, arch: str = "medium") -> None:
        self.arch = arch
        self._transcriber: Any = None
        self._stream: Any = None
        self.load_ms: float = 0.0

    def load(self) -> None:
        if self._transcriber is not None:
            return
        t0 = time.perf_counter_ns()
        from moonshine_voice import ModelArch, Transcriber, get_model_for_language

        wanted = ModelArch.SMALL_STREAMING if self.arch == "small" else ModelArch.MEDIUM_STREAMING
        model_path, model_arch = get_model_for_language("en", wanted_model_arch=wanted)
        self._transcriber = Transcriber(model_path=model_path, model_arch=model_arch)
        self.load_ms = round((time.perf_counter_ns() - t0) / 1_000_000.0, 2)

    def start_stream(self) -> None:
        self.load()
        assert self._transcriber is not None
        if self._stream is not None:
            try:
                self._stream.stop()
            except Exception:
                pass
        self._stream = self._transcriber.create_stream()
        self._stream.start()

    def add_audio_and_poll(self, chunk_f32: np.ndarray) -> tuple[str, float]:
        if self._stream is None:
            self.start_stream()
        t0 = time.perf_counter_ns()
        self._stream.add_audio(chunk_f32.tolist(), SAMPLE_RATE)
        tx = self._stream.update_transcription(0)
        ms = round((time.perf_counter_ns() - t0) / 1_000_000.0, 3)
        text = " ".join(line.text.strip() for line in tx.lines if line.text.strip())
        return text, ms

    def stop_and_finalize(self) -> tuple[str, float]:
        if self._stream is None:
            return "", 0.0
        t0 = time.perf_counter_ns()
        self._stream.stop()
        tx = self._stream.update_transcription(0)
        ms = round((time.perf_counter_ns() - t0) / 1_000_000.0, 3)
        text = " ".join(line.text.strip() for line in tx.lines if line.text.strip())
        self._stream = None
        return text, ms

    def transcribe_offline(self, audio_f32: np.ndarray) -> tuple[str, float]:
        self.load()
        assert self._transcriber is not None
        t0 = time.perf_counter_ns()
        tx = self._transcriber.transcribe_without_streaming(audio_f32.tolist(), SAMPLE_RATE)
        ms = round((time.perf_counter_ns() - t0) / 1_000_000.0, 3)
        text = " ".join(line.text.strip() for line in tx.lines if line.text.strip())
        return text, ms


class FasterWhisperSTT:
    """High-accuracy local CPU STT using faster-whisper (CTranslate2 int8, no PyTorch)."""

    DEFAULT_PROMPT = "Seabed desktop voice assistant."

    def __init__(self, model_size: str = "base.en", initial_prompt: str = DEFAULT_PROMPT) -> None:
        self.model_size = model_size
        self.initial_prompt = initial_prompt
        self.last_confidence: dict[str, float] = {}
        self._model: Any = None
        self.load_ms: float = 0.0

    def set_context_prompt(
        self,
        installed_apps: list[str],
        active_window_title: str = "",
        ui_labels: list[str] | None = None,
    ) -> None:
        """Dynamically bias local Whisper vocabulary toward Seabed, installed apps, active window, and UI actions."""
        self.initial_prompt = _build_stt_context_prompt(installed_apps, active_window_title, ui_labels)

    def load(self) -> None:
        if self._model is not None:
            return
        import os

        t0 = time.perf_counter_ns()
        from faster_whisper import WhisperModel

        self._model = WhisperModel(
            self.model_size,
            device="cpu",
            compute_type="int8",
            cpu_threads=min(8, os.cpu_count() or 4),
        )
        self.load_ms = round((time.perf_counter_ns() - t0) / 1_000_000.0, 2)

    def transcribe(self, audio_f32: np.ndarray) -> tuple[str, float]:
        self.load()
        assert self._model is not None
        t0 = time.perf_counter_ns()
        arr = audio_f32.astype(np.float32, copy=True)
        # Mild utterance-level gain only on real foreground audio (capped at 5x so quiet background isn't amplified into hallucinations).
        peak = float(np.max(np.abs(arr))) if arr.size else 0.0
        if peak >= 0.015:
            arr = np.clip(arr * min(5.0, 0.72 / peak), -0.95, 0.95).astype(np.float32)
        segments, _ = self._model.transcribe(
            arr,
            language="en",
            beam_size=1,
            best_of=1,
            temperature=0.0,
            condition_on_previous_text=False,
            initial_prompt=self.initial_prompt,
            without_timestamps=True,
            vad_filter=False,
        )
        seg_list = list(segments)
        ms = round((time.perf_counter_ns() - t0) / 1_000_000.0, 3)
        if seg_list:
            no_sp = float(getattr(seg_list[0], "no_speech_prob", 0.0) or 0.0)
            avg_lp = float(getattr(seg_list[0], "avg_logprob", 0.0) or 0.0)
            self.last_confidence = {"no_speech_prob": round(no_sp, 3), "avg_logprob": round(avg_lp, 3)}
            if avg_lp < -1.2 or (no_sp > 0.60 and avg_lp < -0.60):
                return "", ms
        else:
            self.last_confidence = {}
        text = " ".join(seg.text.strip() for seg in seg_list if seg.text.strip()).strip()
        return text, ms


class StreamingResampler:
    """Zero-dependency stateful anti-aliased DC-blocked streaming resampler (e.g. 48kHz/44.1kHz -> 16kHz).

    Eliminates both Nyquist foldback aliasing (>8kHz -> speech band) and 32ms chunk-boundary phase clicks,
    and re-frames output into exact 512-sample (32ms) chunks for VAD/STT.
    """

    def __init__(self, src_sr: int, dst_sr: int = SAMPLE_RATE, frame_samples: int = VAD_CHUNK_SAMPLES) -> None:
        self.src_sr = int(src_sr)
        self.dst_sr = int(dst_sr)
        self.frame_samples = int(frame_samples)
        # 1-pole 80Hz high-pass DC-blocker state
        self._hp_r = float(np.exp(-2.0 * np.pi * 80.0 / max(1, self.src_sr)))
        self._hp_x1 = 0.0
        self._hp_y1 = 0.0

        self._ratio = self.src_sr / float(self.dst_sr)
        self._int_decim = self.src_sr // self.dst_sr if (self.src_sr > self.dst_sr and self.src_sr % self.dst_sr == 0) else 0
        # 63-tap Blackman-windowed sinc low-pass FIR (~6.9kHz cutoff @ 16kHz dst -> >60dB stopband rejection)
        if self.src_sr > self.dst_sr:
            num_taps = 63
            fc = (0.43 * self.dst_sr) / float(self.src_sr)
            n = np.arange(num_taps, dtype=np.float64) - (num_taps - 1) / 2.0
            h = 2.0 * fc * np.sinc(2.0 * fc * n) * np.blackman(num_taps)
            h /= np.sum(h)
            self._fir = h.astype(np.float32)
            self._hist = np.zeros(num_taps - 1, dtype=np.float32)
        else:
            self._fir = np.ones(1, dtype=np.float32)
            self._hist = np.zeros(0, dtype=np.float32)

        self._phase = 0.0
        self._prev_sample = 0.0
        self._out_buf = np.zeros(0, dtype=np.float32)

    def _dc_block(self, x: np.ndarray) -> np.ndarray:
        if x.size == 0:
            return x
        y = np.empty_like(x, dtype=np.float32)
        r = self._hp_r
        x1 = self._hp_x1
        y1 = self._hp_y1
        # Fast vectorized difference + short scalar recurrence (or scipy-free loop; 480 samples ~0.08ms)
        diff = np.empty_like(x, dtype=np.float32)
        diff[0] = x[0] - x1
        if x.size > 1:
            diff[1:] = x[1:] - x[:-1]
        for i in range(x.size):
            y1 = diff[i] + r * y1
            y[i] = y1
        self._hp_x1 = float(x[-1])
        self._hp_y1 = float(y1)
        return y

    def push(self, mono_chunk: np.ndarray) -> list[np.ndarray]:
        if mono_chunk.size == 0:
            return []
        x = self._dc_block(mono_chunk.astype(np.float32, copy=False))
        if self.src_sr == self.dst_sr:
            ds = x
        else:
            ext = np.concatenate([self._hist, x])
            filtered = np.convolve(ext, self._fir, mode="valid")
            self._hist = ext[-(self._fir.size - 1) :].copy()
            if self._int_decim > 0:
                idx = int(round(self._phase))
                ds = filtered[idx :: self._int_decim]
                next_idx = idx + ds.size * self._int_decim
                self._phase = float(next_idx - filtered.size)
            else:
                # Continuous fractional linear interpolation on anti-aliased signal (zero boundary clicks!)
                ext_f = np.concatenate([np.array([self._prev_sample], dtype=np.float32), filtered])
                pos = self._phase + 1.0
                max_idx = ext_f.size - 1
                if pos < max_idx:
                    count = int(np.floor((max_idx - pos) / self._ratio)) + 1
                    pts = pos + np.arange(count, dtype=np.float64) * self._ratio
                    pts = pts[pts < max_idx - 1e-9]
                    if pts.size > 0:
                        i0 = pts.astype(np.int64)
                        frac = (pts - i0).astype(np.float32)
                        ds = ext_f[i0] * (1.0 - frac) + ext_f[i0 + 1] * frac
                        self._phase = float(pts[-1] + self._ratio - filtered.size - 1.0)
                    else:
                        ds = np.zeros(0, dtype=np.float32)
                        self._phase = float(pos - 1.0 - filtered.size)
                else:
                    ds = np.zeros(0, dtype=np.float32)
                    self._phase = float(pos - 1.0 - filtered.size)
                self._prev_sample = float(filtered[-1])

        if ds.size == 0:
            return []
        buf = np.concatenate([self._out_buf, ds]) if self._out_buf.size else ds
        frames: list[np.ndarray] = []
        n_full = buf.size // self.frame_samples
        for i in range(n_full):
            s = i * self.frame_samples
            frames.append(buf[s : s + self.frame_samples].copy())
        self._out_buf = buf[n_full * self.frame_samples :].copy()
        return frames


def _extract_hw_label(name: str) -> str:
    """Extract normalized hardware name inside parentheses, e.g. 'Headphones (CMF Headphone Pro)' -> 'cmf headphone pro'."""
    s = (name or "").strip()
    l = s.rfind("(")
    r = s.rfind(")")
    if 0 <= l < r:
        inner = s[l + 1 : r].strip().lower()
        if inner and len(inner) >= 4:
            return inner
    return ""


def select_input_device(mic_device: int = -1) -> tuple[int | None, dict[str, Any], int, int, int]:
    """Select lowest-latency clean mic device.

    On Windows WASAPI, automatically prefers a headset/input mic matching the active default
    output device's hardware name (e.g. output 'Headphones (X)' -> input 'Headset (X)'),
    avoiding the laptop's far-field room mic when wearing headphones.
    Returns (device_index, device_info, sample_rate, channels, blocksize).
    """
    import sys
    import sounddevice as sd

    if mic_device >= 0:
        info = sd.query_devices(mic_device, "input")
        sr = int(round(float(info.get("default_samplerate", SAMPLE_RATE))))
        ch = 1
        apis = sd.query_hostapis()
        is_wasapi = "WASAPI" in apis[int(info.get("hostapi", 0))]["name"]
        bs = 0 if is_wasapi else int(round(sr * 0.032))
        return mic_device, dict(info), sr, ch, bs

    if sys.platform == "win32":
        try:
            apis = sd.query_hostapis()
            wasapi_idx = next((i for i, a in enumerate(apis) if "WASAPI" in a["name"]), None)
            if wasapi_idx is not None:
                # 1. Prefer WASAPI input whose hardware name matches the active WASAPI output headphones/headset.
                def_out = int(apis[wasapi_idx].get("default_output_device", -1))
                if def_out >= 0:
                    out_info = sd.query_devices(def_out, "output")
                    out_hw = _extract_hw_label(str(out_info.get("name") or ""))
                    if out_hw:
                        for i, d in enumerate(sd.query_devices()):
                            if int(d.get("hostapi", -1)) != wasapi_idx or int(d.get("max_input_channels", 0)) < 1:
                                continue
                            in_name = str(d.get("name") or "")
                            if out_hw in in_name.lower():
                                sr = int(round(float(d.get("default_samplerate", 16000))))
                                info_d = dict(d)
                                info_d["_matched_output"] = str(out_info.get("name") or "")
                                return i, info_d, sr, 1, 0

                # 2. Fall back to WASAPI default input (e.g. built-in Microphone Array at 48kHz).
                def_in = int(apis[wasapi_idx].get("default_input_device", -1))
                if def_in >= 0:
                    info = sd.query_devices(def_in, "input")
                    if int(info.get("max_input_channels", 0)) >= 1:
                        sr = int(round(float(info.get("default_samplerate", 48000))))
                        return def_in, dict(info), sr, 1, 0
        except Exception:
            pass

    info = sd.query_devices(None, "input")
    sr = int(round(float(info.get("default_samplerate", SAMPLE_RATE))))
    return None, dict(info), sr, 1, int(round(sr * 0.032))


def normalize_mic_chunk(chunk_f32: np.ndarray, target_rms: float = 0.09, max_gain: float = 10.0) -> np.ndarray:
    """Deprecated per-chunk AGC kept only for API compatibility; do NOT apply per 32ms frame to STT."""
    arr = chunk_f32.astype(np.float32, copy=False)
    if arr.size == 0:
        return arr
    rms = float(np.sqrt(np.mean(arr ** 2)))
    if rms <= 0.003:
        return arr
    gain = min(max_gain, target_rms / rms)
    if gain <= 1.05:
        return arr
    return np.clip(arr * gain, -0.95, 0.95).astype(np.float32)


def _trim_silence(audio_f32: np.ndarray, sample_rate: int = SAMPLE_RATE, pad_ms: int = 300) -> np.ndarray:
    """Gently trim far leading/trailing silence and ensure `pad_ms` boundary padding for STT stability."""
    arr = audio_f32.astype(np.float32, copy=False)
    if arr.size == 0:
        return arr
    peak = float(np.max(np.abs(arr)))
    if peak <= 0.002:
        return arr
    thresh = max(0.0025, peak * 0.015)
    nz = np.where(np.abs(arr) >= thresh)[0]
    if nz.size == 0:
        return arr
    pad = int(round(sample_rate * pad_ms / 1000.0))
    first_nz = int(nz[0])
    last_nz = int(nz[-1]) + 1
    start = max(0, first_nz - pad)
    end = min(arr.size, last_nz + pad)
    lead_pad = max(0, pad - first_nz)
    trail_pad = max(0, pad - (arr.size - last_nz))
    core = arr[start:end]
    if lead_pad > 0 or trail_pad > 0:
        core = np.pad(core, (lead_pad, trail_pad), mode="constant")
    return core


def _float32_to_normalized_pcm16_bytes(audio_f32: np.ndarray) -> bytes:
    """Peak-normalize a complete utterance and encode as little-endian 16-bit PCM bytes."""
    arr = audio_f32.astype(np.float32, copy=True)
    peak = float(np.max(np.abs(arr))) if arr.size else 0.0
    if peak > 0.003:
        arr = arr * min(12.0, 0.88 / peak)
    arr = np.clip(arr, -1.0, 1.0)
    return (arr * 32767.0).astype("<i2").tobytes()


def _float32_to_ulaw_wav_bytes(audio_f32: np.ndarray, sample_rate: int = SAMPLE_RATE) -> bytes:
    """Pure-NumPy ITU-T G.711 mu-law WAV encoder (50% size of PCM16, bit-exact with audioop.lin2ulaw)."""
    import struct

    pcm16_bytes = _float32_to_normalized_pcm16_bytes(audio_f32)
    samples = np.frombuffer(pcm16_bytes, dtype="<i2").astype(np.int32)
    # Standard ITU-T G.711 mu-law (matches Python audioop.lin2ulaw bit-for-bit)
    # Note: G.711 uses one's-complement magnitude for negative samples (~s == -s - 1).
    sign = np.where(samples < 0, 0x80, 0x00)
    mag = np.where(samples < 0, -samples - 1, samples)
    mag = np.minimum(mag, 32635) + 132
    # Segment index (0..7) corresponding to MSB position of biased 15-bit magnitude
    exp = np.zeros_like(mag)
    for bit_pos, exp_val in ((14, 7), (13, 6), (12, 5), (11, 4), (10, 3), (9, 2), (8, 1)):
        exp = np.where((mag >= (1 << bit_pos)) & (exp == 0), exp_val, exp)
    mantissa = (mag >> (exp + 3)) & 0x0F
    ulaw = (~(sign | (exp << 4) | mantissa)) & 0xFF
    payload = ulaw.astype(np.uint8).tobytes()
    n = len(payload)
    hdr = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF", 36 + n, b"WAVE",
        b"fmt ", 16, 7, 1, sample_rate, sample_rate, 1, 8,
        b"data", n,
    )
    return hdr + payload


def _float32_to_wav_bytes(audio_f32: np.ndarray, sample_rate: int = SAMPLE_RATE) -> bytes:
    import io

    pcm16 = _float32_to_normalized_pcm16_bytes(audio_f32)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm16)
    return buf.getvalue()


class GoogleCloudWebSTT:
    """Zero-API-key online cloud STT via persistent keep-alive raw PCM16 HTTP POST (no FLAC subprocess)."""

    def __init__(self, language: str = "en-IN") -> None:
        self.language = language
        self._client: Any = None
        self._url: str = ""
        self._url_lang: str = ""
        self.load_ms: float = 0.0

    def _ensure_url(self) -> str:
        if self._url and self._url_lang == self.language:
            return self._url
        import speech_recognition as sr
        from speech_recognition.recognizers import google as gr

        dummy = sr.AudioData(b"\x00\x00" * 160, SAMPLE_RATE, 2)
        req = gr.create_request_builder(
            endpoint=gr.ENDPOINT,
            key=None,
            language=self.language,
            filter_level=0,
        ).build(dummy)
        self._url = str(req.full_url)
        self._url_lang = self.language
        return self._url

    def load(self) -> None:
        if self._client is not None:
            self._ensure_url()
            return
        import httpx

        t0 = time.perf_counter_ns()
        self._ensure_url()
        self._client = httpx.Client(
            timeout=httpx.Timeout(6.0, connect=3.0),
            limits=httpx.Limits(max_keepalive_connections=2, max_connections=4, keepalive_expiry=120.0),
        )
        # Warm DNS + TCP keep-alive socket once at startup (outside voice clock)
        try:
            self._client.get("http://www.google.com/generate_204")
        except Exception:
            pass
        self.load_ms = round((time.perf_counter_ns() - t0) / 1_000_000.0, 2)

    def transcribe(self, audio_f32: np.ndarray) -> tuple[str, float]:
        import json

        self.load()
        t0 = time.perf_counter_ns()
        url = self._ensure_url()
        pcm16 = _float32_to_normalized_pcm16_bytes(audio_f32)
        resp = self._client.post(
            url,
            content=pcm16,
            headers={"Content-Type": f"audio/l16; rate={SAMPLE_RATE}"},
        )
        ms = round((time.perf_counter_ns() - t0) / 1_000_000.0, 3)
        if resp.status_code != 200:
            raise RuntimeError(f"Google Web Speech HTTP {resp.status_code}")
        best = ""
        for ln in resp.text.splitlines():
            s = ln.strip()
            if not s:
                continue
            try:
                j = json.loads(s)
            except json.JSONDecodeError:
                continue
            res = j.get("result") or []
            if res and res[0].get("alternative"):
                tx = str(res[0]["alternative"][0].get("transcript") or "").strip()
                if tx:
                    best = tx
        return best, ms

    def close(self) -> None:
        if self._client is not None:
            try:
                self._client.close()
            except Exception:
                pass
            self._client = None


def should_rescue_loud_bargein(vad_metrics: dict[str, Any]) -> bool:
    """Rescue crisp loud short commands whose plosive gaps missed sliding bargein_chunks."""
    if not vad_metrics:
        return False
    voiced = int(vad_metrics.get("voiced_chunks", 0) or 0)
    bi_th = float(vad_metrics.get("bargein_thresh", 0.0) or 0.0)
    mean_sb = float(vad_metrics.get("mean_sb_rms", 0.0) or 0.0)
    med_sb = float(vad_metrics.get("median_sb_rms", 0.0) or 0.0)
    sb_ratio = float(vad_metrics.get("median_sb_ratio", 0.0) or 0.0)
    sb_flat = float(vad_metrics.get("median_sb_flat", 1.0) or 1.0)
    if bi_th <= 0.0 or voiced < 6:
        return False
    mult = 1.6 if voiced < 8 else 1.5
    return (max(mean_sb, med_sb) >= mult * bi_th) and (sb_ratio >= 0.65) and (sb_flat <= 0.12)


_PROMPT_SKIP_WORDS = frozenset({
    "brave", "chrome", "edge", "firefox", "microsoft", "google", "window", "windows",
    "new", "tab", "tabs", "untitled", "page", "app", "the", "and", "for", "with", "from",
})


def _build_stt_context_prompt(
    installed_apps: list[str],
    active_window_title: str = "",
    ui_labels: list[str] | None = None,
) -> str:
    """Dynamically build compact Whisper vocabulary bias from Seabed, active window, visible UI, and installed apps."""
    parts: list[str] = ["Seabed desktop voice assistant."]
    seen_low: set[str] = {"seabed"}
    if active_window_title:
        win_terms: list[str] = []
        for tok in re.findall(r"[A-Za-z0-9][A-Za-z0-9._-]{2,}", active_window_title):
            clean = tok.strip("._-")
            low = clean.lower()
            if len(clean) < 3 or low in _PROMPT_SKIP_WORDS or low in seen_low or clean.isdigit():
                continue
            seen_low.add(low)
            win_terms.append(clean)
            if len(win_terms) >= 8:
                break
        if win_terms:
            parts.append("Context: " + ", ".join(win_terms) + ".")
    if ui_labels:
        action_terms: list[str] = []
        for lbl in ui_labels:
            for tok in re.findall(r"[A-Za-z][A-Za-z0-9_-]{2,}", str(lbl or "")):
                low = tok.lower()
                if len(tok) < 3 or low in _PROMPT_SKIP_WORDS or low in seen_low:
                    continue
                seen_low.add(low)
                action_terms.append(tok)
                if len(action_terms) >= 10:
                    break
            if len(action_terms) >= 10:
                break
        if action_terms:
            parts.append("Visible actions: " + ", ".join(action_terms) + ".")
    names = [n.strip() for n in installed_apps if n.strip()][:36]
    if names:
        parts.append("Installed apps: " + ", ".join(names) + ".")
    return " ".join(parts) if parts else "Seabed desktop voice assistant."


def _clean_stt_text(text: str) -> str:
    """Strip stray leading punctuation (e.g. '. Close this tab.') without altering words."""
    cleaned = re.sub(r"^[\s.,;:!?\u2014\u2013-]+", "", (text or "").strip())
    return cleaned.strip()


def _float32_to_pcm16_bytes(audio_f32: np.ndarray) -> bytes:
    """Convert mono float32 audio in [-1, 1] to little-endian 16-bit PCM bytes."""
    if audio_f32.size == 0:
        return b""
    arr = np.asarray(audio_f32, dtype=np.float32)
    if arr.ndim > 1:
        arr = arr.mean(axis=1)
    clipped = np.clip(arr, -1.0, 1.0)
    return (clipped * 32767.0).astype("<i2").tobytes()


def _build_custom_vocabulary(
    installed_apps: list[str],
    active_window_title: str = "",
    ui_labels: list[str] | None = None,
    max_terms: int = 90,
) -> list[str]:
    """Build deduplicated dynamic vocabulary from app index, window title, and UI labels."""
    vocab: list[str] = ["Seabed"]
    seen: set[str] = {"seabed"}

    def _add(term: str) -> None:
        if len(vocab) >= max_terms:
            return
        t = (term or "").strip()
        low = t.lower()
        if len(t) < 2 or low in _PROMPT_SKIP_WORDS or low in seen:
            return
        seen.add(low)
        vocab.append(t)

    for app in installed_apps[: max(36, min(120, max_terms))]:
        _add(app)
    if active_window_title:
        for tok in re.findall(r"[A-Za-z0-9][A-Za-z0-9._-]{2,}", active_window_title):
            clean = tok.strip("._-")
            if not clean.isdigit():
                _add(clean)
    if ui_labels:
        for lbl in ui_labels[:24]:
            for tok in re.findall(r"[A-Za-z][A-Za-z0-9_-]{2,}", str(lbl or "")):
                _add(tok)
                if len(vocab) >= max_terms:
                    break
            if len(vocab) >= max_terms:
                break
    return vocab[:max_terms]


class GeminiLiveSTT:
    """Real-time streaming STT via `gemini-transcribe-live-1` (`BidiGenerateContent` v1beta).

    Streams 16kHz PCM16 audio WHILE the user speaks using manual activity markers synced to
    `EnergyVADGate`, cutting post-speech STT latency from ~3.2s (REST) to ~180-350ms while
    preserving Indian-English & noisy-room accuracy plus up to 1,000 `custom_vocabulary` terms.
    """

    MAX_IDLE_S = 85.0  # Stay safely below BidiGenerateContent's 120s inactivity close.
    MAX_SESSION_S = 510.0  # Refresh cleanly before the 10-minute streaming ceiling.

    def __init__(
        self,
        api_key: str = "",
        model: str = "gemini-transcribe-live-1",
        on_interim: Callable[[str], None] | None = None,
    ) -> None:
        import asyncio
        import os

        self.api_key = api_key or os.environ.get("GEMINI_API_KEY", "").strip()
        self.model = model
        self.on_interim = on_interim
        self.custom_vocabulary: list[str] = ["Seabed"]
        self.last_model_used: str = model
        self.last_confidence: dict[str, float] = {}
        self.connect_ms: float = 0.0

        self._client: Any = None
        self._cm: Any = None
        self._session: Any = None
        self._recv_task: asyncio.Task[None] | None = None
        self._send_lock = asyncio.Lock()
        self._connected_at: float = 0.0
        self._last_activity_at: float = 0.0
        self._in_turn: bool = False
        self._turn_seq: int = 0
        self._discard_turn_ids: set[int] = set()
        self._pending_turn_ids: list[int] = []
        self._turn_futures: dict[int, asyncio.Future[str]] = {}
        self._turn_parts: dict[int, list[str]] = {}
        self._last_interim_text: str = ""
        self._closed: bool = False

    def set_context_prompt(
        self,
        installed_apps: list[str],
        active_window_title: str = "",
        ui_labels: list[str] | None = None,
    ) -> None:
        self.custom_vocabulary = _build_custom_vocabulary(
            installed_apps,
            active_window_title=active_window_title,
            ui_labels=ui_labels,
            max_terms=200,
        )

    def _needs_reconnect(self) -> bool:
        if self._session is None or self._recv_task is None or self._recv_task.done():
            return True
        now = time.monotonic()
        if not self._in_turn and (now - self._last_activity_at) >= self.MAX_IDLE_S:
            return True
        if not self._in_turn and (now - self._connected_at) >= self.MAX_SESSION_S:
            return True
        return False

    async def _close_session_only(self) -> None:
        recv = self._recv_task
        self._recv_task = None
        if recv is not None and not recv.done():
            recv.cancel()
            try:
                await recv
            except BaseException:
                pass
        cm = self._cm
        self._cm = None
        self._session = None
        self._in_turn = False
        self._discard_turn_ids.clear()
        self._pending_turn_ids.clear()
        for fut in self._turn_futures.values():
            if not fut.done():
                fut.set_exception(RuntimeError("GeminiLiveSTT session reset"))
        self._turn_futures.clear()
        self._turn_parts.clear()
        if cm is not None:
            try:
                await cm.__aexit__(None, None, None)
            except BaseException:
                pass

    async def connect(self) -> float:
        """Open (or recycle) the streaming WebSocket session outside the voice clock."""
        if not self.api_key:
            raise RuntimeError("GEMINI_API_KEY not set for GeminiLiveSTT")
        import asyncio
        from google import genai
        from google.genai import types

        if not self._needs_reconnect():
            return self.connect_ms

        await self._close_session_only()
        if self._client is None:
            self._client = genai.Client(api_key=self.api_key, http_options={"api_version": "v1beta"})
        t0 = time.perf_counter_ns()
        cfg = types.LiveConnectConfig(
            response_modalities=[types.Modality.TEXT],
            realtime_input_config=types.RealtimeInputConfig(
                automatic_activity_detection=types.AutomaticActivityDetection(disabled=True)
            ),
            input_audio_transcription=types.AudioTranscriptionConfig(
                mode="VERBATIM",
                custom_vocabulary=list(self.custom_vocabulary) if self.custom_vocabulary else ["Seabed"],
            ),
        )
        cm = self._client.aio.live.connect(model=self.model, config=cfg)
        sess = await asyncio.wait_for(cm.__aenter__(), timeout=6.0)
        self._cm = cm
        self._session = sess
        now = time.monotonic()
        self._connected_at = now
        self._last_activity_at = now
        self._recv_task = asyncio.create_task(self._recv_loop(sess))
        self.connect_ms = round((time.perf_counter_ns() - t0) / 1_000_000.0, 2)
        return self.connect_ms

    def _active_turn_id(self) -> int | None:
        return self._pending_turn_ids[0] if self._pending_turn_ids else None

    def _handle_interim_text(self, text: str) -> None:
        tid = self._active_turn_id()
        if tid is None or tid in self._discard_turn_ids or not self._in_turn:
            return
        cleaned = _clean_stt_text(text)
        if not cleaned or cleaned == self._last_interim_text:
            return
        self._last_interim_text = cleaned
        if self.on_interim is not None:
            try:
                self.on_interim(cleaned)
            except Exception:
                pass

    def _handle_final_fragment(self, text: str) -> None:
        tid = self._active_turn_id()
        if tid is None:
            return
        if tid in self._discard_turn_ids:
            return
        self._turn_parts.setdefault(tid, []).append(text)

    def _handle_turn_complete(self) -> None:
        if not self._pending_turn_ids:
            return
        tid = self._pending_turn_ids.pop(0)
        self._discard_turn_ids.discard(tid)
        parts = self._turn_parts.pop(tid, [])
        fut = self._turn_futures.pop(tid, None)
        if fut is not None and not fut.done():
            fut.set_result(_clean_stt_text(" ".join(p.strip() for p in parts if p.strip())))

    async def _recv_loop(self, session: Any) -> None:
        import asyncio

        try:
            while not self._closed:
                # BidiGenerateContent receive() exits after each turn -> wrap in while True.
                async for msg in session.receive():
                    sc = getattr(msg, "server_content", None)
                    if not sc:
                        continue
                    interim = getattr(sc, "interim_input_transcription", None)
                    if interim and getattr(interim, "text", None):
                        self._handle_interim_text(str(interim.text))
                    final_tx = getattr(sc, "input_transcription", None)
                    if final_tx and getattr(final_tx, "text", None) is not None:
                        self._handle_final_fragment(str(final_tx.text))
                    if getattr(sc, "generation_complete", False) or getattr(sc, "turn_complete", False):
                        self._handle_turn_complete()
                        break
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self._in_turn = False
            self._session = None
            for fut in list(self._turn_futures.values()):
                if not fut.done():
                    fut.set_exception(exc)
            self._turn_futures.clear()

    async def begin_utterance(self, pre_roll_chunks: list[np.ndarray] | None = None) -> int:
        """Start a streaming utterance on VAD onset and flush pre-roll audio immediately."""
        import asyncio
        from google.genai import types

        self._turn_seq += 1
        tid = self._turn_seq
        async with self._send_lock:
            if self._needs_reconnect():
                await self.connect()
            if self._session is None:
                raise RuntimeError("GeminiLiveSTT not connected")
            fut = asyncio.get_running_loop().create_future()
            self._turn_futures[tid] = fut
            self._turn_parts[tid] = []
            self._pending_turn_ids.append(tid)
            self._in_turn = True
            self._last_interim_text = ""
            self._last_activity_at = time.monotonic()
            await self._session.send_realtime_input(activity_start=types.ActivityStart())
            if pre_roll_chunks:
                pcm = _float32_to_pcm16_bytes(np.concatenate(pre_roll_chunks))
                if pcm:
                    await self._session.send_realtime_input(
                        audio=types.Blob(data=pcm, mime_type="audio/pcm;rate=16000")
                    )
        return tid

    async def push_chunk(self, chunk_f32: np.ndarray, turn_id: int) -> None:
        """Stream one 32ms 16kHz float32 frame while the user is speaking."""
        from google.genai import types

        if not self._in_turn or turn_id != self._turn_seq or self._session is None:
            return
        pcm = _float32_to_pcm16_bytes(chunk_f32)
        if not pcm:
            return
        async with self._send_lock:
            if not self._in_turn or turn_id != self._turn_seq or self._session is None:
                return
            self._last_activity_at = time.monotonic()
            await self._session.send_realtime_input(
                audio=types.Blob(data=pcm, mime_type="audio/pcm;rate=16000")
            )

    async def cancel_utterance(self, turn_id: int) -> None:
        """Abandon a noise-rejected utterance cleanly without wedging future turns.

        Tiny noise bursts can omit `turn_complete` on BidiGenerateContent, which would leave
        a discarded turn ID at the head of `_pending_turn_ids` and cause the next real command
        to time out into REST fallback. Recycle the socket cleanly so the next onset starts fresh.
        """
        async with self._send_lock:
            if turn_id == self._turn_seq:
                self._in_turn = False
                self._last_interim_text = ""
            if turn_id not in self._pending_turn_ids:
                return
            await self._close_session_only()

    async def finish_utterance(self, turn_id: int, timeout_s: float = 2.5) -> tuple[str, float]:
        """Close the active speech segment and return (transcript, post_speech_ms)."""
        import asyncio
        from google.genai import types

        t0 = time.perf_counter_ns()
        async with self._send_lock:
            fut = self._turn_futures.get(turn_id)
            if self._session is None or fut is None:
                raise RuntimeError("GeminiLiveSTT turn not active")
            self._in_turn = False
            self._last_interim_text = ""
            self._last_activity_at = time.monotonic()
            await self._session.send_realtime_input(activity_end=types.ActivityEnd())
        try:
            text = await asyncio.wait_for(fut, timeout=timeout_s)
        except Exception:
            await self._close_session_only()
            raise
        ms = round((time.perf_counter_ns() - t0) / 1_000_000.0, 3)
        self.last_model_used = self.model
        self.last_confidence = {}
        if not any(ch.isalnum() for ch in text):
            return "", ms
        return text, ms

    async def close(self) -> None:
        self._closed = True
        await self._close_session_only()
        self._client = None


class GeminiTranscribeSTT:
    """High-accuracy cloud STT via Gemini Interactions API (`gemini-transcribe-1`).

    Handles Indian English accents, narrowband 8kHz BT HFP audio, and noisy rooms with
    dynamic `custom_vocabulary` biasing (no 3 RPM Free Tier wall unlike `gemini-3.5-transcribe`).
    """

    def __init__(
        self,
        api_key: str = "",
        language: str = "en-IN",
        model: str = "gemini-transcribe-1",
    ) -> None:
        import os

        self.api_key = api_key or os.environ.get("GEMINI_API_KEY", "").strip()
        self.language = (language or "en-IN").strip()
        self.model = model
        self.custom_vocabulary: list[str] = ["Seabed"]
        self.last_model_used: str = model
        self.last_confidence: dict[str, float] = {}
        self._client: Any = None
        self.load_ms: float = 0.0

    def set_context_prompt(
        self,
        installed_apps: list[str],
        active_window_title: str = "",
        ui_labels: list[str] | None = None,
    ) -> None:
        vocab: list[str] = ["Seabed"]
        seen: set[str] = {"seabed"}

        def _add(term: str) -> None:
            t = (term or "").strip()
            low = t.lower()
            if len(t) < 2 or low in _PROMPT_SKIP_WORDS or low in seen:
                return
            seen.add(low)
            vocab.append(t)

        for app in installed_apps[:36]:
            _add(app)
        if active_window_title:
            for tok in re.findall(r"[A-Za-z0-9][A-Za-z0-9._-]{2,}", active_window_title):
                clean = tok.strip("._-")
                if not clean.isdigit():
                    _add(clean)
        if ui_labels:
            for lbl in ui_labels[:18]:
                for tok in re.findall(r"[A-Za-z][A-Za-z0-9_-]{2,}", str(lbl or "")):
                    _add(tok)
                    if len(vocab) >= 85:
                        break
                if len(vocab) >= 85:
                    break
        self.custom_vocabulary = vocab[:90]

    def load(self) -> None:
        if self._client is not None:
            return
        import httpx

        t0 = time.perf_counter_ns()
        self._client = httpx.Client(
            http2=True,
            timeout=httpx.Timeout(12.0, connect=4.0),
            limits=httpx.Limits(max_keepalive_connections=2, max_connections=4, keepalive_expiry=120.0),
        )
        # Warm DNS/TLS/HTTP/2 socket once outside voice clock
        try:
            self._client.get(
                "https://generativelanguage.googleapis.com/v1beta/models",
                headers={"x-goog-api-key": self.api_key},
            )
        except Exception:
            pass
        self.load_ms = round((time.perf_counter_ns() - t0) / 1_000_000.0, 2)

    @staticmethod
    def _extract_interaction_text(data: dict[str, Any]) -> str:
        # Handle both `steps[*].content[*].text` (gemini-transcribe-1) and `outputs[*].text` shapes.
        parts: list[str] = []
        for step in data.get("steps") or []:
            if isinstance(step, dict) and step.get("type") == "model_output":
                for c in step.get("content") or []:
                    if isinstance(c, dict) and c.get("type") == "text" and c.get("text"):
                        parts.append(str(c["text"]).strip())
        if not parts:
            for out in data.get("outputs") or []:
                if isinstance(out, dict):
                    if out.get("type") == "text" and out.get("text"):
                        parts.append(str(out["text"]).strip())
                    elif out.get("type") == "model_output":
                        for c in out.get("content") or []:
                            if isinstance(c, dict) and c.get("type") == "text" and c.get("text"):
                                parts.append(str(c["text"]).strip())
        return " ".join(p for p in parts if p).strip()

    def transcribe(self, audio_f32: np.ndarray) -> tuple[str, float]:
        import base64

        self.load()
        t0 = time.perf_counter_ns()
        trimmed = _trim_silence(audio_f32, SAMPLE_RATE, pad_ms=220)
        wav_bytes = _float32_to_wav_bytes(trimmed, SAMPLE_RATE)
        b64 = base64.b64encode(wav_bytes).decode("ascii")
        tx_cfg: dict[str, Any] = {
            "language_codes": [self.language],
        }
        if self.custom_vocabulary:
            tx_cfg["custom_vocabulary"] = self.custom_vocabulary
        resp = self._client.post(
            "https://generativelanguage.googleapis.com/v1beta/interactions",
            headers={"x-goog-api-key": self.api_key, "Content-Type": "application/json"},
            json={
                "model": self.model,
                "input": [{"type": "audio", "data": b64, "mime_type": "audio/wav"}],
                "generation_config": {"transcription_config": tx_cfg},
            },
        )
        ms = round((time.perf_counter_ns() - t0) / 1_000_000.0, 3)
        if resp.status_code != 200:
            raise RuntimeError(f"Gemini STT ({self.model}) HTTP {resp.status_code}: {resp.text[:180]}")
        data = resp.json()
        self.last_model_used = self.model
        self.last_confidence = {}
        text = self._extract_interaction_text(data)
        if not any(ch.isalnum() for ch in text):
            return "", ms
        return text, ms

    def close(self) -> None:
        if self._client is not None:
            try:
                self._client.close()
            except Exception:
                pass
            self._client = None


class GroqWhisperSTT:
    """High-accuracy cloud STT via Groq whisper-large-v3 (lossless 16kHz PCM16 WAV, turbo fallback on 429)."""

    DEFAULT_PROMPT = "Seabed desktop voice assistant."

    def __init__(
        self,
        api_key: str = "",
        language: str = "en",
        prompt: str = DEFAULT_PROMPT,
        model: str = "whisper-large-v3",
    ) -> None:
        import os

        self.api_key = api_key or os.environ.get("GROQ_API_KEY", "")
        self.language = language.split("-")[0] if language else "en"
        self.prompt = prompt
        self.model = model
        self.last_model_used: str = model
        self.last_confidence: dict[str, float] = {}
        self._client: Any = None
        self.load_ms: float = 0.0

    def set_context_prompt(
        self,
        installed_apps: list[str],
        active_window_title: str = "",
        ui_labels: list[str] | None = None,
    ) -> None:
        """Dynamically bias Whisper vocabulary toward Seabed, installed apps, active window, and visible UI controls."""
        self.prompt = _build_stt_context_prompt(installed_apps, active_window_title, ui_labels)

    def load(self) -> None:
        if self._client is not None:
            return
        import socket
        import httpx

        t0 = time.perf_counter_ns()
        # HTTP/1.1 + TCP_NODELAY is 4-7x faster than Python h2 HTTP/2 against api.groq.com (Cloudflare).
        transport = httpx.HTTPTransport(
            http2=False,
            retries=0,
            socket_options=[(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)],
        )
        self._client = httpx.Client(
            transport=transport,
            timeout=httpx.Timeout(10.0, connect=4.0),
            limits=httpx.Limits(max_keepalive_connections=2, max_connections=4, keepalive_expiry=120.0),
        )
        # Warm DNS + TLS + HTTP/2 socket once at startup (outside voice clock)
        try:
            self._client.get(
                "https://api.groq.com/openai/v1/models",
                headers={"Authorization": f"Bearer {self.api_key}"},
            )
        except Exception:
            pass
        self.load_ms = round((time.perf_counter_ns() - t0) / 1_000_000.0, 2)

    def transcribe(self, audio_f32: np.ndarray) -> tuple[str, float]:
        self.load()
        t0 = time.perf_counter_ns()
        trimmed = _trim_silence(audio_f32, SAMPLE_RATE, pad_ms=300)
        clip_rms = float(np.sqrt(np.mean(trimmed ** 2))) if trimmed.size else 0.0
        # Clean lossless 16kHz PCM16 WAV (both higher fidelity and faster to decode server-side than mu-law)
        wav_bytes = _float32_to_wav_bytes(trimmed, SAMPLE_RATE)

        candidates = [self.model]
        alt = "whisper-large-v3-turbo" if self.model == "whisper-large-v3" else "whisper-large-v3"
        candidates.append(alt)

        last_err = ""
        for cand_model in candidates:
            resp = self._client.post(
                "https://api.groq.com/openai/v1/audio/transcriptions",
                headers={"Authorization": f"Bearer {self.api_key}"},
                files={"file": ("audio.wav", wav_bytes, "audio/wav")},
                data={
                    "model": cand_model,
                    "language": self.language,
                    "temperature": "0",
                    "prompt": self.prompt,
                    "response_format": "verbose_json",
                },
            )
            if resp.status_code in (429,) or resp.status_code >= 500:
                last_err = f"Groq STT ({cand_model}) HTTP {resp.status_code}: {resp.text[:160]}"
                continue
            ms = round((time.perf_counter_ns() - t0) / 1_000_000.0, 3)
            if resp.status_code != 200:
                raise RuntimeError(f"Groq STT HTTP {resp.status_code}: {resp.text[:160]}")
            data = resp.json()
            self.last_model_used = cand_model
            segs = data.get("segments") or []
            if segs:
                no_speech = float(segs[0].get("no_speech_prob", 0.0) or 0.0)
                avg_lp = float(segs[0].get("avg_logprob", 0.0) or 0.0)
                self.last_confidence = {"no_speech_prob": round(no_speech, 3), "avg_logprob": round(avg_lp, 3)}
                # General acoustic confidence gate: drop pure-noise/quiet Whisper hallucinations
                # (e.g. distant room chatter producing low avg_logprob at low RMS), while preserving
                # loud clear speech that contains rare proper nouns/brands (e.g. no_speech~0.01).
                low_conf_noise = (
                    avg_lp < -1.6
                    or (avg_lp < -0.95 and (no_speech > 0.25 or clip_rms < 0.020))
                    or (avg_lp < -0.60 and clip_rms < 0.010)
                    or (no_speech > 0.60 and avg_lp < -0.60)
                )
                if low_conf_noise:
                    return "", ms
            else:
                self.last_confidence = {}
            text = str(data.get("text") or "").strip()
            if not any(ch.isalnum() for ch in text):
                return "", ms
            # Guard against multilingual Whisper turbo script leakage (e.g. Icelandic 'Pjóðustef.' on English audio):
            # trigger caller's zero-quota local STT fallback instead of feeding gibberish to the LLM.
            if self.language == "en":
                prompt_chars = set(self.prompt or "")
                foreign = [ch for ch in text if ord(ch) > 127 and ch.isalpha() and ch not in prompt_chars]
                if foreign:
                    raise RuntimeError(f"Non-English STT hallucination ({cand_model}): {text!r}")
            return text, ms

        raise RuntimeError(last_err or "Groq STT failed across all models")

    def close(self) -> None:
        if self._client is not None:
            try:
                self._client.close()
            except Exception:
                pass
            self._client = None


class AsyncMoonshinePreview:
    """Runs MoonshineStreamingSTT on a dedicated worker thread so polling never stalls the VAD loop."""

    def __init__(self, moon: MoonshineStreamingSTT, poll_every_chunks: int = 4) -> None:
        self.moon = moon
        self.poll_every_chunks = max(1, int(poll_every_chunks))
        self._exec = ThreadPoolExecutor(max_workers=1, thread_name_prefix="moonshine-prev")
        self._lock = threading.Lock()
        self._utt_seq = 0
        self._polling = False
        self._pending: list[np.ndarray] = []
        self._latest_text = ""

    def start(self, pre_roll: list[np.ndarray]) -> int:
        with self._lock:
            self._utt_seq += 1
            seq = self._utt_seq
            self._pending = []
            self._latest_text = ""
            self._polling = True
        pr_copy = [c.astype(np.float32, copy=True) for c in pre_roll]

        def _do_start() -> None:
            try:
                self.moon.start_stream()
                if self.moon._stream is not None:
                    for pr in pr_copy:
                        self.moon._stream.add_audio(pr.tolist(), SAMPLE_RATE)
            except Exception:
                pass
            finally:
                with self._lock:
                    if self._utt_seq == seq:
                        self._polling = False

        self._exec.submit(_do_start)
        return seq

    def push(self, chunk_f32: np.ndarray, utt_seq: int) -> None:
        batch: list[np.ndarray] | None = None
        with self._lock:
            if utt_seq != self._utt_seq:
                return
            self._pending.append(chunk_f32.astype(np.float32, copy=True))
            if not self._polling and len(self._pending) >= self.poll_every_chunks:
                batch = self._pending
                self._pending = []
                self._polling = True
        if batch is None:
            return

        def _do_poll() -> None:
            tx = ""
            try:
                if self.moon._stream is not None:
                    for c in batch[:-1]:
                        self.moon._stream.add_audio(c.tolist(), SAMPLE_RATE)
                    tx, _ = self.moon.add_audio_and_poll(batch[-1])
            except Exception:
                tx = ""
            finally:
                with self._lock:
                    if utt_seq == self._utt_seq:
                        if tx:
                            self._latest_text = tx
                        self._polling = False

        self._exec.submit(_do_poll)

    def latest_text(self, utt_seq: int) -> str:
        with self._lock:
            return self._latest_text if utt_seq == self._utt_seq else ""

    def stop_async(self, utt_seq: int) -> None:
        with self._lock:
            if utt_seq != self._utt_seq:
                return
            self._utt_seq += 1
            self._pending = []
            self._latest_text = ""
            self._polling = False

        def _do_stop() -> None:
            try:
                self.moon.stop_and_finalize()
            except Exception:
                pass

        self._exec.submit(_do_stop)

    async def stop_and_finalize(self, utt_seq: int) -> tuple[str, float]:
        with self._lock:
            if utt_seq != self._utt_seq:
                return "", 0.0
            pending = self._pending
            self._pending = []
            self._utt_seq += 1
            self._polling = False
            self._latest_text = ""

        def _do_fin() -> tuple[str, float]:
            try:
                if self.moon._stream is not None and pending:
                    for c in pending:
                        self.moon._stream.add_audio(c.tolist(), SAMPLE_RATE)
                tx, ms = self.moon.stop_and_finalize()
                return tx.strip(), ms
            except Exception:
                return "", 0.0

        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(self._exec, _do_fin)

    async def transcribe_offline(self, audio_f32: np.ndarray) -> tuple[str, float]:
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(self._exec, self.moon.transcribe_offline, audio_f32)

    def close(self) -> None:
        with self._lock:
            self._utt_seq += 1
            self._pending = []
        self._exec.shutdown(wait=False, cancel_futures=True)


class AudioClipRecorder:
    """Always-on (opt-out via --no-record-audio) bounded 16kHz mono PCM16 WAV + manifest.jsonl recorder."""

    def __init__(
        self,
        log_dir: str | Path = "results/desktop_sessions",
        max_clips: int = 200,
        max_clip_s: float = 12.0,
        sample_rate: int = SAMPLE_RATE,
        session_id: str = "",
    ) -> None:
        self.sample_rate = int(sample_rate)
        self.max_clips = max(1, int(max_clips))
        self.max_samples = max(1, int(round(float(max_clip_s) * self.sample_rate)))
        self.session_id = session_id or datetime.now().strftime("%Y%m%d_%H%M%S")
        self.out_dir = Path(log_dir) / f"audio_{self.session_id}"
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self.manifest_path = self.out_dir / "manifest.jsonl"
        self._lock = threading.Lock()
        self._count = 0

    def save_clip(
        self,
        audio_f32: np.ndarray,
        event: str,
        speech_dur_ms: float = 0.0,
        vad_endpoint_ms: float = 0.0,
        vad_metrics: dict[str, Any] | None = None,
        transcript: str = "",
        cmd_id: int = 0,
        stt_engine: str = "",
        stt_ms: float = 0.0,
        stt_confidence: dict[str, Any] | None = None,
    ) -> str | None:
        arr = np.asarray(audio_f32, dtype=np.float32).reshape(-1)
        if arr.size == 0:
            return None
        if arr.size > self.max_samples:
            arr = arr[: self.max_samples]
        with self._lock:
            if self._count >= self.max_clips:
                return None
            self._count += 1
            idx = self._count
            safe_ev = re.sub(r"[^a-z0-9_]+", "_", event.lower()).strip("_") or "clip"
            fname = f"clip_{idx:03d}_{safe_ev}.wav"
            wav_path = self.out_dir / fname
            peak = float(np.max(np.abs(arr)))
            rms = float(np.sqrt(np.mean(arr ** 2)))
            pcm16 = (np.clip(arr, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()
            dur_ms = round(arr.size * 1000.0 / max(1, self.sample_rate), 1)
            rec = {
                "file": fname,
                "ts_utc": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                "event": event,
                "cmd_id": int(cmd_id),
                "transcript": transcript,
                "stt_engine": stt_engine,
                "stt_ms": round(max(0.0, float(stt_ms)), 1),
                "stt_confidence": stt_confidence or {},
                "duration_ms": dur_ms,
                "speech_dur_ms": round(max(0.0, float(speech_dur_ms)), 1),
                "vad_endpoint_ms": round(max(0.0, float(vad_endpoint_ms)), 1),
                "peak": round(peak, 5),
                "rms": round(rms, 5),
                "vad_metrics": vad_metrics or {},
            }
            try:
                with wave.open(str(wav_path), "wb") as wf:
                    wf.setnchannels(1)
                    wf.setsampwidth(2)
                    wf.setframerate(self.sample_rate)
                    wf.writeframes(pcm16)
                with self.manifest_path.open("a", encoding="utf-8") as mf:
                    mf.write(json.dumps(rec, separators=(",", ":"), ensure_ascii=False) + "\n")
                    mf.flush()
            except Exception:
                return None
            return str(wav_path)
