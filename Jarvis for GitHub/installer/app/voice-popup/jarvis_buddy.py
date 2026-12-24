"""Floating Jarvis buddy (added 2026-12-11, the user's request, inspired by a "JARVIS that actually works"
video; everything here is original work).

A small always-on-top character floats over every app. It lives inside the voice bar's process
(jarvis_voice.py creates it on the bar's Tk root) so it uses the SAME listening, chat and speaking
pipeline - there is no second one:
  * left click  -> talk/type to Jarvis (the voice bar opens next to the buddy); click while he is
                   talking -> stop.
  * drag        -> move it (normal and small sizes); the spot is remembered.
  * right click -> menu: size (normal / small / follow my mouse), character, quiet mode, hide.
  * characters  -> Jarvis orb, Little robot, Pip the sprite, Halo ring; each has its own Kokoro voice.
  * quiet mode  -> answers appear in a speech bubble next to the buddy, nothing is spoken aloud.
  * cards       -> the server's `visual_explain` tool drops data/buddy-cards/*.json; the buddy shows a
                   card (picture or flow diagram + 3-5 short steps) beside itself while Jarvis speaks.

Settings: data/buddy.json (also written by the `buddy_settings` tool and the tray menu).
While data/buddy-aside exists (fresh), every buddy window is cleared, so screenshots taken by
look_at_screen don't show the buddy. The buddy also steps aside for full-screen apps (games, videos).
Every window here never takes the keyboard focus (WS_EX_NOACTIVATE) and is see-through outside its
drawing (per-pixel alpha), so clicks there go to the app behind.
"""

from __future__ import annotations

import ctypes
import json
import logging
import math
import queue
import random
import threading
import time
from ctypes import wintypes
from pathlib import Path

import numpy as np
import tkinter as tk
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parent.parent
SETTINGS_FILE = ROOT / "data" / "buddy.json"
CARDS = ROOT / "data" / "buddy-cards"
ASIDE = ROOT / "data" / "buddy-aside"
log = logging.getLogger("voice.buddy")

# Black and blue (the chat palette): navy panel, electric-blue rim, cool white text.
NAVY_TOP, NAVY_BOTTOM = (14, 24, 38), (5, 8, 12)
RIM = (58, 150, 214)
BLUE = (76, 195, 255)
DEEP = (32, 112, 214)
ICE = (191, 230, 255)
WHITE = (234, 244, 255)
DIM = (142, 165, 188)

# Each character has its own voice from the installed Kokoro voices (all British English, so they
# share the one speech pipeline that is already loaded). "" = Jarvis's normal voice from config.toml.
CHARACTERS = {
    "orb": {"label": "Jarvis orb", "voice": "", "speed": None},
    "robot": {"label": "Little robot", "voice": "bm_daniel", "speed": 1.0},
    "sprite": {"label": "Pip the sprite", "voice": "bf_emma", "speed": 1.05},
    "ring": {"label": "Halo ring", "voice": "bm_fable", "speed": 0.95},
}
# The robot's canvas is taller than him (antennae + tornado); his window grows to match so he keeps his size.
ROBOT_CANVAS = 1.45
ROBOT_GROW = ROBOT_CANVAS / 1.12
SIZES = {"normal": 120, "small": 72, "cursor": 44}      # logical px (x DPI scale)
SIZE_LABELS = {"normal": "Normal", "small": "Small", "cursor": "Tiny, follows my mouse"}
NUDGES = {"reminders": True, "battery": True, "breaks": True, "learned": True}   # the little pop-ups (2026-12-15)
NUDGE_LABELS = {"reminders": "Reminders and deadlines coming up", "battery": "Low battery",
                "breaks": "Take-a-break after an hour", "learned": "Today I learned (one fact a day)"}
DEFAULTS = {"on": True, "size": "normal", "character": "orb", "quiet": False, "x": None, "y": None,
            "nudges": dict(NUDGES), "explore": True, "seasonal": True, "birthday": "",
            "highlight": "chip", "word_help": True, "weather": True, "app_react": True, "sounds": True,
            "dance": True, "learn_screen": False, "friends": True, "mood_colours": True}
HIGHLIGHT_LABELS = {"chip": "Show an Explain button", "auto": "Explain them right away", "off": "Off"}

_cache: dict = {"mtime": None, "data": dict(DEFAULTS)}


def load_settings() -> dict:
    """data/buddy.json merged over the defaults (re-read only when the file changes)."""
    try:
        m = SETTINGS_FILE.stat().st_mtime
    except OSError:
        return dict(_cache["data"] if _cache["mtime"] is None else DEFAULTS)
    if m != _cache["mtime"]:
        try:
            raw = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
            data = dict(DEFAULTS)
            data.update({k: v for k, v in raw.items() if k in DEFAULTS})
            if data["size"] not in SIZES:
                data["size"] = "normal"
            if data["character"] not in CHARACTERS:
                data["character"] = "orb"
            nd = raw.get("nudges") if isinstance(raw.get("nudges"), dict) else {}
            data["nudges"] = {k: bool(nd.get(k, v)) for k, v in NUDGES.items()}
            if data.get("highlight") not in HIGHLIGHT_LABELS:
                data["highlight"] = "chip"
            _cache.update(mtime=m, data=data)
        except Exception:  # noqa: BLE001 - half-written file: keep the last good settings
            pass
    return dict(_cache["data"])


def save_settings(**changes) -> dict:
    data = load_settings()
    data.update(changes)
    try:
        SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = SETTINGS_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
        tmp.replace(SETTINGS_FILE)
    except OSError as exc:
        log.warning("Couldn't save buddy settings: %s", exc)
    return data


def quiet_mode() -> bool:
    return bool(load_settings().get("quiet"))


def voice_choice() -> tuple[str, float | None]:
    """(Kokoro voice id or "" for the normal voice, speed or None) of the chosen character."""
    c = CHARACTERS.get(load_settings().get("character", "orb"), CHARACTERS["orb"])
    return c["voice"], c["speed"]


ACTIVITY = ROOT / "data" / "buddy-activity"


def activity() -> str:
    """What a Jarvis tool has the buddy doing: "look" (looking at the screen) or "cards" (writing flash
    cards); the tool writes data/buddy-activity and deletes it when done (ignored after 3 minutes)."""
    try:
        if time.time() - ACTIVITY.stat().st_mtime < 180:
            return ACTIVITY.read_text(encoding="utf-8").strip()
    except OSError:
        pass
    return ""


# Quick-menu requests (2026-12-15): the buddy's right-click menu leaves one here and the voice bar's
# worker picks it up and asks Jarvis, exactly as if it had been typed.
_PENDING_ASK: dict = {"text": None}


def take_ask() -> str | None:
    text, _PENDING_ASK["text"] = _PENDING_ASK["text"], None
    return text


def idle_seconds() -> float:
    """Seconds since the last key press or mouse move anywhere on the PC."""
    class LII(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]
    li = LII()
    li.cbSize = ctypes.sizeof(LII)
    if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(li)):
        return 0.0
    return max(0.0, (ctypes.windll.kernel32.GetTickCount() - li.dwTime) / 1000.0)


def battery() -> tuple[bool, int] | None:
    """(plugged in, percent) or None on a PC without a battery."""
    class SPS(ctypes.Structure):
        _fields_ = [("ACLineStatus", ctypes.c_ubyte), ("BatteryFlag", ctypes.c_ubyte),
                    ("BatteryLifePercent", ctypes.c_ubyte), ("SystemStatusFlag", ctypes.c_ubyte),
                    ("BatteryLifeTime", wintypes.DWORD), ("BatteryFullLifeTime", wintypes.DWORD)]
    st = SPS()
    if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(st)):
        return None
    if st.BatteryFlag == 128 or st.BatteryLifePercent > 100:
        return None
    return st.ACLineStatus == 1, int(st.BatteryLifePercent)


class SelectionReader:
    """Reads the text you just highlighted in the app in front (2026-12-15, "when I highlight a topic make
    him prepare an explanatory card"). Uses Windows UI Automation (what screen readers use), on its own
    thread so a slow app never freezes the buddy. Nothing is copied, typed or saved; password boxes are
    skipped."""

    def __init__(self) -> None:
        import threading
        self.jobs: queue.Queue = queue.Queue()
        self.results: queue.Queue = queue.Queue()
        threading.Thread(target=self._run, daemon=True, name="buddy-selection").start()

    def _run(self) -> None:
        try:
            import comtypes
            import comtypes.client
            comtypes.CoInitialize()
            comtypes.client.GetModule("UIAutomationCore.dll")
            from comtypes.gen import UIAutomationClient as UIA
            uia = comtypes.client.CreateObject("{ff48dba4-60ef-4201-aa87-54103eef594e}",
                                               interface=UIA.IUIAutomation)
            walker = uia.ControlViewWalker
        except Exception:  # noqa: BLE001
            log.exception("Highlight reading isn't available")
            return
        while True:
            xy = self.jobs.get()
            while not self.jobs.empty():                  # only the newest highlight matters
                xy = self.jobs.get_nowait()
            text = ""

            def selection_of(el, levels):
                """The selected text in the first element (going up from el) that has text in it."""
                for _ in range(levels):
                    if not el:
                        return None
                    if el.CurrentIsPassword:
                        return ""
                    try:
                        pat = el.GetCurrentPattern(10014)     # TextPattern
                    except Exception:  # noqa: BLE001
                        pat = None
                    if pat:
                        tp = pat.QueryInterface(UIA.IUIAutomationTextPattern)
                        ranges = tp.GetSelection()
                        got = ranges.GetElement(0).GetText(1200) if ranges and ranges.Length else ""
                        if got and got.strip():
                            return got
                    el = walker.GetParentElement(el)
                return None

            try:
                # 1) the focused text box; 2) the page or document under the mouse (a double-click on a web page
                # doesn't move the focus there, so the focused box may be a search bar with nothing selected)
                try:                                      # some apps don't report their focus (COMError): skip to 2)
                    text = selection_of(uia.GetFocusedElement(), 6) or ""
                except Exception:  # noqa: BLE001
                    text = ""
                if not text and len(xy) >= 2:
                    try:
                        el = uia.ElementFromPoint(UIA.tagPOINT(int(xy[0]), int(xy[1])))
                    except Exception:  # noqa: BLE001
                        el = None
                    try:
                        text = selection_of(el, 30) or ""
                    except Exception:  # noqa: BLE001
                        text = ""
                if not text:
                    log.info("Highlight: no selected text found")
            except Exception:  # noqa: BLE001
                log.exception("Highlight read failed")
                text = ""
            self.results.put((xy, " ".join(str(text).split())))


import re as _re  # noqa: E402
MUSIC_RE = _re.compile(r"youtube music|spotify|jiosaavn|gaana|wynk|apple music|amazon music|soundcloud|"
                       r"deezer|tidal|pandora|hungama|resso", _re.I)


class MusicMeter:
    """Is music playing? (2026-12-15, the buddy dances to it.) True when a music app or music website is open
    AND sound is coming out of the speakers right now (Windows' own loudness meter)."""

    def __init__(self) -> None:
        self.level = 0.0
        self.app = False
        self.since = 0.0                 # when music started (0 = no music)
        import threading
        threading.Thread(target=self._run, daemon=True, name="buddy-music").start()

    @property
    def playing(self) -> bool:
        return bool(self.since) and time.time() - self.since > 1.5

    def _apps(self) -> bool:
        u32 = ctypes.windll.user32
        found = []
        proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def each(h, _):
            if u32.IsWindowVisible(h):
                n = u32.GetWindowTextLengthW(h)
                if n:
                    buf = ctypes.create_unicode_buffer(n + 1)
                    u32.GetWindowTextW(h, buf, n + 1)
                    t = buf.value
                    # Spotify's own app shows "Artist - Song" while playing ("Spotify Premium" when paused)
                    if MUSIC_RE.search(t) or (" - " in t and window_info(h)[1] == "spotify.exe"):
                        found.append(t)
                        return False
            return True

        u32.EnumWindows(proc(each), 0)
        return bool(found)

    def _run(self) -> None:
        meter = None
        try:
            import comtypes
            from comtypes import COMMETHOD, GUID, HRESULT, IUnknown
            comtypes.CoInitialize()

            class IAudioMeterInformation(IUnknown):
                _iid_ = GUID("{C02216F6-8C67-4B5B-9D00-D008E73E0064}")
                _methods_ = [COMMETHOD([], HRESULT, "GetPeakValue", (["out"], ctypes.POINTER(ctypes.c_float)))]

            class IMMDevice(IUnknown):
                _iid_ = GUID("{D666063F-1587-4E43-81F1-B948E807363F}")
                _methods_ = [COMMETHOD([], HRESULT, "Activate", (["in"], ctypes.POINTER(GUID)),
                                       (["in"], wintypes.DWORD), (["in"], ctypes.c_void_p),
                                       (["out"], ctypes.POINTER(ctypes.POINTER(IUnknown))))]

            class IMMDeviceEnumerator(IUnknown):
                _iid_ = GUID("{A95664D2-9614-4F35-A746-DE8DB63617E6}")
                _methods_ = [COMMETHOD([], HRESULT, "EnumAudioEndpoints", (["in"], ctypes.c_int),
                                       (["in"], wintypes.DWORD), (["out"], ctypes.POINTER(ctypes.c_void_p))),
                             COMMETHOD([], HRESULT, "GetDefaultAudioEndpoint", (["in"], ctypes.c_int),
                                       (["in"], ctypes.c_int), (["out"], ctypes.POINTER(ctypes.POINTER(IMMDevice))))]

            def open_meter():
                en = comtypes.CoCreateInstance(GUID("{BCDE0395-E52F-467C-8E3D-C4579291692E}"),
                                               IMMDeviceEnumerator, comtypes.CLSCTX_ALL)
                dev = en.GetDefaultAudioEndpoint(0, 1)          # speakers, multimedia
                iid = GUID("{C02216F6-8C67-4B5B-9D00-D008E73E0064}")
                return dev.Activate(ctypes.byref(iid), comtypes.CLSCTX_ALL, None).QueryInterface(
                    IAudioMeterInformation)
        except Exception:  # noqa: BLE001
            log.exception("Music meter unavailable")
            return
        last_apps, loud_t, opened = 0.0, 0.0, 0.0
        while True:
            now = time.time()
            try:
                if meter is None or now - opened > 60:          # follow a change of speakers/headphones
                    meter, opened = open_meter(), now
                self.level = float(meter.GetPeakValue())
            except Exception:  # noqa: BLE001
                meter, self.level = None, 0.0
            if now - last_apps > 2:
                last_apps = now
                try:
                    self.app = self._apps()
                except Exception:  # noqa: BLE001
                    self.app = False
            if self.level > 0.02:
                loud_t = now
            on = self.app and now - loud_t < 2.5                # (short quiet gaps between songs don't count)
            if on and not self.since:
                self.since = now
            elif not on:
                self.since = 0.0
            time.sleep(0.25)


POINT_REQ = ROOT / "data" / "buddy-point.json"
POINT_RES = ROOT / "data" / "buddy-point-result.json"
UIA_KINDS = {50000: "button", 50011: "menu item", 50019: "tab", 50005: "link", 50002: "checkbox",
             50013: "radio button", 50007: "list item", 50024: "tree item", 50003: "dropdown", 50004: "text box",
             50020: "text", 50010: "menu", 50031: "split button", 50021: "toolbar", 50018: "tab list",
             50006: "image", 50033: "pane", 50026: "group", 50025: "custom"}
CLICKY = {50000, 50011, 50019, 50005, 50002, 50013, 50007, 50024, 50003, 50004, 50031}


class ScreenFinder:
    """Finds a button / menu / tab in a window by the words on it, with Windows UI Automation (2026-12-15,
    "show me where"). Its own thread; no picture of the screen is taken."""

    def __init__(self) -> None:
        import threading
        self.jobs: queue.Queue = queue.Queue()
        self.results: queue.Queue = queue.Queue()
        threading.Thread(target=self._run, daemon=True, name="buddy-finder").start()

    @staticmethod
    def _norm(v: str) -> str:
        return " ".join(_re.sub(r"[^\w ]+", " ", (v or "").lower()).split())

    def _run(self) -> None:
        try:
            import comtypes
            import comtypes.client
            comtypes.CoInitialize()
            comtypes.client.GetModule("UIAutomationCore.dll")
            from comtypes.gen import UIAutomationClient as UIA
            uia = comtypes.client.CreateObject("{ff48dba4-60ef-4201-aa87-54103eef594e}",
                                               interface=UIA.IUIAutomation)
        except Exception:  # noqa: BLE001
            log.exception("Pointing isn't available")
            return
        while True:
            rid, hwnd, target = self.jobs.get()
            out: dict = {"id": rid, "found": "", "names": []}
            try:
                if target is None:                       # "learn about me": read the window's text
                    out = {"id": rid, "text": self._read(uia, hwnd)}
                else:
                    out.update(self._find(uia, hwnd, target))
            except Exception:  # noqa: BLE001
                log.exception("Pointing: search failed")
            self.results.put(out)

    def _read(self, uia, hwnd: int) -> str:
        """The text shown in a window: a web page's or document's text, else the labels and text in it.
        Password boxes are skipped."""
        root = uia.ElementFromHandle(hwnd)
        try:
            doc = root.FindFirst(4, uia.CreatePropertyCondition(30003, 50030))      # a document / web page
            if doc:
                from comtypes.gen import UIAutomationClient as UIA
                pat = doc.GetCurrentPattern(10014)
                if pat:
                    txt = pat.QueryInterface(UIA.IUIAutomationTextPattern).DocumentRange.GetText(6000)
                    if txt and len(txt.strip()) > 80:
                        return txt
        except Exception:  # noqa: BLE001
            pass
        cr = uia.CreateCacheRequest()
        for pid in (30005, 30003, 30019, 30022):        # name, type, is-password, off-screen
            cr.AddProperty(pid)
        arr = root.FindAllBuildCache(4, uia.CreateTrueCondition(), cr)
        out, seen, size = [], set(), 0
        for i in range(min(arr.Length if arr else 0, 4000)):
            el = arr.GetElement(i)
            try:
                if el.CachedIsPassword or el.CachedIsOffscreen:
                    continue
                name = " ".join((el.CachedName or "").split())
            except Exception:  # noqa: BLE001
                continue
            if len(name) < 3 or name in seen:
                continue
            seen.add(name)
            out.append(name)
            size += len(name)
            if size > 5000:
                break
        return " | ".join(out)

    def _find(self, uia, hwnd: int, target: str) -> dict:
        root = uia.ElementFromHandle(hwnd)
        cr = uia.CreateCacheRequest()
        for pid in (30005, 30003, 30001, 30022):        # name, control type, rectangle, off-screen
            cr.AddProperty(pid)
        t0 = time.time()
        arr = root.FindAllBuildCache(4, uia.CreateTrueCondition(), cr)
        n = arr.Length if arr else 0
        wr = root.CurrentBoundingRectangle
        win_area = max(1, (wr.right - wr.left) * (wr.bottom - wr.top))
        want = self._norm(target)
        words = want.split()
        best, best_score, names = None, 0, []
        for i in range(min(n, 6000)):
            el = arr.GetElement(i)
            try:
                if el.CachedIsOffscreen:
                    continue
                name = (el.CachedName or "").strip()
                if not name or len(name) > 120:
                    continue
                r = el.CachedBoundingRectangle
                w, h = r.right - r.left, r.bottom - r.top
                if w < 4 or h < 4:
                    continue
                ct = el.CachedControlType
            except Exception:  # noqa: BLE001
                continue
            nn = self._norm(name)
            if ct in CLICKY and nn not in names and len(names) < 60:
                names.append(name[:40])
            if not nn:
                continue
            if nn == want:
                score = 100
            elif nn.startswith(want + " ") or nn.endswith(" " + want):
                score = 80
            elif want in nn:
                score = 60
            elif words and all(wd in nn.split() for wd in words):
                score = 50
            else:
                continue
            score += 12 if ct in CLICKY else 0
            if w * h > win_area * 0.4:
                score -= 40                           # a whole panel, not the thing itself
            score -= min(10, len(nn) // 12)
            if score > best_score:
                best, best_score = (name, ct, (r.left, r.top, r.right, r.bottom)), score
        log.info("Pointing: looked at %d things in %.1f s for %r -> %s", n, time.time() - t0, target,
                 repr(best[0]) if best else "not found")
        if best and best_score >= 40:
            return {"found": best[0][:60], "kind": UIA_KINDS.get(best[1], "item"), "rect": best[2]}
        return {"names": names}


def render_pointer(rect, side: int, k: float, t: float):
    """A glowing ring round the thing, and an arrow pointing at it from `side` (-1 = from the left).
    Returns (image, x, y) in screen coordinates."""
    l, tp, r, b = rect
    m = round(10 * k)
    L = round(78 * k)
    ph = 0.5 + 0.5 * math.sin(t * 6)
    nudge = round(8 * k * ph)
    w = (r - l) + 2 * m + L
    h = max((b - tp) + 2 * m, round(60 * k))
    ox = (l - m - L) if side < 0 else (l - m)          # screen x of the image
    oy = (tp + b) // 2 - h // 2
    im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    rx0 = (L + m) if side < 0 else m
    ry0 = tp - oy
    box = [rx0 - round(4 * k), ry0 - round(4 * k), rx0 + (r - l) + round(4 * k), ry0 + (b - tp) + round(4 * k)]
    glow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    g = ImageDraw.Draw(glow)
    g.rounded_rectangle(box, radius=round(8 * k), outline=(0, 220, 255, int(150 + 100 * ph)), width=round(5 * k))
    cy = h // 2
    if side < 0:
        tip, tail = rx0 - round(8 * k) - nudge, round(4 * k) + 0
    else:
        tip, tail = rx0 + (r - l) + round(8 * k) + nudge, w - round(4 * k)
    head = round(18 * k) * (1 if side < 0 else -1)
    g.line([tail, cy, tip - head, cy], fill=(0, 220, 255, 255), width=round(9 * k))
    g.polygon([(tip, cy), (tip - head, cy - round(15 * k)), (tip - head, cy + round(15 * k))], fill=(0, 220, 255, 255))
    glow = glow.filter(ImageFilter.GaussianBlur(4 * k))
    im.alpha_composite(glow)
    d.rounded_rectangle(box, radius=round(8 * k), outline=(200, 248, 255, 255), width=max(2, round(2.5 * k)))
    d.line([tail, cy, tip - head, cy], fill=(225, 250, 255, 255), width=max(3, round(4 * k)))
    d.polygon([(tip, cy), (tip - head, cy - round(11 * k)), (tip - head, cy + round(11 * k))],
              fill=(235, 252, 255, 255))
    return im, ox, oy


def render_chip(k: float) -> Image.Image:
    font = _font(round(13 * k), True)
    probe = ImageDraw.Draw(Image.new("RGBA", (4, 4)))
    label = "Explain this"
    tw = int(probe.textlength(label, font=font))
    h = round(30 * k)
    w = tw + round(44 * k)
    im = _panel(w, h, h // 2, k, alpha=250)
    d = ImageDraw.Draw(im)
    cx, cy, r = round(16 * k), h / 2, 6 * k                       # a little four-point sparkle
    d.polygon([(cx, cy - r), (cx + r * 0.3, cy - r * 0.3), (cx + r, cy), (cx + r * 0.3, cy + r * 0.3), (cx, cy + r),
               (cx - r * 0.3, cy + r * 0.3), (cx - r, cy), (cx - r * 0.3, cy - r * 0.3)], fill=BLUE + (255,))
    d.text((round(28 * k), h / 2), label, font=font, fill=WHITE + (255,), anchor="lm")
    return im


SOUND_DIR = Path(__file__).resolve().parent / "cache" / "buddy-sounds"


def _make_sounds() -> None:
    """Soft little sounds, made here (no downloads): whoosh, pop, spin, cheer."""
    import wave
    SOUND_DIR.mkdir(parents=True, exist_ok=True)
    rate = 22050
    rng = np.random.default_rng(3)

    def save(name, x, vol):
        x = x / max(1e-6, float(np.max(np.abs(x)))) * vol
        p = SOUND_DIR / f"{name}.wav"
        with wave.open(str(p), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(rate)
            w.writeframes((x * 32767).astype(np.int16).tobytes())

    def env(n, a=0.08, r=0.5):
        e = np.ones(n)
        na, nr = int(n * a), int(n * r)
        e[:na] = np.linspace(0, 1, na)
        e[-nr:] *= np.linspace(1, 0, nr) ** 2
        return e

    def windy(sec, f0, f1):                              # noise through a sweeping band filter
        n = int(rate * sec)
        noise = rng.standard_normal(n)
        out = np.zeros(n)
        y1 = y2 = 0.0
        freqs = np.linspace(f0, f1, n)
        for i in range(n):
            w0 = 2 * math.pi * freqs[i] / rate
            r = 0.985
            y = noise[i] * 0.05 + 2 * r * math.cos(w0) * y1 - r * r * y2
            out[i], y2, y1 = y, y1, y
        return out * env(n, 0.25, 0.6)

    t = lambda sec: np.arange(int(rate * sec)) / rate  # noqa: E731
    save("whoosh", windy(0.55, 300, 1400), 0.22)
    save("spin", windy(0.8, 500, 2600) + 0.3 * windy(0.8, 2600, 500), 0.22)
    tt = t(0.13)
    save("pop", np.sin(2 * math.pi * (700 + 900 * tt / 0.13) * tt) * env(len(tt), 0.05, 0.7), 0.2)
    notes = []
    for f in (660, 830, 990, 1320):
        tt = t(0.11)
        notes.append((np.sin(2 * math.pi * f * tt) + 0.3 * np.sin(4 * math.pi * f * tt)) * env(len(tt), 0.05, 0.6))
    save("cheer", np.concatenate(notes), 0.2)
    tt = t(1.4)                                          # purr: a soft low rumble
    rumble = np.sin(2 * math.pi * 95 * tt) * (0.55 + 0.45 * np.sin(2 * math.pi * 24 * tt)) \
        + 0.25 * rng.standard_normal(len(tt)) * (0.5 + 0.5 * np.sin(2 * math.pi * 24 * tt))
    save("purr", rumble * env(len(tt), 0.2, 0.4), 0.16)
    tt = t(0.05)
    save("click", np.sin(2 * math.pi * 1500 * tt) * env(len(tt), 0.02, 0.8), 0.12)
    notes = []
    for f in (520, 415):                                 # a soft "aww" for losing
        tt = t(0.18)
        notes.append(np.sin(2 * math.pi * f * tt) * env(len(tt), 0.05, 0.6))
    save("aww", np.concatenate(notes), 0.16)


def weather_now() -> dict | None:
    """Current weather in the home city (CITY= in JARVIS-SETTINGS.txt) from Open-Meteo - the same free
    service Jarvis's weather tool uses. Only the city's coordinates are sent."""
    import urllib.parse
    import urllib.request
    city = ""
    try:
        for line in (ROOT / "JARVIS-SETTINGS.txt").read_text(encoding="utf-8-sig").splitlines():
            if line.strip().upper().startswith("CITY="):
                city = line.split("=", 1)[1].split("#")[0].strip()
    except OSError:
        pass
    if not city:
        return None
    g = None
    try:
        g = json.loads((ROOT / "data" / "geocode-cache.json").read_text(encoding="utf-8")).get(city.lower())
    except (OSError, ValueError):
        pass
    if not g:
        q = urllib.parse.quote(city)
        res = json.load(urllib.request.urlopen(
            f"https://geocoding-api.open-meteo.com/v1/search?count=1&language=en&name={q}", timeout=15))
        g = (res.get("results") or [None])[0]
        if not g:
            return None
    w = json.load(urllib.request.urlopen(
        "https://api.open-meteo.com/v1/forecast?timezone=auto"
        f"&latitude={g['latitude']}&longitude={g['longitude']}&current=temperature_2m,weather_code,is_day",
        timeout=15))
    return w.get("current")


def window_info(h) -> tuple[str, str]:
    """(title, exe name) of a window."""
    u, k = ctypes.windll.user32, ctypes.windll.kernel32
    buf = ctypes.create_unicode_buffer(300)
    u.GetWindowTextW(h, buf, 300)
    pid = wintypes.DWORD()
    u.GetWindowThreadProcessId(h, ctypes.byref(pid))
    exe = ""
    hp = k.OpenProcess(0x1000, False, pid.value)          # PROCESS_QUERY_LIMITED_INFORMATION
    if hp:
        try:
            pb = ctypes.create_unicode_buffer(520)
            n = wintypes.DWORD(520)
            if k.QueryFullProcessImageNameW(hp, 0, pb, ctypes.byref(n)):
                exe = Path(pb.value).name.lower()
        finally:
            k.CloseHandle(hp)
    return buf.value, exe


import re as _re  # noqa: E402
RAIN_CODES = set(range(51, 68)) | set(range(80, 83)) | set(range(95, 100))   # drizzle, rain, showers, storms
EXAM_RE = _re.compile(r"\b(exam|examly|proctor\w*|assessment|mettl|online test|mock test|test portal|"
                      r"amcat|cocubes|safe exam browser)\b", _re.I)


def learned_fact(day: str) -> tuple[str, str] | None:
    """(subject, fact) picked from today's daily-learning digest (Desktop\\...\\Jarvis learned\\<day>.md)."""
    import re
    home = Path.home()
    for desk in (home / "OneDrive" / "Desktop", home / "Desktop"):
        for folder in (desk / "Jarvis learned", desk / "Jarvis documents" / "Jarvis learned"):
            f = folder / f"{day}.md"
            if not f.exists():
                continue
            try:
                text = f.read_text(encoding="utf-8")
            except OSError:
                continue
            facts, subject = [], ""
            for line in text.splitlines():
                if line.startswith("## "):
                    subject = line[3:].strip()
                    if subject.lower().startswith("new features in ai"):
                        subject = "AI news"
                m = re.match(r"\s*-\s+\*\*(.+?)\*\*:?\s*(.*)", line)
                if m:
                    body = re.sub(r"\s*\(\[source\]\([^)]*\)\)\s*$", "", m.group(2)).strip()
                    if body:
                        facts.append((subject or "Today", body))
            if facts:
                return random.choice(facts)
    return None


NUDGE_STATE = ROOT / "data" / "buddy-nudges.json"
REMINDERS = ROOT / "data" / "reminders.json"
DEADLINES = ROOT / "data" / "deadlines.json"


# The newest lesson the board showed: the voice bar speaks its step-by-step script (2026-12-11).
LAST_LESSON: dict = {"t": 0.0, "say": "", "id": ""}


def aside_active() -> bool:
    try:
        return time.time() - ASIDE.stat().st_mtime < 10
    except OSError:
        return False


# ---------------------------------------------------------------------------
# Drawing helpers
# ---------------------------------------------------------------------------
def to_bgra(img: Image.Image) -> bytes:
    """RGBA image -> premultiplied BGRA bytes for UpdateLayeredWindow."""
    a = np.asarray(img.convert("RGBA"), dtype=np.uint16)
    out = np.empty(a.shape, dtype=np.uint8)
    al = a[..., 3]
    out[..., 0] = a[..., 2] * al // 255
    out[..., 1] = a[..., 1] * al // 255
    out[..., 2] = a[..., 0] * al // 255
    out[..., 3] = al
    return out.tobytes()


def _font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    for name in (("seguisb.ttf", "segoeuib.ttf") if bold else ("segoeui.ttf",)):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def has_tamil(text: str) -> bool:
    return any("\u0b80" <= c <= "\u0bff" for c in text)


def gdi_text(text: str, px: int, color) -> Image.Image:
    """Text drawn by Windows itself (Nirmala UI), which arranges Tamil letters properly - Pillow here can't.
    Returns an RGBA image of the text in `color`."""
    gdi = ctypes.windll.gdi32
    vp = ctypes.c_void_p
    gdi.CreateCompatibleDC.restype = vp
    gdi.CreateCompatibleDC.argtypes = [vp]
    gdi.CreateFontW.restype = vp
    gdi.SelectObject.restype = vp
    gdi.SelectObject.argtypes = [vp, vp]
    gdi.CreateDIBSection.restype = vp
    gdi.DeleteObject.argtypes = [vp]
    gdi.DeleteDC.argtypes = [vp]
    gdi.GetTextExtentPoint32W.argtypes = [vp, wintypes.LPCWSTR, ctypes.c_int, ctypes.POINTER(wintypes.SIZE)]
    gdi.TextOutW.argtypes = [vp, ctypes.c_int, ctypes.c_int, wintypes.LPCWSTR, ctypes.c_int]
    gdi.SetBkMode.argtypes = [vp, ctypes.c_int]
    gdi.SetTextColor.argtypes = [vp, wintypes.DWORD]

    class BMIH(ctypes.Structure):
        _fields_ = [("biSize", wintypes.DWORD), ("biWidth", ctypes.c_long), ("biHeight", ctypes.c_long),
                    ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                    ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", ctypes.c_long),
                    ("biYPelsPerMeter", ctypes.c_long), ("biClrUsed", wintypes.DWORD),
                    ("biClrImportant", wintypes.DWORD)]

    gdi.CreateDIBSection.argtypes = [vp, ctypes.POINTER(BMIH), ctypes.c_uint, ctypes.POINTER(vp), vp, wintypes.DWORD]
    hdc = gdi.CreateCompatibleDC(None)
    font = gdi.CreateFontW(-px, 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, 4, 0, "Nirmala UI")   # 4 = antialiased
    old_f = gdi.SelectObject(hdc, font)
    sz = wintypes.SIZE()
    gdi.GetTextExtentPoint32W(hdc, text, len(text), ctypes.byref(sz))
    w, h = max(1, sz.cx + 6), max(1, sz.cy + 6)
    bmi = BMIH(ctypes.sizeof(BMIH), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
    bits = vp()
    dib = gdi.CreateDIBSection(hdc, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0)
    old_b = gdi.SelectObject(hdc, dib)
    try:
        gdi.SetBkMode(hdc, 1)
        gdi.SetTextColor(hdc, 0xFFFFFF)
        gdi.TextOutW(hdc, 3, 3, text, len(text))
        gdi.GdiFlush()
        arr = np.frombuffer(ctypes.string_at(bits, w * h * 4), np.uint8).reshape(h, w, 4)
        alpha = Image.fromarray(arr[..., 1].copy())
    finally:
        gdi.SelectObject(hdc, old_b)
        gdi.SelectObject(hdc, old_f)
        gdi.DeleteObject(dib)
        gdi.DeleteObject(font)
        gdi.DeleteDC(hdc)
    img = Image.new("RGBA", (w, h), tuple(color) + (0,))
    img.putalpha(alpha)
    return img


def _wrap(draw: ImageDraw.ImageDraw, text: str, font, width: int) -> list[str]:
    lines: list[str] = []
    for para in str(text).replace("\r", "").split("\n"):
        words, cur = para.split(), ""
        if not words:
            lines.append("")
            continue
        for w in words:
            trial = f"{cur} {w}".strip()
            if draw.textlength(trial, font=font) <= width or not cur:
                cur = trial
            else:
                lines.append(cur)
                cur = w
        lines.append(cur)
    return lines


def _glow(layer: Image.Image, radius: float, strength: float = 1.0) -> Image.Image:
    """layer + a soft blurred copy of itself under it (the "hologram" glow)."""
    w, h = layer.size                       # blurred at a quarter size: same look, ~10x cheaper
    g = layer.reduce(4).filter(ImageFilter.GaussianBlur(max(1.0, radius / 4))).resize((w, h), Image.BILINEAR)
    if strength != 1.0:
        r, gg, b, a = g.split()
        a = a.point(lambda v: min(255, int(v * strength)))
        g = Image.merge("RGBA", (r, gg, b, a))
    return Image.alpha_composite(g, layer)


_RIM_LUT = [min(200, int(v * 1.1)) for v in range(256)]
_EDGE_LUT = [min(110, v) for v in range(256)]
_ZFONTS: dict = {}


def _mix(c1, c2, t: float):
    return tuple(int(a + (b - a) * t) for a, b in zip(c1, c2))


# ---------------------------------------------------------------------------
# Characters: frame(t, level, mode, look) -> RGBA image of size x size.
#   level = loudness of his voice 0..1, mode = idle|listening|thinking|speaking,
#   look = (-1..1, -1..1) where the mouse pointer is, for the eyes.
# ---------------------------------------------------------------------------
class Robot:
    """Little robot (redrawn 2026-12-11 in the style the user showed in a screen recording; drawn here
    from shapes, not copied): glossy white head with two tall ear-antennae, a dark visor with glowing
    square eyes and a small smile, cyan ear lights, a blue chest panel with a glowing core, flipper arms
    and a cyan rim glow. Animations: bob, blink, a happy arm-flap now and then (eyes squint), arms up
    while listening, antennae wiggle and eyes scan while thinking, and while speaking the mouth opens
    with his voice and the arms gesture."""

    WHITE_TOP, WHITE_BOT = (252, 253, 255), (188, 194, 204)
    BLUE_TOP, BLUE_BOT = (178, 214, 246), (58, 138, 204)
    VISOR_TOP, VISOR_BOT = (44, 48, 58), (12, 14, 18)
    CYAN = (120, 240, 255)
    EYE = (196, 252, 255)
    RIM = (0, 225, 255)
    # mood colours (2026-12-15): his glow, eyes and ear lights - blue normally, warm orange late at night,
    # green after you finish something
    TINTS = {"": ((120, 240, 255), (196, 252, 255), (0, 225, 255)),
             "night": ((255, 176, 96), (255, 222, 170), (255, 140, 40)),
             "done": ((130, 255, 170), (205, 255, 220), (40, 230, 120)),
             "friend": ((255, 150, 215), (255, 222, 242), (255, 105, 200))}

    def set_tint(self, name: str) -> None:
        self.tint_to = self.TINTS.get(name, self.TINTS[""])

    def _tint_step(self) -> None:
        to = getattr(self, "tint_to", None)
        if not to:
            return
        cur = (self.CYAN, self.EYE, self.RIM)
        new = tuple(tuple(int(round(c + (t_ - c) * 0.12)) if abs(t_ - c) > 2 else t_ for c, t_ in zip(a, b))
                    for a, b in zip(cur, to))
        self.CYAN, self.EYE, self.RIM = new
        if new == to:
            self.tint_to = None

    def __init__(self, size: int) -> None:
        self.size = size
        # Drawn at ~2.6x (small sizes) and shrunk with a sharp filter, so he stays crisp when small (2026-12-15).
        u = self.u = int(size * (2.6 if size <= 90 else 2.0))
        self.H = int(u * ROBOT_CANVAS)                 # taller canvas: ear-antennae on top, his jet flame below
        self.next_blink = time.time() + 2.5
        self.next_flap = time.time() + 4
        self.flap_t0 = 0.0
        self.arm = [8.0, 8.0]
        self.lvl = 0.0
        self.prev_mode = "idle"
        self.point_side = 1          # teaching: which side the lesson board is on (+1 right, -1 left)
        self.walking = False         # gliding over to the board / back home
        # 2026-12-15 ("more alive"): little idle moves, a head tilt, and the time the mode last changed
        self.next_idle = time.time() + 6
        self.idle_kind, self.idle_t0 = "", 0.0
        self.tilt = 0.0
        self.lean = 0.0              # -1..1: how fast he's moving left/right (set by the buddy each frame)
        self.mode_t0 = time.time()
        self.z_font = _font(max(8, int(u * 0.09)), True)
        self.hat = ""                # seasonal look (2026-12-15): "santa", "party", "band" (exam-day headband)
        self.wear = ""               # weather look: "umbrella", "shades", "scarf"
        self.prop = ""               # "popcorn" while you watch YouTube
        self.dance = False           # music is playing: he dances (2026-12-15)
        self.pet_until = 0.0         # being petted (mouse rubbed over his head): happy eyes and hearts
        self.spin = 0.0              # extra turn in degrees during a trick (set by the buddy)
        self.timer_frac = None       # 0..1 of a running timer: a ring round his chest light

        def grad(top, bot):
            H = self.H
            g = Image.new("RGB", (1, H))
            for y in range(H):
                g.putpixel((0, y), _mix(top, bot, y / (H - 1)))
            return g.resize((u, H)).convert("RGBA")

        self.g_white = grad(self.WHITE_TOP, self.WHITE_BOT)
        self.g_blue = grad(self.BLUE_TOP, self.BLUE_BOT)
        self.g_visor = grad(self.VISOR_TOP, self.VISOR_BOT)

    # shapes ---------------------------------------------------------------------------------
    @staticmethod
    def _ellipse(cx, cy, a, b, ang, n=28):
        ca, sa = math.cos(ang), math.sin(ang)
        return [(cx + a * math.cos(t) * ca - b * math.sin(t) * sa, cy + a * math.cos(t) * sa + b * math.sin(t) * ca)
                for t in (i * math.tau / n for i in range(n))]

    def _limb(self, px, py, deg, side, length, width):
        """Ellipse hanging from a pivot: deg 0 = straight down, rising outward (side -1 left, +1 right);
        negative deg = pointing up (antennae)."""
        r = math.radians(deg)
        dx, dy = side * math.sin(r), math.cos(r)
        cx, cy = px + dx * length * 0.45, py + dy * length * 0.45
        return self._ellipse(cx, cy, length / 2, width / 2, math.atan2(dy, dx))

    def _paint(self, im, grad, draw_mask):
        m = Image.new("L", im.size, 0)
        draw_mask(ImageDraw.Draw(m))
        im.paste(grad, (0, 0), m)
        return m

    def _draw_extras(self, d, P, B, t, ox, oy) -> None:
        w = max(1, round(P(0.008)))
        if self.wear == "shades":                        # cool sunglasses over his eyes
            for side in (-1, 1):
                cx, cy = 0.5 + side * 0.087 + ox, 0.252 + oy
                d.rounded_rectangle([P(cx - 0.068), B(cy - 0.05), P(cx + 0.068), B(cy + 0.045)], radius=P(0.025),
                                    fill=(10, 12, 16, 250), outline=(200, 210, 225, 255), width=w)
                d.line([(P(cx - 0.04), B(cy - 0.025)), (P(cx - 0.015), B(cy - 0.035))], fill=(170, 190, 210, 255),
                       width=w)
            d.line([(P(0.5 - 0.02 + ox), B(0.245 + oy)), (P(0.5 + 0.02 + ox), B(0.245 + oy))],
                   fill=(200, 210, 225, 255), width=w * 2)
        elif self.wear == "umbrella":                    # a striped umbrella floating over his head, with raindrops
            sway = 0.015 * math.sin(t * 1.4)
            cx = 0.5 + sway
            box = [P(cx - 0.36), B(-0.075), P(cx + 0.36), B(0.215)]
            cols = ((70, 150, 235, 255), (235, 245, 255, 255))
            for i in range(6):                           # panels in two colours
                d.pieslice(box, 180 + i * 30, 180 + (i + 1) * 30, fill=cols[i % 2])
            d.arc(box, 180, 360, fill=(40, 100, 180, 255), width=w * 2)
            d.line([(P(cx - 0.36), B(0.07)), (P(cx + 0.36), B(0.07))], fill=(40, 100, 180, 255), width=w * 2)
            d.line([(P(cx), B(-0.075)), (P(cx), B(-0.1))], fill=(60, 60, 70, 255), width=w * 2)
            for i in range(6):                           # raindrops falling past the edges
                ph = (t * 1.3 + i / 6) % 1.0
                x = cx + (-0.38 if i % 2 else 0.38) + 0.015 * (i // 2)
                y = 0.08 + 0.55 * ph
                d.line([(P(x), B(y)), (P(x - 0.008), B(y + 0.04))], fill=(150, 210, 255, int(230 * (1 - ph))),
                       width=w * 2)
        elif self.wear == "scarf":                       # a cosy striped scarf
            d.rounded_rectangle([P(0.37), B(0.43), P(0.63), B(0.5)], radius=P(0.03), fill=(214, 48, 60, 255))
            for x in (0.42, 0.5, 0.58):
                d.line([(P(x), B(0.435)), (P(x), B(0.495))], fill=(250, 240, 240, 255), width=w * 2)
            fl = 0.015 * math.sin(t * 3)
            d.polygon([(P(0.56), B(0.48)), (P(0.63), B(0.48)), (P(0.66 + fl), B(0.63)), (P(0.59 + fl), B(0.63))],
                      fill=(200, 40, 52, 255))
        if self.prop == "popcorn":                       # a striped popcorn tub in his arm
            x0, y0, x1, y1 = 0.12, 0.6, 0.3, 0.8
            d.polygon([(P(x0), B(y0)), (P(x1), B(y0)), (P(x1 - 0.025), B(y1)), (P(x0 + 0.025), B(y1))],
                      fill=(250, 250, 250, 255))
            for i in range(3):
                xa = x0 + 0.03 + i * 0.06
                d.polygon([(P(xa), B(y0)), (P(xa + 0.03), B(y0)), (P(xa + 0.025), B(y1)), (P(xa + 0.005), B(y1))],
                          fill=(220, 40, 50, 255))
            for i, (px, py) in enumerate(((0.15, 0.585), (0.2, 0.57), (0.25, 0.585), (0.18, 0.555), (0.27, 0.56))):
                bob = 0.006 * math.sin(t * 6 + i)
                d.ellipse([P(px - 0.028), B(py - 0.028 + bob), P(px + 0.028), B(py + 0.028 + bob)],
                          fill=(255, 236, 160, 255), outline=(230, 200, 110, 255), width=1)

    def _draw_hat(self, d, P, B, t, mode) -> None:
        w = max(1, round(P(0.008)))
        if self.hat == "santa":                          # red Santa hat flopping to one side, white fur, pom-pom
            sway = 0.012 * math.sin(t * 1.6)
            d.polygon([(P(0.27), B(0.125)), (P(0.73), B(0.125)), (P(0.66 + sway), B(0.0)),
                       (P(0.80 + sway), B(-0.035))], fill=(214, 38, 48, 255))
            d.polygon([(P(0.27), B(0.125)), (P(0.50), B(0.02)), (P(0.66 + sway), B(0.0))], fill=(232, 52, 60, 255))
            d.rounded_rectangle([P(0.245), B(0.095), P(0.755), B(0.15)], radius=P(0.027), fill=(250, 250, 252, 255),
                                outline=(215, 220, 228, 255), width=w)
            r = 0.04
            d.ellipse([P(0.80 + sway - r), B(-0.035 - r), P(0.80 + sway + r), B(-0.035 + r)], fill=(250, 250, 252, 255))
        elif self.hat == "party":                        # striped party cone with a pom-pom
            d.polygon([(P(0.36), B(0.12)), (P(0.64), B(0.12)), (P(0.53), B(-0.07))], fill=(255, 196, 46, 255))
            for i, col in enumerate(((236, 64, 122), (76, 195, 255))):
                y0 = 0.075 - i * 0.065
                d.line([(P(0.385 + i * 0.04), B(y0 + 0.02)), (P(0.615 - i * 0.05), B(y0 - 0.01))],
                       fill=col + (255,), width=max(2, round(P(0.02))))
            r = 0.032
            d.ellipse([P(0.53 - r), B(-0.07 - r), P(0.53 + r), B(-0.07 + r)], fill=(236, 64, 122, 255))
        elif self.hat == "band":                         # exam day: a determined red headband with tails
            d.rounded_rectangle([P(0.225), B(0.108), P(0.775), B(0.142)], radius=P(0.012), fill=(222, 44, 56, 255))
            fl = 0.02 * math.sin(t * 5)
            d.polygon([(P(0.77), B(0.115)), (P(0.87), B(0.10 + fl)), (P(0.86), B(0.13 + fl)), (P(0.77), B(0.138))],
                      fill=(200, 36, 48, 255))
            d.polygon([(P(0.77), B(0.125)), (P(0.85), B(0.16 - fl)), (P(0.83), B(0.18 - fl)), (P(0.765), B(0.14))],
                      fill=(200, 36, 48, 255))

    # frame ------------------------------------------------------------------------------------
    def frame(self, t: float, level: float, mode: str, look) -> Image.Image:
        u = self.u
        P = lambda v: v * u  # noqa: E731
        now = time.time()
        self._tint_step()
        self.lvl += (level - self.lvl) * 0.5
        lv = self.lvl
        if mode != self.prev_mode:
            if mode == "listening":                     # a little hello when you start talking to him
                self.flap_t0 = now
            self.prev_mode, self.mode_t0 = mode, now
        since = now - self.mode_t0
        if self.dance and mode in ("idle", "sleep", "happy") and not self.walking:
            mode = "dance"
        petted = now < self.pet_until and mode in ("idle", "sleep", "happy", "dance", "yawn")
        if petted:
            mode = "happy"
        # idle moves now and then: look around, a little hop, or a curious head tilt
        if mode == "idle" and now > self.next_idle and now - self.flap_t0 > 2:
            self.idle_kind, self.idle_t0 = random.choice(("look", "hop", "tilt", "tilt")), now
            self.next_idle = now + random.uniform(6, 13)
        ip = (now - self.idle_t0) / 2.4 if mode == "idle" else 9
        idle_e = math.sin(math.pi * ip) if 0 <= ip < 1 else 0.0
        if idle_e == 0.0:
            self.idle_kind = "" if ip >= 1 else self.idle_kind
        # happy arm flap now and then when idle (like the clip: arms out, eyes squint, back down)
        if mode == "idle" and now > self.next_flap:
            self.flap_t0, self.next_flap = now, now + random.uniform(9, 16)
        fl = (now - self.flap_t0) / 1.8
        flap = math.sin(math.pi * min(1.0, fl)) ** 0.7 if 0 <= fl < 1 else 0.0
        # arm targets (degrees out from hanging down)
        if mode == "wave":                              # hello! one arm waving high
            tl, tr = 12 + 4 * math.sin(t * 3), 122 + 22 * math.sin(t * 12)
        elif mode == "yawn":                            # a big stretch with both arms
            e = math.sin(math.pi * min(1.0, since / 2.8))
            tl = tr = 10 + 125 * e
        elif mode == "sleep":
            tl = tr = 4 + 1.5 * math.sin(t * 0.9)
        elif mode == "dance":                           # arms pump up and down in turn, to the beat
            beat = t * 7.0
            tl = 70 + 60 * math.sin(beat)
            tr = 70 + 60 * math.sin(beat + math.pi)
        elif mode == "happy":                           # you came close: arms out a little
            tl = tr = 22 + 5 * math.sin(t * 3)
        elif mode == "teach":                           # pointing at the lesson board, the other arm talks
            point = 96 + 10 * math.sin(t * 2.2) + 14 * lv
            other = 12 + 36 * lv + 8 * math.sin(t * 4.6)
            tl, tr = (other, point) if self.point_side > 0 else (point, other)
        elif mode == "speaking":
            tl = 14 + 50 * lv + 10 * math.sin(t * 5.2)
            tr = 14 + 50 * lv + 10 * math.sin(t * 4.3 + 1.7)
        elif self.walking:                              # arms swing while he walks
            tl = 16 + 12 * math.sin(t * 9)
            tr = 16 - 12 * math.sin(t * 9)
        elif mode == "listening":
            tl = tr = 24 + 4 * math.sin(t * 2.5)
        elif mode == "thinking":
            tl, tr = 10 + 2 * math.sin(t * 2), 48 + 6 * math.sin(t * 3)
        elif mode == "look":                            # one arm up shading his eyes, peering at the screen
            tl, tr = 12 + 3 * math.sin(t * 2), 128 + 6 * math.sin(t * 2.4)
        elif mode == "cards":                           # holding up a card he is writing
            tl, tr = 30 + 4 * math.sin(t * 3), 40 + 2 * math.sin(t * 2)
        else:
            tl = tr = 7 + 3 * math.sin(t * 1.4)
        tl, tr = tl + 62 * flap, tr + 62 * flap
        self.arm[0] += (tl - self.arm[0]) * 0.35
        self.arm[1] += (tr - self.arm[1]) * 0.35
        bob = math.sin(t * 2.0) * 0.012 + (0.01 * flap) + (abs(math.sin(t * 9)) * -0.02 if self.walking else 0)
        if mode == "sleep":                             # slow, deep breathing
            bob = math.sin(t * 0.9) * 0.008 + 0.012
        elif mode == "wave":
            bob -= 0.012 * abs(math.sin(t * 6))
        elif mode == "dance":                           # bounce on every beat
            bob -= 0.045 * abs(math.sin(t * 3.5))
        if self.idle_kind == "hop":
            bob -= 0.06 * abs(math.sin(math.pi * 2 * min(1.0, max(0.0, ip))))
        want_tilt = 0.0
        if self.idle_kind == "tilt":
            want_tilt = 10 * idle_e * (1 if int(self.idle_t0) % 2 else -1)
        elif mode == "happy":
            want_tilt = 6 * math.sin(t * 1.5)
        elif mode == "dance":                           # sway side to side
            want_tilt = 13 * math.sin(t * 1.75)
        elif mode == "sleep":
            want_tilt = 5
        # Moving (flying somewhere, being dragged, following the mouse): lean into the direction of travel,
        # more the faster he goes (2026-12-15, "make him lean in the direction of travel").
        if abs(self.lean) > 0.04:
            want_tilt = -18 * self.lean
        self.tilt += (want_tilt - self.tilt) * 0.25
        B = lambda v: P(v + bob + 0.085)  # noqa: E731   (y positions bob together)
        H = self.H

        im = Image.new("RGBA", (u, H), (0, 0, 0, 0))
        emit = Image.new("RGBA", (u, H), (0, 0, 0, 0))        # glowing parts
        de = ImageDraw.Draw(emit)
        # All the white parts go into one mask and are painted in one go (much faster than one by one).
        white = Image.new("L", (u, H), 0)
        dw = ImageDraw.Draw(white)
        for side, ang in ((-1, self.arm[0]), (1, self.arm[1])):          # arms
            dw.polygon(self._limb(P(0.5 + side * 0.205), B(0.585), ang, side, P(0.30), P(0.115)), fill=255)
        # antennae (tall ears), wiggling while he thinks, drooping while he sleeps
        wig = 6 * math.sin(t * 9) if mode == "thinking" else 2 * math.sin(t * 1.7)
        droop = 16 if mode == "sleep" else (-6 if mode in ("wave", "happy") else 0)
        for side in (-1, 1):
            dw.polygon(self._limb(P(0.5 + side * 0.215), B(0.135), 180 - 14 - droop - side * wig * 0.5, side,
                                  P(0.20), P(0.06)), fill=255)
        dw.rounded_rectangle([P(0.445), B(0.44), P(0.555), B(0.53)], radius=P(0.02), fill=255)       # neck
        body = Image.new("L", (u, H), 0)
        db = ImageDraw.Draw(body)
        db.rounded_rectangle([P(0.285), B(0.50), P(0.715), B(0.80)], radius=P(0.09), fill=255)
        db.ellipse([P(0.27), B(0.57), P(0.73), B(0.945)], fill=255)
        dw.rounded_rectangle([P(0.215), B(0.10), P(0.785), B(0.465)], radius=P(0.11), fill=255)       # head
        white = ImageChops.lighter(white, body)
        im.paste(self.g_white, (0, 0), white)
        # chest panel (blue V) with a collar line, clipped to the body
        chest = Image.new("L", (u, H), 0)
        ImageDraw.Draw(chest).polygon([(P(0.30), B(0.51)), (P(0.70), B(0.51)), (P(0.635), B(0.735)),
                                       (P(0.365), B(0.735))], fill=255)
        ImageDraw.Draw(chest).ellipse([P(0.365), B(0.69), P(0.635), B(0.775)], fill=255)
        chest = ImageChops.multiply(chest, body)
        im.paste(self.g_blue, (0, 0), chest)
        d = ImageDraw.Draw(im)
        d.arc([P(0.37), B(0.47), P(0.63), B(0.565)], 20, 160, fill=(235, 243, 252, 255), width=max(1, round(P(0.008))))
        d.arc([P(0.285), B(0.86), P(0.715), B(0.93)], 30, 150, fill=(170, 176, 186, 255), width=max(1, round(P(0.006))))
        d.ellipse([P(0.27), B(0.105), P(0.6), B(0.15)], fill=(255, 255, 255, 120))          # shine
        visor = Image.new("L", (u, H), 0)
        ImageDraw.Draw(visor).rounded_rectangle([P(0.255), B(0.145), P(0.745), B(0.395)], radius=P(0.075), fill=255)
        im.paste(self.g_visor, (0, 0), visor)
        if self.hat and not (self.hat in ("santa", "party") and self.wear == "umbrella"):
            self._draw_hat(ImageDraw.Draw(im), P, B, t, mode)
        d.rounded_rectangle([P(0.255), B(0.145), P(0.745), B(0.395)], radius=P(0.075),
                            outline=(92, 98, 110, 255), width=max(1, round(P(0.006))))
        # ear lights
        for side in (-1, 1):
            x = 0.5 + side * 0.29
            de.rounded_rectangle([P(x - 0.018), B(0.20), P(x + 0.018), B(0.345)], radius=P(0.015),
                                 fill=(self.CYAN if mode != "sleep" else (40, 110, 130)) + (255,))
        # eyes: blink, happy squint during a flap, look at the mouse, scan while thinking
        blink = 1.0
        if now > self.next_blink:
            k = (now - self.next_blink) / 0.17
            blink = abs(1 - 2 * min(1.0, k)) if k < 1 else 1.0
            if k >= 1:
                self.next_blink = now + random.uniform(2.5, 5.5)
        if flap > 0.35:
            blink = 0.0
        lx, ly = look
        ox = lx * 0.03 + (0.03 * math.sin(t * 3) if mode == "thinking" else 0)
        if self.idle_kind == "look":                    # looking around the room
            ox = 0.05 * math.sin(math.tau * min(1.0, max(0.0, ip)))
        oy = ly * 0.012 - (0.015 if mode == "thinking" else 0)
        if mode == "look":                              # reading the screen: eyes sweep side to side
            ox, oy = 0.045 * math.sin(t * 2.6), 0.004 * math.sin(t * 5.2)
        elif mode == "cards":                           # eyes down on the card
            ox, oy = 0.025, 0.018
        elif mode == "teach":                           # glances at the board, then back at you
            ox, oy = (0.04 * self.point_side if math.sin(t * 0.9) > -0.2 else 0.0), 0.0
        elif self.walking:
            ox, oy = 0.035 * self.point_side, 0.0
        eh = (0.095 if mode in ("listening", "look") else 0.085) * max(0.0, blink)
        closed = mode == "sleep" or (mode == "yawn" and 0.15 < since < 2.6)
        smiling = mode in ("wave", "happy") and blink > 0.3
        for side in (-1, 1):
            cx, cy = 0.5 + side * 0.087 + ox, 0.252 + oy
            if closed:                                     # asleep / mid-yawn: soft closed lids
                de.arc([P(cx - 0.042), B(cy - 0.035), P(cx + 0.042), B(cy + 0.02)], 20, 160,
                       fill=(self.EYE if mode != "sleep" else (120, 200, 215)) + (255,), width=max(2, round(P(0.014))))
            elif smiling:                                  # happy eyes: little upside-down U's
                de.arc([P(cx - 0.042), B(cy - 0.02), P(cx + 0.042), B(cy + 0.05)], 200, 340,
                       fill=self.EYE + (255,), width=max(2, round(P(0.016))))
            elif eh < 0.02:                                  # closed / happy: a flat line
                de.rounded_rectangle([P(cx - 0.045), B(cy - 0.007), P(cx + 0.045), B(cy + 0.007)], radius=P(0.007),
                                     fill=self.EYE + (255,))
            else:
                de.rounded_rectangle([P(cx - 0.045), B(cy - eh / 2), P(cx + 0.045), B(cy + eh / 2)],
                                     radius=P(0.018), fill=self.EYE + (255,))
        # mouth: a small smile; while speaking it opens with his voice
        mx, my = 0.5 + ox * 0.6, 0.335 + oy * 0.5
        lw = max(2, round(P(0.009)))
        if mode == "yawn" and since < 2.8:              # a big yawn
            e = math.sin(math.pi * min(1.0, since / 2.8))
            h, w = 0.01 + 0.05 * e, 0.022 + 0.012 * e
            de.ellipse([P(mx - w), B(my - h * 0.4), P(mx + w), B(my + h)], fill=(30, 110, 130, 255),
                       outline=self.CYAN + (255,), width=lw)
        elif mode == "sleep":
            de.ellipse([P(mx - 0.01), B(my - 0.004), P(mx + 0.01), B(my + 0.012)], outline=(90, 180, 200, 255),
                       width=max(1, lw - 1))
        elif mode in ("wave", "happy"):                 # a wide smile
            de.arc([P(mx - 0.05), B(my - 0.045), P(mx + 0.05), B(my + 0.03)], 20, 160, fill=self.CYAN + (255,),
                   width=lw)
        elif mode in ("speaking", "teach") and lv > 0.04:
            h = 0.008 + 0.05 * min(1.0, lv * 1.3)
            w = 0.034 + 0.012 * min(1.0, lv)
            de.rounded_rectangle([P(mx - w), B(my - h * 0.35), P(mx + w), B(my + h)], radius=max(1, int(P(min(2 * w, 1.35 * h)) / 2) - 1),
                                 fill=(40, 150, 175, 255), outline=self.CYAN + (255,), width=lw)
        elif mode == "thinking":
            de.ellipse([P(mx - 0.012), B(my - 0.008), P(mx + 0.012), B(my + 0.016)], outline=self.CYAN + (255,),
                       width=lw)
        else:
            de.arc([P(mx - 0.035), B(my - 0.03), P(mx + 0.035), B(my + 0.02)], 25, 155, fill=self.CYAN + (255,),
                   width=lw)
        # chest core: breathes, brighter with his voice
        pulse = 0.5 + 0.5 * math.sin(t * (7 if mode == "thinking" else (0.9 if mode == "sleep" else 2.2)))
        if mode == "sleep":
            pulse *= 0.4
        if mode == "sleep":                             # Z z z floating up from his head
            for i in range(3):
                ph = (t * 0.35 + i / 3) % 1.0
                zs = 0.55 + 0.45 * ph
                zx, zy = 0.80 + 0.10 * ph + 0.02 * math.sin(t + i), 0.22 - 0.16 * ph
                a = int(255 * math.sin(math.pi * ph))
                fs = max(7, int(u * 0.15 * round(zs, 1)))
                f = _ZFONTS.get(fs) or _ZFONTS.setdefault(fs, _font(fs, True))
                de.text((P(zx), P(zy + 0.06)), "z", font=f, fill=(170, 235, 255, a), anchor="mm")
        rc = 0.038 + 0.006 * pulse + 0.01 * lv
        if self.timer_frac is not None:                 # a running timer: a ring that empties as time runs out
            R = 0.075
            box = [P(0.5 - R), B(0.625 - R), P(0.5 + R), B(0.625 + R)]
            de.ellipse(box, outline=(60, 90, 120, 200), width=max(2, round(P(0.016))))
            left = max(0.0, 1.0 - self.timer_frac)
            hot = left < 0.1 and int(t * 4) % 2 == 0
            de.arc(box, -90, -90 + 360 * left, fill=((255, 200, 90) if hot else (255, 222, 120)) + (255,),
                   width=max(2, round(P(0.018))))
        de.ellipse([P(0.5 - rc), B(0.625 - rc), P(0.5 + rc), B(0.625 + rc)],
                   fill=_mix((90, 210, 240), (225, 255, 255), min(1.0, 0.35 + 0.4 * pulse + lv)) + (255,),
                   outline=(150, 235, 255, 255), width=max(1, round(P(0.006))))
        if mode == "look":                              # a scan line sweeping down his visor
            sy = 0.16 + 0.22 * (0.5 + 0.5 * math.sin(t * 3.1))
            de.line([(P(0.27), B(sy)), (P(0.73), B(sy))], fill=(150, 245, 255, 200), width=max(1, round(P(0.006))))
        if mode == "cards":                             # a little flash card that flips while he writes it
            flip = abs(math.cos(t * 2.4))
            cw, ch = 0.15 * max(0.12, flip), 0.11
            cx0, cy0 = 0.5 + 0.2, 0.60
            d.rounded_rectangle([P(cx0 - cw), B(cy0 - ch), P(cx0 + cw), B(cy0 + ch)], radius=P(0.02),
                                fill=(250, 252, 255, 255), outline=(120, 200, 240, 255), width=max(1, round(P(0.006))))
            if flip > 0.45:
                n = 1 + int(t * 3) % 4                  # lines appear one by one
                for i in range(n):
                    y = cy0 - ch + 0.035 + i * 0.045
                    if y > cy0 + ch - 0.02:
                        break
                    ww = cw * (0.75 if i % 2 else 0.55)
                    d.line([(P(cx0 - cw + 0.03), B(y)), (P(cx0 - cw + 0.03 + ww), B(y))],
                           fill=(70, 150, 210, 255), width=max(1, round(P(0.008))))
        # Flying (2026-12-15, "make a flying animation under him ... like a tornado"): he rides a small spinning
        # whirlwind - stacked swirling rings, wide under his body and narrowing to a wiggling tip, with bits
        # of debris whirling round it. It stretches and spins faster while he flies somewhere, and slows to a
        # faint little swirl while he naps.
        if self.walking:
            L, spin, top, alpha = 0.36, 2.6, 0.25, 235
        elif mode == "sleep":
            L, spin, top, alpha = 0.16, 0.5, 0.17, 120
        elif mode in ("wave", "happy", "listening", "speaking", "teach", "yawn"):
            L, spin, top, alpha = 0.32, 1.7, 0.23, 225
        else:
            L, spin, top, alpha = 0.30 + 0.3 * max(0.0, -bob), 1.2, 0.22, 215
        if self.spin:
            spin *= 3
        y0, bot, N = 0.935, 0.03, 10
        lean = -0.12 * self.lean                        # the tornado's tip trails behind him
        wl = max(2, round(P(0.02)))
        rings = []
        for j in range(N):
            f = j / (N - 1)
            rx = top * (1 - f) ** 1.3 + bot * f
            ry = max(0.008, rx * 0.26)
            cx = 0.5 + (0.045 * math.sin(t * 3.1 + f * 4.0) + lean) * f ** 1.4
            cy = y0 + L * f
            rings.append((f, rx, ry, cx, cy))
        for f, rx, ry, cx, cy in rings:                 # the back half of each ring, dim (behind the funnel)
            a0 = (t * 360 * spin + f * 140) % 360
            de.arc([P(cx - rx), B(cy - ry), P(cx + rx), B(cy + ry)], 180 + a0 % 60, 360, fill=(110, 195, 250, alpha // 2),
                   width=wl)
        for f, rx, ry, cx, cy in rings:                 # the front of each ring: bright moving streaks
            a0 = (t * 360 * spin + f * 140) % 360
            col = _mix((200, 245, 255), (60, 170, 255), f)
            de.arc([P(cx - rx), B(cy - ry), P(cx + rx), B(cy + ry)], a0, a0 + 160, fill=col + (alpha,),
                   width=max(1, round(wl * (1.25 - 0.5 * f))))
            de.arc([P(cx - rx), B(cy - ry), P(cx + rx), B(cy + ry)], a0 + 180, a0 + 250,
                   fill=col + (int(alpha * 0.7),), width=max(1, round(wl * (1.0 - 0.4 * f))))
        # a soft misty core down the middle
        core = [(P(0.5 - top * 0.45), B(y0)), (P(0.5 + top * 0.45), B(y0))]
        core += [(P(rings[-1][3] + bot * 0.6), B(y0 + L)), (P(rings[-1][3] - bot * 0.6), B(y0 + L))]
        de.polygon([core[0], core[1], core[2], core[3]], fill=(150, 220, 255, alpha // 3))
        if mode != "sleep":                             # debris whirling round the funnel
            n = 6 if self.walking else 4
            for i in range(n):
                f = 0.15 + 0.75 * ((i * 0.37 + t * 0.05) % 1.0)
                k_ = min(N - 1, int(f * (N - 1)))
                _, rx, ry, cx, cy = rings[k_]
                ang = t * math.tau * spin * 1.3 + i * 2.1
                x, y = cx + rx * 1.15 * math.cos(ang), cy + ry * 1.15 * math.sin(ang)
                front = math.sin(ang) > 0
                r = 0.016 if front else 0.011
                de.ellipse([P(x - r), B(y - r), P(x + r), B(y + r)],
                           fill=(225, 248, 255, 240 if front else 110))
        # cyan rim glow round the whole robot, then the glowing parts with their own glow
        a = im.getchannel("A").reduce(4).filter(ImageFilter.GaussianBlur(1.6)).resize((u, H), Image.BILINEAR)
        rim = Image.new("RGBA", (u, H), self.RIM + (0,))
        rim.putalpha(a.point(_RIM_LUT))
        out = Image.alpha_composite(rim, im)
        out = Image.alpha_composite(out, _glow(emit, u * 0.025, 1.4 + lv))
        if self.wear or self.prop:
            self._draw_extras(ImageDraw.Draw(out), P, B, t, ox, oy)
        if petted:                                       # little hearts floating up
            dh = ImageDraw.Draw(out)
            for i, x0 in enumerate((0.18, 0.8, 0.5)):
                ph = (t * 0.7 + i / 3) % 1.0
                a = int(255 * min(1.0, ph * 5) * (1 - ph))
                x, y, r = x0 + 0.04 * math.sin(ph * 7 + i), 0.42 - 0.42 * ph, 0.035 + 0.01 * i
                c = (255, 105, 150, a)
                dh.ellipse([P(x - r), P(y - r * 0.9), P(x), P(y + r * 0.1)], fill=c)
                dh.ellipse([P(x), P(y - r * 0.9), P(x + r), P(y + r * 0.1)], fill=c)
                dh.polygon([(P(x - r * 0.97), P(y - r * 0.25)), (P(x + r * 0.97), P(y - r * 0.25)),
                            (P(x), P(y + r * 1.05))], fill=c)
        if mode == "dance":                              # music notes floating up beside him
            dn = ImageDraw.Draw(out)
            for i, (x0, col) in enumerate(((0.1, (120, 240, 255)), (0.86, (255, 200, 110)), (0.2, (200, 160, 255)))):
                ph = (t * 0.6 + i / 3) % 1.0
                a = int(255 * min(1.0, ph * 5) * (1 - ph))
                x, y, r = x0 + 0.05 * math.sin(ph * 6 + i), 0.52 - 0.5 * ph, 0.034
                c = col + (a,)
                dn.ellipse([P(x - r), P(y - r * 0.8), P(x + r), P(y + r * 0.8)], fill=c)
                dn.line([P(x + r * 0.85), P(y), P(x + r * 0.85), P(y - 0.13)], fill=c, width=max(1, round(P(0.012))))
                dn.line([P(x + r * 0.85), P(y - 0.13), P(x + r * 0.85 + 0.05), P(y - 0.09)], fill=c,
                        width=max(1, round(P(0.014))))
        sq = Image.new("RGBA", (H, H), (0, 0, 0, 0))
        sq.paste(out, ((H - u) // 2, 0))
        if self.spin:                                    # a trick: shrink a little and turn round his middle
            k_ = 0.7
            small_ = sq.resize((int(H * k_), int(H * k_)), Image.BILINEAR)
            sq = Image.new("RGBA", (H, H), (0, 0, 0, 0))
            sq.paste(small_, ((H - small_.width) // 2, (H - small_.height) // 2))
            sq = sq.rotate(self.tilt + self.spin, resample=Image.BICUBIC, center=(H / 2, H / 2))
        elif abs(self.tilt) > 0.3:
            sq = sq.rotate(self.tilt, resample=Image.BICUBIC, center=(H / 2, H * 0.58))
        small = sq.resize((self.size, self.size), Image.LANCZOS)
        # a faint dark edge round him: he stays readable on white pages too
        a = small.getchannel("A")
        edge = a.filter(ImageFilter.MaxFilter(3)).point(_EDGE_LUT)
        base = Image.new("RGBA", small.size, (6, 18, 30, 0))
        base.putalpha(edge)
        return Image.alpha_composite(base, small)


class Sprite:
    """Pip: a small glowing water-drop creature with big eyes (original design)."""

    def __init__(self, size: int) -> None:
        self.size = size
        self.next_blink = time.time() + 3
        rnd = random.Random(7)
        self.motes = [(rnd.random() * math.tau, 0.36 + rnd.random() * 0.1, 0.4 + rnd.random()) for _ in range(7)]

    def frame(self, t: float, level: float, mode: str, look) -> Image.Image:
        S = self.size * 2
        im = Image.new("RGBA", (S, S), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        squash = 1 + 0.04 * math.sin(t * 3) + 0.08 * level
        bob = math.sin(t * 2.4) * S * 0.025
        cx, cy = S / 2, S * 0.58 + bob
        bw, bh = S * 0.27 * squash, S * 0.25 / squash
        # floating motes
        for a, r, sp in self.motes:
            ang = a + t * sp * (2.5 if mode == "thinking" else 1)
            x, y = cx + math.cos(ang) * S * r, cy - S * 0.05 + math.sin(ang) * S * r * 0.6
            m = S * 0.012
            d.ellipse([x - m, y - m, x + m, y + m], fill=ICE + (200,))
        # body: a drop - round bottom, pointed curl on top
        top = cy - bh - S * 0.17
        d.polygon([(cx - bw * 0.62, cy - bh * 0.45), (cx + math.sin(t * 2) * S * 0.03, top),
                   (cx + bw * 0.62, cy - bh * 0.45)], fill=DEEP + (255,))
        d.ellipse([cx - bw, cy - bh, cx + bw, cy + bh], fill=DEEP + (255,))
        d.ellipse([cx - bw * 0.72, cy - bh * 0.35, cx + bw * 0.72, cy + bh * 0.95], fill=(52, 150, 235, 255))
        d.ellipse([cx - bw * 0.55, cy - bh * 0.85, cx - bw * 0.25, cy - bh * 0.6], fill=ICE + (170,))  # shine
        # eyes
        now = time.time()
        blink = 1.0
        if now > self.next_blink:
            k = (now - self.next_blink) / 0.18
            blink = abs(1 - 2 * min(1.0, k)) if k < 1 else 1.0
            if k >= 1:
                self.next_blink = now + random.uniform(2.5, 6)
        lx, ly = look
        er = S * (0.075 if mode == "listening" else 0.065)
        for sx in (-1, 1):
            ex, ey = cx + sx * bw * 0.42, cy - bh * 0.18
            d.ellipse([ex - er, ey - er * blink, ex + er, ey + er * blink], fill=WHITE + (255,))
            if blink > 0.4:
                pr = er * 0.55
                px, py = ex + lx * er * 0.35, ey + ly * er * 0.3
                d.ellipse([px - pr, py - pr * blink, px + pr, py + pr * blink], fill=(6, 14, 28, 255))
                d.ellipse([px - pr * 0.2 + pr * 0.3, py - pr * 0.55, px + pr * 0.2 + pr * 0.3, py - pr * 0.15],
                          fill=(255, 255, 255, 255))
        # mouth
        my = cy + bh * 0.42
        if mode == "speaking":
            mh = S * (0.01 + 0.06 * level)
            d.ellipse([cx - S * 0.04, my - mh, cx + S * 0.04, my + mh], fill=(6, 14, 28, 255))
        elif mode == "thinking":
            d.ellipse([cx - S * 0.018, my - S * 0.018, cx + S * 0.018, my + S * 0.018], fill=(6, 14, 28, 255))
        else:
            d.arc([cx - S * 0.05, my - S * 0.04, cx + S * 0.05, my + S * 0.025], 20, 160, fill=(6, 14, 28, 255),
                  width=max(2, S // 60))
        # cheeks
        for sx in (-1, 1):
            x, y = cx + sx * bw * 0.68, cy + bh * 0.22
            d.ellipse([x - S * 0.03, y - S * 0.016, x + S * 0.03, y + S * 0.016], fill=(120, 210, 255, 150))
        im = _glow(im, S * 0.035, 0.9 + level)
        return im.reduce(2)


class Ring:
    """Halo: turning HUD rings round a pulsing core."""

    def __init__(self, size: int) -> None:
        self.size = size

    def frame(self, t: float, level: float, mode: str, look) -> Image.Image:
        S = self.size * 2
        im = Image.new("RGBA", (S, S), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        c = S / 2
        speed = {"thinking": 3.0, "speaking": 1.6, "listening": 1.3}.get(mode, 0.6)
        lw = max(2, S // 40)
        # outer dashed ring
        R = S * 0.44
        for i in range(24):
            a0 = i * 15 + t * 20 * speed
            d.arc([c - R, c - R, c + R, c + R], a0, a0 + 8, fill=RIM + (230,), width=lw)
        # middle arcs, the other way
        R2 = S * 0.35
        for i in range(3):
            a0 = i * 120 - t * 45 * speed
            d.arc([c - R2, c - R2, c + R2, c + R2], a0, a0 + 70, fill=BLUE + (255,), width=lw * 2)
        # inner thin ring with ticks
        R3 = S * 0.26
        d.ellipse([c - R3, c - R3, c + R3, c + R3], outline=DEEP + (255,), width=max(1, lw // 2))
        for i in range(12):
            a = math.radians(i * 30 + t * 30 * speed)
            x1, y1 = c + math.cos(a) * R3, c + math.sin(a) * R3
            x2, y2 = c + math.cos(a) * (R3 - S * 0.03), c + math.sin(a) * (R3 - S * 0.03)
            d.line([x1, y1, x2, y2], fill=ICE + (220,), width=max(1, lw // 2))
        # core: breathes, and swells with his voice
        pulse = 0.5 + 0.5 * math.sin(t * 2.5)
        rc = S * (0.1 + 0.025 * pulse + 0.07 * level + (0.02 if mode == "listening" else 0))
        d.ellipse([c - rc, c - rc, c + rc, c + rc], fill=_mix(DEEP, ICE, 0.4 + 0.6 * level) + (255,))
        rc2 = rc * 0.45
        d.ellipse([c - rc2, c - rc2, c + rc2, c + rc2], fill=WHITE + (255,))
        im = _glow(im, S * 0.035, 1.2 + level)
        return im.reduce(2)


class OrbChar:
    """The voice bar's own Jarvis orb (GoldOrb, blue palette), at buddy size."""

    def __init__(self, size: int, orb_cls) -> None:
        self.size = size
        self.orb = orb_cls(size, panel=False)

    def bgra(self, t: float, level: float, mode: str, look) -> bytes:
        if mode == "speaking":
            target, speaking = max(0.12, level), True
        elif mode == "thinking":
            target, speaking = 0.3 + 0.2 * math.sin(t * 6), True
        elif mode == "listening":
            target, speaking = 0.18 + 0.08 * math.sin(t * 4), True
        else:
            target, speaking = 0.06 + 0.04 * math.sin(t * 1.5), True
        return self.orb.frame_bgra(target, speaking)


def make_character(name: str, size: int, orb_cls):
    if name == "robot":
        return Robot(size)
    if name == "sprite":
        return Sprite(size)
    if name == "ring":
        return Ring(size)
    return OrbChar(size, orb_cls)


# ---------------------------------------------------------------------------
# Speech bubble and explain card (rendered with Pillow, shown through AlphaWindow)
# ---------------------------------------------------------------------------
def _panel(w: int, h: int, radius: int, k: float, alpha: int = 246) -> Image.Image:
    im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    grad = Image.new("RGBA", (1, h))
    for y in range(h):
        grad.putpixel((0, y), _mix(NAVY_TOP, NAVY_BOTTOM, y / max(1, h - 1)) + (alpha,))
    mask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, w - 1, h - 1], radius=radius, fill=255)
    im.paste(grad.resize((w, h)), (0, 0), mask)
    ImageDraw.Draw(im).rounded_rectangle([0, 0, w - 1, h - 1], radius=radius, outline=RIM + (255,),
                                         width=max(1, round(1.5 * k)))
    return im


class FriendRobot(Robot):
    """His friend who drops by now and then (2026-12-15): the same kind of robot with a coral chest and a
    pink glow."""
    BLUE_TOP, BLUE_BOT = (255, 206, 186), (232, 110, 96)

    def __init__(self, size: int) -> None:
        super().__init__(size)
        self.CYAN, self.EYE, self.RIM = self.TINTS["friend"]


# ---------------------------------------------------------------------------
# Games with the buddy (2026-12-15): tic-tac-toe and rock-paper-scissors, played by clicking
# ---------------------------------------------------------------------------
TTT_LINES = ((0, 1, 2), (3, 4, 5), (6, 7, 8), (0, 3, 6), (1, 4, 7), (2, 5, 8), (0, 4, 8), (2, 4, 6))
RPS = (("rock", "\u270a", "Rock"), ("paper", "\u270b", "Paper"), ("scissors", "\u270c\ufe0f", "Scissors"))
RPS_BEATS = {"rock": "scissors", "paper": "rock", "scissors": "paper"}


def ttt_winner(b: list) -> str:
    for a, c, d in TTT_LINES:
        if b[a] and b[a] == b[c] == b[d]:
            return b[a]
    return "draw" if all(b) else ""


def ttt_move(b: list) -> int:
    """The buddy's move (O): win if he can, block you, else centre/corners - and now and then a slip,
    so you can beat him."""
    free = [i for i in range(9) if not b[i]]
    for who in ("O", "X"):
        for i in free:
            t = list(b)
            t[i] = who
            if ttt_winner(t) == who and (who == "O" or random.random() > 0.15):
                return i
    if random.random() < 0.25:
        return random.choice(free)
    for i in (4, 0, 2, 6, 8, 1, 3, 5, 7):
        if i in free:
            return i
    return free[0]


def _emoji_font(px: int):
    try:
        return ImageFont.truetype("seguiemj.ttf", px)
    except OSError:
        return None


def render_game(g: dict, k: float) -> tuple[Image.Image, list]:
    """The game panel and its click areas [(x0, y0, x1, y1, action), ...]."""
    pad = round(16 * k)
    f_tag, f_big, f_txt, f_btn = _font(round(10.5 * k), True), _font(round(15 * k), True), \
        _font(round(12.5 * k)), _font(round(12 * k), True)
    areas: list = []
    W = round(270 * k)
    if g["kind"] == "ttt":
        cell = round(68 * k)
        H = pad + round(16 * k) + round(26 * k) + 3 * cell + round(14 * k) + round(22 * k) + round(40 * k) + pad
    else:
        H = pad + round(16 * k) + round(26 * k) + round(96 * k) + round(70 * k) + round(40 * k) + pad
    im = _panel(W, H, round(18 * k), k)
    d = ImageDraw.Draw(im)
    y = pad
    d.text((pad, y), "GAME", font=f_tag, fill=BLUE + (255,))
    d.text((W - pad - round(6 * k), y), "x", font=f_tag, fill=DIM + (255,))
    areas.append((W - pad - round(18 * k), y - round(6 * k), W, y + round(18 * k), "close"))
    you, me, dr = g["score"]
    sc = f"You {you}  ·  Buddy {me}" + (f"  ·  Draws {dr}" if dr else "")
    d.text((W - pad - round(18 * k) - d.textlength(sc, font=f_tag), y), sc, font=f_tag, fill=DIM + (255,))
    y += round(16 * k)
    d.text((pad, y), "Tic-tac-toe" if g["kind"] == "ttt" else "Rock, paper, scissors", font=f_big,
           fill=WHITE + (255,))
    y += round(26 * k)
    if g["kind"] == "ttt":
        gx = (W - 3 * cell) // 2
        b = g["board"]
        win_line = next((ln for ln in TTT_LINES if b[ln[0]] and b[ln[0]] == b[ln[1]] == b[ln[2]]), None)
        for i in range(9):
            cx, cy = gx + (i % 3) * cell, y + (i // 3) * cell
            hot = win_line and i in win_line
            d.rounded_rectangle([cx + 3, cy + 3, cx + cell - 3, cy + cell - 3], radius=round(10 * k),
                                fill=((22, 64, 98) if hot else (14, 30, 48)) + (255,),
                                outline=RIM + (255,), width=max(1, round(k)))
            m = round(cell * 0.28)
            w = max(3, round(5 * k))
            if b[i] == "X":
                d.line([cx + m, cy + m, cx + cell - m, cy + cell - m], fill=(255, 200, 110, 255), width=w)
                d.line([cx + cell - m, cy + m, cx + m, cy + cell - m], fill=(255, 200, 110, 255), width=w)
            elif b[i] == "O":
                d.ellipse([cx + m, cy + m, cx + cell - m, cy + cell - m], outline=BLUE + (255,), width=w)
            if not b[i] and not g["result"] and g["turn"] == "X":
                areas.append((cx, cy, cx + cell, cy + cell, f"cell{i}"))
        y += 3 * cell + round(14 * k)
        status = {"X": "You win! Nice one.", "O": "I win! Rematch?", "draw": "A draw - we're even!"}.get(
            g["result"], "Your turn - you're X" if g["turn"] == "X" else "Hmm, let me think...")
    else:
        ef = _emoji_font(round(30 * k))
        bw, gap = round(72 * k), round(10 * k)
        bx = (W - 3 * bw - 2 * gap) // 2
        for i, (key, emo, label) in enumerate(RPS):
            x0 = bx + i * (bw + gap)
            picked = g.get("you") == key
            d.rounded_rectangle([x0, y, x0 + bw, y + round(86 * k)], radius=round(12 * k),
                                fill=((22, 64, 98) if picked else (14, 30, 48)) + (255,),
                                outline=(BLUE if picked else RIM) + (255,), width=max(1, round(1.3 * k)))
            if ef:
                d.text((x0 + bw / 2, y + round(34 * k)), emo, font=ef, embedded_color=True, anchor="mm")
            d.text((x0 + bw / 2, y + round(70 * k)), label, font=f_btn, fill=ICE + (255,), anchor="mm")
            if not g.get("shaking"):
                areas.append((x0, y, x0 + bw, y + round(86 * k), f"rps:{key}"))
        y += round(96 * k)
        if g.get("shaking"):
            line = ("Rock...", "Paper...", "Scissors...")[min(2, g["shaking"] - 1)]
            d.text((W / 2, y + round(22 * k)), line, font=f_big, fill=WHITE + (255,), anchor="mm")
        elif g.get("me"):
            me_e = next(e for kk, e, _ in RPS if kk == g["me"])
            you_e = next(e for kk, e, _ in RPS if kk == g["you"])
            ef2 = _emoji_font(round(24 * k))
            if ef2:
                d.text((W / 2 - round(50 * k), y + round(20 * k)), you_e, font=ef2, embedded_color=True, anchor="mm")
                d.text((W / 2 + round(50 * k), y + round(20 * k)), me_e, font=ef2, embedded_color=True, anchor="mm")
            d.text((W / 2, y + round(20 * k)), "vs", font=f_btn, fill=DIM + (255,), anchor="mm")
            d.text((W / 2 - round(50 * k), y + round(44 * k)), "you", font=f_tag, fill=DIM + (255,), anchor="mm")
            d.text((W / 2 + round(50 * k), y + round(44 * k)), "buddy", font=f_tag, fill=DIM + (255,), anchor="mm")
        y += round(70 * k)
        status = {"X": "You win this round!", "O": "I win this round!", "draw": "Same! Again?"}.get(
            g["result"], "" if g.get("shaking") else "Pick one!")
    if g["kind"] == "ttt":
        d.text((pad, y), status, font=f_txt, fill=WHITE + (255,))
        y += round(22 * k)
    else:
        d.text((W / 2, y - round(10 * k)), status, font=f_txt, fill=WHITE + (255,), anchor="mm")
    bh = round(30 * k)
    labels = (("Play again", "again"), ("Switch game", "switch"), ("Close", "close"))
    widths = [int(d.textlength(lb, font=f_btn)) + round(22 * k) for lb, _ in labels]
    x = (W - sum(widths) - 2 * round(8 * k)) // 2
    by = H - pad - bh
    for (lb, act), w in zip(labels, widths):
        d.rounded_rectangle([x, by, x + w, by + bh], radius=bh // 2, fill=(16, 40, 66, 255), outline=BLUE + (255,),
                            width=max(1, round(1.2 * k)))
        d.text((x + w / 2, by + bh / 2), lb, font=f_btn, fill=ICE + (255,), anchor="mm")
        areas.append((x, by, x + w, by + bh, act))
        x += w + round(8 * k)
    return im, areas


def render_bubble(text: str, k: float, max_w: int, header: str = "Jarvis (quiet)") -> Image.Image:
    pad = round(14 * k)
    font = _font(round(14 * k))
    small = _font(round(10.5 * k))
    probe = ImageDraw.Draw(Image.new("RGBA", (4, 4)))
    inner = max_w - 2 * pad
    lines = _wrap(probe, text, font, inner)
    MAX = 16
    more = len(lines) > MAX
    lines = lines[:MAX]
    if more:
        lines[-1] = lines[-1].rstrip(".,; ") + " ..."
    lh = round(font.size * 1.38)
    tam = {i: gdi_text(ln, font.size, WHITE) for i, ln in enumerate(lines) if has_tamil(ln)}
    text_w = max([(tam[i].width - 6) if i in tam else probe.textlength(ln, font=font) for i, ln in enumerate(lines)]
                 + [probe.textlength(header, font=small)])
    w = int(min(max_w, text_w + 2 * pad + 2))
    h = pad + round(16 * k) + lh * len(lines) + pad
    im = _panel(w, h, round(16 * k), k)
    d = ImageDraw.Draw(im)
    d.text((pad, pad - round(2 * k)), header, font=small, fill=BLUE + (255,))
    y = pad + round(16 * k)
    for i, s in enumerate(lines):
        if i in tam:                                   # Tamil: drawn by Windows so the letters join properly
            im.alpha_composite(tam[i], (pad - 3, y - 1))
        else:
            d.text((pad, y), s, font=font, fill=WHITE + (255,))
        y += lh
    return im


def render_card(card: dict, k: float, width: int, max_h: int, hi: int = -1) -> Image.Image:
    """The lesson board. hi = the step being taught right now (highlighted), -1 for none."""
    pad = round(18 * k)
    W = width
    inner = W - 2 * pad
    f_tag, f_title = _font(round(10.5 * k), True), _font(round(18 * k), True)
    f_step, f_chip, f_small = _font(round(13.5 * k)), _font(round(12 * k), True), _font(round(10.5 * k))
    probe = ImageDraw.Draw(Image.new("RGBA", (4, 4)))
    title_lines = _wrap(probe, card.get("title") or "Explained", f_title, inner)[:3]
    steps = [str(s) for s in (card.get("steps") or [])][:5]
    step_lines = [_wrap(probe, s, f_step, inner - round(34 * k)) for s in steps]
    flow = [str(s)[:28] for s in (card.get("flow") or [])][:6]
    pic = None
    if card.get("image"):
        try:
            pic = Image.open(card["image"]).convert("RGB")
        except Exception:  # noqa: BLE001
            pic = None
    pic_h = round(inner * 0.6) if pic else 0
    # flow chips laid out in rows with arrows between them
    chip_h, gap, arrow_w = round(28 * k), round(8 * k), round(18 * k)
    chips, row, x = [], 0, 0
    for i, label in enumerate(flow):
        cw = int(probe.textlength(label, font=f_chip)) + round(22 * k)
        aw = arrow_w if i else 0
        if x and x + aw + cw > inner:
            row, x = row + 1, 0
        chips.append((row, x + aw, cw, label, bool(i)))
        x += aw + cw
    flow_h = (row + 1) * (chip_h + gap) if flow else 0
    lh = round(f_step.size * 1.35)
    steps_h = sum(len(sl) * lh + round(8 * k) for sl in step_lines)
    H = pad + round(16 * k) + len(title_lines) * round(f_title.size * 1.3) + round(10 * k)
    H += (pic_h + round(12 * k)) if pic else 0
    H += flow_h + round(6 * k) + steps_h + round(22 * k) + pad
    if card.get("pending_picture") and not pic:
        H += round(16 * k)
    H = min(H, max_h)
    im = _panel(W, H, round(20 * k), k)
    d = ImageDraw.Draw(im)
    y = pad
    d.text((pad, y), "LESSON", font=f_tag, fill=BLUE + (255,))
    d.text((W - pad - probe.textlength("x", font=f_tag), y), "x", font=f_tag, fill=DIM + (255,))
    y += round(16 * k)
    for s in title_lines:
        d.text((pad, y), s, font=f_title, fill=WHITE + (255,))
        y += round(f_title.size * 1.3)
    y += round(10 * k)
    if pic:
        pw, ph = pic.size
        tw, th = inner, pic_h
        scale = max(tw / pw, th / ph)
        pic = pic.resize((max(tw, round(pw * scale)), max(th, round(ph * scale))), Image.LANCZOS)
        left, top = (pic.width - tw) // 2, (pic.height - th) // 2
        pic = pic.crop((left, top, left + tw, top + th)).convert("RGBA")
        m = Image.new("L", (tw, th), 0)
        ImageDraw.Draw(m).rounded_rectangle([0, 0, tw - 1, th - 1], radius=round(12 * k), fill=255)
        im.paste(pic, (pad, y), m)
        d.rounded_rectangle([pad, y, pad + tw - 1, y + th - 1], radius=round(12 * k), outline=RIM + (255,),
                            width=max(1, round(k)))
        y += pic_h + round(12 * k)
    elif card.get("pending_picture"):
        d.text((pad, y), "Drawing a picture...", font=f_small, fill=DIM + (255,))
        y += round(16 * k)
    for r, cx, cw, label, arrow in chips:
        cy = y + r * (chip_h + gap)
        if arrow:
            ax0, ax1, ay = pad + cx - arrow_w + round(3 * k), pad + cx - round(4 * k), cy + chip_h / 2
            d.line([ax0, ay, ax1, ay], fill=BLUE + (255,), width=max(2, round(2 * k)))
            d.polygon([(ax1 + round(2 * k), ay), (ax1 - round(4 * k), ay - round(4 * k)),
                       (ax1 - round(4 * k), ay + round(4 * k))], fill=BLUE + (255,))
        d.rounded_rectangle([pad + cx, cy, pad + cx + cw, cy + chip_h], radius=chip_h // 2,
                            fill=(16, 40, 66, 255), outline=RIM + (255,), width=max(1, round(k)))
        d.text((pad + cx + cw / 2, cy + chip_h / 2), label, font=f_chip, fill=ICE + (255,), anchor="mm")
    y += flow_h + round(6 * k)
    for n, sl in enumerate(step_lines, 1):
        if y + lh > H - pad - round(16 * k):
            break
        r = round(11 * k)
        now_step = hi == n - 1
        if now_step:                                  # the step he is teaching right now
            hy1 = min(y + len(sl) * lh + round(3 * k), H - pad - round(16 * k))
            d.rounded_rectangle([pad - round(8 * k), y - round(4 * k), W - pad + round(8 * k), hy1],
                                radius=round(10 * k), fill=(16, 52, 88, 255), outline=BLUE + (255,),
                                width=max(1, round(1.5 * k)))
        d.ellipse([pad, y + round(1 * k), pad + 2 * r, y + round(1 * k) + 2 * r],
                  fill=(BLUE if now_step else DEEP) + (255,))
        d.text((pad + r, y + round(1 * k) + r), str(n), font=f_chip,
               fill=((8, 20, 34) if now_step else WHITE) + (255,), anchor="mm")
        col = WHITE if (hi < 0 or now_step) else (150, 168, 188)
        for s in sl:
            d.text((pad + round(34 * k), y), s, font=f_step, fill=col + (255,))
            y += lh
        y += round(8 * k)
    d.text((pad, H - pad - round(6 * k)), "Click to close", font=f_small, fill=DIM + (255,))
    # Save button (2026-12-15): keeps the lesson as a page in Desktop\JARVIS\Study
    label = {"saving": "Saving...", "saved": "Saved to Study", "failed": "Couldn't save"}.get(
        card.get("_save", ""), "Save lesson")
    bw = int(probe.textlength(label, font=f_chip)) + round(24 * k)
    bh = round(24 * k)
    bx1, by1 = W - pad, H - pad + round(10 * k)
    bx0, by0 = bx1 - bw, by1 - bh
    done = card.get("_save") == "saved"
    d.rounded_rectangle([bx0, by0, bx1, by1], radius=bh // 2, fill=((20, 70, 48) if done else (16, 40, 66)) + (255,),
                        outline=((90, 210, 140) if done else BLUE) + (255,), width=max(1, round(1.2 * k)))
    d.text(((bx0 + bx1) / 2, (by0 + by1) / 2), label, font=f_chip,
           fill=((170, 240, 200) if done else ICE) + (255,), anchor="mm")
    card["_save_rect"] = (bx0, by0, bx1, by1)
    return im


# ---------------------------------------------------------------------------
# The buddy
# ---------------------------------------------------------------------------
class _Layer:
    """A topmost, focus-free, per-pixel-alpha window (an AlphaWindow on a Tk Toplevel)."""

    def __init__(self, root: tk.Tk, alpha_cls, w: int, h: int) -> None:
        self.top = tk.Toplevel(root)
        self.top.withdraw()
        self.top.overrideredirect(True)
        self.top.attributes("-topmost", True)
        self.top.geometry(f"{w}x{h}+0+0")
        self.top.update_idletasks()
        self.hwnd = ctypes.windll.user32.GetParent(self.top.winfo_id()) or self.top.winfo_id()
        self.alpha_cls = alpha_cls
        self.win = alpha_cls(self.hwnd, w, h)
        self.w, self.h = w, h
        self.xy = (0, 0)
        self.shown = False
        self.win.clear(0, 0)

    def resize(self, w: int, h: int) -> None:
        if (w, h) != (self.w, self.h):
            self.win.clear(*self.xy)
            self.top.geometry(f"{w}x{h}+{self.xy[0]}+{self.xy[1]}")
            self.win = self.alpha_cls(self.hwnd, w, h)
            self.w, self.h = w, h

    def show(self, bgra: bytes, x: int, y: int) -> None:
        self.xy = (x, y)
        if not self.shown:
            self.win.clear(x, y)
            self.top.deiconify()
            self.top.attributes("-topmost", True)
            self.shown = True
        self.win.show(bgra, x, y)

    def show_image(self, img: Image.Image, x: int, y: int) -> None:
        """Show an RGBA image (any size up to the window's) at x, y; the rest stays see-through."""
        if img.size != (self.w, self.h):
            full = Image.new("RGBA", (self.w, self.h), (0, 0, 0, 0))
            full.paste(img, (0, 0))
            img = full
        self.show(to_bgra(img), x, y)

    def hide(self) -> None:
        if self.shown:
            self.win.clear(*self.xy)
            self.top.withdraw()
            self.shown = False


class Buddy:
    def __init__(self, popup, actions: queue.Queue, orb_cls, alpha_cls) -> None:
        self.popup, self.actions = popup, actions
        self.root: tk.Tk = popup.root
        self.k = popup.k
        self.orb_cls, self.alpha_cls = orb_cls, alpha_cls
        self.s = load_settings()
        self.mode, self.level = "idle", 0.0
        self.t0 = time.time()
        u = ctypes.windll.user32
        self.sw, self.sh = u.GetSystemMetrics(0), u.GetSystemMetrics(1)
        self.size_px = 0
        self.char = None
        self.char_name = ""
        self.layer: _Layer | None = None
        self.pos = [0.0, 0.0]
        self.drag: tuple | None = None
        self.frozen = False                   # cursor mode: stops following while the pointer is on it
        self.hidden_for = ""                  # why it is hidden right now ("fullscreen", "aside", ...)
        self.bubble: _Layer | None = None
        self.bubble_until = 0.0
        self.card_layer: _Layer | None = None
        self.pointer: dict | None = None             # "show me where": what he's pointing at
        self.pointer_layer: _Layer | None = None
        self.card: dict | None = None
        self.card_until = 0.0
        self.card_img_rect = (0, 0, 0, 0)
        self._last_check = self._last_cards = self._last_fs = 0.0
        self._fullscreen = False
        self._menu = None
        self._last_bgra = b""
        self._aside_back: list = []
        # teaching (2026-12-11, "the robot should go and teach it"): the lesson board sits on the screen,
        # the buddy walks over to it, points at it and the step being said lights up; then he walks home.
        self.card_xy: tuple[int, int] | None = None
        self.teach_home: tuple[float, float] | None = None
        self.walk_target: tuple[float, float] | None = None
        self.point_side = 1
        self.step_hi = -1
        # 2026-12-15 "more alive": he naps when you're away, waves when you're back, yawns late at night,
        # glances at the window you switch to and is happy when your mouse comes close.
        self.idle_s = 0.0
        self.sleeping = False
        self.wave_until = self.yawn_until = 0.0
        self.next_yawn = time.time() + random.uniform(40, 90)
        self.fg_hwnd = 0
        self.glance: tuple[int, int, float] | None = None
        self._last_idle = self._last_fg = self._last_nudge = 0.0
        # 2026-12-15 "more helpful": small pop-ups (reminders coming up, low battery, take a break)
        self.active_since = time.time()
        self.last_break = time.time()
        self._nudge_wait: list[tuple[str, str]] = []
        # 2026-12-15 "explores your screen": now and then he strolls off or sits on a window's top edge
        self.explore_home: tuple[float, float] | None = None
        self.next_wander = time.time() + random.uniform(30, 60)
        self.wander_back_at = 0.0
        self.walk_slow = False
        self.look_hat, self._last_season = "", 0.0
        # highlights -> Explain button / lesson card
        self.sel_reader: SelectionReader | None = None
        self.mouse_down: tuple[int, int, float] | None = None
        self.last_up: tuple[int, int, float] = (0, 0, 0.0)
        self.chip: _Layer | None = None
        self.chip_text, self.chip_until, self.chip_xy = "", 0.0, (0, 0)
        self.last_sel = ("", 0.0)
        # 2026-12-15: word helper, weather looks, app reactions, tricks, timer ring, sounds
        self.word_q: queue.Queue = queue.Queue()
        self.last_word = ("", 0.0)
        self.weather: dict | None = None
        self._last_weather = 0.0
        self._exam = False
        self._last_app = 0.0
        self.fg_title = ""
        self._app_said: dict = {}
        self.trick: tuple[str, float] | None = None
        self._trick_home = False
        self._click_after = None
        self._timers_mtime = None
        self._timers: list = []
        self._timer_ids: set = set()
        self._last_timer = 0.0
        self._last_sound: dict = {}
        try:
            if not (SOUND_DIR / "aww.wav").exists():
                _make_sounds()
        except Exception:  # noqa: BLE001
            log.exception("Couldn't make the buddy's sounds")
        try:
            self._nudged = json.loads(NUDGE_STATE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self._nudged = {}
        CARDS.mkdir(parents=True, exist_ok=True)
        for old in CARDS.glob("*"):                       # leftovers from last time
            try:
                if time.time() - old.stat().st_mtime > 600:
                    old.unlink()
            except OSError:
                pass
        self._apply_settings(first=True)
        self.root.after(60, self._step)
        self.root.after(500, self._mouse_tick)
        log.info("Buddy ready (%s, %s, quiet %s, %s)", self.s["character"], self.s["size"], self.s["quiet"],
                 "shown" if self.s["on"] else "hidden")

    # settings ------------------------------------------------------------------------------
    def _apply_settings(self, first: bool = False) -> None:
        s = self.s
        size = round(SIZES[s["size"]] * self.k * (ROBOT_GROW if s["character"] == "robot" else 1))
        if size != self.size_px or s["character"] != self.char_name or self.char is None:
            self.size_px, self.char_name = size, s["character"]
            self._last_bgra = b""                         # (a frame of the old size must never be reused)
            try:
                self.char = make_character(s["character"], size, self.orb_cls)
            except Exception:  # noqa: BLE001
                log.exception("Buddy character failed; using the robot")
                self.char = Robot(size)
            if self.layer is None:
                self.layer = _Layer(self.root, self.alpha_cls, size, size)
                self._bind(self.layer.top)
                self._enable_drop(self.layer.hwnd)
            else:
                self.layer.resize(size, size)
        if first or s["size"] != "cursor":
            x, y = s.get("x"), s.get("y")
            if x is None or y is None:
                x, y = self.sw - size - round(40 * self.k), self.sh - size - round(130 * self.k)
            self.pos = list(self._clamp(int(x), int(y), size, size))
        if not s["on"] and self.layer:
            self.layer.hide()

    def set(self, **changes) -> None:
        self.s = save_settings(**changes)
        self._apply_settings()

    # input ----------------------------------------------------------------------------------
    def _bind(self, w) -> None:
        w.bind("<ButtonPress-1>", self._press)
        w.bind("<B1-Motion>", self._motion)
        w.bind("<ButtonRelease-1>", self._release)
        w.bind("<ButtonPress-3>", self._menu_open)

    def _press(self, e) -> None:
        self.drag = (e.x_root, e.y_root, self.pos[0], self.pos[1], False)

    def _motion(self, e) -> None:
        if not self.drag or self.s["size"] == "cursor":
            return
        x0, y0, px, py, moved = self.drag
        dx, dy = e.x_root - x0, e.y_root - y0
        if moved or abs(dx) + abs(dy) > 5:
            self.drag = (x0, y0, px, py, True)
            self.walk_target = self.teach_home = self.explore_home = None   # moved by hand: his new home
            self.pos = list(self._clamp(int(px + dx), int(py + dy), self.size_px, self.size_px))
            if self._last_bgra and self.layer and self.layer.shown:     # follow the mouse at once
                self.layer.win.show(self._last_bgra, int(self.pos[0]), int(self.pos[1]))

    def _release(self, e) -> None:
        moved = bool(self.drag and self.drag[4])
        self.drag = None
        if moved:
            self.s = save_settings(x=int(self.pos[0]), y=int(self.pos[1]))
            self._place_others()
            return
        if self._click_after is not None:             # second click quickly: a tornado trick instead of talking
            self.root.after_cancel(self._click_after)
            self._click_after = None
            self.do_trick()
            return
        self._click_after = self.root.after(260, self._single_click)

    def _single_click(self) -> None:
        self._click_after = None
        self.talk()

    def talk(self) -> None:
        """Click: talk/type to Jarvis (or stop him if he is busy)."""
        if self.popup.visible or self.popup.orb_on:
            self.actions.put("stop")
            return
        self.bubble_hide()
        # The voice bar opens right next to the buddy (its anchor is the bar's bottom-centre).
        cx = int(self.pos[0] + self.size_px / 2)
        top, bottom = int(self.pos[1]), int(self.pos[1] + self.size_px)
        if top > self.sh * 0.4:
            anchor = (cx, top - round(8 * self.k))
        else:
            anchor = (cx, bottom + round(80 * self.k))
        self.popup.anchor_override = anchor
        self.actions.put("mic")

    def _menu_open(self, e) -> None:
        m = tk.Menu(self.root, tearoff=0, bg="#070B11", fg="#EAF4FF", activebackground="#1F4F78",
                    activeforeground="#FFFFFF", bd=0)
        busy = self.popup.visible or self.popup.orb_on
        if busy:
            m.add_command(label="Stop", command=lambda: self.actions.put("stop"))
        m.add_command(label="Talk to Jarvis", command=self.talk)
        m.add_separator()
        m.add_command(label="Explain my screen", command=lambda: self.ask("Explain what's on my screen"))
        m.add_command(label="Flash cards from my screen", command=lambda: self.ask("Make flash cards from my screen"))
        m.add_command(label="What's on today?", command=lambda: self.ask(
            "What do I have today? Check my reminders, deadlines and calendar, and keep it short."))
        m.add_command(label="Explain what I copied", command=self.ask_clipboard)
        m.add_separator()
        sizes = tk.Menu(m, tearoff=0, bg="#070B11", fg="#EAF4FF", activebackground="#1F4F78")
        self._size_var = tk.StringVar(value=self.s["size"])
        for key, label in SIZE_LABELS.items():
            sizes.add_radiobutton(label=label, value=key, variable=self._size_var,
                                  command=lambda v=key: self.set(size=v))
        m.add_cascade(label="Size", menu=sizes)
        chars = tk.Menu(m, tearoff=0, bg="#070B11", fg="#EAF4FF", activebackground="#1F4F78")
        self._char_var = tk.StringVar(value=self.s["character"])
        for key, c in CHARACTERS.items():
            chars.add_radiobutton(label=c["label"], value=key, variable=self._char_var,
                                  command=lambda v=key: self.set(character=v))
        m.add_cascade(label="Character (and voice)", menu=chars)
        self._quiet_var = tk.BooleanVar(value=bool(self.s["quiet"]))
        m.add_checkbutton(label="Quiet mode (answers in a bubble, no voice)", variable=self._quiet_var,
                          command=lambda: self.set(quiet=bool(self._quiet_var.get())))
        pops = tk.Menu(m, tearoff=0, bg="#070B11", fg="#EAF4FF", activebackground="#1F4F78")
        self._nudge_vars = {}
        for key, label in NUDGE_LABELS.items():
            v = tk.BooleanVar(value=bool(self.s["nudges"].get(key, True)))
            self._nudge_vars[key] = v
            pops.add_checkbutton(label=label, variable=v, command=self._save_nudges)
        m.add_cascade(label="Pop-ups", menu=pops)
        self._explore_var = tk.BooleanVar(value=bool(self.s.get("explore", True)))
        m.add_checkbutton(label="Wander around the screen", variable=self._explore_var,
                          command=lambda: self.set(explore=bool(self._explore_var.get())))
        hl = tk.Menu(m, tearoff=0, bg="#070B11", fg="#EAF4FF", activebackground="#1F4F78")
        self._hl_var = tk.StringVar(value=self.s.get("highlight", "chip"))
        for key, label in HIGHLIGHT_LABELS.items():
            hl.add_radiobutton(label=label, value=key, variable=self._hl_var,
                               command=lambda v=key: self.set(highlight=v))
        hl.add_separator()
        self._word_var = tk.BooleanVar(value=bool(self.s.get("word_help", True)))
        hl.add_checkbutton(label="Show a word's meaning when I double-click it", variable=self._word_var,
                           command=lambda: self.set(word_help=bool(self._word_var.get())))
        m.add_cascade(label="When I highlight text", menu=hl)
        self._weather_var = tk.BooleanVar(value=bool(self.s.get("weather", True)))
        m.add_checkbutton(label="Dress for the weather", variable=self._weather_var,
                          command=lambda: (self.set(weather=bool(self._weather_var.get())),
                                           setattr(self, "_last_weather", 0.0)))
        self._react_var = tk.BooleanVar(value=bool(self.s.get("app_react", True)))
        m.add_checkbutton(label="React to my apps", variable=self._react_var,
                          command=lambda: self.set(app_react=bool(self._react_var.get())))
        gm = tk.Menu(m, tearoff=False)
        gm.add_command(label="Tic-tac-toe", command=lambda: self.game_open("ttt"))
        gm.add_command(label="Rock, paper, scissors", command=lambda: self.game_open("rps"))
        m.add_cascade(label="Play a game", menu=gm)
        self._friend_var = tk.BooleanVar(value=bool(self.s.get("friends", True)))
        m.add_checkbutton(label="Friend visits now and then", variable=self._friend_var,
                          command=lambda: self.set(friends=bool(self._friend_var.get())))
        m.add_command(label="Invite a friend over!", command=lambda: self.invite_friend())
        self._moodc_var = tk.BooleanVar(value=bool(self.s.get("mood_colours", True)))
        m.add_checkbutton(label="Mood colours (orange at night, green when done)", variable=self._moodc_var,
                          command=lambda: (self.set(mood_colours=bool(self._moodc_var.get())),
                                           setattr(self, "_tint", None)))
        self._learn_var = tk.BooleanVar(value=bool(self.s.get("learn_screen", False)))
        m.add_checkbutton(label="Learn about me from my screen", variable=self._learn_var,
                          command=lambda: self.set(learn_screen=bool(self._learn_var.get())))
        self._dance_var = tk.BooleanVar(value=bool(self.s.get("dance", True)))
        m.add_checkbutton(label="Dance to my music", variable=self._dance_var,
                          command=lambda: self.set(dance=bool(self._dance_var.get())))
        self._sound_var = tk.BooleanVar(value=bool(self.s.get("sounds", True)))
        m.add_checkbutton(label="Sounds", variable=self._sound_var,
                          command=lambda: self.set(sounds=bool(self._sound_var.get())))
        m.add_command(label="Do a trick!", command=lambda: self.do_trick())
        self._season_var = tk.BooleanVar(value=bool(self.s.get("seasonal", True)))
        m.add_checkbutton(label="Seasonal hats (Santa, party, exam day)", variable=self._season_var,
                          command=lambda: (self.set(seasonal=bool(self._season_var.get())),
                                           setattr(self, "_last_season", 0.0)))
        if self.card:
            m.add_command(label="Close the picture card", command=self.card_hide)
        m.add_separator()
        m.add_command(label="Hide buddy (ask Jarvis or use the tray to bring it back)",
                      command=lambda: self.set(on=False))
        self._menu = m
        try:
            m.tk_popup(e.x_root, e.y_root)
        finally:
            m.grab_release()

    def _save_nudges(self) -> None:
        self.set(nudges={k: bool(v.get()) for k, v in self._nudge_vars.items()})

    def ask(self, text: str) -> None:
        """A quick-menu request: Jarvis gets it as if you had typed it (the voice bar opens by the buddy)."""
        self.bubble_hide()
        self.sleeping, self.wave_until = False, 0.0
        cx = int(self.pos[0] + self.size_px / 2)
        top, bottom = int(self.pos[1]), int(self.pos[1] + self.size_px)
        self.popup.anchor_override = (cx, top - round(8 * self.k)) if top > self.sh * 0.4 else \
            (cx, bottom + round(80 * self.k))
        _PENDING_ASK["text"] = text
        if self.popup.visible or self.popup.orb_on:     # busy talking: stop that first, then ask
            if self.mode == "speaking":
                self.actions.put("stop")
        log.info("Quick menu: %s", text[:60])

    def ask_clipboard(self) -> None:
        try:
            clip = str(self.root.clipboard_get() or "").strip()
        except tk.TclError:
            clip = ""
        if not clip:
            self.bubble_show("Copy some text first (select it and press Ctrl+C), then pick this again.",
                             header="Buddy", seconds=8)
            return
        self.ask("Explain this simply in a few sentences:\n\n" + clip[:3000])

    # drop files on him ------------------------------------------------------------------------------
    def _enable_drop(self, hwnd: int) -> None:
        """Files dragged from File Explorer onto the buddy: Jarvis explains / summarises them (2026-12-15)."""
        try:
            u, sh = ctypes.windll.user32, ctypes.windll.shell32
            LRESULT = ctypes.c_ssize_t
            WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
            u.CallWindowProcW.argtypes = [ctypes.c_void_p, wintypes.HWND, wintypes.UINT, wintypes.WPARAM,
                                          wintypes.LPARAM]
            u.CallWindowProcW.restype = LRESULT
            u.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_void_p]
            u.SetWindowLongPtrW.restype = ctypes.c_void_p
            sh.DragQueryFileW.argtypes = [ctypes.c_void_p, wintypes.UINT, wintypes.LPWSTR, wintypes.UINT]
            sh.DragFinish.argtypes = [ctypes.c_void_p]
            for msg in (0x0233, 0x004A, 0x0049):      # WM_DROPFILES, WM_COPYDATA, WM_COPYGLOBALDATA
                u.ChangeWindowMessageFilterEx(hwnd, msg, 1, None)
            sh.DragAcceptFiles(hwnd, True)

            def proc(h, msg, wp, lp):
                if msg == 0x0233:
                    try:
                        self._dropped(wp)
                    except Exception:  # noqa: BLE001
                        log.exception("Dropped file failed")
                    return 0
                return u.CallWindowProcW(self._old_proc, h, msg, wp, lp)

            self._drop_proc = WNDPROC(proc)                # (kept, or Windows would call freed memory)
            self._old_proc = u.SetWindowLongPtrW(hwnd, -4, ctypes.cast(self._drop_proc, ctypes.c_void_p))
        except Exception:  # noqa: BLE001
            log.exception("Couldn't let files be dropped on the buddy")

    def _dropped(self, hdrop) -> None:
        sh = ctypes.windll.shell32
        n = sh.DragQueryFileW(hdrop, 0xFFFFFFFF, None, 0)
        paths = []
        for i in range(min(n, 6)):
            buf = ctypes.create_unicode_buffer(1024)
            sh.DragQueryFileW(hdrop, i, buf, 1024)
            if buf.value:
                paths.append(buf.value)
        sh.DragFinish(hdrop)
        if not paths:
            return
        self.wave_until = time.time() + 1.6
        log.info("Buddy: %d file(s) dropped on him", len(paths))
        if len(paths) == 1 and Path(paths[0]).is_dir():
            self.ask(f"Tell me briefly what is in this folder and what it seems to be for: {paths[0]}")
        elif len(paths) == 1:
            self.ask("Explain this file to me simply: what it is and its main points, in a few sentences. Use "
                     "read_document, pdf_extract or look_at_image, whichever fits. File: " + paths[0])
        else:
            self.ask("Give me a short summary of each of these files (what it is and its main points). Use "
                     "read_document, pdf_extract or look_at_image, whichever fits. Files: " + "; ".join(paths))

    # highlights -------------------------------------------------------------------------------------
    def _watch_highlight(self, now: float, mx: int, my: int) -> None:
        """A drag-select or double-click in another app: read what was highlighted and offer to explain it."""
        mode = self.s.get("highlight", "chip")
        if mode == "off":
            return
        down = bool(ctypes.windll.user32.GetAsyncKeyState(0x01) & 0x8000)
        if down and self.mouse_down is None:
            self.mouse_down = (mx, my, now)
            return
        if down or self.mouse_down is None:
            return
        x0, y0, t0 = self.mouse_down
        self.mouse_down = None
        lx, ly, lt = self.last_up
        self.last_up = (mx, my, now)
        dragged = math.hypot(mx - x0, my - y0) > 10 and now - t0 > 0.12
        double = now - lt < 0.5 and math.hypot(mx - lx, my - ly) < 6
        if not (dragged or double):
            if self.chip and self.chip.shown and not self._over_chip(mx, my):
                self.chip_hide()                           # clicked elsewhere: the selection is gone
            return
        u = ctypes.windll.user32
        h = u.WindowFromPoint(wintypes.POINT(mx, my))
        cls = ctypes.create_unicode_buffer(64)
        u.GetClassNameW(u.GetAncestor(h, 2) if h else 0, cls, 64)
        if cls.value.startswith("Tk"):                     # in Jarvis's own windows
            return
        if self.sel_reader is None:
            self.sel_reader = SelectionReader()
        self.sel_reader.jobs.put((mx, my, bool(double and not dragged)))

    def _mouse_tick(self) -> None:
        """Watches the left mouse button often (clicks are short) for highlights."""
        try:
            if self.s["on"] and not self._fullscreen and self.hidden_for != "aside":
                mx, my = self._cursor()
                self._watch_highlight(time.time(), mx, my)
                self._pet_check(time.time(), mx, my)
        except Exception:  # noqa: BLE001
            log.exception("Highlight watch failed")
        self.root.after(30, self._mouse_tick)

    # games (2026-12-15) ----------------------------------------------------------------------------------
    GAME_REQ = ROOT / "data" / "buddy-game.json"

    def game_open(self, kind: str) -> None:
        kind = "rps" if kind in ("rps", "rock paper scissors", "rock-paper-scissors") else "ttt"
        old = getattr(self, "game", None)
        score = old["score"] if old and old["kind"] == kind else [0, 0, 0]
        self.game = {"kind": kind, "board": [""] * 9, "turn": "X", "result": "", "score": score}
        if getattr(self, "game_layer", None) is None:
            self.game_layer = _Layer(self.root, self.alpha_cls, 10, 10)
            self.game_layer.top.bind("<ButtonPress-1>", self._game_click)
        self.wave_until = time.time() + 2
        self.play("pop")
        log.info("Buddy: playing %s", "tic-tac-toe" if kind == "ttt" else "rock-paper-scissors")
        self._game_draw()

    def _game_draw(self) -> None:
        g = getattr(self, "game", None)
        if not g or not self.game_layer:
            return
        img, self._game_areas = render_game(g, self.k)
        if (img.width, img.height) != (self.game_layer.w, self.game_layer.h):
            self.game_layer.resize(img.width, img.height)
        self._game_xy = getattr(self, "_game_xy", None) if self.game_layer.shown else None
        if not self._game_xy:
            self._game_xy = self._beside(img.width, img.height)
        self.game_layer.show_image(img, *self._game_xy)

    def game_close(self) -> None:
        self.game = None
        self._game_xy = None
        if getattr(self, "game_layer", None):
            self.game_layer.hide()

    def _game_click(self, e) -> None:
        g = getattr(self, "game", None)
        if not g:
            return
        act = next((a for x0, y0, x1, y1, a in getattr(self, "_game_areas", [])
                    if x0 <= e.x <= x1 and y0 <= e.y <= y1), None)
        if not act:
            return
        self.play("click", gap=0)
        if act == "close":
            self.game_close()
        elif act == "again":
            self.game_open(g["kind"])
        elif act == "switch":
            self.game_open("rps" if g["kind"] == "ttt" else "ttt")
        elif act.startswith("cell"):
            g["board"][int(act[4:])] = "X"
            g["turn"] = "O"
            if not self._game_end(g):
                self.root.after(650, self._game_buddy_move)
            self._game_draw()
        elif act.startswith("rps:"):
            g["you"], g["me"], g["result"], g["shaking"] = act[4:], None, "", 1
            self._game_draw()
            self.root.after(350, self._rps_shake)

    def _game_buddy_move(self) -> None:
        g = getattr(self, "game", None)
        if not g or g["kind"] != "ttt" or g["result"]:
            return
        g["board"][ttt_move(g["board"])] = "O"
        g["turn"] = "X"
        self._game_end(g)
        self._game_draw()

    def _rps_shake(self) -> None:
        g = getattr(self, "game", None)
        if not g or g["kind"] != "rps" or not g.get("shaking"):
            return
        if g["shaking"] < 3:
            g["shaking"] += 1
            self._game_draw()
            self.root.after(350, self._rps_shake)
            return
        g["shaking"] = 0
        g["me"] = random.choice([kk for kk, _, _ in RPS])
        if g["me"] == g["you"]:
            g["result"] = "draw"
        else:
            g["result"] = "X" if RPS_BEATS[g["you"]] == g["me"] else "O"
        self._game_end(g, keep=True)
        self._game_draw()

    def _game_end(self, g: dict, keep: bool = False) -> bool:
        res = g["result"] if keep else ttt_winner(g["board"])
        if not res:
            return False
        g["result"] = res
        i = {"X": 0, "O": 1, "draw": 2}[res]
        g["score"][i] += 1
        now = time.time()
        if res == "X":                                  # you won: he cheers for you anyway
            self.celebrate(6)
            self.wave_until = now + 2.5
            self.play("aww", gap=0)
        elif res == "O":                                # he won: a little victory spin
            self.do_trick("spin")
            self.play("cheer", gap=0)
        else:
            self.wave_until = now + 1.5
        return True

    def _check_game_req(self) -> None:
        try:
            if not self.GAME_REQ.exists():
                return
            req = json.loads(self.GAME_REQ.read_text(encoding="utf-8"))
            self.GAME_REQ.unlink()
        except Exception:  # noqa: BLE001
            return
        if time.time() - float(req.get("t", 0)) < 30:
            self.game_open(str(req.get("game") or "ttt"))

    def _pet_check(self, now: float, mx: int, my: int) -> None:
        """Rub the mouse back and forth over his head (no button pressed) and he loves it (2026-12-15)."""
        if not isinstance(self.char, Robot) or self.drag or self.trick:
            return
        S = self.size_px
        x0, y0 = self.pos[0], self.pos[1]
        over = x0 + S * 0.2 <= mx <= x0 + S * 0.8 and y0 <= my <= y0 + S * 0.5
        if not over or ctypes.windll.user32.GetAsyncKeyState(0x01) & 0x8000:
            self._pet_prev = None
            return
        prev = getattr(self, "_pet_prev", None)
        self._pet_prev = mx
        if prev is None or abs(mx - prev) < 2:
            return
        d = 1 if mx > prev else -1
        flips = getattr(self, "_pet_flips", [])
        if d != getattr(self, "_pet_dir", 0):
            self._pet_dir = d
            flips = [f for f in flips if now - f < 1.5] + [now]
        self._pet_flips = flips
        if len(flips) >= 3:
            if now > self.char.pet_until:
                log.info("Buddy: being petted")
            self.char.pet_until = now + 2.5
            self.sleeping = False
            self.play("purr", gap=1.3)

    def _look_up(self, word: str, now: float) -> None:
        """Word helper: a double-clicked word's meaning in a bubble."""
        if len(word) < 4 or not word.replace("-", "").isalpha():
            return
        if word.lower() == self.last_word[0] and now - self.last_word[1] < 90:
            return
        self.last_word = (word.lower(), now)
        self.bubble_show("Looking it up...", header=word, seconds=15)

        def run():
            import urllib.request
            try:
                req = urllib.request.Request("http://127.0.0.1:8000/v1/buddy/word",
                                             json.dumps({"word": word}).encode(),
                                             {"Content-Type": "application/json"})
                res = json.load(urllib.request.urlopen(req, timeout=40))
            except Exception as exc:  # noqa: BLE001
                res = {"ok": False, "error": str(exc)}
            self.word_q.put((word, res))

        import threading
        threading.Thread(target=run, daemon=True, name="buddy-word").start()

    def _take_word(self) -> None:
        try:
            word, res = self.word_q.get_nowait()
        except queue.Empty:
            return
        if res.get("ok") and res.get("meaning"):
            text = res["meaning"]
            self.bubble_show(text, header=word, seconds=20)
            self.play("pop")
        else:
            self.bubble_show("I couldn't look that up just now.", header=word, seconds=6)

    # sounds, tricks, timers, weather, apps ---------------------------------------------------------
    def play(self, name: str, gap: float = 1.0) -> None:
        if not self.s.get("sounds", True) or self._exam or self.popup.orb_on or self.mode == "speaking":
            return
        now = time.time()
        if now - self._last_sound.get(name, 0) < gap:
            return
        self._last_sound[name] = now
        f = SOUND_DIR / f"{name}.wav"
        if f.exists():
            try:
                import winsound
                winsound.PlaySound(str(f), winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
            except Exception:  # noqa: BLE001
                pass

    def do_trick(self, kind: str = "") -> None:
        if not isinstance(self.char, Robot) or self.drag:
            return
        self.trick = (kind or random.choice(("spin", "loop")), time.time())
        self.sleeping = False
        self.play("spin")
        log.info("Buddy: trick (%s)", self.trick[0])

    def _trick_frame(self, now: float) -> tuple[float, float]:
        """(dx, dy) screen offset for this frame of a trick; also sets his spin."""
        if not self.trick or not isinstance(self.char, Robot):
            return 0.0, 0.0
        kind, t0 = self.trick
        dur = 1.0 if kind == "spin" else 1.3
        p = (now - t0) / dur
        if p >= 1:
            self.trick, self.char.spin = None, 0.0
            return 0.0, 0.0
        e = p * p * (3 - 2 * p)                            # ease in and out
        self.char.spin = -360 * e
        if kind == "spin":
            return 0.0, -0.35 * self.size_px * math.sin(math.pi * p)      # a hop while he twirls
        R = 0.55 * self.size_px                            # loop-the-loop: a circle up and over
        a = math.tau * e
        return R * math.sin(a), -R * (1 - math.cos(a))

    # mood colours (2026-12-15) ------------------------------------------------------------------------------
    def celebrate(self, seconds: float = 12) -> None:
        """You finished something: he glows green for a bit."""
        self._green_until = time.time() + seconds

    def _mood_tick(self, now: float) -> None:
        if now - getattr(self, "_last_moodc", 0) < 1.0 or not isinstance(self.char, Robot):
            return
        self._last_moodc = now
        try:                                               # a deadline ticked off: green
            dl = json.loads(DEADLINES.read_text(encoding="utf-8")) if DEADLINES.exists() else []
            n_done = sum(1 for d in dl if isinstance(d, dict) and d.get("done"))
        except (OSError, ValueError):
            n_done = None
        prev = getattr(self, "_done_count", None)
        if n_done is not None:
            if prev is not None and n_done > prev:
                self.celebrate()
                self.wave_until = now + 2.5
                self.play("cheer", gap=0)
            self._done_count = n_done
        hour = time.localtime(now).tm_hour
        night = hour >= 23 or hour < 5
        tint = ""
        if self.s.get("mood_colours", True):
            tint = "done" if now < getattr(self, "_green_until", 0) else ("night" if night else "")
        if tint != getattr(self, "_tint", None):
            self._tint = tint
            self.char.set_tint(tint)
        if (night and self.s.get("mood_colours", True) and not self._exam and not self.s.get("quiet")
                and getattr(self, "_night_said", "") != time.strftime("%Y-%m-%d", time.localtime(now - 6 * 3600))
                and (hour < 5 or time.localtime(now).tm_min >= 30) and idle_seconds() < 60
                and not self.popup.visible and not self.card):
            self._night_said = time.strftime("%Y-%m-%d", time.localtime(now - 6 * 3600))
            self.bubble_show(random.choice(("It's getting late... time to sleep?",
                                            "Late night! Maybe save your work and rest?",
                                            "Your brain learns best after sleep. Bedtime?")), header="Buddy",
                             seconds=8)
            self.play("pop")

    # a friend drops by (2026-12-15) -------------------------------------------------------------------------
    def invite_friend(self) -> None:
        self._friend_next = 0.0
        self._friend_force = True

    def _friend_tick(self, now: float) -> None:
        """Now and then (every 40-90 min) a little coral robot flies in, they wave at each other, and it flies off."""
        f = getattr(self, "friend", None)
        if f:
            self._friend_frame(now, f)
            return
        if not hasattr(self, "_friend_next"):
            self._friend_next = now + random.uniform(2, 5) * 60
        if now < self._friend_next:
            return
        force = getattr(self, "_friend_force", False)
        busy = (not isinstance(self.char, Robot) or not self.s["on"] or self.s["size"] == "cursor" or self._exam
                or self._fullscreen or self.popup.visible or self.popup.orb_on or self.card or self.pointer
                or self.walk_target or self.trick or self.drag or self.hidden_for)
        if busy or (not force and (not self.s.get("friends", True) or idle_seconds() > 600)):
            if not force:
                self._friend_next = now + 30
            return
        self._friend_force = False
        self._friend_next = now + random.uniform(8, 20) * 60
        S = self.size_px
        fs = round(S * 0.85)
        from_left = self.pos[0] + S / 2 > self.sw / 2          # come from the far side, so he flies past the screen
        start_x = -fs if from_left else self.sw
        side = -1 if from_left else 1
        gx = self.pos[0] - fs - round(4 * self.k) if from_left else self.pos[0] + S + round(4 * self.k)
        if gx < 0 or gx + fs > self.sw:
            side, gx = -side, (self.pos[0] + S + round(4 * self.k)) if from_left else (self.pos[0] - fs - round(4 * self.k))
        gy = self.pos[1] + (S - fs) * 0.6
        bot = FriendRobot(fs)
        lay = _Layer(self.root, self.alpha_cls, fs, fs)
        u32 = ctypes.windll.user32                      # clicks go through him
        u32.SetWindowLongW(lay.hwnd, -20, u32.GetWindowLongW(lay.hwnd, -20) | 0x20)
        self.friend = {"bot": bot, "layer": lay, "pos": [float(start_x), float(gy)], "goal": (gx, gy),
                       "home": (float(start_x), float(gy) - 40 * self.k), "phase": "in", "t": now, "size": fs,
                       "prev": None}
        log.info("Buddy: a friend is visiting")
        self.play("whoosh")

    def _friend_frame(self, now: float, f: dict) -> None:
        if now - f.get("drawn", 0) < 0.03:
            return
        f["drawn"] = now
        bot, fs = f["bot"], f["size"]
        if f["phase"] in ("in", "out"):
            tx, ty = f["goal"] if f["phase"] == "in" else f["home"]
            dx, dy = tx - f["pos"][0], ty - f["pos"][1]
            dist = math.hypot(dx, dy)
            if dist < 2:
                if f["phase"] == "in" and "acts" in f:      # back at his spot: on to the next game
                    self._friend_start(now, f)
                elif f["phase"] == "in":
                    f["phase"], f["t"] = "hi", now
                    self.wave_until = now + 3.5
                    self.play("pop")
                else:
                    f["layer"].hide()
                    try:
                        f["layer"].top.destroy()
                    except Exception:  # noqa: BLE001
                        pass
                    self.friend = None
                    return
            else:
                step = max(2 * self.k, min(dist * 0.08, 20 * self.k))
                f["pos"][0] += dx / dist * step
                f["pos"][1] += dy / dist * step
        if f["phase"] != "out" and (self.popup.visible or self._exam or self.hidden_for or self.drag):
            self._friend_stop(f)                            # something more important: he leaves
            f["phase"] = "out"
        elif f["phase"] == "hi" and now - f["t"] > 3.0:
            self._friend_start(now, f)
        elif f["phase"] == "play":
            self._friend_play(now, f)
        walking = f["phase"] in ("in", "out") or (f["phase"] == "play" and f.get("act") == "chase")
        vx = 0.0
        if f["prev"]:
            vx = (f["pos"][0] - f["prev"][0]) / max(0.01, now - f["prev"][1])
        f["prev"] = (f["pos"][0], now)
        bot.walking = walking
        bot.lean = max(-1.0, min(1.0, vx / (2.5 * fs))) if walking else 0.0
        bot.point_side = 1 if (self.pos[0] > f["pos"][0]) else -1
        mode = "wave" if f["phase"] == "hi" or (f["phase"] == "out" and now < self.wave_until) else "idle"
        ox = oy = 0.0
        tr = f.get("trick")                                 # his own spin / loop-the-loop
        if tr:
            p = (now - tr[1]) / (1.0 if tr[0] == "spin" else 1.3)
            if p >= 1:
                f.pop("trick", None)
                bot.spin = 0.0
            else:
                e = p * p * (3 - 2 * p)
                bot.spin = -360 * e
                if tr[0] == "spin":
                    oy = -0.35 * fs * math.sin(math.pi * p)
                else:
                    a = math.tau * e
                    ox, oy = 0.55 * fs * math.sin(a), -0.55 * fs * (1 - math.cos(a))
        me = (self.pos[0] + self.size_px / 2, self.pos[1] + self.size_px / 2)
        look = (max(-1.0, min(1.0, (me[0] - f["pos"][0]) / 400)), max(-1.0, min(1.0, (me[1] - f["pos"][1]) / 300)))
        try:
            img = bot.frame(now - self.t0, 0.0, mode, look)
            x = int(f["pos"][0] + ox)
            y = int(f["pos"][1] + oy)
            f["layer"].show(to_bgra(img), x, y)
        except Exception:  # noqa: BLE001
            log.exception("Friend frame failed")
            self.friend = None

    # what they get up to together (2026-12-17: "the friend does nothing, make him do something") ----------
    FRIEND_GAMES = ("dance", "tricks", "chase", "hug", "chat")
    FRIEND_DUR = {"dance": 10.0, "tricks": 7.0, "chase": 7.0, "hug": 4.5, "chat": 8.5}
    FRIEND_CHATS = (("Hey! Want to play?", "Always! Race you!"),
                    ("Nice hat!", "Thanks, I made it myself!"),
                    ("What are you up to?", "Helping my human. You?"),
                    ("Beep boop!", "Boop beep! Ha ha!"),
                    ("Did you charge today?", "100%! Let's go!"),
                    ("Missed you, buddy!", "Missed you too!"),
                    ("Look, I learned a new trick!", "Show me, show me!"))

    def _friend_start(self, now: float, f: dict) -> None:
        """Start the next game of the visit, or say bye when they've played three."""
        if "acts" not in f:
            f["acts"] = random.sample(self.FRIEND_GAMES, 3)
        busy_bubble = bool(self.bubble and self.bubble.shown)
        while f["acts"] and f["acts"][0] == "chat" and busy_bubble:
            f["acts"].pop(0)
        if not f["acts"]:
            f["phase"] = "out"
            self.wave_until = now + 2.5
            self.play("whoosh")
            return
        act = f["acts"].pop(0)
        f["act"], f["phase"], f["t"] = act, "play", now
        log.info("Buddy: playing with his friend (%s)", act)
        bot = f["bot"]
        if act == "dance":
            self._party_until = now + self.FRIEND_DUR["dance"]
            bot.dance = True
            self.play("cheer", gap=0)
        elif act == "hug":
            self.char.pet_until = bot.pet_until = now + 4.0
            self.play("purr", gap=0)
        elif act == "chat":
            a, b = random.choice(self.FRIEND_CHATS)
            self.bubble_show(a, header="Jarvis", seconds=4)
            f["reply"] = b
        elif act == "chase":
            S = self.size_px
            cx, cy = self.pos[0] + S / 2, self.pos[1] + S / 2
            f["ang0"] = math.atan2(f["pos"][1] + f["size"] / 2 - cy, f["pos"][0] + f["size"] / 2 - cx)
            self.play("whoosh", gap=0)
        elif act == "tricks":
            f["turn"] = 0

    def _friend_play(self, now: float, f: dict) -> None:
        act, el, S, fs = f["act"], now - f["t"], self.size_px, f["size"]
        if act == "tricks":                                 # take turns: spin, spin, loop, loop
            n = min(4, int(el / 1.6) + 1)
            while f["turn"] < n:
                kind = "spin" if f["turn"] < 2 else "loop"
                if f["turn"] % 2 == 0:
                    self.do_trick(kind)
                else:
                    f["trick"] = (kind, now)
                    self.play("spin", gap=0)
                f["turn"] += 1
        elif act == "chase":                                # zooms round and round him
            cx, cy = self.pos[0] + S / 2, self.pos[1] + S / 2
            a = f["ang0"] + el * 2.2
            r = S * 0.95 * min(1.0, el / 0.6)
            px, py = f["pos"]
            f["pos"] = [px + (cx + r * math.cos(a) - fs / 2 - px) * 0.5, py + (cy + r * 0.55 * math.sin(a) - fs / 2 - py) * 0.5]
        elif act == "chat" and el > 4.0 and f.get("reply"):
            self.bubble_show(f.pop("reply"), header="His friend", seconds=4)
        if el > self.FRIEND_DUR[act]:
            self._friend_stop(f)
            f["phase"] = "in"                               # back to his spot, then the next game

    def _friend_stop(self, f: dict) -> None:
        f["bot"].dance = False
        self._party_until = 0.0
        if f.get("act") == "chat":
            self.bubble_hide()

    def _timer_tick(self, now: float) -> None:
        if now - self._last_timer < 1.0:
            return
        self._last_timer = now
        try:
            m = REMINDERS.stat().st_mtime
            if m != self._timers_mtime:
                self._timers_mtime = m
                rems = json.loads(REMINDERS.read_text(encoding="utf-8"))
                self._timers = [r for r in rems if isinstance(r, dict) and r.get("timer")]
        except (OSError, ValueError):
            self._timers = []
        live = [r for r in self._timers if float(r.get("due", 0)) > now]
        done = [r for r in self._timers if r.get("id") in self._timer_ids and float(r.get("due", 0)) <= now]
        for r in done:                                     # a timer just ran out: wave and do a trick
            self._timer_ids.discard(r.get("id"))
            self.wave_until = now + 2.5
            self.do_trick("spin")
            self.celebrate()
        if not isinstance(self.char, Robot):
            return
        if live:
            r = min(live, key=lambda r: float(r["due"]))
            self._timer_ids.update(x.get("id") for x in live)
            total = max(1.0, float(r["due"]) - float(r.get("created") or r["due"] - 60))
            self.char.timer_frac = max(0.0, min(1.0, 1 - (float(r["due"]) - now) / total))
        else:
            self.char.timer_frac = None
            self._timer_ids = {i for i in self._timer_ids if any(r.get("id") == i for r in self._timers)}

    def _weather_tick(self, now: float) -> None:
        if not isinstance(self.char, Robot):
            return
        if not self.s.get("weather", True):
            self.char.wear = ""
            return
        if now - self._last_weather > 1800:
            self._last_weather = now

            def run():
                try:
                    self.weather = weather_now()
                except Exception as exc:  # noqa: BLE001
                    log.info("Buddy weather: %s", exc)
            import threading
            threading.Thread(target=run, daemon=True, name="buddy-weather").start()
        w = self.weather or {}
        wear = ""
        try:
            code, temp, day = int(w.get("weather_code", -1)), float(w.get("temperature_2m", 25)), w.get("is_day", 1)
            if code in RAIN_CODES:
                wear = "umbrella"
            elif temp >= 33 and day:
                wear = "shades"
            elif temp <= 16:
                wear = "scarf"
        except (TypeError, ValueError):
            pass
        if wear != self.char.wear:
            log.info("Buddy weather look: %s", wear or "none")
            self.char.wear = wear

    def _is_exam_window(self) -> bool:
        if not self.s.get("app_react", True):
            return False
        h = ctypes.windll.user32.GetForegroundWindow()
        if not h:
            return False
        title, exe = window_info(h)
        return bool(EXAM_RE.search(title)) or exe in ("safeexambrowser.exe", "lockdownbrowser.exe")

    def _apps_tick(self, now: float) -> None:
        """React to the app in front: a cheer for VS Code, popcorn for YouTube. And dance to music."""
        if isinstance(self.char, Robot):
            want = bool(self.s.get("dance", True)) and not self._exam
            if want and getattr(self, "_music", None) is None:
                self._music = MusicMeter()
            dance = want and self._music.playing and self.mode != "speaking" and not self.popup.orb_on
            dance = dance or time.time() < getattr(self, "_party_until", 0.0)     # dancing with his friend
            if dance != self.char.dance:
                self.char.dance = dance
                log.info("Buddy: %s", "dancing to your music" if dance else "stopped dancing")
        if now - self._last_app < 1.5 or not isinstance(self.char, Robot):
            return
        self._last_app = now
        if not self.s.get("app_react", True):
            self.char.prop = ""
            return
        h = ctypes.windll.user32.GetForegroundWindow()
        if not h:
            return
        title, exe = window_info(h)
        if title.startswith("Jarvis") and exe.startswith("python"):
            return
        self._app_hwnd = h                               # the app you're using (for "show me where")
        self.char.prop = "popcorn" if ("youtube" in title.lower() and "studio" not in title.lower()
                                       and "youtube music" not in title.lower()) else ""
        app = "code" if exe in ("code.exe", "cursor.exe") or title.endswith("Visual Studio Code") else ""
        if app and now - self._app_said.get(app, 0) > 1800 and not self.popup.visible:
            self._app_said[app] = now
            self.wave_until = now + 2.0
            self.bubble_show(random.choice(("Let's go! Time to code.", "Coding time! You've got this.",
                                            "Let's build something cool.")), header="Buddy", seconds=5)
            self.play("pop")

    def _over_chip(self, x: int, y: int) -> bool:
        cx, cy = self.chip_xy
        return bool(self.chip) and cx <= x <= cx + self.chip.w and cy <= y <= cy + self.chip.h

    def _take_highlight(self, now: float) -> None:
        if not self.sel_reader:
            return
        try:
            (x, y, dbl), text = self.sel_reader.results.get_nowait()
        except queue.Empty:
            return
        words = len(text.split())
        if not (2 <= len(text) <= 1200) or not any(c.isalpha() for c in text) or words > 180:
            return
        if text == self.last_sel[0] and now - self.last_sel[1] < 4:
            return
        self.last_sel = (text, now)
        log.info("Buddy: you highlighted %d words", words)
        if dbl and words == 1 and self.s.get("word_help", True):
            self._look_up(text.strip(".,;:!?()[]\"'"), now)
        if self.s.get("highlight") == "auto":
            if not (self.popup.visible or self.popup.orb_on):
                self.explain_highlight(text)
            return
        img = render_chip(self.k)
        if self.chip is None:
            self.chip = _Layer(self.root, self.alpha_cls, img.width, img.height)
            self.chip.top.bind("<ButtonPress-1>", lambda e: self._chip_click())
            self.chip.top.bind("<ButtonPress-3>", lambda e: self.chip_hide())
        self.chip_xy = self._clamp(x + round(14 * self.k), y + round(14 * self.k), img.width, img.height)
        self.chip.show_image(img, *self.chip_xy)
        self.chip_text, self.chip_until = text, now + 7
        self.play("pop", gap=3)
        self.wave_until = max(self.wave_until, now + 0.8) if not self.sleeping else self.wave_until

    def _chip_click(self) -> None:
        text = self.chip_text
        self.chip_hide()
        if text:
            self.explain_highlight(text)

    def chip_hide(self) -> None:
        if self.chip:
            self.chip.hide()
        self.chip_text = ""

    def explain_highlight(self, text: str) -> None:
        """Teach the highlighted topic on a lesson card (visual_explain): the buddy walks over and explains."""
        # straight to the lesson card (2026-12-15, "faster lessons"): no chat turn first
        self.ask("\x01lesson\x01" + " ".join(text.split())[:1500])

    # seasonal looks ---------------------------------------------------------------------------------
    EXAM_WORDS = ("exam", "test", "practical", "viva", "quiz", "assessment")

    def _season(self, now: float) -> None:
        """Santa hat through December, party hat at New Year and on your birthday, and a headband plus a
        good-luck wave on exam days (from your deadlines)."""
        hat = ""
        lt = time.localtime(now)
        md = time.strftime("%m-%d", lt)
        if self.s.get("seasonal", True):
            if md in ("12-31", "01-01") or (self.s.get("birthday") and md == str(self.s["birthday"])[-5:]):
                hat = "party"
            elif lt.tm_mon == 12 and lt.tm_mday <= 26:
                hat = "santa"
            today = time.strftime("%Y-%m-%d", lt)
            try:
                dls = json.loads(DEADLINES.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                dls = []
            for d in dls if isinstance(dls, list) else []:
                title = str(d.get("title") or "")
                if d.get("done") or d.get("due") != today or not any(w in title.lower() for w in self.EXAM_WORDS):
                    continue
                at = str(d.get("time") or "")
                try:
                    end = time.mktime(time.strptime(f"{today} {at}", "%Y-%m-%d %H:%M")) + 3 * 3600 if at else None
                except ValueError:
                    end = None
                if end is not None and now > end:
                    continue
                hat = "band"
                if lt.tm_hour >= 6 and (self.s.get("nudges") or {}).get("reminders", True):
                    self._nudge_once(f"luck:{d.get('id')}:{today}", "Good luck!",
                                     f"Good luck in {title[:120]} today! You've prepared for this. You've got it.")
                break
        if isinstance(self.char, Robot):
            self.char.hat = hat
        if hat != self.look_hat:
            self.look_hat = hat
            log.info("Buddy look: %s", hat or "plain")

    # wandering -----------------------------------------------------------------------------------
    def _wander(self, now: float) -> None:
        """Now and then he strolls off along the screen or goes to sit on top of the window you're using,
        stays a little while, then walks back home."""
        if not self.s.get("explore", True) or self.s["size"] == "cursor" or self.card or self.teach_home \
                or getattr(self, "friend", None) \
                or self.drag or self.walk_target or self.sleeping or self.popup.visible or self.popup.orb_on \
                or (self.bubble and self.bubble.shown):
            return
        if self.explore_home:
            if now > self.wander_back_at:                       # time to go home
                self.walk_target, self.explore_home = self.explore_home, None
                self.walk_slow = True
                self.next_wander = now + random.uniform(60, 150)
            elif getattr(self, "wander_hops", 0) > 0 and now > getattr(self, "next_hop", 0):
                self.wander_hops -= 1                           # 2026-12-17: roam on to another spot
                self.next_hop = now + random.uniform(6, 14)
                self.walk_target = self._roam_spot()
                self.walk_slow = True
            return
        if now < self.next_wander or self.idle_s > 120:
            return
        S, k = self.size_px, self.k
        target = None
        u = ctypes.windll.user32
        h = u.GetForegroundWindow()
        if h and random.random() < 0.3 and not u.IsZoomed(h):
            cls = ctypes.create_unicode_buffer(64)
            u.GetClassNameW(h, cls, 64)
            r = wintypes.RECT()
            if not cls.value.startswith("Tk") and cls.value not in ("Progman", "WorkerW", "Shell_TrayWnd") \
                    and u.GetWindowRect(h, ctypes.byref(r)) and r.right - r.left > 5 * S and r.top - S > 0:
                # sit on its top edge, away from the close / maximise buttons on the right
                x = random.uniform(r.left + S * 0.5, r.right - S * 4)
                target = (x, r.top - S + round(8 * k))
        self.wander_hops, self.next_hop = 0, 0.0
        self.explore_home = (self.pos[0], self.pos[1])
        if target is None:                                      # roam: a few stops anywhere on the screen
            self.walk_target = self._roam_spot()
            self.wander_hops = random.randint(1, 3)
            self.next_hop = now + random.uniform(6, 14)
        else:
            self.walk_target = self._clamp(int(target[0]), int(target[1]), S, S)
        self.walk_slow = True
        self.wander_back_at = now + random.uniform(35, 70)
        self.play("whoosh")
        log.info("Buddy: going for a little walk")

    def _meander(self, dx: float, dy: float, dist: float, now: float) -> tuple[float, float]:
        """2026-12-17 ("move randomly, not a fixed path"): one step of a wandering walk. He heads roughly
        towards the spot but his heading drifts randomly, so he curves, swerves and loops a little; his pace
        changes and now and then he stops for a moment to look around. Returns (0, 0) while he pauses."""
        if now < getattr(self, "_pause_until", 0.0):
            return 0.0, 0.0
        want = math.atan2(dy, dx)
        h = getattr(self, "_heading", None)
        if h is None or now - getattr(self, "_heading_t", 0.0) > 1.0:     # a new walk: set off at an angle
            h = want + random.uniform(-1.3, 1.3)
            self._wobble = random.uniform(-0.8, 0.8)
        self._heading_t = now
        self._wobble = max(-1.3, min(1.3, getattr(self, "_wobble", 0.0) * 0.97 + random.uniform(-0.14, 0.14)))
        diff = (want - h + math.pi) % math.tau - math.pi
        pull = 0.035 if dist > 260 * self.k else 0.14 if dist > 110 * self.k else 0.4
        h += diff * pull + self._wobble * 0.06
        self._heading = h
        self._pace = max(0.45, min(1.45, getattr(self, "_pace", 1.0) + random.uniform(-0.09, 0.09)))
        if random.random() < 0.005 and dist > 150 * self.k:              # stop and look around
            self._pause_until = now + random.uniform(0.5, 1.8)
        step = 5 * self.k * self._pace
        return math.cos(h) * step, math.sin(h) * step

    def _roam_spot(self) -> tuple[int, int]:
        """2026-12-17: a random spot anywhere on the screen (up, down, left or right), above the taskbar,
        far enough from where he is now to be a real walk."""
        S, k = self.size_px, self.k
        r = wintypes.RECT()
        if not ctypes.windll.user32.SystemParametersInfoW(0x30, 0, ctypes.byref(r), 0):   # SPI_GETWORKAREA
            r.left, r.top, r.right, r.bottom = 0, 0, self.sw, self.sh
        m = round(20 * k)
        x0, y0 = self.pos
        x = y = 0.0
        for _ in range(8):
            x = random.uniform(r.left + m, max(r.left + m, r.right - S - m))
            y = random.uniform(r.top + m, max(r.top + m, r.bottom - S - m))
            if math.hypot(x - x0, y - y0) > 260 * k:
                break
        return self._clamp(int(x), int(y), S, S)

    # moods ----------------------------------------------------------------------------------------
    def _mood(self, now: float, mode: str, mx: int, my: int) -> str:
        """The robot's mood while nothing else is going on: asleep, waving, yawning or happy."""
        if now - self._last_idle > 1.0:
            self._last_idle = now
            self.idle_s = idle_seconds()
            if self.idle_s > 300:                          # away for 5 minutes: a nap, and the break timer resets
                self.active_since = now
                if not self.sleeping and not self.card and not self.walk_target:
                    self.sleeping = True
                    log.info("Buddy: napping (you're away)")
            elif self.sleeping and self.idle_s < 3:        # you're back: wake up and wave
                self.sleeping = False
                self.wave_until = now + 2.8
                log.info("Buddy: welcome back")
        if mode != "idle":
            self.sleeping = self.sleeping and mode == "idle"
            return mode
        if self.sleeping:
            return "sleep"
        if now < self.wave_until:
            return "wave"
        hour = time.localtime().tm_hour
        if (hour >= 23 or hour < 5) and now > self.next_yawn:   # late at night: a yawn now and then
            self.yawn_until, self.next_yawn = now + 2.8, now + random.uniform(70, 160)
        if now < self.yawn_until:
            return "yawn"
        S = self.size_px
        if math.hypot(mx - (self.pos[0] + S / 2), my - (self.pos[1] + S / 2)) < S * 1.4 and not self.drag:
            return "happy"
        return "idle"

    def _watch_windows(self, now: float) -> None:
        """When you switch to another window he glances at it for a moment."""
        if now - self._last_fg < 0.4:
            return
        self._last_fg = now
        u = ctypes.windll.user32
        h = u.GetForegroundWindow()
        if not h or h == self.fg_hwnd:
            return
        self.fg_hwnd = h
        cls = ctypes.create_unicode_buffer(64)
        u.GetClassNameW(h, cls, 64)
        if cls.value.startswith("Tk") or cls.value in ("Shell_TrayWnd", "Progman", "WorkerW"):
            return
        r = wintypes.RECT()
        if u.GetWindowRect(h, ctypes.byref(r)):
            self.glance = ((r.left + r.right) // 2, (r.top + r.bottom) // 2, now + 1.6)

    # pop-ups --------------------------------------------------------------------------------------
    def _nudge_once(self, key: str, header: str, text: str) -> None:
        if key in self._nudged:
            return
        self._nudged[key] = time.time()
        cut = time.time() - 3 * 86400
        self._nudged = {k: v for k, v in self._nudged.items() if v > cut}
        try:
            NUDGE_STATE.write_text(json.dumps(self._nudged), encoding="utf-8")
        except OSError:
            pass
        self._nudge_wait.append((header, text))

    def _check_nudges(self, now: float) -> None:
        on = self.s.get("nudges") or {}
        if on.get("reminders", True):
            self._upcoming(now)
        if on.get("battery", True):
            b = battery()
            if b:
                plugged, pct = b
                if plugged:
                    for k in [k for k in self._nudged if k.startswith("bat:")]:
                        self._nudged.pop(k, None)
                else:
                    for level in (10, 20):
                        if pct <= level:
                            self._nudge_once(f"bat:{level}", "Battery",
                                             f"Battery is at {pct}%. Time to plug in the charger.")
                            break
        if on.get("learned", True) and time.localtime(now).tm_hour >= 9:
            day = time.strftime("%Y-%m-%d", time.localtime(now))
            if f"til:{day}" not in self._nudged:
                fact = learned_fact(day)
                if fact:
                    self._nudge_once(f"til:{day}", f"Today I learned · {fact[0]}", fact[1][:260])
            try:                                        # 2026-12-17: the study coach's daily reminder
                sn = json.loads((ROOT / "data" / "study" / "nudge.json").read_text(encoding="utf-8"))
                if sn.get("day") == day and sn.get("text"):
                    self._nudge_once(f"study:{day}", "Study time", str(sn["text"])[:300])
            except (OSError, ValueError):
                pass
            try:                                        # 2026-12-17: today's idea to improve Jarvis (memory map)
                idea = json.loads((ROOT / "data" / "buddy-idea.json").read_text(encoding="utf-8"))
                if idea.get("status") == "new" and str(idea.get("id", ""))[:10] == day:
                    self._nudge_once(f"idea:{idea['id']}", "Idea · I could learn something new",
                                     (f"{idea['idea']} {idea.get('why', '')} Say \"Jarvis, learn it\" "
                                      "if you'd like that.")[:300])
            except (OSError, ValueError, KeyError):
                pass
        if on.get("breaks", True) and now - self.active_since > 3600 and now - self.last_break > 3600 \
                and not self._fullscreen:
            self.last_break = now
            self._nudge_wait.append(("Break time", "You've been at the PC for an hour. Stand up, stretch "
                                                   "and drink some water?"))

    def _upcoming(self, now: float) -> None:
        try:
            rems = json.loads(REMINDERS.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            rems = []
        for r in rems if isinstance(rems, list) else []:
            try:
                due = float(r.get("due") or 0)
            except (TypeError, ValueError):
                continue
            left = due - now
            if 60 < left <= 600 and r.get("text") and not r.get("timer"):
                self._nudge_once(f"rem:{r.get('id')}:{int(due)}", "Coming up",
                                 f"In {round(left / 60)} min: {str(r['text'])[:160]}")
        try:
            dls = json.loads(DEADLINES.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            dls = []
        lt = time.localtime(now)
        today = time.strftime("%Y-%m-%d", lt)
        tomorrow = time.strftime("%Y-%m-%d", time.localtime(now + 86400))
        for d in dls if isinstance(dls, list) else []:
            if d.get("done") or not d.get("title"):
                continue
            title, due, at = str(d["title"])[:140], str(d.get("due") or ""), str(d.get("time") or "")
            if due == today:
                start = None
                if at:
                    try:
                        start = time.mktime(time.strptime(f"{due} {at}", "%Y-%m-%d %H:%M"))
                    except ValueError:
                        start = None
                if start is not None and start < now:      # already over: nothing to say
                    continue
                if lt.tm_hour >= 7:
                    self._nudge_once(f"dl-today:{d.get('id')}:{due}", "Today",
                                     f"Due today{(' at ' + at) if at else ''}: {title}")
                if start is not None:
                    if 0 < start - now <= 3600:
                        self._nudge_once(f"dl-soon:{d.get('id')}:{due}", "Coming up",
                                         f"At {at}: {title} (in {round((start - now) / 60)} min)")
            elif due == tomorrow and lt.tm_hour >= 18:
                self._nudge_once(f"dl-tmrw:{d.get('id')}:{due}", "Tomorrow",
                                 f"Tomorrow{(' at ' + at) if at else ''}: {title}")

    def _show_waiting_nudge(self, now: float) -> None:
        """Show the next pop-up when the moment is right: not while he's talking, not in a full-screen app,
        not while you're away (it waits for you)."""
        if not self._nudge_wait or self.popup.visible or self.popup.orb_on or self._fullscreen:
            return
        if self.idle_s > 60 or (self.bubble and self.bubble.shown):
            return
        header, text = self._nudge_wait.pop(0)
        self.bubble_show(text, header=header, seconds=25)
        self.wave_until = now + 2.2
        self.play("pop")
        log.info("Buddy pop-up: %s", header)

    # geometry ---------------------------------------------------------------------------------
    @staticmethod
    def _clamp(x: int, y: int, w: int, h: int) -> tuple[int, int]:
        u32 = ctypes.windll.user32
        vx, vy, vw, vh = (u32.GetSystemMetrics(i) for i in (76, 77, 78, 79))
        return max(vx, min(x, vx + vw - w)), max(vy, min(y, vy + vh - h))

    def _beside(self, w: int, h: int, prefer_above: bool = False) -> tuple[int, int]:
        """A spot for a w x h window next to the buddy (left of it on the right half of the screen)."""
        bx, by, bs = int(self.pos[0]), int(self.pos[1]), self.size_px
        gap = round(10 * self.k)
        if prefer_above and by - h - gap > 0:
            x = bx + bs // 2 - w // 2 if bs > 60 else bx - w // 2
            return self._clamp(x, by - h - gap, w, h)
        x = bx - w - gap if bx + bs / 2 > self.sw / 2 else bx + bs + gap
        y = by + bs - h
        return self._clamp(x, y, w, h)

    def _place_others(self) -> None:
        if self.bubble and self.bubble.shown and self._bubble_img is not None:
            self.bubble.show_image(self._bubble_img, *self._beside(*self._bubble_img.size, prefer_above=True))
        if self.card_layer and self.card_layer.shown and self._card_img is not None:
            self.card_layer.show_image(self._card_img, *(self.card_xy or self._beside(*self._card_img.size)))

    # bubble (quiet mode) ---------------------------------------------------------------------
    _bubble_img: Image.Image | None = None
    _card_img: Image.Image | None = None

    def bubble_show(self, text: str, header: str = "Jarvis (quiet)", seconds: float | None = None) -> None:
        text = (text or "").strip()
        if not text:
            return
        try:
            img = render_bubble(text, self.k, round(330 * self.k), header)
        except Exception:  # noqa: BLE001
            log.exception("Bubble drawing failed")
            return
        if self.bubble is None:
            self.bubble = _Layer(self.root, self.alpha_cls, img.width, img.height)
            self.bubble.top.bind("<ButtonPress-1>", lambda e: self.bubble_hide())
        else:
            self.bubble.resize(img.width, img.height)
        self._bubble_img = img
        self.bubble.show_image(img, *self._beside(img.width, img.height, prefer_above=True))
        words = len(text.split())
        self.bubble_until = time.time() + (seconds or max(8.0, min(60.0, 4 + words / 2.5)))

    def bubble_hide(self) -> None:
        if self.bubble:
            self.bubble.hide()
        self._bubble_img = None

    # cards (visual_explain) -------------------------------------------------------------------
    def _board_spot(self, w: int, h: int) -> tuple[int, int]:
        """Where the lesson board goes, and send the buddy walking to stand beside it."""
        if self.s["size"] == "cursor" or not self.s["on"] or self._fullscreen:
            return self._beside(w, h)
        S, gap = self.size_px, round(10 * self.k)
        x, y = self._clamp(int(self.sw * 0.52 - w / 2), int(self.sh * 0.45 - h / 2), w, h)
        if x - S - gap >= 0:
            tx, side = x - S - gap, 1                  # he stands left of the board, pointing right
        else:
            tx, side = x + w + gap, -1
        ty = y + h - S
        if self.teach_home is None:
            self.teach_home = self.explore_home or (self.pos[0], self.pos[1])
            self.explore_home = None
        self.walk_target, self.point_side = self._clamp(int(tx), int(ty), S, S), side
        self.play("whoosh")
        return x, y

    def _render_card(self, card: dict) -> Image.Image:
        return render_card(card, self.k, round(340 * self.k), self.sh - round(60 * self.k), self.step_hi)

    def card_show(self, card: dict) -> None:
        if not (self.card and self.card.get("id") == card.get("id")):
            self.step_hi = -1
        try:
            img = self._render_card(card)
        except Exception:  # noqa: BLE001
            log.exception("Card drawing failed")
            return
        if self.card_layer is None:
            self.card_layer = _Layer(self.root, self.alpha_cls, img.width, img.height)
            self.card_layer.top.bind("<ButtonPress-1>", self._card_click)
        else:
            self.card_layer.resize(img.width, img.height)
        old_img = (self.card or {}).get("image")
        self.card, self._card_img = card, img
        if old_img and old_img != card.get("image"):
            self._drop_file(old_img)
        if not card.get("update") and card.get("say"):
            LAST_LESSON.update(t=time.time(), say=str(card["say"]), id=str(card.get("id", "")))
        if not (self.card_xy and card.get("update")):
            self.card_xy = self._board_spot(img.width, img.height)
        self.card_layer.show_image(img, *self.card_xy)
        self.card_until = time.time() + 180
        log.info("Showing an explain card (%d steps%s)", len(card.get("steps") or []),
                 ", picture" if card.get("image") else "")

    def _card_click(self, e) -> None:
        """The Save button saves the lesson; a click anywhere else closes the card."""
        r = (self.card or {}).get("_save_rect")
        if r and r[0] - 4 <= e.x <= r[2] + 4 and r[1] - 4 <= e.y <= r[3] + 4:
            self.save_lesson()
        else:
            self.card_hide()

    def save_lesson(self) -> None:
        card = self.card
        if not card or card.get("_save") in ("saving", "saved"):
            return
        card["_save"] = "saving"
        self._redraw_card()
        self.card_until = time.time() + 180
        data = {k2: card.get(k2) for k2 in ("title", "steps", "flow", "image")}
        data["say"] = LAST_LESSON.get("say") if LAST_LESSON.get("id") == str(card.get("id", "")) else card.get("say")

        def run() -> None:
            try:
                import json as _j
                import urllib.request as _u
                req = _u.Request("http://127.0.0.1:8000/v1/buddy/save-lesson", _j.dumps(data).encode(),
                                 {"Content-Type": "application/json"})
                ok = bool(_j.load(_u.urlopen(req, timeout=30)).get("ok"))
            except Exception:  # noqa: BLE001
                log.exception("Saving the lesson failed")
                ok = False
            self.root.after(0, lambda: self._saved(card, ok))

        threading.Thread(target=run, daemon=True).start()

    def _saved(self, card: dict, ok: bool) -> None:
        card["_save"] = "saved" if ok else "failed"
        log.info("Lesson %s: %s", "saved" if ok else "not saved", card.get("title"))
        if ok:
            self.play("pop")
        if self.card is card:
            self._redraw_card()

    def _redraw_card(self) -> None:
        if not self.card or not self.card_layer or not self.card_layer.shown:
            return
        try:
            img = self._render_card(self.card)
        except Exception:  # noqa: BLE001
            log.exception("Card drawing failed")
            return
        if img.size != self._card_img.size:
            self.card_layer.resize(img.width, img.height)
        self._card_img = img
        self.card_layer.show_image(img, *(self.card_xy or self._beside(img.width, img.height)))

    def set_step(self, i: int) -> None:
        if i == self.step_hi or not self.card or not self.card_layer or not self.card_layer.shown:
            return
        self.step_hi = i
        try:
            img = self._render_card(self.card)
        except Exception:  # noqa: BLE001
            log.exception("Card drawing failed")
            return
        if img.size != self._card_img.size:
            self.card_layer.resize(img.width, img.height)
        self._card_img = img
        self.card_layer.show_image(img, *(self.card_xy or self._beside(img.width, img.height)))

    def card_hide(self) -> None:
        if self.teach_home is not None:              # lesson over: walk back home, then a little victory spin
            self.walk_target, self.teach_home = self.teach_home, None
            self._trick_home = True
        self.card_xy, self.step_hi = None, -1
        if self.card_layer:
            self.card_layer.hide()
        if self.card and self.card.get("image"):
            self._drop_file(self.card["image"])
        self.card, self._card_img = None, None

    @staticmethod
    def _drop_file(path: str) -> None:
        try:
            p = Path(path)
            if p.parent.resolve() == CARDS.resolve():
                p.unlink(missing_ok=True)
        except OSError:
            pass

    # "show me where": point at a button with a glowing arrow (2026-12-15) ---------------------------------
    def _check_point(self, now: float) -> None:
        if getattr(self, "_finder", None) is not None:
            try:
                res = self._finder.results.get_nowait()
            except queue.Empty:
                res = None
            if res and "text" in res:
                self._learn_send(res)
            elif res:
                self._point_result(res)
        try:
            if not POINT_REQ.exists():
                return
            req = json.loads(POINT_REQ.read_text(encoding="utf-8"))
            POINT_REQ.unlink()
        except Exception:  # noqa: BLE001
            return
        if now - float(req.get("t", 0)) > 30:
            return
        h = getattr(self, "_app_hwnd", 0) or ctypes.windll.user32.GetForegroundWindow()
        self._point_app = window_info(h)[0][:60] or "the app in front"
        if getattr(self, "_finder", None) is None:
            self._finder = ScreenFinder()
        self._finder.jobs.put((str(req.get("id", "")), int(h), str(req.get("target", ""))))

    # learn about you from the screen (2026-12-15, "every second") -----------------------------------------
    PRIVATE_RE = _re.compile(r"whatsapp|instagram|telegram|messenger|signal|discord|snapchat|inprivate|incognito|"
                             r"\bbank|banking|\bupi\b|paytm|phonepe|google pay|gpay|password|\blog ?in\b|sign ?in|"
                             r"\botp\b|inbox|gmail|outlook|\bmail\b|aadhaar|wallet|private|checkout|payment", _re.I)
    PRIVATE_EXE = {"whatsapp.exe", "telegram.exe", "signal.exe", "discord.exe", "keepass.exe", "1password.exe",
                   "bitwarden.exe", "claude.exe", "explorer.exe", "searchhost.exe", "lockapp.exe", "taskmgr.exe",
                   "applicationframehost.exe", "shellexperiencehost.exe", "startmenuexperiencehost.exe"}

    def _learn_tick(self, now: float) -> None:
        """Every second: which window is in front? When you've stayed on a new page/document for 15 s, its text
        is read (no picture) and sent to Jarvis, who picks out facts about you for the memory map."""
        if now - getattr(self, "_learn_t", 0) < 1.0:
            return
        self._learn_t = now
        if not self.s.get("learn_screen", False) or self._exam:
            return
        h = ctypes.windll.user32.GetForegroundWindow()
        if not h:
            return
        title, exe = window_info(h)
        if not title or (title.startswith("Jarvis") and exe.startswith("python")) or exe.startswith("python"):
            return
        key = (exe, title)
        if key != getattr(self, "_learn_key", None):
            self._learn_key, self._learn_since = key, now
            return
        shell = exe in ("explorer.exe", "searchhost.exe", "shellexperiencehost.exe", "startmenuexperiencehost.exe")
        if now - self._learn_since >= 3 and not shell and not title.startswith("Jarvis") \
                and (key != getattr(self, "_now_key", None) or now - getattr(self, "_now_t", 0) > 300):
            self._now_key, self._now_t = key, now             # (2026-12-24: so "what does this mean?" works)
            self._send_now(exe, title)
        done = getattr(self, "_learn_done", None)
        if done is None:
            done = self._learn_done = {}
        if now - self._learn_since < 15 or now - done.get(key, 0) < 6 * 3600 \
                or now - getattr(self, "_learn_last", 0) < 20:
            return
        done[key] = now                                   # (once per page every 6 hours)
        if len(done) > 400:
            for k_ in sorted(done, key=done.get)[:200]:
                done.pop(k_, None)
        if exe in self.PRIVATE_EXE or self.PRIVATE_RE.search(title):
            return
        self._learn_last = now
        if getattr(self, "_finder", None) is None:
            self._finder = ScreenFinder()
        self._learn_meta = {"app": exe.replace(".exe", ""), "title": title}
        self._finder.jobs.put(("read:" + str(int(now)), int(h), None))

    def _send_now(self, exe: str, title: str) -> None:
        """Tell Jarvis which window is in front; for a private one, only that there is nothing to know."""
        private = exe in self.PRIVATE_EXE or bool(self.PRIVATE_RE.search(title))
        meta = {"private": True} if private else {"app": exe.replace(".exe", ""), "title": title}

        def run() -> None:
            try:
                import urllib.request as _u
                _u.urlopen(_u.Request("http://127.0.0.1:8000/v1/memory/screen-now", json.dumps(meta).encode(),
                                      {"Content-Type": "application/json"}), timeout=10).read()
            except Exception:  # noqa: BLE001
                pass

        threading.Thread(target=run, daemon=True, name="buddy-now").start()

    def _learn_send(self, res: dict) -> None:
        text = str(res.get("text") or "")
        meta = dict(getattr(self, "_learn_meta", {}) or {})
        if len(text) < 40 or not meta:
            return
        text = _re.sub(r"[\ue000-\uf8ff\ufffd]+", " ", text)       # (icon glyphs)
        meta["text"] = " ".join(text.split())[:2500]

        def run() -> None:
            try:
                import urllib.request as _u
                req = _u.Request("http://127.0.0.1:8000/v1/memory/screen-learn", json.dumps(meta).encode(),
                                 {"Content-Type": "application/json"})
                _u.urlopen(req, timeout=15).read()
                log.info("Learn: read %s (%d chars)", meta["app"], len(meta["text"]))
            except Exception as exc:  # noqa: BLE001
                log.info("Learn: couldn't send (%s)", exc)

        threading.Thread(target=run, daemon=True, name="buddy-learn").start()

    def _point_result(self, res: dict) -> None:
        rect = res.pop("rect", None)
        res["app"] = getattr(self, "_point_app", "")
        try:
            POINT_RES.write_text(json.dumps(res), encoding="utf-8")
        except OSError:
            pass
        if rect and res.get("found"):
            self.point_at(tuple(int(v) for v in rect))

    def point_at(self, rect: tuple) -> None:
        l, tp, r, b = rect
        S, gap = self.size_px, round(6 * self.k)
        L = round(78 * self.k)
        side = -1 if l - L - S - gap > 0 else 1          # arrow (and the buddy) on the left if there's room
        self.pointer = {"rect": rect, "side": side, "until": time.time() + 12}
        if self.pointer_layer is None:
            img, x, y = render_pointer(rect, side, self.k, 0)
            self.pointer_layer = _Layer(self.root, self.alpha_cls, img.width, img.height)
            hw = self.pointer_layer.hwnd                  # clicks go straight through to the app underneath
            u32 = ctypes.windll.user32
            u32.SetWindowLongW(hw, -20, u32.GetWindowLongW(hw, -20) | 0x20)
        cy = (tp + b) // 2
        tx = (l - round(10 * self.k) - L - S - gap) if side < 0 else (r + round(10 * self.k) + L + gap)
        if self.s["size"] != "cursor" and self.s["on"]:
            if self.teach_home is None:
                self.teach_home = self.explore_home or (self.pos[0], self.pos[1])
                self.explore_home = None
            self.walk_target = self._clamp(int(tx), int(cy - S * 0.55), S, S)
            self.point_side = -side
            self.play("whoosh")
        log.info("Buddy: pointing at %s", rect)
        self._pointer_frame()

    def _pointer_frame(self) -> None:
        p = self.pointer
        if not p or time.time() > p["until"] or self._exam:
            self.pointer_hide()
            return
        img, x, y = render_pointer(p["rect"], p["side"], self.k, time.time() - self.t0)
        if (img.width, img.height) != (self.pointer_layer.w, self.pointer_layer.h):
            self.pointer_layer.resize(img.width, img.height)
        self.pointer_layer.show_image(img, x, y)
        self.root.after(50, self._pointer_frame)

    def pointer_hide(self) -> None:
        if not self.pointer:
            return
        self.pointer = None
        if self.pointer_layer:
            self.pointer_layer.hide()
        if self.teach_home is not None and not self.card:
            self.walk_target, self.teach_home = self.teach_home, None

    def _check_cards(self) -> None:
        try:
            files = sorted(CARDS.glob("*.json"), key=lambda f: f.stat().st_mtime)
        except OSError:
            return
        for f in files:
            try:
                age = time.time() - f.stat().st_mtime
                card = json.loads(f.read_text(encoding="utf-8")) if age < 120 else None
            except Exception:  # noqa: BLE001
                card = None
            try:
                f.unlink()                        # read once, then gone (nothing about the screen is kept)
            except OSError:
                pass
            if not card:
                continue
            if card.get("update") and (not self.card or self.card.get("id") != card.get("id")):
                self._drop_file(card.get("image") or "")   # its card was closed already
                continue
            self.card_show(card)

    # animation -----------------------------------------------------------------------------
    def on_ui(self, kind: str, value) -> None:
        """Messages the voice worker sends to the bar (forwarded by Popup._tick)."""
        if kind == "progress":                        # how far into his answer he is: light up that step
            if self.card and self.mode == "speaking":
                n = len(self.card.get("steps") or [])
                if n:
                    self.set_step(min(n - 1, int(float(value or 0) * n)))
        elif kind == "mode":
            self.mode = value or "idle"
            if self.mode != "speaking" and self.step_hi >= 0:
                self.set_step(-1)
        elif kind == "voice":
            self.level = float(value or 0)
        elif kind == "bubble":
            self.bubble_show(str(value or ""))
        elif kind == "hide":
            self.mode, self.level = "idle", 0.0

    def bar_anchor(self) -> tuple[int, int] | None:
        """Bottom-centre point for the compact voice bar: just above the buddy (below it when the
        buddy is near the top of the screen)."""
        c = self.center()
        if not c:
            return None
        top, bottom = int(self.pos[1]), int(self.pos[1] + self.size_px)
        if top > self.sh * 0.35:
            return c[0], top - round(6 * self.k)
        return c[0], bottom + round(140 * self.k)

    def center(self) -> tuple[int, int] | None:
        """Middle of the buddy on screen, or None when it isn't shown (hidden or a full-screen app)."""
        if not self.s["on"] or self._fullscreen or self.layer is None:
            return None
        return int(self.pos[0] + self.size_px / 2), int(self.pos[1] + self.size_px / 2)

    def _is_fullscreen(self) -> bool:
        """A full-screen app (game, video, slideshow) is in front: the buddy steps aside."""
        u = ctypes.windll.user32
        h = u.GetForegroundWindow()
        if not h:
            return False
        cls = ctypes.create_unicode_buffer(64)
        u.GetClassNameW(h, cls, 64)
        if cls.value in ("Progman", "WorkerW", "Shell_TrayWnd", "TkTopLevel", "TkChild"):
            return False
        r = wintypes.RECT()
        if not u.GetWindowRect(h, ctypes.byref(r)):
            return False
        mon = u.MonitorFromWindow(h, 2)

        class MI(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                        ("dwFlags", wintypes.DWORD)]

        mi = MI()
        mi.cbSize = ctypes.sizeof(MI)
        if not u.GetMonitorInfoW(mon, ctypes.byref(mi)):
            return False
        m = mi.rcMonitor
        covers = r.left <= m.left and r.top <= m.top and r.right >= m.right and r.bottom >= m.bottom
        if not covers:
            return False
        # This PC's taskbar auto-hides, so a normal maximized window also covers the whole screen:
        # only a window with no title bar that isn't maximized (F11 browsers, video players, games)
        # counts, or Windows' own "full-screen app / presentation" state.
        style = u.GetWindowLongW(h, -16)
        if (style & 0x00C00000) != 0x00C00000 and not u.IsZoomed(h):
            return True
        state = ctypes.c_int(0)
        try:
            ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(state))
        except Exception:  # noqa: BLE001
            return False
        return state.value in (2, 3, 4)               # full-screen app (busy), D3D full screen, presentation

    def _cursor(self) -> tuple[int, int]:
        pt = wintypes.POINT()
        ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))
        return pt.x, pt.y

    def _step(self) -> None:
        delay = 80                                    # ~12 frames a second when idle (light on the CPU)
        try:
            now = time.time()
            if now - self._last_check > 1.0:
                self._last_check = now
                new = load_settings()
                if new != self.s:
                    self.s = new
                    self._apply_settings()
            if now - self._last_fs > 1.0:
                self._last_fs = now
                self._fullscreen = self._is_fullscreen()
                exam = self._is_exam_window()
                if exam != self._exam:
                    self._exam = exam
                    log.info("Buddy: %s", "an exam window is in front - stepping aside" if exam else "back")
                    if exam:
                        self.chip_hide()
                        self.bubble_hide()
                self._fullscreen = self._fullscreen or self._exam
            if now - self._last_cards > 0.5:
                self._last_cards = now
                self._check_cards()
                self._check_point(now)
                self._check_game_req()
            aside = aside_active()
            if aside:                                         # a screenshot is being taken
                if self.hidden_for != "aside":
                    self._aside_back = [lay for lay in (self.bubble, self.card_layer) if lay and lay.shown]
                for lay in (self.layer, self.bubble, self.card_layer):
                    if lay and lay.shown:
                        lay.hide()
                self.hidden_for = "aside"
                self.root.after(40, self._step)
                return
            if self.hidden_for == "aside":                    # bring the bubble / card back
                self.hidden_for = ""
                if self.bubble in self._aside_back and self._bubble_img is not None:
                    self.bubble.show_image(self._bubble_img, *self._beside(*self._bubble_img.size, prefer_above=True))
                if self.card_layer in self._aside_back and self._card_img is not None:
                    self.card_layer.show_image(self._card_img, *(self.card_xy or self._beside(*self._card_img.size)))
                self._aside_back = []
            if self.bubble and self.bubble.shown and now > self.bubble_until:
                self.bubble_hide()
            if self.card_layer and self.card_layer.shown and now > self.card_until:
                self.card_hide()
            # While he speaks, his big speaking orb appears right where the buddy is and the buddy
            # steps out, so there is only one Jarvis on screen (2026-12-11, "there are 2 jarvis").
            # 2026-12-13 ("when entering full screen hide the helper"): the bubble and lesson board/card
            # step aside too while a full-screen app is in front, and come back after.
            if self._fullscreen:
                if not getattr(self, "_fs_back", None):
                    self._fs_back = [lay for lay in (self.bubble, self.card_layer) if lay and lay.shown]
                for lay in self._fs_back:
                    if lay.shown:
                        lay.hide()
            elif getattr(self, "_fs_back", None):
                if self.bubble in self._fs_back and self._bubble_img is not None and now < self.bubble_until:
                    self.bubble.show_image(self._bubble_img, *self._beside(*self._bubble_img.size, prefer_above=True))
                if self.card_layer in self._fs_back and self._card_img is not None and now < self.card_until:
                    self.card_layer.show_image(self._card_img, *(self.card_xy or self._beside(*self._card_img.size)))
                self._fs_back = []
            show = (self.s["on"] and not self._fullscreen and self.layer is not None
                    and not self.popup.orb_on)
            if not show:
                if self.layer and self.layer.shown:
                    self.layer.hide()
                self.root.after(200, self._step)
                return
            # where the mouse is: the eyes look at it; in cursor mode the buddy follows it
            mx, my = self._cursor()
            S = self.size_px
            if self.s["size"] == "cursor":
                bx, by = self.pos
                inside = bx - 4 <= mx <= bx + S + 4 and by - 4 <= my <= by + S + 4
                if inside:
                    self.frozen = True
                elif self.frozen and math.hypot(mx - (bx + S / 2), my - (by + S / 2)) > S * 3:
                    self.frozen = False
                if not self.frozen and not self.drag:
                    tx, ty = mx + round(22 * self.k), my + round(22 * self.k)
                    tx, ty = self._clamp(tx, ty, S, S)
                    self.pos[0] += (tx - self.pos[0]) * 0.3
                    self.pos[1] += (ty - self.pos[1]) * 0.3
                    if abs(tx - self.pos[0]) + abs(ty - self.pos[1]) > 1:
                        self._place_others()
                        delay = 33                    # smooth while it is moving
                if self.drag:
                    delay = 33
            walking = False
            self._wander(now)
            if self.walk_target and not self.drag:   # gliding over to the lesson board, or back home
                tx, ty = self.walk_target
                dx, dy = tx - self.pos[0], ty - self.pos[1]
                dist = math.hypot(dx, dy)
                if dist < 1.5:
                    self.pos = [float(tx), float(ty)]
                    self.walk_target, self.walk_slow = None, False
                    if self.pointer:
                        self.point_side = -self.pointer["side"]
                    if self._trick_home:
                        self._trick_home = False
                        self.celebrate()
                        self.do_trick("spin")
                        self.play("cheer", gap=0)
                elif self.walk_slow and dist > 45 * self.k:    # 2026-12-17: a stroll meanders, never the same way
                    mx_, my_ = self._meander(dx, dy, dist, now)
                    if mx_ or my_:
                        nx, ny = self._clamp(int(self.pos[0] + mx_), int(self.pos[1] + my_), S, S)
                        if abs(nx - (self.pos[0] + mx_)) > 1 or abs(ny - (self.pos[1] + my_)) > 1:
                            self._heading = math.atan2(dy, dx)    # bumped into the screen edge: turn back
                        self.pos[0] += mx_ if abs(nx - (self.pos[0] + mx_)) <= 1 else 0
                        self.pos[1] += my_ if abs(ny - (self.pos[1] + my_)) <= 1 else 0
                        walking = True
                        if abs(mx_) > 0.5:
                            self.point_side = 1 if mx_ > 0 else -1
                    delay = 33
                else:
                    top = (5 if self.walk_slow else 22) * self.k      # a stroll is slower than a dash
                    step = max(2 * self.k, min(dist * 0.14, top))
                    self.pos[0] += dx / dist * step
                    self.pos[1] += dy / dist * step
                    walking = True
                    if abs(dx) > 2:
                        self.point_side = 1 if dx > 0 else -1
                    delay = 33
            if isinstance(self.char, Robot):
                self.char.walking = walking
                self.char.point_side = self.point_side
                lp = getattr(self, "_lean_prev", None)
                if lp and now > lp[1]:
                    vx = (self.pos[0] - lp[0]) / (now - lp[1])            # px per second, sideways
                    target = max(-1.0, min(1.0, vx / (2.5 * S)))
                else:
                    target = 0.0
                self.char.lean += (target - self.char.lean) * 0.3
                if abs(self.char.lean) < 0.01:
                    self.char.lean = 0.0
                self._lean_prev = (self.pos[0], now)
                if abs(self.char.lean) > 0.04:
                    delay = min(delay, 33)                     # smooth while he leans / straightens up
            cx, cy = self.pos[0] + S / 2, self.pos[1] + S / 2
            self._watch_windows(now)
            gx, gy = mx, my
            if self.glance and now < self.glance[2] and not self.drag:
                gx, gy = self.glance[0], self.glance[1]
            look = (max(-1.0, min(1.0, (gx - cx) / 400)), max(-1.0, min(1.0, (gy - cy) / 300)))
            mode = self.mode if (self.popup.visible or self.popup.orb_on) else "idle"
            if now - self._last_nudge > 20:
                self._last_nudge = now
                try:
                    self._check_nudges(now)
                except Exception:  # noqa: BLE001
                    log.exception("Buddy pop-up check failed")
            if now - self._last_season > 60 or (isinstance(self.char, Robot) and self.char.hat != self.look_hat):
                self._last_season = now
                try:
                    self._season(now)
                except Exception:  # noqa: BLE001
                    log.exception("Buddy look check failed")
            self._show_waiting_nudge(now)
            for tick in (self._timer_tick, self._weather_tick, self._apps_tick, self._learn_tick,
                         self._mood_tick, self._friend_tick):
                try:
                    tick(now)
                except Exception:  # noqa: BLE001
                    log.exception("Buddy %s failed", tick.__name__)
            try:
                self._take_word()
                self._take_highlight(now)
                if self.chip and self.chip.shown and now > self.chip_until and not self._over_chip(mx, my):
                    self.chip_hide()
            except Exception:  # noqa: BLE001
                log.exception("Highlight check failed")
            mood = self._mood(now, mode, mx, my)          # (also keeps the away/break timers going)
            if isinstance(self.char, Robot) and not walking:
                mode = mood
                if mode == "sleep":
                    delay = max(delay, 110)
                elif mode in ("wave", "yawn", "happy"):
                    delay = min(delay, 45)
            act = activity() if mode != "speaking" else ""
            if act in ("look", "cards"):
                mode = act if isinstance(self.char, Robot) else "thinking"
                delay = min(delay, 40)
            if mode == "speaking" and self.card_xy and isinstance(self.char, Robot) and not walking:
                mode = "teach"                         # at the board: point at it while he talks
            if self.pointer and isinstance(self.char, Robot) and not walking and mode in ("idle", "speaking",
                                                                                           "happy", "sleep"):
                mode = "teach"                         # pointing at the button with his arm too
            if walking:
                delay = 33
            if mode in ("speaking", "thinking", "listening", "teach") or (self.drag and self.drag[4]):
                delay = min(delay, 40)
            t = now - self.t0
            if isinstance(self.char, OrbChar):
                bgra = self.char.bgra(t, self.level, mode, look)
            else:
                bgra = to_bgra(self.char.frame(t, self.level, mode, look))
            self._last_bgra = bgra
            tx_, ty_ = self._trick_frame(now) if self.trick else (0.0, 0.0)
            if self.trick:
                delay = 30
            x_, y_ = self._clamp(int(self.pos[0] + tx_), int(self.pos[1] + ty_), S, S)
            self.layer.show(bgra, x_, y_)
        except Exception:  # noqa: BLE001 - a drawing glitch must never break the voice bar
            log.exception("Buddy frame failed")
            delay = 500
        self.root.after(delay, self._step)


def attach(popup, actions: queue.Queue, orb_cls, alpha_cls) -> Buddy | None:
    """Create the buddy on the voice bar's Tk root. Never raises: without it the bar works as before."""
    try:
        return Buddy(popup, actions, orb_cls, alpha_cls)
    except Exception:  # noqa: BLE001
        log.exception("The floating buddy couldn't start (the voice bar carries on without it)")
        return None


__all__ = ["attach", "load_settings", "save_settings", "quiet_mode", "voice_choice", "CHARACTERS", "SIZES",
           "render_card", "render_bubble", "make_character", "to_bgra"]
