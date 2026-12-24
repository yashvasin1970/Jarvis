"""Jarvis changing himself on request (2026-12-06, the user: "can u make jarvis change and heal himself").

Only the things listed in ITEMS can change - his voice, how he talks, a few settings and the
quick buttons - never his code or security settings. Every change:
  1. is shown to the user in a small window (change_confirm.py) and only happens on "Apply";
  2. saves a backup of the file first (OpenJarvis\\backups\\self-change\\);
  3. is written to data\\self-changes.json, so "undo that" can put the old value back.
Code-level wishes ("add a feature") are only written down for the user's next session with Claude.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import time
import uuid
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HOME = Path.home() / ".openjarvis"
SETTINGS = ROOT / "JARVIS-SETTINGS.txt"
CONFIG = HOME / "config.toml"
SOUL = HOME / "SOUL.md"
BUTTONS = ROOT / "data" / "quick-buttons.json"
HISTORY = ROOT / "data" / "self-changes.json"
BACKUPS = ROOT / "backups" / "self-change"
LOGS = ROOT / "logs"
SOUL_HEAD = "## Changes the user asked for"
_NO_WINDOW = 0x08000000

VOICES = {
    "bm_george,bm_lewis": "George and Lewis blended (British men - his usual voice)",
    "bm_george": "George (British man, deep)", "bm_lewis": "Lewis (British man)",
    "bm_daniel": "Daniel (British man)", "bm_fable": "Fable (British man, storyteller)",
    "bf_emma": "Emma (British woman)", "bf_isabella": "Isabella (British woman)",
    "bf_alice": "Alice (British woman)", "bf_lily": "Lily (British woman)",
    "am_michael": "Michael (American man)", "am_adam": "Adam (American man)",
    "am_eric": "Eric (American man)", "am_onyx": "Onyx (American man, deep)",
    "am_fenrir": "Fenrir (American man)", "am_liam": "Liam (American man)",
    "af_heart": "Heart (American woman)", "af_bella": "Bella (American woman)",
    "af_nicole": "Nicole (American woman, soft)", "af_sarah": "Sarah (American woman)",
}

# item -> (what it is, where it lives, what restarts to use it)
ITEMS = {
    "voice": ("his speaking voice", "config", "server"),
    "voice_speed": ("how fast he speaks (0.7 slow - 1.0 normal - 1.3 fast)", "config", "server"),
    "voice_volume": ("how loud his voice is: normal, loud or louder", "VOICE_VOLUME", "server"),
    "voice_polish": ("the subtle 'AI assistant' finish on his voice: on or off", "VOICE_POLISH", "server"),
    "voice_ack": ("after how many seconds the voice bar says 'One moment, sir' (0 = never, up to 30)",
                  "VOICE_ACK", "voicebar"),
    "popup_hotkey": ("Ctrl+Shift opens the voice pop-up: on or off", "POPUP_HOTKEY", "voicebar"),
    "city": ("the home city for weather and the morning briefing", "CITY", "server"),
    "voice_words": ("words he should hear and spell right (a short sentence of names)", "VOICE_WORDS", "server"),
    "briefing_time": ("when the command center gathers the day each morning (HH:MM, 24-hour)",
                      "COMMAND_SCOUT_AT", ""),
    "personality_add": ("a new rule for how he talks or behaves (e.g. 'Keep answers to two sentences')", "soul", ""),
    "personality_remove": ("remove one of the rules the user added (its number or words)", "soul", ""),
    "button_add": ("a quick button on the chat home screen and the phone app: 'Label | message it sends'",
                   "buttons", ""),
    "button_remove": ("remove a quick button (its label)", "buttons", ""),
}


# ---- reading the current values -------------------------------------------------------------------
def _read(p: Path) -> str:
    try:
        return p.read_text(encoding="utf-8-sig")
    except OSError:
        return ""


def setting(name: str, default: str = "") -> str:
    for line in _read(SETTINGS).splitlines():
        k, sep, v = line.partition("=")
        if sep and not k.strip().startswith("#") and k.strip() == name and v.strip():
            return v.strip()
    return default


def _config_value(key: str) -> str:
    m = re.search(r"(?ms)^\[speech\]\s*$(.*?)(?=^\[|\Z)", _read(CONFIG))
    if m:
        k = re.search(rf'(?m)^{key}\s*=\s*"?([^"\n#]*)"?', m.group(1))
        if k:
            return k.group(1).strip()
    return ""


def soul_rules() -> list[str]:
    text = _read(SOUL)
    if SOUL_HEAD not in text:
        return []
    part = text.split(SOUL_HEAD, 1)[1]
    part = re.split(r"(?m)^## ", part, maxsplit=1)[0]
    return [ln[2:].strip() for ln in part.splitlines() if ln.startswith("- ")]


def buttons() -> list[dict]:
    try:
        b = json.loads(_read(BUTTONS) or "[]")
        return [x for x in b if isinstance(x, dict) and x.get("label")]
    except ValueError:
        return []


def current(item: str) -> str:
    where = ITEMS[item][1]
    if item == "voice":
        return _config_value("voice_id")
    if item == "voice_speed":
        return _config_value("voice_speed")
    if where == "soul":
        rules = soul_rules()
        return "; ".join(f"{i + 1}. {r}" for i, r in enumerate(rules)) or "(none yet)"
    if where == "buttons":
        return ", ".join(b["label"] for b in buttons()) or "(none yet)"
    defaults = {"VOICE_VOLUME": "loud", "VOICE_POLISH": "on", "VOICE_ACK": "4", "POPUP_HOTKEY": "on",
                "COMMAND_SCOUT_AT": "07:00"}
    return setting(where, defaults.get(where, ""))


# ---- checking a requested change -----------------------------------------------------------------
def validate(item: str, value: str) -> tuple[str, str]:
    """-> (clean value, error). Exactly one is non-empty."""
    v = re.sub(r"[\r\n\t]+", " ", str(value or "")).strip()
    if item not in ITEMS:
        return "", f"I can't change '{item}' myself. I can change: {', '.join(ITEMS)}."
    if not v:
        return "", "What should it change to?"
    if item == "voice":
        key = v.lower().replace(" ", "")
        if key in VOICES:
            return key, ""
        for vid, desc in VOICES.items():           # "Emma", "Daniel"
            if desc.lower().startswith(v.lower()) or vid.split("_")[-1] == v.lower():
                return vid, ""
        return "", "That voice isn't one I have. Voices: " + "; ".join(f"{k} = {d}" for k, d in VOICES.items())
    if item == "voice_speed":
        try:
            f = float(v)
        except ValueError:
            return "", "Speed is a number from 0.7 (slow) to 1.3 (fast); now " + current(item)
        if not 0.7 <= f <= 1.3:
            return "", "Speed must be between 0.7 and 1.3."
        return f"{f:.2f}".rstrip("0").rstrip("."), ""
    if item == "voice_volume":
        return (v.lower(), "") if v.lower() in ("normal", "loud", "louder") else ("", "Volume is normal, loud or louder.")
    if item in ("voice_polish", "popup_hotkey"):
        return (v.lower(), "") if v.lower() in ("on", "off") else ("", "That one is on or off.")
    if item == "voice_ack":
        return (str(int(v)), "") if v.isdigit() and int(v) <= 30 else ("", "A whole number of seconds, 0 to 30.")
    if item == "city":
        return (v, "") if re.fullmatch(r"[\w .,'-]{2,40}", v) else ("", "Just the city name, please.")
    if item == "voice_words":
        return (v[:200], "") if len(v) >= 2 else ("", "Which words?")
    if item == "briefing_time":
        m = re.fullmatch(r"(\d{1,2})[:.](\d{2})", v)
        if m and int(m.group(1)) < 24 and int(m.group(2)) < 60:
            return f"{int(m.group(1)):02d}:{m.group(2)}", ""
        return "", "A time like 07:30 (24-hour)."
    if item == "personality_add":
        if len(v) > 300:
            return "", "Keep the rule under 300 characters."
        return v.lstrip("-# ").strip(), ""
    if item == "personality_remove":
        rules = soul_rules()
        if not rules:
            return "", "There are no rules the user added yet."
        if v.isdigit() and 1 <= int(v) <= len(rules):
            return rules[int(v) - 1], ""
        hits = [r for r in rules if v.lower() in r.lower()]
        if len(hits) == 1:
            return hits[0], ""
        return "", "Which one? " + "; ".join(f"{i + 1}. {r}" for i, r in enumerate(rules))
    if item == "button_add":
        label, sep, msg = v.partition("|")
        label, msg = label.strip(), msg.strip()
        if not sep or not label or not msg:
            return "", "Give it as 'Label | what the button asks', e.g. 'Weather | What's the weather today?'"
        if len(label) > 24 or len(msg) > 300:
            return "", "The label must be 24 characters or fewer, the message 300."
        if any(b["label"].lower() == label.lower() for b in buttons()):
            return "", f"There's already a button called '{label}'."
        if len(buttons()) >= 12:
            return "", "There are 12 buttons already; remove one first."
        return f"{label} | {msg}", ""
    if item == "button_remove":
        for b in buttons():
            if b["label"].lower() == v.lower():
                return b["label"], ""
        return "", "No button by that name. Buttons: " + (", ".join(b["label"] for b in buttons()) or "none")
    return "", "Not supported."


def describe(item: str, value: str) -> str:
    if item == "voice":
        return VOICES.get(value, value)
    return value


def undo_of(item: str, old: str, new: str) -> tuple[str, str]:
    """The change that puts things back."""
    if item == "personality_add":
        return "personality_remove", new
    if item == "personality_remove":
        return "personality_add", new
    if item == "button_add":
        return "button_remove", new.split("|", 1)[0].strip()
    if item == "button_remove":
        return "button_add", old
    return item, old


# ---- applying ------------------------------------------------------------------------------------
def _backup(p: Path) -> None:
    if not p.exists():
        return
    BACKUPS.mkdir(parents=True, exist_ok=True)
    shutil.copy2(p, BACKUPS / f"{datetime.now():%Y%m%d-%H%M%S-%f}-{p.name}")
    old = sorted(BACKUPS.glob("*"), key=lambda x: x.stat().st_mtime)
    for x in old[:-40]:                                 # keep the last 40
        try:
            x.unlink()
        except OSError:
            pass


def _set_setting(name: str, value: str) -> None:
    lines = _read(SETTINGS).splitlines()
    for i, line in enumerate(lines):
        k, sep, _ = line.partition("=")
        if sep and not k.strip().startswith("#") and k.strip() == name:
            lines[i] = f"{name}={value}"
            break
    else:
        lines.append(f"{name}={value}")
    SETTINGS.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _set_config(key: str, value: str) -> None:
    text = _read(CONFIG)
    m = re.search(r"(?ms)^\[speech\]\s*$(.*?)(?=^\[|\Z)", text)
    if not m:
        raise RuntimeError("config.toml has no [speech] section")
    body = m.group(1)
    shown = f'"{value}"' if key == "voice_id" else value
    if re.search(rf"(?m)^{key}\s*=", body):
        body = re.sub(rf"(?m)^{key}\s*=.*$", f"{key} = {shown}", body, count=1)
    else:
        body = body.rstrip("\n") + f"\n{key} = {shown}\n\n"
    CONFIG.write_text(text[:m.start(1)] + body + text[m.end(1):], encoding="utf-8")


def _set_soul(add: str = "", remove: str = "") -> None:
    text = _read(SOUL).rstrip("\n")
    rules = soul_rules()
    if add:
        rules.append(add)
    if remove:
        rules = [r for r in rules if r != remove]
    if SOUL_HEAD in text:
        before, after = text.split(SOUL_HEAD, 1)
        rest = re.split(r"(?m)^(?=## )", after, maxsplit=1)
        tail = rest[1] if len(rest) > 1 else ""
        text = before.rstrip("\n")
        if tail:
            text += "\n\n" + tail.rstrip("\n")
    if rules:
        text += (f"\n\n{SOUL_HEAD} (follow these; they win over the style above)\n"
                 + "\n".join(f"- {r}" for r in rules))
    SOUL.write_text(text + "\n", encoding="utf-8")


def _set_buttons(add: str = "", remove: str = "") -> None:
    items = buttons()
    if add:
        label, _, msg = add.partition("|")
        items.append({"label": label.strip(), "message": msg.strip()})
    if remove:
        items = [b for b in items if b["label"].lower() != remove.lower()]
    BUTTONS.parent.mkdir(parents=True, exist_ok=True)
    BUTTONS.write_text(json.dumps(items, indent=1, ensure_ascii=False), encoding="utf-8")


def _ps(script: str, timeout: int = 30) -> str:
    try:
        r = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                           capture_output=True, text=True, timeout=timeout, creationflags=_NO_WINDOW)
        return (r.stdout or "").strip()
    except Exception:  # noqa: BLE001
        return ""


def restart_voice_bar() -> None:
    _ps("Get-CimInstance Win32_Process -Filter \"Name='pythonw.exe'\" | Where-Object { $_.CommandLine -match "
        "'jarvis_voice\\.py' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }")
    time.sleep(1.5)
    exe = ROOT / "voice-popup" / ".venv" / "Scripts" / "pythonw.exe"
    script = ROOT / "voice-popup" / "jarvis_voice.py"
    cmd = f'"{exe}" -I "{script}"'.replace("'", "''")
    _ps(f"Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{{ CommandLine = '{cmd}'; "
        f"CurrentDirectory = '{script.parent}' }} | Out-Null")


def book_restart(why: str) -> None:
    LOGS.mkdir(exist_ok=True)
    (LOGS / "restart-request.txt").write_text(f"{datetime.now():%Y-%m-%d %H:%M:%S}  {why}\n", encoding="utf-8")


def history() -> list[dict]:
    try:
        h = json.loads(_read(HISTORY) or "[]")
        return h if isinstance(h, list) else []
    except ValueError:
        return []


def apply(req: dict) -> str:
    """Make the change the user just approved. Returns what happened (one sentence)."""
    item, new = req["item"], req["new"]
    where, needs = ITEMS[item][1], ITEMS[item][2]
    value, err = validate(item, new)               # check again: things may have changed meanwhile
    if err:
        return "Not changed: " + err
    old = current(item)
    if item in ("voice", "voice_speed"):
        _backup(CONFIG)
        _set_config("voice_id" if item == "voice" else "voice_speed", value)
    elif where == "soul":
        _backup(SOUL)
        _set_soul(add=value) if item == "personality_add" else _set_soul(remove=value)
    elif where == "buttons":
        _backup(BUTTONS)
        if item == "button_remove":
            b = next((x for x in buttons() if x["label"].lower() == value.lower()), None)
            old = f"{b['label']} | {b['message']}" if b else value
            _set_buttons(remove=value)
        else:
            _set_buttons(add=value)
    else:
        _backup(SETTINGS)
        _set_setting(where, value)
    h = history()
    h.append({"id": req.get("id") or uuid.uuid4().hex[:8], "at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
              "item": item, "old": old, "new": value, "undo": req.get("undo_of") or "",
              "restart": needs})
    HISTORY.parent.mkdir(parents=True, exist_ok=True)
    HISTORY.write_text(json.dumps(h[-60:], indent=1, ensure_ascii=False), encoding="utf-8")
    try:
        with (LOGS / "self-change.log").open("a", encoding="utf-8") as f:
            f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} {item}: {old!r} -> {value!r}\n")
    except OSError:
        pass
    if needs == "server":
        book_restart(f"to use a change the user approved: {item}")
        return "Done - backup saved. Jarvis restarts in about half a minute to use it."
    if needs == "voicebar":
        restart_voice_bar()
        return "Done - backup saved. The voice bar restarted to use it."
    return "Done - backup saved. It works from now on."


def last_undoable() -> dict | None:
    undone = {c.get("undo") for c in history() if c.get("undo")}
    for c in reversed(history()):
        if c["id"] not in undone and not c.get("undo"):
            return c
    return None
