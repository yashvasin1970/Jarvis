"""Jarvis's icon in the taskbar's notification area (next to the clock) - 2026-11-29, part of making Jarvis
a complete installed app ("A: installed app").

Left click opens Jarvis. Right click: Open Jarvis, Command center, Restart Jarvis, Stop Jarvis,
How to use Jarvis, Hide this icon. The tooltip says whether Jarvis is running, starting or not answering
(it checks every 10 seconds). Only one copy runs; start-jarvis.ps1 starts it with Jarvis and brings it
back if it closes. Plain Windows calls only (ctypes), no extra packages.
"""

from __future__ import annotations

import ctypes
import json
import os
import subprocess
import sys
import threading
import time
import urllib.request
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent            # OpenJarvis
ICON = ROOT / "jarvis-round.ico"
CONTROL = ROOT / "jarvis-control.ps1"
HIDDEN = ROOT / "logs" / "tray-hidden.txt"
GUIDE = Path(os.path.expanduser("~")) / "OneDrive" / "Desktop" / "JARVIS" / "How to use Jarvis.txt"
EDGE = next((p for p in (os.path.expandvars(r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"),
                         os.path.expandvars(r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe")) if os.path.exists(p)),
            None)


def _setting(name: str, default: str) -> str:
    try:
        for line in (ROOT / "JARVIS-SETTINGS.txt").read_text(encoding="utf-8-sig").splitlines():
            k, sep, v = line.partition("=")
            if sep and not k.strip().startswith("#") and k.strip().upper() == name and v.strip():
                return v.strip()
    except OSError:
        pass
    return default


URL = f"http://127.0.0.1:{_setting('PORT', '8000')}"
NO_WINDOW = 0x08000000

user32 = ctypes.WinDLL("user32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)


class WNDCLASSW(ctypes.Structure):
    _fields_ = [("style", wintypes.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int), ("hInstance", wintypes.HINSTANCE), ("hIcon", wintypes.HICON),
                ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH), ("lpszMenuName", wintypes.LPCWSTR),
                ("lpszClassName", wintypes.LPCWSTR)]


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("hWnd", wintypes.HWND), ("uID", wintypes.UINT),
                ("uFlags", wintypes.UINT), ("uCallbackMessage", wintypes.UINT), ("hIcon", wintypes.HICON),
                ("szTip", wintypes.WCHAR * 128), ("dwState", wintypes.DWORD), ("dwStateMask", wintypes.DWORD),
                ("szInfo", wintypes.WCHAR * 256), ("uVersion", wintypes.UINT), ("szInfoTitle", wintypes.WCHAR * 64),
                ("dwInfoFlags", wintypes.DWORD), ("guidItem", ctypes.c_byte * 16), ("hBalloonIcon", wintypes.HICON)]


class MSG(ctypes.Structure):
    _fields_ = [("hwnd", wintypes.HWND), ("message", wintypes.UINT), ("wParam", wintypes.WPARAM),
                ("lParam", wintypes.LPARAM), ("time", wintypes.DWORD), ("pt", wintypes.POINT)]


user32.DefWindowProcW.restype = ctypes.c_ssize_t
user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.CreateWindowExW.restype = wintypes.HWND
user32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_int,
                                   ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HWND, wintypes.HMENU,
                                   wintypes.HINSTANCE, wintypes.LPVOID]
user32.LoadImageW.restype = wintypes.HANDLE
user32.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT, ctypes.c_int, ctypes.c_int, wintypes.UINT]
user32.CreatePopupMenu.restype = wintypes.HMENU
user32.AppendMenuW.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_size_t, wintypes.LPCWSTR]
user32.TrackPopupMenu.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                  wintypes.HWND, ctypes.c_void_p]
user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.DestroyMenu.argtypes = [wintypes.HMENU]
user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.RegisterWindowMessageW.restype = wintypes.UINT
user32.RegisterWindowMessageW.argtypes = [wintypes.LPCWSTR]
user32.GetMessageW.argtypes = [ctypes.POINTER(MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
user32.TranslateMessage.argtypes = [ctypes.POINTER(MSG)]
user32.DispatchMessageW.argtypes = [ctypes.POINTER(MSG)]
user32.DestroyWindow.argtypes = [wintypes.HWND]
shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]
kernel32.GetModuleHandleW.restype = wintypes.HMODULE
kernel32.CreateMutexW.restype = wintypes.HANDLE
kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]

WM_APP_TRAY = 0x8000 + 1          # WM_APP + 1
WM_APP_TIP = 0x8000 + 2
WM_COMMAND, WM_DESTROY, WM_LBUTTONUP, WM_RBUTTONUP, WM_CONTEXTMENU = 0x0111, 0x0002, 0x0202, 0x0205, 0x007B
NIM_ADD, NIM_MODIFY, NIM_DELETE, NIM_SETVERSION = 0, 1, 2, 4
NIF_MESSAGE, NIF_ICON, NIF_TIP, NIF_SHOWTIP = 1, 2, 4, 0x80
MF_STRING, MF_SEPARATOR, MF_DEFAULT = 0, 0x800, 0x1000
TPM_RIGHTBUTTON, TPM_BOTTOMALIGN = 0x2, 0x20

MENU = [(1, "Open Jarvis"), (2, "Command center"), (7, "Show / hide floating buddy"), (0, None), (3, "Restart Jarvis"),
        (4, "Stop Jarvis"), (0, None), (5, "How to use Jarvis"), (6, "Hide this icon")]
BUDDY = Path(__file__).resolve().parent.parent / "data" / "buddy.json"   # the floating buddy (2026-12-11)


def _toggle_buddy() -> None:
    try:
        data = json.loads(BUDDY.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    data["on"] = not data.get("on", True)
    try:
        BUDDY.parent.mkdir(parents=True, exist_ok=True)
        BUDDY.write_text(json.dumps(data, indent=1), encoding="utf-8")
    except OSError:
        pass


def _control(action: str) -> None:
    subprocess.Popen([os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "conhost.exe"), "--headless",
                      "powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(CONTROL), action],
                     creationflags=NO_WINDOW, close_fds=True)


def _command_center() -> None:
    if EDGE:
        subprocess.Popen([EDGE, f"--app={URL}/command", "--start-maximized"], creationflags=NO_WINDOW, close_fds=True)
    else:
        os.startfile(f"{URL}/command")  # noqa: S606


class Tray:
    def __init__(self) -> None:
        self.hinst = kernel32.GetModuleHandleW(None)
        self.proc = WNDPROC(self._wndproc)                 # keep a reference (else it is freed)
        wc = WNDCLASSW()
        wc.lpfnWndProc = self.proc
        wc.hInstance = self.hinst
        wc.lpszClassName = "JarvisTrayWindow"
        user32.RegisterClassW(ctypes.byref(wc))
        self.hwnd = user32.CreateWindowExW(0, "JarvisTrayWindow", "Jarvis tray", 0, 0, 0, 0, 0, None, None, self.hinst, None)
        self.taskbar_created = user32.RegisterWindowMessageW("TaskbarCreated")   # Explorer restarted
        self.icon = user32.LoadImageW(None, str(ICON), 1, 0, 0, 0x10 | 0x40)        # IMAGE_ICON, LOADFROMFILE|DEFAULTSIZE
        self.tip = "Jarvis"
        self._add()

    def _nid(self) -> NOTIFYICONDATAW:
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = self.hwnd
        nid.uID = 1
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP | NIF_SHOWTIP
        nid.uCallbackMessage = WM_APP_TRAY
        nid.hIcon = self.icon
        nid.szTip = self.tip[:127]
        return nid

    def _add(self) -> None:
        nid = self._nid()
        shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid))
        nid.uVersion = 4
        shell32.Shell_NotifyIconW(NIM_SETVERSION, ctypes.byref(nid))

    def set_tip(self, text: str) -> None:
        self.tip = text
        user32.PostMessageW(self.hwnd, WM_APP_TIP, 0, 0)

    def _menu(self) -> None:
        menu = user32.CreatePopupMenu()
        for cmd, label in MENU:
            if label is None:
                user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
            else:
                user32.AppendMenuW(menu, MF_STRING | (MF_DEFAULT if cmd == 1 else 0), cmd, label)
        pt = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        user32.SetForegroundWindow(self.hwnd)            # so the menu closes when you click elsewhere
        user32.TrackPopupMenu(menu, TPM_RIGHTBUTTON | TPM_BOTTOMALIGN, pt.x, pt.y, 0, self.hwnd, None)
        user32.PostMessageW(self.hwnd, 0, 0, 0)
        user32.DestroyMenu(menu)

    def _do(self, cmd: int) -> None:
        if cmd == 1:
            _control("open")
        elif cmd == 2:
            _command_center()
        elif cmd == 3:
            _control("restart")
        elif cmd == 4:
            _control("stop")
        elif cmd == 7:
            _toggle_buddy()
        elif cmd == 5 and GUIDE.exists():
            os.startfile(str(GUIDE))  # noqa: S606
        elif cmd == 6:
            # stays hidden until Jarvis next starts (start-jarvis.ps1 clears this note at start)
            try:
                HIDDEN.write_text(time.strftime("%Y-%m-%d %H:%M:%S") + "  hidden from the tray menu\n", encoding="utf-8")
            except OSError:
                pass
            user32.DestroyWindow(self.hwnd)

    def _wndproc(self, hwnd, msg, wparam, lparam):
        if msg == WM_APP_TRAY:
            event = lparam & 0xFFFF
            if event == WM_LBUTTONUP:
                _control("open")
            elif event in (WM_RBUTTONUP, WM_CONTEXTMENU):
                self._menu()
            return 0
        if msg == WM_APP_TIP:
            shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(self._nid()))
            return 0
        if msg == WM_COMMAND:
            self._do(wparam & 0xFFFF)
            return 0
        if msg == self.taskbar_created:                  # Explorer came back: put the icon back
            self._add()
            return 0
        if msg == WM_DESTROY:
            shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self._nid()))
            user32.PostQuitMessage(0)
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def run(self) -> None:
        msg = MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))


def _watch(tray: Tray) -> None:
    status_file = ROOT / "logs" / "status.txt"
    while True:
        try:
            with urllib.request.urlopen(URL + "/health", timeout=5) as r:
                up = r.status == 200
        except Exception:  # noqa: BLE001
            up = False
        if up:
            tip = "Jarvis is running - click to open"
        else:
            try:
                status = status_file.read_text(encoding="utf-8-sig").strip().split("  ", 1)[-1]
            except OSError:
                status = ""
            if not status or status.lower().startswith("stopped by you"):
                tip = "Jarvis is stopped - click to start him"
            else:
                tip = "Jarvis: " + status
        if tip != tray.tip:
            tray.set_tip(tip)
        time.sleep(10)


def main() -> None:
    kernel32.CreateMutexW(None, False, "Local\\JarvisTrayIcon")
    if ctypes.get_last_error() == 183:                   # already running
        return
    tray = Tray()
    threading.Thread(target=_watch, args=(tray,), daemon=True).start()
    tray.run()


if __name__ == "__main__":
    if "--check" in sys.argv:                            # quick self-test without showing anything
        print("icon file:", ICON.exists(), "| control:", CONTROL.exists(), "| edge:", bool(EDGE), "| url:", URL)
    else:
        main()
