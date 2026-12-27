"""Local change (2026-11-29): Jarvis's command center, from the user's video ("Complete Guide to
building Jarvis with Claude", Ray Fu: "change jarvis to match this").

Three parts behind one screen (/command in the chat app):

* Scout - read-only. Gathers today's facts with Jarvis's own tools (weather, calendar, unread
  email, reminders, scheduled tasks, PC health, Jarvis's self-check) plus top news. Runs every
  morning at COMMAND_SCOUT_AT (JARVIS-SETTINGS.txt, default 07:00), when the page is opened and
  the data is over an hour old, and on Refresh. Strict rule from the video: anything that can't
  be checked is marked "unavailable" - never guessed.
* Advisor - reads the scout's facts and picks up to three ranked actions for today (1: urgent or
  blocking, 2: worth more time, 3: slow leaks). Accountability loop: every recommendation is kept
  for 7 days; one still open after 3 days is flagged until it's marked done or dropped.
* Operator - not here: Jarvis drafts email replies from Desktop\\JARVIS\\faq.md (see SOUL.md).

Endpoints: GET /v1/command/state, POST /v1/command/refresh, POST /v1/command/item
({"id", "status": "done"|"dropped"|"open"}), POST /v1/command/brief (a short spoken summary),
POST /v1/command/listen (opens the voice bar, like Ctrl+Shift). Data: OpenJarvis\\data\\command.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request

log = logging.getLogger("openjarvis.command")
router = APIRouter(prefix="/v1/command", tags=["command"])

ROOT = Path.cwd()                     # the server runs from the OpenJarvis folder
DATA = ROOT / "data" / "command"
STATE_FILE = DATA / "state.json"
ADVICE_FILE = DATA / "advice.json"
INBOX = ROOT / "voice-popup" / "inbox"
STALE_AFTER = 3600                    # page opened and data older than an hour: scout again
KEEP_DAYS = 7
NAG_AFTER_DAYS = 3

# (key, title, tool, arguments). All read-only.
SCOUT = (
    ("weather", "Weather", "weather_forecast", {"days": 2}),
    ("calendar", "Calendar", "calendar_events", {"start": "today", "days": 2}),
    ("email", "Unread email", "check_email", {"unread_only": True, "days": 1, "max_results": 8}),
    ("reminders", "Reminders", "list_reminders", {}),
    ("tasks", "Scheduled tasks", "list_scheduled_tasks", {}),
    ("pc", "PC health", "system_diagnostics", {"area": "all"}),
    ("jarvis", "Jarvis", "jarvis_self_check", {"action": "check"}),
)
_UNAVAILABLE = re.compile(r"not set up|isn't set up|is not set up|couldn't|could not|failed|unavailable|"
                          r"no home city|error|didn't answer|timed out", re.I)

_lock = threading.Lock()
_running = threading.Event()
_app = None


def _setting(name: str, default: str = "") -> str:
    try:
        for line in (ROOT / "JARVIS-SETTINGS.txt").read_text(encoding="utf-8-sig").splitlines():
            k, sep, v = line.partition("=")
            if sep and not k.strip().startswith("#") and k.strip().upper() == name and v.strip():
                return v.strip()
    except OSError:
        pass
    return default


def _load(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _save(path: Path, data) -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


# ---- scout --------------------------------------------------------------------------------------
def _tools() -> dict:
    agent = getattr(_app.state, "agent", None) if _app else None
    return {t.spec.name: t for t in (getattr(agent, "_tools", None) or [])}


def _run_tool(tools: dict, name: str, args: dict) -> tuple[str, str]:
    tool = tools.get(name)
    if tool is None:
        return "unavailable", f"The {name} tool isn't enabled."
    try:
        res = tool.execute(**args)
    except Exception as exc:  # noqa: BLE001
        return "unavailable", f"{exc.__class__.__name__}: {exc}"[:200]
    text = (getattr(res, "content", "") or "").strip()
    if not getattr(res, "success", True) or not text:
        return "unavailable", text[:200] or "No answer."
    return "ok", text


def _lines(text: str) -> list[str]:
    return [x.strip(" -•\t") for x in text.splitlines() if x.strip(" -•\t")]


def _shape(key: str, status: str, text: str) -> dict:
    """Turn a tool's text into a tile: a short headline plus a few lines."""
    out: dict[str, Any] = {"status": status, "headline": "", "lines": []}
    if status != "ok":
        out["headline"] = "Unavailable"
        out["reason"] = text[:200]
        return out
    lines = _lines(text)
    if key == "weather":
        out["lines"] = [x for x in lines if x.startswith(("Weather for", "Today", "Monday", "Tuesday", "Wednesday",
                                                          "Thursday", "Friday", "Saturday", "Sunday"))][:3]
        now = re.search(r"now: ([^,]+), (-?\d+)°C", text)
        out["headline"] = f"{now.group(2)}°C, {now.group(1)}" if now else (out["lines"][0] if out["lines"] else "")
    elif key == "email":
        m = re.search(r"(\d+) email\(s\) match", text)
        n = int(m.group(1)) if m else 0
        out["count"] = n
        out["headline"] = "No unread email today" if n == 0 else f"{n} unread in the last day"
        items = []
        for x in lines:
            mm = re.search(r"From: (.*?) \| Subject: (.*)$", x)
            if mm:
                sender = re.sub(r"\s*<[^>]+>", "", mm.group(1)).strip().strip('"') or mm.group(1)
                items.append(f"{sender}: {mm.group(2)}")
        out["lines"] = items[:6]
    elif key == "calendar":
        if text.startswith("No calendar events"):
            out["headline"], out["count"] = "Nothing on the calendar", 0
        else:
            ev = [x for x in lines if not x.startswith("Calendar for")]
            out["count"] = len(ev)
            out["headline"] = f"{len(ev)} event{'s' if len(ev) != 1 else ''} today and tomorrow"
            out["lines"] = ev[:6]
    elif key == "pc":
        keep, section, verdict = [], "", ""
        for x in lines[1:]:
            up = x.upper()
            if up.startswith("NEEDS ATTENTION"):
                section = "attention"
                rest = x.split(":", 1)[1].strip() if ":" in x else ""
                if rest:                                  # "NEEDS ATTENTION: nothing - no serious problems found."
                    verdict = re.sub(r"^nothing\s*-\s*", "", rest).rstrip(".").capitalize()
            elif up.startswith("WORTH KNOWING"):
                section = "worth"
            elif up.startswith("DETAILS"):
                break
            elif section:
                keep.append(("⚠ " if section == "attention" else "") + x)
        problems = [x for x in keep if x.startswith("⚠")]
        out["headline"] = verdict or (f"{len(problems)} thing{'s' if len(problems) != 1 else ''} need attention"
                                      if problems else "Checked")
        out["lines"] = keep[:6]
        out["bars"] = _pc_bars(text)
    elif key == "jarvis":
        out["headline"] = lines[0].replace("SELF-CHECK: ", "") if lines else ""
        out["lines"] = [x for x in lines[1:] if not x.startswith("Running parts checked")][:4]
    else:
        out["headline"] = lines[0][:120] if lines else ""
        out["lines"] = lines[1:7] if len(lines) > 1 else []
    return out


def _bar(label: str, value: float, shown: str, warn: float, bad: float, low_is_bad: bool = False) -> dict:
    v = max(0.0, min(100.0, value))
    if low_is_bad:
        level = "bad" if v <= bad else "warn" if v <= warn else "ok"
    else:
        level = "bad" if v >= bad else "warn" if v >= warn else "ok"
    return {"label": label, "value": round(v), "text": shown, "level": level}


def _pc_bars(text: str) -> list[dict]:
    """PC health as bars (2026-11-29, "make the pc health in bars"), from the check-up's DETAILS.
    level: ok / warn / bad decides the colour. Anything not found is simply left out."""
    bars: list[dict] = []

    def add(label: str, value: float, shown: str, warn: float, bad: float, low_is_bad: bool = False) -> None:
        bars.append(_bar(label, value, shown, warn, bad, low_is_bad))

    m = re.search(r"Processor:.*?(\d+)% in use", text)
    if m:
        add("Processor", float(m.group(1)), f"{m.group(1)}% busy", 75, 90)
    m = re.search(r"Memory: ([\d.]+) GB of ([\d.]+) GB in use \((\d+)%\)", text)
    if m:
        add("Memory", float(m.group(3)), f"{m.group(1)} of {m.group(2)} GB", 80, 92)
    for d, free, total, pct in re.findall(r"\b([A-Z]): ([\d.]+) GB free of ([\d.]+) GB \((\d+)% free\)", text)[:2]:
        used = 100 - int(pct)
        add(f"Drive {d}:", float(used), f"{free} GB free of {total} GB", 85, 95)
    m = re.search(r"Battery is at (\d+)%", text)
    if m:
        health = re.search(r"Battery health (\d+)%", text)
        add("Battery", float(m.group(1)), f"{m.group(1)}%" + (f" · health {health.group(1)}%" if health else ""),
            30, 15, low_is_bad=True)
    m = re.search(r"Graphics: [^(]*\((\d+)\D{1,3}C", text)
    if m:
        add("Graphics heat", float(m.group(1)), f"{m.group(1)}°C", 80, 90)
    m = re.search(r"Wi-Fi signal (\d+)%", text)
    if m:
        add("Wi-Fi signal", float(m.group(1)), f"{m.group(1)}%", 40, 20, low_is_bad=True)
    return bars


def _top_news(n: int = 6) -> list[str]:
    url = "https://news.google.com/rss?hl=en-IN&gl=IN&ceid=IN:en"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=10) as r:
        root = ET.fromstring(r.read())
    return [re.sub(r"\s+-\s+[^-]+$", "", (i.findtext("title") or "")).strip()
            for i in root.iter("item")][:n]


def run_scout() -> dict:
    """Gather today's facts (read-only). Never guesses: failures are marked unavailable."""
    tools = _tools()
    t0 = time.time()
    sections: dict[str, dict] = {}
    with ThreadPoolExecutor(max_workers=4) as pool:
        futs = {key: (title, pool.submit(_run_tool, tools, name, args)) for key, title, name, args in SCOUT}
        news = pool.submit(_top_news)
        for key, (title, fut) in futs.items():
            try:
                status, text = fut.result(timeout=120)
            except Exception as exc:  # noqa: BLE001
                status, text = "unavailable", f"{exc.__class__.__name__}"
            sec = _shape(key, status, text)
            sec["title"] = title
            sec["raw"] = text[:3000] if status == "ok" else ""
            sections[key] = sec
        try:
            heads = news.result(timeout=30)
            sections["news"] = {"title": "Top news", "status": "ok", "headline": heads[0] if heads else "",
                                "lines": heads[1:6], "raw": "\n".join(heads)}
        except Exception as exc:  # noqa: BLE001
            sections["news"] = {"title": "Top news", "status": "unavailable", "headline": "Unavailable",
                                "reason": exc.__class__.__name__, "lines": [], "raw": ""}
    return {"at": time.time(), "took": round(time.time() - t0, 1), "sections": sections}


# ---- advisor ------------------------------------------------------------------------------------
ADVISOR_PROMPT = """You are the ADVISOR inside Jarvis, the user's chief of staff. A read-only scout gathered
the FACTS below this morning. Pick up to THREE actions for today, ranked, in these tiers:
 1 = urgent or blocking: something due today, an email that needs a reply, a PC or Jarvis problem.
 2 = worth more time: something going well or an opportunity the facts point to.
 3 = slow leaks: small things that grow if ignored (updates, storage, an inbox piling up).
Rules: use ONLY the facts given - never invent names, numbers, dates or emails. A section marked
UNAVAILABLE tells you nothing: don't guess about it (you may suggest fixing it if that matters).
Fewer than three is fine when there's little to do. If an action is the same as one in OPEN
RECOMMENDATIONS, reuse its id. Titles are short commands ("Reply to Ravi about the invoice").
Answer with JSON only:
{"summary": "one friendly sentence on how today looks",
 "actions": [{"id": "existing id or empty", "tier": 1, "title": "...", "why": "one sentence citing a fact"}]}"""


def _facts_text(snap: dict) -> str:
    parts = [f"Today is {datetime.now():%A %d %B %Y, %I:%M %p}."]
    for sec in snap.get("sections", {}).values():
        if sec.get("status") != "ok":
            parts.append(f"[{sec['title']}] UNAVAILABLE ({sec.get('reason', '')[:80]})")
        else:
            parts.append(f"[{sec['title']}]\n{sec.get('raw', '')[:1500]}")
    return "\n\n".join(parts)


def _open_items(advice: dict) -> list[dict]:
    cutoff = (date.today() - timedelta(days=KEEP_DAYS)).isoformat()
    items = [dict(v, id=k) for k, v in advice.get("items", {}).items()
             if v.get("status") == "open" and v.get("last_seen", "") >= cutoff]
    for it in items:
        it["days_open"] = (date.today() - date.fromisoformat(it["first_seen"])).days
        it["nag"] = it["days_open"] >= NAG_AFTER_DAYS
    return sorted(items, key=lambda i: (i.get("tier", 3), -i["days_open"]))


# 2026-12-17 ("add more neural networks to improve processing capacity"): a second, much bigger brain for
# heavy work - writing his own upgrades, deep research, mini apps. Everyday chat keeps the fast model.
# 2026-12-25: Nemotron 3 Ultra (550B) is no longer open to this NVIDIA account (HTTP 404), so every heavy job first lost
# time on a call that failed. Qwen does them now: in a test with six mini apps each, Qwen and Nemotron Super both made five
# that work, and Qwen needed half the time. If it's down, nim.py / multi.py use other models, and if all of that fails the
# normal model is used.
BIG_MODEL = "qwen/qwen4-35b-a3b"


def _ask_llm(system: str, user: str, max_tokens: int = 700, big: bool = False) -> str:
    from openjarvis.core.types import Message, Role

    engine, model = _app.state.engine, _app.state.model
    msgs = [Message(role=Role.SYSTEM, content=system), Message(role=Role.USER, content=user)]
    if big and BIG_MODEL != model:
        try:
            out = engine.generate(msgs, model=BIG_MODEL, temperature=0.2, max_tokens=max_tokens)
            text = (out.get("content") if isinstance(out, dict) else str(out)) or ""
            if text.strip():
                log.info("Big model (%s) answered a heavy job", BIG_MODEL)
                return text
        except Exception as exc:  # noqa: BLE001
            log.warning("Big model failed (%s); using the normal model", exc.__class__.__name__)
    out = engine.generate(msgs, model=model, temperature=0.2, max_tokens=max_tokens)
    return (out.get("content") if isinstance(out, dict) else str(out)) or ""


def run_advisor(snap: dict) -> dict:
    advice = _load(ADVICE_FILE, {"items": {}})
    open_now = _open_items(advice)
    listing = "\n".join(f"- id {i['id']}: {i['title']} (tier {i.get('tier')}, open {i['days_open']} days)"
                        for i in open_now) or "(none)"
    text = _ask_llm(ADVISOR_PROMPT, f"FACTS\n{_facts_text(snap)}\n\nOPEN RECOMMENDATIONS\n{listing}")
    m = re.search(r"\{.*\}", text, re.S)
    try:
        data = json.loads(m.group(0)) if m else {}
    except ValueError:
        data = {}
    today = date.today().isoformat()
    actions = []
    for a in (data.get("actions") or [])[:3]:
        title = str(a.get("title", "")).strip()[:140]
        if not title:
            continue
        aid = str(a.get("id") or "").strip()
        if aid not in advice["items"]:
            aid = f"{today}-{re.sub(r'[^a-z0-9]+', '-', title.lower()).strip('-')[:40]}"
        it = advice["items"].get(aid) or {"first_seen": today, "status": "open"}
        it.update(title=title, why=str(a.get("why", "")).strip()[:300], tier=int(a.get("tier") or 3),
                  last_seen=today)
        if it.get("status") != "open":          # suggested again after being done: open it again
            it["status"], it["first_seen"] = "open", today
        advice["items"][aid] = it
        actions.append(aid)
    cutoff = (date.today() - timedelta(days=30)).isoformat()   # forget old history
    advice["items"] = {k: v for k, v in advice["items"].items() if v.get("last_seen", "") >= cutoff}
    advice["today"] = {"date": today, "summary": str(data.get("summary", "")).strip()[:300], "actions": actions,
                       "ok": bool(m)}
    _save(ADVICE_FILE, advice)
    return advice


def refresh(reason: str = "") -> None:
    if _running.is_set():
        return
    _running.set()
    try:
        snap = run_scout()
        snap["reason"] = reason
        _save(STATE_FILE, snap)
        try:
            run_advisor(snap)
        except Exception as exc:  # noqa: BLE001
            log.warning("Command center advisor failed: %s", exc)
        log.info("Command center refreshed (%s) in %.0f s", reason, time.time() - snap["at"])
    except Exception as exc:  # noqa: BLE001
        log.warning("Command center scout failed: %s", exc)
    finally:
        _running.clear()


def _refresh_in_background(reason: str) -> None:
    if not _running.is_set():
        threading.Thread(target=refresh, args=(reason,), daemon=True, name="command-scout").start()


def _morning_loop() -> None:
    time.sleep(90)                     # let Jarvis finish starting
    while True:
        try:
            hh, mm = (int(x) for x in _setting("COMMAND_SCOUT_AT", "07:00").split(":")[:2])
            now = datetime.now()
            snap = _load(STATE_FILE, {})
            done_today = snap.get("at") and datetime.fromtimestamp(snap["at"]).date() == now.date()
            if not done_today and (now.hour, now.minute) >= (hh, mm):
                refresh("morning routine")
        except Exception as exc:  # noqa: BLE001
            log.warning("Command center morning routine: %s", exc)
        time.sleep(300)


def start(app) -> None:
    """Called once from app.py."""
    global _app
    _app = app
    threading.Thread(target=_morning_loop, daemon=True, name="command-morning").start()


def _state() -> dict:
    snap = _load(STATE_FILE, {})
    advice = _load(ADVICE_FILE, {"items": {}})
    today = advice.get("today", {})
    items = advice.get("items", {})
    top = [dict(items[i], id=i) for i in today.get("actions", []) if i in items] \
        if today.get("date") == date.today().isoformat() else []
    for t in top:
        t["days_open"] = (date.today() - date.fromisoformat(t["first_seen"])).days
        t["nag"] = t["days_open"] >= NAG_AFTER_DAYS and t.get("status") == "open"
    top_ids = {t["id"] for t in top}
    still_open = [i for i in _open_items(advice) if i["id"] not in top_ids]
    sections = {k: {kk: vv for kk, vv in v.items() if kk != "raw"} for k, v in snap.get("sections", {}).items()}
    return {"at": snap.get("at"), "took": snap.get("took"), "running": _running.is_set(),
            "summary": today.get("summary", "") if top or today.get("date") == date.today().isoformat() else "",
            "top": top, "still_open": still_open, "sections": sections}


# ---- endpoints ----------------------------------------------------------------------------------
@router.get("/state")
async def state(fresh: int = 0) -> dict:
    snap = _load(STATE_FILE, {})
    if fresh or not snap.get("at") or time.time() - snap["at"] > STALE_AFTER:
        _refresh_in_background("opened" if not fresh else "asked")
    return _state()


@router.post("/refresh")
async def do_refresh() -> dict:
    _refresh_in_background("refresh button")
    return {"running": True}


@router.post("/item")
async def set_item(request: Request) -> dict:
    body = await request.json()
    status = str(body.get("status", ""))
    if status not in ("done", "dropped", "open"):
        raise HTTPException(400, "status must be done, dropped or open")
    with _lock:
        advice = _load(ADVICE_FILE, {"items": {}})
        it = advice["items"].get(str(body.get("id", "")))
        if not it:
            raise HTTPException(404, "No such recommendation.")
        it["status"] = status
        it["closed"] = date.today().isoformat() if status != "open" else ""
        _save(ADVICE_FILE, advice)
    return _state()


BRIEF_PROMPT = """You are Jarvis, a British butler-style AI assistant, speaking out loud to the user
("sir"). Using ONLY the facts and the advisor's actions below, give the morning check in 4-6 short
spoken sentences: greeting, weather, anything on the calendar, email, then the top actions (the
first one most of all), and mention any recommendation that has been open 3 or more days. Never
state a number or name that isn't in the facts; say a part is unavailable if it is. End by offering
to do or schedule the first action. No lists, no markdown."""


def brief_text() -> str:
    st = _state()
    snap = _load(STATE_FILE, {})
    acts = "\n".join(f"{i + 1}. {t['title']} - {t.get('why', '')}" + (f" (open {t['days_open']} days)"
                                                                      if t.get("nag") else "")
                     for i, t in enumerate(st["top"])) or "(no actions today)"
    older = "\n".join(f"- {t['title']} (open {t['days_open']} days)" for t in st["still_open"] if t.get("nag"))
    return _ask_llm(BRIEF_PROMPT, f"FACTS\n{_facts_text(snap)}\n\nADVISOR SUMMARY: {st['summary']}\n"
                                  f"TOP ACTIONS\n{acts}\nSTILL OPEN 3+ DAYS\n{older or '(none)'}", 400).strip()


@router.post("/brief")
async def brief() -> dict:
    import asyncio

    if not _load(STATE_FILE, {}).get("at"):
        await asyncio.to_thread(refresh, "brief")
    text = await asyncio.to_thread(brief_text)
    return {"text": text}


# ---- code runner charts (2026-11-29): the pictures a run_code run made, shown in the chat ---------
_RUN_RE = re.compile(r"^run-\d{8}-\d{6}-[0-9a-f]{6}$")
_CODE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif",
               ".webp": "image/webp", ".svg": "image/svg+xml"}


@router.get("/code-file/{run_id}/{name}")
def code_file(run_id: str, name: str):
    from fastapi.responses import FileResponse

    kind = _CODE_TYPES.get(Path(name).suffix.lower())
    if not kind or not _RUN_RE.match(run_id) or "/" in name or "\\" in name or name.startswith("."):
        raise HTTPException(404, "No such file.")
    runs = (ROOT / "code-runner" / "runs").resolve()
    p = (runs / run_id / name).resolve()
    if runs not in p.parents or not p.is_file():
        raise HTTPException(404, "No such file.")
    headers = {"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'"} if kind == "image/svg+xml" else {}
    return FileResponse(p, media_type=kind, headers=headers)


# ---- chat titles (2026-11-29, "Edit & regenerate": automatic titles like ChatGPT's) --------------
TITLE_PROMPT = """Write a short title (2 to 6 words) for a chat that starts with the exchange below.
Plain words, Title Case, no quotes, no full stop, no emoji. Answer with the title only."""


@router.post("/title")
def chat_title(body: dict) -> dict:
    """Plain def (worker thread). body: {"question": ..., "answer": ...} - the first exchange."""
    q = str(body.get("question", ""))[:600]
    a = str(body.get("answer", ""))[:400]
    if not q.strip():
        return {"title": ""}
    try:
        text = _ask_llm(TITLE_PROMPT, f"User: {q}\nJarvis: {a}", 40)
    except Exception:  # noqa: BLE001
        return {"title": ""}
    line = next((x for x in text.strip().splitlines() if x.strip()), "")
    title = re.sub(r"^(title\s*:\s*)", "", line.strip().strip('"\'*# '), flags=re.I).rstrip(".")
    return {"title": title[:60] if 1 < len(title) <= 80 else ""}


# ---- live PC health (2026-11-29, "update the pc health in real time") ----------------------------
# The same bars as the morning check-up (same names and limits), read live in well under a second,
# so the PC health tile can update every few seconds while it's on screen.
_live_lock = threading.Lock()
_live_cache: dict = {"at": 0.0, "bars": []}
_wifi_cache: dict = {"at": 0.0, "signal": None}
_nvml: dict = {"handle": None, "tried": False}


def _gpu_temp() -> int | None:
    try:
        import pynvml

        if not _nvml["tried"]:
            _nvml["tried"] = True
            pynvml.nvmlInit()
            _nvml["handle"] = pynvml.nvmlDeviceGetHandleByIndex(0)
        if _nvml["handle"] is None:
            return None
        return int(pynvml.nvmlDeviceGetTemperature(_nvml["handle"], 0))
    except Exception:  # noqa: BLE001 - no NVIDIA card or driver
        return None


def _wifi_signal() -> int | None:
    if time.time() - _wifi_cache["at"] < 15:
        return _wifi_cache["signal"]
    sig = None
    try:
        import subprocess

        out = subprocess.run(["netsh", "wlan", "show", "interfaces"], capture_output=True, text=True,
                             timeout=4, creationflags=0x08000000).stdout
        m = re.search(r"^\s*Signal\s*:\s*(\d+)%", out, re.M)
        sig = int(m.group(1)) if m else None
    except Exception:  # noqa: BLE001
        sig = None
    _wifi_cache.update(at=time.time(), signal=sig)
    return sig


def live_pc_bars() -> list[dict]:
    import psutil

    with _live_lock:
        if time.time() - _live_cache["at"] < 1.5:          # several tiles asking at once
            return _live_cache["bars"]
        bars = []
        cpu = psutil.cpu_percent(interval=None)            # since the last call (first call: since start)
        bars.append(_bar("Processor", cpu, f"{cpu:.0f}% busy", 75, 90))
        vm = psutil.virtual_memory()
        bars.append(_bar("Memory", vm.percent, f"{vm.used / 2**30:.0f} of {vm.total / 2**30:.0f} GB", 80, 92))
        for part in psutil.disk_partitions(all=False):
            if "fixed" not in (part.opts or ""):          # built-in drives only (no USB sticks, DVDs)
                continue
            try:
                du = psutil.disk_usage(part.mountpoint)
            except OSError:
                continue
            letter = part.mountpoint.rstrip("\\")
            bars.append(_bar(f"Drive {letter}", du.percent,
                             f"{du.free / 2**30:.0f} GB free of {du.total / 2**30:.0f} GB", 85, 95))
            if sum(b["label"].startswith("Drive") for b in bars) >= 2:
                break
        batt = psutil.sensors_battery()
        if batt is not None:
            health = re.search(r"Battery health (\d+)%",
                               (_load(STATE_FILE, {}).get("sections", {}).get("pc", {}) or {}).get("raw", ""))
            shown = f"{batt.percent:.0f}%" + (" · charging" if batt.power_plugged else "") + \
                (f" · health {health.group(1)}%" if health else "")
            bars.append(_bar("Battery", batt.percent, shown, 30, 15, low_is_bad=True))
        t = _gpu_temp()
        if t is not None:
            bars.append(_bar("Graphics heat", t, f"{t}°C", 80, 90))
        w = _wifi_signal()
        if w is not None:
            bars.append(_bar("Wi-Fi signal", w, f"{w}%", 40, 20, low_is_bad=True))
        _live_cache.update(at=time.time(), bars=bars)
        return bars


@router.get("/pc-live")
def pc_live() -> dict:
    """Plain def: FastAPI runs it on a worker thread, so the readings never hold up the server."""
    try:
        return {"bars": live_pc_bars(), "at": time.time()}
    except Exception as exc:  # noqa: BLE001
        return {"bars": [], "error": exc.__class__.__name__}


# 2026-11-29 ("make the orb the main character when i speak in the app, the pop up should not
# appear"): the app's own voice mode. While it's on, the app touches app-voice-active every few
# seconds, so the voice bar ignores the wake word; when the voice bar hears "Hey Jarvis" (or
# Ctrl+Shift) with the app in front, it leaves app-voice-request.json and the app starts its orb.
@router.post("/voice-active")
async def voice_active() -> dict:
    DATA.mkdir(parents=True, exist_ok=True)
    (DATA / "app-voice-active").write_text(str(time.time()), encoding="utf-8")
    return {"ok": True}


@router.get("/voice-request")
async def voice_request() -> dict:
    f = DATA / "app-voice-request.json"
    try:
        req = json.loads(f.read_text(encoding="utf-8"))
        f.unlink()
    except (OSError, ValueError):
        return {"pending": False}
    if time.time() - float(req.get("at", 0)) > 15:          # stale: the app wasn't open
        return {"pending": False}
    return {"pending": True, "text": str(req.get("text", ""))[:500]}


@router.post("/listen")
async def listen() -> dict:
    """The command center's orb: open the voice bar and listen (same as Ctrl+Shift)."""
    INBOX.mkdir(parents=True, exist_ok=True)
    (INBOX / f"{time.time():.3f}-listen.json").write_text(json.dumps({"listen": True}), encoding="utf-8")
    return {"ok": True}
