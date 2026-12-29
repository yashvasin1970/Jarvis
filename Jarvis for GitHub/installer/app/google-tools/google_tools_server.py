"""Jarvis Gmail + Google Calendar tools, as a minimal MCP server over stdio.
(Reading is read-only. Since 2026-11-23 Jarvis can also save Gmail DRAFTS - never send - and open
a pre-filled Google Calendar event for the user to save: see save_email_draft/add_calendar_event.)

The "simple" setup the user chose on 2026-11-07, without a Google Cloud app:
  - Gmail through IMAP with a Google "app password" (imaplib; mailboxes are opened
    read-only and messages fetched with BODY.PEEK, so nothing is marked as read)
  - Calendar through the calendar's "secret address in iCal format" (read-only feed)

Credentials: GOOGLE-ACCOUNT.txt in the Jarvis folder, filled in by the user
(never pasted into chat). It's read on every call, so no restart is needed after filling it.

Tools: check_email, read_email, calendar_events. Runs in google-tools\\.venv
(icalendar, recurring-ical-events, tzdata). Speaks JSON-RPC 2.0 on stdin/stdout.
"""

from __future__ import annotations

import email
import html
import imaplib
import json
import os
import re
import sys
import time
import urllib.request
from datetime import date, datetime, timedelta
from email import policy
from pathlib import Path
from zoneinfo import ZoneInfo

PROTOCOL = "2025-06-18"
# The Jarvis folder (this file is in its google-tools\ subfolder), so it works wherever
# Jarvis is installed (also from the setup kit for other PCs).
ROOT = Path(__file__).resolve().parent.parent
CRED_FILE = ROOT / "GOOGLE-ACCOUNT.txt"


def _local_tz():
    """This PC's time zone: start-jarvis.ps1 passes its IANA name; else the current UTC offset."""
    try:
        return ZoneInfo(os.environ.get("OPENJARVIS_TIMEZONE") or "")
    except Exception:  # noqa: BLE001  (unset or unknown name)
        return datetime.now().astimezone().tzinfo


TZ = _local_tz()
SETUP_HINT = (f"Gmail/Calendar isn't set up yet: the user fills in {CRED_FILE} "
              "(steps in 'How to use Jarvis.txt').")


def creds() -> dict:
    out = {}
    if CRED_FILE.exists():
        for line in CRED_FILE.read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                out[k.strip().upper()] = v.strip().strip("\"'").strip()
    # 2026-12-29: that file was once overwritten with other text; Jarvis's own Gmail connection (Data sources) still had the sign-in
    if not (out.get("GMAIL_ADDRESS") and out.get("GMAIL_APP_PASSWORD")):
        try:
            d = json.loads((Path.home() / ".openjarvis" / "connectors" / "gmail_imap.json").read_text(encoding="utf-8"))
            if d.get("email") and d.get("password"):
                out["GMAIL_ADDRESS"], out["GMAIL_APP_PASSWORD"] = str(d["email"]), str(d["password"])
        except (OSError, ValueError, AttributeError):
            pass
    return out


# ---- Gmail ---------------------------------------------------------------------------------

def _imap():
    c = creds()
    addr, pw = c.get("GMAIL_ADDRESS", ""), c.get("GMAIL_APP_PASSWORD", "").replace(" ", "")
    if not addr or not pw:
        raise LookupError(SETUP_HINT)
    m = imaplib.IMAP4_SSL("imap.gmail.com", 993, timeout=30)
    try:
        m.login(addr, pw)
    except imaplib.IMAP4.error as exc:
        raise LookupError("Gmail refused the sign-in. Check the address and app password in "
                          "GOOGLE-ACCOUNT.txt (an app password is 16 letters; your normal "
                          f"password won't work). ({exc})") from None
    return m


# Speed-up (2026-11-09): signing in to Gmail took ~1.5-2 s on every check. The signed-in
# connection is now kept and reused (checked with NOOP first; a new sign-in if it dropped,
# after 20 idle minutes, or if the saved account details changed). Still read-only.
_session: dict = {"m": None, "at": 0.0, "key": None, "all": None}


def _session_key() -> tuple:
    c = creds()
    return (c.get("GMAIL_ADDRESS", ""), c.get("GMAIL_APP_PASSWORD", "").replace(" ", ""))


def _drop_session() -> None:
    m, _session["m"] = _session["m"], None
    _session["all"] = None
    if m is not None:
        try:
            m.logout()
        except Exception:  # noqa: BLE001
            pass


def _imap_session():
    key = _session_key()
    m = _session["m"]
    if m is not None and _session["key"] == key and time.time() - _session["at"] < 20 * 60:
        if time.time() - _session["at"] < 120:           # used moments ago: just use it
            _session["at"] = time.time()                 # (_with_session signs in again if it broke)
            return m
        try:
            if m.noop()[0] == "OK":
                _session["at"] = time.time()
                return m
        except Exception:  # noqa: BLE001
            pass
    _drop_session()
    m = _imap()
    _session.update(m=m, at=time.time(), key=key)
    return m


def _with_session(work):
    """Run work(m) on the kept connection; if the connection broke, sign in again once."""
    try:
        return work(_imap_session())
    except LookupError:
        raise
    except (imaplib.IMAP4.abort, OSError, EOFError):
        _drop_session()
        return work(_imap_session())


def _all_mail(m) -> str:
    if _session.get("m") is m and _session.get("all"):
        return _session["all"]
    name = _find_all_mail(m)
    if _session.get("m") is m:
        _session["all"] = name
    return name


def _find_all_mail(m) -> str:
    typ, boxes = m.list()
    for b in boxes or []:
        s = b.decode("utf-8", "replace")
        if "\\All" in s:
            return '"' + s.rsplit(' "/" ', 1)[-1].strip().strip('"') + '"'
    return "INBOX"


def _hdr(v) -> str:
    try:
        return str(email.header.make_header(email.header.decode_header(v or ""))).strip()
    except Exception:  # noqa: BLE001
        return (v or "").strip()


def tool_check_email(search: str = "", unread_only: bool = True, days: int = 3, max_results: int = 10) -> str:
    try:
        return _with_session(lambda m: _check_email(m, search, unread_only, days, max_results))
    except LookupError as exc:
        return str(exc)


def _check_email(m, search: str, unread_only: bool, days: int, max_results: int) -> str:
    box = _all_mail(m) if search else "INBOX"
    m.select(box, readonly=True)
    q = []
    if unread_only:
        q.append("is:unread")
    if days:
        q.append(f"newer_than:{max(1, int(days))}d")
    if search:
        q.append(re.sub(r'["\\]', " ", search))
    query = " ".join(q) or "in:inbox"
    query = query.encode("ascii", "ignore").decode()
    typ, data = m.uid("SEARCH", "X-GM-RAW", f'"{query}"')
    uids = (data[0] or b"").split()
    if not uids:
        return f"No emails found for: {query}."
    total = len(uids)
    uids = uids[-max(1, min(25, int(max_results or 10))):]
    typ, rows = m.uid("FETCH", b",".join(uids), "(BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE)])")
    items = []
    for row in rows:
        if not isinstance(row, tuple):
            continue
        uid = re.search(rb"UID (\d+)", row[0])
        msg = email.message_from_bytes(row[1])
        when = _hdr(msg.get("Date"))
        try:
            when = email.utils.parsedate_to_datetime(when).astimezone(TZ).strftime("%a %d %b %I:%M %p")
        except Exception:  # noqa: BLE001
            pass
        items.append(f"[{'A' if box != 'INBOX' else 'I'}{uid.group(1).decode() if uid else '?'}] "
                     f"{when} | From: {_hdr(msg.get('From'))} | Subject: {_hdr(msg.get('Subject'))}")
    head = f"{total} email(s) match '{query}'" + (f"; newest {len(items)} shown" if total > len(items) else "")
    return head + " (use read_email with the [id] to open one):\n" + "\n".join(reversed(items))


def _text_of(msg) -> str:
    part = msg.get_body(preferencelist=("plain", "html"))
    if part is None:
        return ""
    text = part.get_content()
    if part.get_content_type() == "text/html":
        text = re.sub(r"(?is)<(script|style).*?</\1>", " ", text)
        text = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</tr>", "\n", text)
        text = html.unescape(re.sub(r"<[^>]+>", " ", text))
    return re.sub(r"[ \t]+", " ", re.sub(r"\n\s*\n+", "\n\n", text)).strip()


def tool_read_email(email_id: str) -> str:
    mid = (email_id or "").strip().strip("[]")
    if not re.fullmatch(r"[AI]\d+", mid):
        return "Give the id shown by check_email, like I1234."
    try:
        return _with_session(lambda m: _read_email(m, mid))
    except LookupError as exc:
        return str(exc)


def _read_email(m, mid: str) -> str:
    m.select(_all_mail(m) if mid[0] == "A" else "INBOX", readonly=True)
    typ, rows = m.uid("FETCH", mid[1:], "(BODY.PEEK[])")
    raw = next((r[1] for r in rows if isinstance(r, tuple)), None)
    if not raw:
        return "That email wasn't found."
    msg = email.message_from_bytes(raw, policy=policy.default)
    files = [p.get_filename() for p in msg.iter_attachments() if p.get_filename()]
    body = _text_of(msg)
    if len(body) > 6000:
        body = body[:6000] + "\n[...cut...]"
    return (f"From: {msg.get('From')}\nTo: {msg.get('To')}\nDate: {msg.get('Date')}\n"
            f"Subject: {msg.get('Subject')}\n" + (f"Attachments: {', '.join(files)}\n" if files else "")
            + f"\n{body}")


# ---- Calendar ------------------------------------------------------------------------------

_ics_cache: tuple[float, str, bytes] = (0.0, "", b"")


def _ics() -> bytes:
    global _ics_cache
    url = creds().get("CALENDAR_ICAL_LINK", "")
    if not url:
        raise LookupError(SETUP_HINT)
    if not url.lower().startswith("https://"):
        raise LookupError("The calendar link in GOOGLE-ACCOUNT.txt must start with https://")
    if _ics_cache[1] == url and time.time() - _ics_cache[0] < 300:
        return _ics_cache[2]
    req = urllib.request.Request(url, headers={"User-Agent": "Jarvis-home-assistant"})
    with urllib.request.urlopen(req, timeout=30) as r:
        data = r.read()
    if b"BEGIN:VCALENDAR" not in data[:2000]:
        raise LookupError("The calendar link didn't return a calendar. Use the 'Secret address in "
                          "iCal format' from Google Calendar settings.")
    _ics_cache = (time.time(), url, data)
    return data


def _start_day(start: str) -> date:
    s = (start or "today").strip().lower()
    today = datetime.now(TZ).date()
    if s in ("", "today", "now"):
        return today
    if s == "tomorrow":
        return today + timedelta(days=1)
    if s == "yesterday":
        return today - timedelta(days=1)
    names = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
    for i, n in enumerate(names):
        if s.startswith(n[:3]) and n.startswith(s.replace("next ", "")[:3]):
            return today + timedelta(days=(i - today.weekday()) % 7 or 7)
    return datetime.strptime(s, "%Y-%m-%d").date()


def tool_calendar_events(start: str = "today", days: int = 1, search: str = "") -> str:
    import icalendar
    import recurring_ical_events

    try:
        cal = icalendar.Calendar.from_ical(_ics())
        first = _start_day(start)
    except LookupError as exc:
        return str(exc)
    except ValueError:
        return "Give start as today, tomorrow, a weekday name, or YYYY-MM-DD."
    days = max(1, min(60, int(days or 1)))
    a = datetime.combine(first, datetime.min.time(), TZ)
    b = a + timedelta(days=days)
    rows = []
    for ev in recurring_ical_events.of(cal).between(a, b):
        title = str(ev.get("SUMMARY", "(no title)"))
        if search and search.lower() not in (title + " " + str(ev.get("DESCRIPTION", ""))).lower():
            continue
        s = ev.decoded("DTSTART")
        e = ev.decoded("DTEND") if ev.get("DTEND") else None
        if isinstance(s, datetime):
            s = s.astimezone(TZ) if s.tzinfo else s.replace(tzinfo=TZ)
            e = (e.astimezone(TZ) if e.tzinfo else e.replace(tzinfo=TZ)) if isinstance(e, datetime) else None
            when = s.strftime("%a %d %b %I:%M %p").replace(" 0", " ") + (f"-{e:%I:%M %p}" if e else "")
            key = s
        else:
            when, key = s.strftime("%a %d %b") + " (all day)", datetime.combine(s, datetime.min.time(), TZ)
        where = str(ev.get("LOCATION", "")).strip()
        rows.append((key, f"{when}: {title}" + (f" @ {where}" if where else "")))
    span = first.strftime("%a %d %b") + ("" if days == 1 else f" + {days - 1} more day(s)")
    if not rows:
        return f"No calendar events for {span}" + (f" matching '{search}'." if search else ".")
    return f"Calendar for {span}:\n" + "\n".join(r for _, r in sorted(rows))


# ---- writing (added 2026-11-23, from the user's second Jarvis video) -------------------------
# Drafts only: an email is saved in Gmail's Drafts folder (IMAP APPEND with the same app
# password) and never sent - the user reviews and sends it from Gmail. Calendar events open
# in Google Calendar already filled in; the user clicks Save (the iCal link is read-only and
# writing to the calendar directly would need a Google Cloud app).

EMAIL_RE = re.compile(r"^[^@\s,;<>]+@[^@\s,;<>]+\.[A-Za-z]{2,}$")


def _addresses(value: str) -> list[str]:
    parts = [p.strip().strip("<>") for p in re.split(r"[,;]", value or "") if p.strip()]
    bad = [p for p in parts if not EMAIL_RE.match(p)]
    if bad:
        raise ValueError(f"Not an email address: {', '.join(bad)}. Ask the user for the address, or leave "
                         "'to' empty and they can fill it in.")
    return parts


def _drafts_box(m) -> str:
    typ, boxes = m.list()
    for b in boxes or []:
        s = b.decode("utf-8", "replace")
        if "\\Drafts" in s:
            return '"' + s.rsplit(' "/" ', 1)[-1].strip().strip('"') + '"'
    return '"[Gmail]/Drafts"'


def tool_save_email_draft(subject: str, body: str, to: str = "", cc: str = "", open: bool = False) -> str:  # noqa: A002
    from email.message import EmailMessage
    from email.utils import formatdate, make_msgid

    try:
        to_list, cc_list = _addresses(to), _addresses(cc)
    except ValueError as exc:
        return str(exc)
    sender = creds().get("GMAIL_ADDRESS", "")
    if not sender:
        return SETUP_HINT
    msg = EmailMessage()
    msg["From"] = sender
    if to_list:
        msg["To"] = ", ".join(to_list)
    if cc_list:
        msg["Cc"] = ", ".join(cc_list)
    msg["Subject"] = (subject or "").strip() or "(no subject)"
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain="jarvis.local")
    msg.set_content((body or "").strip() + "\n")

    def work(m):
        box = _drafts_box(m)
        typ, data = m.append(box, "(\\Draft)", imaplib.Time2Internaldate(time.time()), msg.as_bytes())
        if typ != "OK":
            raise RuntimeError(f"Gmail didn't accept the draft ({data})")
        return box

    try:
        _with_session(work)
    except LookupError as exc:
        return str(exc)
    if open:
        os.startfile("https://mail.google.com/mail/u/0/#drafts")
    who = ", ".join(to_list) if to_list else "no recipient yet"
    return (f"Saved in the user's Gmail Drafts (NOT sent): \"{msg['Subject']}\" to {who}. "
            + ("Gmail's Drafts folder is now open. " if open else "")
            + "Tell them it's in Drafts, ready to review and send from Gmail. Jarvis can't send email.")


def _when(text: str) -> tuple[datetime | date, bool]:
    """'2026-11-24 18:30', '2026-11-24T18:30', 'tomorrow 6:30 pm', 'friday 10am', '2026-11-24' ->
    (datetime in the PC's time zone, or a date for all-day events; True if all-day)."""
    s = (text or "").strip().lower()
    s = re.sub(r"^(\d{4}-\d\d-\d\d)t", r"\1 ", s)                       # ISO "2026-11-24T18:30"
    s = re.sub(r"(\d{1,2}:\d{2}):\d{2}(\.\d+)?", r"\1", s)               # drop seconds
    s = re.sub(r"\s*(z|[+-]\d\d:?\d\d)$", "", s)                         # drop a time-zone suffix
    s = re.sub(r"\s+", " ", s).strip()
    m = re.search(r"(?:\bat\s+)?(\d{1,2})(?::(\d{2}))?\s*(am|pm|a\.m\.|p\.m\.)?$", s)
    day_part, hour, minute = s, None, 0
    if m and (m.group(2) or m.group(3)):                                 # it ends with a time
        hour, minute = int(m.group(1)), int(m.group(2) or 0)
        ap = (m.group(3) or "").replace(".", "")
        if ap == "pm" and hour < 12:
            hour += 12
        if ap == "am" and hour == 12:
            hour = 0
        day_part = s[:m.start()].strip().rstrip(",").strip()
    day = _start_day(day_part or "today")
    if hour is None:
        return day, True
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError("bad time")
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=TZ), False


def tool_add_calendar_event(title: str, start: str, end: str = "", details: str = "", location: str = "") -> str:
    import urllib.parse

    try:
        a, all_day = _when(start)
        if end:
            b, _ = _when(end)
        else:
            b = a + (timedelta(days=1) if all_day else timedelta(hours=1))
    except (ValueError, TypeError):
        return ("Give start (and end) like '2026-11-24 18:30', 'tomorrow 6:30 pm' or '2026-11-24' for "
                "an all-day event.")
    if all_day:
        if isinstance(b, datetime):
            b = b.date()
        if b <= a:
            b = a + timedelta(days=1)
        dates = f"{a:%Y%m%d}/{b:%Y%m%d}"
        when = f"{a:%a %d %b} (all day)"
    else:
        if not isinstance(b, datetime):
            b = datetime.combine(b, a.timetz())
        if b <= a:
            b = a + timedelta(hours=1)
        dates = f"{a:%Y%m%dT%H%M%S}/{b:%Y%m%dT%H%M%S}"
        when = a.strftime("%a %d %b, %I:%M %p").replace(" 0", " ") + " to " + b.strftime("%I:%M %p").lstrip("0")
    q = {"action": "TEMPLATE", "text": (title or "").strip() or "Event", "dates": dates,
         "details": (details or "").strip(), "location": (location or "").strip()}
    tz = os.environ.get("OPENJARVIS_TIMEZONE")
    if tz:
        q["ctz"] = tz
    user = creds().get("GMAIL_ADDRESS", "")
    if user:
        q["authuser"] = user                       # the right Google account, if several are signed in
    url = "https://calendar.google.com/calendar/render?" + urllib.parse.urlencode({k: v for k, v in q.items() if v})
    os.startfile(url)
    return (f"Opened Google Calendar in the browser with the event filled in: \"{q['text']}\", {when}"
            + (f", at {q['location']}" if q.get("location") else "") + ". It is NOT saved yet: tell the user "
            "to check it and click Save. (If Google asks them to sign in, they sign in first.)")


TOOLS = {
    "save_email_draft": (tool_save_email_draft, "Write an email and save it in the user's Gmail Drafts "
                         "folder. It is NEVER sent: the user reviews and sends it from Gmail. Use for 'draft "
                         "an email', 'write an email to...', 'save it in my drafts', and when they ask you to "
                         "email something (say it's saved as a draft for them to send). Write a complete, "
                         "well-formatted plain-text email: greeting, short paragraphs, sign-off with the "
                         "user's name if you know it. 'to' only with real email addresses the user gave (or "
                         "their own address); otherwise leave it empty. open=true also opens Gmail's Drafts.",
                         {"subject": {"type": "string"}, "body": {"type": "string", "description": "Plain text."},
                          "to": {"type": "string", "description": "Email addresses, comma separated (optional)."},
                          "cc": {"type": "string"}, "open": {"type": "boolean"}}, ["subject", "body"]),
    "add_calendar_event": (tool_add_calendar_event, "Add an event to the user's Google Calendar: opens Google "
                           "Calendar in the browser with the title, time, details and place filled in, and the "
                           "user clicks Save. start/end like '2026-11-24 18:30' (use the real date), 'tomorrow "
                           "6:30 pm', or just a date for an all-day event; end defaults to one hour later. If "
                           "the user didn't say a time, ask (or use all-day if they said so).",
                           {"title": {"type": "string"}, "start": {"type": "string"}, "end": {"type": "string"},
                            "details": {"type": "string"}, "location": {"type": "string"}}, ["title", "start"]),
    "check_email": (tool_check_email, "List the user's Gmail messages (sender, subject, time, id) "
                    "and how many match in total. Defaults: unread inbox mail from the last 3 days. "
                    "For 'how many unread emails do I have' (all of them) pass days=0. 'search' takes "
                    "Gmail search words, e.g. 'from:amazon', 'subject:invoice', 'exam'. Read-only.",
                    {"search": {"type": "string"}, "unread_only": {"type": "boolean"},
                     "days": {"type": "integer", "description": "How many days back (default 3; 0 = any date)."},
                     "max_results": {"type": "integer", "description": "Default 10, max 25."}}, []),
    "read_email": (tool_read_email, "Read one Gmail message in full, by the id check_email showed "
                   "(like I1234). It is not marked as read.",
                   {"email_id": {"type": "string"}}, ["email_id"]),
    "calendar_events": (tool_calendar_events, "The user's Google Calendar events (read-only): for "
                        "today by default, or a start day (today, tomorrow, a weekday, YYYY-MM-DD) "
                        "and a number of days; optional search word. (To add one: add_calendar_event.)",
                        {"start": {"type": "string"}, "days": {"type": "integer"},
                         "search": {"type": "string"}}, []),
}


def handle(msg: dict) -> dict | None:
    method, mid = msg.get("method"), msg.get("id")
    if mid is None:
        return None
    if method == "initialize":
        result = {"protocolVersion": msg.get("params", {}).get("protocolVersion", PROTOCOL),
                  "capabilities": {"tools": {}}, "serverInfo": {"name": "jarvis-google-tools", "version": "1.0"}}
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
        except Exception as exc:  # noqa: BLE001
            text, err = f"{name} failed: {exc.__class__.__name__}: {exc}", True
        result = {"content": [{"type": "text", "text": text}], "isError": err}
    elif method == "ping":
        result = {}
    else:
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"Unknown method {method}"}}
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def main() -> None:
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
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
