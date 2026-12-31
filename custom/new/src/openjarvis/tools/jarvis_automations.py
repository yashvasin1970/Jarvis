"""automation: "when this happens, do that" rules (2026-12-17).

The user picked "'When this happens, do that' automations" ("1 3 4 5 6 2"). Examples:
  "when I open VS Code, play my focus music"  -> trigger app_opens "code",   do "play my focus music"
  "when I close Chrome, tell me my next deadline"
  "when a new file lands in Downloads, tell me what it is"
  "when I come back to the PC, give me a quick summary of my reminders"
  "when the battery drops below 20%, remind me to plug in"
  "every day at 18:00, tell me what I studied today"

A watcher thread (every 5 s) checks the triggers. When one fires, the "do" text is sent to Jarvis himself as a
chat message (so he can use all his tools) and his short reply is spoken by the voice bar. Each rule waits at
least a minute before it can fire again. Rules: data/automations.json; log: logs/automations.log.
"""

from __future__ import annotations

import ctypes
import json
import threading
import time
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any

from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult
from openjarvis.tools._stubs import BaseTool, ToolSpec

ROOT = Path(__file__).resolve().parents[4]
RULES = ROOT / "data" / "automations.json"
LOG = ROOT / "logs" / "automations.log"
INBOX = ROOT / "voice-popup" / "inbox"
TRIGGERS = ("app_opens", "app_closes", "file_added", "back_at_pc", "battery_below", "daily_at")
ALIASES = {"vs code": "code", "vscode": "code", "visual studio code": "code", "word": "winword",
           "powerpoint": "powerpnt", "edge": "msedge", "file explorer": "explorer", "teams": "ms-teams",
           "whatsapp": "whatsapp", "chrome": "chrome", "spotify": "spotify", "excel": "excel"}
_LOCK = threading.Lock()
_started = False


def _log(line: str) -> None:
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with LOG.open("a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + line + "\n")
    except OSError:
        pass


def _load() -> list[dict]:
    try:
        return json.loads(RULES.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


def _save(rules: list[dict]) -> None:
    RULES.parent.mkdir(parents=True, exist_ok=True)
    RULES.write_text(json.dumps(rules, indent=1, ensure_ascii=False), encoding="utf-8")


def _say(text: str) -> None:
    try:
        INBOX.mkdir(parents=True, exist_ok=True)
        (INBOX / f"{time.time():.3f}.json").write_text(json.dumps({"say": text}), encoding="utf-8")
    except OSError:
        pass


def _describe(r: dict) -> str:
    t, v = r["trigger"], r.get("value", "")
    when = {"app_opens": f"when {v} opens", "app_closes": f"when {v} closes", "file_added": f"when a new file "
            f"appears in {v}", "back_at_pc": "when you come back to the PC", "battery_below": f"when the battery "
            f"drops below {v}%", "daily_at": f"every day at {v}"}.get(t, t)
    return f"#{r['id']} {when}: {r['do']}" + ("" if r.get("on", True) else " (paused)")


# ------------------------------------------------------------------ running a rule
def _run(rule: dict, what: str) -> None:
    def go():
        msg = (f"(Automation #{rule['id']} fired: {what}.) Do this now: {rule['do']}\n"
               "If it asks you to say, tell or remind something, just answer with those words and nothing else: they are read out. Never type them anywhere, and never mention this rule.\n"
               "Then reply with one or two short sentences saying what you did - it will be spoken aloud.")
        body = {"model": "", "messages": [{"role": "user", "content": msg}], "stream": False}
        try:
            from openjarvis.server import command_router as cr
            body["model"] = cr._app.state.model
        except Exception:  # noqa: BLE001
            pass
        try:
            req = urllib.request.Request("http://127.0.0.1:8000/v1/chat/completions", json.dumps(body).encode(),
                                         headers={"Content-Type": "application/json"})
            out = json.loads(urllib.request.urlopen(req, timeout=300).read())
            reply = (out["choices"][0]["message"].get("content") or "").strip()
            _log(f"#{rule['id']} fired ({what}) -> {reply[:160]!r}")
            if reply and not rule.get("silent"):
                _say(reply)
        except Exception as exc:  # noqa: BLE001
            _log(f"#{rule['id']} fired ({what}) but Jarvis couldn't do it: {exc}")
    threading.Thread(target=go, daemon=True, name=f"automation-{rule['id']}").start()


def _procs() -> set[str]:
    try:
        import psutil
        return {(p.info["name"] or "").lower().removesuffix(".exe") for p in psutil.process_iter(["name"])}
    except Exception:  # noqa: BLE001
        return set()


def _idle_s() -> float:
    class LII(ctypes.Structure):
        _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]
    li = LII()
    li.cbSize = ctypes.sizeof(LII)
    if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(li)):
        return 0.0
    return (ctypes.windll.kernel32.GetTickCount() - li.dwTime) / 1000.0


def _battery() -> int | None:
    try:
        import psutil
        b = psutil.sensors_battery()
        return None if b is None or b.power_plugged else int(b.percent)
    except Exception:  # noqa: BLE001
        return None


def _files(folder: str) -> set[str]:
    try:
        return {p.name for p in Path(folder).expanduser().iterdir() if p.is_file() and not p.name.endswith(
            (".crdownload", ".part", ".tmp", ".partial"))}
    except OSError:
        return set()


def _watch() -> None:
    prev_procs = _procs()
    seen_files: dict[str, set[str]] = {}
    was_away = False
    low_fired: set[int] = set()
    while True:
        time.sleep(5)
        try:
            rules = [r for r in _load() if r.get("on", True)]
            if not rules:
                continue
            now = time.time()
            procs = _procs() if any(r["trigger"] in ("app_opens", "app_closes") for r in rules) else prev_procs
            idle = _idle_s()
            back = was_away and idle < 60          # was away 10+ min, now using the PC again
            was_away = idle > 600
            bat = _battery()
            hhmm = datetime.now().strftime("%H:%M")
            today = datetime.now().strftime("%Y-%m-%d")
            fired = False
            for r in rules:
                if now - r.get("last", 0) < 60:
                    continue
                t, v = r["trigger"], str(r.get("value", "")).lower()
                what = None
                if t == "app_opens" and v and any(v in p for p in procs - prev_procs) \
                        and not any(v in p for p in prev_procs):
                    what = f"{r['value']} was opened"
                elif t == "app_closes" and v and any(v in p for p in prev_procs) and not any(v in p for p in procs):
                    what = f"{r['value']} was closed"
                elif t == "file_added" and v:
                    cur = _files(r["value"])
                    old = seen_files.get(r["value"])
                    seen_files[r["value"]] = cur
                    new = sorted(cur - old) if old is not None else []
                    if new:
                        what = f"new file(s) in {r['value']}: " + ", ".join(new[:5])
                elif t == "back_at_pc" and back:
                    what = "the user came back to the PC"
                elif t == "battery_below" and bat is not None:
                    lim = int(float(v or 20))
                    if bat < lim and r["id"] not in low_fired:
                        low_fired.add(r["id"])
                        what = f"battery is at {bat}%"
                    elif bat >= lim + 5:
                        low_fired.discard(r["id"])
                elif t == "daily_at" and hhmm == v and r.get("day") != today:
                    r["day"] = today
                    what = f"it's {v}"
                if what:
                    r["last"] = now
                    fired = True
                    _run(r, what)
            prev_procs = procs
            if fired:
                with _LOCK:
                    allr = _load()
                    for r in rules:
                        for a in allr:
                            if a["id"] == r["id"]:
                                a["last"], a["day"] = r.get("last", 0), r.get("day", "")
                    _save(allr)
        except Exception as exc:  # noqa: BLE001
            _log(f"watcher hiccup: {exc}")


def start() -> None:
    global _started
    if not _started:
        _started = True
        threading.Thread(target=_watch, daemon=True, name="automations").start()


# ------------------------------------------------------------------ the tool
@ToolRegistry.register("automation")
class AutomationTool(BaseTool):
    tool_id = "automation"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="automation",
            description=(
                "'When this happens, do that' rules that run by themselves. Use when the user says 'when/whenever/"
                "every time X happens, do Y', or asks to list, pause, resume or remove automations. Triggers: "
                "app_opens / app_closes (value = the program, e.g. 'code' for VS Code, 'chrome', 'spotify', "
                "'winword'), file_added (value = full folder path), back_at_pc (after 10+ min away), "
                "battery_below (value = percent), daily_at (value = HH:MM, 24-hour). 'do' = what Jarvis should do, "
                "in plain words (he does it with his own tools and says the result aloud). For one-off timed "
                "reminders use the scheduling tools instead."),
            parameters={"type": "object", "properties": {
                "action": {"type": "string", "enum": ["add", "list", "remove", "pause", "resume"]},
                "trigger": {"type": "string", "enum": list(TRIGGERS)},
                "value": {"type": "string", "description": "app name, folder path, percent or HH:MM"},
                "do": {"type": "string", "description": "what to do when it fires"},
                "id": {"type": "integer", "description": "rule number for remove / pause / resume"}},
                "required": ["action"]},
            category="system",
        )

    def execute(self, **p: Any) -> ToolResult:
        start()
        action = str(p.get("action") or "list").lower()
        with _LOCK:
            rules = _load()
            if action == "list":
                text = "\n".join(_describe(r) for r in rules) or "No automations yet."
                return ToolResult(tool_name="automation", content=text, success=True)
            if action == "add":
                t = str(p.get("trigger") or "")
                v = " ".join(str(p.get("value") or "").split())
                do = " ".join(str(p.get("do") or "").split())
                if t not in TRIGGERS or not do or (t != "back_at_pc" and not v):
                    return ToolResult(tool_name="automation", success=False,
                                      content="I need a trigger (and its value) and what to do.")
                if t in ("app_opens", "app_closes"):
                    v = ALIASES.get(v.lower(), v.lower()).removesuffix(".exe")
                if t == "file_added" and not Path(v).expanduser().is_dir():
                    return ToolResult(tool_name="automation", success=False, content=f"I can't find the folder {v}.")
                if t == "daily_at":
                    try:
                        v = datetime.strptime(v.replace(".", ":"), "%H:%M").strftime("%H:%M")
                    except ValueError:
                        return ToolResult(tool_name="automation", success=False,
                                          content="Give the time as HH:MM, like 18:00.")
                rid = max([r["id"] for r in rules] + [0]) + 1
                rule = {"id": rid, "trigger": t, "value": v, "do": do, "on": True, "made": int(time.time())}
                rules.append(rule)
                _save(rules)
                _log(f"added {_describe(rule)}")
                return ToolResult(tool_name="automation", content=f"Done. Automation {_describe(rule)}", success=True)
            try:
                rid = int(p.get("id"))
            except (TypeError, ValueError):
                return ToolResult(tool_name="automation", success=False, content="Which automation number?")
            hit = [r for r in rules if r["id"] == rid]
            if not hit:
                return ToolResult(tool_name="automation", success=False, content=f"There's no automation #{rid}.")
            if action == "remove":
                rules = [r for r in rules if r["id"] != rid]
                msg = f"Removed automation #{rid}."
            else:
                hit[0]["on"] = action == "resume"
                msg = f"Automation #{rid} {'resumed' if hit[0]['on'] else 'paused'}."
            _save(rules)
            _log(msg)
            return ToolResult(tool_name="automation", content=msg, success=True)


start()     # the watcher runs from server start, so saved rules keep working after a restart
