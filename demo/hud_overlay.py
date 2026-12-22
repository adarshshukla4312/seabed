"""Always-on-top live latency / epoch / cost HUD overlay.

On Windows: uses ctypes SetWindowDisplayAffinity(hwnd, 0x00000011) (WDA_EXCLUDEFROMCAPTURE)
so screen capture never sees or clicks its own HUD.
On Linux/macOS: falls back cleanly to a lightweight non-capturing console/Tkinter status HUD.
"""

from __future__ import annotations

import json
import sys
import time
from dataclasses import asdict, dataclass


WDA_EXCLUDEFROMCAPTURE = 0x00000011


@dataclass
class HUDState:
    status: str = "IDLE"  # IDLE | SPECULATING | INFERRING | EXECUTING | STALE_FRAME_ABORT | EPOCH_CANCELLED
    ui_epoch: int = 0
    elapsed_ms: float = 0.0
    last_glass_ms: float = 0.0
    last_cancel_ms: float = 0.0
    total_tokens: int = 0
    idle_calls: int = 0
    total_cost_usd: float = 0.0


def apply_win32_capture_exclusion(hwnd: int) -> bool:
    """Exclude HUD HWND from DXGI/GDI screen capture on Windows 10 2004+."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes

        ok = ctypes.windll.user32.SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE)
        return bool(ok)
    except Exception:
        return False


def run_cli_hud_demo() -> None:
    """Lightweight terminal HUD loop for headless environments."""
    st = HUDState(status="IDLE", ui_epoch=1)
    for step, status, ms in [
        (1, "IDLE", 0.0),
        (2, "INFERRING", 312.4),
        (3, "EXECUTING", 684.2),
        (4, "STALE_FRAME_ABORT", 2.1),
        (5, "EPOCH_CANCELLED", 0.14),
    ]:
        st.status = status
        st.ui_epoch = step
        st.elapsed_ms = ms
        print(f"[HUD] {json.dumps(asdict(st))}", flush=True)
        time.sleep(0.1)


if __name__ == "__main__":
    if sys.platform == "win32":
        try:
            import tkinter as tk

            root = tk.Tk()
            root.title("subsecond-cua HUD")
            root.attributes("-topmost", True)
            root.attributes("-alpha", 0.88)
            root.geometry("360x110+20+20")
            root.configure(bg="#0f172a")
            root.overrideredirect(True)
            root.update_idletasks()
            apply_win32_capture_exclusion(root.winfo_id())
            lbl = tk.Label(root, text="subsecond-cua | IDLE\nepoch=0 | 0 ms | $0.0000", bg="#0f172a", fg="#34d399", font=("Consolas", 11, "bold"), justify="left")
            lbl.pack(padx=12, pady=12, anchor="w")
            root.mainloop()
        except Exception:
            run_cli_hud_demo()
    else:
        run_cli_hud_demo()
