"""Generate deterministic 16 kHz mono 16-bit PCM WAV replay clips using espeak-ng + ffmpeg."""

from __future__ import annotations

import subprocess
import wave
from pathlib import Path

import numpy as np

OUT_DIR = Path(__file__).resolve().parent / "replay_audio"


def _synth_wav(text: str, out_path: Path, speed: int = 165) -> None:
    raw = out_path.with_suffix(".raw.wav")
    subprocess.run(["espeak-ng", "-s", str(speed), "-v", "en-us", "-w", str(raw), text], check=True)
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-loglevel",
            "error",
            "-i",
            str(raw),
            "-ar",
            "16000",
            "-ac",
            "1",
            "-sample_fmt",
            "s16",
            str(out_path),
        ],
        check=True,
    )
    raw.unlink(missing_ok=True)


def _concat_with_pause(part1: Path, pause_ms: int, part2: Path, out_path: Path) -> None:
    def read_pcm(p: Path) -> np.ndarray:
        with wave.open(str(p), "rb") as w:
            assert w.getframerate() == 16000 and w.getnchannels() == 1
            return np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)

    a = read_pcm(part1)
    b = read_pcm(part2)
    sil = np.zeros(int(16000 * pause_ms / 1000), dtype=np.int16)
    lead = np.zeros(int(16000 * 120 / 1000), dtype=np.int16)
    tail = np.zeros(int(16000 * 250 / 1000), dtype=np.int16)
    combined = np.concatenate([lead, a, sil, b, tail])
    with wave.open(str(out_path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(combined.tobytes())


def _write_silence(out_path: Path, seconds: float = 5.0, noise_amp: int = 12) -> None:
    rng = np.random.default_rng(42)
    n = int(16000 * seconds)
    samples = rng.integers(-noise_amp, noise_amp + 1, size=n, dtype=np.int16)
    with wave.open(str(out_path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(samples.tobytes())


def wav_duration_ms(path: Path) -> float:
    with wave.open(str(path), "rb") as w:
        return round(w.getnframes() / w.getframerate() * 1000.0, 1)


def generate_all(out_dir: Path = OUT_DIR) -> dict[str, float]:
    out_dir.mkdir(parents=True, exist_ok=True)
    _synth_wav("Click the deploy app button.", out_dir / "s1_click_deploy.wav", speed=175)
    _synth_wav("Click workspace input, type scogo, and click deploy app.", out_dir / "s6_fill_form.wav", speed=175)

    p1 = out_dir / "_s4_part1.wav"
    p2 = out_dir / "_s4_part2.wav"
    _synth_wav("Click the blue button.", p1, speed=175)
    _synth_wav("Wait, cancel, click the green button.", p2, speed=180)
    _concat_with_pause(p1, 220, p2, out_dir / "s4_barge_in.wav")
    p1.unlink(missing_ok=True)
    p2.unlink(missing_ok=True)

    # 5s ambient silence clip (looped during 60s S5 test)
    _write_silence(out_dir / "silence_5s.wav", seconds=5.0)

    return {
        p.name: wav_duration_ms(p)
        for p in sorted(out_dir.glob("*.wav"))
    }


if __name__ == "__main__":
    summary = generate_all()
    for name, ms in summary.items():
        print(f"Generated {name:26s} {ms:7.1f} ms")
