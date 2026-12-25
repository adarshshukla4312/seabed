"""Cross-platform action execution with atomic modifier-key cleanup.

Backends:
- PlaywrightExecutor: deterministic headless browser dispatch for S1-S6 benchmarks
- LinuxX11Executor: xdotool desktop dispatch for Linux
- Win32Executor: raw ctypes SendInput with per-monitor DPI awareness for Windows
"""

from __future__ import annotations

import asyncio
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from typing import Any, Literal

from src.config import init_dpi_awareness
from src.dsl import MAX_KEY_REPEAT, ParsedAction
from src.perception import map_norm_to_screen

ActionStatus = Literal["done", "failed", "unsupported", "dry_run", "blocked", "stale"]


@dataclass
class ExecutionResult:
    ok: bool
    exec_ms: float
    screen_x: int = 0
    screen_y: int = 0
    error: str = ""
    status: ActionStatus | str = ""
    exec_via: str = ""

    def __post_init__(self) -> None:
        if not self.status:
            self.status = "done" if self.ok else "failed"


class PlaywrightExecutor:
    """Executes parsed actions on a Playwright Page with exact coordinate mapping."""

    def __init__(self, page: Any) -> None:
        self.page = page

    async def execute(self, action: ParsedAction, win_rect: tuple[int, int, int, int]) -> ExecutionResult:
        t0 = time.perf_counter_ns()
        held_mods: list[str] = []
        try:
            if action.kind in ("click", "double_click", "right_click"):
                px, py = map_norm_to_screen(action.x, action.y, win_rect)
                if action.kind == "click":
                    await self.page.mouse.click(px, py)
                elif action.kind == "double_click":
                    await self.page.mouse.dblclick(px, py)
                else:
                    await self.page.mouse.click(px, py, button="right")
                return ExecutionResult(ok=True, exec_ms=_ms_since(t0), screen_x=px, screen_y=py)

            if action.kind == "type":
                await self.page.keyboard.type(action.text, delay=0)
                return ExecutionResult(ok=True, exec_ms=_ms_since(t0))

            if action.kind == "key":
                parts = [p.strip() for p in action.key.split("+") if p.strip()]
                mod_map = {"ctrl": "Control", "shift": "Shift", "alt": "Alt", "meta": "Meta", "cmd": "Meta"}
                key_map = {"enter": "Enter", "esc": "Escape", "escape": "Escape", "tab": "Tab", "backspace": "Backspace"}
                try:
                    for mod in parts[:-1]:
                        mapped = mod_map.get(mod.lower(), mod)
                        await self.page.keyboard.down(mapped)
                        held_mods.append(mapped)
                    main = key_map.get(parts[-1].lower(), parts[-1]) if parts else "Enter"
                    await self.page.keyboard.press(main)
                finally:
                    # Guarantee modifier release even on task cancellation (barge-in safety!)
                    for mod in reversed(held_mods):
                        try:
                            await self.page.keyboard.up(mod)
                        except Exception:
                            pass
                return ExecutionResult(ok=True, exec_ms=_ms_since(t0))

            if action.kind == "scroll":
                px, py = map_norm_to_screen(action.x, action.y, win_rect)
                await self.page.mouse.move(px, py)
                await self.page.mouse.wheel(0, action.dy)
                return ExecutionResult(ok=True, exec_ms=_ms_since(t0), screen_x=px, screen_y=py)

            if action.kind == "wait":
                await asyncio.sleep(min(2.0, action.ms / 1000.0))
                return ExecutionResult(ok=True, exec_ms=_ms_since(t0))

            return ExecutionResult(ok=True, exec_ms=_ms_since(t0))
        except Exception as exc:
            return ExecutionResult(ok=False, exec_ms=_ms_since(t0), error=str(exc))


class LinuxX11Executor:
    """Desktop X11 fallback via xdotool."""

    def __init__(self) -> None:
        self._xdotool = shutil.which("xdotool")

    async def execute(self, action: ParsedAction, win_rect: tuple[int, int, int, int]) -> ExecutionResult:
        t0 = time.perf_counter_ns()
        if not self._xdotool:
            return ExecutionResult(ok=False, exec_ms=_ms_since(t0), error="xdotool not found", status="unsupported")
        if action.kind == "click":
            px, py = map_norm_to_screen(action.x, action.y, win_rect)
            subprocess.run([self._xdotool, "mousemove", "--sync", str(px), str(py), "click", "1"], check=False)
            return ExecutionResult(ok=True, exec_ms=_ms_since(t0), screen_x=px, screen_y=py)
        if action.kind == "type":
            subprocess.run([self._xdotool, "type", "--delay", "0", action.text], check=False)
            return ExecutionResult(ok=True, exec_ms=_ms_since(t0))
        if action.kind == "key":
            rep = max(1, min(MAX_KEY_REPEAT, int(getattr(action, "repeat", 1) or 1)))
            for i in range(rep):
                subprocess.run([self._xdotool, "key", action.key], check=False)
                if rep > 1 and i < rep - 1:
                    await asyncio.sleep(0.02)
            return ExecutionResult(ok=True, exec_ms=_ms_since(t0))
        return ExecutionResult(ok=True, exec_ms=_ms_since(t0))


class Win32Executor:
    """Raw ctypes Win32 SendInput executor with mandatory per-monitor DPI awareness."""

    _VK_MAP: dict[str, int] = {
        "backspace": 0x08,
        "tab": 0x09,
        "enter": 0x0D,
        "return": 0x0D,
        "shift": 0x10,
        "ctrl": 0x11,
        "control": 0x11,
        "alt": 0x12,
        "esc": 0x1B,
        "escape": 0x1B,
        "space": 0x20,
        "pageup": 0x21,
        "pagedown": 0x22,
        "end": 0x23,
        "home": 0x24,
        "left": 0x25,
        "up": 0x26,
        "right": 0x27,
        "down": 0x28,
        "delete": 0x2E,
        "del": 0x2E,
        "win": 0x5B,
        "meta": 0x5B,
        "cmd": 0x5B,
        "plus": 0xBB,
        "equals": 0xBB,
        "minus": 0xBD,
        "volume_mute": 0xAD,
        "mute": 0xAD,
        "volume_down": 0xAE,
        "volume_up": 0xAF,
        "media_next": 0xB0,
        "media_prev": 0xB1,
        "media_play_pause": 0xB3,
        "f1": 0x70, "f2": 0x71, "f3": 0x72, "f4": 0x73,
        "f5": 0x74, "f6": 0x75, "f7": 0x76, "f8": 0x77,
        "f9": 0x78, "f10": 0x79, "f11": 0x7A, "f12": 0x7B,
    }

    _EXTENDED_VKS: set[int] = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2E, 0x5B}

    def __init__(self, app_index: Any | None = None, on_action_visual: Any | None = None) -> None:
        init_dpi_awareness()
        self.app_index = app_index
        self.on_action_visual = on_action_visual
        self._pending_rect: tuple[int, int, int, int] | None = None
        self._pending_target_runtime_id: tuple[int, ...] = ()
        self._pending_target_hwnd: int = 0
        self._pointer_before_cb: Any | None = None
        self._pointer_after_cb: Any | None = None

    def set_next_highlight_rect(self, rect: tuple[int, int, int, int] | None) -> None:
        self._pending_rect = rect

    def set_next_target_element(self, element: Any | None, hwnd: int = 0) -> None:
        rt = getattr(element, "runtime_id", ()) if element is not None else ()
        self._pending_target_runtime_id = tuple(rt) if rt else ()
        self._pending_target_hwnd = int(hwnd or 0)

    def set_pointer_guard(self, before_cb: Any | None, after_cb: Any | None) -> None:
        """Optional callbacks run ONLY if execution falls back to physical pointer SendInput."""
        self._pointer_before_cb = before_cb
        self._pointer_after_cb = after_cb

    def _send_vk(self, vk: int, key_up: bool = False) -> None:
        import ctypes
        from ctypes import wintypes

        class KEYBDINPUT(ctypes.Structure):
            _fields_ = [
                ("wVk", wintypes.WORD),
                ("wScan", wintypes.WORD),
                ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD),
                ("dwExtraInfo", ctypes.c_size_t),
            ]

        class _INPUTUNION(ctypes.Union):
            _fields_ = [("ki", KEYBDINPUT), ("_pad", ctypes.c_byte * 32)]

        class INPUT(ctypes.Structure):
            _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]

        scan = ctypes.windll.user32.MapVirtualKeyW(vk, 0)
        flags = 0
        if vk in self._EXTENDED_VKS:
            flags |= 0x0001  # KEYEVENTF_EXTENDEDKEY
        if key_up:
            flags |= 0x0002  # KEYEVENTF_KEYUP
        inp = INPUT(type=1, u=_INPUTUNION(ki=KEYBDINPUT(vk, scan, flags, 0, 0)))
        ctypes.windll.user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))

    def _launch_app(self, name: str) -> tuple[bool, str]:
        import os

        raw = name.strip().strip('"').strip("'")
        try:
            os.startfile(raw)  # type: ignore[attr-defined]
            return True, ""
        except Exception as exc:
            return False, str(exc)

    def _send_unicode_unit(self, code: int) -> None:
        import ctypes
        from ctypes import wintypes

        class KEYBDINPUT(ctypes.Structure):
            _fields_ = [
                ("wVk", wintypes.WORD),
                ("wScan", wintypes.WORD),
                ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD),
                ("dwExtraInfo", ctypes.c_size_t),
            ]

        class _INPUTUNION(ctypes.Union):
            _fields_ = [("ki", KEYBDINPUT), ("_pad", ctypes.c_byte * 32)]

        class INPUT(ctypes.Structure):
            _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]

        inp_down = INPUT(type=1, u=_INPUTUNION(ki=KEYBDINPUT(0, code, 0x0004, 0, 0)))  # KEYEVENTF_UNICODE
        inp_up = INPUT(type=1, u=_INPUTUNION(ki=KEYBDINPUT(0, code, 0x0004 | 0x0002, 0, 0)))  # + KEYUP
        arr = (INPUT * 2)(inp_down, inp_up)
        ctypes.windll.user32.SendInput(2, ctypes.byref(arr), ctypes.sizeof(INPUT))

    def _send_unicode_char(self, ch: str) -> None:
        # Encode as UTF-16LE code units so non-BMP characters (e.g. emoji) send proper surrogate pairs.
        raw = ch.encode("utf-16-le")
        for i in range(0, len(raw), 2):
            unit = int.from_bytes(raw[i : i + 2], "little")
            self._send_unicode_unit(unit)

    def _clipboard_has_nontext_payload(self) -> bool:
        import ctypes

        user32 = ctypes.windll.user32
        # CF_BITMAP=2, CF_DIB=8, CF_HDROP=15, CF_ENHMETAFILE=14, CF_DIBV5=17
        return any(bool(user32.IsClipboardFormatAvailable(fmt)) for fmt in (2, 8, 14, 15, 17))

    async def _paste_text_preserving_clipboard(self, text: str) -> bool:
        """Paste text atomically via Ctrl+V (bypasses WinUI 3 SendInput overrun) while preserving text clipboard."""
        from src.os_tools import clipboard_get, clipboard_set

        if self._clipboard_has_nontext_payload():
            return False
        prev_ok, prev_txt, _prev_err = clipboard_get(max_chars=256_000)
        if not prev_ok:
            return False
        set_ok, _set_err = clipboard_set(text)
        if not set_ok:
            return False
        try:
            self._send_vk(0x11, key_up=False)  # VK_CONTROL
            await asyncio.sleep(0.025)
            self._send_vk(0x56, key_up=False)  # 'V'
            await asyncio.sleep(0.02)
            self._send_vk(0x56, key_up=True)
            # Give WinUI 3 / Chromium targets time to consume CF_UNICODETEXT before restoring.
            await asyncio.sleep(0.085)
        finally:
            self._send_vk(0x11, key_up=True)
            if prev_txt:
                clipboard_set(prev_txt)
        return True

    async def _type_unicode_paced(self, text: str, delay_s: float = 0.008) -> None:
        import ctypes

        user32 = ctypes.windll.user32
        for ch in text:
            if ch == "\n":
                user32.keybd_event(0x0D, 0, 0, 0)
                user32.keybd_event(0x0D, 0, 0x0002, 0)
            else:
                self._send_unicode_char(ch)
            if delay_s > 0:
                await asyncio.sleep(delay_s)

    def _key_vk(self, name: str) -> int | None:
        low = name.strip().lower()
        if low in self._VK_MAP:
            return self._VK_MAP[low]
        if len(low) == 1 and ("a" <= low <= "z" or "0" <= low <= "9"):
            return ord(low.upper())
        return None

    async def execute(self, action: ParsedAction, win_rect: tuple[int, int, int, int]) -> ExecutionResult:
        t0 = time.perf_counter_ns()
        if sys.platform != "win32":
            return ExecutionResult(ok=False, exec_ms=_ms_since(t0), error="Win32Executor requires Windows")
        import ctypes

        user32 = ctypes.windll.user32
        if action.kind in ("click", "double_click", "right_click"):
            px, py = map_norm_to_screen(action.x, action.y, win_rect)
            rect = self._pending_rect
            rt_id = self._pending_target_runtime_id
            target_hwnd = self._pending_target_hwnd
            before_cb = self._pointer_before_cb
            after_cb = self._pointer_after_cb
            self._pending_rect = None
            self._pending_target_runtime_id = ()
            self._pending_target_hwnd = 0
            self._pointer_before_cb = None
            self._pointer_after_cb = None
            if self.on_action_visual is not None:
                try:
                    self.on_action_visual(action.kind, (px, py), rect, action.label)
                except Exception:
                    pass
            # UIA Pattern-First click: immune to cursor movement, HUD occlusion, and DPI drift.
            if action.kind == "click" and rt_id and target_hwnd:
                try:
                    from src.os_state import try_uia_click_pattern

                    p_ok, p_via, _p_err = await asyncio.to_thread(try_uia_click_pattern, rt_id, target_hwnd)
                    if p_ok:
                        return ExecutionResult(
                            ok=True,
                            exec_ms=_ms_since(t0),
                            screen_x=px,
                            screen_y=py,
                            exec_via=p_via,
                        )
                except Exception:
                    pass
            did_before = False
            try:
                if before_cb is not None:
                    did_before = bool(before_cb())
                    if did_before:
                        await asyncio.sleep(0.035)
                user32.SetCursorPos(px, py)
                if action.kind == "click":
                    user32.mouse_event(0x0002, 0, 0, 0, 0)  # LEFTDOWN
                    user32.mouse_event(0x0004, 0, 0, 0, 0)  # LEFTUP
                elif action.kind == "double_click":
                    for _ in range(2):
                        user32.mouse_event(0x0002, 0, 0, 0, 0)
                        user32.mouse_event(0x0004, 0, 0, 0, 0)
                        await asyncio.sleep(0.03)
                else:
                    user32.mouse_event(0x0008, 0, 0, 0, 0)  # RIGHTDOWN
                    user32.mouse_event(0x0010, 0, 0, 0, 0)  # RIGHTUP
            finally:
                if did_before and after_cb is not None:
                    try:
                        after_cb()
                    except Exception:
                        pass
            return ExecutionResult(ok=True, exec_ms=_ms_since(t0), screen_x=px, screen_y=py, exec_via="send_input")

        if action.kind == "type":
            txt = action.text
            target_hwnd = self._pending_target_hwnd
            self._pending_target_runtime_id = ()
            self._pending_target_hwnd = 0
            self._pointer_before_cb = None
            self._pointer_after_cb = None
            # Try self-verifying UIA ValuePattern on native single-line Edit/ComboBox first.
            if txt and "\n" not in txt:
                try:
                    from src.os_state import try_uia_set_value

                    v_ok, v_via, _v_err = await asyncio.to_thread(try_uia_set_value, txt, target_hwnd)
                    if v_ok:
                        return ExecutionResult(ok=True, exec_ms=_ms_since(t0), exec_via=v_via)
                except Exception:
                    pass
            pasted = False
            if len(txt) >= 12 or "\n" in txt:
                try:
                    pasted = await self._paste_text_preserving_clipboard(txt)
                except Exception:
                    pasted = False
            if not pasted:
                await self._type_unicode_paced(txt, delay_s=0.008)
            return ExecutionResult(
                ok=True,
                exec_ms=_ms_since(t0),
                exec_via="clipboard_paste" if pasted else "unicode_paced",
            )

        if action.kind == "key":
            parts = [p.strip() for p in action.key.split("+") if p.strip()]
            vks = [self._key_vk(p) for p in parts]
            if not vks or any(v is None for v in vks):
                return ExecutionResult(ok=False, exec_ms=_ms_since(t0), error=f"Unknown key: {action.key}")
            rep = max(1, min(MAX_KEY_REPEAT, int(getattr(action, "repeat", 1) or 1)))
            held: list[int] = []
            try:
                for vk in vks[:-1]:
                    assert vk is not None
                    self._send_vk(vk, key_up=False)
                    held.append(vk)
                if held:
                    await asyncio.sleep(0.03)
                main_vk = vks[-1]
                assert main_vk is not None
                for i in range(rep):
                    self._send_vk(main_vk, key_up=False)
                    await asyncio.sleep(0.02)
                    self._send_vk(main_vk, key_up=True)
                    if rep > 1 and i < rep - 1:
                        await asyncio.sleep(0.02)
            finally:
                for vk in reversed(held):
                    self._send_vk(vk, key_up=True)
            if main_vk == 0x5B:  # Win key: let Start Menu open before next action
                await asyncio.sleep(0.35)
            return ExecutionResult(ok=True, exec_ms=_ms_since(t0))

        if action.kind == "launch":
            if self.app_index is not None:
                ok, display_name, err = self.app_index.launch(action.text)
                if self.on_action_visual is not None and ok:
                    try:
                        self.on_action_visual("launch", (0, 0), None, display_name)
                    except Exception:
                        pass
                return ExecutionResult(ok=ok, exec_ms=_ms_since(t0), error=err if not ok else "")
            ok, err = self._launch_app(action.text)
            return ExecutionResult(ok=ok, exec_ms=_ms_since(t0), error=err)

        if action.kind == "scroll":
            if action.x == 0 and action.y == 0:
                from ctypes import wintypes

                pt = wintypes.POINT()
                user32.GetCursorPos(ctypes.byref(pt))
                px, py = int(pt.x), int(pt.y)
            else:
                px, py = map_norm_to_screen(action.x, action.y, win_rect)
                user32.SetCursorPos(px, py)
            if self.on_action_visual is not None:
                try:
                    self.on_action_visual("scroll", (px, py), None, "down" if action.dy > 0 else "up")
                except Exception:
                    pass
            # Win32 MOUSEEVENTF_WHEEL (0x0800): positive=up, negative=down (opposite of browser dy)
            delta = int(-action.dy)
            user32.mouse_event(0x0800, 0, 0, delta, 0)
            return ExecutionResult(ok=True, exec_ms=_ms_since(t0), screen_x=px, screen_y=py)

        if action.kind == "wait":
            await asyncio.sleep(min(2.0, action.ms / 1000.0))
            return ExecutionResult(ok=True, exec_ms=_ms_since(t0))

        return ExecutionResult(ok=True, exec_ms=_ms_since(t0))


def _ms_since(start_ns: int) -> float:
    return round(max(0, time.perf_counter_ns() - start_ns) / 1_000_000.0, 3)
