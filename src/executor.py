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
from typing import Any

from src.config import init_dpi_awareness
from src.dsl import ParsedAction
from src.perception import map_norm_to_screen


@dataclass
class ExecutionResult:
    ok: bool
    exec_ms: float
    screen_x: int = 0
    screen_y: int = 0
    error: str = ""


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
            return ExecutionResult(ok=False, exec_ms=_ms_since(t0), error="xdotool not found")
        if action.kind == "click":
            px, py = map_norm_to_screen(action.x, action.y, win_rect)
            subprocess.run([self._xdotool, "mousemove", "--sync", str(px), str(py), "click", "1"], check=False)
            return ExecutionResult(ok=True, exec_ms=_ms_since(t0), screen_x=px, screen_y=py)
        if action.kind == "type":
            subprocess.run([self._xdotool, "type", "--delay", "0", action.text], check=False)
            return ExecutionResult(ok=True, exec_ms=_ms_since(t0))
        if action.kind == "key":
            subprocess.run([self._xdotool, "key", action.key], check=False)
            return ExecutionResult(ok=True, exec_ms=_ms_since(t0))
        return ExecutionResult(ok=True, exec_ms=_ms_since(t0))


class Win32Executor:
    """Raw ctypes Win32 SendInput executor with mandatory per-monitor DPI awareness."""

    def __init__(self) -> None:
        init_dpi_awareness()

    async def execute(self, action: ParsedAction, win_rect: tuple[int, int, int, int]) -> ExecutionResult:
        t0 = time.perf_counter_ns()
        if sys.platform != "win32":
            return ExecutionResult(ok=False, exec_ms=_ms_since(t0), error="Win32Executor requires Windows")
        import ctypes

        if action.kind == "click":
            px, py = map_norm_to_screen(action.x, action.y, win_rect)
            ctypes.windll.user32.SetCursorPos(px, py)
            ctypes.windll.user32.mouse_event(0x0002, 0, 0, 0, 0)  # LEFTDOWN
            ctypes.windll.user32.mouse_event(0x0004, 0, 0, 0, 0)  # LEFTUP
            return ExecutionResult(ok=True, exec_ms=_ms_since(t0), screen_x=px, screen_y=py)
        return ExecutionResult(ok=False, exec_ms=_ms_since(t0), error=f"Action {action.kind} not implemented on Win32")


def _ms_since(start_ns: int) -> float:
    return round(max(0, time.perf_counter_ns() - start_ns) / 1_000_000.0, 3)
