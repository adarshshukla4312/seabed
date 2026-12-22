"""Unit tests for FrameSlot overwrite backpressure and FrameDiffGate blinking-cursor immunity."""

from __future__ import annotations

import numpy as np

from src.perception import FrameDiffGate, FrameSlot, FrameSnapshot, map_norm_to_screen


def test_frame_slot_drops_intermediate_frames() -> None:
    slot = FrameSlot()
    dummy = np.zeros((10, 10, 3), dtype=np.uint8)
    for i in range(1, 6):
        snap = FrameSnapshot(frame_id=i, ts_mono_ns=i * 1000, bgr_full=dummy, bgr_thumb=dummy[:, :, 0], width=10, height=10)
        slot.replace(snap)
    latest = slot.get(mark_consumed=True)
    assert latest is not None and latest.frame_id == 5
    st = slot.stats()
    assert st["captured"] == 5
    assert st["dropped"] == 4


def test_diff_gate_ignores_blinking_cursor_and_detects_modal() -> None:
    gate = FrameDiffGate()
    base = np.full((720, 1280, 3), 24, dtype=np.uint8)
    t0 = gate.make_thumb(base)
    changed0, _ = gate.check(t0)
    assert changed0 is True

    # Simulate 3x24px blinking cursor -> < 0.02% of pixels, MUST be ignored!
    cursor_frame = base.copy()
    cursor_frame[200:224, 300:303] = (240, 200, 50)
    t_cursor = gate.make_thumb(cursor_frame)
    changed_c, ratio_c = gate.check(t_cursor)
    assert changed_c is False
    assert ratio_c < 0.015

    # Simulate modal popup -> large area changes, MUST trigger!
    modal_frame = base.copy()
    modal_frame[150:550, 300:980] = (30, 30, 200)
    t_modal = gate.make_thumb(modal_frame)
    changed_m, ratio_m = gate.check(t_modal)
    assert changed_m is True
    assert ratio_m > 0.15


def test_map_norm_to_screen() -> None:
    assert map_norm_to_screen(500, 500, (100, 50, 1000, 500)) == (600, 300)
    assert map_norm_to_screen(0, 1000, (0, 0, 1280, 720)) == (0, 720)
