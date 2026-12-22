"""Unit tests for 2-tier pre-click staleness guard (modal abort + blinking cursor immunity)."""

from __future__ import annotations

import numpy as np

from src.perception import FrameSnapshot
from src.safety_guard import check_click_freshness


def _snap(img: np.ndarray, win_id: str = "win-1", fid: int = 1) -> FrameSnapshot:
    return FrameSnapshot(
        frame_id=fid,
        ts_mono_ns=fid * 1000,
        bgr_full=img,
        bgr_thumb=img[::8, ::8, 0],
        width=img.shape[1],
        height=img.shape[0],
        active_window_id=win_id,
        win_rect=(0, 0, img.shape[1], img.shape[0]),
    )


def test_tier1_window_modal_change_aborts() -> None:
    img = np.full((720, 1280, 3), 30, dtype=np.uint8)
    v = check_click_freshness(_snap(img, "app"), _snap(img, "app#MODAL_ACTIVE"), 500, 500)
    assert v.safe is False
    assert v.tier_triggered == "tier1_window"
    assert v.check_ms < 5.0


def test_tier2_roi_detects_popup_and_ignores_minor_jitter() -> None:
    base = np.full((720, 1280, 3), 30, dtype=np.uint8)
    base[300:400, 500:780] = (40, 180, 40)

    # 2px blinking caret inside ROI -> blurs well below threshold 12
    caret = base.copy()
    caret[335:355, 638:640] = (255, 255, 255)
    v_ok = check_click_freshness(_snap(base), _snap(caret), 500, 500)
    assert v_ok.safe is True
    assert v_ok.roi_mad < 12.0

    # Red modal covers target ROI -> must hard abort!
    modal = base.copy()
    modal[250:450, 450:830] = (30, 30, 220)
    v_bad = check_click_freshness(_snap(base), _snap(modal), 500, 500)
    assert v_bad.safe is False
    assert v_bad.tier_triggered == "tier2_roi_diff"
    assert v_bad.roi_mad > 12.0
