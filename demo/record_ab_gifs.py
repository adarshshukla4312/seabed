"""In-repo Playwright + ffmpeg/Pillow animated GIF recorder for all 24 Seabed A/B artifacts.

Starts an ephemeral local uvicorn server serving demo.ab_studio.create_studio_app(),
drives real DOM interactions and mid-flight interruptions across all 6 design surfaces
(A & B) and all 6 custom interactions (A & B), assembles looping animated GIFs via
ffmpeg 2-pass palettegen/paletteuse (with Pillow fallback), verifies every GIF with
Pillow, and writes results/ab_gifs/manifest.json.

Usage:
  .\.venv\Scripts\python.exe -m demo.record_ab_gifs
  .\.venv\Scripts\python.exe -m demo.record_ab_gifs --only design_01_logo_system
  .\.venv\Scripts\python.exe -m demo.record_ab_gifs --verify-only
"""

from __future__ import annotations

import argparse
import asyncio
import json
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

import numpy as np
import uvicorn
from PIL import Image
from playwright.async_api import Page, async_playwright

from demo.ab_assets import ALL_CATALOG, DESIGN_CATALOG, INTERACTION_CATALOG
from demo.ab_studio import create_studio_app
from src.config import resolve_browser_launch_kwargs

ROOT = Path(__file__).resolve().parent.parent
GIFS_DIR = ROOT / "results" / "ab_gifs"
MANIFEST_PATH = GIFS_DIR / "manifest.json"


async def _sample_frames(
    page: Page,
    frames_dir: Path,
    frame_counter: list[int],
    count: int,
    fps: int,
) -> None:
    """Capture `count` PNG frames paced roughly at `fps` inside `frames_dir`."""
    interval = 1.0 / max(1, fps)
    for _ in range(count):
        t0 = time.perf_counter()
        frame_counter[0] += 1
        fp = frames_dir / f"frame_{frame_counter[0]:04d}.png"
        await page.screenshot(path=str(fp), type="png")
        elapsed = time.perf_counter() - t0
        rem = interval - elapsed
        if rem > 0.005:
            await asyncio.sleep(rem)


async def _choreograph_item(
    page: Page,
    item_id: str,
    kind: str,
    frames_dir: Path,
    fps: int,
) -> int:
    """Execute real DOM interactions & mid-flight interrupts while sampling frames."""
    counter = [0]

    if item_id == "design_01_logo_system":
        await _sample_frames(page, frames_dir, counter, 1, fps)
        await page.hover("#logo-stage")
        await _sample_frames(page, frames_dir, counter, 2, fps)
        for st in ("HEARING", "THINKING", "ACTING", "ABORTED", "LISTENING", "HEARING", "ACTING", "ABORTED", "LISTENING"):
            await page.click(f'.st-btn[data-state="{st}"]')
            await _sample_frames(page, frames_dir, counter, 2, fps)
        await page.click('[data-testid="trigger-btn"]')
        await _sample_frames(page, frames_dir, counter, 2, fps)

    elif item_id == "design_02_landing_page":
        await _sample_frames(page, frames_dir, counter, 2, fps)
        await page.hover('[data-testid="trigger-btn"]')
        await page.click('[data-testid="trigger-btn"]')
        await _sample_frames(page, frames_dir, counter, 4, fps)
        for _ in range(4):
            await page.evaluate("window.scrollBy(0, 105)")
            await _sample_frames(page, frames_dir, counter, 2, fps)
        await page.click('button:has-text("Theme")')
        await _sample_frames(page, frames_dir, counter, 4, fps)
        for _ in range(3):
            await page.evaluate("window.scrollBy(0, -140)")
            await _sample_frames(page, frames_dir, counter, 2, fps)
        await page.click('button:has-text("Theme")')
        await _sample_frames(page, frames_dir, counter, 3, fps)

    elif item_id == "design_03_bento_showcase":
        await _sample_frames(page, frames_dir, counter, 2, fps)
        await page.click('[data-testid="trigger-btn"]')
        await _sample_frames(page, frames_dir, counter, 4, fps)
        await page.click('[data-testid="trigger-btn"]')
        await _sample_frames(page, frames_dir, counter, 4, fps)
        await page.click('button:has-text("Toggle Light / Dark")')
        await _sample_frames(page, frames_dir, counter, 4, fps)
        await page.click('[data-testid="trigger-btn"]')
        await _sample_frames(page, frames_dir, counter, 4, fps)
        await page.click('button:has-text("Toggle Light / Dark")')
        await _sample_frames(page, frames_dir, counter, 4, fps)

    elif item_id == "design_04_component_library":
        await _sample_frames(page, frames_dir, counter, 2, fps)
        for cat in ("Actions", "Inputs", "Data Display"):
            await page.click(f'.toc-btn[data-cat="{cat}"]')
            await _sample_frames(page, frames_dir, counter, 4, fps)
        await page.click('[data-testid="theme-btn"]')
        await _sample_frames(page, frames_dir, counter, 4, fps)
        await page.click('.toc-btn[data-cat="Feedback"]')
        await _sample_frames(page, frames_dir, counter, 3, fps)
        await page.click('[data-testid="theme-btn"]')
        await _sample_frames(page, frames_dir, counter, 3, fps)

    elif item_id == "design_05_app_screen":
        # Wait briefly so initDash() finishes fetching /api/summary and starts S1
        await asyncio.sleep(0.25)
        await _sample_frames(page, frames_dir, counter, 8, fps)
        await page.click('.ctl-btn[data-scene="S3"]')
        await _sample_frames(page, frames_dir, counter, 8, fps)
        await page.click('.ctl-btn[data-scene="S4"]')
        await _sample_frames(page, frames_dir, counter, 9, fps)

    elif item_id == "design_06_hud_pill":
        await _sample_frames(page, frames_dir, counter, 1, fps)
        for _ in range(2):
            await page.click('[data-testid="trigger-btn"]')
            await _sample_frames(page, frames_dir, counter, 3, fps)
            await page.click('[data-testid="trigger-btn"]')
            await _sample_frames(page, frames_dir, counter, 4, fps)
            await page.click('[data-testid="trigger-btn"]')
            await _sample_frames(page, frames_dir, counter, 4, fps)
            await page.click('button:has-text("STOP")')
            await _sample_frames(page, frames_dir, counter, 2, fps)

    elif item_id == "interaction_01_canopy_ripcord_abort":
        await _sample_frames(page, frames_dir, counter, 1, fps)
        box = await page.locator('[data-testid="ripcord-target"]').bounding_box()
        assert box is not None
        cx = box["x"] + box["width"] * 0.5
        cy = box["y"] + box["height"] * 0.5
        # Pull/hold to ~45% then release early -> snaps back cleanly
        await page.mouse.move(cx, cy)
        await page.mouse.down()
        await _sample_frames(page, frames_dir, counter, 6, fps)
        await page.mouse.up()
        await _sample_frames(page, frames_dir, counter, 3, fps)
        # Hold to 100% -> EPOCH_CANCELLED
        await page.mouse.down()
        await _sample_frames(page, frames_dir, counter, 14, fps)
        await page.mouse.up()
        await _sample_frames(page, frames_dir, counter, 2, fps)
        await page.click('[data-testid="reset-btn"]')
        await _sample_frames(page, frames_dir, counter, 2, fps)

    elif item_id == "interaction_02_dropzone_target_lock":
        await _sample_frames(page, frames_dir, counter, 1, fps)
        await page.click("#lz-b")
        await _sample_frames(page, frames_dir, counter, 4, fps)
        # Interrupt mid-flight back to Alpha
        await page.click("#lz-a")
        await _sample_frames(page, frames_dir, counter, 4, fps)
        # Lock Bravo and settle
        await page.click("#lz-b")
        await _sample_frames(page, frames_dir, counter, 6, fps)
        await page.click("#lz-a")
        await _sample_frames(page, frames_dir, counter, 5, fps)

    elif item_id == "interaction_03_bargein_wind_shear":
        await _sample_frames(page, frames_dir, counter, 2, fps)
        await page.click('[data-testid="trigger-btn"]')
        await _sample_frames(page, frames_dir, counter, 2, fps)
        # Overlapping barge-in at ~40%
        await page.click('[data-testid="interrupt-btn"]')
        await _sample_frames(page, frames_dir, counter, 2, fps)
        await page.click('[data-testid="interrupt-btn"]')
        await _sample_frames(page, frames_dir, counter, 10, fps)
        await page.click('[data-testid="reset-btn"]')
        await _sample_frames(page, frames_dir, counter, 5, fps)

    elif item_id == "interaction_04_altimeter_mode_dial":
        await _sample_frames(page, frames_dir, counter, 2, fps)
        await page.click('.dial-tab[data-idx="2"]')
        await _sample_frames(page, frames_dir, counter, 4, fps)
        # Interrupt at ~35-45% to tab 5 (idx 4)
        await page.click('.dial-tab[data-idx="4"]')
        await _sample_frames(page, frames_dir, counter, 5, fps)
        await page.click('.dial-tab[data-idx="1"]')
        await _sample_frames(page, frames_dir, counter, 7, fps)
        await page.click('.dial-tab[data-idx="0"]')
        await _sample_frames(page, frames_dir, counter, 5, fps)

    elif item_id == "interaction_05_thermal_voice_ribbon":
        await _sample_frames(page, frames_dir, counter, 2, fps)
        await page.click("#ribbon-pill")
        await _sample_frames(page, frames_dir, counter, 8, fps)
        await page.click("#cmd-input")
        await page.keyboard.press("Control+A")
        await page.keyboard.type("Click Green Target", delay=20)
        await _sample_frames(page, frames_dir, counter, 4, fps)
        await page.keyboard.press("Escape")
        await _sample_frames(page, frames_dir, counter, 6, fps)
        await page.click('[data-testid="trigger-btn"]')
        await _sample_frames(page, frames_dir, counter, 5, fps)

    elif item_id == "interaction_06_freefall_trace_drawer":
        await _sample_frames(page, frames_dir, counter, 2, fps)
        await page.click('button:has-text("Open Trace Sheet")')
        await _sample_frames(page, frames_dir, counter, 7, fps)
        box = await page.locator("#drawer-sheet").bounding_box()
        assert box is not None
        cx = box["x"] + box["width"] * 0.5
        start_y = box["y"] + 16
        # Drag upward (rubber-band over-drag damping)
        await page.mouse.move(cx, start_y)
        await page.mouse.down()
        for dy in (-12, -24, -36, -44):
            await page.mouse.move(cx, start_y + dy)
            await _sample_frames(page, frames_dir, counter, 1, fps)
        # Drag down ~30% and release -> snaps back open
        for dy in (-20, 10, 32, 48):
            await page.mouse.move(cx, start_y + dy)
            await _sample_frames(page, frames_dir, counter, 1, fps)
        await page.mouse.up()
        await _sample_frames(page, frames_dir, counter, 5, fps)
        # Fast flick down -> velocity > 0.11 px/ms dismisses drawer
        box2 = await page.locator("#drawer-sheet").bounding_box()
        assert box2 is not None
        fy = box2["y"] + 16
        await page.mouse.move(cx, fy)
        await page.mouse.down()
        await page.mouse.move(cx, fy + 125, steps=2)
        await page.mouse.up()
        await _sample_frames(page, frames_dir, counter, 6, fps)

    else:
        raise KeyError(f"No choreography defined for {kind}/{item_id}")

    return counter[0]


def _assemble_gif_ffmpeg(frames_dir: Path, out_gif: Path, fps: int) -> bool:
    """Assemble PNG sequence into looping GIF via ffmpeg 2-pass palettegen + paletteuse."""
    if not shutil.which("ffmpeg"):
        return False
    palette_path = frames_dir / "palette.png"
    input_pattern = str(frames_dir / "frame_%04d.png")
    try:
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-loglevel",
                "error",
                "-framerate",
                str(fps),
                "-i",
                input_pattern,
                "-vf",
                "palettegen=stats_mode=diff",
                str(palette_path),
            ],
            check=True,
        )
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-loglevel",
                "error",
                "-framerate",
                str(fps),
                "-i",
                input_pattern,
                "-i",
                str(palette_path),
                "-lavfi",
                "paletteuse=dither=sierra2_4a",
                "-loop",
                "0",
                str(out_gif),
            ],
            check=True,
        )
        return out_gif.exists() and out_gif.stat().st_size > 0
    except subprocess.CalledProcessError:
        return False


def _assemble_gif_pillow(frames_dir: Path, out_gif: Path, fps: int) -> None:
    """Fallback animated GIF assembly using Pillow."""
    pngs = sorted(frames_dir.glob("frame_*.png"))
    if not pngs:
        raise RuntimeError(f"No PNG frames found in {frames_dir}")
    imgs = [Image.open(p).convert("P", palette=Image.Palette.ADAPTIVE, colors=256) for p in pngs]
    duration_ms = max(20, int(round(1000.0 / max(1, fps))))
    imgs[0].save(
        out_gif,
        format="GIF",
        save_all=True,
        append_images=imgs[1:],
        duration=duration_ms,
        loop=0,
        optimize=True,
    )
    for im in imgs:
        im.close()


def verify_gif(gif_path: Path, item_id: str, kind: str, variant: str, fps: int) -> dict[str, Any]:
    """Verify an animated GIF via Pillow and return manifest metadata."""
    if not gif_path.exists():
        raise FileNotFoundError(f"Missing GIF: {gif_path}")
    size_bytes = gif_path.stat().st_size
    if size_bytes <= 4096:
        raise AssertionError(f"GIF too small ({size_bytes} bytes): {gif_path.name}")

    with Image.open(gif_path) as img:
        if img.format != "GIF":
            raise AssertionError(f"Expected format GIF, got {img.format!r} for {gif_path.name}")
        if not getattr(img, "is_animated", False):
            raise AssertionError(f"GIF is not animated: {gif_path.name}")
        n_frames = int(getattr(img, "n_frames", 1))
        if n_frames < 10:
            raise AssertionError(f"Expected >= 10 frames, got {n_frames} for {gif_path.name}")
        width, height = img.size

        total_dur_ms = 0
        diffs: list[float] = []
        prev_arr: np.ndarray | None = None
        for idx in range(n_frames):
            img.seek(idx)
            total_dur_ms += int(img.info.get("duration", round(1000.0 / max(1, fps))))
            arr = np.asarray(img.convert("RGB"), dtype=np.float32)
            if prev_arr is not None:
                diffs.append(float(np.mean(np.abs(arr - prev_arr))))
            prev_arr = arr

    frame_diff_mean = float(np.mean(diffs)) if diffs else 0.0
    if frame_diff_mean <= 0.5:
        raise AssertionError(
            f"GIF motion diff too low ({frame_diff_mean:.3f} <= 0.5) for {gif_path.name}"
        )

    return {
        "item_id": item_id,
        "kind": kind,
        "variant": variant,
        "filename": gif_path.name,
        "width": width,
        "height": height,
        "n_frames": n_frames,
        "fps": fps,
        "duration_ms": total_dur_ms,
        "size_bytes": size_bytes,
        "frame_diff_mean": round(frame_diff_mean, 3),
        "verified": True,
    }


def _motion_scale_for(item_id: str) -> float:
    if item_id == "design_01_logo_system":
        return 1.0
    if item_id == "design_05_app_screen":
        return 1.5
    if item_id == "design_06_hud_pill":
        return 2.0
    if item_id == "interaction_01_canopy_ripcord_abort":
        return 1.2
    if item_id == "interaction_02_dropzone_target_lock":
        return 2.5
    if item_id in ("interaction_04_altimeter_mode_dial", "interaction_05_thermal_voice_ribbon", "interaction_06_freefall_trace_drawer"):
        return 4.0
    return 3.5


def _viewport_for(item_id: str, kind: str) -> tuple[int, int]:
    if item_id == "design_01_logo_system":
        return (900, 470)
    if item_id == "design_05_app_screen":
        return (1120, 700)
    if item_id == "design_06_hud_pill":
        return (840, 520)
    if kind == "design":
        return (960, 600)
    return (640, 420)


async def record_all(
    only: str | None = None,
    fps: int = 12,
    port: int = 8783,
) -> list[dict[str, Any]]:
    GIFS_DIR.mkdir(parents=True, exist_ok=True)
    items = list(ALL_CATALOG)
    if only:
        targets = {x.strip() for x in only.split(",") if x.strip()}
        items = [it for it in items if it["id"] in targets]
        if not items:
            raise ValueError(f"No matching item_id for --only {only!r}")

    app = create_studio_app()
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    th = threading.Thread(target=srv.run, daemon=True)
    th.start()
    deadline = time.time() + 8.0
    while time.time() < deadline and not srv.started:
        time.sleep(0.02)
    if not srv.started:
        raise RuntimeError(f"Uvicorn server failed to start on port {port}")

    existing_by_file: dict[str, dict[str, Any]] = {}
    if MANIFEST_PATH.exists() and only:
        try:
            old = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
            for entry in old.get("gifs", []):
                existing_by_file[entry["filename"]] = entry
        except Exception:
            pass

    results: list[dict[str, Any]] = []
    try:
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(**resolve_browser_launch_kwargs())
            try:
                for item in items:
                    iid = item["id"]
                    kind = item["kind"]
                    vw, vh = _viewport_for(iid, kind)
                    mscale = _motion_scale_for(iid)
                    for variant in ("a", "b"):
                        out_gif = GIFS_DIR / f"{iid}_{variant}.gif"
                        url = f"http://127.0.0.1:{port}/preview/{kind}/{iid}/{variant}?capture=1&motion_scale={mscale}"
                        with tempfile.TemporaryDirectory(prefix=f"seabed_{iid}_{variant}_") as tmp:
                            tmp_dir = Path(tmp)
                            page = await browser.new_page(viewport={"width": vw, "height": vh})
                            try:
                                await page.goto(url, wait_until="domcontentloaded")
                                await asyncio.sleep(0.20)
                                n_cap = await _choreograph_item(page, iid, kind, tmp_dir, fps=fps)
                            finally:
                                await page.close()

                            used_ffmpeg = _assemble_gif_ffmpeg(tmp_dir, out_gif, fps=fps)
                            if not used_ffmpeg:
                                _assemble_gif_pillow(tmp_dir, out_gif, fps=fps)

                        meta = verify_gif(out_gif, item_id=iid, kind=kind, variant=variant, fps=fps)
                        results.append(meta)
                        existing_by_file[meta["filename"]] = meta
                        print(
                            f"[OK] {meta['filename']}: {meta['width']}x{meta['height']}, "
                            f"{meta['n_frames']}f ({n_cap} captured), {meta['size_bytes']/1024:.1f} KB, "
                            f"diff={meta['frame_diff_mean']:.2f}"
                        )
            finally:
                await browser.close()
    finally:
        srv.should_exit = True
        th.join(timeout=3.0)

    ordered_entries: list[dict[str, Any]] = []
    for item in ALL_CATALOG:
        for variant in ("a", "b"):
            fname = f"{item['id']}_{variant}.gif"
            if fname in existing_by_file:
                ordered_entries.append(existing_by_file[fname])

    manifest = {
        "total": len(ordered_entries),
        "verified_count": sum(1 for e in ordered_entries if e.get("verified")),
        "designs": len(DESIGN_CATALOG) * 2,
        "interactions": len(INTERACTION_CATALOG) * 2,
        "gifs": ordered_entries,
    }
    MANIFEST_PATH.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"Wrote {MANIFEST_PATH} ({manifest['verified_count']}/{manifest['total']} verified)")
    return ordered_entries


def verify_only(fps: int = 12) -> list[dict[str, Any]]:
    """Verify all 24 expected GIFs on disk and refresh results/ab_gifs/manifest.json."""
    entries: list[dict[str, Any]] = []
    for item in ALL_CATALOG:
        for variant in ("a", "b"):
            fname = f"{item['id']}_{variant}.gif"
            meta = verify_gif(GIFS_DIR / fname, item_id=item["id"], kind=item["kind"], variant=variant, fps=fps)
            entries.append(meta)
            print(
                f"[VERIFIED] {meta['filename']}: {meta['width']}x{meta['height']}, "
                f"{meta['n_frames']}f, {meta['size_bytes']/1024:.1f} KB, diff={meta['frame_diff_mean']:.2f}"
            )
    manifest = {
        "total": len(entries),
        "verified_count": len(entries),
        "designs": len(DESIGN_CATALOG) * 2,
        "interactions": len(INTERACTION_CATALOG) * 2,
        "gifs": entries,
    }
    MANIFEST_PATH.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"Verified all {len(entries)}/24 GIFs -> {MANIFEST_PATH}")
    return entries


def main() -> int:
    parser = argparse.ArgumentParser(description="Record & verify all 24 Seabed A/B animated GIFs.")
    parser.add_argument("--only", type=str, default=None, help="Record only specific item_id(s), comma-separated.")
    parser.add_argument("--verify-only", action="store_true", help="Only verify existing 24 GIFs and refresh manifest.")
    parser.add_argument("--fps", type=int, default=12, help="Target GIF frame rate (default: 12).")
    parser.add_argument("--port", type=int, default=8783, help="Ephemeral localhost port (default: 8783).")
    args = parser.parse_args()

    if args.verify_only:
        verify_only(fps=args.fps)
        return 0

    asyncio.run(record_all(only=args.only, fps=args.fps, port=args.port))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
