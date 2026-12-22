"""Real WebRTC (aiortc) screen + audio streaming bridge & loopback latency micro-benchmark.

Compares direct local frame capture against WebRTC peer-connection VP8 video transport
so architectural trade-offs are grounded in real measured numbers.
"""

from __future__ import annotations

import asyncio
import fractions
import time
from typing import Any

import av
import numpy as np
from aiortc import RTCPeerConnection, RTCSessionDescription, VideoStreamTrack

from src.perception import FrameDiffGate, FrameSlot, FrameSnapshot
from src.telemetry import summarize_series


class SyntheticScreenTrack(VideoStreamTrack):
    """Generates timestamped BGR frames encoding sender frame_id in the top-left 8x8 block."""

    kind = "video"

    def __init__(self, width: int = 768, height: int = 768, fps: int = 30) -> None:
        super().__init__()
        self.width = width
        self.height = height
        self.fps = fps
        self._frame_idx = 0
        self.send_timestamps_ns: dict[int, int] = {}
        self._base = np.full((height, width, 3), 24, dtype=np.uint8)
        self._base[200:300, 180:460] = (74, 163, 22)  # green button-like region

    async def recv(self) -> av.VideoFrame:
        pts, time_base = await self.next_timestamp()
        self._frame_idx += 1
        fid = self._frame_idx & 0xFF
        frame_arr = self._base.copy()
        # Embed sender sequence marker in top-left 32x32 block (survives VP8 lossy compression!)
        # 8-bit marker encoded as 8 separate 16x16 high-contrast tiles (black=0, white=1)
        for bit in range(8):
            val = 240 if ((fid >> bit) & 1) else 15
            x0 = (bit % 8) * 16
            frame_arr[0:16, x0 : x0 + 16] = val
        self.send_timestamps_ns[fid] = time.perf_counter_ns()
        vf = av.VideoFrame.from_ndarray(frame_arr, format="bgr24")
        vf.pts = pts
        vf.time_base = time_base or fractions.Fraction(1, self.fps)
        return vf


def _decode_frame_marker(bgr: np.ndarray) -> int:
    fid = 0
    for bit in range(8):
        x0 = (bit % 8) * 16
        mean_luma = float(np.mean(bgr[4:12, x0 + 4 : x0 + 12]))
        if mean_luma > 127.0:
            fid |= 1 << bit
    return fid


class WebRTCCaptureBridge:
    """Consumes an aiortc remote video track and feeds latest frames into a FrameSlot."""

    def __init__(self, slot: FrameSlot) -> None:
        self.slot = slot
        self._diff = FrameDiffGate()
        self.pc = RTCPeerConnection()
        self._frame_id = 0
        self._running = True
        self._tasks: list[asyncio.Task[Any]] = []

        @self.pc.on("track")
        def on_track(track: Any) -> None:
            if track.kind == "video":
                self._tasks.append(asyncio.create_task(self._consume_video(track)))

    async def _consume_video(self, track: Any) -> None:
        while self._running:
            try:
                vf = await track.recv()
            except Exception:
                break
            bgr = vf.to_ndarray(format="bgr24")
            self._frame_id += 1
            thumb = self._diff.make_thumb(bgr)
            changed, ratio = self._diff.check(thumb)
            h, w = bgr.shape[:2]
            snap = FrameSnapshot(
                frame_id=self._frame_id,
                ts_mono_ns=time.perf_counter_ns(),
                bgr_full=bgr,
                bgr_thumb=thumb,
                width=w,
                height=h,
                active_window_id="webrtc-stream",
                win_rect=(0, 0, w, h),
                diff_ratio=ratio,
            )
            self.slot.replace(snap, is_changed=changed)

    async def accept_offer(self, sdp: str, sdp_type: str = "offer") -> dict[str, str]:
        await self.pc.setRemoteDescription(RTCSessionDescription(sdp=sdp, type=sdp_type))
        answer = await self.pc.createAnswer()
        await self.pc.setLocalDescription(answer)
        return {"sdp": self.pc.localDescription.sdp, "type": self.pc.localDescription.type}

    async def close(self) -> None:
        self._running = False
        for t in self._tasks:
            t.cancel()
        await self.pc.close()


async def benchmark_webrtc_loopback(num_frames: int = 40, width: int = 768, height: int = 768) -> dict[str, Any]:
    """Measure real local aiortc WebRTC VP8 encode -> ICE/DTLS/SRTP -> decode glass-to-frame latency."""
    sender_pc = RTCPeerConnection()
    receiver_pc = RTCPeerConnection()
    track = SyntheticScreenTrack(width=width, height=height, fps=30)
    sender_pc.addTrack(track)

    latencies_ms: list[float] = []
    done = asyncio.Event()

    @receiver_pc.on("track")
    def on_track(remote_track: Any) -> None:
        async def reader() -> None:
            warmup = 5
            seen = 0
            while len(latencies_ms) < num_frames:
                vf = await remote_track.recv()
                t_recv = time.perf_counter_ns()
                bgr = vf.to_ndarray(format="bgr24")
                fid = _decode_frame_marker(bgr)
                t_send = track.send_timestamps_ns.get(fid)
                seen += 1
                if t_send and seen > warmup:
                    lat_ms = (t_recv - t_send) / 1_000_000.0
                    if 0.0 <= lat_ms < 5000.0:
                        latencies_ms.append(round(lat_ms, 3))
            done.set()

        asyncio.create_task(reader())

    offer = await sender_pc.createOffer()
    await sender_pc.setLocalDescription(offer)
    await receiver_pc.setRemoteDescription(sender_pc.localDescription)
    answer = await receiver_pc.createAnswer()
    await receiver_pc.setLocalDescription(answer)
    await sender_pc.setRemoteDescription(receiver_pc.localDescription)

    try:
        await asyncio.wait_for(done.wait(), timeout=20.0)
    finally:
        await sender_pc.close()
        await receiver_pc.close()

    return {
        "transport": "aiortc_webrtc_vp8_loopback",
        "resolution": f"{width}x{height}",
        "stats_ms": summarize_series(latencies_ms),
        "raw_samples_ms": latencies_ms,
    }
