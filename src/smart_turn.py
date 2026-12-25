"""Pure-NumPy + ONNX Runtime acoustic prosody turn detector (`pipecat-ai/smart-turn-v3`).

Uses the 8.7 MB INT8 CPU ONNX Whisper-Tiny prosody model (`smart-turn-v3.2-cpu.onnx`)
with zero PyTorch, librosa, or transformers dependencies. Scores the trailing 8 seconds
of 16 kHz mono audio into P(end_of_turn) in ~10-25 ms CPU to adapt VAD trailing silence:
  - Falling terminal pitch / completed prosody -> tighten silence down to ~192 ms
  - Rising / flat mid-clause pitch -> hold silence longer (up to ~768 ms)
"""

from __future__ import annotations

import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

SAMPLE_RATE = 16000
MAX_AUDIO_S = 8
MAX_SAMPLES = SAMPLE_RATE * MAX_AUDIO_S  # 128,000 samples
N_FFT = 400
HOP_LENGTH = 160
N_MELS = 80
N_FRAMES = 800  # 8 s / 10 ms hop

DEFAULT_SMART_TURN_PATH = Path(".cache/models/smart_turn/smart-turn-v3.2-cpu.onnx")
SMART_TURN_HF_URL = "https://huggingface.co/pipecat-ai/smart-turn-v3/resolve/main/smart-turn-v3.2-cpu.onnx"


def _hz_to_mel_slaney(freq: np.ndarray | float) -> np.ndarray:
    """Slaney mel scale matching OpenAI Whisper / librosa(htk=False)."""
    f = np.asarray(freq, dtype=np.float64)
    min_log_hz = 1000.0
    min_log_mel = min_log_hz / (200.0 / 3.0)  # 15.0
    logstep = np.log(6.4) / 27.0
    linear = f / (200.0 / 3.0)
    log_part = min_log_mel + np.log(np.maximum(f, 1e-12) / min_log_hz) / logstep
    return np.where(f >= min_log_hz, log_part, linear)


def _mel_to_hz_slaney(mels: np.ndarray) -> np.ndarray:
    m = np.asarray(mels, dtype=np.float64)
    min_log_hz = 1000.0
    min_log_mel = min_log_hz / (200.0 / 3.0)
    logstep = np.log(6.4) / 27.0
    linear = m * (200.0 / 3.0)
    log_part = min_log_hz * np.exp(logstep * (m - min_log_mel))
    return np.where(m >= min_log_mel, log_part, linear)


def _build_whisper_mel_filters(
    sr: int = SAMPLE_RATE,
    n_fft: int = N_FFT,
    n_mels: int = N_MELS,
) -> np.ndarray:
    """Build Whisper's (n_mels, 1 + n_fft // 2) Slaney-normalized triangular mel filterbank."""
    n_freqs = 1 + n_fft // 2
    fft_freqs = np.linspace(0.0, sr / 2.0, n_freqs, dtype=np.float64)
    mel_min = float(_hz_to_mel_slaney(0.0))
    mel_max = float(_hz_to_mel_slaney(sr / 2.0))
    mel_pts = np.linspace(mel_min, mel_max, n_mels + 2, dtype=np.float64)
    hz_pts = _mel_to_hz_slaney(mel_pts)
    fdiff = np.diff(hz_pts)
    ramps = hz_pts[:, None] - fft_freqs[None, :]

    filters = np.zeros((n_mels, n_freqs), dtype=np.float64)
    for i in range(n_mels):
        lower = -ramps[i] / np.maximum(fdiff[i], 1e-12)
        upper = ramps[i + 2] / np.maximum(fdiff[i + 1], 1e-12)
        filters[i] = np.maximum(0.0, np.minimum(lower, upper))
    # Slaney area normalization
    enorm = 2.0 / np.maximum(hz_pts[2 : n_mels + 2] - hz_pts[:n_mels], 1e-12)
    filters *= enorm[:, None]
    return filters.astype(np.float32)


def _build_periodic_hann(n_fft: int = N_FFT) -> np.ndarray:
    """Periodic Hann window matching torch.hann_window(N_FFT, periodic=True)."""
    return (0.5 - 0.5 * np.cos(2.0 * np.pi * np.arange(n_fft, dtype=np.float64) / n_fft)).astype(np.float32)


_MEL_FILTERS = _build_whisper_mel_filters()
_HANN_WINDOW = _build_periodic_hann()


def compute_whisper_log_mel(audio_16k: np.ndarray, *, target_frames: int = N_FRAMES) -> np.ndarray:
    """Compute Whisper-compatible log-mel spectrogram shaped (1, 80, 800) float32.

    Left-pads shorter utterances with zeros (or keeps the trailing 8 s) and applies
    Whisper's global peak normalization so Smart Turn v3 matches Hugging Face's
    `WhisperFeatureExtractor` without importing PyTorch or transformers.
    """
    x = np.asarray(audio_16k, dtype=np.float32).reshape(-1)
    if x.size > MAX_SAMPLES:
        x = x[-MAX_SAMPLES:]
    elif x.size < MAX_SAMPLES:
        padded = np.zeros(MAX_SAMPLES, dtype=np.float32)
        padded[MAX_SAMPLES - x.size :] = x
        x = padded

    # Reflect-pad N_FFT//2 on both sides (matching torch.stft(..., center=True, pad_mode='reflect')).
    pad = N_FFT // 2
    x_pad = np.pad(x, (pad, pad), mode="reflect")
    # Frame using zero-copy stride trick: shape (n_frames_raw, N_FFT)
    n_frames_raw = 1 + (x_pad.size - N_FFT) // HOP_LENGTH
    frames = np.lib.stride_tricks.as_strided(
        x_pad,
        shape=(n_frames_raw, N_FFT),
        strides=(x_pad.strides[0] * HOP_LENGTH, x_pad.strides[0]),
    )
    windowed = frames * _HANN_WINDOW[None, :]
    spec = np.fft.rfft(windowed, n=N_FFT, axis=1)
    mag_sq = (spec.real * spec.real + spec.imag * spec.imag).astype(np.float32)
    # Whisper drops the final frame so 128,000 samples yields exactly 800 frames.
    mag_sq = mag_sq[:target_frames].T  # (201, 800)

    mel = _MEL_FILTERS @ mag_sq  # (80, 800)
    log_mel = np.log10(np.maximum(mel, 1e-10))
    max_val = float(log_mel.max())
    log_mel = np.maximum(log_mel, max_val - 8.0)
    log_mel = (log_mel + 4.0) / 4.0
    if log_mel.shape[1] < target_frames:
        out = np.zeros((N_MELS, target_frames), dtype=np.float32)
        out[:, target_frames - log_mel.shape[1] :] = log_mel
        return out[None, :, :]
    return log_mel[None, :, :target_frames].astype(np.float32, copy=False)


@dataclass(frozen=True)
class SmartTurnResult:
    probability: float
    complete: bool
    latency_ms: float


class SmartTurnONNX:
    """Thread-safe local Smart Turn v3.2 CPU ONNX prosody scorer."""

    def __init__(self, model_path: Path | str | None = None, threshold: float = 0.50) -> None:
        env_path = os.environ.get("SEABED_SMART_TURN_MODEL", "").strip()
        self.model_path = Path(model_path or env_path or DEFAULT_SMART_TURN_PATH)
        self.threshold = float(threshold)
        self._sess: Any = None
        self._input_name: str = "input_features"
        self._output_name: str = "logits"
        self._lock = threading.Lock()
        self.load_ms: float = 0.0

    @property
    def available(self) -> bool:
        return self._sess is not None

    def load(self) -> bool:
        with self._lock:
            if self._sess is not None:
                return True
            if not self.model_path.exists():
                return False
            t0 = time.perf_counter_ns()
            try:
                import onnxruntime as ort

                so = ort.SessionOptions()
                so.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
                so.inter_op_num_threads = 1
                so.intra_op_num_threads = min(4, max(1, os.cpu_count() or 2))
                so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
                sess = ort.InferenceSession(str(self.model_path), sess_options=so, providers=["CPUExecutionProvider"])
                self._input_name = sess.get_inputs()[0].name
                self._output_name = sess.get_outputs()[0].name
                self._sess = sess
                self.load_ms = round((time.perf_counter_ns() - t0) / 1_000_000.0, 2)
                return True
            except Exception:
                self._sess = None
                return False

    def score(self, audio_16k: np.ndarray) -> SmartTurnResult | None:
        sess = self._sess
        if sess is None or audio_16k is None or len(audio_16k) < 1600:
            return None
        t0 = time.perf_counter_ns()
        try:
            feats = compute_whisper_log_mel(audio_16k)
            with self._lock:
                raw = sess.run([self._output_name], {self._input_name: feats})[0]
            val = float(np.asarray(raw, dtype=np.float64).reshape(-1)[0])
            # smart-turn-v3.2-cpu.onnx already includes the trailing Sigmoid inside the graph
            # despite naming its output tensor 'logits'; guard only if an alternate export emits raw logits.
            if 0.0 <= val <= 1.0:
                prob = val
            elif val >= 0.0:
                prob = 1.0 / (1.0 + np.exp(-val))
            else:
                ez = np.exp(val)
                prob = float(ez / (1.0 + ez))
            ms = round((time.perf_counter_ns() - t0) / 1_000_000.0, 2)
            return SmartTurnResult(
                probability=round(float(prob), 4),
                complete=bool(prob >= self.threshold),
                latency_ms=ms,
            )
        except Exception:
            return None
