"""Perception layer: FrameSlot overwrite backpressure, blurred L1 diff gating, JPEG pre-encode, and pluggable capture backends."""

from __future__ import annotations

import base64
import sys
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Protocol

import cv2
import numpy as np

from src.config import (
    CHANGED_RATIO_THRESHOLD,
    OPT_HEIGHT,
    OPT_JPEG_QUALITY,
    OPT_WIDTH,
    PIXEL_DIFF_THRESHOLD,
    THUMB_HEIGHT,
    THUMB_WIDTH,
)


@dataclass
class FrameSnapshot:
    """Immutable-by-convention screen snapshot tagged with monotonic timestamp and window identity."""

    frame_id: int
    ts_mono_ns: int
    bgr_full: np.ndarray
    bgr_thumb: np.ndarray
    width: int
    height: int
    active_window_id: str = "default"
    win_rect: tuple[int, int, int, int] = (0, 0, 1280, 720)  # (left, top, width, height)
    jpeg_bytes: bytes | None = None
    jpeg_b64: str | None = None
    png_bytes: bytes | None = None
    png_b64: str | None = None
    diff_ratio: float = 0.0
    encode_ms: float = 0.0
    capture_ms: float = 0.0
    meta: dict[str, Any] = field(default_factory=dict)

    def age_ms(self, now_ns: int | None = None) -> float:
        ref = now_ns if now_ns is not None else time.perf_counter_ns()
        return round(max(0, ref - self.ts_mono_ns) / 1_000_000.0, 3)

    def get_jpeg_b64(self, width: int = OPT_WIDTH, height: int = OPT_HEIGHT, quality: int = OPT_JPEG_QUALITY) -> tuple[str, int, float]:
        if self.jpeg_b64 is not None and self.jpeg_bytes is not None:
            return self.jpeg_b64, len(self.jpeg_bytes), 0.0
        t0 = time.perf_counter_ns()
        resized = cv2.resize(self.bgr_full, (width, height), interpolation=cv2.INTER_LINEAR)
        ok, buf = cv2.imencode(".jpg", resized, [cv2.IMWRITE_JPEG_QUALITY, quality])
        if not ok:
            raise RuntimeError("cv2.imencode JPEG failed")
        raw = buf.tobytes()
        b64 = base64.b64encode(raw).decode("ascii")
        enc_ms = round((time.perf_counter_ns() - t0) / 1_000_000.0, 3)
        self.jpeg_bytes = raw
        self.jpeg_b64 = b64
        self.encode_ms = enc_ms
        return b64, len(raw), enc_ms

    def get_png_b64(self) -> tuple[str, int, float]:
        if self.png_b64 is not None and self.png_bytes is not None:
            return self.png_b64, len(self.png_bytes), 0.0
        t0 = time.perf_counter_ns()
        ok, buf = cv2.imencode(".png", self.bgr_full)
        if not ok:
            raise RuntimeError("cv2.imencode PNG failed")
        raw = buf.tobytes()
        b64 = base64.b64encode(raw).decode("ascii")
        enc_ms = round((time.perf_counter_ns() - t0) / 1_000_000.0, 3)
        self.png_bytes = raw
        self.png_b64 = b64
        self.encode_ms = enc_ms
        return b64, len(raw), enc_ms


class FrameDiffGate:
    """Zero-allocation blurred 160x90 L1 diff gate (~0.2-0.5ms CPU).

    Ignores blinking 2px text carets and subtle subpixel jitter so idle screens burn $0.
    """

    def __init__(
        self,
        thumb_w: int = THUMB_WIDTH,
        thumb_h: int = THUMB_HEIGHT,
        pixel_thresh: int = PIXEL_DIFF_THRESHOLD,
        ratio_thresh: float = CHANGED_RATIO_THRESHOLD,
    ) -> None:
        self.thumb_w = thumb_w
        self.thumb_h = thumb_h
        self.pixel_thresh = pixel_thresh
        self.ratio_thresh = ratio_thresh
        self._prev_gray: np.ndarray | None = None
        self._diff_buf = np.empty((thumb_h, thumb_w), dtype=np.uint8)
        self._total_pixels = float(thumb_w * thumb_h)

    def make_thumb(self, bgr: np.ndarray) -> np.ndarray:
        small = cv2.resize(bgr, (self.thumb_w, self.thumb_h), interpolation=cv2.INTER_AREA)
        gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
        return cv2.GaussianBlur(gray, (3, 3), 0)

    def check(self, bgr_thumb: np.ndarray) -> tuple[bool, float]:
        if self._prev_gray is None or self._prev_gray.shape != bgr_thumb.shape:
            self._prev_gray = bgr_thumb.copy()
            return True, 1.0
        cv2.absdiff(bgr_thumb, self._prev_gray, self._diff_buf)
        changed = int(np.count_nonzero(self._diff_buf > self.pixel_thresh))
        ratio = changed / self._total_pixels
        if ratio >= self.ratio_thresh:
            np.copyto(self._prev_gray, bgr_thumb)
            return True, round(ratio, 5)
        return False, round(ratio, 5)

    def reset(self) -> None:
        self._prev_gray = None


class FrameSlot:
    """Single-slot latest-wins atomic overwrite buffer solving 30 FPS vs 2 FPS backpressure."""

    def __init__(self) -> None:
        self._current: FrameSnapshot | None = None
        self._consumed_id: int = -1
        self._lock = threading.Lock()
        self.captured_count: int = 0
        self.changed_count: int = 0
        self.dropped_count: int = 0
        self.max_frame_age_ms: float = 0.0

    def replace(self, snap: FrameSnapshot, is_changed: bool = True) -> None:
        with self._lock:
            if self._current is not None and self._current.frame_id > self._consumed_id:
                self.dropped_count += 1
            self._current = snap
            self.captured_count += 1
            if is_changed:
                self.changed_count += 1

    def get(self, mark_consumed: bool = False) -> FrameSnapshot | None:
        with self._lock:
            snap = self._current
            if snap is None:
                return None
            age = snap.age_ms()
            if age > self.max_frame_age_ms:
                self.max_frame_age_ms = age
            if mark_consumed:
                self._consumed_id = snap.frame_id
            return snap

    def stats(self) -> dict[str, int | float]:
        with self._lock:
            return {
                "captured": self.captured_count,
                "changed": self.changed_count,
                "dropped": self.dropped_count,
                "max_frame_age_ms": round(self.max_frame_age_ms, 3),
            }


def encode_frame_bytes(bgr: np.ndarray, fmt: str = "jpeg", width: int | None = None, height: int | None = None, quality: int = 72) -> tuple[bytes, float]:
    """Encode a BGR frame to JPEG/PNG/WebP bytes and return (bytes, encode_ms)."""
    t0 = time.perf_counter_ns()
    img = bgr if (width is None or height is None or (bgr.shape[1] == width and bgr.shape[0] == height)) else cv2.resize(bgr, (width, height), interpolation=cv2.INTER_LINEAR)
    if fmt == "jpeg":
        ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, quality])
    elif fmt == "png":
        ok, buf = cv2.imencode(".png", img)
    elif fmt == "webp":
        ok, buf = cv2.imencode(".webp", img, [cv2.IMWRITE_WEBP_QUALITY, quality])
    else:
        raise ValueError(f"Unsupported format: {fmt}")
    if not ok:
        raise RuntimeError(f"cv2.imencode {fmt} failed")
    return buf.tobytes(), round((time.perf_counter_ns() - t0) / 1_000_000.0, 3)


def decode_image_bytes(raw: bytes) -> np.ndarray:
    arr = np.frombuffer(raw, dtype=np.uint8)
    bgr = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if bgr is None:
        raise RuntimeError("cv2.imdecode returned None")
    return bgr


class CaptureBackend(Protocol):
    async def grab_frame(self, frame_id: int, fmt: str = "jpeg", quality: int = 85) -> FrameSnapshot: ...


class PlaywrightCaptureBackend:
    """Fast headless browser capture backend via CDP Page.captureScreenshot."""

    def __init__(self, page: Any, cdp: Any | None = None, viewport: tuple[int, int] = (1280, 720)) -> None:
        self.page = page
        self.cdp = cdp
        self.viewport = viewport
        self._diff = FrameDiffGate()

    async def grab_frame(self, frame_id: int, fmt: str = "jpeg", quality: int = 85) -> FrameSnapshot:
        t0 = time.perf_counter_ns()
        if self.cdp is not None:
            params: dict[str, Any] = {"format": fmt}
            if fmt == "jpeg":
                params["quality"] = quality
            try:
                res = await self.cdp.send("Page.captureScreenshot", params)
                raw = base64.b64decode(res["data"])
            except Exception:
                # Fallback if CDP compositor isn't ready immediately after navigation
                kwargs = {"type": fmt}
                if fmt == "jpeg":
                    kwargs["quality"] = quality
                raw = await self.page.screenshot(**kwargs)
        else:
            kwargs = {"type": fmt}
            if fmt == "jpeg":
                kwargs["quality"] = quality
            raw = await self.page.screenshot(**kwargs)
        cap_ms = round((time.perf_counter_ns() - t0) / 1_000_000.0, 3)
        bgr = decode_image_bytes(raw)
        h, w = bgr.shape[:2]
        thumb = self._diff.make_thumb(bgr)
        # Window identity includes page URL + modal visibility flag (instant <0.1ms Tier 1 signal)
        win_id = self.page.url
        try:
            modal_vis = await self.page.evaluate("() => !!(window.__TESTBED_STATE__ && window.__TESTBED_STATE__.modal_visible)")
            if modal_vis:
                win_id = f"{win_id}#MODAL_ACTIVE"
        except Exception:
            pass
        return FrameSnapshot(
            frame_id=frame_id,
            ts_mono_ns=time.perf_counter_ns(),
            bgr_full=bgr,
            bgr_thumb=thumb,
            width=w,
            height=h,
            active_window_id=win_id,
            win_rect=(0, 0, w, h),
            capture_ms=cap_ms,
        )


class DesktopCaptureBackend:
    """Cross-platform OS desktop capture: dxcam on Windows (with mss fallback), mss on Linux/macOS."""

    def __init__(self, monitor_index: int = 1) -> None:
        self.monitor_index = monitor_index
        self._diff = FrameDiffGate()
        self._dxcam = None
        self._mss = None
        if sys.platform == "win32":
            try:
                import dxcam  # type: ignore

                self._dxcam = dxcam.create(output_color="BGR")
            except Exception:
                self._dxcam = None
        if self._dxcam is None:
            import mss

            self._mss = mss.mss()

    def _active_window_id(self) -> str:
        if sys.platform == "win32":
            try:
                import ctypes

                return str(ctypes.windll.user32.GetForegroundWindow())
            except Exception:
                return "win32-default"
        return "desktop-default"

    async def grab_frame(self, frame_id: int, fmt: str = "jpeg", quality: int = 85) -> FrameSnapshot:
        t0 = time.perf_counter_ns()
        left, top = 0, 0
        if self._dxcam is not None:
            bgr = self._dxcam.grab()
            if bgr is None:
                raise RuntimeError("No new DXGI frame")
        else:
            assert self._mss is not None
            mon = self._mss.monitors[self.monitor_index]
            left, top = int(mon.get("left", 0)), int(mon.get("top", 0))
            shot = self._mss.grab(mon)
            bgr = np.array(shot, dtype=np.uint8)[:, :, :3]
        cap_ms = round((time.perf_counter_ns() - t0) / 1_000_000.0, 3)
        h, w = bgr.shape[:2]
        thumb = self._diff.make_thumb(bgr)
        return FrameSnapshot(
            frame_id=frame_id,
            ts_mono_ns=time.perf_counter_ns(),
            bgr_full=bgr,
            bgr_thumb=thumb,
            width=w,
            height=h,
            active_window_id=self._active_window_id(),
            win_rect=(left, top, w, h),
            capture_ms=cap_ms,
        )


def map_norm_to_screen(nx: int, ny: int, win_rect: tuple[int, int, int, int]) -> tuple[int, int]:
    """Map normalized [0..1000] coordinates back to pixel coordinates within win_rect."""
    left, top, width, height = win_rect
    px = int(round(left + (max(0, min(1000, nx)) / 1000.0) * width))
    py = int(round(top + (max(0, min(1000, ny)) / 1000.0) * height))
    return px, py
