"""Jarvis's own helpers: small AI workers he creates himself for a repetitive job.

Local addition (2026-11-29, the user: "i want it to create ai on its own to complete a repetitive
task"). In chat the user describes a repetitive job; Jarvis writes the helper's job description,
picks the few tools it needs (from a safe list) and a timetable, and creates it with make_helper.
A helper is a managed agent (the same ones the Agents page shows) marked ``jarvis_helper``:

- it gets ONLY the tools listed for it (``only_listed_tools``; see agents/tool_resolver.py) and
  only tools from HELPER_TOOLS - no screen take-over, camera, PC lock, sending email, deleting
  helpers or making new ones;
- it runs when asked (run_helper, "run my email sorter") and/or on its timetable;
- it keeps notes between runs (the managed agent's summary memory), so it can avoid repeating work;
- every run's report is saved to Desktop\\JARVIS\\Helper results, and runs that happen on their
  own (not from the chat) also show a Windows notification.

serve.py wires the server's AgentManager / AgentExecutor / AgentScheduler into these classes.
"""

from __future__ import annotations

import difflib
import json
import logging
import os
import re
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from xml.sax.saxutils import escape as _xml_escape

from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult
from openjarvis.tools._stubs import BaseTool, ToolSpec

logger = logging.getLogger(__name__)

# Tools a helper may be given. Everything here is either read-only, writes only inside the
# Desktop (file tools are Desktop-only), runs in the code sandbox, or makes drafts/reminders.
HELPER_TOOLS: Dict[str, str] = {
    "web_search": "search the web",
    "read_webpage": "read a web page",
    "youtube_latest": "latest videos of a YouTube channel",
    "youtube_transcript": "transcript of a YouTube video",
    "weather_forecast": "weather forecast",
    "morning_briefing": "date, weather, reminders and top news",
    "calculator": "maths",
    "list_allowed_directories": "Desktop file access: which folders",
    "list_directory": "list a Desktop folder",
    "list_directory_with_sizes": "list a Desktop folder with sizes",
    "search_files": "find files on the Desktop",
    "get_file_info": "file details",
    "read_text_file": "read a text file",
    "read_multiple_files": "read several text files",
    "write_file": "write a text file on the Desktop",
    "edit_file": "edit a text file on the Desktop",
    "create_directory": "make a folder on the Desktop",
    "move_file": "move or rename a file on the Desktop",
    "pdf_extract": "text from a PDF",
    "read_document": "read Word/Excel/PowerPoint/PDF",
    "create_document": "make a Word or Excel file",
    "run_code": "run Python in a safe sandbox (data, maths, charts, file conversion)",
    "look_at_image": "describe a picture file",
    "create_image": "make a picture",
    "edit_photo": "edit a photo",
    "restyle_photo": "restyle a photo",
    "check_email": "list new Gmail messages",
    "read_email": "read one Gmail message",
    "save_email_draft": "save a Gmail DRAFT (never sends)",
    "calendar_events": "read the Google calendar",
    "add_calendar_event": "add a calendar event",
    "set_reminder": "set a reminder",
    "set_timer": "set a timer",
    "list_reminders": "list reminders",
    "open_app": "open an app",
    "open_website": "open a website",
    "open_file": "open a document",
    "open_folder": "open a folder",
    "play_music": "play music",
    "battery_status": "battery level",
    "system_diagnostics": "PC health check",
}

_DAYS = {"sun": 0, "mon": 1, "tue": 2, "wed": 3, "thu": 4, "fri": 5, "sat": 6}
_DAY_WORDS = {"sun": "sunday|sun", "mon": "monday|mon", "tue": "tuesday|tues|tue",
              "wed": "wednesday|wed", "thu": "thursday|thurs|thur|thu", "fri": "friday|fri",
              "sat": "saturday|sat"}
_MIN_INTERVAL = 15 * 60
_CHAT_WAIT = 150.0


def _jarvis_folder() -> Path:
    """Desktop\\JARVIS (start-jarvis.ps1 points OPENJARVIS_TASK_RESULTS_DIR into it)."""
    base = os.environ.get("OPENJARVIS_TASK_RESULTS_DIR", "").strip()
    if base:
        return Path(base).expanduser().parent
    return Path.home() / "Desktop" / "JARVIS"


def _results_dir() -> Path:
    return _jarvis_folder() / "Helper results"


def _where() -> str:
    j = _jarvis_folder()
    return (f"The user's Desktop is {j.parent} and their JARVIS folder is {j}. Use these exact paths "
            "(other folders only if the user named them). Never guess folder names.")


# ---------------------------------------------------------------- timetable ("how_often")

def _parse_time(text: str) -> Optional[Tuple[int, int]]:
    m = re.search(r"\b(\d{1,2})(?:[:.](\d{2}))?\s*(am|pm|a\.m\.|p\.m\.)?", text)
    if not m:
        if "noon" in text:
            return 12, 0
        if "midnight" in text:
            return 0, 0
        return None
    h, mnt, ap = int(m.group(1)), int(m.group(2) or 0), (m.group(3) or "").replace(".", "")
    if ap == "pm" and h < 12:
        h += 12
    if ap == "am" and h == 12:
        h = 0
    if not (0 <= h <= 23 and 0 <= mnt <= 59):
        return None
    return h, mnt


def parse_schedule(text: str) -> Tuple[str, Any, str]:
    """Plain words -> (schedule_type, schedule_value, friendly text). Raises ValueError."""
    t = (text or "").strip().lower()
    if t in ("", "manual", "on request", "when asked", "only when asked", "never", "none", "on demand"):
        return "manual", 0, "only when you ask"
    if re.fullmatch(r"[\d*/,\-]+(\s+[\d*/,\-a-z]+){4}", t):
        return "cron", t, f"on the timetable '{t}'"
    m = re.search(r"every\s+(\d+)\s*(minute|min|hour|hr|day)s?", t)
    if m or t in ("hourly", "every hour"):
        n, unit = (int(m.group(1)), m.group(2)) if m else (1, "hour")
        secs = n * {"minute": 60, "min": 60, "hour": 3600, "hr": 3600, "day": 86400}[unit]
        if secs < _MIN_INTERVAL:
            raise ValueError("The shortest repeat is every 15 minutes.")
        return "interval", secs, f"every {n} {unit if unit not in ('min', 'hr') else {'min': 'minute', 'hr': 'hour'}[unit]}{'s' if n > 1 else ''}"
    month_day = None
    if "month" in t:
        md = re.search(r"\b(\d{1,2})(?:st|nd|rd|th)\b", t)
        month_day = int(md.group(1)) if md else 1
        if not 1 <= month_day <= 28:
            raise ValueError("For a monthly helper pick a day from 1 to 28.")
        t = re.sub(r"\b\d{1,2}(?:st|nd|rd|th)\b", " ", t)
    hm = _parse_time(t)
    if hm is None:
        raise ValueError("Say when, e.g. 'daily 7am', 'weekdays 18:30', 'every monday 9am', "
                         "'monthly 1st 10am', 'every 2 hours' or 'on request'.")
    h, mnt = hm
    clock = datetime(2000, 1, 1, h, mnt).strftime("%I:%M %p").lstrip("0")
    if "weekday" in t:
        return "cron", f"{mnt} {h} * * 1-5", f"every weekday at {clock}"
    if "weekend" in t:
        return "cron", f"{mnt} {h} * * 0,6", f"every weekend day at {clock}"
    if month_day is not None:
        return "cron", f"{mnt} {h} {month_day} * *", f"on day {month_day} of every month at {clock}"
    days = [d for d, words in _DAY_WORDS.items() if re.search(rf"\b(?:{words})s?\b", t)]
    if days:
        nums = ",".join(str(_DAYS[d]) for d in days)
        names = ", ".join(datetime(2023, 1, 1 + _DAYS[d]).strftime("%A") for d in days)
        return "cron", f"{mnt} {h} * * {nums}", f"every {names} at {clock}"
    return "cron", f"{mnt} {h} * * *", f"every day at {clock}"


def _friendly(cfg: Dict[str, Any]) -> str:
    return cfg.get("schedule_text") or ("only when you ask" if cfg.get("schedule_type", "manual") == "manual"
                                        else f"{cfg.get('schedule_type')} {cfg.get('schedule_value')}")


# ---------------------------------------------------------------- shared state

class _Helpers:
    manager: Any = None
    executor: Any = None
    scheduler: Any = None
    chat_runs: Dict[str, int] = {}      # agent id -> run number the chat is waiting for
    lock = threading.Lock()
    watcher: Optional[threading.Thread] = None


def wire(manager: Any, executor: Any, scheduler: Any) -> None:
    """Called by serve.py once the agent manager, executor and scheduler exist."""
    _Helpers.manager, _Helpers.executor, _Helpers.scheduler = manager, executor, scheduler
    if _Helpers.watcher is None:
        _Helpers.watcher = threading.Thread(target=_watch, name="jarvis-helpers-watch", daemon=True)
        _Helpers.watcher.start()


def _helpers() -> List[Dict[str, Any]]:
    if _Helpers.manager is None:
        return []
    return [a for a in _Helpers.manager.list_agents() if (a.get("config") or {}).get("jarvis_helper")]


def _find(name: str) -> Optional[Dict[str, Any]]:
    hs = _helpers()
    want = (name or "").strip().lower()
    for h in hs:
        if h["name"].lower() == want:
            return h
    close = difflib.get_close_matches(want, [h["name"].lower() for h in hs], n=1, cutoff=0.5)
    if not close:
        close = [h["name"].lower() for h in hs if want and want in h["name"].lower()][:1]
    return next((h for h in hs if close and h["name"].lower() == close[0]), None)


def _instruction(name: str, job: str) -> str:
    return (
        f'You are "{name}", a helper that Jarvis made for the user (address them as sir). '
        "Your job, every time you run:\n"
        f"{job.strip()}\n\n"
        "Rules: actually do the job with your tools; don't just describe it. You only have the tools "
        "you were given. Never send emails (save drafts only). Never delete anything. Keep files inside "
        f"the Desktop. {_where()} If a folder you must save into doesn't exist, create it. If something "
        "you need is missing or fails, say so instead of guessing. Your notes "
        "from earlier runs are included: use them to avoid repeating work or reporting the same thing "
        "twice. End with a short report (under 120 words): what you did, the results, and anything "
        "that needs the user's attention."
    )


# ---------------------------------------------------------------- running and reporting

def _wait_for_run(agent_id: str, run_number: int, timeout: float) -> Optional[Dict[str, Any]]:
    end = time.time() + timeout
    while time.time() < end:
        a = _Helpers.manager.get_agent(agent_id)
        if a and a.get("total_runs", 0) >= run_number and a.get("status") != "running":
            time.sleep(1.0)                      # let the report (summary memory) land too
            return _Helpers.manager.get_agent(agent_id) or a
        time.sleep(1.0)
    return None


def _run_now(agent: Dict[str, Any], wait: float = _CHAT_WAIT) -> str:
    agent_id = agent["id"]
    if agent.get("status") == "running":
        return f'"{agent["name"]}" is already running; its report will be saved when it finishes.'
    if agent.get("status") in ("error", "needs_attention"):
        _Helpers.manager.update_agent(agent_id, status="idle")
    run_number = int(agent.get("total_runs") or 0) + 1
    with _Helpers.lock:
        _Helpers.chat_runs[agent_id] = run_number
    t = threading.Thread(target=_Helpers.executor.execute_tick, args=(agent_id,),
                         name=f"helper-run-{agent_id}", daemon=True)
    t.start()
    done = _wait_for_run(agent_id, run_number, wait)
    if done is None:
        with _Helpers.lock:          # the watcher will notify when it finishes
            _Helpers.chat_runs.pop(agent_id, None)
        return (f'"{agent["name"]}" is still working (over {int(wait)} s). Its report will be saved in '
                f'"{_results_dir()}" and a notification will appear when it is done.')
    report = (done.get("summary_memory") or "").strip() or "(it finished but wrote no report)"
    status = "FAILED" if done.get("status") == "error" or report.startswith("ERROR") else "done"
    return f'Run of "{done["name"]}" {status}. Its report:\n{report[:1500]}'


def _save_report(agent: Dict[str, Any]) -> Optional[Path]:
    try:
        folder = _results_dir()
        folder.mkdir(parents=True, exist_ok=True)
        when = datetime.fromtimestamp(agent.get("last_run_at") or time.time())
        safe = re.sub(r"[^A-Za-z0-9 _-]+", "", agent["name"])[:50].strip() or agent["id"]
        path = folder / f"{when:%Y-%m-%d %H-%M} - {safe}.md"
        cfg = agent.get("config") or {}
        path.write_text(
            "\n".join([f"# {agent['name']}", "", f"- **Ran:** {when:%Y-%m-%d %I:%M %p}",
                       f"- **Timetable:** {_friendly(cfg)}", f"- **Status:** {agent.get('status')}", "",
                       "---", "", (agent.get("summary_memory") or "").strip(), ""]),
            encoding="utf-8")
        return path
    except Exception:  # noqa: BLE001
        logger.exception("Could not save helper report for %s", agent.get("name"))
        return None


def _notify(title: str, text: str) -> None:
    xml = ('<toast><visual><binding template="ToastGeneric">'
           f"<text>{_xml_escape(title)}</text><text>{_xml_escape(text)}</text></binding></visual></toast>")
    script = (
        "$ErrorActionPreference = 'Stop'\n"
        "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null\n"
        "[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null\n"
        "$x = New-Object Windows.Data.Xml.Dom.XmlDocument\n"
        f"$x.LoadXml('{xml.replace(chr(39), chr(39) * 2)}')\n"
        "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('OpenJarvis.Jarvis').Show("
        "(New-Object Windows.UI.Notifications.ToastNotification $x))\n'shown'\n")
    try:
        r = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                           capture_output=True, text=True, timeout=30, creationflags=0x08000000)
        ok = "shown" in (r.stdout or "")
        logger.warning("Helper notification %s: %s", "shown" if ok else "FAILED",
                       title if ok else (r.stderr or "")[:300])
    except Exception:  # noqa: BLE001
        logger.warning("Helper notification failed", exc_info=True)


def _watch() -> None:
    """Save every helper run's report; notify for runs that happened on their own."""
    seen: Dict[str, int] = {}
    first = True
    while True:
        try:
            for a in _helpers():
                runs = int(a.get("total_runs") or 0)
                if first or a["id"] not in seen:
                    seen[a["id"]] = runs if first else 0
                if runs > seen[a["id"]] and a.get("status") != "running":
                    seen[a["id"]] = runs
                    path = _save_report(a)
                    with _Helpers.lock:
                        from_chat = _Helpers.chat_runs.get(a["id"]) == runs
                        if from_chat:
                            _Helpers.chat_runs.pop(a["id"], None)
                    if not from_chat:
                        text = re.sub(r"\s+", " ", (a.get("summary_memory") or "").strip())[:180]
                        _notify(f"Jarvis helper: {a['name']}",
                                (text or "Finished.") + (f"  (Report: Helper results)" if path else ""))
            first = False
        except Exception:  # noqa: BLE001
            logger.debug("helper watcher", exc_info=True)
        time.sleep(15)


def _not_ready() -> Optional[ToolResult]:
    if _Helpers.manager is None or _Helpers.executor is None:
        return ToolResult(tool_name="helpers", content="Helpers are not available (the agent manager is off).",
                          success=False)
    return None


def _reschedule(agent_id: str) -> None:
    if _Helpers.scheduler is not None:
        try:
            _Helpers.scheduler.register_agent(agent_id)
        except Exception:  # noqa: BLE001
            logger.exception("Could not (re)schedule helper %s", agent_id)


def _clean_tools(tools: Any) -> Tuple[List[str], List[str]]:
    if isinstance(tools, str):
        tools = [t for t in re.split(r"[,\s]+", tools) if t]
    ok, refused = [], []
    for t in tools or []:
        name = str(t).strip()
        (ok if name in HELPER_TOOLS else refused).append(name)
    # a helper that saves or moves files can also make the folder it needs
    if {"write_file", "move_file", "create_document"} & set(ok):
        ok += ["create_directory", "list_allowed_directories"]
    return list(dict.fromkeys(ok)), refused


_TOOL_LIST = "; ".join(f"{k} ({v})" for k, v in HELPER_TOOLS.items())


# ---------------------------------------------------------------- the chat tools

@ToolRegistry.register("make_helper")
class MakeHelperTool(BaseTool):
    tool_id = "make_helper"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="make_helper",
            description=(
                "Create a helper: a small AI worker of your own that does one repetitive job for the user, "
                "on a timetable and/or whenever they ask ('run my ... helper'). Use when the user wants "
                "something done repeatedly or automated ('every morning...', 'whenever I ask, sort...', "
                "'make an AI that...'). YOU design it: a short name; a complete, step-by-step job "
                "description it can follow alone (which folders/files, what to look for, where to save "
                f"results, what the report should say; {_where()}); the FEWEST tools it needs, chosen only from: "
                f"{_TOOL_LIST}; and how often it runs. A helper cannot take over the screen, use the "
                "camera, send emails or make other helpers. By default it does a first trial run now and "
                "you get its report - tell the user what it did. Do not make helpers that do graded "
                "schoolwork or tests for the user."),
            parameters={
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "Short name, e.g. 'Downloads tidier'."},
                    "job": {"type": "string", "description": "Complete step-by-step instructions for every run."},
                    "tools": {"type": "array", "items": {"type": "string"},
                              "description": "Tool names from the allowed list only."},
                    "how_often": {"type": "string", "description": (
                        "'on request', 'daily 7am', 'weekdays 18:30', 'every monday 9am', 'weekends 10am', "
                        "'monthly 1st 10am', 'every 2 hours' (15 minutes at least).")},
                    "try_now": {"type": "boolean", "description": "Do a trial run now (default true)."},
                },
                "required": ["name", "job", "tools"],
            },
            category="helpers",
            timeout_seconds=_CHAT_WAIT + 30,   # a run can take a couple of minutes
        )

    def execute(self, **params: Any) -> ToolResult:
        bad = _not_ready()
        if bad:
            return bad
        name = str(params.get("name") or "").strip()[:60]
        job = str(params.get("job") or "").strip()
        if not name or len(job) < 15:
            return ToolResult(tool_name="make_helper", content="Give the helper a name and a full job description.",
                              success=False)
        tools, refused = _clean_tools(params.get("tools"))
        if not tools:
            return ToolResult(tool_name="make_helper", success=False, content=(
                f"None of these tools can be given to a helper: {refused}. Choose from: {', '.join(HELPER_TOOLS)}."))
        try:
            stype, svalue, stext = parse_schedule(str(params.get("how_often") or "on request"))
        except ValueError as exc:
            return ToolResult(tool_name="make_helper", content=str(exc), success=False)
        if any(h["name"].lower() == name.lower() for h in _helpers()):
            return ToolResult(tool_name="make_helper", success=False, content=(
                f'A helper called "{name}" already exists. Use change_helper to update it, or pick another name.'))
        config = {"instruction": _instruction(name, job), "job": job, "tools": tools, "only_listed_tools": True,
                  "schedule_type": stype, "schedule_value": svalue, "schedule_text": stext,
                  "jarvis_helper": True, "made_at": datetime.now().isoformat(timespec="seconds")}
        agent = _Helpers.manager.create_agent(name=name, agent_type="monitor_operative", config=config)
        _reschedule(agent["id"])
        lines = [f'Helper "{name}" created. Runs: {stext}. Tools: {", ".join(tools)}.']
        if refused:
            lines.append(f"Not allowed for helpers, left out: {', '.join(refused)}.")
        lines.append(f'Reports are saved in "{_results_dir()}". The user can say "run {name}", '
                     f'"change {name}" or "delete {name}", or see it on the Agents page.')
        if params.get("try_now", True) is not False:
            lines.append("Trial run: " + _run_now(_Helpers.manager.get_agent(agent["id"])))
        lines.append(f'IN YOUR ANSWER, start by saying you made the helper "{name}" and that it runs {stext}'
                     + (" (and whenever they ask)" if stype != "manual" else "")
                     + "; then summarise the trial run in a sentence or two (if it failed, offer to fix it "
                     "with change_helper). Mention reports go to JARVIS\\Helper results.")
        return ToolResult(tool_name="make_helper", content="\n".join(lines), success=True)


@ToolRegistry.register("run_helper")
class RunHelperTool(BaseTool):
    tool_id = "run_helper"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="run_helper",
            description="Run one of your helpers now, by its name, and get its report.",
            parameters={"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]},
            category="helpers",
            timeout_seconds=_CHAT_WAIT + 30,   # a run can take a couple of minutes
        )

    def execute(self, **params: Any) -> ToolResult:
        bad = _not_ready()
        if bad:
            return bad
        h = _find(str(params.get("name") or ""))
        if h is None:
            names = ", ".join(x["name"] for x in _helpers()) or "none yet"
            return ToolResult(tool_name="run_helper", content=f"No helper by that name. Helpers: {names}.",
                              success=False)
        if h.get("status") == "paused":
            return ToolResult(tool_name="run_helper", content=f'"{h["name"]}" is paused; resume it first.',
                              success=False)
        return ToolResult(tool_name="run_helper", content=_run_now(h), success=True)


@ToolRegistry.register("list_helpers")
class ListHelpersTool(BaseTool):
    tool_id = "list_helpers"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="list_helpers",
            description="List the helpers you have made: name, timetable, tools, status and last report.",
            parameters={"type": "object", "properties": {}},
            category="helpers",
        )

    def execute(self, **params: Any) -> ToolResult:
        bad = _not_ready()
        if bad:
            return bad
        out = []
        for h in _helpers():
            cfg = h.get("config") or {}
            last = (datetime.fromtimestamp(h["last_run_at"]).strftime("%d %b %I:%M %p")
                    if h.get("last_run_at") else "never")
            out.append({"name": h["name"], "status": h.get("status"), "runs": _friendly(cfg),
                        "tools": cfg.get("tools"), "job": cfg.get("job"), "times_run": h.get("total_runs"),
                        "last_run": last, "last_report": (h.get("summary_memory") or "")[:300]})
        return ToolResult(tool_name="list_helpers", success=True,
                          content=json.dumps(out, ensure_ascii=False) if out else "No helpers yet.")


@ToolRegistry.register("change_helper")
class ChangeHelperTool(BaseTool):
    tool_id = "change_helper"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="change_helper",
            description=("Change one of your helpers: its job (give the complete new job), its tools (allowed "
                         "list as in make_helper), how often it runs, or pause/resume it."),
            parameters={
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "job": {"type": "string"},
                    "tools": {"type": "array", "items": {"type": "string"}},
                    "how_often": {"type": "string"},
                    "action": {"type": "string", "enum": ["pause", "resume"]},
                },
                "required": ["name"],
            },
            category="helpers",
        )

    def execute(self, **params: Any) -> ToolResult:
        bad = _not_ready()
        if bad:
            return bad
        h = _find(str(params.get("name") or ""))
        if h is None:
            return ToolResult(tool_name="change_helper", content="No helper by that name.", success=False)
        cfg = dict(h.get("config") or {})
        notes = []
        if params.get("job"):
            cfg["job"] = str(params["job"]).strip()
            cfg["instruction"] = _instruction(h["name"], cfg["job"])
            notes.append("new job")
        if params.get("tools"):
            tools, refused = _clean_tools(params["tools"])
            if tools:
                cfg["tools"] = tools
                notes.append("tools: " + ", ".join(tools))
            if refused:
                notes.append("not allowed, left out: " + ", ".join(refused))
        if params.get("how_often"):
            try:
                stype, svalue, stext = parse_schedule(str(params["how_often"]))
            except ValueError as exc:
                return ToolResult(tool_name="change_helper", content=str(exc), success=False)
            cfg.update(schedule_type=stype, schedule_value=svalue, schedule_text=stext)
            notes.append("runs " + stext)
        if notes:
            _Helpers.manager.update_agent(h["id"], config=cfg)
            _reschedule(h["id"])
        act = params.get("action")
        if act == "pause":
            _Helpers.manager.pause_agent(h["id"])
            notes.append("paused")
        elif act == "resume":
            _Helpers.manager.resume_agent(h["id"])
            _reschedule(h["id"])
            notes.append("resumed")
        return ToolResult(tool_name="change_helper", success=bool(notes),
                          content=f'"{h["name"]}": ' + ("; ".join(notes) if notes else "nothing to change."))


@ToolRegistry.register("delete_helper")
class DeleteHelperTool(BaseTool):
    tool_id = "delete_helper"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="delete_helper",
            description="Delete one of your helpers by name (its saved reports stay). Only when the user asks.",
            parameters={"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]},
            category="helpers",
        )

    def execute(self, **params: Any) -> ToolResult:
        bad = _not_ready()
        if bad:
            return bad
        h = _find(str(params.get("name") or ""))
        if h is None:
            return ToolResult(tool_name="delete_helper", content="No helper by that name.", success=False)
        _Helpers.manager.delete_agent(h["id"])
        return ToolResult(tool_name="delete_helper", success=True,
                          content=f'Helper "{h["name"]}" deleted. Its old reports are still in "{_results_dir()}".')
