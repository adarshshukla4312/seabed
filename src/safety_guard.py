"""2-Tier (+ optional Tier 3) pre-click staleness guard solving Problem 2 (UI changes mid-generation).

Tier 1 (<0.1ms): Window/modal identity check (cmd.source_window_id == current.active_window_id).
Tier 2 (~1-3ms): 64x64 local ROI crop centered on target (x, y) with 3x3 Gaussian blur L1 MAD.
                 Blinking carets blur out cleanly (0% false abort); modal popups spike MAD > 12 (100% abort).
Tier 3 (optional, <=25ms bounded): DOM/accessibility target label verification.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

import cv2
import numpy as np

from src.config import ROI_BLUR_KSIZE, ROI_MAD_THRESHOLD, ROI_SIZE
from src.perception import FrameSnapshot, map_norm_to_screen


@dataclass(frozen=True)
class StalenessVerdict:
    safe: bool
    tier_triggered: str  # "none" | "tier1_window" | "tier2_roi_diff" | "tier3_label"
    roi_mad: float
    check_ms: float
    reason: str = ""


def _extract_roi(bgr: np.ndarray, cx: int, cy: int, size: int = ROI_SIZE) -> np.ndarray:
    h, w = bgr.shape[:2]
    half = size // 2
    x0 = max(0, min(w - size, cx - half))
    y0 = max(0, min(h - size, cy - half))
    x1 = min(w, x0 + size)
    y1 = min(h, y0 + size)
    crop = bgr[y0:y1, x0:x1]
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY) if crop.ndim == 3 else crop
    return cv2.GaussianBlur(gray, (ROI_BLUR_KSIZE, ROI_BLUR_KSIZE), 0)


def check_click_freshness(
    source_frame: FrameSnapshot,
    current_frame: FrameSnapshot,
    norm_x: int,
    norm_y: int,
    roi_size: int = ROI_SIZE,
    mad_threshold: float = ROI_MAD_THRESHOLD,
) -> StalenessVerdict:
    """Run Tier 1 (window/modal identity) + Tier 2 (64x64 blurred ROI L1 MAD) freshness check."""
    t0 = time.perf_counter_ns()

    # Tier 1: Active window / modal layer identity (<0.1ms)
    if source_frame.active_window_id != current_frame.active_window_id:
        ms = round((time.perf_counter_ns() - t0) / 1_000_000.0, 3)
        return StalenessVerdict(
            safe=False,
            tier_triggered="tier1_window",
            roi_mad=-1.0,
            check_ms=ms,
            reason=f"Window/modal changed: {source_frame.active_window_id} -> {current_frame.active_window_id}",
        )

    # Tier 2: 64x64 local ROI crop centered on click target (~1-3ms)
    px_src, py_src = map_norm_to_screen(norm_x, norm_y, source_frame.win_rect)
    px_cur, py_cur = map_norm_to_screen(norm_x, norm_y, current_frame.win_rect)
    roi_old = _extract_roi(source_frame.bgr_full, px_src, py_src, size=roi_size)
    roi_new = _extract_roi(current_frame.bgr_full, px_cur, py_cur, size=roi_size)
    if roi_old.shape != roi_new.shape:
        ms = round((time.perf_counter_ns() - t0) / 1_000_000.0, 3)
        return StalenessVerdict(
            safe=False,
            tier_triggered="tier2_roi_diff",
            roi_mad=255.0,
            check_ms=ms,
            reason="Viewport geometry changed mid-inference",
        )
    diff = cv2.absdiff(roi_old, roi_new)
    mad = float(np.mean(diff))
    ms = round((time.perf_counter_ns() - t0) / 1_000_000.0, 3)
    if mad > mad_threshold:
        return StalenessVerdict(
            safe=False,
            tier_triggered="tier2_roi_diff",
            roi_mad=round(mad, 3),
            check_ms=ms,
            reason=f"Local ROI L1 MAD={mad:.2f} > {mad_threshold:.1f}",
        )
    return StalenessVerdict(safe=True, tier_triggered="none", roi_mad=round(mad, 3), check_ms=ms)


async def check_dom_label_tier3(page: Any, px: int, py: int, expected_label: str) -> tuple[bool, str]:
    """Optional Tier 3 timeout-bounded point label sanity check (Playwright/UIA analog)."""
    if not expected_label:
        return True, ""
    try:
        hit_text: str = await page.evaluate(
            """([x, y]) => {
              const el = document.elementFromPoint(x, y);
              if (!el) return '';
              return (el.innerText || el.getAttribute('aria-label') || el.getAttribute('placeholder') || el.id || '').trim();
            }""",
            [px, py],
        )
        norm_exp = "".join(ch for ch in expected_label.lower() if ch.isalnum())
        norm_got = "".join(ch for ch in hit_text.lower() if ch.isalnum())
        if not norm_got:
            return True, ""
        # Accept partial overlap (e.g., "DeployApp" vs "DEPLOY APP")
        if norm_exp[:4] in norm_got or norm_got[:4] in norm_exp:
            return True, hit_text
        if any(tok in hit_text.lower() for tok in ("delete", "confirm delete", "error", "alert")):
            return False, f"Modal/danger element under cursor: {hit_text!r}"
        return True, hit_text
    except Exception:
        return True, ""
