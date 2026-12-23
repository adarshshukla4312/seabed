"""Pure General OS Tools (zero extra pip dependencies, zero hardcoded site/app rules).

Exports:
  - clipboard_set(text) -> (ok, err)
  - clipboard_get(max_chars=1200) -> (ok, text, err)
  - safe_calc(expr) -> (ok, result_or_err)
  - is_destructive_shell(cmd) -> (is_dangerous, reason)
  - run_safe_shell(cmd, timeout_s=8.0, max_chars=1200) -> (ok, needs_confirm, output_or_reason)
  - LocalSpeaker(enabled=True, on_speaking_change=None)
"""

from __future__ import annotations

import ast
import ctypes
import math
import operator
import os
import re
import subprocess
import sys
import threading
import time
from typing import Any, Callable

# ── Win32 Clipboard (pure ctypes, CF_UNICODETEXT) ────────────────────────────

_CF_UNICODETEXT = 13
_GMEM_MOVEABLE = 0x0002

if sys.platform == "win32":
    from ctypes import wintypes

    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    _user32.OpenClipboard.argtypes = [wintypes.HWND]
    _user32.OpenClipboard.restype = wintypes.BOOL
    _user32.CloseClipboard.argtypes = []
    _user32.CloseClipboard.restype = wintypes.BOOL
    _user32.EmptyClipboard.argtypes = []
    _user32.EmptyClipboard.restype = wintypes.BOOL
    _user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    _user32.SetClipboardData.restype = wintypes.HANDLE
    _user32.GetClipboardData.argtypes = [wintypes.UINT]
    _user32.GetClipboardData.restype = wintypes.HANDLE
    _user32.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
    _user32.IsClipboardFormatAvailable.restype = wintypes.BOOL

    _kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    _kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
    _kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    _kernel32.GlobalLock.restype = wintypes.LPVOID
    _kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    _kernel32.GlobalUnlock.restype = wintypes.BOOL
    _kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]
    _kernel32.GlobalFree.restype = wintypes.HGLOBAL


def _open_clipboard_retry(retries: int = 12, delay_s: float = 0.015) -> bool:
    for _ in range(retries):
        if _user32.OpenClipboard(None):
            return True
        time.sleep(delay_s)
    return False


def clipboard_set(text: str) -> tuple[bool, str]:
    """Write UTF-16 text to the OS clipboard via Win32 ctypes (retried if locked)."""
    if sys.platform != "win32":
        return False, "Clipboard ctypes backend is only supported on Windows"
    data = str(text).replace("\r\n", "\n").replace("\n", "\r\n")
    buf = ctypes.create_unicode_buffer(data)
    nbytes = ctypes.sizeof(buf)

    if not _open_clipboard_retry():
        return False, f"OpenClipboard failed (err={ctypes.get_last_error()})"
    hmem = None
    try:
        if not _user32.EmptyClipboard():
            return False, f"EmptyClipboard failed (err={ctypes.get_last_error()})"
        hmem = _kernel32.GlobalAlloc(_GMEM_MOVEABLE, nbytes)
        if not hmem:
            return False, f"GlobalAlloc failed (err={ctypes.get_last_error()})"
        ptr = _kernel32.GlobalLock(hmem)
        if not ptr:
            return False, f"GlobalLock failed (err={ctypes.get_last_error()})"
        try:
            ctypes.memmove(ptr, buf, nbytes)
        finally:
            _kernel32.GlobalUnlock(hmem)
        if not _user32.SetClipboardData(_CF_UNICODETEXT, hmem):
            return False, f"SetClipboardData failed (err={ctypes.get_last_error()})"
        hmem = None  # Ownership transferred to Windows clipboard on success.
        return True, ""
    except Exception as exc:
        return False, str(exc)
    finally:
        if hmem is not None:
            _kernel32.GlobalFree(hmem)
        _user32.CloseClipboard()


def clipboard_get(max_chars: int = 1200) -> tuple[bool, str, str]:
    """Read UTF-16 text from the OS clipboard via Win32 ctypes (retried if locked)."""
    if sys.platform != "win32":
        return False, "", "Clipboard ctypes backend is only supported on Windows"
    if not _open_clipboard_retry():
        return False, "", f"OpenClipboard failed (err={ctypes.get_last_error()})"
    try:
        if not _user32.IsClipboardFormatAvailable(_CF_UNICODETEXT):
            return True, "", ""
        hmem = _user32.GetClipboardData(_CF_UNICODETEXT)
        if not hmem:
            return True, "", ""
        ptr = _kernel32.GlobalLock(hmem)
        if not ptr:
            return False, "", f"GlobalLock failed (err={ctypes.get_last_error()})"
        try:
            raw = ctypes.wstring_at(ptr)
        finally:
            _kernel32.GlobalUnlock(hmem)
        text = raw.replace("\r\n", "\n")
        limit = max(0, int(max_chars))
        if limit > 0 and len(text) > limit:
            text = text[:limit]
        elif limit == 0:
            text = ""
        return True, text, ""
    except Exception as exc:
        return False, "", str(exc)
    finally:
        _user32.CloseClipboard()


# ── Safe AST Arithmetic Calculator ───────────────────────────────────────────

_BIN_OPS: dict[type[ast.operator], Callable[[Any, Any], Any]] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}

_UNARY_OPS: dict[type[ast.unaryop], Callable[[Any], Any]] = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}

_SAFE_FUNCS: dict[str, Callable[..., Any]] = {
    "round": round,
    "abs": abs,
    "min": min,
    "max": max,
    "sum": sum,
}

_MAX_CALC_NODES = 128
_MAX_POW_EXP = 1000.0


def _eval_ast(node: ast.AST) -> Any:
    if isinstance(node, ast.Expression):
        return _eval_ast(node.body)
    if isinstance(node, ast.Constant):
        if isinstance(node.value, bool) or not isinstance(node.value, (int, float)):
            raise ValueError(f"Unsupported constant: {node.value!r}")
        if isinstance(node.value, float) and not math.isfinite(node.value):
            raise ValueError("Non-finite constant")
        return node.value
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY_OPS:
        return _UNARY_OPS[type(node.op)](_eval_ast(node.operand))
    if isinstance(node, ast.BinOp) and type(node.op) in _BIN_OPS:
        left = _eval_ast(node.left)
        right = _eval_ast(node.right)
        if isinstance(node.op, ast.Pow) and abs(float(right)) > _MAX_POW_EXP:
            raise ValueError("Exponent too large")
        return _BIN_OPS[type(node.op)](left, right)
    if isinstance(node, (ast.Tuple, ast.List)):
        return [_eval_ast(el) for el in node.elts]
    if isinstance(node, ast.Call):
        if not isinstance(node.func, ast.Name) or node.func.id not in _SAFE_FUNCS:
            raise ValueError("Function not allowed")
        if node.keywords:
            raise ValueError("Keyword arguments not allowed")
        fn = _SAFE_FUNCS[node.func.id]
        args = [_eval_ast(a) for a in node.args]
        if node.func.id == "sum":
            if len(args) == 1 and isinstance(args[0], list):
                return sum(args[0])
            if len(args) == 2 and isinstance(args[0], list) and isinstance(args[1], (int, float)):
                return sum(args[0], args[1])
            raise ValueError("sum() expects a list/tuple of numbers")
        if any(isinstance(a, list) for a in args):
            if node.func.id in ("min", "max") and len(args) == 1:
                return fn(args[0])
            raise ValueError("Unexpected list argument")
        return fn(*args)
    raise ValueError(f"Unsupported syntax: {type(node).__name__}")


def _format_calc_result(val: Any) -> str:
    if isinstance(val, bool):
        raise ValueError("Boolean result not allowed")
    if isinstance(val, int):
        return str(val)
    if isinstance(val, float):
        if not math.isfinite(val):
            raise ValueError("Result is not finite")
        if abs(val - round(val)) < 1e-12 and abs(val) < 1e15:
            return str(int(round(val)))
        return f"{val:.10f}".rstrip("0").rstrip(".")
    raise ValueError("Result must be numeric")


_THOUSANDS_COMMA_RE = re.compile(r"(?<=\d),(?=\d{3}(?!\d))")


def safe_calc(expr: str) -> tuple[bool, str]:
    """Evaluate arithmetic expressions strictly via AST whitelist (never eval())."""
    raw = str(expr or "").strip()
    if not raw:
        return False, "Empty expression"
    cleaned = _THOUSANDS_COMMA_RE.sub("", raw.replace("$", "")).strip()
    if len(cleaned) > 256:
        return False, "Expression too long"
    try:
        tree = ast.parse(cleaned, mode="eval")
        node_count = sum(1 for _ in ast.walk(tree))
        if node_count > _MAX_CALC_NODES:
            return False, "Expression too complex"
        val = _eval_ast(tree)
        return True, _format_calc_result(val)
    except ZeroDivisionError:
        return False, "Division by zero"
    except Exception as exc:
        return False, str(exc)


# ── Guarded PowerShell Execution ─────────────────────────────────────────────

_DESTRUCTIVE_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(r"\b(remove-item|rm|ri|del|erase|rmdir|rd)\b[^\n;|]*(?:\s-[a-z]*(?:r|f)[a-z]*\b|-(?:recurse|force)\b|/[sq]\b)", re.I),
        "Recursive or forced file/directory deletion",
    ),
    (
        re.compile(r"\b(remove-item|rm|ri|del|erase|rmdir|rd)\b[^\n;|]*(\*|\b[a-z]:\\$|\bsystem32\b|\bwindows\b|\busers\b|\bprogram files\b)", re.I),
        "Wildcard or system-path deletion",
    ),
    (
        re.compile(r"\b(format-volume|format\s+[a-z]:|diskpart|clear-disk|initialize-disk|remove-partition|bcdedit|bootrec|cipher\s+/w|sdelete)", re.I),
        "Disk, partition, boot, or wipe command",
    ),
    (
        re.compile(r"\b(reg(\.exe)?\s+(delete|add|import)|remove-itemproperty|remove-item\s+[^\n;|]*hk(?:lm|cu|cr|u|cc):|set-itemproperty\s+[^\n;|]*hk(?:lm|cu|cr|u|cc):|new-itemproperty\s+[^\n;|]*hk(?:lm|cu|cr|u|cc):)\b", re.I),
        "Registry modification or deletion",
    ),
    (
        re.compile(r"\b(shutdown|restart-computer|stop-computer|logoff|poweroff|reboot|hibernate)\b", re.I),
        "Power/session state change",
    ),
    (
        re.compile(r"\b(stop-process|kill|taskkill|spps|stop-service|set-service|remove-service|sc(\.exe)?\s+(delete|stop|config))\b", re.I),
        "Process or service termination/modification",
    ),
    (
        re.compile(r"\b(netsh|set-netfirewall|new-netfirewall|remove-netfirewall|disable-netadapter|set-dnsclient|route\s+(add|delete)|ipconfig\s+/release|net\s+(user|localgroup|share)|new-localuser|remove-localuser|set-localuser|add-localgroupmember|icacls|takeown|cacls)\b", re.I),
        "Network, firewall, user, or permission change",
    ),
    (
        re.compile(r"\b(set-executionpolicy|start-process\s+[^\n;|]*-verb\s+runas|schtasks|register-scheduledtask|unregister-scheduledtask|git\s+(reset\s+--hard|clean\s+-[a-z]*f|push\s+[^\n;|]*--force))\b", re.I),
        "Elevation, persistence, execution-policy, or destructive git command",
    ),
    (
        re.compile(r"(\.env\b|get-credential|cmdkey|mimikatz|lsass|sam\b|ssh[/\\]id_|authorized_keys|printenv|\b(?:get-childitem|gci|dir|ls)\s+env:|\[environment\]::getenvironmentvariables|\benv:[a-z0-9_]*(key|token|secret|pass|cred)|secret|api[_-]?key|password|access[_-]?token)", re.I),
        "Credential, secret, or environment variable access",
    ),
    (
        re.compile(r"\b(iex|invoke-expression|encodedcommand|-enc\b|-e\s+[a-z0-9+/=]{16,}|downloadstring|downloadfile|invoke-webrequest|iwr|curl|wget|invoke-restmethod|irm|bitsadmin|certutil\s+-urlcache)\b", re.I),
        "Download or dynamic code execution",
    ),
)


def is_destructive_shell(cmd: str) -> tuple[bool, str]:
    """Return (is_dangerous, reason) using conservative safety patterns."""
    raw = str(cmd or "").strip()
    if not raw:
        return True, "Empty command"
    if len(raw) > 800:
        return True, "Command exceeds safe length limit"
    for pat, reason in _DESTRUCTIVE_PATTERNS:
        if pat.search(raw):
            return True, reason
    return False, ""


def run_safe_shell(cmd: str, timeout_s: float = 8.0, max_chars: int = 1200) -> tuple[bool, bool, str]:
    """Run a non-destructive UTF-8 PowerShell command with timeout and output cap.

    Returns (ok, needs_confirm, output_or_reason).
    When is_destructive_shell(cmd) triggers, returns (False, True, reason) without executing.
    """
    dangerous, reason = is_destructive_shell(cmd)
    if dangerous:
        return False, True, reason

    if sys.platform != "win32":
        return False, False, "PowerShell tool is only available on Windows"

    wrapped = (
        "$OutputEncoding = [System.Text.UTF8Encoding]::new($false); "
        "[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false); "
        f"{cmd}"
    )
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", wrapped],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=max(0.5, float(timeout_s)),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired:
        return False, False, f"Command timed out after {timeout_s:.1f}s"
    except Exception as exc:
        return False, False, str(exc)

    out = (proc.stdout or "").strip()
    err = (proc.stderr or "").strip()
    combined = out if not err else (f"{out}\n[stderr] {err}" if out else f"[stderr] {err}")
    limit = max(0, int(max_chars))
    if limit > 0 and len(combined) > limit:
        combined = combined[:limit].rstrip() + "…"
    elif limit == 0:
        combined = ""
    if proc.returncode != 0:
        return False, False, combined or f"Exit code {proc.returncode}"
    return True, False, combined


# ── Local Persistent SAPI Speech Synthesizer ─────────────────────────────────

_SPEAKER_PS_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
[Console]::InputEncoding = [System.Text.UTF8Encoding]::new($false)
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
try {
    Add-Type -AssemblyName System.Speech
    $synth = New-Object System.Speech.Synthesis.SpeechSynthesizer
    $synth.SetOutputToDefaultAudioDevice()
    $synth.Rate = 1
} catch {
    [Console]::Out.WriteLine("ERR:" + $_.Exception.Message)
    [Console]::Out.Flush()
    exit 1
}
[Console]::Out.WriteLine("READY")
[Console]::Out.Flush()
while ($true) {
    $line = [Console]::In.ReadLine()
    if ($null -eq $line -or $line -eq "QUIT") {
        $synth.SpeakAsyncCancelAll()
        $synth.Dispose()
        break
    }
    if ($line -eq "STOP") {
        $synth.SpeakAsyncCancelAll()
        [Console]::Out.WriteLine("DONE")
        [Console]::Out.Flush()
        continue
    }
    if ($line.StartsWith("SAY:")) {
        $b64 = $line.Substring(4)
        try {
            $text = [System.Text.Encoding]::UTF8.GetString([System.Convert]::FromBase64String($b64))
            $synth.SpeakAsyncCancelAll()
            [void]$synth.SpeakAsync($text)
            [Console]::Out.WriteLine("SPEAKING")
            [Console]::Out.Flush()
        } catch {
            [Console]::Out.WriteLine("DONE")
            [Console]::Out.Flush()
        }
        continue
    }
    if ($line -eq "POLL") {
        if ($synth.State -eq [System.Speech.Synthesis.SynthesizerState]::Speaking) {
            [Console]::Out.WriteLine("BUSY")
        } else {
            [Console]::Out.WriteLine("IDLE")
        }
        [Console]::Out.Flush()
    }
}
"""


class LocalSpeaker:
    """Persistent hidden PowerShell SAPI TTS speaker with instant barge-in cancel."""

    def __init__(
        self,
        enabled: bool = True,
        on_speaking_change: Callable[[bool], None] | None = None,
    ) -> None:
        self._enabled = bool(enabled) and sys.platform == "win32"
        self._on_speaking_change = on_speaking_change
        self._lock = threading.Lock()
        self._proc: subprocess.Popen[str] | None = None
        self._speaking = False
        self._closed = False
        self._ready = False
        self._gen = 0
        if self._enabled:
            self._start_worker()

    @property
    def is_speaking(self) -> bool:
        with self._lock:
            return self._speaking

    def _set_speaking(self, state: bool) -> None:
        cb: Callable[[bool], None] | None = None
        with self._lock:
            if self._speaking == state:
                return
            self._speaking = state
            cb = self._on_speaking_change
        if cb is not None:
            try:
                cb(state)
            except Exception:
                pass

    def _start_worker(self) -> None:
        try:
            proc = subprocess.Popen(
                ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", _SPEAKER_PS_SCRIPT],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except Exception:
            self._enabled = False
            return
        with self._lock:
            self._proc = proc
        threading.Thread(target=self._handshake_and_poll, args=(proc,), daemon=True).start()

    def _handshake_and_poll(self, proc: subprocess.Popen[str]) -> None:
        try:
            assert proc.stdout is not None
            first = proc.stdout.readline().strip()
            if first != "READY":
                self._enabled = False
                return
            with self._lock:
                if self._closed or self._proc is not proc:
                    return
                self._ready = True
            while True:
                with self._lock:
                    if self._closed or self._proc is not proc:
                        break
                    speaking = self._speaking
                    gen = self._gen
                if not speaking:
                    time.sleep(0.05)
                    continue
                time.sleep(0.12)
                still_busy = True
                with self._lock:
                    if self._closed or self._proc is not proc or not self._speaking or self._gen != gen:
                        continue
                    ans = self._send_unlocked("POLL")
                    if ans in ("IDLE", "DONE", "") and self._gen == gen:
                        still_busy = False
                if not still_busy:
                    self._set_speaking(False)
        except Exception:
            pass
        finally:
            self._set_speaking(False)

    def _send_unlocked(self, line: str) -> str:
        proc = self._proc
        if proc is None or proc.poll() is not None or proc.stdin is None or proc.stdout is None:
            return ""
        try:
            proc.stdin.write(line + "\n")
            proc.stdin.flush()
            return proc.stdout.readline().strip()
        except Exception:
            return ""

    def speak(self, text: str) -> None:
        """Interrupt prior speech and speak text asynchronously without blocking caller."""
        msg = " ".join(str(text or "").split()).strip()
        if not msg or not self._enabled:
            return
        import base64

        b64 = base64.b64encode(msg[:400].encode("utf-8")).decode("ascii")
        with self._lock:
            if self._closed or not self._enabled:
                return
            self._gen += 1
            gen = self._gen
        self._set_speaking(True)

        def _dispatch() -> None:
            should_clear = False
            with self._lock:
                if self._closed or not self._enabled:
                    should_clear = True
                elif self._gen == gen:
                    if not self._ready:
                        # Wait briefly for cold PS startup on first utterance.
                        deadline = time.monotonic() + 4.0
                        while not self._ready and not self._closed and self._enabled and self._gen == gen and time.monotonic() < deadline:
                            self._lock.release()
                            try:
                                time.sleep(0.04)
                            finally:
                                self._lock.acquire()
                    if self._closed or not self._enabled or not self._ready:
                        should_clear = True
                    elif self._gen == gen:
                        reply = self._send_unlocked(f"SAY:{b64}")
                        if reply != "SPEAKING" and self._gen == gen:
                            should_clear = True
            if should_clear:
                self._set_speaking(False)

        threading.Thread(target=_dispatch, daemon=True).start()

    def stop(self) -> None:
        """Immediately cancel any active speech synthesis."""
        with self._lock:
            self._gen += 1
            if not self._enabled or not self._ready:
                pass
            else:
                self._send_unlocked("STOP")
        self._set_speaking(False)

    def close(self) -> None:
        """Terminate the background PowerShell speech synthesizer cleanly."""
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._gen += 1
            proc = self._proc
            self._proc = None
            self._ready = False
        self._set_speaking(False)
        if proc is None:
            return
        try:
            if proc.poll() is None and proc.stdin is not None:
                proc.stdin.write("QUIT\n")
                proc.stdin.flush()
            proc.wait(timeout=1.5)
        except Exception:
            try:
                proc.kill()
                proc.wait(timeout=1.0)
            except Exception:
                pass
