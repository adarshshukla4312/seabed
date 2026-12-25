"""Native Windows Seabed Floating Control Pill & Click-Through Graphics Overlay.

Two coordinated Win32 windows on the main Tkinter thread (fed by a lock-free command queue):
  1. Top-center draggable glassmorphic pill:
     - 18-bar animated real-time voice waveform
     - Live streaming transcript + inline text command bar (restores previous window focus!)
     - State-reactive glowing border aura (LISTENING, HEARING, THINKING, ACTING, ABORTED, MUTED)
     - Action + latency badge, Mic mute toggle, Settings modal (API keys/STT/Gemini Live), STOP, Close
  2. Full-screen transparent click-through overlay (WS_EX_LAYERED | WS_EX_TRANSPARENT):
     - Glowing target bounding boxes with corner brackets + floating pill labels
     - Smooth animated AI ghost cursor with motion trail
     - Expanding concentric click ripple rings
     - Bottom-center action toast banner
     - Global Esc emergency abort polling
"""

from __future__ import annotations

import math
import os
import queue
import sys
import time
import tkinter as tk
from pathlib import Path
from typing import Any, Callable

from src.config import init_dpi_awareness

_CHROMA = "#010101"

STATE_COLORS: dict[str, str] = {
    "LISTENING": "#22D3EE",  # cyan
    "HEARING": "#38BDF8",    # electric blue
    "THINKING": "#818CF8",   # indigo
    "ACTING": "#34D399",     # emerald
    "ABORTED": "#F43F5E",    # rose
    "MUTED": "#475569",      # slate
    "ERROR": "#F97316",      # amber-orange
}

HUD_VARIANTS: tuple[str, ...] = ("a", "b")

_LEGACY_HUD_THEME: dict[str, Any] = {
    "mode": "dark",
    "pill_bg": "#0A0F1C",
    "pill_border": "#1E293B",
    "pill_divider": "#1E293B",
    "text_primary": "#F8FAFC",
    "text_secondary": "#CBD5E1",
    "text_muted": "#94A3B8",
    "waveform_muted": "#475569",
    "input_bg": "#0F172A",
    "input_fg": "#F8FAFC",
    "input_border": "#334155",
    "input_focus": "#22D3EE",
    "btn_mic": {"bg": "#1E293B", "border": "#334155", "fg": "#F8FAFC"},
    "btn_mic_muted": {"bg": "#3F1D2E", "border": "#F43F5E", "fg": "#FDA4AF"},
    "btn_settings": {"bg": "#1E293B", "border": "#334155", "fg": "#CBD5E1"},
    "btn_stop": {"bg": "#7F1D1D", "border": "#EF4444", "fg": "#FEE2E2"},
    "btn_close": {"bg": "#1E293B", "border": "#334155", "fg": "#CBD5E1"},
    "states": {
        st: {"accent": col, "badge_fg": col, "dot": col, "aura": col}
        for st, col in STATE_COLORS.items()
    },
    "overlay": {
        "target_bracket": "#FFFFFF",
        "target_label_bg": "#0A0F1C",
        "target_label_fg": "#F8FAFC",
        "cursor_fill": "#22D3EE",
        "cursor_stroke": "#FFFFFF",
        "cursor_label_bg": "#0A0F1C",
        "cursor_label_fg": "#F8FAFC",
        "ripple_inner": "#FFFFFF",
        "ripple_outer": "#34D399",
        "response_bg": "#0A0F1C",
        "response_fg": "#F8FAFC",
        "response_kinds": {"ASK": "#F59E0B", "STOP": "#F43F5E", "SAY": "#22D3EE"},
        "toast_bg": "#0A0F1C",
        "toast_fg": "#F8FAFC",
        "toast_border": "#34D399",
    },
    "settings": {
        "bg": "#0F172A",
        "fg": "#F8FAFC",
        "fg_muted": "#94A3B8",
        "label_fg": "#CBD5E1",
        "entry_bg": "#1E293B",
        "entry_fg": "#F8FAFC",
        "entry_border": "#334155",
        "entry_cursor": "#22D3EE",
        "primary_btn_bg": "#0284C7",
        "primary_btn_fg": "#FFFFFF",
        "secondary_btn_bg": "#1E293B",
        "secondary_btn_fg": "#CBD5E1",
        "secondary_btn_border": "#334155",
    },
}


def get_hud_theme(variant: str | None = None) -> dict[str, Any]:
    """Return a deep copy of the HUD palette for ``variant`` (``'a'``, ``'b'``, or ``None`` for legacy)."""
    import copy

    if variant is None or str(variant).strip().lower() in ("", "legacy", "default"):
        return copy.deepcopy(_LEGACY_HUD_THEME)
    norm = str(variant).strip().lower()
    if norm not in HUD_VARIANTS:
        raise ValueError(f"Unsupported HUD variant {variant!r}; expected 'a', 'b', or None")
    from design.seabed_tokens import load_tokens

    spec = load_tokens(norm)
    return copy.deepcopy(spec["hud"])


ENV_PATH = Path(__file__).resolve().parent.parent / ".env"


def _apply_win32_exstyle(tk_win: tk.Misc, click_through: bool = False, no_activate: bool = True) -> int:
    """Apply Win32 extended styles so overlay is click-through and pill never steals focus."""
    if sys.platform != "win32":
        return 0
    import ctypes

    user32 = ctypes.windll.user32
    hwnd = int(user32.GetParent(tk_win.winfo_id()) or tk_win.winfo_id())
    GWL_EXSTYLE = -20
    WS_EX_LAYERED = 0x00080000
    WS_EX_TRANSPARENT = 0x00000020
    WS_EX_TOPMOST = 0x00000008
    WS_EX_TOOLWINDOW = 0x00000080
    WS_EX_NOACTIVATE = 0x08000000

    style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
    style |= WS_EX_LAYERED | WS_EX_TOPMOST | WS_EX_TOOLWINDOW
    if no_activate:
        style |= WS_EX_NOACTIVATE
    if click_through:
        style |= WS_EX_TRANSPARENT
    user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style)
    user32.SetWindowPos(hwnd, -1, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010 | 0x0040)
    return hwnd


def _round_rect(canvas: tk.Canvas, x1: float, y1: float, x2: float, y2: float, r: float, **kwargs: Any) -> int:
    r = max(2.0, min(r, (x2 - x1) / 2.0, (y2 - y1) / 2.0))
    pts = [
        x1 + r, y1,
        x2 - r, y1,
        x2, y1,
        x2, y1 + r,
        x2, y2 - r,
        x2, y2,
        x2 - r, y2,
        x1 + r, y2,
        x1, y2,
        x1, y2 - r,
        x1, y1 + r,
        x1, y1,
    ]
    return canvas.create_polygon(pts, smooth=True, **kwargs)


def _upsert_env_keys(updates: dict[str, str]) -> None:
    """Safely update key=value lines inside gitignored .env without touching unrelated lines."""
    lines: list[str] = []
    if ENV_PATH.exists():
        lines = ENV_PATH.read_text(encoding="utf-8").splitlines()
    seen: set[str] = set()
    out: list[str] = []
    for ln in lines:
        stripped = ln.strip()
        replaced = False
        for k, v in updates.items():
            if stripped.startswith(f"{k}="):
                out.append(f"{k}={v}")
                seen.add(k)
                replaced = True
                break
        if not replaced:
            out.append(ln)
    for k, v in updates.items():
        if k not in seen and v != "":
            out.append(f"{k}={v}")
    ENV_PATH.write_text("\n".join(out) + "\n", encoding="utf-8")
    for k, v in updates.items():
        if v:
            os.environ[k] = v


def _px_font(family: str, px: float, weight: str = "") -> tuple[Any, ...]:
    """Return a DPI-exact Tkinter pixel font (negative size locks exact pixel height!)."""
    size = -max(9, int(round(px)))
    return (family, size, weight) if weight else (family, size)


class SeabedHUD:
    """Thread-safe native Windows Seabed floating pill + click-through annotation overlay."""

    def __init__(
        self,
        on_submit_text: Callable[[str], None] | None = None,
        on_toggle_mute: Callable[[bool], None] | None = None,
        on_stop: Callable[[], None] | None = None,
        on_close: Callable[[], None] | None = None,
        on_settings_saved: Callable[[dict[str, str]], None] | None = None,
        initial_badge: str = "READY • Online STT (en-IN) + Isoquant",
        initial_settings: dict[str, str] | None = None,
        variant: str | None = None,
    ) -> None:
        self.on_submit_text = on_submit_text
        self.on_toggle_mute = on_toggle_mute
        self.on_stop = on_stop
        self.on_close = on_close
        self.on_settings_saved = on_settings_saved
        self._initial_badge = initial_badge
        self._settings = dict(initial_settings or {})
        self.variant: str | None = (
            str(variant).strip().lower()
            if variant is not None and str(variant).strip().lower() not in ("", "legacy", "default")
            else None
        )
        self._theme: dict[str, Any] = get_hud_theme(self.variant)

        self._q: queue.Queue[tuple[str, Any]] = queue.Queue(maxsize=512)
        self._closed = False
        self._muted = False
        self._state = "LISTENING"
        self._transcript = "Listening — say a command..."
        self._badge = initial_badge
        self._target_bars = [0.14] * 18
        self._bars = [0.14] * 18
        self._esc_was_down = False
        self._prev_fg_hwnd = 0

        # Overlay animation objects
        self._target_box: dict[str, Any] | None = None
        self._cursor_from = (0.0, 0.0)
        self._cursor_to = (0.0, 0.0)
        self._cursor_pos = (0.0, 0.0)
        self._cursor_t0 = 0.0
        self._cursor_dur = 0.22
        self._cursor_label = ""
        self._cursor_expires = 0.0
        self._cursor_trail: list[tuple[float, float, float]] = []
        self._ripples: list[dict[str, Any]] = []
        self._toast: dict[str, Any] | None = None
        self._response: dict[str, Any] | None = None

        # Tk handles
        self.root: tk.Tk | None = None
        self.overlay: tk.Toplevel | None = None
        self.pill_canvas: tk.Canvas | None = None
        self.ov_canvas: tk.Canvas | None = None
        self.entry: tk.Entry | None = None
        self._pill_hwnd = 0
        self._ov_hwnd = 0
        self.scale = 1.0
        self.screen_w = 1920
        self.screen_h = 1080
        self.pill_w = 780
        self.pill_h = 78
        self.pill_x = 570
        self.pill_y = 20
        self._drag_off = (0, 0)
        self._editing_text = False
        self._settings_win: tk.Toplevel | None = None

    @property
    def theme(self) -> dict[str, Any]:
        """Active HUD palette dict (WCAG-AA calibrated for variant 'a' or 'b', or legacy)."""
        return self._theme

    def _state_palette(self, state: str | None = None) -> dict[str, str]:
        st = (state or self._state).upper()
        states = self._theme["states"]
        return states.get(st, states["LISTENING"])

    # ---------- Thread-safe public API ----------
    def _post(self, kind: str, payload: Any = None) -> None:
        try:
            self._q.put_nowait((kind, payload))
        except queue.Full:
            pass

    def set_variant(self, variant: str | None) -> None:
        """Switch HUD visual palette at runtime ('a', 'b', or None for legacy)."""
        norm = (
            str(variant).strip().lower()
            if variant is not None and str(variant).strip().lower() not in ("", "legacy", "default")
            else None
        )
        new_theme = get_hud_theme(norm)
        self.variant = norm
        self._theme = new_theme
        self._post("variant", norm)

    def set_state(self, state: str, badge: str | None = None) -> None:
        self._post("state", (state.upper(), badge))

    def set_transcript(self, text: str, state: str | None = None) -> None:
        self._post("transcript", (text, state))

    def set_badge(self, text: str) -> None:
        self._post("badge", text)

    def set_waveform(self, bars: list[float]) -> None:
        self._post("waveform", bars[:18])

    def show_target(self, rect: tuple[int, int, int, int], label: str = "", color: str | None = None, duration_s: float = 1.2) -> None:
        resolved = color or self._state_palette("LISTENING")["accent"]
        self._post("target", (rect, label, resolved, duration_s))

    def animate_cursor(self, x: int, y: int, label: str = "Seabed", duration_s: float = 0.22) -> None:
        self._post("cursor", (x, y, label, duration_s))

    def show_click_ripple(self, x: int, y: int, color: str | None = None) -> None:
        resolved = color or self._theme["overlay"]["ripple_outer"]
        self._post("ripple", (x, y, resolved))

    def show_toast(self, text: str, latency_ms: float | None = None, tier: str = "", duration_s: float = 1.9, color: str | None = None) -> None:
        resolved = color or self._theme["overlay"]["toast_border"]
        self._post("toast", (text, latency_ms, tier, duration_s, resolved))

    def show_response(self, text: str, kind: str = "SAY", duration_s: float = 8.0) -> None:
        self._post("response", (str(text), str(kind).upper(), float(duration_s)))

    def clear_response(self) -> None:
        self._post("clear_response", None)

    def close(self) -> None:
        self._post("close", None)

    def get_own_pids(self) -> set[int]:
        return {os.getpid()}

    def pill_rect(self) -> tuple[int, int, int, int]:
        """Return (left, top, right, bottom) screen coords of the floating pill."""
        return (int(self.pill_x), int(self.pill_y), int(self.pill_x + self.pill_w), int(self.pill_y + self.pill_h))

    def is_point_in_pill(self, x: int, y: int) -> bool:
        l, t, r, b = self.pill_rect()
        return l <= x <= r and t <= y <= b

    def set_pill_hidden(self, hidden: bool) -> bool:
        """Temporarily hide or restore the floating pill without stealing focus (thread-safe Win32)."""
        if sys.platform != "win32" or not self._pill_hwnd:
            return False
        try:
            import ctypes

            # SW_HIDE = 0, SW_SHOWNOACTIVATE = 4; ShowWindowAsync never blocks on the Tk main thread.
            cmd = 0 if hidden else 4
            ctypes.windll.user32.ShowWindowAsync(int(self._pill_hwnd), cmd)
            return True
        except Exception:
            return False

    # ---------- Main-thread Tk lifecycle ----------
    def run(self, auto_close_ms: int = 0, on_ready: Callable[[], None] | None = None) -> None:
        init_dpi_awareness()
        self.root = tk.Tk()
        self.root.title("Seabed")
        self.screen_w = int(self.root.winfo_screenwidth())
        self.screen_h = int(self.root.winfo_screenheight())
        self.scale = max(1.0, min(1.85, self.screen_w / 1920.0))
        s = self.scale

        self.pill_w = int(round(780 * s))
        self.pill_h = int(round(76 * s))
        self.pill_x = (self.screen_w - self.pill_w) // 2
        # Anchor bottom-center above the taskbar so the pill never covers browser tabs,
        # address bars, toolbars, or window caption buttons (preventing accidental self-clicks!).
        self.pill_y = max(int(round(20 * s)), self.screen_h - self.pill_h - int(round(68 * s)))

        # 1. Floating bottom-center control pill
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.configure(bg=_CHROMA)
        try:
            self.root.attributes("-transparentcolor", _CHROMA)
        except tk.TclError:
            pass
        self.root.geometry(f"{self.pill_w}x{self.pill_h}+{self.pill_x}+{self.pill_y}")

        self.pill_canvas = tk.Canvas(
            self.root,
            width=self.pill_w,
            height=self.pill_h,
            bg=_CHROMA,
            highlightthickness=0,
            bd=0,
        )
        self.pill_canvas.pack(fill="both", expand=True)

        # Inline text input (hidden until user clicks transcript area)
        self.entry = tk.Entry(
            self.root,
            bg=self._theme["input_bg"],
            fg=self._theme["input_fg"],
            insertbackground=self._theme["input_focus"],
            relief="flat",
            font=_px_font("Segoe UI", 16 * s),
            highlightthickness=1,
            highlightbackground=self._theme["input_border"],
            highlightcolor=self._theme["input_focus"],
        )
        self.entry.bind("<Return>", self._on_entry_submit)
        self.entry.bind("<Escape>", lambda _e: self._hide_entry())
        self.entry.bind("<FocusOut>", lambda _e: self._hide_entry())

        # Mouse interactions on pill canvas
        self.pill_canvas.bind("<ButtonPress-1>", self._on_pill_down)
        self.pill_canvas.bind("<B1-Motion>", self._on_pill_drag)

        # 2. Full-screen transparent click-through overlay
        self.overlay = tk.Toplevel(self.root)
        self.overlay.title("Seabed Overlay")
        self.overlay.overrideredirect(True)
        self.overlay.attributes("-topmost", True)
        self.overlay.configure(bg=_CHROMA)
        try:
            self.overlay.attributes("-transparentcolor", _CHROMA)
        except tk.TclError:
            pass
        self.overlay.geometry(f"{self.screen_w}x{self.screen_h}+0+0")
        self.ov_canvas = tk.Canvas(
            self.overlay,
            width=self.screen_w,
            height=self.screen_h,
            bg=_CHROMA,
            highlightthickness=0,
            bd=0,
        )
        self.ov_canvas.pack(fill="both", expand=True)

        self.root.update_idletasks()
        self._pill_hwnd = _apply_win32_exstyle(self.root, click_through=False, no_activate=True)
        self._ov_hwnd = _apply_win32_exstyle(self.overlay, click_through=True, no_activate=True)

        self._cursor_pos = (self.screen_w * 0.5, self.screen_h * 0.5)
        self._cursor_from = self._cursor_pos
        self._cursor_to = self._cursor_pos

        self._draw_pill()
        if on_ready is not None:
            self.root.after(20, on_ready)
        if auto_close_ms > 0:
            self.root.after(auto_close_ms, self._do_close)

        self.root.after(16, self._tick)
        self.root.after(40, self._poll_esc)
        try:
            self.root.mainloop()
        except KeyboardInterrupt:
            self._do_close()

    # ---------- Pill button hitboxes ----------
    def _btn_rects(self) -> dict[str, tuple[float, float, float, float]]:
        s = self.scale
        w, h = self.pill_w, self.pill_h
        cy = h / 2.0
        bh = 36 * s
        y1, y2 = cy - bh / 2.0, cy + bh / 2.0
        # Right to left: Close (×), STOP, Settings (⚙), Mic
        close_r = (w - 46 * s, y1, w - 14 * s, y2)
        stop_r = (w - 118 * s, y1, w - 52 * s, y2)
        cfg_r = (w - 158 * s, y1, w - 124 * s, y2)
        mic_r = (w - 216 * s, y1, w - 164 * s, y2)
        text_r = (192 * s, 10 * s, w - 228 * s, h - 10 * s)
        return {"close": close_r, "stop": stop_r, "settings": cfg_r, "mic": mic_r, "text": text_r}

    @staticmethod
    def _inside(x: float, y: float, r: tuple[float, float, float, float]) -> bool:
        return r[0] <= x <= r[2] and r[1] <= y <= r[3]

    def _on_pill_down(self, event: tk.Event) -> None:  # type: ignore[type-arg]
        btns = self._btn_rects()
        x, y = float(event.x), float(event.y)
        if self._inside(x, y, btns["close"]):
            self._do_close()
            return
        if self._inside(x, y, btns["stop"]):
            self._trigger_stop()
            return
        if self._inside(x, y, btns["mic"]):
            self._muted = not self._muted
            self._state = "MUTED" if self._muted else "LISTENING"
            if self.on_toggle_mute is not None:
                self.on_toggle_mute(self._muted)
            return
        if self._inside(x, y, btns["settings"]):
            self._open_settings_dialog()
            return
        if self._inside(x, y, btns["text"]):
            self._show_entry()
            return
        self._drag_off = (event.x, event.y)

    def _on_pill_drag(self, event: tk.Event) -> None:  # type: ignore[type-arg]
        if self.root is None:
            return
        btns = self._btn_rects()
        if any(self._inside(self._drag_off[0], self._drag_off[1], btns[k]) for k in ("close", "stop", "mic", "settings", "text")):
            return
        self.pill_x = self.root.winfo_x() + (event.x - self._drag_off[0])
        self.pill_y = self.root.winfo_y() + (event.y - self._drag_off[1])
        self.root.geometry(f"+{self.pill_x}+{self.pill_y}")

    def _show_entry(self) -> None:
        if self.entry is None or self.root is None:
            return
        if sys.platform == "win32":
            import ctypes

            fg = int(ctypes.windll.user32.GetForegroundWindow())
            if fg and fg != self._pill_hwnd:
                self._prev_fg_hwnd = fg
            GWL_EXSTYLE = -20
            WS_EX_NOACTIVATE = 0x08000000
            st = ctypes.windll.user32.GetWindowLongW(self._pill_hwnd, GWL_EXSTYLE)
            ctypes.windll.user32.SetWindowLongW(self._pill_hwnd, GWL_EXSTYLE, st & ~WS_EX_NOACTIVATE)
            ctypes.windll.user32.SetForegroundWindow(self._pill_hwnd)
        btns = self._btn_rects()
        tr = btns["text"]
        s = self.scale
        self.entry.delete(0, tk.END)
        self.entry.place(x=tr[0], y=13 * s, width=tr[2] - tr[0], height=30 * s)
        self._editing_text = True
        self.entry.focus_force()

    def _hide_entry(self) -> None:
        if self.entry is None or not self._editing_text:
            return
        self._editing_text = False
        self.entry.place_forget()
        if sys.platform == "win32" and self._pill_hwnd:
            import ctypes

            GWL_EXSTYLE = -20
            WS_EX_NOACTIVATE = 0x08000000
            st = ctypes.windll.user32.GetWindowLongW(self._pill_hwnd, GWL_EXSTYLE)
            ctypes.windll.user32.SetWindowLongW(self._pill_hwnd, GWL_EXSTYLE, st | WS_EX_NOACTIVATE)
            if self._prev_fg_hwnd:
                try:
                    ctypes.windll.user32.SetForegroundWindow(self._prev_fg_hwnd)
                except Exception:
                    pass

    def _on_entry_submit(self, _event: tk.Event) -> None:  # type: ignore[type-arg]
        if self.entry is None:
            return
        txt = self.entry.get().strip()
        self._hide_entry()
        if txt and self.on_submit_text is not None:
            self._transcript = txt
            self._state = "THINKING"
            self.on_submit_text(txt)

    def _trigger_stop(self) -> None:
        self._state = "ABORTED"
        self._badge = "STOPPED • Cancelled"
        abort_col = self._state_palette("ABORTED")["accent"]
        self.show_toast("Stopped", tier="ABORT", duration_s=1.1, color=abort_col)
        if self.on_stop is not None:
            self.on_stop()

    def _open_settings_dialog(self) -> None:
        if self.root is None or (self._settings_win is not None and self._settings_win.winfo_exists()):
            return
        st = self._theme["settings"]
        win = tk.Toplevel(self.root)
        self._settings_win = win
        win.title("Seabed — Settings")
        win.attributes("-topmost", True)
        win.configure(bg=st["bg"])
        s = self.scale
        ww, wh = int(500 * s), int(380 * s)
        win.geometry(f"{ww}x{wh}+{(self.screen_w - ww)//2}+{int(116 * s)}")
        pad = int(18 * s)
        font_lbl = _px_font("Segoe UI", 14 * s)
        font_ent = _px_font("Consolas", 14 * s)

        tk.Label(win, text="Seabed Settings", bg=st["bg"], fg=st["fg"], font=_px_font("Segoe UI", 20 * s, "bold")).pack(anchor="w", padx=pad, pady=(pad, int(4 * s)))
        tk.Label(win, text="Keys are saved locally to gitignored .env only.", bg=st["bg"], fg=st["fg_muted"], font=_px_font("Segoe UI", 12 * s)).pack(anchor="w", padx=pad, pady=(0, int(12 * s)))

        def _row(label: str, init_val: str, secret: bool = False) -> tk.Entry:
            tk.Label(win, text=label, bg=st["bg"], fg=st["label_fg"], font=font_lbl).pack(anchor="w", padx=pad)
            e = tk.Entry(
                win,
                bg=st["entry_bg"],
                fg=st["entry_fg"],
                insertbackground=st["entry_cursor"],
                highlightthickness=1,
                highlightbackground=st["entry_border"],
                highlightcolor=st["entry_cursor"],
                relief="flat",
                font=font_ent,
                show="*" if secret else "",
            )
            e.insert(0, init_val)
            e.pack(fill="x", padx=pad, pady=(3, int(10 * s)), ipady=int(5 * s))
            return e

        e_gem = _row("GEMINI_API_KEY (free Gemini Live — aistudio.google.com/apikey)", self._settings.get("GEMINI_API_KEY", os.environ.get("GEMINI_API_KEY", "")), secret=True)
        e_groq = _row("GROQ_API_KEY (free Whisper Turbo — console.groq.com/keys)", self._settings.get("GROQ_API_KEY", os.environ.get("GROQ_API_KEY", "")), secret=True)
        e_lang = _row("Online STT Language (e.g. en-IN, en-US)", self._settings.get("STT_LANG", "en-IN"))

        def _save() -> None:
            updates = {
                "GEMINI_API_KEY": e_gem.get().strip(),
                "GROQ_API_KEY": e_groq.get().strip(),
            }
            _upsert_env_keys(updates)
            saved = {**updates, "STT_LANG": e_lang.get().strip() or "en-IN"}
            self._settings.update(saved)
            if self.on_settings_saved is not None:
                self.on_settings_saved(saved)
            win.destroy()

        btn_frame = tk.Frame(win, bg=st["bg"])
        btn_frame.pack(fill="x", padx=pad, pady=pad)
        tk.Button(btn_frame, text="Save & Apply", command=_save, bg=st["primary_btn_bg"], fg=st["primary_btn_fg"], relief="flat", font=font_lbl, padx=14, pady=6).pack(side="right")
        tk.Button(btn_frame, text="Cancel", command=win.destroy, bg=st["secondary_btn_bg"], fg=st["secondary_btn_fg"], relief="flat", font=font_lbl, padx=12, pady=6).pack(side="right", padx=(0, 8))

    def _do_close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self.on_close is not None:
            try:
                self.on_close()
            except Exception:
                pass
        if self.root is not None:
            try:
                self.root.quit()
                self.root.destroy()
            except Exception:
                pass

    def _poll_esc(self) -> None:
        if self._closed or self.root is None:
            return
        if sys.platform == "win32" and not self._editing_text:
            import ctypes

            down = bool(ctypes.windll.user32.GetAsyncKeyState(0x1B) & 0x8000)
            if down and not self._esc_was_down:
                self._trigger_stop()
            self._esc_was_down = down
        self.root.after(40, self._poll_esc)

    # ---------- 60 FPS Render Loop ----------
    def _tick(self) -> None:
        if self._closed or self.root is None:
            return
        while True:
            try:
                kind, payload = self._q.get_nowait()
            except queue.Empty:
                break
            now = time.monotonic()
            if kind == "variant":
                self.variant = payload
                self._theme = get_hud_theme(payload)
                if self.entry is not None:
                    self.entry.configure(
                        bg=self._theme["input_bg"],
                        fg=self._theme["input_fg"],
                        insertbackground=self._theme["input_focus"],
                        highlightbackground=self._theme["input_border"],
                        highlightcolor=self._theme["input_focus"],
                    )
            elif kind == "state":
                st, bg = payload
                self._state = st
                if bg is not None:
                    self._badge = bg
            elif kind == "transcript":
                tx, st = payload
                self._transcript = tx
                if st is not None:
                    self._state = st
            elif kind == "badge":
                self._badge = payload
            elif kind == "waveform":
                if payload:
                    padded = list(payload) + [0.08] * max(0, 18 - len(payload))
                    self._target_bars = padded[:18]
                    # Also respond immediately for crisp visual feedback
                    self._bars = [max(self._bars[i], padded[i] * 0.85) for i in range(18)]
            elif kind == "target":
                rect, label, color, dur = payload
                self._target_box = {"rect": rect, "label": label, "color": color, "expires": now + dur, "t0": now}
            elif kind == "cursor":
                x, y, label, dur = payload
                self._cursor_from = self._cursor_pos
                self._cursor_to = (float(x), float(y))
                self._cursor_t0 = now
                self._cursor_dur = max(0.08, float(dur))
                self._cursor_label = label
                self._cursor_expires = now + 1.5
            elif kind == "ripple":
                x, y, color = payload
                self._ripples.append({"x": float(x), "y": float(y), "color": color, "t0": now, "dur": 0.48})
            elif kind == "toast":
                text, lat_ms, tier, dur, color = payload
                self._toast = {"text": text, "lat_ms": lat_ms, "tier": tier, "expires": now + dur, "color": color}
            elif kind == "response":
                text, r_kind, dur = payload
                self._response = {"text": text, "kind": r_kind, "expires": now + max(0.5, dur)}
            elif kind == "clear_response":
                self._response = None
            elif kind == "close":
                self._do_close()
                return

        decay = 0.20 if self._state == "HEARING" else 0.14
        for i in range(18):
            target = self._target_bars[i] if not self._muted else 0.08
            self._bars[i] += (target - self._bars[i]) * decay
            if self._state == "LISTENING" and not self._muted:
                t = time.monotonic()
                idle_h = 0.12 + 0.07 * math.sin(t * 3.0 + i * 0.55)
                if self._bars[i] < idle_h:
                    self._bars[i] = idle_h
            self._target_bars[i] *= 0.94

        self._draw_pill()
        self._draw_overlay()
        self.root.after(16, self._tick)

    def _draw_pill(self) -> None:
        c = self.pill_canvas
        if c is None:
            return
        c.delete("all")
        s = self.scale
        w, h = self.pill_w, self.pill_h
        th = self._theme
        sp = self._state_palette(self._state)
        accent = sp["accent"]
        aura = sp["aura"]
        dot_col = sp["dot"]
        badge_col = sp["badge_fg"]

        # Outer state-reactive aura + main rounded pill
        outer_r = (20 * s) if self.variant == "b" else (36 * s)
        inner_r = (18 * s) if self.variant == "b" else (34 * s)
        _round_rect(c, 2 * s, 2 * s, w - 2 * s, h - 2 * s, outer_r, fill=aura, outline="")
        _round_rect(c, 4.5 * s, 4.5 * s, w - 4.5 * s, h - 4.5 * s, inner_r, fill=th["pill_bg"], outline=th["pill_border"], width=1)

        # Left pulse orb
        orb_cx, orb_cy = 34 * s, h / 2.0
        pulse = 1.0 + 0.12 * math.sin(time.monotonic() * (7.0 if self._state in ("HEARING", "THINKING") else 2.5))
        c.create_oval(
            orb_cx - 16 * s * pulse, orb_cy - 16 * s * pulse,
            orb_cx + 16 * s * pulse, orb_cy + 16 * s * pulse,
            fill="", outline=aura, width=max(1, int(2 * s)),
        )
        c.create_oval(orb_cx - 8 * s, orb_cy - 8 * s, orb_cx + 8 * s, orb_cy + 8 * s, fill=dot_col, outline="")

        # 18-bar live voice waveform
        wx0 = 64 * s
        bar_step = 6.2 * s
        bar_w = max(2.5, 3.6 * s)
        max_bh = 36 * s
        for i, amp in enumerate(self._bars):
            bh = max(5 * s, min(max_bh, amp * max_bh))
            bx = wx0 + i * bar_step
            color = th["waveform_muted"] if self._muted else accent
            c.create_line(bx, orb_cy - bh / 2.0, bx, orb_cy + bh / 2.0, fill=color, width=bar_w, capstyle=tk.ROUND)

        # Center transcript & status badge (strict pixel width bounds!)
        btns = self._btn_rects()
        tx_x = 188 * s
        max_tx_chars = 34
        disp_tx = self._transcript if len(self._transcript) <= max_tx_chars else "…" + self._transcript[-(max_tx_chars - 1):]
        max_bg_chars = 44
        disp_bg = self._badge if len(self._badge) <= max_bg_chars else self._badge[: max_bg_chars - 1] + "…"
        if not self._editing_text:
            c.create_text(
                tx_x,
                h * 0.35,
                text=disp_tx,
                anchor="w",
                fill=th["text_primary"] if self._state != "MUTED" else th["text_muted"],
                font=_px_font("Segoe UI", 17.5 * s, "bold"),
            )
        c.create_text(
            tx_x,
            h * 0.69,
            text=disp_bg,
            anchor="w",
            fill=badge_col if self._state in ("ACTING", "ABORTED", "ERROR") else th["text_secondary"],
            font=_px_font("Segoe UI", 13.0 * s),
        )

        # Vertical divider before right controls
        c.create_line(btns["mic"][0] - 10 * s, 18 * s, btns["mic"][0] - 10 * s, h - 18 * s, fill=th["pill_divider"], width=max(1, int(s)))

        # Mic toggle
        mr = btns["mic"]
        mic_st = th["btn_mic_muted"] if self._muted else th["btn_mic"]
        _round_rect(c, mr[0], mr[1], mr[2], mr[3], 12 * s, fill=mic_st["bg"], outline=mic_st["border"])
        c.create_text((mr[0] + mr[2]) / 2, (mr[1] + mr[3]) / 2, text="OFF" if self._muted else "MIC", fill=mic_st["fg"], font=_px_font("Segoe UI", 12.5 * s, "bold"))

        # Settings gear
        cr = btns["settings"]
        cfg_st = th["btn_settings"]
        _round_rect(c, cr[0], cr[1], cr[2], cr[3], 10 * s, fill=cfg_st["bg"], outline=cfg_st["border"])
        c.create_text((cr[0] + cr[2]) / 2, (cr[1] + cr[3]) / 2 - 0.5 * s, text="⚙", fill=cfg_st["fg"], font=_px_font("Segoe UI Symbol", 16 * s))

        # STOP button
        sr = btns["stop"]
        stp_st = th["btn_stop"]
        _round_rect(c, sr[0], sr[1], sr[2], sr[3], 12 * s, fill=stp_st["bg"], outline=stp_st["border"])
        c.create_text((sr[0] + sr[2]) / 2, (sr[1] + sr[3]) / 2, text="STOP", fill=stp_st["fg"], font=_px_font("Segoe UI", 12.5 * s, "bold"))

        # Close × button
        xr = btns["close"]
        cls_st = th["btn_close"]
        _round_rect(c, xr[0], xr[1], xr[2], xr[3], 10 * s, fill=cls_st["bg"], outline=cls_st["border"])
        c.create_text((xr[0] + xr[2]) / 2, (xr[1] + xr[3]) / 2 - 1 * s, text="×", fill=cls_st["fg"], font=_px_font("Segoe UI", 19 * s, "bold"))

    def _draw_overlay(self) -> None:
        c = self.ov_canvas
        if c is None:
            return
        c.delete("all")
        now = time.monotonic()
        s = self.scale
        ov = self._theme["overlay"]

        # 1. Target highlight box with corner brackets
        tb = self._target_box
        if tb is not None:
            if now >= tb["expires"]:
                self._target_box = None
            else:
                l, t, r, b = tb["rect"]
                col = tb["color"]
                pad = 4 * s
                l, t, r, b = l - pad, t - pad, r + pad, b + pad
                c.create_rectangle(l, t, r, b, outline=col, width=max(2, int(2.5 * s)))
                blen = min(26 * s, max(12 * s, (r - l) * 0.25), max(12 * s, (b - t) * 0.25))
                bw = max(3, int(4.5 * s))
                for (cx1, cy1, dx, dy) in ((l, t, 1, 1), (r, t, -1, 1), (l, b, 1, -1), (r, b, -1, -1)):
                    c.create_line(cx1, cy1, cx1 + dx * blen, cy1, fill=ov["target_bracket"], width=bw)
                    c.create_line(cx1, cy1, cx1, cy1 + dy * blen, fill=ov["target_bracket"], width=bw)
                if tb["label"]:
                    lbl = tb["label"][:34]
                    tw = max(110 * s, len(lbl) * 8.6 * s + 28 * s)
                    ly = max(12 * s, t - 34 * s)
                    _round_rect(c, l, ly, l + tw, ly + 28 * s, 12 * s, fill=ov["target_label_bg"], outline=col, width=2)
                    c.create_text(l + 14 * s, ly + 14 * s, text=lbl, anchor="w", fill=ov["target_label_fg"], font=_px_font("Segoe UI", 13.5 * s, "bold"))

        # 2. Expanding click ripple rings
        alive_ripples: list[dict[str, Any]] = []
        for rp in self._ripples:
            prog = (now - rp["t0"]) / rp["dur"]
            if prog >= 1.0:
                continue
            alive_ripples.append(rp)
            rad = (10 + 48 * (1.0 - (1.0 - prog) ** 2)) * s
            w = max(1, int((4.0 * (1.0 - prog)) * s))
            c.create_oval(rp["x"] - rad, rp["y"] - rad, rp["x"] + rad, rp["y"] + rad, outline=rp["color"], width=w)
            rad2 = max(4 * s, rad * 0.52)
            c.create_oval(rp["x"] - rad2, rp["y"] - rad2, rp["x"] + rad2, rp["y"] + rad2, outline=ov["ripple_inner"], width=max(1, w - 1))
        self._ripples = alive_ripples

        # 3. Animated AI Ghost Cursor + Trail
        if now < self._cursor_expires:
            p = min(1.0, (now - self._cursor_t0) / self._cursor_dur)
            eased = 1.0 - (1.0 - p) ** 3
            cx = self._cursor_from[0] + (self._cursor_to[0] - self._cursor_from[0]) * eased
            cy = self._cursor_from[1] + (self._cursor_to[1] - self._cursor_from[1]) * eased
            self._cursor_pos = (cx, cy)
            if p < 1.0:
                self._cursor_trail.append((cx, cy, now))
            self._cursor_trail = [(tx, ty, tt) for (tx, ty, tt) in self._cursor_trail if now - tt < 0.25]
            for i, (tx, ty, _tt) in enumerate(self._cursor_trail):
                rad = (2.5 + 0.5 * i) * s
                c.create_oval(tx - rad, ty - rad, tx + rad, ty + rad, fill=ov["cursor_fill"], outline="")
            pts = [
                cx, cy,
                cx + 4 * s, cy + 26 * s,
                cx + 12 * s, cy + 18 * s,
                cx + 23 * s, cy + 16 * s,
            ]
            c.create_polygon(pts, fill=ov["cursor_fill"], outline=ov["cursor_stroke"], width=max(1, int(2 * s)))
            if self._cursor_label:
                tag = self._cursor_label[:20]
                bw = max(74 * s, len(tag) * 8.2 * s + 22 * s)
                _round_rect(c, cx + 20 * s, cy + 22 * s, cx + 20 * s + bw, cy + 48 * s, 11 * s, fill=ov["cursor_label_bg"], outline=ov["cursor_fill"], width=2)
                c.create_text(cx + 20 * s + bw / 2.0, cy + 35 * s, text=tag, fill=ov["cursor_label_fg"], font=_px_font("Segoe UI", 13.0 * s, "bold"))

        # 4. Response / Question Card right below the floating pill
        resp = self._response
        ch = 0.0
        if resp is not None:
            if now >= resp["expires"]:
                self._response = None
            else:
                import textwrap

                r_kind = resp["kind"]
                r_kinds = ov["response_kinds"]
                r_col = r_kinds.get(r_kind, r_kinds["SAY"])
                wrapped = textwrap.wrap(resp["text"].strip(), width=62)[:3] or [resp["text"].strip()[:62]]
                if len(resp["text"].strip()) > 186 and wrapped:
                    wrapped[-1] = wrapped[-1][:59].rstrip() + "…"
                cw = min(self.screen_w - 80 * s, max(360 * s, self.pill_w * 0.92))
                line_h = 22 * s
                ch = 30 * s + len(wrapped) * line_h
                cx1 = max(20 * s, min(self.screen_w - cw - 20 * s, self.pill_x + (self.pill_w - cw) / 2.0))
                if self.pill_y > self.screen_h * 0.5:
                    cy1 = max(20 * s, self.pill_y - ch - 14 * s)
                else:
                    cy1 = self.pill_y + self.pill_h + 12 * s
                _round_rect(c, cx1, cy1, cx1 + cw, cy1 + ch, 18 * s, fill=ov["response_bg"], outline=r_col, width=2)
                c.create_text(
                    cx1 + 18 * s,
                    cy1 + 14 * s,
                    text=r_kind,
                    anchor="w",
                    fill=r_col,
                    font=_px_font("Segoe UI", 11.5 * s, "bold"),
                )
                for li, ln_txt in enumerate(wrapped):
                    c.create_text(
                        cx1 + 18 * s,
                        cy1 + 32 * s + li * line_h,
                        text=ln_txt,
                        anchor="w",
                        fill=ov["response_fg"],
                        font=_px_font("Segoe UI", 14.5 * s),
                    )

        # 5. Bottom-center Action Toast
        ts = self._toast
        if ts is not None:
            if now >= ts["expires"]:
                self._toast = None
            else:
                msg = ts["text"]
                meta_parts = []
                if ts["lat_ms"] is not None:
                    meta_parts.append(f"{ts['lat_ms']:.0f} ms")
                if ts["tier"]:
                    meta_parts.append(ts["tier"].upper())
                full = f"⚡ {msg}" + (f"  •  {' • '.join(meta_parts)}" if meta_parts else "")
                tw = min(self.screen_w - 80 * s, max(280 * s, len(full) * 9.0 * s + 52 * s))
                th_box = 46 * s
                tx1 = (self.screen_w - tw) / 2.0
                if self.pill_y > self.screen_h * 0.5:
                    offset = (ch + 26 * s) if (resp is not None and now < resp["expires"]) else 14 * s
                    ty1 = max(20 * s, self.pill_y - th_box - offset)
                else:
                    ty1 = self.screen_h - 118 * s
                _round_rect(c, tx1, ty1, tx1 + tw, ty1 + th_box, 22 * s, fill=ov["toast_bg"], outline=ts["color"], width=2)
                c.create_text(self.screen_w / 2.0, ty1 + th_box / 2.0, text=full, fill=ov["toast_fg"], font=_px_font("Segoe UI", 15.5 * s, "bold"))
