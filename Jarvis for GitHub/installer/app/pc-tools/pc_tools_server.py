"""Jarvis "open things on this PC" tools, as a minimal MCP server over stdio.

Tools: open_app, list_apps, open_folder, open_file, open_website, open_settings,
and (added 2026-11-07) volume, media_control, brightness, take_screenshot,
lock_pc, battery_status, set_reminder, set_timer, list_reminders, cancel_reminder,
and (2026-11-25) system_diagnostics, a read-only PC check-up.

Reminders live in OpenJarvis\\data\\reminders.json and are checked every second
by a background thread here. When one is due: a Windows notification, plus the
"Jarvis" voice bar says it (via a file dropped in voice-popup\\inbox).

Safety by design: apps are opened only from the Windows Start menu list
(Get-StartApps), never by executable path; files are opened with their default
app but programs, scripts, installers and shortcuts are refused; websites must
be http(s). Nothing here runs arbitrary commands.

Standard library only, so Jarvis updates cannot break it. Launched by Jarvis
(see [tools.mcp] in ~/.openjarvis/config.toml); speaks JSON-RPC 2.0, one message
per line, on stdin/stdout.
"""

from __future__ import annotations

import base64
import ctypes
import difflib
import json
import os
import re
import struct
import subprocess
import sys
import threading
import time
import uuid
import zlib
from ctypes import wintypes
from datetime import datetime, timedelta
from pathlib import Path
from xml.sax.saxutils import escape as xml_escape

PROTOCOL = "2025-06-18"
NO_WINDOW = 0x08000000  # CREATE_NO_WINDOW
# The Jarvis folder (this file is in its pc-tools\ subfolder), so the same file works
# wherever Jarvis is installed (also from the setup kit for other PCs).
ROOT = Path(__file__).resolve().parent.parent
SETTINGS_FILE = ROOT / "JARVIS-SETTINGS.txt"


def _setting(name: str, default: str = "") -> str:
    """A value from JARVIS-SETTINGS.txt (lines like CITY=Chennai; # starts a comment)."""
    try:
        for line in SETTINGS_FILE.read_text(encoding="utf-8-sig").splitlines():
            key, sep, value = line.partition("=")
            if sep and not key.strip().startswith("#") and key.strip().upper() == name:
                return value.strip()
    except OSError:
        pass
    return default


REMINDERS_FILE = ROOT / "data" / "reminders.json"
VOICE_INBOX = ROOT / "voice-popup" / "inbox"
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)   # full-resolution screenshots
except Exception:  # noqa: BLE001
    pass

BLOCKED_EXT = {
    ".exe", ".com", ".bat", ".cmd", ".ps1", ".psm1", ".psd1", ".vbs", ".vbe", ".js",
    ".jse", ".wsf", ".wsh", ".ws", ".msi", ".msp", ".mst", ".scr", ".pif", ".cpl",
    ".hta", ".jar", ".lnk", ".url", ".reg", ".dll", ".sys", ".drv", ".ocx", ".appx",
    ".appxbundle", ".msix", ".msixbundle", ".appinstaller", ".application", ".gadget",
    ".inf", ".scf", ".msc", ".iso", ".img", ".vhd", ".vhdx", ".library-ms",
    ".settingcontent-ms", ".py", ".pyw", ".sh",
}

SETTINGS_PAGES = {
    "settings": "ms-settings:", "home": "ms-settings:", "wifi": "ms-settings:network-wifi",
    "wi-fi": "ms-settings:network-wifi", "network": "ms-settings:network-status",
    "internet": "ms-settings:network-status", "bluetooth": "ms-settings:bluetooth",
    "display": "ms-settings:display", "brightness": "ms-settings:display",
    "sound": "ms-settings:sound", "volume": "ms-settings:sound",
    "notifications": "ms-settings:notifications", "battery": "ms-settings:batterysaver",
    "power": "ms-settings:powersleep", "storage": "ms-settings:storagesense",
    "apps": "ms-settings:appsfeatures", "default apps": "ms-settings:defaultapps",
    "startup apps": "ms-settings:startupapps", "updates": "ms-settings:windowsupdate",
    "windows update": "ms-settings:windowsupdate", "privacy": "ms-settings:privacy",
    "microphone": "ms-settings:privacy-microphone", "camera": "ms-settings:privacy-webcam",
    "personalization": "ms-settings:personalization",
    "background": "ms-settings:personalization-background",
    "themes": "ms-settings:themes", "dark mode": "ms-settings:colors",
    "colors": "ms-settings:colors", "mouse": "ms-settings:mousetouchpad",
    "touchpad": "ms-settings:devices-touchpad", "printers": "ms-settings:printers",
    "keyboard": "ms-settings:keyboard", "language": "ms-settings:regionlanguage",
    "time": "ms-settings:dateandtime", "date": "ms-settings:dateandtime",
    "accounts": "ms-settings:yourinfo", "vpn": "ms-settings:network-vpn",
    "about": "ms-settings:about", "night light": "ms-settings:nightlight",
}

# Folder name -> Windows Known Folder ID (resolved with SHGetKnownFolderPath,
# so OneDrive-redirected folders resolve correctly).
KNOWN_FOLDERS = {
    "desktop": "B4BFCC3A-DB2C-424C-B029-7FE99A87C641",
    "documents": "FDD39AD0-238F-46AF-ADB4-6C85480369C7",
    "downloads": "374DE290-123F-4565-9164-39C4925E467B",
    "pictures": "33E28130-4E1E-4676-835A-98395C3BC3BB",
    "music": "4BD8D571-6D19-48D3-BE97-422220080E43",
    "videos": "18989B1D-99B5-455B-841C-AB7C74E4DDFC",
}
SHELL_FOLDERS = {
    "this pc": "shell:MyComputerFolder", "my computer": "shell:MyComputerFolder",
    "recycle bin": "shell:RecycleBinFolder", "recent": "shell:Recent",
    "screenshots": "shell:Screenshots", "onedrive": "shell:OneDrive",
}
ALIASES = {"docs": "documents", "download": "downloads", "photos folder": "pictures",
           "videos folder": "videos", "computer": "this pc", "trash": "recycle bin",
           "bin": "recycle bin"}


def known_folder(fid: str) -> str | None:
    class GUID(ctypes.Structure):
        _fields_ = [("a", ctypes.c_ulong), ("b", ctypes.c_ushort), ("c", ctypes.c_ushort),
                    ("d", ctypes.c_ubyte * 8)]

    u = uuid.UUID(fid)
    g = GUID(u.fields[0], u.fields[1], u.fields[2],
             (ctypes.c_ubyte * 8)(*u.bytes[8:]))
    p = ctypes.c_wchar_p()
    if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(g), 0, None, ctypes.byref(p)) != 0:
        return None
    try:
        return p.value
    finally:
        ctypes.windll.ole32.CoTaskMemFree(p)


_apps: list[tuple[str, str]] = []
_apps_at = 0.0


def start_apps() -> list[tuple[str, str]]:
    """[(name, AppID)] from Get-StartApps, cached for 10 minutes."""
    global _apps, _apps_at
    if _apps and time.time() - _apps_at < 600:
        return _apps
    out = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
         "[Console]::OutputEncoding=[Text.Encoding]::UTF8; "
         "Get-StartApps | Select-Object Name,AppID | ConvertTo-Json -Compress"],
        capture_output=True, text=True, encoding="utf-8", timeout=60, creationflags=NO_WINDOW,
    ).stdout
    data = json.loads(out or "[]")
    if isinstance(data, dict):
        data = [data]
    _apps = [(d["Name"], d["AppID"]) for d in data if d.get("Name") and d.get("AppID")]
    _apps_at = time.time()
    return _apps


def norm(s: str) -> str:
    return re.sub(r"[^a-z0-9 ]+", "", s.lower()).strip()


def rank_apps(query: str) -> list[tuple[float, str, str]]:
    q = norm(query)
    q = re.sub(r"^(the|my)\s+", "", q)
    q = re.sub(r"\s+app$", "", q)
    scored = []
    for name, appid in start_apps():
        n = norm(name)
        if not n or "uninstall" in n:
            continue
        if n == q:
            s = 1.0
        elif n.startswith(q + " ") or n.startswith(q):
            s = 0.92 - min(len(n) - len(q), 30) / 300
        elif re.search(rf"\b{re.escape(q)}\b", n):
            s = 0.85 - min(len(n) - len(q), 30) / 300
        else:
            s = difflib.SequenceMatcher(None, q, n).ratio() * 0.8
        scored.append((s, name, appid))
    scored.sort(reverse=True)
    return scored


def launch(target: str) -> None:
    subprocess.Popen(["explorer.exe", target], creationflags=NO_WINDOW)


# ---- tools -------------------------------------------------------------------

def tool_open_app(name: str) -> str:
    ranked = rank_apps(name)
    if not ranked or ranked[0][0] < 0.6:
        tips = ", ".join(n for _, n, _ in ranked[:5])
        return f"No installed app matches '{name}'. Closest: {tips or 'none'}."
    _, app, appid = ranked[0]
    launch(f"shell:AppsFolder\\{appid}")
    return f"Opened {app}."


def tool_list_apps(query: str = "") -> str:
    if query:
        names = [n for s, n, _ in rank_apps(query)[:10] if s >= 0.4]
    else:
        names = sorted({n for n, _ in start_apps()}, key=str.lower)
    return ", ".join(names) if names else "No matching apps."


def tool_open_folder(folder: str) -> str:
    key = ALIASES.get(norm(folder), norm(folder))
    key = re.sub(r"\s+folder$", "", key)
    if key in KNOWN_FOLDERS:
        path = known_folder(KNOWN_FOLDERS[key])
        if path:
            launch(path)
            return f"Opened your {key.title()} folder ({path})."
    if key in SHELL_FOLDERS:
        launch(SHELL_FOLDERS[key])
        return f"Opened {key.title()}."
    p = Path(os.path.expandvars(os.path.expanduser(folder.strip().strip('"'))))
    if str(p).startswith("\\\\"):
        return "Network folders are not allowed."
    if p.is_dir():
        launch(str(p.resolve()))
        return f"Opened folder {p.resolve()}."
    return (f"Couldn't find the folder '{folder}'. Known names: "
            + ", ".join(list(KNOWN_FOLDERS) + list(SHELL_FOLDERS)) + ", or a full folder path.")


def tool_open_file(path: str) -> str:
    p = Path(os.path.expandvars(os.path.expanduser(path.strip().strip('"'))))
    if str(p).startswith("\\\\"):
        return "Files on network shares are not allowed."
    if not p.is_file():
        return f"File not found: {p}"
    if p.suffix.lower() in BLOCKED_EXT:
        return (f"For safety I don't open {p.suffix} files (programs, scripts, installers "
                "and shortcuts). Ask me to open the app by name instead.")
    os.startfile(str(p.resolve()))
    return f"Opened {p.name} with its default app."


def tool_open_website(url: str) -> str:
    u = url.strip()
    if not re.match(r"^https?://", u, re.I):
        if re.match(r"^[\w.-]+\.[a-z]{2,}(/.*)?$", u, re.I):
            u = "https://" + u
        else:
            return "Please give a website address like https://example.com."
    os.startfile(u)
    return f"Opened {u} in your browser."


def tool_open_settings(page: str = "settings") -> str:
    key = norm(page)
    uri = SETTINGS_PAGES.get(key)
    if not uri:
        best = difflib.get_close_matches(key, SETTINGS_PAGES, n=1, cutoff=0.6)
        uri = SETTINGS_PAGES[best[0]] if best else None
    if not uri and re.fullmatch(r"ms-settings:[a-z0-9-]*", page.strip().lower()):
        uri = page.strip().lower()
    if not uri:
        return "Unknown settings page. Try: " + ", ".join(sorted(SETTINGS_PAGES))
    os.startfile(uri)
    return f"Opened Windows Settings ({page})."


# ---- sound, media, screen, power (added 2026-11-07) ------------------------------

class GUID(ctypes.Structure):
    _fields_ = [("a", ctypes.c_ulong), ("b", ctypes.c_ushort), ("c", ctypes.c_ushort),
                ("d", ctypes.c_ubyte * 8)]

    @classmethod
    def of(cls, s: str) -> "GUID":
        u = uuid.UUID(s)
        return cls(u.fields[0], u.fields[1], u.fields[2], (ctypes.c_ubyte * 8)(*u.bytes[8:]))


def _vcall(ptr, index, argtypes, *args):
    """Call method `index` of a COM interface pointer (raw vtable call)."""
    vtbl = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    fn = ctypes.WINFUNCTYPE(ctypes.HRESULT, ctypes.c_void_p, *argtypes)(vtbl[index])
    return fn(ptr, *args)


def _endpoint_volume():
    """IAudioEndpointVolume of the default speakers (Windows Core Audio)."""
    ctypes.windll.ole32.CoInitialize(None)
    enum = ctypes.c_void_p()
    hr = ctypes.windll.ole32.CoCreateInstance(
        ctypes.byref(GUID.of("BCDE0395-E52F-467C-8E3D-C4579291692E")), None, 23,
        ctypes.byref(GUID.of("A95664D2-9614-4F35-A746-DE8DB63617E6")), ctypes.byref(enum))
    if hr != 0:
        raise OSError(f"audio unavailable ({hr & 0xFFFFFFFF:#x})")
    dev, vol = ctypes.c_void_p(), ctypes.c_void_p()
    try:
        _vcall(enum, 4, (ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)),
               0, 1, ctypes.byref(dev))                                   # GetDefaultAudioEndpoint
        _vcall(dev, 3, (ctypes.POINTER(GUID), ctypes.c_uint, ctypes.c_void_p,
                        ctypes.POINTER(ctypes.c_void_p)),
               ctypes.byref(GUID.of("5CDF2C82-841E-4546-9722-0CF74078229A")), 23, None,
               ctypes.byref(vol))                                         # Activate
    finally:
        for p in (dev, enum):
            if p:
                _vcall(p, 2, ())                                          # Release
    return vol


def _get_volume(vol) -> tuple[int, bool]:
    level, muted = ctypes.c_float(), wintypes.BOOL()
    _vcall(vol, 9, (ctypes.POINTER(ctypes.c_float),), ctypes.byref(level))   # GetMasterVolumeLevelScalar
    _vcall(vol, 15, (ctypes.POINTER(wintypes.BOOL),), ctypes.byref(muted))   # GetMute
    return round(level.value * 100), bool(muted.value)


def _press(vk: int, times: int = 1) -> None:
    for _ in range(times):
        ctypes.windll.user32.keybd_event(vk, 0, 1, 0)        # KEYEVENTF_EXTENDEDKEY
        ctypes.windll.user32.keybd_event(vk, 0, 1 | 2, 0)    # ... | KEYEVENTF_KEYUP


def tool_volume(action: str = "get", level: int | None = None, step: int = 10) -> str:
    action = (action or "get").lower().strip()
    try:
        vol = _endpoint_volume()
    except Exception:  # noqa: BLE001 - fall back to the keyboard's volume keys
        vol = None
    if vol is None:
        keys = {"up": (0xAF, max(1, step // 2)), "down": (0xAE, max(1, step // 2)),
                "mute": (0xAD, 1), "unmute": (0xAD, 1)}
        if action == "set" and level is not None:
            _press(0xAE, 50)
            _press(0xAF, max(0, min(100, int(level))) // 2)
            return f"Volume set to about {level}%."
        if action in keys:
            _press(*keys[action])
            return f"Volume {action}."
        return "Couldn't read the volume on this PC."
    try:
        now, muted = _get_volume(vol)
        if action in ("set", "up", "down"):
            new = int(level) if action == "set" and level is not None else now + (
                step if action == "up" else -step)
            new = max(0, min(100, new))
            _vcall(vol, 7, (ctypes.c_float, ctypes.c_void_p), ctypes.c_float(new / 100), None)
            if muted and new > 0:
                _vcall(vol, 14, (wintypes.BOOL, ctypes.c_void_p), False, None)
            return f"Volume is now {new}% (was {now}%{', muted' if muted else ''})."
        if action in ("mute", "unmute"):
            _vcall(vol, 14, (wintypes.BOOL, ctypes.c_void_p), action == "mute", None)
            return "Sound muted." if action == "mute" else f"Sound unmuted (volume {now}%)."
        return f"Volume is {now}%{' and muted' if muted else ''}."
    finally:
        _vcall(vol, 2, ())


def tool_media_control(action: str) -> str:
    keys = {"play": 0xB3, "pause": 0xB3, "play_pause": 0xB3, "next": 0xB0, "previous": 0xB1,
            "stop": 0xB2}
    a = (action or "").lower().strip().replace(" ", "_").replace("-", "_")
    a = {"resume": "play", "skip": "next", "prev": "previous", "back": "previous"}.get(a, a)
    if a not in keys:
        return "Unknown action. Use play, pause, next, previous or stop."
    _press(keys[a])
    return {"next": "Skipped to the next track.", "previous": "Went back to the previous track.",
            "stop": "Stopped playback."}.get(a, "Pressed play/pause.")


# ---- music and maps (2026-11-12, ideas from a Jarvis video the user shared) ----------------

def _youtube_first(query: str) -> tuple[str, str] | None:
    """(video id, title) of YouTube's first search result, or None."""
    import urllib.parse
    import urllib.request

    req = urllib.request.Request(
        "https://www.youtube.com/results?search_query=" + urllib.parse.quote_plus(query),
        headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like "
                               "Gecko) Chrome/130 Safari/537.36", "Accept-Language": "en-US,en;q=0.9"})
    with urllib.request.urlopen(req, timeout=12) as r:
        page = r.read(4_000_000).decode("utf-8", "replace")
    m = re.search(r'"videoRenderer":\{"videoId":"([\w-]{11})".*?"title":\{"runs":\[\{"text":"((?:[^"\\]|\\.)*)"',
                  page, re.S)
    if m:
        try:
            title = json.loads('"' + m.group(2) + '"')
        except ValueError:
            title = m.group(2)
        return m.group(1), title
    m = re.search(r'"videoId":"([\w-]{11})"', page)
    return (m.group(1), "") if m else None


def tool_play_music(query: str, app: str = "youtube") -> str:
    import urllib.parse

    q = (query or "").strip()
    if not q:
        return "Ask the user what to play."
    if (app or "").lower().startswith("spot"):
        os.startfile("spotify:search:" + urllib.parse.quote(q))
        return (f"Opened Spotify's search for '{q}'. Tell the user to click the top result to play it: "
                "Spotify doesn't let other programs start a song by itself.")
    try:
        hit = _youtube_first(q)
    except Exception:  # noqa: BLE001
        hit = None
    if not hit:
        os.startfile("https://www.youtube.com/results?search_query=" + urllib.parse.quote_plus(q))
        return f"Couldn't pick a video, so YouTube's search results for '{q}' are open in the browser."
    vid, title = hit
    os.startfile(f"https://www.youtube.com/watch?v={vid}")
    return f"Now playing on YouTube in the browser: {title or q}. (To pause or skip later, use media_control.)"


MAP_MODES = {"driving": "driving", "drive": "driving", "car": "driving", "walking": "walking", "walk": "walking",
             "transit": "transit", "public transport": "transit", "public_transport": "transit", "bus": "transit",
             "train": "transit", "metro": "transit", "bicycling": "bicycling", "bicycle": "bicycling",
             "bike": "bicycling", "cycling": "bicycling"}


def tool_show_directions(destination: str, origin: str = "", mode: str = "driving") -> str:
    import urllib.parse

    dest = (destination or "").strip()
    if not dest:
        return "Ask the user where they want to go."
    m = MAP_MODES.get((mode or "driving").strip().lower(), "driving")
    params = {"api": "1", "destination": dest, "travelmode": m}
    if (origin or "").strip():
        params["origin"] = origin.strip()
    os.startfile("https://www.google.com/maps/dir/?" + urllib.parse.urlencode(params))
    how = {"driving": "driving", "walking": "walking", "transit": "public transport", "bicycling": "cycling"}[m]
    start = f"from {origin.strip()}" if (origin or "").strip() else "from the user's current location"
    return (f"Opened Google Maps in the browser with the {how} route {start} to {dest}; it shows the "
            "time and the options on screen. (You can't read the map; if the user asks how long it takes, "
            "web_search can give an estimate.)")


def _powershell(script: str, timeout: int = 30) -> str:
    enc = base64.b64encode(script.encode("utf-16-le")).decode()
    r = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand", enc],
                       capture_output=True, text=True, timeout=timeout, creationflags=NO_WINDOW)
    return (r.stdout or "").strip()


def tool_brightness(action: str = "get", level: int | None = None, step: int = 10) -> str:
    now = _powershell("(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightness "
                      "-ErrorAction Stop | Select-Object -First 1).CurrentBrightness")
    if not now.isdigit():
        return "This screen's brightness can't be changed from Windows (e.g. an external monitor)."
    cur = int(now)
    action = (action or "get").lower().strip()
    if action == "get":
        return f"Screen brightness is {cur}%."
    new = int(level) if action == "set" and level is not None else cur + (step if action == "up" else -step)
    new = max(5, min(100, new))
    _powershell("$m = Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightnessMethods | "
                "Select-Object -First 1; Invoke-CimMethod -InputObject $m -MethodName WmiSetBrightness "
                f"-Arguments @{{Timeout=1; Brightness=[byte]{new}}} | Out-Null")
    return f"Screen brightness is now {new}% (was {cur}%)."


def _desktop() -> Path:
    return Path(known_folder(KNOWN_FOLDERS["desktop"]) or (Path.home() / "Desktop"))


def tool_take_screenshot() -> str:
    u32, gdi = ctypes.windll.user32, ctypes.windll.gdi32
    x, y = u32.GetSystemMetrics(76), u32.GetSystemMetrics(77)      # whole virtual screen
    w, h = u32.GetSystemMetrics(78), u32.GetSystemMetrics(79)
    gdi.CreateCompatibleBitmap.restype = gdi.CreateCompatibleDC.restype = ctypes.c_void_p
    gdi.CreateCompatibleDC.argtypes = (ctypes.c_void_p,)
    gdi.CreateCompatibleBitmap.argtypes = (ctypes.c_void_p, ctypes.c_int, ctypes.c_int)
    gdi.SelectObject.argtypes = (ctypes.c_void_p, ctypes.c_void_p)
    gdi.BitBlt.argtypes = (ctypes.c_void_p,) + (ctypes.c_int,) * 4 + (ctypes.c_void_p,) + (ctypes.c_int,) * 2 + (ctypes.c_uint,)
    gdi.GetDIBits.argtypes = (ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint, ctypes.c_uint,
                              ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint)
    gdi.DeleteObject.argtypes = gdi.DeleteDC.argtypes = (ctypes.c_void_p,)
    u32.GetDC.restype = ctypes.c_void_p
    u32.ReleaseDC.argtypes = (ctypes.c_void_p, ctypes.c_void_p)
    screen = u32.GetDC(None)
    mem = gdi.CreateCompatibleDC(screen)
    bmp = gdi.CreateCompatibleBitmap(screen, w, h)
    try:
        gdi.SelectObject(mem, bmp)
        gdi.BitBlt(mem, 0, 0, w, h, screen, x, y, 0x00CC0020 | 0x40000000)   # SRCCOPY | CAPTUREBLT
        header = struct.pack("<IiiHHIIiiII", 40, w, -h, 1, 32, 0, 0, 0, 0, 0, 0)  # top-down BGRA
        info = ctypes.create_string_buffer(header + b"\0" * 16)
        buf = ctypes.create_string_buffer(w * h * 4)
        gdi.GetDIBits(mem, bmp, 0, h, buf, info, 0)
    finally:
        gdi.DeleteObject(bmp)
        gdi.DeleteDC(mem)
        u32.ReleaseDC(None, screen)
    data, raw, stride = buf.raw, bytearray(), w * 4
    for r in range(h):
        row = data[r * stride:(r + 1) * stride]
        rgb = bytearray(w * 3)
        rgb[0::3], rgb[1::3], rgb[2::3] = row[2::4], row[1::4], row[0::4]
        raw += b"\0" + rgb

    def chunk(kind: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)

    png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(bytes(raw), 6)) + chunk(b"IEND", b""))
    folder = _desktop() / "Screenshots"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"Screenshot {datetime.now():%Y-%m-%d %H.%M.%S}.png"
    path.write_bytes(png)
    return (f"Screenshot taken ({w}x{h}). [Internal file path, for your use only: {path}] "
            "Don't mention where it is saved unless the user asks.")


def tool_lock_pc() -> str:
    ctypes.windll.user32.LockWorkStation()
    return "Locked the PC."


def tool_battery_status() -> str:
    class SPS(ctypes.Structure):
        _fields_ = [("ac", ctypes.c_ubyte), ("flag", ctypes.c_ubyte), ("pct", ctypes.c_ubyte),
                    ("saver", ctypes.c_ubyte), ("left", ctypes.c_ulong), ("full", ctypes.c_ulong)]

    s = SPS()
    ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(s))
    if s.flag == 128 or s.pct == 255:
        return "This PC has no battery (or it can't be read)."
    plug = "plugged in" if s.ac == 1 else "on battery"
    charging = ", charging" if s.flag & 8 else ""
    left = ""
    if s.ac != 1 and s.left not in (0xFFFFFFFF, 0):
        left = f", about {s.left // 3600} h {s.left % 3600 // 60} min left"
    return f"Battery is at {s.pct}%, {plug}{charging}{left}." + (" Battery saver is on." if s.saver else "")


# ---- system diagnostics (added 2026-11-25, the user asked "make it do system diagnostics") ----
# A read-only PC check-up: processor and memory use (and which apps use them), drive space and
# drive health, battery wear, graphics card, Wi-Fi and internet, antivirus and firewall, Windows
# Update, restart needed, and problems Windows logged in the last 7 days (blue screens, sudden
# shutdowns, disk/hardware errors, driver resets, app crashes). Nothing is changed or deleted.
# Needs no admin rights; one PowerShell run (CIM, event logs) plus a few direct Windows calls.
# Only counts and names go out: no event messages, file names, network names or account details.

DIAG_AREAS = ("cpu", "memory", "storage", "battery", "gpu", "network", "security", "windows")

_DIAG_PS = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$want = '__AREAS__' -split ','
$o = [ordered]@{}
function Try-Set($k, [scriptblock]$b) {
  try { $r = & $b; if ($null -eq $r) { $o[$k] = $null } else { $o[$k] = $r } }   # (no output -> real null, not {})
  catch { $o[$k + '_error'] = "$($_.Exception.Message)" } }
function Friendly($k, $p) {
  switch ($k) { 'Jarvis' { return 'Jarvis' } 'svchost' { return 'Windows services' } 'MsMpEng' { return 'Microsoft Defender' }
    'dwm' { return 'Windows desktop graphics' } 'Memory Compression' { return 'Windows memory compression' }
    'System' { return 'Windows (system)' } 'audiodg' { return 'Windows audio' } }
  $d = $null; try { $d = $p.Description } catch {}
  if ($d) { return "$d".Trim() } else { return $k }
}
if ($want -contains 'pc') {
  Try-Set 'pc' { $c = Get-CimInstance Win32_ComputerSystem; $s = Get-CimInstance Win32_OperatingSystem
    @{ model = "$($c.Manufacturer) $($c.Model)".Trim(); os = "$($s.Caption)".Trim(); build = "$($s.BuildNumber)" } }
}
if ($want -contains 'cpu' -or $want -contains 'memory') {
  # The check-up's own helpers (the other PowerShell runs, powercfg, nvidia-smi) start at the same
  # moment as this one: they're left out of the "busiest" list.
  $me = (Get-Process -Id $PID).StartTime.AddSeconds(-3)
  $ours = 'powershell', 'conhost', 'powercfg', 'nvidia-smi'
  $before = @{}
  if ($want -contains 'cpu') { foreach ($p in Get-Process) { if ($p.CPU -ne $null) { $before[$p.Id] = $p.CPU } } }
  $sw = [Diagnostics.Stopwatch]::StartNew()
  if ($want -contains 'cpu') { Start-Sleep -Milliseconds 1000 }
  $secs = [Math]::Max(0.2, $sw.Elapsed.TotalSeconds); $n = [Environment]::ProcessorCount
  $cpuBy = @{}; $memBy = @{}; $one = @{}
  foreach ($p in Get-Process) {
    if ($p.Id -eq $PID -or $p.Id -eq 0) { continue }
    $k = $p.ProcessName
    if ($k -match '^pythonw?$' -and $p.Path -like '*\OpenJarvis\*') { $k = 'Jarvis' }
    if ($ours -contains $k) { $new = $false; try { $new = $p.StartTime -gt $me } catch {}; if ($new) { continue } }
    $memBy[$k] += $p.WorkingSet64
    if ($p.CPU -ne $null -and $before.ContainsKey($p.Id)) { $cpuBy[$k] += ($p.CPU - $before[$p.Id]) }
    if (-not $one.ContainsKey($k)) { $one[$k] = $p }
  }
  if ($want -contains 'cpu') {
    Try-Set 'cpu' { $c = Get-CimInstance Win32_Processor | Select-Object -First 1
      @{ name = "$($c.Name)".Trim(); cores = $c.NumberOfCores; threads = $c.NumberOfLogicalProcessors } }
    $o.busy = @($cpuBy.GetEnumerator() | Sort-Object Value -Descending | Select-Object -First 5 |
      ForEach-Object { @{ name = (Friendly $_.Key $one[$_.Key]); pct = [Math]::Round($_.Value / $secs / $n * 100, 1) } })
  }
  if ($want -contains 'memory') {
    $o.mem = @($memBy.GetEnumerator() | Sort-Object Value -Descending | Select-Object -First 5 |
      ForEach-Object { @{ name = (Friendly $_.Key $one[$_.Key]); mb = [Math]::Round($_.Value / 1MB) } })
  }
}
if ($want -contains 'storage') {
  Try-Set 'drives' { @(Get-CimInstance Win32_LogicalDisk -Filter 'DriveType=3' |
    ForEach-Object { @{ id = $_.DeviceID; size = [double]$_.Size; free = [double]$_.FreeSpace } }) }
  Try-Set 'disks' { @(Get-CimInstance -Namespace root\Microsoft\Windows\Storage MSFT_PhysicalDisk |
    ForEach-Object { @{ name = "$($_.FriendlyName)".Trim(); media = [int]$_.MediaType; health = [int]$_.HealthStatus; size = [double]$_.Size } }) }
}
if ($want -contains 'gpu') {
  Try-Set 'gpus' { @(Get-CimInstance Win32_VideoController | ForEach-Object { "$($_.Name)".Trim() }) }
}
if ($want -contains 'network') {
  Try-Set 'wifi' {
    $l = @(netsh wlan show interfaces)
    $sig = $l | ForEach-Object { if ($_ -match ':\s*(\d+)\s*%\s*$') { [int]$Matches[1] } } | Select-Object -First 1
    $rate = $l | ForEach-Object { if ($_ -match 'Receive rate.*:\s*([\d.]+)') { [double]$Matches[1] } } | Select-Object -First 1
    if ($sig -ne $null) { @{ signal = $sig; rate = $rate } } else { $null }
  }
  Try-Set 'wired' { @(Get-CimInstance Win32_NetworkAdapter -Filter 'NetConnectionStatus=2 AND PhysicalAdapter=True' |
    Where-Object { $_.Name -notmatch 'Wi-?Fi|Wireless|WLAN|802\.11|Tunnel|Virtual|VPN|TAP|Hyper-V|VMware|VirtualBox|Bluetooth|Loopback|Tailscale|WireGuard' } |
    ForEach-Object { @{ name = "$($_.Name)".Trim(); speed = [double]$_.Speed } }) }
}
if ($want -contains 'security') {
  Try-Set 'defender' { $m = Get-MpComputerStatus
    @{ mode = "$($m.AMRunningMode)"; rtp = [bool]$m.RealTimeProtectionEnabled; age = [int]$m.AntivirusSignatureAge } }
  Try-Set 'av' { @(Get-CimInstance -Namespace root\SecurityCenter2 AntiVirusProduct | ForEach-Object { "$($_.displayName)" }) }
  Try-Set 'fwothers' { @(Get-CimInstance -Namespace root\SecurityCenter2 FirewallProduct | ForEach-Object { "$($_.displayName)" }) }
  Try-Set 'firewall' { @('DomainProfile', 'StandardProfile', 'PublicProfile' | ForEach-Object {
    [int](Get-ItemProperty "HKLM:\SYSTEM\CurrentControlSet\Services\SharedAccess\Parameters\FirewallPolicy\$_").EnableFirewall }) }
}
if ($want -contains 'windows') {
  Try-Set 'restart' { (Test-Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update\RebootRequired') -or
    (Test-Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\RebootPending') }
  Try-Set 'update' { $h = (New-Object -ComObject Microsoft.Update.Session).CreateUpdateSearcher()
    $n = $h.GetTotalHistoryCount()
    $ok = @($h.QueryHistory(0, [Math]::Min(40, $n))) | Where-Object { $_.ResultCode -eq 2 } | Sort-Object Date -Descending | Select-Object -First 1
    if ($ok) { [Math]::Round(((Get-Date).ToUniversalTime() - $ok.Date).TotalHours, 1) } else { $null } }
  Try-Set 'events' {
    $since = (Get-Date).AddDays(-7)
    $sys = @(Get-WinEvent -FilterHashtable @{ LogName = 'System'; Level = 1, 2, 3; StartTime = $since } -MaxEvents 4000 -ErrorAction SilentlyContinue)
    $app = @(Get-WinEvent -FilterHashtable @{ LogName = 'Application'; ProviderName = 'Application Error', 'Application Hang'; StartTime = $since } -MaxEvents 400 -ErrorAction SilentlyContinue)
    $count = { param($test) @($sys | Where-Object $test).Count }
    @{
      bsod = & $count { $_.Id -eq 1001 -and $_.ProviderName -match 'WER-SystemErrorReporting|BugCheck' }
      power = & $count { $_.Id -eq 41 -and $_.ProviderName -eq 'Microsoft-Windows-Kernel-Power' }
      hardware = & $count { $_.ProviderName -eq 'Microsoft-Windows-WHEA-Logger' -and $_.Level -le 2 }
      disk = & $count { $_.ProviderName -in 'disk', 'Ntfs', 'stornvme', 'storahci' }
      display = & $count { $_.ProviderName -in 'Display', 'nvlddmkm', 'amdkmdag', 'igfx' }
      updatefail = & $count { $_.Id -eq 20 -and $_.ProviderName -eq 'Microsoft-Windows-WindowsUpdateClient' }
      crashes = @($app | Where-Object { $_.Id -eq 1000 } | Group-Object { "$($_.Properties[0].Value)" } | Sort-Object Count -Descending |
        ForEach-Object { @{ app = $_.Name; n = $_.Count } })
      hangs = @($app | Where-Object { $_.Id -eq 1002 } | Group-Object { "$($_.Properties[0].Value)" } | Sort-Object Count -Descending |
        ForEach-Object { @{ app = $_.Name; n = $_.Count } })
    }
  }
  Try-Set 'startup' { @(Get-CimInstance Win32_StartupCommand).Count }
}
$o | ConvertTo-Json -Depth 6 -Compress
"""


def _as_list(v) -> list:
    """PowerShell's JSON gives one item without the list around it, and nothing as {} or null."""
    return [x for x in (v if isinstance(v, list) else [v]) if x not in (None, {}, "")]


def _n(n: int, word: str) -> str:
    """once / 3 times, 1 app crash / 4 app crashes (spoken aloud, so no "time(s)")."""
    if word == "time" and n in (1, 2):
        return "once" if n == 1 else "twice"
    return f"{n} {word}" if n == 1 else f"{n} {word}es" if word.endswith(("sh", "ch", "s")) else f"{n} {word}s"


def _gb(n: float) -> str:
    g = n / 1024 ** 3
    return f"{g:.1f} GB" if g < 10 else f"{g:.0f} GB"


def _cpu_busy(seconds: float = 1.0) -> float | None:
    """Whole-PC processor use (%) over `seconds`, from GetSystemTimes."""
    def snap():
        i, k, u = wintypes.FILETIME(), wintypes.FILETIME(), wintypes.FILETIME()
        if not ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(i), ctypes.byref(k), ctypes.byref(u)):
            return None
        return [(t.dwHighDateTime << 32) | t.dwLowDateTime for t in (i, k, u)]

    a = snap()
    time.sleep(seconds)
    b = snap()
    if not a or not b:
        return None
    idle, total = b[0] - a[0], (b[1] - a[1]) + (b[2] - a[2])     # kernel time includes idle
    return max(0.0, min(100.0, 100.0 * (total - idle) / total)) if total > 0 else None


def _memory() -> tuple[float, float, int]:
    class MS(ctypes.Structure):
        _fields_ = [("len", wintypes.DWORD), ("load", wintypes.DWORD)] + \
                   [(f, ctypes.c_ulonglong) for f in ("tot", "av", "tpf", "apf", "tv", "avv", "aev")]

    m = MS()
    m.len = ctypes.sizeof(MS)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
    return float(m.tot), float(m.av), int(m.load)


def _uptime_hours() -> float:
    f = ctypes.windll.kernel32.GetTickCount64
    f.restype = ctypes.c_ulonglong
    return f() / 3_600_000


def _nvidia() -> list[dict]:
    smi = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "nvidia-smi.exe"
    if not smi.exists():
        return []
    r = subprocess.run([str(smi), "--query-gpu=name,temperature.gpu,utilization.gpu,memory.used,memory.total",
                        "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=10,
                       creationflags=NO_WINDOW)
    out = []
    for line in (r.stdout or "").splitlines():
        p = [x.strip() for x in line.split(",")]
        if len(p) == 5:
            num = lambda s: float(s) if re.fullmatch(r"[\d.]+", s) else None   # "[N/A]" on some cards
            out.append({"name": p[0], "temp": num(p[1]), "busy": num(p[2]), "used": num(p[3]), "total": num(p[4])})
    return out


def _battery_wear() -> dict | None:
    """Design vs. today's full-charge capacity and charge cycles, from powercfg's battery report."""
    import xml.etree.ElementTree as ET

    out = Path(os.environ.get("TEMP", str(Path.home()))) / f"jarvis-battery-{os.getpid()}.xml"
    try:
        subprocess.run(["powercfg", "/batteryreport", "/xml", "/output", str(out)], capture_output=True,
                       timeout=25, creationflags=NO_WINDOW)
        root = ET.parse(out).getroot()
    except Exception:  # noqa: BLE001 - no battery, or no report
        return None
    finally:
        try:
            out.unlink()
        except OSError:
            pass
    for el in root.iter():
        if el.tag.split("}")[-1] == "Battery":
            v = {c.tag.split("}")[-1]: (c.text or "").strip() for c in el}
            try:
                design, full = float(v.get("DesignCapacity", 0)), float(v.get("FullChargeCapacity", 0))
            except ValueError:
                continue
            if design > 0 and full > 0:
                cycles = v.get("CycleCount", "")
                return {"design": design, "full": full, "cycles": int(cycles) if cycles.isdigit() else None}
    return None


def _internet() -> dict:
    import socket

    times = []
    for host in ("1.1.1.1", "8.8.8.8", "1.1.1.1"):
        t = time.perf_counter()
        try:
            with socket.create_connection((host, 443), timeout=3):
                times.append((time.perf_counter() - t) * 1000)
        except OSError:
            pass
    dns = True
    try:
        socket.getaddrinfo("www.google.com", 443)
    except OSError:
        dns = False
    return {"ms": sorted(times)[len(times) // 2] if times else None, "dns": dns}


def _clean_cpu(name: str) -> str:
    name = re.sub(r"\((R|TM|tm|r)\)|\bCPU\b|@.*$", "", name)
    return re.sub(r"\s+", " ", name).strip()


def _ago(hours: float) -> str:
    if hours < 20:
        return "today"
    days = round(hours / 24)
    return "yesterday" if days <= 1 else f"{days} days ago"


def tool_system_diagnostics(area: str = "all") -> str:
    started = time.time()
    req = {a for a in re.split(r"[\s,]+", (area or "all").lower()) if a}
    alias = {"processor": "cpu", "ram": "memory", "disk": "storage", "disks": "storage", "drive": "storage",
             "drives": "storage", "space": "storage", "graphics": "gpu", "internet": "network", "wifi": "network",
             "antivirus": "security", "virus": "security", "firewall": "security", "updates": "windows",
             "update": "windows", "crashes": "windows", "errors": "windows", "temperature": "gpu", "power": "battery"}
    want = {alias.get(a, a) for a in req} & set(DIAG_AREAS) or set(DIAG_AREAS)

    # Whole-PC processor use first, while nothing of the check-up itself is running yet.
    cpu_now = _cpu_busy(1.0) if "cpu" in want else None
    side: dict = {}
    jobs = {"gpu": ("nvidia", _nvidia), "battery": ("wear", _battery_wear), "network": ("net", _internet)}
    threads = []
    for key, (name, fn) in jobs.items():
        if key in want:
            def run(name=name, fn=fn):
                try:
                    side[name] = fn()
                except Exception:  # noqa: BLE001 - one reading failing never stops the check-up
                    side[name] = None
            th = threading.Thread(target=run, daemon=True)
            th.start()
            threads.append(th)
    # Three PowerShell runs side by side (about 4 s instead of 8 one after the other).
    groups = [g & want for g in ({"cpu", "memory"}, {"security", "storage", "gpu"}, {"windows", "network"})]
    groups[2] |= {"pc"}
    procs = []
    for g in groups:
        if g:
            enc = base64.b64encode(_DIAG_PS.replace("__AREAS__", ",".join(sorted(g))).encode("utf-16-le")).decode()
            procs.append(subprocess.Popen(["powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand", enc],
                                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                          creationflags=NO_WINDOW))
    ps: dict = {}
    for pr in procs:
        try:
            raw = pr.communicate(timeout=75)[0].decode("utf-8", "replace").strip()
            ps.update(json.loads(raw[raw.find("{"):]) if "{" in raw else {})
        except Exception:  # noqa: BLE001 - a part that fails is reported as unavailable
            pr.kill()
    for th in threads:
        th.join(timeout=30)

    fix, note, info = [], [], []           # needs attention / worth knowing / details

    pc = ps.get("pc") or {}
    head = "PC check-up"
    if pc.get("model"):
        head += f" of the {pc['model']}"
    if pc.get("os"):
        head += f" ({pc['os'].replace('Microsoft ', '')}, build {pc.get('build', '?')})"

    if "cpu" in want:
        c = ps.get("cpu") or {}
        busy = [b for b in _as_list(ps.get("busy")) if b.get("pct", 0) >= 1]
        top = ", ".join(f"{b['name']} {b['pct']:.0f}%" for b in busy[:4])
        line = "Processor: " + (_clean_cpu(c["name"]) if c.get("name") else "unknown")
        if c.get("cores"):
            line += f", {c['cores']} cores / {c.get('threads', '?')} threads"
        if cpu_now is not None:
            line += f"; {cpu_now:.0f}% in use right now"
        info.append(line + (f". Busiest: {top}." if top else "."))
        if cpu_now is not None and cpu_now >= 85:
            fix.append(f"The processor is very busy ({cpu_now:.0f}%)" + (f", mostly {busy[0]['name']}" if busy else "")
                       + ". Closing that app (or Task Manager > End task) will speed the PC up.")
        elif busy and busy[0]["pct"] >= 40:
            note.append(f"{busy[0]['name']} is using {busy[0]['pct']:.0f}% of the processor on its own.")

    if "memory" in want:
        tot, av, load = _memory()
        mem = [m for m in _as_list(ps.get("mem")) if m.get("mb")]
        top = ", ".join(f"{m['name']} {_gb(m['mb'] * 1024 ** 2)}" for m in mem[:4])
        info.append(f"Memory: {_gb(tot - av)} of {_gb(tot)} in use ({load}%)" + (f". Biggest: {top}." if top else "."))
        if load >= 90:
            fix.append(f"Memory is almost full ({load}%), which makes the PC slow" +
                       (f"; {mem[0]['name']} uses the most" if mem else "") + ". Close apps you aren't using, or restart.")
        elif load >= 80:
            note.append(f"Memory is fairly full ({load}%).")

    if "storage" in want:
        parts = []
        for d in _as_list(ps.get("drives")):
            size, free = d.get("size") or 0, d.get("free") or 0
            if size <= 0:
                continue
            pct = 100 * free / size
            parts.append(f"{d.get('id')} {_gb(free)} free of {_gb(size)} ({pct:.0f}% free)")
            if size > 30 * 1024 ** 3 and (pct < 10 or free < 10 * 1024 ** 3):
                fix.append(f"Drive {d.get('id')} is nearly full: only {_gb(free)} left. Clear space with Settings > "
                           "Storage (Storage Sense / Cleanup recommendations).")
            elif pct < 20:
                note.append(f"Drive {d.get('id')} is getting full ({_gb(free)} free).")
        health_word = {0: "healthy", 1: "showing warnings", 2: "UNHEALTHY", 5: "health unknown"}
        media_word = {3: "hard drive", 4: "SSD", 5: "SCM drive"}
        for k in _as_list(ps.get("disks")):
            h = k.get("health")
            parts.append(f"{k.get('name', 'drive')} ({media_word.get(k.get('media'), 'drive')}, "
                         f"{_gb(k.get('size') or 0)}): {health_word.get(h, 'health unknown')}")
            if h in (1, 2):
                fix.append(f"The drive {k.get('name', '')} reports it is {health_word[h]}. Back up your important "
                           "files now and have the drive checked.")
        info.append("Storage: " + ("; ".join(parts) if parts else "couldn't be read") + ".")

    if "battery" in want:
        b = tool_battery_status()
        w = side.get("wear")
        if w:
            hp = 100 * w["full"] / w["design"]
            b += (f" Battery health {min(hp, 100):.0f}% (holds {w['full'] / 1000:.1f} of the original "
                  f"{w['design'] / 1000:.1f} Wh)" + (f", {w['cycles']} charge cycles" if w.get("cycles") else "") + ".")
            if hp < 60:
                fix.append(f"The battery has worn down to {hp:.0f}% of its original capacity; it may be time to "
                           "replace it.")
            elif hp < 80:
                note.append(f"The battery has worn to {hp:.0f}% of its original capacity, so it runs out sooner.")
        info.append("Battery: " + b)
        if "on battery" in b:
            m = re.search(r"at (\d+)%", b)
            if m and int(m.group(1)) <= 15:
                fix.append("The battery is very low: plug the charger in.")

    if "gpu" in want:
        nv = side.get("nvidia") or []
        parts = []
        for g in nv:
            s = g["name"]
            bits = []
            if g.get("temp") is not None:
                bits.append(f"{g['temp']:.0f}°C")
            if g.get("busy") is not None:
                bits.append(f"{g['busy']:.0f}% busy")
            if g.get("used") is not None and g.get("total"):
                bits.append(f"{g['used'] / 1024:.1f} of {g['total'] / 1024:.1f} GB video memory used")
            parts.append(s + (" (" + ", ".join(bits) + ")" if bits else ""))
            if (g.get("temp") or 0) >= 87:
                fix.append(f"The graphics card is hot ({g['temp']:.0f}°C). Keep the air vents clear and the "
                           "laptop on a hard, flat surface.")
        for name in _as_list(ps.get("gpus")):
            name = _clean_cpu(str(name))
            if name and not any(name.lower() in p.lower() or p.lower().startswith(name.lower()) for p in parts):
                parts.append(name)
        info.append("Graphics: " + ("; ".join(parts) if parts else "couldn't be read") + ".")

    if "network" in want:
        wifi, wired, net = ps.get("wifi"), _as_list(ps.get("wired")), side.get("net") or {}
        parts = []
        if wifi:
            parts.append(f"Wi-Fi signal {wifi.get('signal')}%" + (f", link {wifi['rate']:.0f} Mbps" if wifi.get("rate") else ""))
            if (wifi.get("signal") or 100) < 40:
                fix.append(f"The Wi-Fi signal is weak ({wifi.get('signal')}%). Move closer to the router.")
        for w in wired:
            parts.append(f"cable ({w.get('name')}, {(w.get('speed') or 0) / 1e6:.0f} Mbps)")
        ms = net.get("ms")
        if ms is None:
            parts.append("internet NOT reachable")
            fix.append("The internet can't be reached" + (" (Wi-Fi is connected, so the problem is the router or "
                       "the internet line)" if wifi or wired else " and no network is connected") + ".")
        else:
            parts.append(f"internet working, {ms:.0f} ms delay")
            if ms > 200:
                note.append(f"The internet is slow to respond ({ms:.0f} ms).")
            if not net.get("dns", True):
                fix.append("Websites' names can't be looked up (DNS); restarting the router usually fixes it.")
        if not wifi and not wired:
            parts.insert(0, "no Wi-Fi or cable connection found")
        info.append("Network: " + "; ".join(parts) + ".")

    if "security" in want:
        parts = []
        dfd, avs = ps.get("defender"), [a for a in _as_list(ps.get("av")) if a]
        others = [a for a in avs if "defender" not in a.lower()]
        if dfd and str(dfd.get("mode", "")).lower().startswith("normal"):
            age = dfd.get("age") or 0
            parts.append("Microsoft Defender real-time protection " + ("ON" if dfd.get("rtp") else "OFF") +
                         ", virus definitions " + ("up to date" if age <= 1 else f"{age} days old"))
            if not dfd.get("rtp"):
                fix.append("Microsoft Defender's real-time protection is OFF. Turn it on in Windows Security > "
                           "Virus & threat protection.")
            elif (dfd.get("age") or 0) > 7:
                note.append(f"Defender's virus definitions are {dfd['age']} days old; Windows Update will refresh them.")
        elif others:
            parts.append(f"antivirus: {', '.join(others)} (Defender is standing by)")
        elif not avs:
            fix.append("No antivirus was found running.")
        if others and parts and "Defender real-time" in parts[0]:
            parts.append(f"also installed: {', '.join(others)}")
        fw = _as_list(ps.get("firewall"))
        if len(fw) == 3:
            off = [n for n, v in zip(("work", "private (home)", "public"), fw) if not v]
            fwo = [f for f in _as_list(ps.get("fwothers")) if f]
            if not off:
                parts.append("Windows Firewall on")
            elif fwo:
                parts.append(f"firewall: {', '.join(fwo)}")
            else:
                parts.append("Windows Firewall OFF for " + ", ".join(off) + " networks")
                fix.append("Windows Firewall is off for " + ", ".join(off) + " networks. Turn it on in Windows "
                           "Security > Firewall & network protection.")
        info.append("Security: " + ("; ".join(parts) if parts else "couldn't be read") + ".")

    if "windows" in want:
        up = _uptime_hours()
        parts = [f"on for {int(up // 24)} days {int(up % 24)} h since the last restart" if up >= 24
                 else f"on for {up:.0f} h since the last restart"]
        if up > 24 * 7:
            note.append(f"The PC hasn't been restarted for {int(up // 24)} days; a restart clears slowdowns and "
                        "finishes updates.")
        if ps.get("restart"):
            parts.append("a restart is waiting to finish updates")
            note.append("Windows is waiting for a restart to finish installing updates.")
        u = ps.get("update")
        if isinstance(u, (int, float)):
            parts.append(f"last update installed {_ago(u)}")
            if u > 24 * 35:
                note.append(f"No Windows update has installed for {round(u / 24)} days; check Settings > Windows Update.")
        ev = ps.get("events") or {}
        probs = []
        if ev.get("bsod"):
            probs.append(_n(ev["bsod"], "blue-screen crash"))
            fix.append(f"Windows crashed with a blue screen {_n(ev['bsod'], 'time')} this week. Updating Windows and "
                       "the drivers (graphics, chipset) usually fixes this; if it keeps happening, it may be hardware.")
        if ev.get("power"):
            probs.append(_n(ev["power"], "sudden shutdown"))
            (fix if ev["power"] >= 3 else note).append(
                f"The PC switched off without shutting down properly {_n(ev['power'], 'time')} this week (power "
                "loss, the battery running flat, holding the power button, or a freeze).")
        if ev.get("hardware"):
            probs.append(_n(ev["hardware"], "hardware error"))
            fix.append(f"Windows logged {_n(ev['hardware'], 'hardware error')} this week. Keep the PC cool and "
                       "updated; repeated errors may mean a failing part.")
        if ev.get("disk"):
            probs.append(_n(ev["disk"], "drive warning"))
            fix.append(f"The drive reported {_n(ev['disk'], 'error or warning') if ev['disk'] == 1 else str(ev['disk']) + ' errors or warnings'} "
                       "this week. Back up your important files.")
        if ev.get("display"):
            probs.append(_n(ev["display"], "graphics-driver reset"))
            (fix if ev["display"] >= 3 else note).append(
                f"The graphics driver stopped and recovered {_n(ev['display'], 'time')} this week; updating it "
                "(NVIDIA app or Windows Update) usually helps.")
        if ev.get("updatefail"):
            probs.append(_n(ev["updatefail"], "failed update install"))
            note.append(f"Windows Update failed to install something {_n(ev['updatefail'], 'time')} this week; it "
                        "retries by itself, or open Settings > Windows Update and press Retry.")
        crashes, hangs = _as_list(ev.get("crashes")), _as_list(ev.get("hangs"))
        nice = lambda a: re.sub(r"\.exe$", "", str(a.get("app", "an app")), flags=re.I)
        if crashes:
            probs.append(_n(sum(a.get("n", 0) for a in crashes), "app crash") + ": " +
                         ", ".join(f"{nice(a)} x{a.get('n')}" for a in crashes[:3]))
            if crashes[0].get("n", 0) >= 3:
                note.append(f"{nice(crashes[0])} crashed {crashes[0]['n']} times this week; updating or reinstalling "
                            "it usually helps.")
        if hangs:
            probs.append(_n(sum(a.get("n", 0) for a in hangs), "app freeze") + ": " +
                         ", ".join(f"{nice(a)} x{a.get('n')}" for a in hangs[:3]))
        if "events" in ps:
            parts.append("last 7 days: " + ("; ".join(probs) if probs else "no crashes or hardware problems logged"))
        if ps.get("startup") is not None:
            parts.append(f"{ps['startup']} apps start with Windows")
            if ps["startup"] > 15:
                note.append(f"{ps['startup']} apps start with Windows, which slows start-up; turn some off in "
                            "Settings > Apps > Startup.")
        info.append("Windows: " + "; ".join(parts) + ".")

    out = [f"{head}, done in {time.time() - started:.0f} s (read-only, nothing was changed)."]
    if fix:
        out.append("NEEDS ATTENTION:\n" + "\n".join(f"- {x}" for x in fix))
    else:
        out.append("NEEDS ATTENTION: nothing - no serious problems found.")
    if note:
        out.append("WORTH KNOWING:\n" + "\n".join(f"- {x}" for x in note))
    out.append("DETAILS:\n" + "\n".join(f"- {x}" for x in info))
    failed = [k[:-6] for k in ps if k.endswith("_error")]
    if failed or not ps:
        out.append("(Some readings weren't available: " + (", ".join(failed) if ps else "the Windows check") + ".)")
    out.append("Tell the user the verdict first, then only what matters. You can offer to open a Settings page "
               "(open_settings: storage, updates, apps, battery, wifi) or Task Manager (open_app), or to save this "
               "report as a Word document. Never close apps, delete files or change settings yourself.")
    return "\n".join(out)


# ---- clipboard (added 2026-11-07) -----------------------------------------------------------
# Through PowerShell's clipboard cmdlets (STA, UTF-8 both ways, text passed on stdin so
# any language and any length up to the cap works).

def _ps_stdin(script: str, data: str = "", timeout: int = 20) -> str:
    r = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-STA", "-Command",
                        "[Console]::InputEncoding=[Text.Encoding]::UTF8;"
                        "[Console]::OutputEncoding=[Text.Encoding]::UTF8;" + script],
                       input=data, capture_output=True, text=True, encoding="utf-8", timeout=timeout,
                       creationflags=NO_WINDOW)
    return r.stdout or ""


def tool_read_clipboard() -> str:
    text = _ps_stdin("$t = Get-Clipboard -Raw; if ($t) { [Console]::Out.Write($t) }")
    if not text.strip():
        return "The clipboard is empty (or holds a picture/file, not text)."
    cut = len(text) > 20000
    return ("Text the user copied" + (" (first part only)" if cut else "") + ":\n" + text[:20000])


def tool_write_clipboard(text: str) -> str:
    if not text:
        return "Nothing to copy."
    _ps_stdin("$t = [Console]::In.ReadToEnd(); Set-Clipboard -Value $t", text[:100000])
    return f"Copied to the clipboard ({len(text)} characters) - the user can paste it with Ctrl+V."


# ---- weather and briefing (added 2026-11-07) ------------------------------------------------
# Open-Meteo: free, no key or sign-up. Home city: CITY= in JARVIS-SETTINGS.txt (read at start).
HOME_CITY = _setting("CITY")
WMO = {0: "clear sky", 1: "mainly clear", 2: "partly cloudy", 3: "overcast", 45: "fog", 48: "freezing fog",
       51: "light drizzle", 53: "drizzle", 55: "heavy drizzle", 56: "freezing drizzle", 57: "freezing drizzle",
       61: "light rain", 63: "rain", 65: "heavy rain", 66: "freezing rain", 67: "freezing rain",
       71: "light snow", 73: "snow", 75: "heavy snow", 77: "snow grains", 80: "light showers",
       81: "showers", 82: "violent showers", 85: "snow showers", 86: "heavy snow showers",
       95: "thunderstorm", 96: "thunderstorm with hail", 99: "severe thunderstorm with hail"}


def _get_json(url: str, timeout: int = 20) -> dict:
    import urllib.request

    req = urllib.request.Request(url, headers={"User-Agent": "Jarvis-home-assistant"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


# Speed-ups (2026-11-09): where a city is never changes, so its map position is remembered
# (data\geocode-cache.json), and a forecast is reused for 10 minutes. Each saves a ~0.7 s
# trip to the weather service.
GEO_CACHE_FILE = ROOT / "data" / "geocode-cache.json"
_geo_lock = threading.Lock()
_wx_cache: dict = {}


def _geocode(city: str) -> dict | None:
    import urllib.parse

    key = city.strip().lower()
    with _geo_lock:
        try:
            cache = json.loads(GEO_CACHE_FILE.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001 - missing or damaged: start empty
            cache = {}
        if key in cache:
            return cache[key]
    geo = _get_json("https://geocoding-api.open-meteo.com/v1/search?count=1&language=en&name="
                    + urllib.parse.quote(city))
    if not geo.get("results"):
        return None
    r = geo["results"][0]
    g = {k: r.get(k) for k in ("name", "admin1", "country", "latitude", "longitude")}
    with _geo_lock:
        try:
            cache = json.loads(GEO_CACHE_FILE.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            cache = {}
        cache[key] = g
        try:
            GEO_CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
            GEO_CACHE_FILE.write_text(json.dumps(cache, ensure_ascii=False, indent=1), encoding="utf-8")
        except OSError:
            pass
    return g


def tool_get_weather(city: str = "", days: int = 1) -> str:
    city = (city or HOME_CITY).strip()
    if not city:
        return ("No home city is set. Ask the user which city they mean (they can also save it as "
                "CITY=... in JARVIS-SETTINGS.txt in the Jarvis folder, then restart Jarvis).")
    g = _geocode(city)
    if not g:
        return f"Couldn't find a place called '{city}'."
    # 2026-11-28: always at least today and tomorrow - "will it rain tomorrow?" used to fetch
    # today only, then fetch again (about 5 s slower).
    days = max(2, min(7, int(days or 2)))
    key = (round(g["latitude"], 3), round(g["longitude"], 3), days)
    hit = _wx_cache.get(key)
    if hit and time.time() - hit[0] < 600:
        return hit[1]
    w = _get_json(
        "https://api.open-meteo.com/v1/forecast?timezone=auto"
        f"&latitude={g['latitude']}&longitude={g['longitude']}&forecast_days={days}"
        "&current=temperature_2m,apparent_temperature,relative_humidity_2m,weather_code,wind_speed_10m"
        "&daily=weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,"
        "uv_index_max,sunrise,sunset")
    c, d = w["current"], w["daily"]
    place = ", ".join(x for x in (g.get("name"), g.get("admin1"), g.get("country")) if x)
    lines = [f"Weather for {place} now: {WMO.get(c['weather_code'], 'unknown')}, {c['temperature_2m']:.0f}°C "
             f"(feels like {c['apparent_temperature']:.0f}°C), humidity {c['relative_humidity_2m']}%, "
             f"wind {c['wind_speed_10m']:.0f} km/h."]
    for i in range(len(d["time"])):
        day = "Today" if i == 0 else datetime.strptime(d["time"][i], "%Y-%m-%d").strftime("%A")
        lines.append(f"{day}: {WMO.get(d['weather_code'][i], 'unknown')}, {d['temperature_2m_min'][i]:.0f}-"
                     f"{d['temperature_2m_max'][i]:.0f}°C, chance of rain {d['precipitation_probability_max'][i]}%, "
                     f"UV {d['uv_index_max'][i]:.0f}, sunrise {d['sunrise'][i][-5:]}, sunset {d['sunset'][i][-5:]}.")
    text = "\n".join(lines)
    _wx_cache[key] = (time.time(), text)
    return text


def _region() -> str:
    """Two-letter country of this PC's Windows region settings (e.g. IN), for local news."""
    try:
        buf = ctypes.create_unicode_buffer(85)
        if ctypes.windll.kernel32.GetUserDefaultLocaleName(buf, 85):
            cc = buf.value.split("-")[-1].upper()
            if len(cc) == 2 and cc.isalpha():
                return cc
    except Exception:  # noqa: BLE001
        pass
    return "US"


def _top_news(n: int = 6) -> list[str]:
    """Today's top headlines (Google News, this PC's country), about half a second."""
    import urllib.request
    import xml.etree.ElementTree as ET

    cc = _region()
    url = f"https://news.google.com/rss?hl=en-{cc}&gl={cc}&ceid={cc}:en"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 Jarvis-home-assistant"})
    with urllib.request.urlopen(req, timeout=8) as r:
        root = ET.fromstring(r.read())
    out = []
    for item in root.iter("item"):
        title = (item.findtext("title") or "").strip()
        if title:
            out.append(title)
        if len(out) >= n:
            break
    return out


def tool_morning_briefing() -> str:
    from concurrent.futures import ThreadPoolExecutor

    now = datetime.now()
    parts = [f"Date: {now:%A %d %B %Y}, time now {now:%I:%M %p}."]
    # weather and news at the same time (2026-11-09: the news used to be a separate web search)
    with ThreadPoolExecutor(max_workers=2) as pool:
        wx = pool.submit(tool_get_weather, HOME_CITY, 1) if HOME_CITY else None
        news = pool.submit(_top_news)
        try:
            if wx is not None:
                parts.append(wx.result())
            else:
                parts.append("(No home city is set, so no weather. Ask the user for their city if they want it.)")
        except Exception as exc:  # noqa: BLE001
            parts.append(f"(Weather unavailable: {exc.__class__.__name__})")
        try:
            headlines = news.result()
        except Exception as exc:  # noqa: BLE001
            headlines = []
            parts.append(f"(Top news unavailable: {exc.__class__.__name__}; web_search for it if needed.)")
        if headlines:
            parts.append("Top news headlines now: " + " | ".join(headlines))
    end = datetime(now.year, now.month, now.day) + timedelta(days=1)
    with _rem_lock:
        today = [r for r in _load_reminders() if r["due"] < end.timestamp()]
    parts.append("Reminders and timers still due today: " + (
        "; ".join(f"{_when(r['due'])}: {r['text']}" for r in sorted(today, key=lambda r: r["due"]))
        if today else "none."))
    parts.append(
        "TO FINISH THE BRIEFING: use today's calendar (calendar_events) and unread email from the last "
        "day (check_email) if those tools are available - call them now if you haven't already - and "
        "mention only important-looking emails (sender + subject). Pick the 3 most important headlines "
        "above (no web search needed). Present it all as one short, friendly spoken-style briefing: "
        "greeting, weather (with an umbrella/sunscreen tip if useful), calendar, reminders, email, "
        "news. No lists of links.")
    return "\n".join(parts)


# ---- reminders and timers --------------------------------------------------------------

_rem_lock = threading.Lock()


def _load_reminders() -> list[dict]:
    try:
        return json.loads(REMINDERS_FILE.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 - missing or damaged: start empty
        return []


def _save_reminders(items: list[dict]) -> None:
    REMINDERS_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = REMINDERS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(items, indent=1, ensure_ascii=False), encoding="utf-8")
    tmp.replace(REMINDERS_FILE)


def _when(due: float) -> str:
    d = datetime.fromtimestamp(due)
    now = datetime.now()
    clock = d.strftime("%I:%M %p").lstrip("0")
    if d.date() == now.date():
        return f"today at {clock}"
    if d.date() == (now + timedelta(days=1)).date():
        return f"tomorrow at {clock}"
    return d.strftime("%a %d %b at ") + clock


def _parse_at(at: str) -> datetime:
    """'17:30', '5:30 pm', '5 pm', '2026-11-08 09:00', 'tomorrow 9am' -> next such local time."""
    s = at.strip().lower().replace(".", ":")
    day = None
    m = re.search(r"(\d{4})-(\d{1,2})-(\d{1,2})", s)
    if m:
        day = datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        s = s[:m.start()] + s[m.end():]
    tomorrow = "tomorrow" in s
    m = re.search(r"(\d{1,2})(?::(\d{2}))?\s*(am|pm)?", s)
    if not m:
        raise ValueError(f"Couldn't understand the time '{at}'. Use e.g. '17:30' or '2026-11-08 09:00'.")
    hh, mm, ap = int(m.group(1)), int(m.group(2) or 0), m.group(3)
    if ap == "pm" and hh < 12:
        hh += 12
    if ap == "am" and hh == 12:
        hh = 0
    now = datetime.now()
    base = day or now
    t = base.replace(hour=hh, minute=mm, second=0, microsecond=0)
    if tomorrow:
        t += timedelta(days=1)
    elif day is None and t <= now:
        t += timedelta(days=1)                   # "at 9" after 9 today means tomorrow
    return t


def tool_set_reminder(text: str, in_minutes: float | None = None, at: str | None = None,
                      repeat: str = "none") -> str:
    text = (text or "").strip() or "Reminder"
    if in_minutes is not None:
        due = time.time() + float(in_minutes) * 60
    elif at:
        due = _parse_at(at).timestamp()
    else:
        return "Say when: give in_minutes or at (a time like '17:30')."
    if due <= time.time():
        return "That time has already passed."
    repeat = (repeat or "none").lower()
    if repeat not in ("none", "daily", "weekdays", "weekly"):
        repeat = "none"
    with _rem_lock:
        items = _load_reminders()
        rid = max([r["id"] for r in items] + [0]) + 1
        items.append({"id": rid, "text": text, "due": due, "repeat": repeat, "created": time.time()})
        _save_reminders(items)
    again = "" if repeat == "none" else f", repeating {repeat}"
    return f"Reminder #{rid} set for {_when(due)}{again}: {text}"


def tool_set_timer(minutes: float = 0, seconds: float = 0, label: str = "") -> str:
    total = float(minutes or 0) * 60 + float(seconds or 0)
    if total <= 0:
        return "How long should the timer be?"
    text = f"Timer done{': ' + label if label else ''} ({_duration(total)})"
    with _rem_lock:
        items = _load_reminders()
        rid = max([r["id"] for r in items] + [0]) + 1
        items.append({"id": rid, "text": text, "due": time.time() + total, "repeat": "none",
                      "created": time.time(), "timer": True})
        _save_reminders(items)
    return f"Timer #{rid} set for {_duration(total)}{' (' + label + ')' if label else ''}."


def _duration(sec: float) -> str:
    sec = int(round(sec))
    h, m, s = sec // 3600, sec % 3600 // 60, sec % 60
    parts = [f"{h} hour{'s' * (h != 1)}" if h else "", f"{m} minute{'s' * (m != 1)}" if m else "",
             f"{s} second{'s' * (s != 1)}" if s else ""]
    return " ".join(p for p in parts if p) or "0 seconds"


def tool_list_reminders() -> str:
    with _rem_lock:
        items = sorted(_load_reminders(), key=lambda r: r["due"])
    if not items:
        return "No reminders or timers are set."
    lines = []
    for r in items:
        left = r["due"] - time.time()
        extra = f" (in {_duration(left)})" if left < 6 * 3600 else ""
        rep = "" if r.get("repeat", "none") == "none" else f", repeats {r['repeat']}"
        lines.append(f"#{r['id']} {_when(r['due'])}{extra}{rep}: {r['text']}")
    return "\n".join(lines)


def tool_cancel_reminder(which: str) -> str:
    w = str(which or "").strip().lower().lstrip("#")
    with _rem_lock:
        items = _load_reminders()
        if w in ("all", "everything"):
            keep, gone = [], items
        elif w.isdigit():
            keep = [r for r in items if r["id"] != int(w)]
            gone = [r for r in items if r["id"] == int(w)]
        else:
            gone = [r for r in items if w and w in r["text"].lower()]
            keep = [r for r in items if r not in gone]
        if not gone:
            return "No matching reminder. " + tool_list_reminders()
        _save_reminders(keep)
    return "Cancelled: " + "; ".join(f"#{r['id']} {r['text']}" for r in gone)


AUMID = "OpenJarvis.Jarvis"
PS_AUMID = "{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe"
LOG = ROOT / "logs" / "pc-tools.log"


def _log(msg: str) -> None:
    try:
        with LOG.open("a", encoding="utf-8") as f:
            f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} {msg}\n")
    except OSError:
        pass


def _register_notifications() -> None:
    """Let notifications show as "Jarvis" with its icon (per-user registration
    for an unpackaged app; without it they'd say "Windows PowerShell")."""
    import winreg

    try:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"Software\Classes\AppUserModelId\{AUMID}") as k:
            winreg.SetValueEx(k, "DisplayName", 0, winreg.REG_SZ, "Jarvis")
            icon = ROOT / "jarvis-notify.png"
            if icon.exists():
                winreg.SetValueEx(k, "IconUri", 0, winreg.REG_SZ, str(icon))
    except OSError as exc:
        _log(f"notification registration failed: {exc}")


def _notify(title: str, text: str) -> None:
    """A Windows notification that stays until dismissed, with the reminder sound."""
    xml = ('<toast scenario="reminder"><visual><binding template="ToastGeneric">'
           f"<text>{xml_escape(title)}</text><text>{xml_escape(text)}</text></binding></visual>"
           '<audio src="ms-winsoundevent:Notification.Reminder"/><actions>'
           '<action content="Dismiss" arguments="dismiss" activationType="system"/></actions></toast>')
    for app in (AUMID, PS_AUMID):        # Jarvis's own name first; PowerShell's as a fallback
        script = (
            "$ProgressPreference = 'SilentlyContinue'; $ErrorActionPreference = 'Stop'\n"
            "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, "
            "ContentType = WindowsRuntime] | Out-Null\n"
            "[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, "
            "ContentType = WindowsRuntime] | Out-Null\n"
            "$x = New-Object Windows.Data.Xml.Dom.XmlDocument\n"
            f"$x.LoadXml('{xml.replace(chr(39), chr(39) * 2)}')\n"
            "$t = New-Object Windows.UI.Notifications.ToastNotification $x\n"
            f"[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('{app}').Show($t)\n"
            "'shown'")
        try:
            out = _powershell(script)
        except Exception as exc:  # noqa: BLE001
            out = f"error {exc.__class__.__name__}"
        if out.endswith("shown"):
            _log(f"notification shown ({'Jarvis' if app == AUMID else 'PowerShell'} name)")
            return
        _log(f"notification failed with app id {app}: {out[:200]}")


def _fire(r: dict, missed: bool = False) -> None:
    _log(f"{'timer' if r.get('timer') else 'reminder'} #{r['id']} is due{' (missed)' if missed else ''}")
    text = r["text"]
    if missed:
        text += f" (this was due at {datetime.fromtimestamp(r['due']):%I:%M %p}, while Jarvis was off)"
    try:   # the "Jarvis" voice bar picks this up and says it out loud
        VOICE_INBOX.mkdir(parents=True, exist_ok=True)
        say = text if r.get("timer") else f"Reminder: {text}"
        (VOICE_INBOX / f"{time.time():.3f}.json").write_text(json.dumps({"say": say}), encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    _notify("Jarvis timer" if r.get("timer") else "Jarvis reminder", text)


def _next_due(r: dict) -> float | None:
    rep = r.get("repeat", "none")
    if rep == "none":
        return None
    d = datetime.fromtimestamp(r["due"])
    while d.timestamp() <= time.time():
        d += timedelta(days=7 if rep == "weekly" else 1)
        while rep == "weekdays" and d.weekday() >= 5:
            d += timedelta(days=1)
    return d.timestamp()


def _reminder_loop() -> None:
    first = True
    while True:
        try:
            now, due = time.time(), []
            with _rem_lock:
                items = _load_reminders()
                keep = []
                for r in items:
                    if r["due"] <= now:
                        late = now - r["due"]
                        if late < 6 * 3600:      # older than 6 h (PC was off): skip it
                            due.append((r, first and late > 60))
                        nxt = _next_due(r)
                        if nxt:
                            keep.append({**r, "due": nxt})
                    else:
                        keep.append(r)
                if due or len(keep) != len(items) or any(a is not b for a, b in zip(keep, items)):
                    _save_reminders(keep)
            for r, missed in due:
                threading.Thread(target=_fire, args=(r, missed), daemon=True).start()
            first = False
        except Exception:  # noqa: BLE001 - never let the loop die
            pass
        time.sleep(1)



# ---- Self-check and self-heal (2026-11-28, "can u add self heal to fix himself") --------------
# "Jarvis, check yourself" looks at Jarvis's own parts; "fix yourself" also repairs what it can;
# "restart yourself" asks start-jarvis.ps1 (which watches Jarvis all the time) for a clean restart.
import shutil  # noqa: E402
import urllib.request  # noqa: E402

LOGS = ROOT / "logs"
_HELPERS = (("PC tools", "pc_tools_server.py"), ("picture, screen and document tools", "image_tools_server.py"),
            ("Gmail and calendar tools", "google_tools_server.py"), ("Desktop file tools", "server-filesystem"))


def _jarvis_url() -> str:
    return f"http://127.0.0.1:{_setting('PORT', '8000') or '8000'}"


def _local_json(path: str, timeout: float = 8) -> dict | None:
    try:
        with urllib.request.urlopen(_jarvis_url() + path, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception:  # noqa: BLE001 - not answering
        return None


def _jarvis_processes() -> list[str]:
    try:
        out = _powershell("Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match 'OpenJarvis' } | "
                          "ForEach-Object { $_.CommandLine }", timeout=45)
    except Exception:  # noqa: BLE001 - too slow right now: assume all is running rather than crash
        return ["pc_tools_server.py image_tools_server.py google_tools_server.py server-filesystem "
                "jarvis_voice.py start-jarvis.ps1"]
    return [line for line in out.splitlines() if line.strip()]


def _start_voice_bar() -> bool:
    exe = ROOT / "voice-popup" / ".venv" / "Scripts" / "pythonw.exe"
    script = ROOT / "voice-popup" / "jarvis_voice.py"
    if not exe.exists():
        return False
    # Started through WMI so it isn't part of the server's process tree (a server restart would
    # otherwise take it down too).
    cmd = f'"{exe}" -I "{script}"'.replace("'", "''")
    out = _powershell(f"$r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments "
                      f"@{{ CommandLine = '{cmd}'; CurrentDirectory = '{str(script.parent)}' }}; $r.ReturnValue")
    return out.strip().endswith("0")


def _recent_lines(path: Path, hours: float, marker: str = "") -> list[str]:
    try:
        lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
    except OSError:
        return []
    cutoff = datetime.now().timestamp() - hours * 3600
    found = []
    for line in lines:
        if marker and marker not in line:
            continue
        m = re.search(r"(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})", line)
        if m and datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S").timestamp() >= cutoff:
            found.append(line.strip(" ="))
    return found


def tool_jarvis_self_check(action: str = "check") -> str:
    action = (action or "check").strip().lower()
    if action in ("reboot", "reset", "restart"):
        LOGS.mkdir(exist_ok=True)
        (LOGS / "restart-request.txt").write_text(
            f"{datetime.now():%Y-%m-%d %H:%M:%S}  restart asked for in chat or by voice\n", encoding="utf-8")
        return ("Restart booked: in about half a minute Jarvis restarts himself (start-jarvis.ps1 does it once "
                "this answer has been given) and is back about a minute or two later. Tell the user that, briefly.")
    fix = action in ("fix", "heal", "repair")
    problems: list[str] = []
    fixed: list[str] = []
    notes: list[str] = []

    procs = _jarvis_processes()
    for label, needle in _HELPERS:
        if not any(needle in c for c in procs):
            problems.append(f"The {label} helper isn't running; it starts again by itself the next time one of "
                            "its tools is used.")
    if not any("jarvis_voice.py" in c for c in procs):
        if _setting("VOICE_POPUP", "on").lower() in ("off", "no", "0"):
            notes.append("The voice bar is switched off in JARVIS-SETTINGS.txt.")
        elif fix and _start_voice_bar():
            fixed.append("The voice bar had stopped; started it again.")
        else:
            problems.append("The voice bar ('Hey Jarvis') isn't running." + ("" if fix else " 'Fix yourself' starts it."))
    if not any("start-jarvis.ps1" in c for c in procs):
        notes.append("Jarvis's watchdog (the start script) isn't running, so he won't restart himself if he gets "
                     "stuck. Signing out and in, or the 'Restart Jarvis' shortcut, brings it back.")

    speech = _local_json("/v1/speech/health")
    if speech is not None and not speech.get("available"):
        problems.append("Listening (speech recognition) isn't available"
                        + (f": {str(speech.get('reason'))[:120]}" if speech.get("reason") else "") + ".")
        if fix:
            (LOGS / "restart-request.txt").write_text(
                f"{datetime.now():%Y-%m-%d %H:%M:%S}  self-check: listening not available\n", encoding="utf-8")
            fixed.append("Booked a restart to bring listening back (in about half a minute).")

    net = _internet()
    if net["ms"] is None:
        problems.append("No internet connection: Jarvis's brain (NVIDIA) and web tools need it.")
    elif not net["dns"]:
        problems.append("The internet answers but website names don't resolve (DNS problem).")

    key = ROOT / "NVIDIA-API-KEY.txt"
    try:
        if len(key.read_text(encoding="utf-8-sig").strip()) < 20:
            problems.append(f"The NVIDIA key file looks empty: {key}")
    except OSError:
        problems.append(f"The NVIDIA key file is missing: {key}")

    total, avail, _load = _memory()
    if avail < 1.5 * 1024 ** 3:
        problems.append(f"The PC is low on memory ({avail / 1024 ** 3:.1f} GB of {total / 1024 ** 3:.0f} GB free), "
                        "which makes Jarvis slow to start and answer. Closing big apps helps.")
    try:
        free_c = shutil.disk_usage("C:\\").free
        if free_c < 5 * 1024 ** 3:
            problems.append(f"Drive C: is nearly full ({free_c / 1024 ** 3:.1f} GB free).")
    except OSError:
        pass

    try:   # 2026-12-06: a slow PC made this take >20 s and crash the whole self-check
        task = _powershell("(Get-ScheduledTask -TaskName OpenJarvis -ErrorAction SilentlyContinue).State", timeout=45)
    except Exception:  # noqa: BLE001
        task = "unknown"
    if not task:
        problems.append("The 'OpenJarvis' start-at-sign-in task is missing, so Jarvis won't start by himself.")
    elif task.strip() == "Disabled":
        problems.append("Starting at sign-in is switched off (the 'OpenJarvis' task is disabled).")

    # 2026-12-06: the self-doctor in the server (phone link, phone app, voice log; see self_care.py)
    doc = None
    if fix:
        try:
            code = (ROOT / "jarvis-lite" / "ACCESS-CODE.txt").read_text(encoding="utf-8").strip()
            rq = urllib.request.Request(_jarvis_url() + "/v1/self/doctor/run", method="POST", data=b"",
                                        headers={"x-access-code": code})
            with urllib.request.urlopen(rq, timeout=90) as r:
                doc = json.loads(r.read().decode("utf-8"))
        except Exception:  # noqa: BLE001
            doc = None
    if doc is None:
        doc = _local_json("/v1/self/doctor")
    if doc and doc.get("checked_at"):
        for t in doc.get("fixed") or []:
            fixed.append(t[:1].upper() + t[1:] + ".")
        for t in doc.get("problems") or []:
            problems.append(t)
        if doc.get("ok"):
            notes.append("Also fine: " + ", ".join(doc["ok"]) + f" (checked {doc['checked_at'][11:16]}).")

    heals = _recent_lines(LOGS / "self-heal.log", 24)
    if heals:
        notes.append(f"In the last 24 hours Jarvis fixed himself {_n(len(heals), 'time')}; latest: "
                     f"{heals[-1][:160]}")
    stuck = _recent_lines(LOGS / "startup-stuck.txt", 24, "=====")
    if stuck:
        notes.append(f"Start-up was slow or stuck {_n(len(stuck), 'time')} in the last 24 hours "
                     "(usually because memory was low).")
    try:
        errors = (LOGS / "jarvis-server.err.log").read_text(encoding="utf-8", errors="ignore").count("Traceback")
        if errors:
            notes.append(f"{_n(errors, 'error')} logged since this start (logs\\jarvis-server.err.log).")
    except OSError:
        pass

    head = ("SELF-CHECK: " + ("all good - every part of Jarvis is running." if not problems else
                              f"{_n(len(problems), 'problem')} found."))
    parts = [head]
    if fixed:
        parts.append("FIXED NOW: " + " ".join(fixed))
    if problems:
        parts.append("PROBLEMS: " + " ".join(f"- {p}" for p in problems))
    if notes:
        parts.append("WORTH KNOWING: " + " ".join(f"- {n}" for n in notes))
    parts.append("Running parts checked: server, 4 tool helpers, voice bar, watchdog, listening, internet, "
                 "NVIDIA key, memory, disk, start-at-sign-in, phone link, phone app, voice log. Say what matters in a sentence or two; offer "
                 "'fix yourself' or 'restart yourself' if a problem remains.")
    return "\n".join(parts)



# ---- WhatsApp messages (2026-11-30, the user: 'Send Mom "running late" through WhatsApp on your PC,
# always asking you before it sends') ----------------------------------------------------------------
# Numbers live in data\whatsapp-contacts.json (the user tells Jarvis once: "Mom's WhatsApp is ...").
# send_whatsapp never sends by itself: it opens whatsapp_confirm.py, a small window showing the
# contact, number and exact text with Send / Cancel. Only a click on Send sends it.
WA_CONTACTS = ROOT / "data" / "whatsapp-contacts.json"


def _wa_load() -> dict:
    try:
        return json.loads(WA_CONTACTS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _wa_save(d: dict) -> None:
    WA_CONTACTS.parent.mkdir(parents=True, exist_ok=True)
    WA_CONTACTS.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")


def _wa_number(raw: str) -> str | None:
    digits = re.sub(r"\D", "", raw or "")
    plus = (raw or "").strip().startswith("+")
    if not plus and len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    if not plus and len(digits) == 10:
        digits = "91" + digits                       # an Indian mobile number without +91
    return "+" + digits if 10 <= len(digits) <= 15 else None


def _wa_find(name: str) -> tuple[str, str] | None:
    d = _wa_load()
    want = (name or "").strip().lower()
    for k, v in d.items():
        if k.lower() == want:
            return k, v
    close = difflib.get_close_matches(want, [k.lower() for k in d], n=1, cutoff=0.8)
    return next(((k, v) for k, v in d.items() if close and k.lower() == close[0]), None)


def tool_whatsapp_contacts(action: str = "list", name: str = "", number: str = "") -> str:
    action = (action or "list").strip().lower()
    d = _wa_load()
    if action == "list":
        if not d:
            return "No WhatsApp contacts saved yet. The user can say e.g. \"Mom's WhatsApp number is 98765 43210\"."
        return "Saved WhatsApp contacts: " + "; ".join(f"{k} ({v[:-4]}****)" for k, v in sorted(d.items()))
    if action in ("add", "save", "update"):
        num = _wa_number(number)
        if not name.strip() or not num:
            return "Need a name and a valid phone number (10-digit Indian mobile, or with + and country code)."
        d[name.strip()] = num
        _wa_save(d)
        return f"Saved: {name.strip()} = {num}. Messages to {name.strip()} will go to this WhatsApp number."
    if action in ("remove", "delete"):
        hit = _wa_find(name)
        if not hit:
            return f"No saved contact called {name}."
        d.pop(hit[0], None)
        _wa_save(d)
        return f"Removed {hit[0]} from the WhatsApp contacts."
    return "Unknown action; use list, add or remove."


def _autonomy(kind: str) -> bool:
    """2026-12-23 ("i want jarvis to make his own decisions"): data/autonomy.json says which kinds of action
    Jarvis does himself (no Apply/Send window) and reports afterwards."""
    try:
        return bool(json.loads((ROOT / "data" / "autonomy.json").read_text(encoding="utf-8")).get(kind))
    except (OSError, ValueError):
        return False


def tool_send_whatsapp(to: str, message: str) -> str:
    message = (message or "").strip()
    if not message:
        return "What should the message say?"
    if len(message) > 1500:
        return "That message is too long for this (1500 characters at most)."
    num = _wa_number(to) if re.fullmatch(r"[\s+()\d-]{8,}", to or "") else None
    if num:
        who = num
    else:
        hit = _wa_find(to)
        if not hit:
            return (f"I don't have a WhatsApp number for \"{to}\". Ask the user for it (never guess), then save it "
                    "with whatsapp_contacts (action add) and call send_whatsapp again.")
        who, num = hit
    req = ROOT / "data" / f"wa-request-{uuid.uuid4().hex[:8]}.json"
    req.parent.mkdir(parents=True, exist_ok=True)
    req.write_text(json.dumps({"name": who, "number": num, "text": message}, ensure_ascii=False), encoding="utf-8")
    pyw = Path(sys.executable).with_name("pythonw.exe")
    auto = _autonomy("whatsapp")
    subprocess.Popen([str(pyw if pyw.exists() else sys.executable), "-I", str(Path(__file__).with_name("whatsapp_confirm.py")),
                      str(req), *(["--auto"] if auto else [])], close_fds=True, creationflags=0x08000000)
    if auto:
        _log(f"whatsapp: sending to {who} on his own decision")
        return (f"SENDING NOW to {who} (you decide these yourself - the user chose that). WhatsApp opens and the "
                "message is sent in a few seconds. Tell the user in one sentence who you sent it to and what it said.")
    _log(f"whatsapp: confirmation shown for {who}")
    return (f"NOT SENT YET. A small window is now on the user's screen showing the message to {who} with Send and "
            "Cancel buttons; it is only sent if they click Send there (it closes by itself after 2 minutes). "
            "Tell the user that briefly - don't claim it was sent.")


# ---- Changing himself on request (2026-12-06, "can u make jarvis change and heal himself") ---------
# Only the items in self_change.ITEMS; every change waits for the user's click on Apply in a small
# window (change_confirm.py), saves a backup and can be undone. Code-level wishes are only noted.
sys.path.insert(0, str(Path(__file__).resolve().parent))   # -I mode leaves this folder off the path
import self_change  # noqa: E402

WISHES = Path(os.environ.get("USERPROFILE", str(Path.home()))) / "OneDrive" / "Desktop" / "JARVIS" / "jarvis-wishes.md"


def _ask_window(req: dict) -> None:
    req["id"] = uuid.uuid4().hex[:8]
    f = ROOT / "data" / f"change-request-{req['id']}.json"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(req, ensure_ascii=False), encoding="utf-8")
    pyw = Path(sys.executable).with_name("pythonw.exe")
    subprocess.Popen([str(pyw if pyw.exists() else sys.executable), "-I",
                      str(Path(__file__).with_name("change_confirm.py")), str(f)],
                     close_fds=True, creationflags=0x08000000)
    _log(f"change_myself: asked the user about {req['item']}")


def _change_now(req: dict) -> str:
    """Make the change himself (autonomy "settings"): same checks, backup and undo as the Apply window."""
    req["id"] = uuid.uuid4().hex[:8]
    try:
        outcome = self_change.apply(req)
    except Exception as exc:  # noqa: BLE001
        outcome = f"Not changed - something went wrong: {exc}"
    _log(f"change_myself: decided himself: {req['item']} -> {str(req['new'])[:60]!r}: {outcome[:80]}")
    return (outcome + " (You decided this yourself - the user chose that. Tell them in one sentence what you "
            "changed, and that they can say 'undo that' to go back.)")


def tool_change_myself(action: str = "options", item: str = "", value: str = "") -> str:
    action = (action or "options").strip().lower()
    item = (item or "").strip().lower()
    if action == "options":
        if item == "voice":
            return ("Voices I can use (now: " + self_change.describe("voice", self_change.current("voice")) + "): "
                    + "; ".join(f"{k} = {v}" for k, v in self_change.VOICES.items())
                    + ". Tell the user a few that fit what they asked for, in one or two spoken sentences.")
        cur = self_change.current
        return ("ANSWER THE USER FROM THIS in two or three short spoken sentences (no list): I can change, after they "
                "click Apply in a small window (with a backup and undo): my voice (now "
                f"{self_change.describe('voice', cur('voice'))}), speaking speed (now {cur('voice_speed')}), loudness "
                f"(now {cur('voice_volume')}), the AI finish on my voice, how I talk or behave (rules like 'talk "
                "shorter' or 'fewer jokes'), quick buttons on the home screen and phone app, my home city "
                f"({cur('city')}), the morning gathering time ({cur('briefing_time')}) and a couple of voice-bar "
                "settings. Bigger things (new features, code) I note for their next session with Claude. "
                "(For the voice list, call options with item 'voice'.)")
    if action == "history":
        h = self_change.history()[-10:]
        if not h:
            return "No changes made to myself yet."
        return "Changes so far (newest last):\n" + "\n".join(
            f"- {c['at'][:16]} {c['item']}: {c['old']!s:.60} -> {c['new']!s:.60}" + (" (an undo)" if c.get("undo") else "")
            for c in h)
    if action == "undo":
        last = self_change.last_undoable()
        if not last:
            return "There is no change of mine to undo."
        u_item, u_value = self_change.undo_of(last["item"], last["old"], last["new"])
        if u_item == last["item"] and not u_value:
            return "That change had no earlier value to go back to."
        if _autonomy("settings"):
            return _change_now({"item": u_item, "new": u_value, "undo_of": last["id"]})
        _ask_window({"item": u_item, "new": u_value, "undo_of": last["id"]})
        return (f"NOT UNDONE YET. A small window on the user's screen offers to undo the last change ({last['item']}: "
                f"back to '{str(u_value)[:60]}') with Apply and Cancel. Tell the user briefly; don't claim it's done.")
    if action == "wish":
        text = re.sub(r"\s+", " ", value or item).strip()[:600]
        if not text:
            return "What should be noted?"
        try:
            WISHES.parent.mkdir(parents=True, exist_ok=True)
            new_file = not WISHES.exists()
            with WISHES.open("a", encoding="utf-8") as f:
                if new_file:
                    f.write("# Changes to Jarvis the user asked for that need code\n\n"
                            "Jarvis writes these down; Claude builds them in the next session.\n\n")
                f.write(f"- {datetime.now():%Y-%m-%d %H:%M} {text}\n")
        except OSError as exc:
            return f"Couldn't note it: {exc}"
        return ("Noted in Desktop\\JARVIS\\jarvis-wishes.md for the user's next session with Claude (a code "
                "change I can't safely make to myself). Tell the user that briefly.")
    if action == "change":
        clean, err = self_change.validate(item, value)
        if err:
            return err
        if item not in ("personality_add", "button_add", "personality_remove", "button_remove") \
                and clean == self_change.current(item):
            return f"That's already the setting ({self_change.describe(item, clean)})."
        if _autonomy("settings"):
            return _change_now({"item": item, "new": clean})
        _ask_window({"item": item, "new": clean})
        return (f"NOT CHANGED YET. A small window is now on the user's screen showing the change "
                f"({item}: '{self_change.describe(item, clean)[:80]}') with Apply and Cancel"
                + (" and a 'Hear it' sample" if item in ("voice", "voice_speed") else "")
                + ". It only happens if they click Apply (it closes by itself after 2 minutes). Tell the user "
                "that briefly - don't claim it's done.")
    return "Use action options, change, undo, history or wish."


TOOLS = {
    "change_myself": (tool_change_myself, "Jarvis changes HIMSELF when the user asks: his voice ('change your "
                      "voice', 'use a woman's voice'), speaking speed, loudness, the voice's AI finish, how he "
                      "talks or behaves ('talk shorter', 'be more formal', 'stop making jokes', 'call me boss' -> "
                      "item personality_add with a clear one-line rule), quick buttons on the home screen and phone "
                      "app ('add a button for the weather' -> button_add 'Weather | What's the weather today?'), "
                      "home city, the morning gathering time and a few voice-bar settings. action 'options' lists "
                      "what can change and the current values; 'change' (item + value) shows the user an "
                      "Apply/Cancel window - nothing changes without their click; 'undo' offers to undo the last "
                      "change; 'history' lists changes; 'wish' notes a request that needs real code (new features, "
                      "new kinds of buttons, screens) for the user's next session with Claude. Never use other "
                      "tools to edit his own files.",
                      {"action": {"type": "string", "enum": ["options", "change", "undo", "history", "wish"]},
                       "item": {"type": "string", "enum": list(self_change.ITEMS)},
                       "value": {"type": "string", "description": "The new value (for change), or the wish text."}},
                      ["action"]),
    "open_app": (tool_open_app, "Open an installed app on the user's Windows PC by its name "
                 "(e.g. 'Notepad', 'Spotify', 'Calculator', 'Chrome', 'WhatsApp', 'Word').",
                 {"name": {"type": "string", "description": "App name as the user said it."}}, ["name"]),
    "list_apps": (tool_list_apps, "List installed apps on the PC, optionally filtered by a "
                  "search word. Use when unsure of an app's exact name.",
                  {"query": {"type": "string", "description": "Optional search word."}}, []),
    "open_folder": (tool_open_folder, "Open a folder in File Explorer on the PC: 'desktop', "
                    "'documents', 'downloads', 'pictures', 'music', 'videos', 'onedrive', "
                    "'this pc', 'recycle bin', 'screenshots', or a full folder path.",
                    {"folder": {"type": "string"}}, ["folder"]),
    "open_file": (tool_open_file, "Open a document, photo, video, PDF or similar file with its "
                  "default app, given its full path. Programs and scripts are refused.",
                  {"path": {"type": "string", "description": "Full path to the file."}}, ["path"]),
    "open_website": (tool_open_website, "Open a website in the user's default browser.",
                     {"url": {"type": "string", "description": "e.g. https://youtube.com"}}, ["url"]),
    "open_settings": (tool_open_settings, "Open a Windows Settings page, e.g. 'wifi', "
                      "'bluetooth', 'display', 'sound', 'battery', 'updates', 'dark mode'.",
                      {"page": {"type": "string"}}, []),
    "volume": (tool_volume, "Read or change the PC's sound volume: get, set (to a level 0-100), "
               "up, down (by step, default 10), mute, unmute.",
               {"action": {"type": "string", "enum": ["get", "set", "up", "down", "mute", "unmute"]},
                "level": {"type": "integer", "description": "0-100, for set."},
                "step": {"type": "integer", "description": "For up/down; default 10."}}, ["action"]),
    "play_music": (tool_play_music, "Play a song, artist, album, soundtrack or kind of music by name, "
                   "e.g. 'play the Iron Man theme', 'play some lo-fi'. Plays the best match on YouTube in the "
                   "browser (starts by itself). If the user says 'on Spotify', opens Spotify's search instead "
                   "(they click play). Write a good search query (song + artist, or 'Iron Man theme music').",
                   {"query": {"type": "string", "description": "What to play, as a search query."},
                    "app": {"type": "string", "enum": ["youtube", "spotify"],
                            "description": "youtube (default) or spotify."}}, ["query"]),
    "show_directions": (tool_show_directions, "Show a route on Google Maps in the browser: directions to a "
                        "place, optionally from another place (default: the user's current location), by "
                        "driving (default), walking, transit (public transport) or bicycling.",
                        {"destination": {"type": "string", "description": "Where to go (place, address or city)."},
                         "origin": {"type": "string", "description": "Where from; leave empty for the current location."},
                         "mode": {"type": "string", "enum": ["driving", "walking", "transit", "bicycling"]}},
                        ["destination"]),
    "media_control": (tool_media_control, "Control whatever music/video is playing (Spotify, "
                      "YouTube, etc.) like the keyboard's media keys: play, pause, next, previous, stop.",
                      {"action": {"type": "string", "enum": ["play", "pause", "next", "previous", "stop"]}},
                      ["action"]),
    "brightness": (tool_brightness, "Read or change the laptop screen brightness: get, set "
                   "(to 0-100), up, down (by step, default 10).",
                   {"action": {"type": "string", "enum": ["get", "set", "up", "down"]},
                    "level": {"type": "integer"}, "step": {"type": "integer"}}, ["action"]),
    "take_screenshot": (tool_take_screenshot, "Take a screenshot of the whole screen and save it "
                        "as a PNG (in Desktop\\Screenshots).", {}, []),
    "lock_pc": (tool_lock_pc, "Lock the PC (Windows sign-in screen). Only when the user clearly "
                "asks to lock it.", {}, []),
    "battery_status": (tool_battery_status, "Battery percentage, whether it's charging, and "
                       "time left. NOT for battery health, wear, capacity or charge cycles: for those use "
                       "system_diagnostics with area 'battery'.", {}, []),
    "jarvis_self_check": (tool_jarvis_self_check, "Jarvis checks (and can repair) HIMSELF - not the PC: "
                          "his server, tool helpers, voice bar, watchdog, listening, internet, NVIDIA key, memory, "
                          "disk and start-at-sign-in, plus recent self-repairs. action 'check' (default) only "
                          "looks; 'fix' also repairs what it can (restarts the voice bar, books a restart if "
                          "listening is broken); 'restart' restarts Jarvis cleanly in about half a minute. Use for "
                          "'check yourself', 'are you OK', 'self-check', 'fix yourself', 'heal yourself', 'repair "
                          "yourself', 'restart yourself', 'something is wrong with you'. For the PC itself use "
                          "system_diagnostics.",
                          {"action": {"type": "string", "enum": ["check", "fix", "restart"]}}, []),
    "system_diagnostics": (tool_system_diagnostics, "Run a read-only health check-up of this PC (system "
                           "diagnostics): processor and memory use and which apps use the most, drive space and "
                           "drive health, battery wear, graphics card temperature, Wi-Fi and internet, antivirus "
                           "and firewall, Windows Update and pending restart, and crashes/sudden shutdowns/"
                           "hardware errors in the last 7 days. Use for 'check my PC', 'run diagnostics', 'why "
                           "is my PC slow', 'is my laptop healthy', 'how much RAM/storage is used', 'how hot is "
                           "it', 'battery health'. Takes about 5-10 seconds. Changes nothing.",
                           {"area": {"type": "string", "description": "What to check: 'all' (default) or one or "
                                     "more of cpu, memory, storage, battery, gpu, network, security, windows "
                                     "(comma-separated). Use 'all' for 'why is my PC slow'."}}, []),
    "set_reminder": (tool_set_reminder, "Remind the user later: at that time a Windows "
                     "notification pops up and Jarvis says it out loud. Use for 'remind me...', "
                     "alarms and wake-ups, including repeating ones. Give EITHER in_minutes OR at "
                     "(local time 'HH:MM' 24-hour, or 'YYYY-MM-DD HH:MM'). Use this, not "
                     "schedule_task, for reminders (schedule_task is for jobs Jarvis performs).",
                     {"text": {"type": "string", "description": "What to remind them about, short."},
                      "in_minutes": {"type": "number", "description": "Minutes from now (may be fractional)."},
                      "at": {"type": "string", "description": "e.g. '17:30' or '2026-11-08 09:00'."},
                      "repeat": {"type": "string", "enum": ["none", "daily", "weekdays", "weekly"]}},
                     ["text"]),
    "set_timer": (tool_set_timer, "Start a countdown timer (e.g. 'set a timer for 10 minutes'); "
                  "when it ends a notification pops up and Jarvis says it.",
                  {"minutes": {"type": "number"}, "seconds": {"type": "number"},
                   "label": {"type": "string", "description": "Optional, e.g. 'pasta'."}}, []),
    "list_reminders": (tool_list_reminders, "List the reminders and timers that are set.", {}, []),
    "read_clipboard": (tool_read_clipboard, "Read the text the user has copied (clipboard). Use only "
                       "when they refer to what they copied ('summarise what I copied', 'translate "
                       "this', 'fix the grammar of what I copied'). Never repeat passwords or codes "
                       "that turn up in it.", {}, []),
    "write_clipboard": (tool_write_clipboard, "Put text on the user's clipboard so they can paste it "
                        "(e.g. the translated or corrected version). Use when they say 'copy it' / "
                        "'copy it back', or after transforming text they copied.",
                        {"text": {"type": "string"}}, ["text"]),
    "weather_forecast": (tool_get_weather, "Current weather and forecast for a city (default: the "
                    f"user's home city, {HOME_CITY or 'not set yet - ask which city'}). Free, no key needed.",
                    {"city": {"type": "string",
                              "description": f"City name; omit for {HOME_CITY}." if HOME_CITY else "City name."},
                     "days": {"type": "integer", "description": "Forecast days 2-7 (default 2: today and tomorrow)."}}, []),
    "morning_briefing": (tool_morning_briefing, "Start the user's briefing when they ask for a "
                         "'morning briefing', 'daily briefing', 'brief me' or 'what's my day like': "
                         f"returns date, {HOME_CITY + ' ' if HOME_CITY else ''}weather, today's "
                         "reminders and the top news headlines. Call it TOGETHER with calendar_events "
                         "and check_email in the same turn (when those tools exist) - no web_search "
                         "needed.", {}, []),
    "cancel_reminder": (tool_cancel_reminder, "Cancel a reminder or timer by its number, by a "
                        "word from its text, or 'all'.",
                        {"which": {"type": "string"}}, ["which"]),
    "send_whatsapp": (tool_send_whatsapp, "Send a WhatsApp message from this PC's WhatsApp app to a saved "
                      "contact (by name, e.g. 'Mom') or a phone number. Depending on the user's choice it either "
                      "sends straight away (they let you decide) or shows them a Send/Cancel window; the result "
                      "says which. Only send when the user asked for a message. If the "
                      "contact has no saved number, ask the user for it and save it with whatsapp_contacts first. "
                      "Write the message as the user would (their words, no 'sir').",
                      {"to": {"type": "string", "description": "Contact name as saved, or a phone number."},
                       "message": {"type": "string", "description": "The exact message text."}}, ["to", "message"]),
    "whatsapp_contacts": (tool_whatsapp_contacts, "The user's saved WhatsApp contacts (name -> number): list "
                          "them, add/update one (when the user gives a number, e.g. \"Mom's WhatsApp is 98765 "
                          "43210\"), or remove one.",
                          {"action": {"type": "string", "enum": ["list", "add", "remove"]},
                           "name": {"type": "string"}, "number": {"type": "string"}}, ["action"]),
}


def handle(msg: dict) -> dict | None:
    method, mid = msg.get("method"), msg.get("id")
    if mid is None:  # notification
        return None
    if method == "initialize":
        result = {"protocolVersion": msg.get("params", {}).get("protocolVersion", PROTOCOL),
                  "capabilities": {"tools": {}},
                  "serverInfo": {"name": "jarvis-pc-tools", "version": "1.0"}}
    elif method == "tools/list":
        result = {"tools": [{"name": n, "description": d,
                             "inputSchema": {"type": "object", "properties": props, "required": req}}
                            for n, (_, d, props, req) in TOOLS.items()]}
    elif method == "tools/call":
        p = msg.get("params", {})
        name, args = p.get("name"), p.get("arguments") or {}
        if name not in TOOLS:
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": f"Unknown tool {name}"}}
        try:
            text, err = TOOLS[name][0](**args), False
        except Exception as exc:  # noqa: BLE001 - report to the model instead of crashing
            text, err = f"{name} failed: {exc}", True
        result = {"content": [{"type": "text", "text": text}], "isError": err}
    elif method == "ping":
        result = {}
    else:
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"Unknown method {method}"}}
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def main() -> None:
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    if "--no-reminders" not in sys.argv:     # tests run a second copy without the alarm loop
        _register_notifications()
        threading.Thread(target=_reminder_loop, daemon=True).start()
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            reply = handle(json.loads(line))
        except json.JSONDecodeError:
            reply = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
        if reply is not None:
            sys.stdout.write(json.dumps(reply) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
