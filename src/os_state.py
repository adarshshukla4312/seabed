"""Pure General OS Grounding & Dynamic App Discovery (zero hardcoded regexes, hotkeys, or site tables).

Maintains a lock-free OSStateSlot (mirroring FrameSlot) containing:
  - Foreground window title, HWND, bounding rect
  - Numbered Windows UIAutomation interactive elements with exact screen bounding boxes
  - Optional control values (e.g. focused Edit text)
And provides WindowsAppIndex backed purely by Windows Get-StartApps, App Paths, PATH, and OS URI handlers.
"""

from __future__ import annotations

import asyncio
import array
import atexit
import difflib
import json
import math
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable

_UIA_CONTROL_TYPES = frozenset({
    "ButtonControl",
    "TabItemControl",
    "MenuItemControl",
    "HyperlinkControl",
    "EditControl",
    "ListItemControl",
    "CheckBoxControl",
    "ComboBoxControl",
    "RadioButtonControl",
    "TreeItemControl",
    "SliderControl",
    "ProgressBarControl",
})

_TYPE_PRIORITY: dict[str, int] = {
    "Edit": 100,
    "ComboBox": 95,
    "Slider": 92,
    "Hyperlink": 90,
    "Button": 85,
    "CheckBox": 80,
    "RadioButton": 78,
    "TabItem": 75,
    "MenuItem": 70,
    "ProgressBar": 65,
    "TreeItem": 60,
    "ListItem": 50,
}

_CAPTION_NAMES = frozenset({
    "minimize",
    "maximize",
    "restore",
    "close",
    "system",
    "minimize window",
    "maximize window",
    "restore window",
    "close window",
    "close all",
})

_INPUT_TYPES = frozenset({"Edit", "ComboBox"})
_SLIDER_TYPES = frozenset({"Slider", "ProgressBar"})
_VALUE_TYPES = frozenset({"Edit", "ComboBox", "Slider", "ProgressBar"})
_URI_PREFIXES = ("http://", "https://")
_TREE_SCOPE_DESCENDANTS = 4

_ROLE_SHORT: dict[str, str] = {
    "Hyperlink": "lnk",
    "Button": "btn",
    "Edit": "edt",
    "TabItem": "tab",
    "MenuItem": "mnu",
    "ListItem": "lst",
    "CheckBox": "chk",
    "ComboBox": "cmb",
    "RadioButton": "rad",
    "TreeItem": "tre",
    "Slider": "sld",
    "ProgressBar": "prg",
}


@dataclass(frozen=True)
class UIElement:
    idx: int
    control_type: str
    name: str
    value: str
    rect: tuple[int, int, int, int]  # (left, top, right, bottom)
    cx: int
    cy: int
    is_chrome: bool = False
    runtime_id: tuple[int, ...] = ()
    is_selected: bool = False


@dataclass(frozen=True)
class _CandidateElement:
    control_type: str
    name: str
    value: str
    rect: tuple[int, int, int, int]
    cx: int
    cy: int
    width: int
    height: int
    is_chrome: bool
    is_caption: bool
    runtime_id: tuple[int, ...] = ()
    is_selected: bool = False


def _parse_runtime_id(raw: Any) -> tuple[int, ...]:
    """Convert a COM SAFEARRAY/tuple/list RuntimeId into an immutable int tuple."""
    if raw is None:
        return ()
    try:
        vals = tuple(int(x) for x in raw)
        return vals if vals else ()
    except Exception:
        return ()


# ---------- Persistent COM STA UIA Worker Threads ----------
# Decouples read-only perception (`observe`/`READ`/delta checks) from UIA pattern execution
# (`Invoke`/`Select`/`Toggle`/`SetValue`) so neither incurs per-call COM init/teardown overhead
# and a modal-blocking Invoke() can never freeze foreground perception.

_UIA_STOP = object()


class _UIAWorkerThread:
    """Single persistent daemon thread owning one COM STA apartment for UIAutomation calls."""

    def __init__(self, name: str) -> None:
        self._name = name
        self._q: queue.Queue[Any] = queue.Queue()
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._ident: int = 0
        self._auto_mod_id: int = 0
        self._stop_event = threading.Event()

    def _ensure_started(self, expected_auto_mod_id: int) -> bool:
        if sys.platform != "win32":
            return False
        with self._lock:
            if (
                self._thread is not None
                and self._thread.is_alive()
                and self._auto_mod_id == expected_auto_mod_id
            ):
                return True
            if self._thread is not None and self._thread.is_alive():
                self._stop_event.set()
                self._q.put(_UIA_STOP)
            self._stop_event = threading.Event()
            self._auto_mod_id = expected_auto_mod_id
            self._q = queue.Queue()
            t = threading.Thread(target=self._run, args=(self._q, self._stop_event), name=self._name, daemon=True)
            self._thread = t
            t.start()
            return True

    def _run(self, job_q: queue.Queue[Any], stop_ev: threading.Event) -> None:
        self._ident = threading.get_ident()
        try:
            import uiautomation as auto

            with auto.UIAutomationInitializerInThread():
                while not stop_ev.is_set():
                    try:
                        item = job_q.get(timeout=0.5)
                    except queue.Empty:
                        continue
                    if item is _UIA_STOP:
                        break
                    fn, args, kwargs, done_ev, box = item
                    try:
                        box["value"] = fn(auto, *args, **kwargs)
                    except BaseException as exc:
                        box["error"] = exc
                    finally:
                        done_ev.set()
        except BaseException as exc:
            # Drain queued waiters cleanly if COM initialization fails.
            while True:
                try:
                    item = job_q.get_nowait()
                except queue.Empty:
                    break
                if item is _UIA_STOP:
                    break
                _fn, _args, _kwargs, done_ev, box = item
                box["error"] = exc
                done_ev.set()

    def call(
        self,
        fn: Callable[..., Any],
        *args: Any,
        timeout_s: float = 1.5,
        **kwargs: Any,
    ) -> Any:
        """Execute `fn(auto, *args, **kwargs)` on the persistent COM STA thread."""
        if sys.platform != "win32":
            raise RuntimeError("UIA STA worker requires Windows")
        import uiautomation as auto

        # Run inline if already on this worker thread to prevent self-deadlock.
        if threading.get_ident() == self._ident:
            return fn(auto, *args, **kwargs)

        # Keep test-injected fakes off the persistent COM worker so mock patching stays deterministic.
        if type(auto).__name__ != "module" or not hasattr(auto, "UIAutomationInitializerInThread"):
            with auto.UIAutomationInitializerInThread():
                return fn(auto, *args, **kwargs)

        self._ensure_started(id(auto))
        done_ev = threading.Event()
        box: dict[str, Any] = {}
        self._q.put((fn, args, kwargs, done_ev, box))
        if not done_ev.wait(timeout=max(0.05, float(timeout_s))):
            raise TimeoutError(f"{self._name} timed out after {timeout_s:.2f}s")
        if "error" in box:
            raise box["error"]
        return box.get("value")

    def stop(self) -> None:
        with self._lock:
            self._stop_event.set()
            t = self._thread
            if t is not None and t.is_alive():
                self._q.put(_UIA_STOP)
            self._thread = None


_UIA_PERCEPTION_WORKER = _UIAWorkerThread("Seabed-UIA-Perception")
_UIA_ACTION_WORKER = _UIAWorkerThread("Seabed-UIA-Action")


def _get_uia_perception_worker() -> _UIAWorkerThread:
    return _UIA_PERCEPTION_WORKER


def _get_uia_action_worker() -> _UIAWorkerThread:
    return _UIA_ACTION_WORKER


# ---------- Win32 SetWinEventHook Event Bus ----------
EVENT_SYSTEM_FOREGROUND = 0x0003
EVENT_OBJECT_CREATE = 0x8000
EVENT_OBJECT_NAMECHANGE = 0x800C
OBJID_WINDOW = 0
WINEVENT_OUTOFCONTEXT = 0x0000
WINEVENT_SKIPOWNPROCESS = 0x0002
WM_QUIT = 0x0012


class WinEventMonitor:
    """Event-driven Win32 focus/title/window-create bus backed by SetWinEventHook.

    Uses a dedicated daemon thread with a GetMessageW pump so OS window transitions wake
    `_background_observer()` and `_smart_settle()` immediately instead of polling sleeps.
    """

    def __init__(self, skip_pids: set[int] | None = None) -> None:
        self._skip_pids: set[int] = set(skip_pids or ())
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._seq: int = 0
        self._fg_seq: int = 0
        self._title_seq: int = 0
        self._last_hwnd: int = 0
        self._last_kind: str = ""
        self._last_ns: int = 0
        self._thread: threading.Thread | None = None
        self._thread_id: int = 0
        self._ready = threading.Event()
        self._active = False
        self._proc: Any = None  # Strong ref prevents GC of active ctypes WINEVENTPROC callback
        self._async_waiters: list[tuple[asyncio.AbstractEventLoop, asyncio.Event, int]] = []

    @property
    def active(self) -> bool:
        return self._active

    def set_skip_pids(self, skip_pids: set[int] | None) -> None:
        with self._lock:
            self._skip_pids = set(skip_pids or ())

    def snapshot(self) -> tuple[int, str, int]:
        with self._lock:
            return self._seq, self._last_kind, self._last_hwnd

    def seq(self) -> int:
        with self._lock:
            return self._seq

    def record_event(self, kind: str, hwnd: int = 0) -> int:
        """Record an OS window transition event and wake all sync/async waiters."""
        now_ns = time.perf_counter_ns()
        to_notify: list[tuple[asyncio.AbstractEventLoop, asyncio.Event]] = []
        with self._cond:
            self._seq += 1
            if kind == "foreground":
                self._fg_seq = self._seq
            elif kind == "namechange":
                self._title_seq = self._seq
            self._last_kind = kind
            self._last_hwnd = int(hwnd or 0)
            self._last_ns = now_ns
            seq = self._seq
            self._cond.notify_all()
            if self._async_waiters:
                keep: list[tuple[asyncio.AbstractEventLoop, asyncio.Event, int]] = []
                for loop, ev, since in self._async_waiters:
                    if seq > since:
                        to_notify.append((loop, ev))
                    else:
                        keep.append((loop, ev, since))
                self._async_waiters = keep
        for loop, ev in to_notify:
            try:
                if not loop.is_closed():
                    loop.call_soon_threadsafe(ev.set)
            except Exception:
                pass
        return seq

    def wait_for_event(self, since_seq: int, timeout_s: float = 0.5) -> tuple[int, str, int]:
        deadline = time.monotonic() + max(0.0, float(timeout_s))
        with self._cond:
            while self._seq <= since_seq:
                rem = deadline - time.monotonic()
                if rem <= 0:
                    break
                self._cond.wait(timeout=rem)
            return self._seq, self._last_kind, self._last_hwnd

    async def async_wait_for_event(self, since_seq: int, timeout_s: float = 0.5) -> tuple[int, str, int]:
        loop = asyncio.get_running_loop()
        ev = asyncio.Event()
        with self._lock:
            if self._seq > since_seq:
                return self._seq, self._last_kind, self._last_hwnd
            entry = (loop, ev, int(since_seq))
            self._async_waiters.append(entry)
        try:
            await asyncio.wait_for(ev.wait(), timeout=max(0.01, float(timeout_s)))
        except asyncio.TimeoutError:
            pass
        finally:
            with self._lock:
                if entry in self._async_waiters:
                    self._async_waiters.remove(entry)
        return self.snapshot()

    def start(self) -> bool:
        if sys.platform != "win32":
            return False
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return self._active
            self._ready.clear()
            t = threading.Thread(target=self._pump_main, name="Seabed-WinEventHook", daemon=True)
            self._thread = t
            t.start()
        self._ready.wait(timeout=0.5)
        return self._active

    def _pump_main(self) -> None:
        try:
            import ctypes
            from ctypes import wintypes

            user32 = ctypes.windll.user32
            kernel32 = ctypes.windll.kernel32
            tid = int(kernel32.GetCurrentThreadId())
            self._thread_id = tid

            winevent_proc_t = ctypes.WINFUNCTYPE(
                None,
                wintypes.HANDLE,
                wintypes.DWORD,
                wintypes.HWND,
                ctypes.c_long,
                ctypes.c_long,
                wintypes.DWORD,
                wintypes.DWORD,
            )
            user32.SetWinEventHook.argtypes = [
                wintypes.DWORD,
                wintypes.DWORD,
                wintypes.HMODULE,
                winevent_proc_t,
                wintypes.DWORD,
                wintypes.DWORD,
                wintypes.DWORD,
            ]
            user32.SetWinEventHook.restype = wintypes.HANDLE
            user32.UnhookWinEvent.argtypes = [wintypes.HANDLE]
            user32.UnhookWinEvent.restype = wintypes.BOOL
            user32.GetForegroundWindow.restype = wintypes.HWND
            user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
            user32.GetWindowThreadProcessId.restype = wintypes.DWORD
            user32.IsWindowVisible.argtypes = [wintypes.HWND]
            user32.IsWindowVisible.restype = wintypes.BOOL
            user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
            user32.GetMessageW.restype = wintypes.BOOL
            user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
            user32.PostThreadMessageW.restype = wintypes.BOOL

            # Force creation of the thread message queue before marking ready so stop() never races.
            msg = wintypes.MSG()
            user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)

            def _callback(
                _h_hook: int,
                event: int,
                hwnd: int,
                id_object: int,
                _id_child: int,
                _ev_thread: int,
                _ev_time: int,
            ) -> None:
                try:
                    h = int(hwnd or 0)
                    if not h:
                        return
                    if event == EVENT_SYSTEM_FOREGROUND:
                        pid = wintypes.DWORD(0)
                        user32.GetWindowThreadProcessId(h, ctypes.byref(pid))
                        with self._lock:
                            if pid.value in self._skip_pids:
                                return
                        self.record_event("foreground", h)
                    elif event == EVENT_OBJECT_CREATE and id_object == OBJID_WINDOW:
                        if not user32.IsWindowVisible(h):
                            return
                        pid = wintypes.DWORD(0)
                        user32.GetWindowThreadProcessId(h, ctypes.byref(pid))
                        with self._lock:
                            if pid.value in self._skip_pids:
                                return
                        self.record_event("create", h)
                    elif event == EVENT_OBJECT_NAMECHANGE and id_object == OBJID_WINDOW:
                        fg_h = int(user32.GetForegroundWindow() or 0)
                        if h != fg_h:
                            return
                        pid = wintypes.DWORD(0)
                        user32.GetWindowThreadProcessId(h, ctypes.byref(pid))
                        with self._lock:
                            if pid.value in self._skip_pids:
                                return
                        self.record_event("namechange", h)
                except Exception:
                    return

            self._proc = winevent_proc_t(_callback)
            flags = WINEVENT_OUTOFCONTEXT | WINEVENT_SKIPOWNPROCESS
            hooks: list[int] = []
            for ev_id in (EVENT_SYSTEM_FOREGROUND, EVENT_OBJECT_CREATE, EVENT_OBJECT_NAMECHANGE):
                hh = user32.SetWinEventHook(ev_id, ev_id, None, self._proc, 0, 0, flags)
                if hh:
                    hooks.append(int(hh))

            self._active = bool(hooks)
            self._ready.set()
            if not hooks:
                return

            while True:
                rc = int(user32.GetMessageW(ctypes.byref(msg), None, 0, 0))
                if rc <= 0:
                    break
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))

            for hh in hooks:
                try:
                    user32.UnhookWinEvent(hh)
                except Exception:
                    pass
        except Exception:
            self._active = False
            self._ready.set()
        finally:
            self._active = False
            self._proc = None

    def stop(self) -> None:
        tid = self._thread_id
        t = self._thread
        self._active = False
        if tid and sys.platform == "win32":
            try:
                import ctypes

                ctypes.windll.user32.PostThreadMessageW(int(tid), WM_QUIT, 0, 0)
            except Exception:
                pass
        if t is not None and t.is_alive() and threading.current_thread() is not t:
            t.join(timeout=0.35)
        with self._lock:
            self._thread = None
            self._thread_id = 0


_ACTIVE_EVENT_MONITORS: list[WinEventMonitor] = []


def shutdown_uia_workers() -> None:
    """Cleanly stop persistent COM STA threads and WinEventHook monitors."""
    for mon in list(_ACTIVE_EVENT_MONITORS):
        try:
            mon.stop()
        except Exception:
            pass
    _ACTIVE_EVENT_MONITORS.clear()
    _UIA_PERCEPTION_WORKER.stop()
    _UIA_ACTION_WORKER.stop()


atexit.register(shutdown_uia_workers)


_MODAL_CUE_WORDS = ("close dialog", "cancel", "dismiss")


def _select_chrome_for_prompt(chrome: list[UIElement], budget: int) -> list[UIElement]:
    """Keep ordered TabItem siblings intact (plus selected tab) ahead of secondary toolbar chrome."""
    if budget <= 0 or not chrome:
        return []
    tabs = [el for el in chrome if el.control_type == "TabItem"]
    if not tabs:
        return chrome[: budget - 3] + chrome[-3:] if (len(chrome) > budget and budget >= 4) else chrome[:budget]
    non_tabs = [el for el in chrome if el.control_type != "TabItem"]
    if len(tabs) <= budget:
        kept_tabs = tabs
    else:
        sel = [el for el in tabs if el.is_selected]
        kept_tabs = tabs[: max(1, budget - len(sel) - 1)]
        for s in sel:
            if s not in kept_tabs and len(kept_tabs) < budget:
                kept_tabs.append(s)
        if tabs[-1] not in kept_tabs and len(kept_tabs) < budget:
            kept_tabs.append(tabs[-1])
        kept_tabs.sort(key=lambda e: e.cx)
    rem = max(0, budget - len(kept_tabs))
    if rem <= 0 or not non_tabs:
        return kept_tabs
    kept_other = non_tabs[: rem - 3] + non_tabs[-3:] if (len(non_tabs) > rem and rem >= 4) else non_tabs[:rem]
    return kept_tabs + kept_other


def _is_iconic_hwnd(hwnd: int) -> bool:
    if sys.platform != "win32" or not hwnd:
        return False
    try:
        import ctypes

        return bool(ctypes.windll.user32.IsIconic(int(hwnd)))
    except Exception:
        return False


def is_modal_elements(elements: list[UIElement] | tuple[UIElement, ...]) -> bool:
    """Return True when non-chrome UI elements represent a focused modal/dialog overlay."""
    content = [el for el in elements if not el.is_chrome]
    if not (1 <= len(content) <= 8):
        return False
    for el in content:
        low = (el.name or "").strip().lower()
        if any(cue in low for cue in _MODAL_CUE_WORDS):
            return True
    return False


@dataclass
class OSStateSnapshot:
    seq: int = 0
    ts_mono_ns: int = 0
    win_title: str = ""
    hwnd: int = 0
    win_rect: tuple[int, int, int, int] = (0, 0, 1920, 1080)  # (left, top, width, height)
    elements: list[UIElement] = field(default_factory=list)
    scan_ms: float = 0.0
    has_document: bool = False
    content_count: int = 0
    chrome_count: int = 0

    def age_ms(self) -> float:
        if self.ts_mono_ns == 0:
            return 1e9
        return round(max(0, time.perf_counter_ns() - self.ts_mono_ns) / 1_000_000.0, 2)

    def element_by_id(self, idx: int) -> UIElement | None:
        for el in self.elements:
            if el.idx == idx:
                return el
        return None

    def is_modal(self) -> bool:
        return is_modal_elements(self.elements)

    def format_for_prompt(
        self,
        installed_apps: list[str],
        recent_actions: list[str] | None = None,
        max_elements: int = 35,
        hide_chrome_on_modal: bool = True,
    ) -> str:
        lines: list[str] = [f"Win: {self.win_title or 'Desktop'}"]
        if installed_apps:
            lines.append("Apps: " + ", ".join(installed_apps))
        if recent_actions:
            lines.append("Recent: " + " | ".join(recent_actions[-3:]))
        content = [el for el in self.elements if not el.is_chrome]
        chrome = [el for el in self.elements if el.is_chrome]
        modal_active = bool(hide_chrome_on_modal and is_modal_elements(self.elements))
        doc_flag = "yes" if self.has_document else "no"
        limit = max(0, int(max_elements))
        if not self.elements or limit == 0:
            suffix = "(none)" if not self.elements else "(hidden)"
            lines.append(f"UI (doc={doc_flag}, content={len(content)}, chrome={len(chrome)}): {suffix}")
            return "\n".join(lines)

        if modal_active:
            shown_content = _trim_content_for_prompt(content, limit)
            shown_chrome: list[UIElement] = []
        elif content and chrome and (len(content) + len(chrome) > limit):
            tab_n = sum(1 for el in chrome if el.control_type == "TabItem")
            min_ch = min(len(chrome), max(6 if limit >= 16 else max(1, limit // 4), min(tab_n, max(1, limit // 2))))
            c_cap = max(1, limit - min_ch)
            shown_content = _trim_content_for_prompt(content, c_cap)
            rem = max(0, limit - len(shown_content))
            shown_chrome = _select_chrome_for_prompt(chrome, rem)
        else:
            shown_content = _trim_content_for_prompt(content, limit)
            rem = max(0, limit - len(shown_content))
            shown_chrome = _select_chrome_for_prompt(chrome, rem)

        def _fmt(el: UIElement) -> str:
            wl, wt, ww, wh = self.win_rect
            nx = max(0, min(99, int(round(((el.cx - wl) / max(1, ww)) * 99))))
            ny = max(0, min(99, int(round(((el.cy - wt) / max(1, wh)) * 99))))
            role = _ROLE_SHORT.get(el.control_type, el.control_type[:3].lower())
            val_limit = 48 if el.control_type in _SLIDER_TYPES else 20
            val_part = f'="{el.value[:val_limit]}"' if el.value else ""
            sel_part = " [selected]" if el.is_selected else ""
            short_name = el.name if len(el.name) <= 44 else el.name[:43] + "…"
            return f"[{el.idx}] {role}@{nx},{ny} {short_name!r}{val_part}{sel_part}"

        lines.append(f"UI (doc={doc_flag}, content={len(content)}, chrome={len(chrome)}):")
        for el in shown_content:
            lines.append(_fmt(el))
        if shown_chrome:
            lines.append("Chrome:")
            for el in shown_chrome:
                lines.append(_fmt(el))
        elif modal_active and chrome:
            lines.append("Chrome: (suppressed during dialog)")
        return "\n".join(lines)


class WindowsAppIndex:
    """Dynamic OS app launcher backed strictly by Windows Start Menu (Get-StartApps), App Paths, PATH, and URIs."""

    def __init__(self, preload_async: bool = True) -> None:
        self._apps: dict[str, tuple[str, str]] = {}  # lowercase name -> (DisplayName, AppID)
        self._lock = threading.Lock()
        self._loaded = threading.Event()
        if sys.platform == "win32":
            if preload_async:
                threading.Thread(target=self.load_sync, daemon=True).start()
            else:
                self.load_sync()
        else:
            self._loaded.set()

    def load_sync(self) -> int:
        if sys.platform != "win32":
            self._loaded.set()
            return 0
        try:
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-Command", "Get-StartApps | ConvertTo-Json -Compress"],
                capture_output=True,
                text=True,
                timeout=8,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if proc.returncode == 0 and proc.stdout.strip():
                raw = json.loads(proc.stdout)
                items = raw if isinstance(raw, list) else [raw]
                parsed: dict[str, tuple[str, str]] = {}
                for it in items:
                    name = str(it.get("Name") or "").strip()
                    appid = str(it.get("AppID") or "").strip()
                    if name and appid:
                        parsed[name.lower()] = (name, appid)
                with self._lock:
                    self._apps = parsed
        except Exception:
            pass
        finally:
            self._loaded.set()
        with self._lock:
            return len(self._apps)

    def ensure_loaded(self, timeout_s: float = 0.6) -> None:
        self._loaded.wait(timeout=timeout_s)

    def installed_names(self, max_items: int = 36) -> list[str]:
        """Return compact list of real user desktop apps (prioritizes concise names over Admin/maintenance tools)."""
        self.ensure_loaded(timeout_s=0.3)
        noise = (
            "uninstall",
            "faq",
            "documentation",
            "readme",
            "release notes",
            "command prompt (x86)",
            "ise (x86)",
            "powershell (x86)",
            "developer",
            "check for updates",
            "component services",
            "computer management",
            "defragment",
            "disk cleanup",
            "event viewer",
            "iscsi",
            "memory diagnostic",
            "odbc",
            "performance monitor",
            "recovery drive",
            "registry editor",
            "resource monitor",
            "services",
            "system configuration",
            "system information",
            "task scheduler",
            "character map",
            "steps recorder",
            "narrator",
            "magnifier",
            "on-screen keyboard",
            "live captions",
            "voice access",
            "click to do",
            "feedback hub",
            "get help",
            "family",
            "dev home",
        )
        with self._lock:
            cands = [disp for low, (disp, _aid) in self._apps.items() if not any(n in low for n in noise)]
        uniq = sorted(set(cands), key=lambda n: (len(n.split()) > 2, n.lower()))
        return uniq[:max_items]

    def _find_exe(self, exe_name: str) -> str | None:
        hit = shutil.which(exe_name)
        if hit:
            return hit
        if sys.platform != "win32":
            return None
        import winreg

        for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            try:
                with winreg.OpenKey(hive, rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{exe_name}") as k:
                    val, _ = winreg.QueryValueEx(k, "")
                    if val and os.path.exists(str(val).strip('"')):
                        return str(val).strip('"')
            except OSError:
                continue
        return None

    def launch(self, target: str) -> tuple[bool, str, str]:
        """Launch any URL, URI scheme, installed Start Menu app, or executable. Returns (ok, display, err)."""
        raw = target.strip().strip('"').strip("'")
        if not raw:
            return False, "", "Empty launch target"

        low = raw.lower()
        # 1. URL or Windows URI scheme (e.g. https://..., ms-settings:, spotify:)
        if low.startswith(_URI_PREFIXES) or (":" in raw and not (len(raw) > 2 and raw[1] == ":") and " " not in raw):
            try:
                os.startfile(raw)  # type: ignore[attr-defined]
                return True, raw, ""
            except Exception as exc:
                return False, raw, str(exc)

        self.ensure_loaded(timeout_s=0.6)
        with self._lock:
            apps = dict(self._apps)

        # 2. Exact / prefix / fuzzy match against real installed Windows Start Menu apps
        chosen: tuple[str, str] | None = apps.get(low)
        if chosen is None and len(low) >= 3:
            prefix_hits = [k for k in apps if k.startswith(low + " ")]
            if prefix_hits:
                chosen = apps[sorted(prefix_hits, key=len)[0]]
        if chosen is None:
            close = difflib.get_close_matches(low, list(apps.keys()), n=1, cutoff=0.78)
            if close:
                chosen = apps[close[0]]

        if chosen is not None:
            disp, appid = chosen
            try:
                subprocess.Popen(["explorer.exe", rf"shell:AppsFolder\{appid}"], close_fds=True)
                return True, disp, ""
            except Exception as exc:
                return False, disp, str(exc)

        # 3. Direct executable lookup via PATH and Windows App Paths registry
        exe_cands = [raw] if low.endswith(".exe") else [raw, f"{raw}.exe"]
        for cand in exe_cands:
            resolved = self._find_exe(cand)
            if resolved:
                try:
                    subprocess.Popen([resolved], close_fds=True)
                    return True, raw, ""
                except Exception as exc:
                    return False, raw, str(exc)

        # 4. Final OS shell fallback
        try:
            os.startfile(raw)  # type: ignore[attr-defined]
            return True, raw, ""
        except Exception as exc:
            return False, raw, str(exc)


def _get_foreground_hwnd() -> int:
    if sys.platform != "win32":
        return 0
    try:
        import ctypes

        return int(ctypes.windll.user32.GetForegroundWindow())
    except Exception:
        return 0


_TEXT_CONTROL_TYPES = frozenset({
    "TextControl",
    "ListItemControl",
    "HeaderItemControl",
    "DataItemControl",
    "EditControl",
    "SliderControl",
    "ProgressBarControl",
})


def _get_foreground_control(auto: Any, skip: set[int]) -> Any | None:
    fg = auto.GetForegroundControl()
    fg_hwnd = 0
    if fg is not None:
        try:
            fg_hwnd = int(fg.NativeWindowHandle or 0)
        except Exception:
            fg_hwnd = 0
    if fg is None or fg.ProcessId in skip or _is_iconic_hwnd(fg_hwnd):
        fg = None
        try:
            for ch in auto.GetRootControl().GetChildren():
                try:
                    if ch.ProcessId in skip:
                        continue
                    ch_hwnd = int(ch.NativeWindowHandle or 0)
                    if _is_iconic_hwnd(ch_hwnd):
                        continue
                    r = ch.BoundingRectangle
                    if r.width() > 200 and r.height() > 150 and (ch.Name or "").strip():
                        fg = ch
                        break
                except Exception:
                    continue
        except Exception:
            pass
    return fg


def _extract_doc_text_fallback(auto: Any, fg_el: Any, max_chars: int) -> list[str]:
    """Use DocumentControl TextPattern (preferring GetVisibleRanges, falling back to DocumentRange)."""
    out: list[str] = []
    try:
        uia = auto.uiautomation._AutomationClient.instance().IUIAutomation
        prop = auto.PropertyId
        ct_enum = auto.ControlType
        doc_cond = uia.CreatePropertyCondition(prop.ControlTypeProperty, ct_enum.DocumentControl)
        off_cond = uia.CreatePropertyCondition(prop.IsOffscreenProperty, False)
        docs = fg_el.FindAll(_TREE_SCOPE_DESCENDANTS, uia.CreateAndCondition(doc_cond, off_cond))
        if docs is None:
            return out
        total = 0
        for i in range(int(docs.Length)):
            try:
                doc_el = docs.GetElement(i)
                ctrl = auto.Control.CreateControlFromElement(doc_el)
                if ctrl is None:
                    continue
                tp = ctrl.GetTextPattern()
                if tp is None:
                    continue
                raw_segments: list[str] = []
                # Prefer DocumentRange.GetText() first: on Chromium/Electron it returns in ~4 ms,
                # whereas TextPattern.GetVisibleRanges() can stall >5 seconds on multi-range DOMs.
                if tp.DocumentRange is not None:
                    try:
                        raw = tp.DocumentRange.GetText(max(1, max_chars - total))
                        if raw:
                            raw_segments.append(str(raw))
                    except Exception:
                        raw_segments = []
                if not raw_segments and tp.DocumentRange is None:
                    try:
                        vis_ranges = tp.GetVisibleRanges()
                        if vis_ranges:
                            for vr in vis_ranges:
                                seg = vr.GetText(max(1, max_chars - total))
                                if seg:
                                    raw_segments.append(str(seg))
                                    if sum(len(s) for s in raw_segments) >= max_chars:
                                        break
                    except Exception:
                        raw_segments = []
                for seg in raw_segments:
                    for line in seg.splitlines():
                        cleaned = " ".join(line.split())
                        if cleaned:
                            out.append(cleaned)
                            total += len(cleaned) + 1
                            if total >= max_chars:
                                return out
            except Exception:
                continue
    except Exception:
        pass
    return out


def _merge_read_text_and_doc(
    chunks: list[tuple[int, int, str]],
    doc_lines: list[str],
    max_chars: int,
) -> str:
    """Merge reading-order UI chunks with DocumentControl TextPattern lines.

    When substantial document prose exists (>= 80 chars), place document lines ahead of
    navigation links so article bodies are never starved by browser header chrome.
    """
    if max_chars <= 0:
        return ""
    sorted_chunks = sorted(chunks, key=lambda item: (item[0], item[1]))
    doc_total_chars = sum(len(s) for s in doc_lines)
    doc_first = bool(doc_lines and doc_total_chars >= 80)

    seen: set[str] = set()
    lines: list[str] = []
    total = 0

    def _append_line(txt: str) -> bool:
        nonlocal total
        key = txt.lower()
        if not txt or key in seen:
            return False
        seen.add(key)
        lines.append(txt)
        total += len(txt) + 1
        return total >= max_chars

    if doc_first:
        for txt in doc_lines:
            if _append_line(txt):
                break
        if total < max_chars:
            for _, _, txt in sorted_chunks:
                if _append_line(txt):
                    break
    else:
        for _, _, txt in sorted_chunks:
            if _append_line(txt):
                break
        if total < max_chars and doc_lines:
            for txt in doc_lines:
                if _append_line(txt):
                    break

    result = "\n".join(lines)
    if len(result) > max_chars:
        result = result[: max(0, max_chars - 1)].rstrip() + "…"
    return result


def _extract_visible_text_on_sta(
    auto: Any,
    skip: set[int],
    max_chars: int,
    budget_s: float,
    t0: float,
) -> tuple[str, str]:
    chunks: list[tuple[int, int, str]] = []
    doc_lines: list[str] = []
    win_title = ""

    fg = _get_foreground_control(auto, skip)
    if fg is None:
        return "", ""
    try:
        win_title = _norm_text(fg.Name, limit=120)
    except Exception:
        win_title = ""

    win_rect = (0, 0, 1920, 1080)
    try:
        fr = fg.BoundingRectangle
        if fr.width() > 0 and fr.height() > 0:
            win_rect = (int(fr.left), int(fr.top), int(fr.width()), int(fr.height()))
    except Exception:
        pass
    wl, wt, ww, wh = win_rect
    wr, wb = wl + ww, wt + wh
    row_bucket = max(18, min(40, int(wh * 0.02)))

    uia = auto.uiautomation._AutomationClient.instance().IUIAutomation
    prop = auto.PropertyId
    ct_enum = auto.ControlType
    type_ids = [getattr(ct_enum, t) for t in _TEXT_CONTROL_TYPES if hasattr(ct_enum, t)]
    type_cond = uia.CreateOrConditionFromArray([uia.CreatePropertyCondition(prop.ControlTypeProperty, tid) for tid in type_ids])
    off_cond = uia.CreatePropertyCondition(prop.IsOffscreenProperty, False)
    cond = uia.CreateAndCondition(type_cond, off_cond)

    cache_req = uia.CreateCacheRequest()
    for pid in (
        prop.ControlTypeProperty,
        prop.NameProperty,
        prop.BoundingRectangleProperty,
        prop.ValueValueProperty,
        prop.RangeValueValueProperty,
        prop.RangeValueMinimumProperty,
        prop.RangeValueMaximumProperty,
    ):
        try:
            cache_req.AddProperty(pid)
        except Exception:
            continue

    arr = fg.Element.FindAllBuildCache(_TREE_SCOPE_DESCENDANTS, cond, cache_req)
    type_names = auto.ControlTypeNames
    count = int(arr.Length) if arr is not None else 0

    for i in range(count):
        if (time.perf_counter() - t0) >= budget_s:
            break
        try:
            el = arr.GetElement(i)
            r = el.CachedBoundingRectangle
            rl, rt, rr, rb = int(r.left), int(r.top), int(r.right), int(r.bottom)
            if rr <= wl or rl >= wr or rb <= wt or rt >= wb:
                continue
            ct_id = int(el.CachedControlType)
            ct_name = type_names.get(ct_id, "")
            ct_short = ct_name.replace("Control", "")
            if rr - rl < 4 or rb - rt < 4:
                continue
            nm = _norm_text(el.CachedName, limit=800)
            val = ""
            if ct_short in _VALUE_TYPES:
                try:
                    val = _norm_text(el.GetCachedPropertyValue(prop.ValueValueProperty), limit=120)
                    if val and ("?" in val) and len(val) > 56:
                        base_part, _, q_part = val.partition("?")
                        if len(base_part) <= 64 and ("q=" in q_part or "search=" in q_part):
                            q_keep = next((kv for kv in q_part.split("&") if kv.startswith(("q=", "search="))), "")
                            val = f"{base_part}?{q_keep[:40]}" if q_keep else base_part
                        else:
                            val = base_part[:64]
                except Exception:
                    val = ""
                if not val and ct_short in _SLIDER_TYPES:
                    try:
                        val = _format_range_value(
                            el.GetCachedPropertyValue(prop.RangeValueValueProperty),
                            el.GetCachedPropertyValue(prop.RangeValueMinimumProperty),
                            el.GetCachedPropertyValue(prop.RangeValueMaximumProperty),
                        )
                    except Exception:
                        val = ""
            if nm and val and val.lower() not in nm.lower():
                text = f"{nm}: {val}"
            else:
                text = nm or val
            if not text:
                continue
            cx = max(wl, min(wr, (max(rl, wl) + min(rr, wr)) // 2))
            cy = max(wt, min(wb, (max(rt, wt) + min(rb, wb)) // 2))
            chunks.append((cy // row_bucket, cx, text))
        except Exception:
            continue

    # Always query DocumentControl TextPattern when present (even if browser header links filled chunks)
    # so article prose and editor contents are never skipped behind nav chrome.
    doc_lines = _extract_doc_text_fallback(auto, fg.Element, max_chars)
    return win_title, _merge_read_text_and_doc(chunks, doc_lines, max_chars)


def extract_visible_text_with_title(
    skip_pids: set[int] | None = None,
    max_chars: int = 2400,
    time_budget_ms: float = 260.0,
) -> tuple[str, str]:
    """Extract (window_title, visible_text) from the actual foreground window on the persistent UIA STA thread."""
    t0 = time.perf_counter()
    if sys.platform != "win32" or max_chars <= 0:
        return "", ""
    skip = skip_pids or set()
    budget_s = max(0.02, float(time_budget_ms) / 1000.0)
    try:
        return _get_uia_perception_worker().call(
            _extract_visible_text_on_sta,
            skip,
            max_chars,
            budget_s,
            t0,
            timeout_s=max(0.6, budget_s + 0.45),
        )
    except Exception:
        return "", ""


def extract_visible_text(
    skip_pids: set[int] | None = None,
    max_chars: int = 2400,
    time_budget_ms: float = 260.0,
) -> str:
    """Extract visible foreground window text in reading order via cached UIA query."""
    _title, text = extract_visible_text_with_title(
        skip_pids=skip_pids,
        max_chars=max_chars,
        time_budget_ms=time_budget_ms,
    )
    return text


def list_open_windows(
    skip_pids: set[int] | None = None,
    max_items: int = 20,
) -> list[tuple[int, str]]:
    """List visible top-level application windows as [(hwnd, title), ...] in Z-order."""
    if sys.platform != "win32" or max_items <= 0:
        return []
    skip = skip_pids or set()
    results: list[tuple[int, str]] = []
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        dwmapi = getattr(ctypes.windll, "dwmapi", None)
        dwm_cloaked = 14
        gwl_exstyle = -20
        ws_ex_toolwindow = 0x00000080

        enum_proc_t = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def _cb(hwnd: int, _lparam: int) -> bool:
            if len(results) >= max_items:
                return False
            try:
                if not user32.IsWindowVisible(hwnd):
                    return True
                if user32.GetWindow(hwnd, 4):  # GW_OWNER
                    return True
                exstyle = int(user32.GetWindowLongW(hwnd, gwl_exstyle))
                if exstyle & ws_ex_toolwindow:
                    return True
                if dwmapi is not None:
                    cloaked = wintypes.DWORD(0)
                    hr = dwmapi.DwmGetWindowAttribute(hwnd, dwm_cloaked, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
                    if hr == 0 and cloaked.value != 0:
                        return True
                pid = wintypes.DWORD(0)
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                if pid.value in skip:
                    return True
                tlen = int(user32.GetWindowTextLengthW(hwnd))
                if tlen <= 0:
                    return True
                buf = ctypes.create_unicode_buffer(tlen + 1)
                user32.GetWindowTextW(hwnd, buf, tlen + 1)
                title = _norm_text(buf.value, limit=120)
                if not title or title == "Program Manager":
                    return True
                rect = wintypes.RECT()
                if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                    return True
                if not user32.IsIconic(hwnd) and ((rect.right - rect.left) < 120 or (rect.bottom - rect.top) < 80):
                    return True
                results.append((int(hwnd), title))
            except Exception:
                return True
            return True

        user32.EnumWindows(enum_proc_t(_cb), 0)
    except Exception:
        pass
    return results


def _process_exe_name(pid: int) -> str:
    """Return executable basename (e.g. 'brave.exe') for a Win32 PID, or ''."""
    if sys.platform != "win32" or pid <= 0:
        return ""
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.windll.kernel32
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not h:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(260)
            size = wintypes.DWORD(260)
            if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                return os.path.basename(buf.value)
        finally:
            kernel32.CloseHandle(h)
    except Exception:
        pass
    return ""


def list_open_windows_with_exe(
    skip_pids: set[int] | None = None,
    max_items: int = 20,
) -> list[tuple[int, str, str]]:
    """List visible top-level windows as [(hwnd, title, exe_name), ...] in Z-order."""
    wins = list_open_windows(skip_pids=skip_pids, max_items=max_items)
    if sys.platform != "win32" or not wins:
        return [(h, t, "") for h, t in wins]
    out: list[tuple[int, str, str]] = []
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        for hwnd, title in wins:
            pid = wintypes.DWORD(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            out.append((hwnd, title, _process_exe_name(int(pid.value))))
    except Exception:
        return [(h, t, "") for h, t in wins]
    return out


def window_state_op(
    op: str,
    title_substr: str = "",
    skip_pids: set[int] | None = None,
) -> tuple[bool, str, str]:
    """Deterministically minimize, maximize, or restore a window via Win32 ShowWindow."""
    action = (op or "").strip().lower()
    sw_map = {"minimize": 6, "maximize": 3, "restore": 9}
    if action not in sw_map:
        return False, "", f"Unsupported window operation: {op!r}"
    if sys.platform != "win32":
        return False, "", "Window state operations are only supported on Windows"

    query = str(title_substr or "").strip().lower()
    hwnd = 0
    matched_title = ""
    try:
        import ctypes

        user32 = ctypes.windll.user32
        if query:
            wins_exe = list_open_windows_with_exe(skip_pids=skip_pids, max_items=60)
            chosen: tuple[int, str] | None = None
            for h, title, exe in wins_exe:
                exe_stem = exe.lower().removesuffix(".exe")
                if title.lower() == query or (exe and (exe.lower() == query or exe_stem == query)):
                    chosen = (h, title)
                    break
            if chosen is None:
                for h, title, exe in wins_exe:
                    if query in title.lower() or (exe and query in exe.lower()):
                        chosen = (h, title)
                        break
            if chosen is None:
                titles = [t.lower() for _, t, _ in wins_exe]
                close = difflib.get_close_matches(query, titles, n=1, cutoff=0.6)
                if close:
                    for h, title, _exe in wins_exe:
                        if title.lower() == close[0]:
                            chosen = (h, title)
                            break
            if chosen is None:
                return False, "", f"No open window matching {title_substr!r}"
            hwnd, matched_title = chosen
        else:
            from ctypes import wintypes

            skip = skip_pids or set()
            fg_h = int(user32.GetForegroundWindow() or 0)
            if fg_h:
                pid = wintypes.DWORD(0)
                user32.GetWindowThreadProcessId(fg_h, ctypes.byref(pid))
                if pid.value in skip:
                    fg_h = 0
            if fg_h:
                hwnd = fg_h
            else:
                wins_top = list_open_windows(skip_pids=skip, max_items=1)
                if not wins_top:
                    return False, "", "No active foreground window"
                hwnd, matched_title = wins_top[0]
            if not matched_title:
                tlen = int(user32.GetWindowTextLengthW(hwnd))
                if tlen > 0:
                    buf = ctypes.create_unicode_buffer(tlen + 1)
                    user32.GetWindowTextW(hwnd, buf, tlen + 1)
                    matched_title = _norm_text(buf.value, limit=120)

        user32.ShowWindow(hwnd, sw_map[action])
        if action == "restore" and query:
            try:
                user32.SetForegroundWindow(hwnd)
            except Exception:
                pass
        elif action == "minimize":
            # Explicitly hand foreground activation to the next visible non-minimized window
            # so subsequent scans don't keep reporting the minimized HWND as active.
            skip = skip_pids or set()
            for cand_h, _cand_t in list_open_windows(skip_pids=skip, max_items=6):
                if cand_h != hwnd and not _is_iconic_hwnd(cand_h):
                    try:
                        user32.SetForegroundWindow(cand_h)
                    except Exception:
                        pass
                    break
        return True, matched_title or title_substr or "window", ""
    except Exception as exc:
        return False, matched_title, str(exc)


def focus_window_by_title(
    title_substr: str,
    skip_pids: set[int] | None = None,
) -> tuple[bool, str, str]:
    """Restore (if minimized) and focus a visible top-level window matching title_substr or exe name."""
    query = str(title_substr or "").strip().lower()
    if not query:
        return False, "", "Empty window title query"
    if sys.platform != "win32":
        return False, "", "Window focus is only supported on Windows"

    wins_exe = list_open_windows_with_exe(skip_pids=skip_pids, max_items=60)
    chosen: tuple[int, str] | None = None
    for hwnd, title, exe in wins_exe:
        exe_stem = exe.lower().removesuffix(".exe")
        if title.lower() == query or (exe and (exe.lower() == query or exe_stem == query)):
            chosen = (hwnd, title)
            break
    if chosen is None:
        for hwnd, title, exe in wins_exe:
            if query in title.lower() or (exe and query in exe.lower()):
                chosen = (hwnd, title)
                break
    if chosen is None:
        titles = [t.lower() for _, t, _ in wins_exe]
        close = difflib.get_close_matches(query, titles, n=1, cutoff=0.6)
        if close:
            for hwnd, title, _exe in wins_exe:
                if title.lower() == close[0]:
                    chosen = (hwnd, title)
                    break
    if chosen is None:
        return False, "", f"No open window matching {title_substr!r}"

    hwnd, matched_title = chosen
    try:
        import ctypes

        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        sw_restore = 9
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, sw_restore)

        fg_hwnd = user32.GetForegroundWindow()
        cur_tid = kernel32.GetCurrentThreadId()
        fg_tid = user32.GetWindowThreadProcessId(fg_hwnd, None) if fg_hwnd else 0
        tgt_tid = user32.GetWindowThreadProcessId(hwnd, None)

        attached_fg = False
        attached_tgt = False
        try:
            if fg_tid and fg_tid != cur_tid:
                attached_fg = bool(user32.AttachThreadInput(cur_tid, fg_tid, True))
            if tgt_tid and tgt_tid != cur_tid and tgt_tid != fg_tid:
                attached_tgt = bool(user32.AttachThreadInput(cur_tid, tgt_tid, True))
            user32.BringWindowToTop(hwnd)
            ok = bool(user32.SetForegroundWindow(hwnd))
            if not ok:
                # Brief Alt tap unlocks Windows foreground lock in background processes.
                vk_menu = 0x12
                keyeventf_keyup = 0x0002
                user32.keybd_event(vk_menu, 0, 0, 0)
                user32.keybd_event(vk_menu, 0, keyeventf_keyup, 0)
                ok = bool(user32.SetForegroundWindow(hwnd))
        finally:
            if attached_tgt:
                user32.AttachThreadInput(cur_tid, tgt_tid, False)
            if attached_fg:
                user32.AttachThreadInput(cur_tid, fg_tid, False)

        now_fg = int(user32.GetForegroundWindow() or 0)
        if ok or now_fg == hwnd:
            return True, matched_title, ""
        return False, matched_title, f"SetForegroundWindow failed for {matched_title!r}"
    except Exception as exc:
        return False, matched_title, str(exc)


def _trim_content_for_prompt(content: list[UIElement], limit: int) -> list[UIElement]:
    if limit <= 0 or not content:
        return []
    if len(content) <= limit:
        return content
    head = content[:limit]
    missing_inputs = [el for el in content[limit:] if el.control_type in _INPUT_TYPES][:2]
    missing_sliders = sorted(
        (el for el in content[limit:] if el.control_type in _SLIDER_TYPES),
        key=lambda el: -_TYPE_PRIORITY.get(el.control_type, 0),
    )[:2]
    missing = missing_inputs + missing_sliders
    if not missing:
        return head
    # Keep up to 2 text inputs/comboboxes and 2 sliders/progress bars even near the bottom of the viewport.
    reserved_inputs = [el for el in head if el.control_type in _INPUT_TYPES]
    reserved_sliders = [el for el in head if el.control_type in _SLIDER_TYPES]
    reserved_ids = {el.idx for el in reserved_inputs} | {el.idx for el in reserved_sliders}
    trimmed_head = [el for el in head if el.idx not in reserved_ids]
    kept_special = reserved_inputs + reserved_sliders + missing
    slots_for_non_special = max(0, limit - len(kept_special))
    kept = kept_special + trimmed_head[:slots_for_non_special]
    kept_map = {el.idx: el for el in kept}
    return [el for el in content if el.idx in kept_map][:limit]


def _format_range_value(val: Any, vmin: Any, vmax: Any) -> str:
    try:
        v = float(val)
        lo = float(vmin)
        hi = float(vmax)
    except (TypeError, ValueError):
        return ""
    if not (math.isfinite(v) and math.isfinite(lo) and math.isfinite(hi)):
        return ""
    if hi <= lo:
        return ""
    if lo != 0:
        return f"{v:g} ({lo:g}..{hi:g})"[:48]
    return f"{v:g}/{hi:g}"[:48]


def _norm_text(raw: Any, limit: int = 72) -> str:
    if not raw:
        return ""
    return " ".join(str(raw).split())[:limit]


def _clip_rect(
    rl: int,
    rt: int,
    rr: int,
    rb: int,
    win_rect: tuple[int, int, int, int],
    ct_short: str,
) -> tuple[tuple[int, int, int, int], int, int, int, int] | None:
    wl, wt, ww, wh = win_rect
    wr, wb = wl + ww, wt + wh
    w, h = rr - rl, rb - rt
    min_dim = 4 if ct_short in _SLIDER_TYPES else 8
    if w < min_dim or h < min_dim:
        return None
    il = max(rl, wl)
    it = max(rt, wt)
    ir = min(rr, wr)
    ib = min(rb, wb)
    iw = ir - il
    ih = ib - it
    if iw < min_dim or ih < min_dim:
        return None
    if (iw * ih) < 0.2 * (w * h) and not (iw >= 24 and ih >= 24):
        return None
    if ct_short not in _VALUE_TYPES and (w * h) > 0.80 * max(1, ww * wh):
        return None
    return (int(il), int(it), int(ir), int(ib)), int((il + ir) // 2), int((it + ib) // 2), int(w), int(h)


def _is_caption_chrome(
    ct_short: str,
    name_low: str,
    cx: int,
    cy: int,
    win_rect: tuple[int, int, int, int],
) -> bool:
    if ct_short not in ("Button", "MenuItem") or name_low not in _CAPTION_NAMES:
        return False
    wl, wt, ww, wh = win_rect
    top_band = min(100, max(52, int(wh * 0.08)))
    if cy - wt > top_band:
        return False
    return cx >= wl + int(ww * 0.72) or cx <= wl + int(ww * 0.12)


def _is_inside_any_rect(cx: int, cy: int, rects: list[tuple[int, int, int, int]]) -> bool:
    return any(l <= cx <= r and t <= cy <= b for (l, t, r, b) in rects)


def _is_valid_doc_rect(
    rl: int,
    rt: int,
    rr: int,
    rb: int,
    win_rect: tuple[int, int, int, int],
) -> tuple[int, int, int, int] | None:
    wl, wt, ww, wh = win_rect
    il = max(rl, wl)
    it = max(rt, wt)
    ir = min(rr, wl + ww)
    ib = min(rb, wt + wh)
    iw = ir - il
    ih = ib - it
    min_w = max(160, int(ww * 0.15))
    min_h = max(120, int(wh * 0.15))
    if iw >= min_w and ih >= min_h:
        return (int(il), int(it), int(ir), int(ib))
    return None


def _select_content(
    content: list[_CandidateElement],
    budget: int,
    win_rect: tuple[int, int, int, int],
    doc_rects: list[tuple[int, int, int, int]],
    row_bucket: int,
) -> list[_CandidateElement]:
    if budget <= 0 or not content:
        return []
    reading_key = lambda c: (c.cy // row_bucket, c.cx)
    if len(content) <= budget:
        return sorted(content, key=reading_key)

    if doc_rects:
        pl = min(r[0] for r in doc_rects)
        pt = min(r[1] for r in doc_rects)
        pr = max(r[2] for r in doc_rects)
        pb = max(r[3] for r in doc_rects)
    else:
        wl, wt, ww, wh = win_rect
        pl, pt, pr, pb = wl, wt, wl + ww, wt + wh
    pw = max(1, pr - pl)
    left_rail_x = pl + int(pw * 0.16)
    top_bar_y = pt + int(max(1, pb - pt) * 0.11)
    wide_w = int(pw * 0.12)

    selected: list[_CandidateElement] = []
    chosen_ids: set[int] = set()

    # Reserve up to 2 text input / combobox controls and 2 slider / progress bar controls.
    inputs = sorted((c for c in content if c.control_type in _INPUT_TYPES), key=reading_key)
    for c in inputs[: min(2, budget)]:
        selected.append(c)
        chosen_ids.add(id(c))

    sliders = sorted(
        (c for c in content if c.control_type in _SLIDER_TYPES and id(c) not in chosen_ids),
        key=lambda c: (-_TYPE_PRIORITY.get(c.control_type, 0), c.cy // row_bucket, c.cx),
    )
    for c in sliders[: min(2, max(0, budget - len(selected)))]:
        selected.append(c)
        chosen_ids.add(id(c))

    primary: list[_CandidateElement] = []
    top_bar: list[_CandidateElement] = []
    secondary: list[_CandidateElement] = []
    for c in content:
        if id(c) in chosen_ids:
            continue
        if c.cy < top_bar_y:
            top_bar.append(c)
        elif c.cx >= left_rail_x or c.width >= wide_w:
            primary.append(c)
        else:
            secondary.append(c)

    primary.sort(key=reading_key)
    top_bar.sort(key=reading_key)
    secondary.sort(key=reading_key)

    # Gently defer excess repeated tiny icon buttons so distinct content controls stay visible.
    def _split_diverse(pool: list[_CandidateElement]) -> tuple[list[_CandidateElement], list[_CandidateElement]]:
        first: list[_CandidateElement] = []
        deferred: list[_CandidateElement] = []
        counts: dict[str, int] = {}
        for c in pool:
            if c.width < 100 and c.height < 64:
                key = c.name.lower()
                n = counts.get(key, 0)
                if n >= 2:
                    deferred.append(c)
                    continue
                counts[key] = n + 1
            first.append(c)
        return first, deferred

    p1, p2 = _split_diverse(primary)
    s1, s2 = _split_diverse(secondary)
    # Cap header controls ahead of main content grid so cards/results remain visible in rows 1-2.
    tb_keep = top_bar[:6]
    tb_rest = top_bar[6:]
    for pool in (tb_keep, p1, s1, tb_rest, p2, s2):
        for c in pool:
            if len(selected) >= budget:
                break
            selected.append(c)
        if len(selected) >= budget:
            break

    selected.sort(key=reading_key)
    return selected


def _select_chrome(
    chrome: list[_CandidateElement],
    budget: int,
    row_bucket: int,
) -> list[_CandidateElement]:
    if budget <= 0 or not chrome:
        return []
    reading_key = lambda c: (c.cy // row_bucket, c.cx)
    if len(chrome) <= budget:
        other = sorted((c for c in chrome if not c.is_caption), key=reading_key)
        caption = sorted((c for c in chrome if c.is_caption), key=lambda c: c.cx)
        return other + caption

    caption = sorted((c for c in chrome if c.is_caption), key=lambda c: c.cx)
    other = [c for c in chrome if not c.is_caption]
    other.sort(key=lambda c: (-_TYPE_PRIORITY.get(c.control_type, 0), c.cy // row_bucket, c.cx))

    cap_keep = caption[-min(len(caption), 3) :] if caption else []
    other_budget = max(0, budget - len(cap_keep))
    other_keep = sorted(other[:other_budget], key=reading_key)
    return (other_keep + cap_keep)[:budget]


def _finalize_elements(
    raw_items: list[tuple[Any, ...]],
    win_rect: tuple[int, int, int, int],
    doc_rects: list[tuple[int, int, int, int]],
    max_elements: int,
) -> tuple[list[UIElement], int, int]:
    deduped: dict[tuple[str, int, int], _CandidateElement] = {}
    name_locs: dict[str, list[tuple[tuple[str, int, int], _CandidateElement]]] = {}
    for row in raw_items:
        ct_short, name, value, rect, cx, cy, w, h = row[:8]
        rt_id = row[8] if len(row) >= 9 else ()
        is_sel = bool(row[9]) if len(row) >= 10 else False
        name_low = name.lower()
        is_cap = _is_caption_chrome(ct_short, name_low, cx, cy, win_rect)
        is_chr = True if is_cap else (not _is_inside_any_rect(cx, cy, doc_rects) if doc_rects else False)
        cand = _CandidateElement(
            control_type=ct_short,
            name=name,
            value=value,
            rect=rect,
            cx=cx,
            cy=cy,
            width=w,
            height=h,
            is_chrome=is_chr,
            is_caption=is_cap,
            runtime_id=tuple(rt_id) if rt_id else (),
            is_selected=is_sel,
        )
        # Collapse duplicate card/thumbnail links sharing the exact same long title inside one card area.
        if len(name_low) >= 10 and ct_short in ("Hyperlink", "Button", "ListItem") and not is_chr:
            merged = False
            for old_key, old_cand in name_locs.get(name_low, ()):
                if abs(cx - old_cand.cx) <= 220 and abs(cy - old_cand.cy) <= 180:
                    if _TYPE_PRIORITY.get(ct_short, 0) > _TYPE_PRIORITY.get(old_cand.control_type, 0):
                        deduped[old_key] = cand
                    merged = True
                    break
            if merged:
                continue
        key = (name_low[:32], cx // 10, cy // 10)
        prev = deduped.get(key)
        if prev is None or _TYPE_PRIORITY.get(ct_short, 0) > _TYPE_PRIORITY.get(prev.control_type, 0):
            deduped[key] = cand
            if len(name_low) >= 10 and not is_chr:
                name_locs.setdefault(name_low, []).append((key, cand))

    all_cands = list(deduped.values())
    content = [c for c in all_cands if not c.is_chrome]
    chrome = [c for c in all_cands if c.is_chrome]
    row_bucket = max(24, min(48, int(win_rect[3] * 0.025)))

    if max_elements <= 0:
        return [], 0, 0
    if not content:
        chosen_content: list[_CandidateElement] = []
        chosen_chrome = _select_chrome(chrome, max_elements, row_bucket)
    else:
        reserved_chrome = min(len(chrome), 6) if chrome else 0
        content_budget = max(1, max_elements - reserved_chrome)
        chosen_content = _select_content(content, content_budget, win_rect, doc_rects, row_bucket)
        chrome_budget = max(0, max_elements - len(chosen_content))
        chosen_chrome = _select_chrome(chrome, chrome_budget, row_bucket)

    ordered = chosen_content + chosen_chrome
    items = [
        UIElement(
            idx=i,
            control_type=c.control_type,
            name=c.name,
            value=c.value,
            rect=c.rect,
            cx=c.cx,
            cy=c.cy,
            is_chrome=c.is_chrome,
            runtime_id=c.runtime_id,
            is_selected=c.is_selected,
        )
        for i, c in enumerate(ordered, start=1)
    ]
    return items, len(chosen_content), len(chosen_chrome)


def _scan_uia_com(
    auto: Any,
    fg_el: Any,
    win_rect: tuple[int, int, int, int],
) -> tuple[list[tuple[Any, ...]], list[tuple[int, int, int, int]]]:
    """Single-pass UIAutomation COM subtree query with cached properties (reaches deep DocumentControl trees fast)."""
    uia = auto.uiautomation._AutomationClient.instance().IUIAutomation
    prop = auto.PropertyId
    ct_enum = auto.ControlType

    target_type_ids = [ct_enum.DocumentControl] + [getattr(ct_enum, t) for t in _UIA_CONTROL_TYPES if hasattr(ct_enum, t)]
    type_cond = uia.CreateOrConditionFromArray([uia.CreatePropertyCondition(prop.ControlTypeProperty, tid) for tid in target_type_ids])
    off_cond = uia.CreatePropertyCondition(prop.IsOffscreenProperty, False)
    en_cond = uia.CreatePropertyCondition(prop.IsEnabledProperty, True)
    cond = uia.CreateAndConditionFromArray([type_cond, off_cond, en_cond])

    cache_req = uia.CreateCacheRequest()
    for pid in (
        prop.ControlTypeProperty,
        prop.NameProperty,
        prop.BoundingRectangleProperty,
        prop.ValueValueProperty,
        prop.RangeValueValueProperty,
        prop.RangeValueMinimumProperty,
        prop.RangeValueMaximumProperty,
        prop.RuntimeIdProperty,
        prop.SelectionItemIsSelectedProperty,
    ):
        try:
            cache_req.AddProperty(pid)
        except Exception:
            continue

    arr = fg_el.FindAllBuildCache(_TREE_SCOPE_DESCENDANTS, cond, cache_req)
    doc_type_id = ct_enum.DocumentControl
    type_names = auto.ControlTypeNames

    doc_rects: list[tuple[int, int, int, int]] = []
    raw_items: list[tuple[Any, ...]] = []
    count = int(arr.Length) if arr is not None else 0

    for i in range(count):
        try:
            el = arr.GetElement(i)
            ct_id = int(el.CachedControlType)
            r = el.CachedBoundingRectangle
            rl, rt, rr, rb = int(r.left), int(r.top), int(r.right), int(r.bottom)
            if ct_id == doc_type_id:
                drect = _is_valid_doc_rect(rl, rt, rr, rb, win_rect)
                if drect is not None:
                    doc_rects.append(drect)
                continue

            ct_name = type_names.get(ct_id, "")
            if ct_name not in _UIA_CONTROL_TYPES:
                continue
            nm = _norm_text(el.CachedName, limit=72)
            if not nm:
                continue
            ct_short = ct_name.replace("Control", "")
            clipped = _clip_rect(rl, rt, rr, rb, win_rect, ct_short)
            if clipped is None:
                continue
            crect, cx, cy, w, h = clipped
            val = ""
            if ct_short in _VALUE_TYPES:
                val_limit = 48 if ct_short in _SLIDER_TYPES else 30
                try:
                    val = _norm_text(el.GetCachedPropertyValue(prop.ValueValueProperty), limit=val_limit)
                except Exception:
                    val = ""
                if not val and ct_short in _SLIDER_TYPES:
                    try:
                        val = _format_range_value(
                            el.GetCachedPropertyValue(prop.RangeValueValueProperty),
                            el.GetCachedPropertyValue(prop.RangeValueMinimumProperty),
                            el.GetCachedPropertyValue(prop.RangeValueMaximumProperty),
                        )
                    except Exception:
                        val = ""
            rt_id: tuple[int, ...] = ()
            try:
                rt_id = _parse_runtime_id(el.GetCachedPropertyValue(prop.RuntimeIdProperty))
            except Exception:
                rt_id = ()
            is_sel = False
            if ct_short in ("TabItem", "RadioButton", "ListItem", "TreeItem"):
                try:
                    is_sel = bool(el.GetCachedPropertyValue(prop.SelectionItemIsSelectedProperty))
                except Exception:
                    is_sel = False
            raw_items.append((ct_short, nm, val, crect, cx, cy, w, h, rt_id, is_sel))
        except Exception:
            continue

    return raw_items, doc_rects


def _scan_uia_bfs(
    fg: Any,
    win_rect: tuple[int, int, int, int],
    t0: float,
    budget_s: float,
    max_depth: int = 14,
) -> tuple[list[tuple[str, str, str, tuple[int, int, int, int], int, int, int, int]], list[tuple[int, int, int, int]]]:
    """Fallback budgeted BFS when COM FindAllBuildCache fails."""
    queue: list[tuple[Any, int]] = [(fg, 0)]
    doc_rects: list[tuple[int, int, int, int]] = []
    raw_items: list[tuple[str, str, str, tuple[int, int, int, int], int, int, int, int]] = []

    while queue and (time.perf_counter() - t0) < budget_s:
        ctrl, depth = queue.pop(0)
        if depth > max_depth:
            continue
        try:
            if ctrl.IsOffscreen:
                continue
        except Exception:
            pass
        try:
            ct = ctrl.ControlTypeName
            if ct == "DocumentControl":
                r = ctrl.BoundingRectangle
                drect = _is_valid_doc_rect(int(r.left), int(r.top), int(r.right), int(r.bottom), win_rect)
                if drect is not None:
                    doc_rects.append(drect)
            elif ct in _UIA_CONTROL_TYPES:
                nm = _norm_text(ctrl.Name, limit=72)
                if nm:
                    r = ctrl.BoundingRectangle
                    ct_short = ct.replace("Control", "")
                    clipped = _clip_rect(int(r.left), int(r.top), int(r.right), int(r.bottom), win_rect, ct_short)
                    if clipped is not None:
                        crect, cx, cy, w, h = clipped
                        val = ""
                        if ct_short in _VALUE_TYPES:
                            val_limit = 48 if ct_short in _SLIDER_TYPES else 30
                            try:
                                vp = ctrl.GetValuePattern()
                                if vp is not None:
                                    val = _norm_text(vp.Value, limit=val_limit)
                            except Exception:
                                val = ""
                            if not val and ct_short in _SLIDER_TYPES:
                                try:
                                    rp = ctrl.GetRangeValuePattern()
                                    if rp is not None:
                                        val = _format_range_value(rp.Value, rp.Minimum, rp.Maximum)
                                except Exception:
                                    val = ""
                        raw_items.append((ct_short, nm, val, crect, cx, cy, w, h))
        except Exception:
            continue

        if depth < max_depth and (time.perf_counter() - t0) < budget_s:
            try:
                for ch in ctrl.GetChildren()[:50]:
                    queue.append((ch, depth + 1))
            except Exception:
                pass

    return raw_items, doc_rects


def _scan_foreground_on_sta(
    auto: Any,
    skip: set[int],
    max_elements: int,
    budget_s: float,
    t0: float,
    seq: int,
) -> OSStateSnapshot:
    fg = _get_foreground_control(auto, skip)
    if fg is None:
        return OSStateSnapshot(
            seq=seq,
            ts_mono_ns=time.perf_counter_ns(),
            scan_ms=round((time.perf_counter() - t0) * 1000.0, 2),
        )

    win_title = _norm_text(fg.Name, limit=80)
    try:
        hwnd = int(fg.NativeWindowHandle or 0)
    except Exception:
        hwnd = 0
    win_rect = (0, 0, 1920, 1080)
    try:
        fr = fg.BoundingRectangle
        if fr.width() > 0 and fr.height() > 0:
            win_rect = (int(fr.left), int(fr.top), int(fr.width()), int(fr.height()))
    except Exception:
        pass

    try:
        raw_items, doc_rects = _scan_uia_com(auto, fg.Element, win_rect)
    except Exception:
        raw_items, doc_rects = _scan_uia_bfs(fg, win_rect, t0, budget_s)

    has_document = bool(doc_rects)
    items, content_count, chrome_count = _finalize_elements(raw_items, win_rect, doc_rects, max_elements)
    return OSStateSnapshot(
        seq=seq,
        ts_mono_ns=time.perf_counter_ns(),
        win_title=win_title,
        hwnd=hwnd,
        win_rect=win_rect,
        elements=items,
        scan_ms=round((time.perf_counter() - t0) * 1000.0, 2),
        has_document=has_document,
        content_count=content_count,
        chrome_count=chrome_count,
    )


def scan_foreground_uia(
    skip_pids: set[int] | None = None,
    max_elements: int = 45,
    time_budget_ms: float = 220.0,
    seq: int = 0,
) -> OSStateSnapshot:
    """Fast UIAutomation scan on the persistent COM STA worker thread."""
    t0 = time.perf_counter()
    if sys.platform != "win32":
        return OSStateSnapshot(seq=seq, ts_mono_ns=time.perf_counter_ns())

    skip = skip_pids or set()
    budget_s = time_budget_ms / 1000.0
    try:
        return _get_uia_perception_worker().call(
            _scan_foreground_on_sta,
            skip,
            max_elements,
            budget_s,
            t0,
            seq,
            timeout_s=max(0.6, budget_s + 0.45),
        )
    except Exception:
        return OSStateSnapshot(
            seq=seq,
            ts_mono_ns=time.perf_counter_ns(),
            scan_ms=round((time.perf_counter() - t0) * 1000.0, 2),
        )


def _find_el_by_runtime_id(auto: Any, hwnd: int, runtime_id: tuple[int, ...]) -> Any | None:
    if not hwnd or not runtime_id:
        return None
    uia = auto.uiautomation._AutomationClient.instance().IUIAutomation
    prop = auto.PropertyId
    root = uia.ElementFromHandle(int(hwnd))
    if root is None:
        return None
    try:
        # comtypes UIA requires VT_ARRAY|VT_I4; array.array('i', ...) marshals cleanly without raw pointers.
        rt_arr = array.array("i", (int(x) for x in runtime_id))
    except (OverflowError, TypeError, ValueError):
        return None
    cond = uia.CreatePropertyCondition(prop.RuntimeIdProperty, rt_arr)
    el = root.FindFirst(_TREE_SCOPE_DESCENDANTS, cond)
    if el is None:
        return None
    return auto.Control.CreateControlFromElement(el)


def _uia_click_pattern_on_sta(
    auto: Any,
    runtime_id: tuple[int, ...],
    hwnd: int,
) -> tuple[bool, str, str]:
    ctrl = _find_el_by_runtime_id(auto, hwnd, runtime_id)
    if ctrl is None:
        return False, "", "runtime_id_not_found"
    try:
        if not ctrl.IsEnabled or ctrl.IsOffscreen:
            return False, "", "element_disabled_or_offscreen"
    except Exception:
        pass
    name = ""
    try:
        name = str(ctrl.Name or "").strip()
    except Exception:
        name = ""

    # Win32 convention: labels ending with '...' conventionally open blocking modal dialogs
    # that would freeze a synchronous COM Invoke() call. Let SendInput click those safely.
    if not name.endswith(("...", "…")):
        try:
            inv = ctrl.GetInvokePattern()
            if inv is not None:
                inv.Invoke()
                return True, "uia_invoke", ""
        except Exception:
            pass
    try:
        sel = ctrl.GetSelectionItemPattern()
        if sel is not None:
            sel.Select()
            return True, "uia_select", ""
    except Exception:
        pass
    try:
        tog = ctrl.GetTogglePattern()
        if tog is not None:
            tog.Toggle()
            return True, "uia_toggle", ""
    except Exception:
        pass
    return False, "", "no_supported_click_pattern"


def try_uia_click_pattern(
    runtime_id: tuple[int, ...],
    hwnd: int,
    timeout_s: float = 0.15,
) -> tuple[bool, str, str]:
    """Attempt pattern-first click (Invoke/SelectionItem/Toggle) on the decoupled UIA action STA thread."""
    if sys.platform != "win32" or not runtime_id or not hwnd:
        return False, "", "unavailable"
    try:
        return _get_uia_action_worker().call(
            _uia_click_pattern_on_sta,
            tuple(runtime_id),
            int(hwnd),
            timeout_s=timeout_s,
        )
    except Exception as exc:
        return False, "", str(exc)


_NON_NATIVE_FRAMEWORKS = frozenset({"chrome", "electron", "cef", "chromium", ""})


def _uia_set_value_on_sta(
    auto: Any,
    text: str,
    hwnd: int = 0,
) -> tuple[bool, str, str]:
    ctrl = auto.GetFocusedControl()
    if ctrl is None:
        return False, "", "no_focused_control"
    try:
        if hwnd and int(ctrl.NativeWindowHandle or 0) not in (0, int(hwnd)):
            top_el = ctrl.GetTopLevelControl()
            if top_el is not None and int(top_el.NativeWindowHandle or 0) != int(hwnd):
                return False, "", "focused_hwnd_mismatch"
    except Exception:
        pass
    try:
        ct_name = str(ctrl.ControlTypeName or "")
        if ct_name not in ("EditControl", "ComboBoxControl"):
            return False, "", f"unsupported_control_type:{ct_name}"
        fw = str(getattr(ctrl, "FrameworkId", "") or "").strip().lower()
        if fw in _NON_NATIVE_FRAMEWORKS:
            return False, "", f"framework_uses_input:{fw}"
        vp = ctrl.GetValuePattern()
        if vp is None or bool(getattr(vp, "IsReadOnly", False)):
            return False, "", "value_pattern_readonly_or_missing"
        vp.SetValue(text)
        readback = str(vp.Value or "")
        if readback == text:
            return True, "uia_value", ""
        return False, "", "value_readback_mismatch"
    except Exception as exc:
        return False, "", str(exc)


def try_uia_set_value(
    text: str,
    hwnd: int = 0,
    timeout_s: float = 0.25,
) -> tuple[bool, str, str]:
    """Attempt self-verifying ValuePattern.SetValue() on a focused native writable Edit/ComboBox."""
    if sys.platform != "win32" or "\n" in (text or ""):
        return False, "", "unsupported_multiline_or_platform"
    try:
        return _get_uia_action_worker().call(
            _uia_set_value_on_sta,
            text,
            int(hwnd or 0),
            timeout_s=timeout_s,
        )
    except Exception as exc:
        return False, "", str(exc)


def _read_focused_text_length_on_sta(
    auto: Any,
    skip: set[int],
    max_chars: int,
) -> tuple[int, str]:
    ctrl = auto.GetFocusedControl()
    if ctrl is None:
        return -1, ""
    try:
        if int(getattr(ctrl, "ProcessId", 0) or 0) in skip:
            return -1, ""
    except Exception:
        pass
    ct_short = str(getattr(ctrl, "ControlTypeName", "") or "").replace("Control", "")
    try:
        vp = ctrl.GetValuePattern()
        if vp is not None:
            val = vp.Value
            if val is not None:
                return len(str(val)), ct_short
    except Exception:
        pass
    try:
        tp = ctrl.GetTextPattern()
        if tp is not None and tp.DocumentRange is not None:
            txt = tp.DocumentRange.GetText(max(1, int(max_chars)))
            return len(str(txt or "")), ct_short
    except Exception:
        pass
    return -1, ct_short


def read_focused_text_length(
    skip_pids: set[int] | None = None,
    max_chars: int = 65536,
    timeout_s: float = 0.12,
) -> tuple[int, str]:
    """Return (char_count, control_type) of the focused editable/document control, or (-1, '')."""
    if sys.platform != "win32":
        return -1, ""
    try:
        return _get_uia_perception_worker().call(
            _read_focused_text_length_on_sta,
            set(skip_pids or ()),
            int(max_chars),
            timeout_s=timeout_s,
        )
    except Exception:
        return -1, ""


def render_som_jpeg(
    bgr_full: Any,
    win_rect: tuple[int, int, int, int],
    elements: list[UIElement],
    max_width: int = 768,
    quality: int = 76,
    max_marks: int = 40,
) -> tuple[str, int, float]:
    """Overlay crisp numbered Set-of-Marks (#id) badges onto an aspect-preserving JPEG for Vision VLM grounding."""
    import base64
    import cv2

    t0 = time.perf_counter_ns()
    sh, sw = bgr_full.shape[:2]
    scale = min(1.0, float(max_width) / max(1, sw))
    tw = max(1, int(round(sw * scale)))
    th = max(1, int(round(sh * scale)))
    canvas = cv2.resize(bgr_full, (tw, th), interpolation=cv2.INTER_AREA) if scale < 1.0 else bgr_full.copy()

    wl, wt, ww, wh = win_rect
    sx = tw / max(1.0, float(ww))
    sy = th / max(1.0, float(wh))

    # Prioritize content elements first so crowded chrome never obscures page marks.
    marks = [el for el in elements if not el.is_chrome][:max_marks]
    rem = max(0, max_marks - len(marks))
    if rem > 0:
        marks.extend([el for el in elements if el.is_chrome][:rem])

    font = cv2.FONT_HERSHEY_SIMPLEX
    for el in marks:
        l, t, r, b = el.rect
        x1 = max(0, min(tw - 1, int(round((l - wl) * sx))))
        y1 = max(0, min(th - 1, int(round((t - wt) * sy))))
        x2 = max(x1 + 2, min(tw - 1, int(round((r - wl) * sx))))
        y2 = max(y1 + 2, min(th - 1, int(round((b - wt) * sy))))
        col = (238, 211, 34) if not el.is_chrome else (148, 163, 184)  # cyan content, slate chrome (BGR)
        cv2.rectangle(canvas, (x1, y1), (x2, y2), col, 2 if not el.is_chrome else 1, cv2.LINE_AA)
        tag = str(el.idx)
        fscale = 0.46 if not el.is_chrome else 0.36
        (tw_t, th_t), _ = cv2.getTextSize(tag, font, fscale, 1)
        bx1 = x1
        by1 = max(0, y1 - th_t - 5) if y1 >= th_t + 5 else y1
        bx2 = min(tw - 1, bx1 + tw_t + 7)
        by2 = min(th - 1, by1 + th_t + 6)
        bg_col = (22, 18, 8) if not el.is_chrome else (36, 36, 36)
        cv2.rectangle(canvas, (bx1, by1), (bx2, by2), bg_col, -1)
        cv2.rectangle(canvas, (bx1, by1), (bx2, by2), col, 1)
        cv2.putText(canvas, tag, (bx1 + 3, by2 - 3), font, fscale, (255, 255, 255), 1, cv2.LINE_AA)

    ok, buf = cv2.imencode(".jpg", canvas, [cv2.IMWRITE_JPEG_QUALITY, int(quality)])
    if not ok:
        raise RuntimeError("Failed to encode SoM JPEG")
    raw = buf.tobytes()
    b64 = base64.b64encode(raw).decode("ascii")
    ms = round((time.perf_counter_ns() - t0) / 1_000_000.0, 2)
    return b64, len(raw), ms


class OSStateSlot:
    """Lock-free latest-wins slot holding the freshest UIAutomation snapshot (0.0ms read on voice clock)."""

    def __init__(self, event_monitor: WinEventMonitor | None = None) -> None:
        self._lock = threading.Lock()
        self._current: OSStateSnapshot | None = None
        self._seq = 0
        self._inflight: asyncio.Task[OSStateSnapshot] | None = None
        self._events = event_monitor

    def has_event_monitor(self) -> bool:
        return self._events is not None and self._events.active

    def event_seq(self) -> int:
        return self._events.seq() if self._events is not None else 0

    def start_events(self, skip_pids: set[int] | None = None) -> bool:
        if self._events is None:
            self._events = WinEventMonitor(skip_pids=skip_pids)
            _ACTIVE_EVENT_MONITORS.append(self._events)
        elif skip_pids is not None:
            self._events.set_skip_pids(skip_pids)
        return self._events.start()

    def stop_events(self) -> None:
        if self._events is not None:
            self._events.stop()
            if self._events in _ACTIVE_EVENT_MONITORS:
                _ACTIVE_EVENT_MONITORS.remove(self._events)

    async def wait_for_change(
        self,
        since_seq: int,
        timeout_s: float = 0.5,
        skip_pids: set[int] | None = None,
    ) -> tuple[int, str, int]:
        """Await the next Win32 focus/title/window-create event (falls back cleanly when unhooked)."""
        if self._events is not None and self._events.active:
            if skip_pids is not None:
                self._events.set_skip_pids(skip_pids)
            return await self._events.async_wait_for_event(since_seq, timeout_s=timeout_s)
        await asyncio.sleep(max(0.01, float(timeout_s)))
        return since_seq, "", 0

    def get(self) -> OSStateSnapshot | None:
        with self._lock:
            return self._current

    def foreground_hwnd_changed(self) -> bool:
        cur_hwnd = _get_foreground_hwnd()
        with self._lock:
            return self._current is None or (cur_hwnd != 0 and cur_hwnd != self._current.hwnd)

    async def refresh(self, skip_pids: set[int] | None = None, max_elements: int = 45, time_budget_ms: float = 220.0) -> OSStateSnapshot:
        """Coalesced async UIA refresh — never blocks the event loop or piles up scans."""
        if self._inflight is not None and not self._inflight.done():
            return await self._inflight

        self._seq += 1
        seq = self._seq

        async def _do_scan() -> OSStateSnapshot:
            snap = await asyncio.to_thread(scan_foreground_uia, skip_pids, max_elements, time_budget_ms, seq)
            with self._lock:
                self._current = snap
            return snap

        self._inflight = asyncio.create_task(_do_scan())
        return await self._inflight
