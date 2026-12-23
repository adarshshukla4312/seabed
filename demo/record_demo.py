"""Record a crisp split-screen demo video (results/demo_split_screen.mp4) using Playwright + ffmpeg.

Cycles cleanly through:
  S1 (Static Target Latency Race) -> S6 (3-Step Streaming Form) ->
  S3 (Modal Interrupt Abort) -> S4 (Mid-Sentence Barge-In) -> S5 (60s Idle $0 Burn)
Driven directly by real benchmark JSONL summary data from /api/summary.
"""

from __future__ import annotations

import asyncio
import subprocess
import threading
import time
from pathlib import Path

import uvicorn
from playwright.async_api import async_playwright

from demo.web_dashboard import create_dashboard_app
from src.config import resolve_browser_launch_kwargs

OUT_DIR = Path(__file__).resolve().parent.parent / "results"
FRAMES_DIR = Path(__file__).resolve().parent / "frames"


async def record(out_mp4: Path = OUT_DIR / "demo_split_screen.mp4", fps: int = 12) -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    FRAMES_DIR.mkdir(parents=True, exist_ok=True)
    for old in FRAMES_DIR.glob("*.png"):
        old.unlink()

    app = create_dashboard_app()
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=8781, log_level="warning"))
    th = threading.Thread(target=srv.run, daemon=True)
    th.start()
    deadline = time.time() + 5.0
    while time.time() < deadline and not srv.started:
        time.sleep(0.02)

    scenes = [
        ("S1", 3.6),
        ("S6", 4.0),
        ("S3", 3.0),
        ("S4", 3.2),
        ("S5", 4.2),
    ]
    frame_idx = 0
    keyframes: list[tuple[str, Path]] = []
    try:
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(**resolve_browser_launch_kwargs())
            page = await browser.new_page(viewport={"width": 1280, "height": 720})
            for sc, dur_s in scenes:
                await page.goto(f"http://127.0.0.1:8781/?scene={sc}")
                await asyncio.sleep(0.15)
                n_frames = int(dur_s * fps)
                for k in range(n_frames):
                    frame_idx += 1
                    fp = FRAMES_DIR / f"frame_{frame_idx:04d}.png"
                    await page.screenshot(path=str(fp), type="png")
                    if k == int(n_frames * 0.72):
                        kf = OUT_DIR / f"demo_keyframe_{sc}.png"
                        kf.write_bytes(fp.read_bytes())
                        keyframes.append((sc, kf))
                    await asyncio.sleep(1.0 / fps)
            await browser.close()
    finally:
        srv.should_exit = True
        th.join(timeout=3.0)

    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-loglevel",
            "error",
            "-framerate",
            str(fps),
            "-i",
            str(FRAMES_DIR / "frame_%04d.png"),
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-crf",
            "22",
            "-movflags",
            "+faststart",
            str(out_mp4),
        ],
        check=True,
    )
    # Clean raw PNG sequence to keep repo lean
    for old in FRAMES_DIR.glob("*.png"):
        old.unlink()
    print(f"Recorded {out_mp4} ({out_mp4.stat().st_size / 1024:.1f} KB, {frame_idx} frames @ {fps} fps)")
    for sc, kf in keyframes:
        print(f"  keyframe {sc}: {kf}")


if __name__ == "__main__":
    asyncio.run(record())
