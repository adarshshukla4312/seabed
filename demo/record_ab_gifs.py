"""Automated Playwright + ffmpeg 2-pass palette GIF recorder for Seabed A/B showcase.

Records crisp, visibly animated GIFs for all 6 design surfaces (A & B) and all 6
bespoke skydive-inspired interactions (A & B) into `results/ab_gifs/` along with
`results/ab_gifs/manifest.json` containing dimensions, frame count, duration,
size, and inter-frame pixel-diff motion verification.

Usage:
    .venv/bin/python -m demo.record_ab_gifs
    .venv/bin/python -m demo.record_ab_gifs --only hero
    .venv/bin/python -m demo.record_ab_gifs --critic-dir /tmp/seabed_critic
"""

from __future__ import annotations

import argparse
import json
import shutil
import socket
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

import numpy as np
import uvicorn
from PIL import Image
from playwright.sync_api import sync_playwright

from demo.web_dashboard import create_dashboard_app
from design.seabed_tokens import INTERACTION_IDS, SURFACE_IDS

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "results" / "ab_gifs"


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _start_server(port: int) -> tuple[uvicorn.Server, threading.Thread]:
    app = create_dashboard_app()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10.0
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.05)
    return server, thread


def _encode_gif_2pass(frames_dir: Path, out_gif: Path, fps: int) -> None:
    palette = frames_dir / "palette.png"
    pattern = str(frames_dir / "frame_%04d.png")
    vf_pal = f"fps={fps},palettegen=stats_mode=diff:max_colors=256"
    vf_use = f"fps={fps}[x];[x][1:v]paletteuse=dither=sierra2_4a:diff_mode=rectangle"
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-framerate", str(fps), "-i", pattern, "-vf", vf_pal, str(palette)],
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
            pattern,
            "-i",
            str(palette),
            "-lavfi",
            vf_use,
            "-loop",
            "0",
            str(out_gif),
        ],
        check=True,
    )


def _verify_gif_motion(gif_path: Path) -> dict[str, Any]:
    with Image.open(gif_path) as im:
        n_frames = getattr(im, "n_frames", 1)
        width, height = im.size
        total_ms = 0
        diffs: list[float] = []
        prev: np.ndarray | None = None
        for idx in range(n_frames):
            im.seek(idx)
            total_ms += int(im.info.get("duration", 67))
            arr = np.asarray(im.convert("RGB"), dtype=np.float32)
            if prev is not None:
                diffs.append(float(np.mean(np.abs(arr - prev))))
            prev = arr
        nonzero = sum(1 for d in diffs if d > 0.15)
        mean_diff = float(sum(diffs) / max(1, len(diffs)))
        max_diff = float(max(diffs) if diffs else 0.0)
        return {
            "width": width,
            "height": height,
            "frame_count": n_frames,
            "duration_s": round(total_ms / 1000.0, 2),
            "size_bytes": gif_path.stat().st_size,
            "mean_interframe_diff": round(mean_diff, 4),
            "max_interframe_diff": round(max_diff, 4),
            "nonzero_diff_frames": nonzero,
            "motion_verified": bool(n_frames >= 12 and nonzero >= 3 and max_diff > 0.4),
        }


def _record_item(
    page: Any,
    base_url: str,
    kind: str,
    item_id: str,
    variant: str,
    out_dir: Path,
    fps: int = 12,
    critic_dir: Path | None = None,
) -> dict[str, Any]:
    vw, vh = (960, 620) if kind == "surface" else (880, 650)
    page.set_viewport_size({"width": vw, "height": vh})
    url = f"{base_url}/{kind}/{item_id}?variant={variant}&theme=light&embedded=1"
    page.goto(url, wait_until="networkidle")
    page.evaluate("() => document.fonts ? document.fonts.ready : Promise.resolve()")
    page.wait_for_timeout(160)

    tmp_dir = Path(tempfile.mkdtemp(prefix=f"sb_gif_{kind}_{item_id}_{variant}_"))
    try:
        frame_idx = 0

        def snap(count: int, step_ms: int = 65) -> None:
            nonlocal frame_idx
            for _ in range(count):
                page.screenshot(path=str(tmp_dir / f"frame_{frame_idx:04d}.png"))
                frame_idx += 1
                if step_ms > 0:
                    page.wait_for_timeout(step_ms)

        # Phase 1: Calm resting state
        snap(4, 55)
        start_kf = 1

        # Phase 2 & 3: Synchronized choreography proving distinct START -> MID -> END states
        if kind == "interaction":
            if item_id == "altitude-switch":
                # START: Voice (0) -> MID: Gemini Live (2) settled -> END: R0 vs R7 (3) + PhaseTrace settled
                page.evaluate("() => window.SeabedStage && window.SeabedStage.interrupt()")
                snap(9, 65)
                mid_kf = frame_idx - 1
                page.evaluate("() => window.SeabedStage && window.SeabedStage.trigger()")
                snap(12, 65)
                end_kf = frame_idx - 1
            elif item_id == "thermal-lift":
                # START: LISTENING -> MID: HEARING/FINISHING active thermal lift -> END: THINKING dispatched
                page.evaluate("() => window.SeabedStage && window.SeabedStage.trigger()")
                snap(2, 40)
                mid_kf = frame_idx - 1
                snap(16, 65)
                end_kf = frame_idx - 1
            elif item_id == "wind-shear-cut":
                # START: Plan alpha active -> MID: CANCELLING shear-cut flash -> END: Plan beta locked epoch=2
                page.evaluate("() => window.SeabedStage && window.SeabedStage.trigger()")
                snap(2, 35)
                mid_kf = frame_idx - 1
                snap(14, 65)
                end_kf = frame_idx - 1
                page.evaluate("() => window.SeabedStage && window.SeabedStage.interrupt()")
                snap(5, 65)
            elif item_id == "dropzone-lock":
                # START: Pill overlapping #14 -> MID: Pill tucked 84px down + corner brackets -> END: Touchdown + restored pill
                page.evaluate("() => window.SeabedStage && window.SeabedStage.trigger()")
                snap(3, 45)
                mid_kf = frame_idx - 1
                snap(15, 65)
                end_kf = frame_idx - 1
            elif item_id == "canopy-flare":
                # START: Armed -> MID: Modal + Flare Arrest (synchronized MAD 41.8, pre-ASK) -> END: ASK Sheet settled
                page.evaluate("() => window.SeabedStage && window.SeabedStage.trigger()")
                snap(2, 35)
                mid_kf = frame_idx - 1
                snap(14, 65)
                end_kf = frame_idx - 1
                page.evaluate("() => window.SeabedStage && window.SeabedStage.reset()")
                snap(4, 60)
            elif item_id == "still-air-drift":
                # START: Rung 1 idle -> MID: Rung 4 (5.0s glide, $0.00/hr) -> END: 8.4% Scene Shift WAKE Rung 1
                page.evaluate("() => window.SeabedStage && window.SeabedStage.trigger()")
                snap(12, 65)
                mid_kf = frame_idx - 1
                page.evaluate("() => window.SeabedStage && window.SeabedStage.interrupt()")
                snap(10, 65)
                end_kf = frame_idx - 1
            else:
                page.evaluate("() => window.SeabedStage && window.SeabedStage.trigger()")
                snap(10, 65)
                mid_kf = frame_idx - 1
                page.evaluate("() => window.SeabedStage && window.SeabedStage.interrupt()")
                snap(10, 65)
                end_kf = frame_idx - 1
        else:
            page.evaluate("() => window.SeabedStage && window.SeabedStage.trigger()")
            snap(10, 75)
            mid_kf = frame_idx - 1
            page.evaluate("() => window.SeabedStage && window.SeabedStage.trigger()")
            snap(8, 75)
            if item_id in ("tokens", "hero", "logo-system"):
                page.evaluate("() => window.__seabedApplyTheme && window.__seabedApplyTheme('dark')")
                snap(6, 75)
                page.evaluate("() => window.__seabedApplyTheme && window.__seabedApplyTheme('light')")
                snap(5, 70)
            else:
                page.evaluate("() => window.SeabedStage && window.SeabedStage.trigger()")
                snap(7, 75)
            end_kf = frame_idx - 1

        filename = f"{kind}_{item_id}_{variant}.gif"
        out_gif = out_dir / filename
        _encode_gif_2pass(tmp_dir, out_gif, fps=fps)
        stats = _verify_gif_motion(out_gif)

        if critic_dir is not None:
            kf_dir = critic_dir / "keyframes"
            kf_dir.mkdir(parents=True, exist_ok=True)
            for tag, idx in (("start", start_kf), ("mid", mid_kf), ("end", end_kf)):
                src_f = tmp_dir / f"frame_{idx:04d}.png"
                if src_f.exists():
                    shutil.copy2(src_f, kf_dir / f"{kind}_{item_id}_{variant}_{tag}.png")

        return {
            "id": item_id,
            "kind": kind,
            "variant": variant,
            "filename": filename,
            "path": f"results/ab_gifs/{filename}",
            "fps": fps,
            **stats,
        }
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def capture_critic_screenshots(page: Any, base_url: str, critic_dir: Path) -> None:
    """Capture desktop (1280x720) and mobile (375x812) screenshots for visual critique."""
    desk = critic_dir / "desktop"
    mob = critic_dir / "mobile"
    desk.mkdir(parents=True, exist_ok=True)
    mob.mkdir(parents=True, exist_ok=True)

    # Studio desktop screenshot
    page.set_viewport_size({"width": 1366, "height": 840})
    page.goto(f"{base_url}/studio", wait_until="networkidle")
    page.evaluate("() => document.fonts ? document.fonts.ready : Promise.resolve()")
    page.wait_for_timeout(300)
    page.screenshot(path=str(desk / "studio_overview.png"), full_page=False)

    # Every surface at desktop 1280x720 and mobile 375x812
    for sid in SURFACE_IDS:
        for v in ("a", "b"):
            url = f"{base_url}/surface/{sid}?variant={v}&theme=light"
            page.set_viewport_size({"width": 1280, "height": 760})
            page.goto(url, wait_until="networkidle")
            page.evaluate("() => document.fonts ? document.fonts.ready : Promise.resolve()")
            page.wait_for_timeout(150)
            page.screenshot(path=str(desk / f"surface_{sid}_{v}.png"), full_page=True)

            if sid in ("hero", "workspace", "hud-pill", "logo-system"):
                page.set_viewport_size({"width": 375, "height": 812})
                page.goto(url, wait_until="networkidle")
                page.wait_for_timeout(120)
                page.screenshot(path=str(mob / f"surface_{sid}_{v}_mobile.png"), full_page=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Record Seabed A/B animated GIF showcase")
    parser.add_argument("--out-dir", type=Path, default=OUT_DIR)
    parser.add_argument("--fps", type=int, default=12)
    parser.add_argument("--only", type=str, default="", help="Optional substring filter (e.g. 'hero' or 'canopy-flare')")
    parser.add_argument("--critic-dir", type=Path, default=None, help="Optional directory to dump desktop/mobile screenshots and keyframes")
    args = parser.parse_args()

    args.out_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = args.out_dir / "manifest.json"
    existing_by_file: dict[str, dict[str, Any]] = {}
    if manifest_path.exists() and args.only:
        try:
            old = json.loads(manifest_path.read_text(encoding="utf-8"))
            for it in old.get("items", []):
                existing_by_file[it["filename"]] = it
        except Exception:
            pass

    port = _free_port()
    base_url = f"http://127.0.0.1:{port}"
    server, _thread = _start_server(port)
    try:
        items_spec = [("surface", sid) for sid in SURFACE_IDS] + [("interaction", iid) for iid in INTERACTION_IDS]
        results: list[dict[str, Any]] = []
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            context = browser.new_context(device_scale_factor=1)
            page = context.new_page()

            for kind, item_id in items_spec:
                for variant in ("a", "b"):
                    fname = f"{kind}_{item_id}_{variant}.gif"
                    if args.only and args.only not in fname:
                        if fname in existing_by_file:
                            results.append(existing_by_file[fname])
                        continue
                    rec = _record_item(page, base_url, kind, item_id, variant, args.out_dir, fps=args.fps, critic_dir=args.critic_dir)
                    results.append(rec)
                    print(f"[GIF] {rec['filename']}: {rec['width']}x{rec['height']} {rec['frame_count']}f {rec['duration_s']}s {rec['size_bytes']//1024}KB motion={rec['motion_verified']}")

            if args.critic_dir is not None:
                capture_critic_screenshots(page, base_url, args.critic_dir)
                print(f"[CRITIC] Captured screenshots in {args.critic_dir}")

            browser.close()

        manifest = {
            "product": "Seabed",
            "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "count": len(results),
            "all_motion_verified": all(r["motion_verified"] for r in results),
            "items": results,
        }
        manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        print(f"[DONE] Wrote {manifest_path} ({len(results)} GIFs, all_motion_verified={manifest['all_motion_verified']})")
    finally:
        server.should_exit = True


if __name__ == "__main__":
    main()
