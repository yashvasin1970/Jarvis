"""Jarvis's hands on the screen (added 2026-11-23, from the user's video "I Gave JARVIS Full
Control of My Computer"). Run by image_tools_server.py as its own process (it needs its own
windows and keyboard/mouse watchers), with a JSON request on stdin:

  {"mode": "point",   "what": "the button to create a new reel"}
      Finds one thing on the screen and shows it with an animated arrow for a few seconds.
      Prints {"found": ..., "say": ..., "x": ..., "y": ...} as soon as it is found, then keeps the
      arrow up (so Jarvis can answer while it shows).

  {"mode": "operate", "task": "create a new ads campaign for ..."}
      Takes over the mouse and keyboard and does the task step by step, saying each step out
      loud (spoken + a caption at the top of the screen, and a soft frame round the screen while
      Jarvis is in control). Prints {"status": ..., "steps": ..., "summary": ..., "log": [...]}.

Taking back control: press Esc, move the mouse, click or press any key (anything that isn't
Jarvis's own input), or say "stop" (the voice bar listens while Jarvis is in control and leaves
OPERATOR_STOP). Jarvis lets go at once.

Safety, enforced here as well as asked of the model:
  * it stops right before anything that sends, posts, publishes, pays, buys, books, deletes,
    uninstalls, signs out or submits, and tells the user which button to press themselves;
  * it never types passwords, PINs, one-time codes or card/bank numbers;
  * it won't work in command windows, the registry, Task Manager, Windows Security, password
    managers or the Claude app, never uses Windows-key shortcuts, Alt+F4 or Shift+Delete, and
    never presses Delete in File Explorer or Enter in a chat/email app;
  * at most MAX_STEPS steps and MAX_SECONDS seconds.

How it sees and points: a screenshot goes to NVIDIA's vision models (same key as the rest of
Jarvis). Tested 2026-11-23 on rendered test pages: the big model (which plans each step) put 11
of 13 targets inside the right button, the fast "nano" model 12 of 13 in ~1.5 s, so the nano
model fine-tunes every click and, when the two disagree, the big model picks between them.
Jarvis's own frame, caption and arrow are hidden from its screenshots (display affinity).
"""
from __future__ import annotations

import base64
import ctypes
import io
import json
import math
import os
import queue
import re
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from ctypes import wintypes as wt
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent          # the Jarvis folder
DATA = ROOT / "data"
OPERATOR_FLAG = DATA / "operator-active.json"          # the voice bar listens for "stop" while this exists
OPERATOR_STOP = DATA / "operator-stop"                 # left by the voice bar when it hears "stop"
LOG_FILE = ROOT / "logs" / "screen-operator.log"

# Planning each step: on the pretend Ads Manager (8 steps, 2026-11-23) both models did the whole
# task and stopped before Publish; the nano model took ~2 s per step, the big one ~8 s. So the
# nano model plans, and the big one takes over for a step that's stuck or before giving up.
PLAN_MODEL = "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning"
SMART_MODEL = "nvidia/nemotron-3.5-super-vl-120b-a12b"
POINT_MODEL = "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning"
MAX_STEPS = 30
MAX_SECONDS = 240
MAGIC = 0x4A415256                                     # "JARV": marks Jarvis's own input events

# ---------------------------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------------------------


def log(msg: str) -> None:
    try:
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        with LOG_FILE.open("a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")
    except OSError:
        pass


def setting(name: str, default: str = "") -> str:
    try:
        for line in (ROOT / "JARVIS-SETTINGS.txt").read_text(encoding="utf-8-sig").splitlines():
            key, sep, value = line.partition("=")
            if sep and not key.strip().startswith("#") and key.strip().upper() == name:
                return value.strip()
    except OSError:
        pass
    return default


API = f"http://127.0.0.1:{setting('PORT', '8000') or '8000'}"


def api_key() -> str:
    raw = (ROOT / "NVIDIA-API-KEY.txt").read_text(encoding="utf-8-sig")
    m = re.search(r"nvapi-[A-Za-z0-9_\-]+", raw)
    if not m:
        raise RuntimeError("no NVIDIA key in NVIDIA-API-KEY.txt")
    return m.group(0)


def uses_sir() -> bool:
    try:
        return '"sir"' in (Path.home() / ".openjarvis" / "SOUL.md").read_text(encoding="utf-8")
    except OSError:
        return False


def first_json(text: str) -> dict | None:
    text = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S)
    text = re.sub(r"```(?:json)?", "", text)
    start = text.find("{")
    while start != -1:
        depth = 0
        for i in range(start, len(text)):
            if text[i] == "{":
                depth += 1
            elif text[i] == "}":
                depth -= 1
                if depth == 0:
                    try:
                        val = json.loads(text[start:i + 1])
                        if isinstance(val, dict):
                            return val
                    except json.JSONDecodeError:
                        break
        start = text.find("{", start + 1)
    return None


def ask_vision(model: str, jpeg: bytes, prompt: str, max_tokens: int = 400, timeout: int = 60) -> str:
    body = {"model": model, "max_tokens": max_tokens, "temperature": 0.1,
            "chat_template_kwargs": {"enable_thinking": False},
            "messages": [{"role": "user", "content": [
                {"type": "text", "text": prompt},
                {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(jpeg).decode()}}]}]}
    data = json.dumps(body).encode("utf-8")
    last = None
    for attempt in range(3):
        req = urllib.request.Request("https://integrate.api.nvidia.com/v1/chat/completions", data=data, method="POST",
                                     headers={"Authorization": f"Bearer {api_key()}", "Accept": "application/json",
                                              "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                out = json.loads(r.read().decode("utf-8"))
            return re.sub(r"<think>.*?</think>", "", out["choices"][0]["message"].get("content") or "", flags=re.S).strip()
        except urllib.error.HTTPError as exc:
            last = exc
            if exc.code in (429, 500, 502, 503, 504) and attempt < 2:
                time.sleep(2 + 3 * attempt)
                continue
            raise
        except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
            last = exc
            if attempt < 2:
                time.sleep(2 + 2 * attempt)
                continue
            raise
    raise last  # pragma: no cover


# ---------------------------------------------------------------------------------------------
# Windows plumbing: DPI, screen, windows, input
# ---------------------------------------------------------------------------------------------

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
ULONG_PTR = ctypes.c_size_t
LRESULT = ctypes.c_ssize_t


def make_dpi_aware() -> None:
    try:
        user32.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        if user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):   # per-monitor v2
            return
    except Exception:  # noqa: BLE001
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:  # noqa: BLE001
        pass


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wt.LONG), ("dy", wt.LONG), ("mouseData", wt.DWORD), ("dwFlags", wt.DWORD),
                ("time", wt.DWORD), ("dwExtraInfo", ULONG_PTR)]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wt.WORD), ("wScan", wt.WORD), ("dwFlags", wt.DWORD), ("time", wt.DWORD),
                ("dwExtraInfo", ULONG_PTR)]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", wt.DWORD), ("wParamL", wt.WORD), ("wParamH", wt.WORD)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", wt.DWORD), ("u", _INPUTUNION)]


class MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("pt", wt.POINT), ("mouseData", wt.DWORD), ("flags", wt.DWORD), ("time", wt.DWORD),
                ("dwExtraInfo", ULONG_PTR)]


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("vkCode", wt.DWORD), ("scanCode", wt.DWORD), ("flags", wt.DWORD), ("time", wt.DWORD),
                ("dwExtraInfo", ULONG_PTR)]


HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wt.WPARAM, wt.LPARAM)
user32.SendInput.argtypes = [wt.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
user32.SendInput.restype = wt.UINT
user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wt.HINSTANCE, wt.DWORD]
user32.SetWindowsHookExW.restype = ctypes.c_void_p
user32.CallNextHookEx.argtypes = [ctypes.c_void_p, ctypes.c_int, wt.WPARAM, wt.LPARAM]
user32.CallNextHookEx.restype = LRESULT
user32.UnhookWindowsHookEx.argtypes = [ctypes.c_void_p]
user32.GetMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT]
user32.PostThreadMessageW.argtypes = [wt.DWORD, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.GetForegroundWindow.restype = wt.HWND
user32.GetWindowTextLengthW.argtypes = [wt.HWND]
user32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
user32.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
user32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
user32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
user32.IsWindowVisible.argtypes = [wt.HWND]
user32.IsIconic.argtypes = [wt.HWND]
user32.GetParent.argtypes = [wt.HWND]
user32.GetParent.restype = wt.HWND
user32.GetWindowLongW.argtypes = [wt.HWND, ctypes.c_int]
user32.GetWindowLongW.restype = ctypes.c_long
user32.SetWindowLongW.argtypes = [wt.HWND, ctypes.c_int, ctypes.c_long]
user32.SetWindowLongW.restype = ctypes.c_long
user32.SetWindowDisplayAffinity.argtypes = [wt.HWND, wt.DWORD]
user32.SetWindowPos.argtypes = [wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.UINT]
user32.GetCursorPos.argtypes = [ctypes.POINTER(wt.POINT)]
user32.SystemParametersInfoW.argtypes = [wt.UINT, wt.UINT, ctypes.c_void_p, wt.UINT]
kernel32.GetModuleHandleW.argtypes = [wt.LPCWSTR]
kernel32.GetModuleHandleW.restype = wt.HMODULE
kernel32.OpenProcess.restype = wt.HANDLE
kernel32.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)]


def screen_size() -> tuple[int, int]:
    return user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)


def window_title(h) -> str:
    n = user32.GetWindowTextLengthW(h)
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(h, buf, n + 1)
    return buf.value


def window_class(h) -> str:
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(h, buf, 256)
    return buf.value


def window_process(h) -> str:
    pid = wt.DWORD()
    user32.GetWindowThreadProcessId(h, ctypes.byref(pid))
    hp = kernel32.OpenProcess(0x1000, False, pid.value)          # PROCESS_QUERY_LIMITED_INFORMATION
    if not hp:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        n = wt.DWORD(1024)
        if kernel32.QueryFullProcessImageNameW(hp, 0, buf, ctypes.byref(n)):
            return os.path.basename(buf.value).lower()
        return ""
    finally:
        kernel32.CloseHandle(hp)


def is_jarvis_chat(title: str) -> bool:
    return title in ("Jarvis", "OpenJarvis") or title.startswith(
        ("Jarvis - ", "Jarvis and ", "OpenJarvis - ", "OpenJarvis and "))  # renamed 2026-11-29 or title == "Jarvis answer"


# Windows Jarvis must never work in (process names, lower case).
BLOCKED_APPS = {
    "cmd.exe": "a command window", "powershell.exe": "PowerShell", "pwsh.exe": "PowerShell",
    "powershell_ise.exe": "PowerShell", "windowsterminal.exe": "Windows Terminal", "wt.exe": "Windows Terminal",
    "openconsole.exe": "a command window", "conhost.exe": "a command window", "regedit.exe": "the Registry Editor",
    "mmc.exe": "a Windows management console", "taskmgr.exe": "Task Manager", "msconfig.exe": "System Configuration",
    "sechealthui.exe": "Windows Security", "securityhealthhost.exe": "Windows Security",
    "keepass.exe": "a password manager", "keepassxc.exe": "a password manager", "1password.exe": "a password manager",
    "bitwarden.exe": "a password manager", "dashlane.exe": "a password manager", "claude.exe": "the Claude app",
}
MESSAGING_APPS = ("whatsapp", "telegram", "discord", "slack", "teams", "messenger", "signal", "outlook", "olk.exe",
                  "thunderbird", "mail")
MESSAGING_TITLES = re.compile(r"whatsapp|telegram|discord|slack|microsoft teams|messenger|signal|gmail|outlook|"
                              r"inbox|compose|direct|instagram|chat", re.I)


def blocked_reason(h) -> str | None:
    if not h:
        return None
    proc = window_process(h)
    if proc in BLOCKED_APPS:
        return BLOCKED_APPS[proc]
    title, cls = window_title(h), window_class(h)
    if cls == "#32770" and title.strip().lower() == "run":
        return "the Run box"
    if "windows security" in title.lower() or "user account control" in title.lower():
        return "a Windows security window"
    return None


class Hands:
    """Jarvis's mouse and keyboard (SendInput, every event marked with MAGIC)."""

    VK = {"enter": 0x0D, "return": 0x0D, "tab": 0x09, "esc": 0x1B, "escape": 0x1B, "space": 0x20,
          "backspace": 0x08, "delete": 0x2E, "del": 0x2E, "insert": 0x2D, "home": 0x24, "end": 0x23,
          "pageup": 0x21, "pgup": 0x21, "pagedown": 0x22, "pgdn": 0x22, "left": 0x25, "up": 0x26,
          "right": 0x27, "down": 0x28, "ctrl": 0x11, "control": 0x11, "shift": 0x10, "alt": 0x12,
          "win": 0x5B, "windows": 0x5B, "cmd": 0x5B, "meta": 0x5B, "f5": 0x74, "f2": 0x71, "f3": 0x72,
          "f6": 0x75, "f11": 0x7A, "f4": 0x73, "menu": 0x5D, "apps": 0x5D}
    EXTENDED = {0x2E, 0x2D, 0x24, 0x23, 0x21, 0x22, 0x25, 0x26, 0x27, 0x28, 0x5B, 0x5D}

    def __init__(self) -> None:
        self.w, self.h = screen_size()

    def _send(self, *inputs: INPUT) -> None:
        arr = (INPUT * len(inputs))(*inputs)
        user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))

    def _mouse(self, flags: int, x: int | None = None, y: int | None = None, data: int = 0) -> INPUT:
        i = INPUT(type=0)
        if x is not None:
            i.mi.dx = int(round(x * 65535 / max(1, self.w - 1)))
            i.mi.dy = int(round(y * 65535 / max(1, self.h - 1)))
            flags |= 0x0001 | 0x8000                              # MOVE | ABSOLUTE
        i.mi.mouseData = data & 0xFFFFFFFF
        i.mi.dwFlags = flags
        i.mi.dwExtraInfo = MAGIC
        return i

    def cursor(self) -> tuple[int, int]:
        p = wt.POINT()
        user32.GetCursorPos(ctypes.byref(p))
        return p.x, p.y

    def glide(self, x: int, y: int, seconds: float = 0.28) -> None:
        """Move the pointer smoothly, so the user can follow where Jarvis is going."""
        x0, y0 = self.cursor()
        steps = max(6, int(seconds / 0.012))
        for k in range(1, steps + 1):
            t = k / steps
            e = t * t * (3 - 2 * t)
            self._send(self._mouse(0, round(x0 + (x - x0) * e), round(y0 + (y - y0) * e)))
            time.sleep(seconds / steps)

    def click(self, x: int, y: int, button: str = "left", double: bool = False) -> None:
        self.glide(x, y)
        down, up = (0x0008, 0x0010) if button == "right" else (0x0002, 0x0004)
        for n in range(2 if double else 1):
            self._send(self._mouse(down, x, y))
            time.sleep(0.04)
            self._send(self._mouse(up, x, y))
            if double and n == 0:
                time.sleep(0.07)

    def scroll(self, x: int, y: int, clicks: int) -> None:
        """clicks > 0 scrolls down."""
        self.glide(x, y, 0.15)
        for _ in range(abs(clicks)):
            self._send(self._mouse(0x0800, data=-120 if clicks > 0 else 120))
            time.sleep(0.03)

    def _key(self, vk: int, up: bool) -> INPUT:
        i = INPUT(type=1)
        i.ki.wVk = vk
        i.ki.dwFlags = (0x0002 if up else 0) | (0x0001 if vk in self.EXTENDED else 0)
        i.ki.dwExtraInfo = MAGIC
        return i

    def keys(self, combo: str) -> None:
        names = [k.strip().lower() for k in re.split(r"\s*\+\s*", combo.strip()) if k.strip()]
        vks = []
        for n in names:
            if n in self.VK:
                vks.append(self.VK[n])
            elif len(n) == 1 and n.isalnum():
                vks.append(ord(n.upper()))
            elif re.fullmatch(r"f([1-9]|1[0-2])", n):
                vks.append(0x6F + int(n[1:]))
            else:
                raise ValueError(f"unknown key '{n}'")
        for vk in vks:
            self._send(self._key(vk, False))
            time.sleep(0.02)
        for vk in reversed(vks):
            self._send(self._key(vk, True))
            time.sleep(0.02)

    def type_text(self, text: str, stop=None) -> None:
        for ch in text:
            if stop and stop():
                return
            units = ch.encode("utf-16-le")
            for k in range(0, len(units), 2):
                code = int.from_bytes(units[k:k + 2], "little")
                down, up = INPUT(type=1), INPUT(type=1)
                for i, flags in ((down, 0x0004), (up, 0x0004 | 0x0002)):     # UNICODE (| KEYUP)
                    i.ki.wScan = code
                    i.ki.dwFlags = flags
                    i.ki.dwExtraInfo = MAGIC
                self._send(down, up)
            time.sleep(0.012)


class Watch:
    """Notices the user taking back control: any real (not Jarvis's) key press, click, wheel turn
    or mouse movement, via low-level hooks on their own thread."""

    def __init__(self) -> None:
        self.took_over = threading.Event()
        self.reason = ""
        self.armed_at = time.time() + 0.8           # a key still held from asking doesn't count
        self._moved, self._since, self._last = 0.0, time.time(), None
        self._tid = 0
        self.ok = False
        self._ready = threading.Event()
        self._procs = (HOOKPROC(self._on_mouse), HOOKPROC(self._on_key))
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        self._ready.wait(3)

    def _user(self, why: str) -> None:
        if time.time() >= self.armed_at and not self.took_over.is_set():
            self.reason = why
            self.took_over.set()

    def _on_mouse(self, code, wparam, lparam):
        if code >= 0:
            info = MSLLHOOKSTRUCT.from_address(lparam)
            pt = (info.pt.x, info.pt.y)
            if info.dwExtraInfo == MAGIC:
                self._last = pt
            elif wparam == 0x0200:                    # WM_MOUSEMOVE
                if self._last is not None:
                    if time.time() - self._since > 1.5:
                        self._moved, self._since = 0.0, time.time()
                    self._moved += abs(pt[0] - self._last[0]) + abs(pt[1] - self._last[1])
                    if self._moved > 60:
                        self._user("you moved the mouse")
                self._last = pt
            elif wparam in (0x0201, 0x0204, 0x0207, 0x020A, 0x020E):   # buttons, wheel
                self._user("you clicked" if wparam != 0x020A else "you scrolled")
        return user32.CallNextHookEx(None, code, wparam, lparam)

    def _on_key(self, code, wparam, lparam):
        if code >= 0 and wparam in (0x0100, 0x0104):                 # WM_KEYDOWN, WM_SYSKEYDOWN
            info = KBDLLHOOKSTRUCT.from_address(lparam)
            if info.dwExtraInfo != MAGIC:
                self._user("you pressed Esc" if info.vkCode == 0x1B else "you pressed a key")
        return user32.CallNextHookEx(None, code, wparam, lparam)

    def _run(self) -> None:
        self._tid = kernel32.GetCurrentThreadId()
        mod = kernel32.GetModuleHandleW(None)
        hm = user32.SetWindowsHookExW(14, self._procs[0], mod, 0)        # WH_MOUSE_LL
        hk = user32.SetWindowsHookExW(13, self._procs[1], mod, 0)        # WH_KEYBOARD_LL
        self.ok = bool(hm and hk)
        if not hm or not hk:
            log(f"Couldn't watch the mouse/keyboard (error {ctypes.get_last_error()})")
        self._ready.set()
        msg = wt.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            pass
        for h in (hm, hk):
            if h:
                user32.UnhookWindowsHookEx(h)

    def close(self) -> None:
        if self._tid:
            user32.PostThreadMessageW(self._tid, 0x0012, 0, 0)            # WM_QUIT


# ---------------------------------------------------------------------------------------------
# Jarvis's on-screen look: frame round the screen, caption, pointing arrow. "Black and blue" since
# 2026-11-29 (the user's "match them" - like the chat and the voice bar); "Red and gold" 2026-11-24
# to 11-29 (backups\screen_operator.py.red-gold-2026-11-29), Midnight mono before that.
# (The names GOLD, IVORY... are kept from then; the colours are the blue ones.)
# ---------------------------------------------------------------------------------------------

DARK = (5, 9, 14)          # navy-black (#05090e): rims and the caption pill
GOLD = (76, 195, 255)      # #4cc3ff (the chat's accent): frame glow, rings, arrow, the "in control" dot
RIM = (58, 150, 214)       # blue pill outline
IVORY = (234, 244, 255)    # caption text
HINT = (142, 165, 188)     # caption hint text
TIP = (205, 240, 255)      # the arrow head's bright centre and the target dot


class Layer:
    """A click-through, always-on-top window showing an RGBA picture with real transparency
    (UpdateLayeredWindow) that screenshots - including Jarvis's own - don't see."""

    def __init__(self, tk_root, w: int, h: int) -> None:
        import tkinter as tk

        self.top = tk.Toplevel(tk_root)
        self.top.withdraw()                    # never shown by Tk: it would take the keyboard focus
        self.top.overrideredirect(True)
        self.top.geometry(f"{w}x{h}+-32000+-32000")
        self.top.update_idletasks()
        self.hwnd = user32.GetParent(self.top.winfo_id()) or self.top.winfo_id()
        # LAYERED | TRANSPARENT (clicks go through) | TOOLWINDOW | NOACTIVATE
        user32.SetWindowLongW(self.hwnd, -20, user32.GetWindowLongW(self.hwnd, -20)
                              | 0x80000 | 0x20 | 0x80 | 0x08000000)
        user32.SetWindowDisplayAffinity(self.hwnd, 0x11)                    # WDA_EXCLUDEFROMCAPTURE
        # always on top, shown without activating (SWP_NOMOVE|NOSIZE|NOACTIVATE|SHOWWINDOW)
        user32.SetWindowPos(self.hwnd, wt.HWND(-1), 0, 0, 0, 0, 0x2 | 0x1 | 0x10 | 0x40)
        u32, gdi = ctypes.WinDLL("user32"), ctypes.WinDLL("gdi32")
        Hn = ctypes.c_void_p
        u32.GetDC.argtypes, u32.GetDC.restype = [Hn], Hn
        u32.UpdateLayeredWindow.argtypes = [Hn, Hn, ctypes.c_void_p, ctypes.c_void_p, Hn, ctypes.c_void_p,
                                            wt.DWORD, ctypes.c_void_p, wt.DWORD]
        u32.UpdateLayeredWindow.restype = wt.BOOL
        gdi.CreateCompatibleDC.argtypes, gdi.CreateCompatibleDC.restype = [Hn], Hn
        gdi.CreateDIBSection.argtypes = [Hn, ctypes.c_void_p, wt.UINT, ctypes.POINTER(ctypes.c_void_p), Hn, wt.DWORD]
        gdi.CreateDIBSection.restype = Hn
        gdi.SelectObject.argtypes, gdi.SelectObject.restype = [Hn, Hn], Hn

        class BITMAPINFOHEADER(ctypes.Structure):
            _fields_ = [("biSize", wt.DWORD), ("biWidth", wt.LONG), ("biHeight", wt.LONG),
                        ("biPlanes", wt.WORD), ("biBitCount", wt.WORD), ("biCompression", wt.DWORD),
                        ("biSizeImage", wt.DWORD), ("biXPelsPerMeter", wt.LONG),
                        ("biYPelsPerMeter", wt.LONG), ("biClrUsed", wt.DWORD), ("biClrImportant", wt.DWORD)]

        bmi = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
        self.u32 = u32
        self.screen = u32.GetDC(None)
        self.mem = gdi.CreateCompatibleDC(self.screen)
        self.bits = ctypes.c_void_p()
        self.bmp = gdi.CreateDIBSection(self.mem, ctypes.byref(bmi), 0, ctypes.byref(self.bits), None, 0)
        gdi.SelectObject(self.mem, self.bmp)
        self.w, self.h = w, h
        self.blend = (ctypes.c_ubyte * 4)(0, 0, 255, 1)
        self.size, self.src = wt.SIZE(w, h), wt.POINT(0, 0)

    def show(self, rgba, x: int, y: int) -> None:
        """rgba: PIL RGBA image of exactly w x h."""
        import numpy as np

        a = np.asarray(rgba, dtype=np.uint16)
        alpha = a[..., 3:4]
        bgra = np.concatenate([(a[..., 2::-1] * alpha // 255), alpha], axis=-1).astype(np.uint8)
        ctypes.memmove(self.bits, bgra.tobytes(), self.w * self.h * 4)
        pt = wt.POINT(x, y)
        self.u32.UpdateLayeredWindow(self.hwnd, self.screen, ctypes.byref(pt), ctypes.byref(self.size), self.mem,
                                     ctypes.byref(self.src), 0, ctypes.byref(self.blend), 2)

    def hide(self) -> None:
        from PIL import Image

        self.show(Image.new("RGBA", (self.w, self.h)), -32000, -32000)


def _font(size: int, bold: bool = False):
    from PIL import ImageFont

    for name in (("segoeuib.ttf", "seguisb.ttf") if bold else ("segoeui.ttf",)) + ("arial.ttf",):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


class Overlay:
    """Runs the Tk loop on the main thread; other threads send it commands through a queue."""

    def __init__(self) -> None:
        import tkinter as tk

        self.root = tk.Tk()
        self.root.withdraw()
        self.q: queue.Queue = queue.Queue()
        self.W, self.H = screen_size()
        self.scale = max(1.0, user32.GetDpiForSystem() / 96.0) if hasattr(user32, "GetDpiForSystem") else 1.0
        s = self.scale
        work = wt.RECT()
        if not user32.SystemParametersInfoW(0x30, 0, ctypes.byref(work), 0):     # SPI_GETWORKAREA
            work = wt.RECT(0, 0, self.W, self.H)
        self.work_bottom = work.bottom
        t = int(14 * s)
        self.strips = [(Layer(self.root, self.W, t), 0, 0, "top"), (Layer(self.root, self.W, t), 0, self.H - t, "bottom"),
                       (Layer(self.root, t, self.H), 0, 0, "left"), (Layer(self.root, t, self.H), self.W - t, 0, "right")]
        self.thick = t
        self.cap_w, self.cap_h = int(min(980 * s, self.W - 40)), int(64 * s)
        self.caption = Layer(self.root, self.cap_w, self.cap_h)
        self.ptr_size = int(240 * s)
        self.pointer = Layer(self.root, self.ptr_size, self.ptr_size)
        self.frame_on = False
        self.phase = 0.0
        self.ticks = 0
        self.point_at = None          # (x, y, until, label)
        self.caption_text = ""
        self.closed = False
        self.root.after(30, self._tick)

    # -- commands (thread-safe) --
    def frame(self, on: bool) -> None:
        self.q.put(("frame", on))

    def say(self, text: str) -> None:
        self.q.put(("caption", text))

    def point(self, x: int, y: int, seconds: float, label: str = "") -> None:
        self.q.put(("point", (x, y, time.time() + seconds, label)))

    def close(self) -> None:
        self.q.put(("close", None))

    # -- drawing --
    def _strip_image(self, w: int, h: int, side: str, glow: float):
        import numpy as np
        from PIL import Image

        t = self.thick
        d = np.arange(t, dtype=np.float32)
        # A thin dark line at the very edge (shows on light pages), then a gold glow fading
        # inwards (shows on dark ones): visible on any background.
        dark = max(3, round(3 * self.scale))
        glow_a = np.exp(-(d - dark) / (t * 0.3)) * (0.55 + 0.45 * glow)
        glow_a[:dark] = 0.0
        line_a = np.zeros(t, np.float32)
        line_a[:dark] = 0.85
        if side in ("bottom", "right"):
            glow_a, line_a = glow_a[::-1], line_a[::-1]
        a1 = np.clip(glow_a + line_a, 0, 1)
        shade = np.where(line_a[:, None] > 0, np.array(DARK, np.float32), np.array(GOLD, np.float32))  # (t, 3)
        if side in ("top", "bottom"):
            alpha = np.repeat(a1[:, None], w, axis=1)
            rgb = np.repeat(shade[:, None, :], w, axis=1)
        else:
            alpha = np.repeat(a1[None, :], h, axis=0)
            rgb = np.repeat(shade[None, :, :], h, axis=0)
        a = (alpha * 235).astype(np.uint8)
        return Image.fromarray(np.dstack([rgb.astype(np.uint8), a]), "RGBA")

    def _caption_image(self, text: str):
        from PIL import Image, ImageDraw

        s = self.scale
        im = Image.new("RGBA", (self.cap_w, self.cap_h))
        d = ImageDraw.Draw(im)
        f = _font(int(17 * s))
        small = _font(int(12 * s))
        hint = "Esc or move the mouse to take over"
        tw = d.textlength(text, font=f)
        while tw > self.cap_w - 120 * s and len(text) > 8:
            text = text[:-2].rstrip() + "…"
            tw = d.textlength(text, font=f)
        hw = d.textlength(hint, font=small)
        w = int(max(tw, hw) + 76 * s)
        x0 = (self.cap_w - w) // 2
        d.rounded_rectangle((x0, 2, x0 + w, self.cap_h - 3), radius=int(16 * s), fill=DARK + (236,),
                            outline=RIM + (255,), width=max(1, int(s)))
        cx, cy = x0 + int(26 * s), self.cap_h // 2
        r = int(7 * s)
        d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=GOLD + (255,))        # "Jarvis is in control" dot
        d.text((x0 + int(46 * s), int(9 * s)), text, font=f, fill=IVORY + (255,))
        d.text((x0 + int(46 * s), int(37 * s)), hint, font=small, fill=HINT + (255,))
        return im

    def _pointer_image(self, phase: float, sx: int, sy: int):
        """Pulsing rings on the target and an arrow pointing at it; (sx, sy) = the side the
        arrow comes from (+1 = right/below), chosen so it stays on the screen."""
        from PIL import Image, ImageDraw, ImageFilter

        n = self.ptr_size
        s = self.scale
        c = n // 2
        im = Image.new("RGBA", (n, n))
        d = ImageDraw.Draw(im)
        lw = max(2, int(3 * s))
        for k in range(2):                       # gold rings with a dark rim: visible on any page
            p = (phase + k * 0.5) % 1.0
            r = int((14 + 46 * p) * s)
            a = int(230 * (1 - p))
            d.ellipse((c - r - lw, c - r - lw, c + r + lw, c + r + lw), outline=DARK + (int(a * 0.8),),
                      width=lw * 3)
            d.ellipse((c - r, c - r, c + r, c + r), outline=GOLD + (a,), width=lw)
        d.ellipse((c - 8 * s, c - 8 * s, c + 8 * s, c + 8 * s), fill=DARK + (230,))
        d.ellipse((c - 5 * s, c - 5 * s, c + 5 * s, c + 5 * s), fill=TIP + (255,))
        bob = (math.sin(phase * 2 * math.pi) + 1) * 5 * s        # the arrow nudges towards the target
        tip = (c + sx * (16 * s + bob), c + sy * (16 * s + bob))
        L = 62 * s
        ux, uy = sx / math.sqrt(2), sy / math.sqrt(2)
        head = [tip, (tip[0] + sx * 26 * s, tip[1] + sy * 6 * s), (tip[0] + sx * 6 * s, tip[1] + sy * 26 * s)]
        tail0 = (tip[0] + 14 * s * ux, tip[1] + 14 * s * uy)
        tail1 = (tip[0] + L * ux, tip[1] + L * uy)
        shadow = Image.new("RGBA", (n, n))
        sd = ImageDraw.Draw(shadow)
        sd.polygon([(x + 2 * s, y + 3 * s) for x, y in head], fill=(0, 0, 0, 170))
        sd.line([(tail0[0] + 2 * s, tail0[1] + 3 * s), (tail1[0] + 2 * s, tail1[1] + 3 * s)], fill=(0, 0, 0, 170),
                width=int(9 * s))
        shadow = shadow.filter(ImageFilter.GaussianBlur(3 * s))
        im = Image.alpha_composite(shadow, im)
        d = ImageDraw.Draw(im)
        d.line([tail0, tail1], fill=DARK + (255,), width=int(12 * s))              # dark rim first
        d.polygon(head, fill=DARK + (255,), outline=DARK + (255,), width=max(2, int(3 * s)))
        d.line([tail0, tail1], fill=GOLD + (255,), width=int(7 * s))
        cx_, cy_ = sum(p[0] for p in head) / 3, sum(p[1] for p in head) / 3
        inner = [(cx_ + (px - cx_) * 0.78, cy_ + (py - cy_) * 0.78) for px, py in head]
        d.polygon(inner, fill=GOLD + (255,))
        return im

    def _tick(self) -> None:
        try:
            while True:
                kind, val = self.q.get_nowait()
                if kind == "frame":
                    self.frame_on = bool(val)
                    if not val:
                        for lay, *_ in self.strips:
                            lay.hide()
                elif kind == "caption":            # like subtitles, just above the taskbar
                    self.caption_text = val or ""
                    if self.caption_text:
                        self.caption.show(self._caption_image(self.caption_text), (self.W - self.cap_w) // 2,
                                          self.work_bottom - self.cap_h - int(22 * self.scale))
                    else:
                        self.caption.hide()
                elif kind == "point":
                    self.point_at = val
                elif kind == "close":
                    self.closed = True
                    self.root.destroy()
                    return
        except queue.Empty:
            pass
        self.phase = (self.phase + 0.045) % 1.0
        self.ticks += 1
        if self.frame_on and self.ticks % 3 == 0:          # the frame breathes slowly
            glow = (math.sin(self.phase * 2 * math.pi) + 1) / 2
            for lay, x, y, side in self.strips:
                lay.show(self._strip_image(lay.w, lay.h, side, glow), x, y)
        if self.point_at:
            x, y, until, _label = self.point_at
            if time.time() > until:
                self.point_at = None
                self.pointer.hide()
            else:
                room = self.ptr_size * 0.6
                sx = 1 if x < self.W - room else -1
                sy = 1 if y < self.H - room else -1
                self.pointer.show(self._pointer_image(self.phase, sx, sy), int(x - self.ptr_size / 2),
                                  int(y - self.ptr_size / 2))
        self.root.after(40, self._tick)

    def run(self) -> None:
        self.root.mainloop()


# ---------------------------------------------------------------------------------------------
# voice: narration through Jarvis's own speaking voice (the server's /v1/speech/synthesize)
# ---------------------------------------------------------------------------------------------

class Narrator:
    def __init__(self) -> None:
        self.q: queue.Queue = queue.Queue()
        self.busy_until = 0.0
        self.quiet = threading.Event()
        threading.Thread(target=self._run, daemon=True).start()

    def say(self, text: str) -> None:
        if text:
            self.q.put(text)

    def _run(self) -> None:
        import winsound

        while True:
            text = self.q.get()
            while not self.q.empty():             # running behind: skip to the newest line
                text = self.q.get_nowait()
            if self.quiet.is_set():
                continue
            try:
                req = urllib.request.Request(API + "/v1/speech/synthesize", method="POST",
                                             data=json.dumps({"text": text}).encode("utf-8"),
                                             headers={"Content-Type": "application/json"})
                with urllib.request.urlopen(req, timeout=60) as r:
                    wav = r.read()
                fd, path = tempfile.mkstemp(suffix=".wav", prefix="jarvis-say-")
                with os.fdopen(fd, "wb") as f:
                    f.write(wav)
                secs = wav_seconds(wav)
                if self.quiet.is_set():
                    os.unlink(path)
                    continue
                winsound.PlaySound(path, winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
                self.busy_until = time.time() + secs
                while time.time() < self.busy_until and not self.quiet.is_set():
                    time.sleep(0.05)
                if self.quiet.is_set():
                    winsound.PlaySound(None, 0)
                time.sleep(0.1)
                try:
                    os.unlink(path)
                except OSError:
                    pass
            except Exception as exc:  # noqa: BLE001 - narration is a nice-to-have
                log(f"Narration failed: {exc.__class__.__name__}")

    def silence(self) -> None:
        import winsound

        self.quiet.set()
        winsound.PlaySound(None, 0)

    def wait(self, limit: float = 10.0) -> None:
        end = time.time() + limit
        time.sleep(0.3)
        while time.time() < end and (not self.q.empty() or time.time() < self.busy_until):
            time.sleep(0.1)


def wav_seconds(wav: bytes) -> float:
    try:
        import wave

        with wave.open(io.BytesIO(wav)) as w:
            return w.getnframes() / float(w.getframerate())
    except Exception:  # noqa: BLE001 - e.g. float WAV: estimate from the size
        return max(1.0, len(wav) / 96000)


# ---------------------------------------------------------------------------------------------
# eyes: screenshots and finding things
# ---------------------------------------------------------------------------------------------

def grab():
    from PIL import ImageGrab

    return ImageGrab.grab().convert("RGB")         # primary screen; Jarvis's own layers are excluded


def to_jpeg(im, width: int = 1600, quality: int = 78) -> bytes:
    x = im.copy()
    if x.width > width:
        x = x.resize((width, round(x.height * width / x.width)))
    buf = io.BytesIO()
    x.save(buf, "JPEG", quality=quality)
    return buf.getvalue()


def locate(im, what: str) -> tuple[int, int] | None:
    """Ask the fast model where `what` is; returns screen pixels, or None if it isn't there."""
    prompt = (f"This is a screenshot of a Windows PC screen. Find {what}. Reply with only JSON like "
              "{\"x\": 512, \"y\": 288}: the centre of that element, with x and y in thousandths of the image "
              "width and height (0-1000). If it is not on the screen, reply {\"x\": -1, \"y\": -1}.")
    try:
        out = first_json(ask_vision(POINT_MODEL, to_jpeg(im), prompt, max_tokens=80, timeout=40)) or {}
        x, y = float(out.get("x", -1)), float(out.get("y", -1))
    except Exception as exc:  # noqa: BLE001
        log(f"Pointing model failed: {exc.__class__.__name__}")
        return None
    if not (0 <= x <= 1000 and 0 <= y <= 1000):
        return None
    return round(x * im.width / 1000), round(y * im.height / 1000)


def pick_between(im, what: str, a: tuple[int, int], b: tuple[int, int]) -> tuple[int, int] | None:
    """The two models disagree: mark both spots and let the big model choose."""
    from PIL import ImageDraw

    x = im.copy()
    d = ImageDraw.Draw(x)
    r = max(14, im.width // 90)
    for n, (px, py) in ((1, a), (2, b)):
        d.ellipse((px - r, py - r, px + r, py + r), outline=(255, 0, 0), width=max(3, r // 4))
        d.text((px + r + 4, py - r), str(n), fill=(255, 0, 0), font=_font(max(18, r * 2), True))
    prompt = (f"Two red circles, numbered 1 and 2, mark two places on this screenshot. Which one is on {what}? "
              "Reply with only JSON like {\"pick\": 1}. Use 0 if neither is.")
    try:
        out = first_json(ask_vision(SMART_MODEL, to_jpeg(x), prompt, max_tokens=40)) or {}
        k = int(out.get("pick", 0))
    except Exception:  # noqa: BLE001
        return a
    return {1: a, 2: b}.get(k)


def find(im, what: str, guess: tuple[int, int] | None) -> tuple[int, int] | None:
    """Best screen position of `what`, from the planner's guess and the pointing model."""
    spot = locate(im, what)
    if guess is None:
        return spot
    if spot is None:
        return guess
    near = math.dist(spot, guess) <= max(40, im.width * 0.035)
    if near:
        return spot                      # agree: the pointing model is the more precise of the two
    return pick_between(im, what, guess, spot)


# ---------------------------------------------------------------------------------------------
# safety checks
# ---------------------------------------------------------------------------------------------

FINAL_WORDS = re.compile(
    r"\b(publish(ed|ing)?|post(ing)?|send(ing)?|sent|submit(ting)?|pay(ment|ing)?|purchase|buy(ing)?|"
    r"order(ing)?|check ?out|checkout|book(ing)? now|place order|confirm( and pay| payment| order| booking| purchase)?|"
    r"transfer|donate|delete|remove account|uninstall|sign ?out|log ?out|unsubscribe|deactivate|"
    r"accept( all)?|agree|i agree|launch|go live|share now|reply all|forward)\b", re.I)
SAFE_WORDS = re.compile(r"\b(create|new|draft|save draft|preview|add|edit|start|compose|write|draft)\b", re.I)
SECRET_WORDS = re.compile(r"password|passcode|\bpin\b|otp|one[- ]time|verification code|2fa|cvv|cvc|card number|"
                          r"account number|ifsc|routing|upi pin|security code|aadhaar|pan number|ssn", re.I)


def label_of(target: str) -> str:
    q = re.findall(r"[\"“'‘]([^\"”'’]{1,60})[\"”'’]", target or "")
    return q[0] if q else (target or "")


def is_final_click(target: str) -> bool:
    lab = label_of(target)
    if not FINAL_WORDS.search(lab):
        return False
    # "Create post", "New message", "Save draft" open or keep things; they don't send anything
    if SAFE_WORDS.search(lab) and not re.search(r"\b(publish|send|pay|buy|order|submit|delete)\b", lab, re.I):
        return False
    return True


def looks_secret(text: str) -> bool:
    """A card or bank account number (short codes like OTPs are caught by the box's name)."""
    digits = re.sub(r"[\s-]", "", text or "")
    return bool(re.fullmatch(r"\d{12,19}", digits))


def blocked_keys(combo: str, h) -> str | None:
    c = combo.lower().replace(" ", "")
    parts = set(re.split(r"\+", c))
    if parts & {"win", "windows", "cmd", "meta"}:
        return "Windows-key shortcuts"
    if parts >= {"alt", "f4"}:
        return "closing windows with Alt+F4"
    if parts >= {"shift", "delete"} or parts >= {"shift", "del"}:
        return "permanent delete"
    if parts & {"delete", "del"} and window_process(h) == "explorer.exe":
        return "deleting files"
    if parts & {"enter", "return"}:
        proc, title = window_process(h), window_title(h)
        if any(m in proc for m in MESSAGING_APPS) or MESSAGING_TITLES.search(title):
            return "pressing Enter in a chat or email (it would send it)"
    return None


# ---------------------------------------------------------------------------------------------
# the operator
# ---------------------------------------------------------------------------------------------

PLAN_PROMPT = """You are Jarvis, using the user's Windows PC for them with the mouse and keyboard.
THE USER'S TASK: {task}

The screenshot is their whole screen right now. (Jarvis's own frame and caption are not in it. A small dark bar at the bottom centre may be the Jarvis voice bar: ignore it.)
{history}
Decide the ONE next action. Reply with only a JSON object, no other text:
{{"say": "...", "action": "...", "target": "...", "x": 0, "y": 0, "text": "", "replace": false, "keys": "", "direction": "down", "amount": 3, "final": false, "summary": ""}}

action is one of:
- "click", "double_click", "right_click": target = the element, described so it can be found again: its visible text in double quotes and/or its icon, and where it is (e.g. 'the blue "Create" button at the top left'). x, y = its centre in thousandths (0-1000) of the screenshot width and height.
- "type": type text into the box at target (Jarvis clicks it first; name the box by its label and position, e.g. 'the "Daily budget" box in the middle', not by the text inside it). "replace": true clears what is there first. Never include Enter; use a separate "key" action for that.
- "key": keys like "enter", "tab", "esc", "ctrl+a", "pagedown", "alt+left".
- "scroll": direction "down" or "up", amount 1-10 (3 is about a third of a page), at target (or the middle of the screen if target is empty).
- "wait": the screen is still loading.
- "done": the task is finished, OR the next step is one only the user may do (see the rules). summary = one or two sentences, said to the user: what you did and what is left for them, e.g. which button they should press.
- "give_up": you can't do it (not possible, keeps failing, or you need information you don't have). summary = why, or the question to ask the user.

Rules:
- "say": what you're doing right now, out loud, in the calm voice of a British butler: present tense, at most 10 words, e.g. "Opening the campaign settings." or "Scrolling down to find the budget."{sir}
- NEVER click or press anything that sends, posts, publishes, shares, pays, buys, orders, books, transfers money, deletes, uninstalls, signs out, subscribes, accepts terms or submits a form to someone. Do everything up to that point, then use "done" and tell the user which button to press. If the next action would do any of these, set "final": true and use "done" instead.
- Cookie or consent pop-ups: choose the option that refuses or limits them ("Reject all", "Necessary only"), never "Accept".
- Never type passwords, PINs, one-time codes or card or bank numbers: stop with "done" and ask the user to type them.
- Don't change Windows security, privacy, account or update settings.
- Use only details from the task and the screen; don't invent names, amounts or text. If something essential is missing, use "give_up" and ask for it.
- If your last action didn't change anything, don't repeat it: try another way (scroll, a different element, a keyboard shortcut).
- Prefer the most direct route. Don't close windows or switch apps unless the task needs it."""


class Operator:
    def __init__(self, overlay: Overlay | None, request: dict) -> None:
        self.ov = overlay
        self.req = request
        self.hands = Hands()
        self.voice = Narrator()
        self.watch: Watch | None = None
        self.log_lines: list[str] = []
        self.result: dict = {}
        self.chat_hidden = []

    # -- shared --
    def stopped(self) -> str | None:
        if self.watch and self.watch.took_over.is_set():
            return self.watch.reason or "you took over"
        if OPERATOR_STOP.exists():
            return "you said stop"
        return None

    def narrate(self, text: str) -> None:
        text = (text or "").strip()
        if not text:
            return
        if len(text.split()) > 14:                   # keep the running commentary short
            text = re.split(r"(?<=[.!?])\s+|,\s+so\s+|;\s*", text)[0].strip()
        self.log_lines.append(text)
        log("Say: " + text)
        if self.ov:
            self.ov.say(text)
        self.voice.say(text)

    def hide_jarvis_chat(self) -> None:
        """If the request came from the Jarvis chat window (it's in front), get it out of the way."""
        fg = user32.GetForegroundWindow()
        if fg and is_jarvis_chat(window_title(fg)):
            user32.ShowWindow(fg, 6)                     # SW_MINIMIZE
            self.chat_hidden.append(fg)
            time.sleep(0.6)

    def settle(self, before) -> bool:
        """Wait until the screen stops changing (max ~3 s). True if it changed at all."""
        import numpy as np

        def tiny(im):
            return np.asarray(im.convert("L").resize((320, 180)), dtype=np.int16)

        ref = tiny(before)
        time.sleep(0.5)
        last, changed = None, False
        for _ in range(12):
            if self.stopped():
                break
            cur = tiny(grab())
            # a few clearly different pixels count: in the live test (2026-11-23) a radio button
            # being selected was missed by an average-difference check
            if np.count_nonzero(np.abs(cur - ref) > 24) >= 3:
                changed = True
            if last is not None and np.abs(cur - last).mean() < 0.4:
                break
            last = cur
            time.sleep(0.25)
        return changed

    # -- point mode --
    def point(self) -> dict:
        what = (self.req.get("what") or "").strip()
        if not what:
            return {"found": False, "say": "Tell me what you'd like me to find on the screen."}
        self.hide_jarvis_chat()               # asked from the chat window: show what's behind it
        im = grab()
        prompt = (
            "This is a screenshot of the user's Windows PC screen (ignore the small dark Jarvis voice bar at the "
            f"bottom centre, if any). The user asked where to find: {what}\n"
            "Find the ONE element they should click first (if it takes several steps, the first one). Reply with "
            "only JSON: {\"found\": true, \"target\": \"<that element, with its visible text in double quotes "
            "and/or its icon, and where it is>\", \"x\": 0, \"y\": 0, \"say\": \"<one or two short spoken "
            "sentences telling the user what it is and where, and what to do next, e.g. 'The plus icon in the left "
            "sidebar. Click it and choose Reel.'>\"}. x, y = its centre in thousandths (0-1000) of the image width "
            "and height. If it isn't on the screen, reply {\"found\": false, \"say\": \"<where they might find it "
            "instead, briefly>\"}." + (" You may call the user \"sir\" now and then." if uses_sir() else ""))
        try:
            plan = first_json(ask_vision(SMART_MODEL, to_jpeg(im), prompt, max_tokens=300)) or {}
        except Exception as exc:  # noqa: BLE001
            return {"found": False, "say": f"I couldn't look at the screen just now ({exc.__class__.__name__})."}
        if not plan.get("found"):
            return {"found": False, "say": plan.get("say") or "I can't see that on the screen right now."}
        guess = None
        try:
            gx, gy = float(plan["x"]), float(plan["y"])
            if 0 < gx <= 1000 and 0 < gy <= 1000:
                guess = (round(gx * im.width / 1000), round(gy * im.height / 1000))
        except (KeyError, TypeError, ValueError):
            pass
        spot = find(im, plan.get("target") or what, guess)
        if spot is None:
            return {"found": False, "say": plan.get("say") or "I can't see that on the screen right now."}
        log(f"Pointing at {(plan.get('target') or what)[:80]} at {spot[0]},{spot[1]}")
        return {"found": True, "say": plan.get("say") or "", "target": plan.get("target") or what,
                "x": spot[0], "y": spot[1]}

    # -- operate mode --
    def operate(self) -> dict:
        task = (self.req.get("task") or "").strip()
        if not task:
            return {"status": "error", "summary": "No task was given."}
        sir = (" You may call the user \"sir\" now and then (not every time)." if uses_sir() else "")
        start = time.time()
        history: list[str] = []
        dead: list[tuple[int, int]] = []          # spots where a click changed nothing
        status, summary, steps, same, bad_answers = "gave_up", "", 0, 0, 0
        self.watch = Watch()
        DATA.mkdir(parents=True, exist_ok=True)
        try:
            OPERATOR_STOP.unlink(missing_ok=True)
        except OSError:
            pass
        OPERATOR_FLAG.write_text(json.dumps({"pid": os.getpid(), "since": time.time()}), encoding="utf-8")
        try:
            # The voice bar sees the flag, steps aside and hands the keyboard focus back to the app
            # the user was in; don't start typing into the bar itself.
            for _ in range(20):
                fg = user32.GetForegroundWindow()
                if not (window_class(fg) == "TkTopLevel" and window_process(fg) in ("python.exe", "pythonw.exe")):
                    break
                time.sleep(0.1)
            self.hide_jarvis_chat()
            if not self.watch.ok:
                log("Warning: couldn't watch the mouse and keyboard; Esc may not stop Jarvis")
            if self.ov:
                self.ov.frame(True)
            self.narrate(self.req.get("opening") or "Taking over the screen now.")
            while True:
                why = self.stopped()
                if why:
                    status, summary = "stopped_by_user", f"Stopped because {why}."
                    break
                if steps >= MAX_STEPS or time.time() - start > MAX_SECONDS:
                    status = "gave_up"
                    summary = "I ran out of time for this task, so I stopped here."
                    break
                fg = user32.GetForegroundWindow()
                bad = blocked_reason(fg)
                if bad:
                    status, summary = "refused", f"I don't work in {bad}, so I stopped. You can carry on from here."
                    break
                im = grab()
                hist = ""
                if history:
                    hist = "\nWhat you've done so far (oldest first):\n" + "\n".join(history[-12:]) + "\n"
                prompt = PLAN_PROMPT.format(task=task, history=hist, sir=sir)
                jpeg = to_jpeg(im)
                model = SMART_MODEL if (same or bad_answers) else PLAN_MODEL      # stuck: think harder
                t_plan = time.time()
                try:
                    plan = first_json(ask_vision(model, jpeg, prompt, max_tokens=500)) or {}
                    first = str(plan.get("action", "")).lower()
                    # The fast model is fine for finding the way, but in a test it once typed a
                    # field's old value instead of the one asked for: what gets typed, and giving
                    # up, are decided by the big model.
                    if model == PLAN_MODEL and first in ("give_up", "type"):
                        log(f"Fast planner chose {first}; checking with the big model")
                        model = SMART_MODEL
                        plan = first_json(ask_vision(SMART_MODEL, jpeg, prompt, max_tokens=500)) or plan
                    log(f"Planned in {time.time() - t_plan:.1f} s ({'big' if model == SMART_MODEL else 'fast'} model)")
                except Exception as exc:  # noqa: BLE001
                    status = "error"
                    summary = f"I lost my connection to the vision service ({exc.__class__.__name__}), so I stopped."
                    break
                if self.stopped():
                    continue
                act = str(plan.get("action") or "").lower().strip()
                target = str(plan.get("target") or "").strip()
                say = str(plan.get("say") or "").strip()
                steps += 1
                log(f"Step {steps}: {act} | {target[:80]}")
                if not act:
                    bad_answers += 1
                    history.append(f"{steps}. (no valid answer)")
                    if bad_answers >= 3:
                        status, summary = "error", "The vision service kept giving unusable answers, so I stopped."
                        break
                    continue
                bad_answers = 0
                if act in ("done", "give_up"):
                    status = "done" if act == "done" else "gave_up"
                    summary = str(plan.get("summary") or say or "").strip()
                    break
                if plan.get("final") or (act in ("click", "double_click") and is_final_click(target)):
                    status = "handed_over"
                    summary = (str(plan.get("summary") or "").strip()
                               or f"Everything is ready. The last step is yours: press {label_of(target) or 'the final button'} when you're happy with it.")
                    break
                if act == "type" and (SECRET_WORDS.search(target) or looks_secret(str(plan.get("text") or ""))):
                    status = "handed_over"
                    summary = "This needs a password, code or card detail, which I never type. Please type it yourself."
                    break
                if act == "key":
                    no = blocked_keys(str(plan.get("keys") or ""), fg)
                    if no:
                        if "Enter" in no:
                            status, summary = "handed_over", "It's ready. Press Enter yourself to send it."
                        else:
                            history.append(f"{steps}. tried {plan.get('keys')} - not allowed ({no}); do it another way")
                            continue
                        break
                self.narrate(say)
                guess = None
                try:
                    gx, gy = float(plan["x"]), float(plan["y"])
                    if 0 < gx <= 1000 and 0 < gy <= 1000:          # (0, 0) = left at the template's value
                        guess = (round(gx * im.width / 1000), round(gy * im.height / 1000))
                except (KeyError, TypeError, ValueError):
                    pass
                note = ""
                spot_used = None
                try:
                    if act == "type" and not target:                # into whatever has the focus already
                        if plan.get("replace"):
                            self.hands.keys("ctrl+a")
                            time.sleep(0.05)
                        text = re.sub(r"[\r\n]+", " ", str(plan.get("text") or ""))
                        self.hands.type_text(text, stop=lambda: bool(self.stopped()))
                        note = f"typed {text[:60]!r}"
                    elif act in ("click", "double_click", "right_click", "type") and target:
                        t_find = time.time()
                        spot = find(im, f"{target} (a text box to type in)" if act == "type" else target, guess)
                        log(f"Found it in {time.time() - t_find:.1f} s")
                        if spot is None:
                            history.append(f"{steps}. {act} {target!r}: couldn't find it on the screen")
                            continue
                        if self.stopped():
                            continue
                        tries = sum(1 for d in dead if math.dist(d, spot) < 25)
                        if tries >= 2:                # the model keeps clicking something that does nothing
                            history.append(f"{steps}. BLOCKED: you already tried {target!r} twice and nothing happened. "
                                           "Don't try it again: do something else, or finish with done/give_up.")
                            continue
                        if act == "type":
                            self.hands.click(*spot)
                            time.sleep(0.25)
                            if plan.get("replace"):
                                self.hands.keys("ctrl+a")
                                time.sleep(0.05)
                            text = re.sub(r"[\r\n]+", " ", str(plan.get("text") or ""))
                            self.hands.type_text(text, stop=lambda: bool(self.stopped()))
                            note = f"typed {text[:60]!r} into {target}"
                        else:
                            self.hands.click(*spot, button="right" if act == "right_click" else "left",
                                             double=act == "double_click")
                            note = f"{act.replace('_', ' ')} on {target}"
                        spot_used = spot
                    elif act == "key":
                        self.hands.keys(str(plan.get("keys") or ""))
                        note = f"pressed {plan.get('keys')}"
                    elif act == "scroll":
                        amount = max(1, min(10, int(plan.get("amount") or 3)))
                        down = str(plan.get("direction") or "down").lower() != "up"
                        spot = guess or (im.width // 2, im.height // 2)
                        self.hands.scroll(spot[0], spot[1], amount * 3 * (1 if down else -1))
                        note = f"scrolled {'down' if down else 'up'} {amount}"
                    elif act == "wait":
                        time.sleep(1.5)
                        note = "waited for the screen"
                    else:
                        history.append(f"{steps}. unknown action {act!r}")
                        continue
                except ValueError as exc:
                    history.append(f"{steps}. {act}: {exc}")
                    continue
                changed = self.settle(im)
                same = 0 if changed else same + 1
                if not changed and spot_used is not None:
                    dead.append(spot_used)
                history.append(f"{steps}. {say} -> {note} -> {'the screen changed' if changed else 'NOTHING CHANGED on the screen'}")
                if same >= 4:
                    status, summary = "gave_up", "I'm stuck: nothing I try changes the screen, so I stopped."
                    break
        finally:
            why = self.stopped()
            if self.ov:
                self.ov.frame(False)
            if why:
                self.voice.silence()
                status = "stopped_by_user"
                summary = summary if summary.startswith("Stopped") else f"Stopped because {why}."
                self.voice.quiet.clear()
                self.voice.say("Stopping. It's all yours" + (", sir." if uses_sir() else "."))
                self.voice.wait(4)
            else:
                self.voice.wait(6)
            if self.ov:
                self.ov.say("")
            # (a minimized Jarvis chat window stays minimized, so the user sees the result)
            if self.watch:
                self.watch.close()
            for f in (OPERATOR_FLAG, OPERATOR_STOP):
                try:
                    f.unlink(missing_ok=True)
                except OSError:
                    pass
        return {"status": status, "steps": steps, "summary": summary, "seconds": round(time.time() - start),
                "log": self.log_lines[-40:]}


def main() -> None:
    make_dpi_aware()
    try:
        req = json.loads(sys.stdin.read() or "{}")
    except json.JSONDecodeError:
        req = {}
    mode = req.get("mode", "point")
    out_lock = threading.Lock()

    def emit(obj: dict) -> None:
        with out_lock:
            sys.stdout.write(json.dumps(obj) + "\n")
            sys.stdout.flush()

    overlay = Overlay()
    op = Operator(overlay, req)

    def work() -> None:
        try:
            if mode == "point":
                res = op.point()
                emit(res)
                if res.get("found"):
                    secs = float(req.get("seconds") or 12)
                    overlay.point(res["x"], res["y"], secs, res.get("target", ""))
                    time.sleep(secs + 0.3)
                for h in op.chat_hidden:      # the Jarvis chat comes back with the answer in it
                    user32.ShowWindow(h, 9)   # SW_RESTORE
            else:
                emit(op.operate())
        except Exception as exc:  # noqa: BLE001
            log(f"Operator failed: {exc!r}")
            emit({"status": "error", "found": False, "summary": f"Something went wrong ({exc.__class__.__name__})."})
        finally:
            overlay.close()

    threading.Thread(target=work, daemon=True).start()
    overlay.run()


if __name__ == "__main__":
    main()
