"""What is on the screen, as text (2026-12-31, the user: "let jarvis access my screen to complete a task").

Reads the window in front the way a screen reader for blind people does, through Windows' own UI Automation: every button,
box, link, menu and tab with its name, its state and its exact place. So Jarvis clicks in the middle of the real button
instead of guessing from a picture, no picture leaves the PC, and it works while the online vision model is down (it was,
on 2026-12-31: "content safety screening is temporarily unavailable"). An app that tells Windows nothing about itself (some
games and old programs) is read with Windows' offline text recognition (screen_ocr.ps1).

What is in a password box is never read. Nothing is saved.
"""

from __future__ import annotations

import ctypes
import os
import re
import subprocess
import time
from ctypes import wintypes as wt
from pathlib import Path

TYPES = {50000: "button", 50001: "calendar", 50002: "checkbox", 50003: "dropdown", 50004: "box", 50005: "link", 50006: "picture",
         50007: "item", 50008: "list", 50009: "menu", 50010: "menu bar", 50011: "menu item", 50012: "progress", 50013: "option",
         50014: "scroll bar", 50015: "slider", 50016: "number box", 50017: "status bar", 50018: "tabs", 50019: "tab", 50020: "text",
         50021: "toolbar", 50022: "tip", 50023: "tree", 50024: "tree item", 50025: "part", 50026: "group", 50027: "handle",
         50028: "table", 50029: "cell", 50030: "page", 50031: "split button", 50032: "window", 50033: "pane", 50034: "header",
         50035: "column", 50036: "table", 50037: "title bar", 50038: "line"}
USABLE = {50000, 50002, 50003, 50004, 50005, 50007, 50011, 50013, 50015, 50016, 50019, 50024, 50029, 50031, 50035}
WRITABLE = {50003, 50004, 50016, 50030}
# UI Automation property numbers
P_RECT, P_TYPE, P_NAME, P_ENABLED, P_FOCUS, P_CAN_FOCUS = 30001, 30003, 30005, 30010, 30008, 30009
P_PASSWORD, P_OFFSCREEN, P_HELP, P_AUTO_ID, P_VALUE, P_READONLY = 30019, 30022, 30013, 30011, 30045, 30046
P_TOGGLE, P_EXPAND, P_SELECTED = 30086, 30070, 30079
MAX_ELEMENTS, MAX_CHARS = 6000, 11000

user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]


def _clean(text, limit: int = 110) -> str:
    text = " ".join(re.sub(r"[\ue000-\uf8ff\u200b-\u200f\u202a-\u202e\ufffc]", " ", str(text or "")).split())   # icon letters, invisible marks
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


class Thing:
    """One thing on the screen."""

    __slots__ = ("id", "kind", "type", "name", "value", "rect", "state", "secret", "below", "focused", "el", "multi")

    def __init__(self, kind: int, name: str, rect: tuple, el=None) -> None:
        self.id, self.kind, self.type, self.name, self.rect, self.el = 0, kind, TYPES.get(kind, "part"), name, rect, el
        self.value, self.state, self.secret, self.below, self.focused, self.multi = "", [], False, False, False, False

    def line(self) -> str:
        out = f"[{self.id}] {self.type}" + (f' "{self.name}"' if self.name else " (no name)")
        if self.secret:
            out += " (secret: only the user types here)"
        elif self.value and self.value != self.name:
            out += f' = "{self.value}"'
        if self.focused:
            out += " (cursor is here)"
        return out + (f" ({', '.join(self.state)})" if self.state else "") + (" (further down: it scrolls there by itself)" if self.below else "")


class Screen:
    """What one window shows right now."""

    def __init__(self, hwnd: int, title: str, app: str) -> None:
        self.hwnd, self.title, self.app = hwnd, title, app
        self.things: dict[int, Thing] = {}
        self.rows: list[str] = []
        self.how = "windows"                  # or "ocr"
        self.focus: Thing | None = None
        self.dialog = ""                      # the words of a small question window

    def text(self) -> str:
        out, size = [], 0
        for r in self.rows:
            size += len(r) + 1
            if size > MAX_CHARS:
                out.append("(... more; scroll to see it)")
                break
            out.append(r)
        return "\n".join(out)

    def mark(self) -> str:
        """Something that differs as soon as the window does."""
        return self.title + "\n" + "\n".join(re.sub(r"^\[\d+\] ", "", r) for r in self.rows)


class Reader:
    """One per thread (Windows' COM rules)."""

    def __init__(self) -> None:
        import comtypes
        import comtypes.client

        comtypes.CoInitialize()
        comtypes.client.GetModule("UIAutomationCore.dll")
        from comtypes.gen import UIAutomationClient as UIA

        self.UIA = UIA
        self.uia = comtypes.client.CreateObject("{ff48dba4-60ef-4201-aa87-54103eef594e}", interface=UIA.IUIAutomation)
        self.cache = self.uia.CreateCacheRequest()
        for p in (P_RECT, P_TYPE, P_NAME, P_ENABLED, P_FOCUS, P_CAN_FOCUS, P_PASSWORD, P_OFFSCREEN, P_HELP, P_VALUE, P_READONLY,
                  P_TOGGLE, P_EXPAND, P_SELECTED):
            self.cache.AddProperty(p)
        self.woken: dict[int, int] = {}

    # ---- reading
    def read(self, hwnd: int, title: str = "", app: str = "", extra: tuple = (), ocr: bool = True) -> Screen:
        """*extra*: other windows that belong to it (an open menu, a small question window)."""
        s = Screen(hwnd, title, app)
        rows = self._rows(hwnd)
        # A browser starts describing its page only after somebody has asked for the first time.
        if app in ("msedge.exe", "chrome.exe", "brave.exe", "firefox.exe", "opera.exe", "vivaldi.exe") and self.woken.get(hwnd, 0) < 3:
            first = hwnd not in self.woken
            self.woken[hwnd] = self.woken.get(hwnd, 0) + 1
            end, size = time.time() + (6 if first else 3), 0
            while time.time() < end and (size != len(rows) if len(rows) > 8 else True):          # still filling up, or nothing but the frame yet
                size = len(rows)
                time.sleep(0.6)
                rows = self._rows(hwnd)
        for h in extra:
            more = self._rows(h)
            if more:
                rows = [*more, *rows]                # a menu or a question on top is what counts now
        useful = sum(1 for r in rows if r.kind in USABLE and r.name)
        words = sum(len(r.name) for r in rows)
        if ocr and useful < 7 and words < 160:       # just its own three title buttons: ask the text recognition
            seen = self._ocr(hwnd)
            if len(seen) > 2:
                rows, s.how = [*rows, *seen], "ocr"
        self._number(s, rows)
        return s

    def _rows(self, hwnd: int) -> list[Thing]:
        try:
            root = self.uia.ElementFromHandle(hwnd)
            arr = root.FindAllBuildCache(4 | 1, self.uia.ControlViewCondition, self.cache)          # everything below it
            n = min(arr.Length if arr else 0, MAX_ELEMENTS)
        except Exception:  # noqa: BLE001 - the window has just closed, or doesn't answer
            return []
        r = wt.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(r))
        out: list[Thing] = []
        for i in range(n):
            try:
                t = self._thing(arr.GetElement(i), (r.left, r.top, r.right, r.bottom))
            except Exception:  # noqa: BLE001 - it went away while we were reading
                continue
            if t:
                out.append(t)
        return out

    def _thing(self, el, win: tuple) -> Thing | None:
        kind = el.CachedControlType
        name = _clean(el.CachedName, 260 if kind == 50020 else 110)
        usable = kind in USABLE
        if not usable and kind not in (50020, 50006, 50030, 50038):
            if kind in (50025, 50026, 50033) and el.CachedIsKeyboardFocusable and name and el.CachedIsEnabled:
                usable = True                         # home-made buttons
            else:
                return None
        b = el.CachedBoundingRectangle
        rect = (b.left, b.top, b.right, b.bottom)
        off = bool(el.CachedIsOffscreen) or b.right - b.left < 2 or b.bottom - b.top < 2 or b.bottom <= win[1] or b.top >= win[3] or \
            b.right <= win[0] or b.left >= win[2]
        writable = kind in WRITABLE and (kind != 50030 or bool(el.CachedIsKeyboardFocusable))
        if off and (not usable or not name):
            return None
        if off and kind == 50004 and b.right - b.left < 2:            # a browser's hidden address bar
            return None
        if kind in (50020, 50006, 50038) and not name:
            return None
        if kind == 50030 and not writable:
            return None
        t = Thing(kind, name or _clean(el.CachedHelpText), rect, el)
        t.below, t.secret, t.focused = off, bool(el.CachedIsPassword), bool(el.CachedHasKeyboardFocus)

        def prop(p):
            v = el.GetCachedPropertyValueEx(p, True)                   # True: "it doesn't have this" is not the same as 0
            return v if isinstance(v, (int, str, bool, float)) else None
        if not el.CachedIsEnabled:
            t.state.append("greyed out")
        if not t.secret and (writable or kind in (50003, 50015, 50016)):
            v = prop(P_VALUE)
            t.value = _clean(v, 200) if isinstance(v, str) else ""
            t.multi = kind == 50030 or (kind == 50004 and rect[3] - rect[1] > 60)
            if kind == 50004 and prop(P_READONLY) is True:
                t.state.append("can't be changed")
        if kind == 50030:
            t.type = "writing area"
        on = prop(P_TOGGLE)
        if on in (0, 1) and not isinstance(on, bool) and kind in (50000, 50002, 50011):
            t.state.append("on" if on else "off")
        if prop(P_SELECTED) is True:
            t.state.append("chosen")
        if kind in (50000, 50003, 50011, 50024, 50031) and prop(P_EXPAND) == 1:
            t.state.append("open")
        return t

    def _number(self, s: Screen, rows: list[Thing]) -> None:
        n, below, said = 0, 0, set()
        for t in rows:
            if t.kind in (50020, 50038, 50006) and s.how != "ocr" or t.kind == 50006:
                if t.name in said or len(t.name) < 2:                 # the words on a button come again as a text
                    continue
                said.add(t.name)
                s.rows.append(t.name if t.kind != 50006 else f"(picture: {t.name})")
                continue
            if t.below:
                below += 1
                if below > 60:
                    continue
            if not t.name and not t.value and t.kind not in (50004, 50002, 50030, 50000, 50016):
                continue
            n += 1
            t.id = n
            s.things[n] = t
            said.add(t.name)
            if t.focused:
                s.focus = t
            s.rows.append(t.line() + ("" if t.name else self._where(t.rect, s.hwnd)))

    @staticmethod
    def _where(rect: tuple, hwnd: int) -> str:
        """A thing without a name can still be recognised by its place."""
        r = wt.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(r))
        w, h = max(1, r.right - r.left), max(1, r.bottom - r.top)
        x, y = ((rect[0] + rect[2]) / 2 - r.left) / w, ((rect[1] + rect[3]) / 2 - r.top) / h
        up = "top" if y < 0.33 else "bottom" if y > 0.67 else "middle"
        side = "left" if x < 0.33 else "right" if x > 0.67 else "centre"
        return f" at the {up} {side}"

    # ---- windows that say nothing about themselves
    def _ocr(self, hwnd: int) -> list[Thing]:
        import tempfile

        from PIL import ImageGrab

        r = wt.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(r))
        box = (max(0, r.left), max(0, r.top), min(user32.GetSystemMetrics(0), r.right), min(user32.GetSystemMetrics(1), r.bottom))
        if box[2] - box[0] < 40 or box[3] - box[1] < 30:
            return []
        fd, path = tempfile.mkstemp(suffix=".png", prefix="jarvis-read-")
        os.close(fd)
        try:
            im = ImageGrab.grab(box).convert("RGB")
            zoom = 2 if im.width < 1300 else 1                        # small letters are read better when enlarged
            if zoom > 1:
                im = im.resize((im.width * zoom, im.height * zoom))
            im.save(path)
            return [Thing(50007, words, (box[0] + a // zoom, box[1] + b // zoom, box[0] + c // zoom, box[1] + d // zoom))
                    for a, b, c, d, words in ocr_lines(path)]
        except Exception:  # noqa: BLE001
            return []
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass

    # ---- one thing again, later
    def place(self, t: Thing) -> tuple[int, int] | None:
        """The middle of it now (it may have moved since we read the window), None when it is gone. Scrolls to it first if
        it is further down."""
        if t.el is None:
            return (t.rect[0] + t.rect[2]) // 2, (t.rect[1] + t.rect[3]) // 2
        try:
            if t.below or t.el.CurrentIsOffscreen:
                pat = t.el.GetCurrentPattern(10017)
                if pat:
                    pat.QueryInterface(self.UIA.IUIAutomationScrollItemPattern).ScrollIntoView()
                    time.sleep(0.5)
            b = t.el.CurrentBoundingRectangle
            if b.right - b.left < 2 or b.bottom - b.top < 2:
                return None
            if t.kind in (50024, 50007) and b.right - b.left > 500:   # a wide row: its words are on the left
                return b.left + 120, (b.top + b.bottom) // 2
            return (b.left + b.right) // 2, (b.top + b.bottom) // 2
        except Exception:  # noqa: BLE001
            return None

    def value(self, t: Thing) -> str | None:
        """What is in the box now; None if it doesn't say."""
        if t.el is None or t.secret:
            return None
        try:
            v = t.el.GetCurrentPropertyValueEx(P_VALUE, True)
            if isinstance(v, str):
                return " ".join(v.split())
            pat = t.el.GetCurrentPattern(10014)
            return " ".join(pat.QueryInterface(self.UIA.IUIAutomationTextPattern).DocumentRange.GetText(3000).split()) if pat else None
        except Exception:  # noqa: BLE001
            return None

    def options(self, t: Thing, popups=lambda: ()) -> list:
        """[(name, element)] of a dropdown; opens it when it only lists them then. *popups*: the open lists of older programs,
        which are windows of their own."""
        def look(top=None) -> list:
            arr = (top or t.el).FindAll(4, self.uia.CreatePropertyCondition(P_TYPE, 50007))
            return [(_clean(arr.GetElement(i).CurrentName), arr.GetElement(i)) for i in range(min(arr.Length, 400))]
        if t.el is None:
            return []
        try:
            found = [x for x in look() if x[0]]
            pat = None if found else t.el.GetCurrentPattern(10005)
            if pat:
                pat.QueryInterface(self.UIA.IUIAutomationExpandCollapsePattern).Expand()
                time.sleep(0.5)
                found = [x for x in look() if x[0]]
            if not found and not pat:
                button = t.el.FindFirst(4, self.uia.CreatePropertyCondition(P_TYPE, 50000))
                pat = button.GetCurrentPattern(10000) if button else None
                if pat:
                    pat.QueryInterface(self.UIA.IUIAutomationInvokePattern).Invoke()
                    time.sleep(0.5)
            for h in () if found else popups():
                found = found or [x for x in look(self.uia.ElementFromHandle(h)) if x[0]]
            return found
        except Exception:  # noqa: BLE001
            return []

    def pick(self, t: Thing, option) -> bool:
        """Choose one of options() without the mouse, and close the list again."""
        try:
            option.GetCurrentPattern(10010).QueryInterface(self.UIA.IUIAutomationSelectionItemPattern).Select()
            ok = True
        except Exception:  # noqa: BLE001
            ok = False
        try:
            pat = t.el.GetCurrentPattern(10005)
            if ok and pat:
                pat = pat.QueryInterface(self.UIA.IUIAutomationExpandCollapsePattern)
                if pat.CurrentExpandCollapseState == 1:
                    pat.Collapse()
        except Exception:  # noqa: BLE001
            pass
        return ok

    def focused(self) -> Thing | None:
        """Where the keyboard goes right now."""
        try:
            el = self.uia.GetFocusedElementBuildCache(self.cache)
            t = Thing(el.CachedControlType, _clean(el.CachedName), (0, 0, 0, 0), el)
            t.secret = bool(el.CachedIsPassword)
            return t
        except Exception:  # noqa: BLE001
            return None


def ocr_lines(path: str) -> list[tuple[int, int, int, int, str]]:
    r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(Path(__file__).resolve().parent / "screen_ocr.ps1"),
                        "-TestImage", path, "-Boxes"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=40,
                       creationflags=0x08000000)
    out = []
    for line in r.stdout.splitlines():
        p = line.split("\t", 4)
        if len(p) == 5 and p[4].strip():
            try:
                out.append((int(p[0]), int(p[1]), int(p[2]), int(p[3]), _clean(p[4])))
            except ValueError:
                continue
    return out
