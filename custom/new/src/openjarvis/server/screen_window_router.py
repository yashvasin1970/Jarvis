"""Local change (2026-11-09): a small answer window for the chat's "Look at my screen" button.

The user asked: "when i press look at my screen minimize the main window and open a smaller
window for the answer". So the button now calls

  POST /v1/screen-window/open     minimizes the Jarvis chat window and opens (or shows again) a
                                  small "Jarvis answer" window in the bottom-right corner of the
                                  same screen, kept on top of other windows. It shows the answer
                                  (the page /screen-answer, fed by the main window over a
                                  BroadcastChannel) and takes follow-up questions.
  POST /v1/screen-window/restore  brings the main Jarvis window back and closes the small one.
  POST /v1/screen-window/close    closes the small window.

The small window is a Microsoft Edge app window like the main one. look_at_screen (image-tools)
moves it out of the way while it takes the screenshot. Windows only: elsewhere, or if Edge is
missing, /open answers {"mini": false} and the chat works as before.
"""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

from fastapi import APIRouter, Request

router = APIRouter(prefix="/v1/screen-window", tags=["screen-window"])

MINI_TITLE = "Jarvis answer"
MINI_PATH = "screen-answer"
_lock = threading.Lock()


def _is_main_title(title: str) -> bool:
    # Edge app window ("OpenJarvis") or a normal Edge tab ("OpenJarvis - Personal - Microsoft Edge")
    return title in ("Jarvis", "OpenJarvis") or title.startswith(
        ("Jarvis - ", "Jarvis and ", "OpenJarvis - ", "OpenJarvis and "))  # renamed 2026-11-29


class _Win:
    """The few Windows calls needed, with real-pixel (per-monitor DPI aware) coordinates."""

    def __init__(self) -> None:
        from ctypes import wintypes

        self.wt = wintypes
        u = ctypes.windll.user32
        H = wintypes.HWND
        self.ENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, H, wintypes.LPARAM)
        for name, args, res in (
                ("EnumWindows", [self.ENUMPROC, wintypes.LPARAM], wintypes.BOOL),
                ("GetWindowTextLengthW", [H], ctypes.c_int),
                ("GetWindowTextW", [H, wintypes.LPWSTR, ctypes.c_int], ctypes.c_int),
                ("IsWindowVisible", [H], wintypes.BOOL), ("IsIconic", [H], wintypes.BOOL),
                ("ShowWindow", [H, ctypes.c_int], wintypes.BOOL),
                ("SetWindowPos", [H, H, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                  wintypes.UINT], wintypes.BOOL),
                ("GetForegroundWindow", [], H), ("SetForegroundWindow", [H], wintypes.BOOL),
                ("BringWindowToTop", [H], wintypes.BOOL),
                ("GetWindowThreadProcessId", [H, ctypes.c_void_p], wintypes.DWORD),
                ("AttachThreadInput", [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL], wintypes.BOOL),
                ("MonitorFromWindow", [H, wintypes.DWORD], wintypes.HMONITOR),
                ("GetMonitorInfoW", [wintypes.HMONITOR, ctypes.c_void_p], wintypes.BOOL),
                ("GetDpiForWindow", [H], wintypes.UINT),
                ("PostMessageW", [H, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM], wintypes.BOOL),
                ("SetThreadDpiAwarenessContext", [ctypes.c_void_p], ctypes.c_void_p)):
            f = getattr(u, name)
            f.argtypes, f.restype = args, res
        self.u = u
        self._old_dpi = None

    def __enter__(self) -> "_Win":
        try:   # per-monitor v2: real pixels on every screen, for this thread only
            self._old_dpi = self.u.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
        except Exception:  # noqa: BLE001
            self._old_dpi = None
        return self

    def __exit__(self, *exc) -> None:
        if self._old_dpi:
            try:
                self.u.SetThreadDpiAwarenessContext(ctypes.c_void_p(self._old_dpi))
            except Exception:  # noqa: BLE001
                pass

    def title(self, h) -> str:
        n = self.u.GetWindowTextLengthW(h)
        if n <= 0:
            return ""
        buf = ctypes.create_unicode_buffer(n + 1)
        self.u.GetWindowTextW(h, buf, n + 1)
        return buf.value

    def windows(self) -> list[tuple[int, str]]:
        found: list[tuple[int, str]] = []

        def cb(h, _):
            if self.u.IsWindowVisible(h):
                t = self.title(h)
                if t:
                    found.append((h, t))
            return True

        self.u.EnumWindows(self.ENUMPROC(cb), 0)
        return found

    def main_window(self):
        fg = self.u.GetForegroundWindow()
        if fg and _is_main_title(self.title(fg)):
            return fg
        for h, t in self.windows():
            if _is_main_title(t):
                return h
        return None

    def mini_window(self):
        for h, t in self.windows():
            if t == MINI_TITLE:
                return h
        return None

    def work_area(self, h):
        class MONITORINFO(ctypes.Structure):
            _fields_ = [("cbSize", ctypes.c_ulong), ("rcMonitor", self.wt.RECT),
                        ("rcWork", self.wt.RECT), ("dwFlags", ctypes.c_ulong)]

        mi = MONITORINFO()
        mi.cbSize = ctypes.sizeof(MONITORINFO)
        mon = self.u.MonitorFromWindow(h, 2)                    # MONITOR_DEFAULTTONEAREST
        self.u.GetMonitorInfoW(mon, ctypes.byref(mi))
        r = mi.rcWork
        return r.left, r.top, r.right, r.bottom

    def bring_to_front(self, h) -> None:
        kernel32 = ctypes.windll.kernel32
        fg = self.u.GetForegroundWindow()
        mine = kernel32.GetCurrentThreadId()
        theirs = self.u.GetWindowThreadProcessId(fg, None) if fg else 0
        if theirs and theirs != mine:
            self.u.AttachThreadInput(mine, theirs, True)
        self.u.BringWindowToTop(h)
        self.u.SetForegroundWindow(h)
        if theirs and theirs != mine:
            self.u.AttachThreadInput(mine, theirs, False)


def _edge() -> str | None:
    for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"),
                 os.environ.get("LOCALAPPDATA")):
        if base:
            p = Path(base) / "Microsoft" / "Edge" / "Application" / "msedge.exe"
            if p.is_file():
                return str(p)
    return None


def _place_mini(w: _Win, mini, near) -> None:
    """Bottom-right corner of the screen that `near` is on, on top of other windows."""
    left, top, right, bottom = w.work_area(near or mini)
    scale = (w.u.GetDpiForWindow(mini) or 96) / 96
    margin = round(14 * scale)
    width = min(round(440 * scale), right - left - 2 * margin)
    height = min(round(560 * scale), bottom - top - 2 * margin)
    if w.u.IsIconic(mini):
        w.u.ShowWindow(mini, 9)                                 # SW_RESTORE
    w.u.SetWindowPos(mini, ctypes.c_void_p(-1), right - width - margin, bottom - height - margin,  # HWND_TOPMOST
                     width, height, 0x0040)                     # SWP_SHOWWINDOW


@router.post("/open")
def open_mini(request: Request) -> dict:
    """Minimize the main window, then open or re-show the small answer window (worker thread)."""
    if sys.platform != "win32":
        return {"mini": False}
    with _lock, _Win() as w:
        main = w.main_window()
        near = main
        if main and not w.u.IsIconic(main):
            w.u.ShowWindow(main, 6)                             # SW_MINIMIZE
        mini = w.mini_window()
        if not mini:
            edge = _edge()
            if not edge:
                if main:
                    w.u.ShowWindow(main, 9)                     # put it back: nothing to show the answer in
                return {"mini": False}
            url = str(request.base_url).rstrip("/") + "/" + MINI_PATH
            subprocess.Popen([edge, f"--app={url}"], creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            deadline = time.monotonic() + 8
            while time.monotonic() < deadline and not mini:
                time.sleep(0.1)
                mini = w.mini_window()
        if not mini:
            return {"mini": False}
        _place_mini(w, mini, near)
        time.sleep(0.25)                                         # let the minimize animation finish
        return {"mini": True}


@router.post("/restore")
def restore_main() -> dict:
    """Bring the main Jarvis window back (the small window's "Open Jarvis" button)."""
    if sys.platform != "win32":
        return {"ok": False}
    with _lock, _Win() as w:
        main = None
        for h, t in w.windows():
            if _is_main_title(t):
                main = h
                break
        if main:
            w.u.ShowWindow(main, 9)                             # SW_RESTORE
            try:
                w.bring_to_front(main)
            except Exception:  # noqa: BLE001
                pass
        mini = w.mini_window()
        if mini:
            w.u.PostMessageW(mini, 0x0010, 0, 0)                # WM_CLOSE
        return {"ok": bool(main)}


@router.post("/close")
def close_mini() -> dict:
    if sys.platform != "win32":
        return {"ok": False}
    with _lock, _Win() as w:
        mini = w.mini_window()
        if mini:
            w.u.PostMessageW(mini, 0x0010, 0, 0)                # WM_CLOSE
        return {"ok": bool(mini)}
