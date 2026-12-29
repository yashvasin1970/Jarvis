"""Jarvis looking after himself (2026-12-06, the user: "can u make jarvis change and heal himself" -> "Both").

The self-doctor (a background thread in the server):

* every minute: reads new lines of logs/self-heal.log - every fix any part of Jarvis made (the
  start script restarting a stuck server, the voice bar or tray icon, the voice engine standing
  in for a file Smart App Control blocked, ...) - and TELLS the user: a Windows notification on
  the PC and a notification on the phone (through Jarvis Lite), a few fixes at a time;
* every 10 minutes (first ~1.5 minutes after start): checks the phone link (Tailscale and its
  "serve" to this server), the Jarvis Lite app, the voice engine's log, memory and disk.
  What it can fix safely it fixes (Tailscale serve gone -> sets it up again, exactly as installed)
  and logs; what it can't fix it tells the user about, at most once a day per problem.

Never changes security settings (Smart App Control, McAfee) and never turns Tailscale on by itself
(off can be the user's choice) - those it only reports.

Also here: the user's quick buttons (data/quick-buttons.json), which "change_myself" edits after
the user's OK and the chat home screen and the phone app show.

* GET  /v1/self/doctor          the last check (problems, fixes) - read by "check yourself"
* POST /v1/self/doctor/run      check now (x-access-code from jarvis-lite/ACCESS-CODE.txt)
* GET  /v1/self/buttons         the quick buttons
"""

from __future__ import annotations

import hmac
import json
import re
import logging
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/v1/self", tags=["self"])

ROOT = Path(__file__).resolve().parents[4]
LOGS = ROOT / "logs"
DATA = ROOT / "data"
LITE = ROOT / "jarvis-lite"
HEAL_LOG = LOGS / "self-heal.log"
STATE = DATA / "doctor-state.json"
BUTTONS = DATA / "quick-buttons.json"
TAILSCALE = Path(r"C:\Program Files\Tailscale\tailscale.exe")
_NO_WINDOW = 0x08000000

_last: dict[str, Any] = {"checked_at": None, "fixed": [], "problems": [], "ok": []}
_lock = threading.Lock()
_started = False


# ---- small helpers -------------------------------------------------------------------------------
def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8-sig").strip()
    except OSError:
        return ""


def _setting(name: str, default: str = "") -> str:
    for line in _read(ROOT / "JARVIS-SETTINGS.txt").splitlines():
        k, _, v = line.partition("=")
        if v.strip() and not k.strip().startswith("#") and k.strip() == name:
            return v.strip()
    return default


def _load_state() -> dict:
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_state(st: dict) -> None:
    try:
        DATA.mkdir(parents=True, exist_ok=True)
        STATE.write_text(json.dumps(st, indent=1), encoding="utf-8")
    except OSError:
        pass


def heal_log(text: str) -> None:
    try:
        LOGS.mkdir(exist_ok=True)
        with HEAL_LOG.open("a", encoding="utf-8") as f:
            f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S}  {text}\n")
    except OSError:
        pass


def _get(url: str, headers: dict | None = None, timeout: float = 12) -> int:
    try:
        req = urllib.request.Request(url, headers={"user-agent": "jarvis-self-doctor", **(headers or {})})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code
    except Exception:  # noqa: BLE001 - not reachable
        return 0


def _run(args: list[str], timeout: float = 25) -> tuple[int, str]:
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=timeout, creationflags=_NO_WINDOW)
        return r.returncode, (r.stdout or "") + (r.stderr or "")
    except Exception as exc:  # noqa: BLE001
        return -1, str(exc)


# ---- telling the user ----------------------------------------------------------------------------
def _toast(title: str, text: str) -> None:
    def esc(s: str) -> str:
        return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")
    xml = (f'<toast><visual><binding template="ToastGeneric"><text>{esc(title)}</text>'
           f"<text>{esc(text)}</text></binding></visual></toast>")
    script = (
        "$ErrorActionPreference = 'Stop'\n"
        "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null\n"
        "[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null\n"
        "$x = New-Object Windows.Data.Xml.Dom.XmlDocument\n"
        f"$x.LoadXml('{xml.replace(chr(39), chr(39) * 2)}')\n"
        "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('OpenJarvis.Jarvis').Show("
        "(New-Object Windows.UI.Notifications.ToastNotification $x))\n")
    code, out = _run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script], timeout=30)
    if code != 0:
        logger.warning("Self-doctor PC notification failed: %s", out[:200])


def _phone(title: str, text: str) -> bool:
    site, code = _read(LITE / "URL.txt"), _read(LITE / "ACCESS-CODE.txt")
    if not site or not code:
        return False
    try:
        req = urllib.request.Request(site.rstrip("/") + "/api/notify", method="POST",
                                     data=json.dumps({"title": title, "text": text}).encode("utf-8"),
                                     headers={"content-type": "application/json", "x-access-code": code,
                                              "user-agent": "jarvis-self-doctor"})
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status == 200
    except Exception:  # noqa: BLE001 - phone side not reachable; the PC notification still shows
        return False


def tell(title: str, text: str) -> None:
    text = text[:180]
    _toast(title, text)
    phone = _phone(title, text)
    logger.warning("Self-doctor told the user (PC%s): %s - %s", " + phone" if phone else ", phone not reached",
                   title, text)


# ---- 1. announce new fixes from logs/self-heal.log --------------------------------------------------
_QUIET = ("Restarting as asked",)          # the user asked for it: not news


def _plain(line: str) -> str:
    text = line[20:].strip() if len(line) > 20 and line[:4].isdigit() else line.strip()
    if text.startswith("Jarvis had stopped answering"):
        return "he had stopped answering for a few minutes, so he restarted himself"
    return text.rstrip(".")


def announce_new_fixes() -> None:
    st = _load_state()
    try:
        size = HEAL_LOG.stat().st_size
    except OSError:
        return
    pos = st.get("heal_pos")
    if pos is None or pos > size:            # first run ever: start from now; or the log was rotated
        st["heal_pos"] = size if pos is None else 0
        _save_state(st)
        if pos is None:
            return
        pos = 0
    if size == pos:
        return
    with HEAL_LOG.open("rb") as f:
        f.seek(pos)
        new = f.read().decode("utf-8", errors="ignore")
    st["heal_pos"] = size
    _save_state(st)
    lines = [ln for ln in new.splitlines() if ln.strip() and not any(q in ln for q in _QUIET)]
    if not lines:
        return
    items = [_plain(ln) for ln in lines][-4:]
    if len(items) == 1:
        tell("Jarvis fixed himself", items[0][:1].upper() + items[0][1:] + ".")
    else:
        tell(f"Jarvis fixed {len(lines)} things", "; ".join(items) + ".")


# ---- 2. the checks --------------------------------------------------------------------------------
def _check_phone_link(fixed: list, problems: list, ok: list, fix: bool) -> None:
    url = _read(LITE / "PC-VOICE-URL.txt")
    if not url or not TAILSCALE.exists():
        return                                                  # the phone link isn't set up
    code, out = _run([str(TAILSCALE), "status", "--json"])
    try:
        state = json.loads(out).get("BackendState", "") if code == 0 else ""
    except ValueError:
        state = ""
    if state != "Running":
        problems.append(("tailscale-off", "Tailscale is off or signed out on this PC, so the phone app can't "
                         "reach me (my voice, files and PC controls on the phone). Open Tailscale from the "
                         "taskbar and connect."))
        return
    port = _setting("PORT", "8000") or "8000"
    target = f"http://127.0.0.1:{port}"
    code, out = _run([str(TAILSCALE), "serve", "status", "--json"])
    if target not in out:
        if fix:
            c2, o2 = _run([str(TAILSCALE), "serve", "--bg", "--https=443", target], timeout=40)
            if c2 == 0:
                heal_log("The phone link (Tailscale serve) had gone; set it up again.")
                fixed.append("set the phone link up again")
            else:
                problems.append(("serve", "The phone link (Tailscale serve) is gone and setting it up again "
                                 f"failed: {o2.strip()[:120]}"))
                return
        else:
            problems.append(("serve", "The phone link (Tailscale serve) is gone."))
            return
    if _get(url.rstrip("/") + "/health", timeout=15) == 200:
        ok.append("phone link")
    else:
        problems.append(("link-down", "The phone link is set up but doesn't answer right now; it usually comes "
                         "back by itself within a few minutes."))


def _check_lite(problems: list, ok: list) -> None:
    site, code = _read(LITE / "URL.txt"), _read(LITE / "ACCESS-CODE.txt")
    if not site or not code:
        return
    status = _get(site.rstrip("/") + "/api/ping", {"x-access-code": code}, timeout=15)
    if status == 200:
        ok.append("phone app")
    elif status == 0:
        problems.append(("lite-net", "I can't reach the phone app's server (Cloudflare) - probably the internet."))
    else:
        problems.append(("lite-http", f"The phone app's server answered with an error ({status})."))


def _check_voice_log(problems: list, ok: list) -> None:
    """New trouble in this run's error log that the voice can't fix by itself."""
    st = _load_state()
    log = LOGS / "jarvis-server.err.log"
    try:
        size = log.stat().st_size
    except OSError:
        return
    pos = st.get("err_pos", 0)
    if pos > size:
        pos = 0                                                 # a new run: a new log
    with log.open("rb") as f:
        f.seek(pos)
        new = f.read().decode("utf-8", errors="ignore")
    st["err_pos"] = size
    _save_state(st)
    for line in new.splitlines():
        if "Voice libraries didn't load (try 5" in line or ("kokoro" in line.lower() and "Application Control" in line
                                                            and "stand-in" not in line):
            problems.append(("voice-blocked", "My speaking voice couldn't load (Smart App Control blocked a file I "
                             "can't stand in for). Tell Claude: 'Jarvis voice is blocked' to fix it."))
            return
        if "CUDA out of memory" in line:
            problems.append(("gpu-memory", "The graphics card ran out of memory for my voice; closing games or big "
                             "apps helps."))
            return
    ok.append("voice log")


def _check_pc(problems: list) -> None:
    try:
        import psutil
        avail = psutil.virtual_memory().available
        if avail < 1.0 * 1024 ** 3:
            problems.append(("memory", f"The PC is very low on memory ({avail / 1024 ** 3:.1f} GB free), which "
                             "makes me slow. Closing big apps helps."))
    except Exception:  # noqa: BLE001
        pass
    try:
        free_c = shutil.disk_usage("C:\\").free
        if free_c < 5 * 1024 ** 3:
            problems.append(("disk", f"Drive C: is nearly full ({free_c / 1024 ** 3:.1f} GB free)."))
    except OSError:
        pass


def run_checks(fix: bool = True, notify: bool = True) -> dict:
    with _lock:
        fixed: list[str] = []
        problems: list[tuple[str, str]] = []
        ok: list[str] = []
        for step in (lambda: _check_phone_link(fixed, problems, ok, fix), lambda: _check_lite(problems, ok),
                     lambda: _check_voice_log(problems, ok), lambda: _check_pc(problems)):
            try:
                step()
            except Exception:  # noqa: BLE001 - one broken check never stops the others
                logger.warning("Self-doctor check failed", exc_info=True)
        if notify:
            st, today = _load_state(), datetime.now().strftime("%Y-%m-%d")
            told = st.get("told", {})
            fresh = [(k, t) for k, t in problems if told.get(k) != today]
            if fresh:
                for k, _ in fresh:
                    told[k] = today
                st["told"] = told
                _save_state(st)
                tell("Jarvis needs a hand", " ".join(t for _, t in fresh))
        _last.update({"checked_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "fixed": fixed,
                      "problems": [t for _, t in problems], "ok": ok})
        return dict(_last)


# ---- 3. daily / weekly jobs (2026-12-06, "add all"): notes index, backup, deadline radar ------------
def _json_in(text: str):
    m = re.search(r"\{.*\}", text or "", re.S)
    try:
        return json.loads(m.group(0)) if m else None
    except ValueError:
        return None


# Gmail {a b c} = any of these words. (Quoted phrases get stripped by check_email, and Gmail then read
# 'a OR last date OR ...' as AND-ed groups, which found nothing; fixed 2026-12-06.)
_DEADLINE_SEARCH = "{deadline deadlines hackathon registration register submission submit exam assignment due}"


def scan_deadlines(notify: bool = True) -> dict:
    """Gmail (last 3 weeks, deadline-like mail) + calendar (next 30 days) -> data/deadlines.json."""
    from openjarvis.server import command_router as cr
    from openjarvis.tools import jarvis_more as jm

    tools = cr._tools()
    today = datetime.now().strftime("%A %Y-%m-%d")
    st_mail, mails = cr._run_tool(tools, "check_email", {"search": _DEADLINE_SEARCH, "unread_only": False,
                                                          "days": 21, "max_results": 25})
    st_cal, cal = cr._run_tool(tools, "calendar_events", {"start": "today", "days": 30})
    mails = mails if st_mail == "ok" else ""
    cal = cal if st_cal == "ok" else ""
    pick = _json_in(cr._ask_llm(
        "You find DEADLINES for a student: hackathons, assignments, exams, forms, registrations, applications, "
        f"fees, submissions. Today is {today}. From the email LIST and CALENDAR below: (1) the ids (like I1234) of "
        "at most 8 emails whose subject suggests a deadline or date the user must act by; (2) deadlines you can "
        "already see with an explicit date (calendar events that are exams/submissions/deadlines, or a date in a "
        "subject). Never invent dates. JSON only: "
        '{"read": ["I1234"], "deadlines": [{"title": "short, e.g. Smart India Hackathon registration", '
        '"due": "YYYY-MM-DD", "time": "HH:MM or empty"}]}',
        f"EMAIL LIST:\n{mails[:6000] or '(none)'}\n\nCALENDAR:\n{cal[:4000] or '(none)'}", max_tokens=800)) or {}
    found = list(pick.get("deadlines") or [])
    ids = [i for i in (pick.get("read") or []) if re.fullmatch(r"[A-Za-z0-9_-]{2,40}", str(i))][:8]
    bodies = []
    for i in ids:
        s, txt = cr._run_tool(tools, "read_email", {"email_id": i}) if "read_email" in tools else ("", "")
        if s == "ok":
            bodies.append(txt[:2500])
    if bodies:
        got = _json_in(cr._ask_llm(
            f"Extract DEADLINES (date the user must act by) from these emails. Today is {today}. Only dates that "
            "are written in the email (turn 'Dec 20' into this or next year's date, whichever is ahead). Skip "
            "past dates and newsletters/ads. JSON only: "
            '{"deadlines": [{"title": "short", "due": "YYYY-MM-DD", "time": "HH:MM or empty"}]}',
            "\n\n=====\n\n".join(bodies), max_tokens=800)) or {}
        found += list(got.get("deadlines") or [])
    future = [d for d in found if str(d.get("due") or "") >= datetime.now().strftime("%Y-%m-%d")]
    new = jm.merge_deadlines(future, "email/calendar")
    st = _load_state()
    st["deadline_scan"] = datetime.now().strftime("%Y-%m-%d")
    _save_state(st)
    logger.warning("Deadline scan: %d emails listed, %d read, %d new deadlines", mails.count("\n") if mails else 0,
                   len(bodies), new)
    if notify:
        warn_deadlines()
    return {"emails": len(ids), "new": new}


def warn_deadlines(force: bool = False) -> None:
    from openjarvis.tools import jarvis_more as jm

    st, today = _load_state(), datetime.now().strftime("%Y-%m-%d")
    if st.get("deadline_warned") == today and not force:
        return
    soon = jm.upcoming(3)
    st["deadline_warned"] = today
    _save_state(st)
    if soon:
        tell("Deadlines coming up", "; ".join(jm.nice_due(d) for d in soon[:4]) + ".")


def _resume_upgrade_check() -> None:
    """2026-12-15: if a self-upgrade is stuck at "applying" (its guard was stopped during the restart),
    start the guard again in check-only mode once Jarvis is up."""
    import subprocess
    root = Path.home() / "OpenJarvis"
    try:
        hist = json.loads((root / "data" / "upgrades.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    items = hist if isinstance(hist, list) else list(hist.values())
    if not items:
        return
    h = items[-1]
    if h.get("status") != "applying" or h.get("check_resumed"):
        return
    try:
        changed = datetime.strptime(h.get("updated", ""), "%Y-%m-%d %H:%M").timestamp()
    except ValueError:
        return
    if time.time() - changed < 12 * 60:           # give the first guard time to finish by itself
        return
    if time.time() - changed > 24 * 3600:
        # 2026-12-25: a check that was cut off days ago must never run now: when it finds a problem it puts the files of
        # THAT day back, over everything newer. Jarvis has been running with this upgrade since, so it is settled.
        h["status"], h["updated"] = "applied", time.strftime("%Y-%m-%d %H:%M")
        h["note"] = (str(h.get("note", "")) + " (Its check was cut off; it has been running since, so it is kept.)").strip()
        (root / "data" / "upgrades.json").write_text(json.dumps(hist, indent=1), encoding="utf-8")
        logger.info("Self-upgrade %s: old unfinished check closed, upgrade kept", h.get("id"))
        return
    out = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                          # (not itself: its own command line holds the word too, so this never came to 0 and a new
                          # PowerShell started every minute for a week; 2026-12-25)
                          "(Get-CimInstance Win32_Process | Where-Object { $_.ProcessId -ne $PID -and"
                          " $_.CommandLine -match 'upgrade_guard' } | Measure-Object).Count"],
                         capture_output=True, text=True, timeout=60,
                         creationflags=0x08000000).stdout.strip()
    if out not in ("", "0"):
        return
    h["check_resumed"] = time.strftime("%Y-%m-%d %H:%M")
    (root / "data" / "upgrades.json").write_text(json.dumps(hist, indent=1), encoding="utf-8")
    import sys as _sys
    _sys.path.insert(0, str(root / "self-upgrade"))
    import upgrade_confirm
    upgrade_confirm.start_guard(h["id"], "check")
    logger.warning("Self-upgrade %s was stuck at applying; started its check again", h["id"])


_app: Any = None


def _agent() -> Any:
    return getattr(getattr(_app, "state", None), "agent", None)


def _daily_jobs(n: int) -> None:
    from openjarvis.tools import jarvis_more as jm

    # 2026-12-15: finish a self-upgrade check that was cut off; daily internet learning
    if n >= 2:
        try:
            _resume_upgrade_check()
        except Exception:  # noqa: BLE001
            logger.warning("Resuming the upgrade check failed", exc_info=True)
        try:
            from openjarvis.tools import jarvis_learn
            jarvis_learn.daily_due()
        except Exception:  # noqa: BLE001
            logger.warning("Daily learning check failed", exc_info=True)
        try:
            from openjarvis.tools import jarvis_calls      # calls to the user + missed calls (2026-12-23)
            jarvis_calls.tick(n)
        except Exception:  # noqa: BLE001
            logger.warning("Call check failed", exc_info=True)
        try:
            from openjarvis.tools import jarvis_deep      # his neural network's daily practice (2026-12-23)
            jarvis_deep.daily(n, _agent())
        except Exception:  # noqa: BLE001
            logger.warning("Deep practice check failed", exc_info=True)

    st = _load_state()
    now = datetime.now()
    # notes index: 5 minutes after start, then every 6 hours (only changed files are read)
    if n == 3 or (n > 3 and n % 360 == 3):
        threading.Thread(target=jm.build_index, name="notes-index", daemon=True).start()
    # the phone app's copy of memory, notes and email, for when this PC is off (only if the user turned it on)
    if n >= 5 and n % 15 == 5:
        from openjarvis.server import cloud_copy
        cloud_copy.start_run()
    # deadline radar: once a day, after the morning gathering time (default 07:00) + 10 minutes
    try:
        hh, mm = (int(x) for x in _setting("COMMAND_SCOUT_AT", "07:00").split(":")[:2])
    except ValueError:
        hh, mm = 7, 0
    due_time = now.replace(hour=hh, minute=mm) + timedelta(minutes=10)
    if n >= 4 and st.get("deadline_scan") != now.strftime("%Y-%m-%d") and now >= due_time:
        try:
            scan_deadlines()
        except Exception:  # noqa: BLE001
            logger.warning("Deadline scan failed", exc_info=True)
            st = _load_state()
            st["deadline_scan"] = now.strftime("%Y-%m-%d")      # try again tomorrow, not every minute
            _save_state(st)
    # weekly backup (first one ~10 minutes after the first start)
    last = st.get("backup_at", 0)
    if n >= 8 and time.time() - last > 7 * 86400:
        st["backup_at"] = time.time()
        _save_state(st)
        try:
            r = jm.run_backup()
            if r["failed"]:
                tell("Backup needs a look", f"Weekly backup: {r['copied']} files copied, {r['failed']} couldn't be "
                     "copied (open or locked?). Ask me 'backup status'.")
            elif r["copied"]:
                tell("Weekly backup done", f"{r['copied']} new or changed files ({r['mb']} MB) copied to OneDrive\\"
                     "Jarvis Backup. Everything else was already safe.")
        except Exception:  # noqa: BLE001
            logger.warning("Backup failed", exc_info=True)


def _loop() -> None:
    time.sleep(90)
    n = 0
    while True:
        try:
            announce_new_fixes()
            if n % 10 == 0:
                run_checks()
                announce_new_fixes()                            # tell about what the checks just fixed
            _daily_jobs(n)
        except Exception:  # noqa: BLE001
            logger.warning("Self-doctor loop error", exc_info=True)
        n += 1
        time.sleep(60)


def start(app: Any = None) -> None:
    global _app
    _app = app
    global _started
    if _started:
        return
    _started = True
    st = _load_state()
    if st.get("heal_pos") is None:               # first start ever: announce fixes from now on
        try:
            st["heal_pos"] = HEAL_LOG.stat().st_size
        except OSError:
            st["heal_pos"] = 0
        _save_state(st)
    threading.Thread(target=_loop, name="jarvis-self-doctor", daemon=True).start()


# ---- endpoints -----------------------------------------------------------------------------------
@router.get("/doctor")
def doctor() -> dict:
    return dict(_last)


@router.post("/doctor/run")
def doctor_run(request: Request) -> dict:
    want = _read(LITE / "ACCESS-CODE.txt")
    if not want or not hmac.compare_digest(request.headers.get("x-access-code", ""), want):
        raise HTTPException(status_code=401, detail="Wrong access code")
    out = run_checks(fix=True, notify=False)
    announce_new_fixes()
    return out


@router.get("/buttons")
def buttons() -> dict:
    try:
        items = json.loads(BUTTONS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        items = []
    clean = [{"label": str(b.get("label", ""))[:24], "message": str(b.get("message", ""))[:300]}
             for b in items if isinstance(b, dict) and b.get("label") and b.get("message")]
    return {"buttons": clean[:12]}
