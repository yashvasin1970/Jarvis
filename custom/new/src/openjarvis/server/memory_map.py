"""Memory map (2026-12-08, the user: "i want a memory map", after a video about a shared AI "second brain").

One place for everything Jarvis knows about the user, as a map of small connected memories: people,
places, studies, projects, goals, deadlines, devices, likes and plain facts, all linked to "You".

* Stored in OpenJarvis/data/memory-map.db (SQLite): nodes(kind, title, details, source) + links(a, b, label).
  Titles are unique (case-insensitive), so saying the same thing twice updates one memory.
* Filled from: the memory_map tool (Jarvis remembers when told), what he already knows on this PC
  (D:\\NOTES subjects, deadlines, study plans, YouTube channel, projects - "seed"), the phone app's own
  memories (POST /v1/lite/memory), and quiet learning from the user's chats (an LLM pass every hour over
  new messages; lasting facts only, never passwords/PINs/account numbers).
* Jarvis always sees a short summary: a managed block inside ~/.openjarvis/MEMORY.md (the system prompt
  rebuilds when that file changes), so he knows the user without having to look things up.
* The page /memory-map shows the map (server/memory_map_page.html). Data endpoints answer the PC itself;
  through Tailscale they need the Jarvis Lite access code.
"""

from __future__ import annotations

import json
import logging
import re
import sqlite3
import threading
import time
from datetime import date, datetime
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parents[4]                       # OpenJarvis
DATA = ROOT / "data"
DB = DATA / "memory-map.db"
STATE = DATA / "memory-map-state.json"
INBOX = DATA / "memory-inbox.jsonl"                             # phone questions waiting to be learned from
PAGE = Path(__file__).with_name("memory_map_page.html")
MEMORY_MD = Path.home() / ".openjarvis" / "MEMORY.md"
CHATS = Path.home() / ".openjarvis" / "chats"
START, END = "<!-- memory-map:start (written by Jarvis's memory map; edit the map, not this) -->", "<!-- memory-map:end -->"

KINDS = {
    "me": "You", "person": "People", "study": "Studies", "project": "Projects", "goal": "Goals",
    "deadline": "Deadlines", "place": "Places", "device": "Devices", "preference": "Likes & preferences",
    "fact": "Facts", "idea": "Ideas",
}
_SENSITIVE = re.compile(r"pass(word|code)|\bpin\b|\botp\b|\bcvv\b|card number|account number|ifsc|aadhaar|\bpan\b"
                        r"|api key|secret|\b\d{8,}\b|\b(\d{4}[ -]){3}\d{4}\b", re.I)
_lock = threading.RLock()
DETAILS_MAX = 4000      # 2026-12-09 the user: "add entire details" (was 500 - later facts were cut off)


# ------------------------------------------------------------------ storage
def _con() -> sqlite3.Connection:
    DATA.mkdir(exist_ok=True)
    c = sqlite3.connect(DB, timeout=15)
    c.row_factory = sqlite3.Row
    c.executescript(
        "create table if not exists nodes(id integer primary key, kind text not null, title text not null,"
        " details text not null default '', source text not null default 'chat', created real, updated real,"
        " unique(title collate nocase));"
        "create table if not exists links(a integer not null, b integer not null, label text not null default '',"
        " primary key(a, b));"
        "create table if not exists forgotten(title text primary key collate nocase, at real);")
    return c


def _clean(s, n: int) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip()[:n]


# 2026-12-09 the user ("dont remove"): their OWN contact details from an AI's saved-memory export (phone, email,
# roll number, profile links) are kept. Passwords, OTPs, PINs, card/bank/ID numbers stay blocked everywhere.
_SECRET = re.compile(r"pass(word|code)|\bpin\b|\botp\b|\bcvv\b|card number|account number|ifsc|aadhaar|\bpan\b"
                     r"|api key|secret|\b(\d{4}[ -]){3}\d{4}\b|\b\d{11,}\b", re.I)


def is_sensitive(*texts: str) -> bool:
    return any(_SENSITIVE.search(t or "") for t in texts)


def is_secret(*texts: str) -> bool:
    return any(_SECRET.search(t or "") for t in texts)


def _me(c: sqlite3.Connection) -> int:
    r = c.execute("select id from nodes where kind='me'").fetchone()
    if r:
        return r["id"]
    now = time.time()
    return c.execute("insert into nodes(kind,title,details,source,created,updated) values('me','You','The user - "
                     "everything on the map connects back here.','seed',?,?)", (now, now)).lastrowid


def _find(c: sqlite3.Connection, title: str):
    return c.execute("select * from nodes where title=? collate nocase", (_clean(title, 80),)).fetchone()


def _link(c: sqlite3.Connection, a: int, b: int, label: str = "") -> None:
    if a == b:
        return
    a, b = sorted((a, b))
    c.execute("insert into links(a,b,label) values(?,?,?) on conflict(a,b) do update set label="
              "case when excluded.label<>'' then excluded.label else label end", (a, b, _clean(label, 40)))


def upsert(kind: str, title: str, details: str = "", source: str = "chat", link_to=None, label: str = "",
           replace: bool = False, respect_forgotten: bool = False, allow_contact: bool = False) -> tuple[int, bool]:
    """Add or update one memory. Returns (id, created). Raises ValueError for secrets / empty titles.
    allow_contact: the user's own phone number may be kept (other secrets are still refused)."""
    kind = (kind or "fact").strip().lower()
    kind = kind if kind in KINDS and kind != "me" else "fact"
    title, details = _clean(title, 80), _clean(details, DETAILS_MAX)
    if not title:
        raise ValueError("A memory needs a short title.")
    if (is_secret if allow_contact else is_sensitive)(title, details):
        raise ValueError("I don't keep passwords, PINs, OTPs, card or account numbers in the memory map.")
    now = time.time()
    with _lock, _con() as c:
        if respect_forgotten and c.execute("select 1 from forgotten where title=?", (title,)).fetchone():
            return 0, False
        me = _me(c)
        row = _find(c, title)
        if row:
            nid, created = row["id"], False
            if row["kind"] == "me":
                if details:
                    c.execute("update nodes set details=?, updated=? where id=?", (details, now, nid))
                return nid, False
            new_details = details if (replace or not row["details"]) else (
                row["details"] if (not details or details.lower() in row["details"].lower())
                else _clean(row["details"] + "; " + details, DETAILS_MAX))
            new_kind = kind if (replace or row["kind"] == "fact") else row["kind"]
            c.execute("update nodes set kind=?, details=?, updated=? where id=?", (new_kind, new_details, now, nid))
        else:
            nid, created = c.execute("insert into nodes(kind,title,details,source,created,updated) values(?,?,?,?,?,?)",
                                     (kind, title, details, source, now, now)).lastrowid, True
            c.execute("delete from forgotten where title=?", (title,))
        linked = False
        for t in ([link_to] if isinstance(link_to, str) else (link_to or [])):
            other = _find(c, t) if t else None
            if other:
                _link(c, nid, other["id"], label)
                linked = True
        if created and not linked:
            _link(c, nid, me, label)
    return nid, created


def update_node(nid: int, kind: str, title: str, details: str) -> None:
    title, details = _clean(title, 80), _clean(details, DETAILS_MAX)
    if not title:
        raise ValueError("A memory needs a short title.")
    if is_sensitive(title, details):
        raise ValueError("I don't keep passwords, PINs, OTPs, card or account numbers in the memory map.")
    with _lock, _con() as c:
        row = c.execute("select * from nodes where id=?", (nid,)).fetchone()
        if not row:
            raise KeyError(nid)
        same = _find(c, title)
        if same and same["id"] != nid:
            raise ValueError(f"There is already a memory called '{same['title']}'.")
        k = "me" if row["kind"] == "me" else (kind if kind in KINDS and kind != "me" else row["kind"])
        c.execute("update nodes set kind=?, title=?, details=?, updated=? where id=?", (k, title, details, time.time(), nid))


def forget(nid: int | None = None, title: str = "") -> str:
    with _lock, _con() as c:
        row = c.execute("select * from nodes where id=?", (nid,)).fetchone() if nid else _find(c, title)
        if not row:
            return ""
        if row["kind"] == "me":
            raise ValueError("The 'You' memory is the centre of the map and can't be removed.")
        c.execute("delete from links where a=? or b=?", (row["id"], row["id"]))
        c.execute("delete from nodes where id=?", (row["id"],))
        c.execute("insert or replace into forgotten(title, at) values(?,?)", (row["title"], time.time()))
        me = _me(c)
        for (orphan,) in c.execute("select id from nodes where kind<>'me' and id not in (select a from links union "
                                   "select b from links)").fetchall():
            _link(c, orphan, me)                               # nothing floats away on its own
        return row["title"]


def link_titles(a: str, b: str, label: str = "") -> bool:
    with _lock, _con() as c:
        ra, rb = _find(c, a), _find(c, b)
        if not (ra and rb):
            return False
        _link(c, ra["id"], rb["id"], label)
        return True


def unlink(a: int, b: int) -> None:
    a, b = sorted((a, b))
    with _lock, _con() as c:
        c.execute("delete from links where a=? and b=?", (a, b))


def graph() -> dict:
    with _lock, _con() as c:
        _me(c)
        nodes = [dict(r) for r in c.execute("select * from nodes order by kind, title")]
        links = [dict(r) for r in c.execute("select * from links")]
    deg: dict[int, int] = {}
    for l in links:
        deg[l["a"]] = deg.get(l["a"], 0) + 1
        deg[l["b"]] = deg.get(l["b"], 0) + 1
    for n in nodes:
        n["degree"] = deg.get(n["id"], 0)
    return {"nodes": nodes, "links": links, "kinds": KINDS}


def search(query: str, limit: int = 8) -> list[dict]:
    words = [w for w in re.findall(r"[a-z0-9]+", (query or "").lower()) if len(w) > 1]
    g = graph()
    by_id = {n["id"]: n for n in g["nodes"]}
    near: dict[int, list[str]] = {}
    for l in g["links"]:
        for x, y in ((l["a"], l["b"]), (l["b"], l["a"])):
            if y in by_id:
                near.setdefault(x, []).append(by_id[y]["title"] + (f" ({l['label']})" if l["label"] else ""))
    scored = []
    for n in g["nodes"]:
        if n["kind"] == "me":
            continue
        t, d, k = n["title"].lower(), n["details"].lower(), KINDS.get(n["kind"], "").lower()
        s = sum(3 * (w in t) + (w in d) + 2 * (w in k or w in n["kind"]) for w in words) if words else 1
        if s:
            scored.append((s, n["updated"] or 0, n))
    scored.sort(key=lambda x: (-x[0], -x[1]))
    return [{**n, "near": near.get(n["id"], [])[:6]} for _, _, n in scored[:limit]]


# ------------------------------------------------------------------ what Jarvis always sees (MEMORY.md)
def summary_text(max_chars: int = 2600) -> str:
    g = graph()
    groups: dict[str, list[dict]] = {}
    for n in g["nodes"]:
        if n["kind"] != "me":
            groups.setdefault(n["kind"], []).append(n)
    me = next((n for n in g["nodes"] if n["kind"] == "me"), None)
    out = ["## What I know about the user (memory map)",
           "From the memory map (open it with memory_map action 'show'). Use it naturally; look up more with "
           "memory_map action 'recall'. Remember new lasting facts with action 'remember'."]
    if me and me["details"] and not me["details"].startswith("The user - everything"):
        out.append(f"- About them: {me['details']}")
    # 2026-12-17 ("use whatever buddy learns to improve jarvis"): what the buddy noticed on the screen lately,
    # always shown, so current studies / projects / tools aren't crowded out by the hundreds of older memories.
    seen = sorted((n for n in g["nodes"] if n.get("source") == "from:screen"), key=lambda n: -(n["updated"] or 0))[:8]
    if seen:
        out.append("- Lately on their screen (the buddy noticed; use it to help with what they're doing now): "
                   + "; ".join(n["title"] + (f" ({_clean(n['details'], 70)})" if n["details"] else "") for n in seen))
    for kind in KINDS:
        items = sorted(groups.get(kind, []), key=lambda n: -(n["updated"] or 0))
        if not items:
            continue
        parts = [n["title"] + (f" ({_clean(n['details'], 90)})" if n["details"] else "") for n in items[:10]]
        more = f" (+{len(items) - 10} more)" if len(items) > 10 else ""
        out.append(f"- {KINDS[kind]}: " + "; ".join(parts) + more)
    text = "\n".join(out)
    return text if len(text) <= max_chars else text[:max_chars - 3].rsplit(";", 1)[0] + "..."


def write_summary() -> None:
    try:
        block = f"{START}\n{summary_text()}\n{END}"
        old = MEMORY_MD.read_text(encoding="utf-8") if MEMORY_MD.exists() else ""
        if START in old and END in old:
            new = old[:old.index(START)] + block + old[old.index(END) + len(END):]
        else:
            new = (old.rstrip() + "\n\n" if old.strip() else "") + block + "\n"
        if new != old:
            MEMORY_MD.write_text(new, encoding="utf-8")
    except Exception:  # noqa: BLE001
        logger.exception("Memory map: could not write the MEMORY.md summary")


# ------------------------------------------------------------------ seeding from what is already on this PC
def _setting(name: str) -> str:
    try:
        for line in (ROOT / "JARVIS-SETTINGS.txt").read_text(encoding="utf-8-sig").splitlines():
            k, sep, v = line.partition("=")
            if sep and k.strip() == name and not k.strip().startswith("#"):
                return v.strip()
    except OSError:
        pass
    return ""


def _subject_name(folder: str) -> str:
    """'AI & COMPUTATIONAL THINKING' -> 'AI & Computational Thinking', 'CSC C-PROGRAMING' -> 'C Programming'."""
    fixed = {"CSC C-PROGRAMING": "C Programming", "INTERNET OF THINGS": "Internet of Things (IoT)"}
    if folder.upper() in fixed:
        return fixed[folder.upper()]
    words = []
    for w in folder.split():
        words.append(w if w in ("AI", "&", "IOT", "ML") else w.lower() if w.lower() in ("of", "and", "the", "in")
                     else w.capitalize())
    return " ".join(words)


def seed() -> int:
    """Fill the map from what Jarvis already knows on this PC. Safe to run again (updates, skips forgotten)."""
    added = 0

    def put(kind, title, details, source, link_to=None, label=""):
        nonlocal added
        try:
            nid, created = upsert(kind, title, details, source, link_to, label, respect_forgotten=True)
            added += created
        except ValueError:
            pass

    notes = Path("D:/NOTES")
    if notes.is_dir():
        for d in sorted(p for p in notes.iterdir() if p.is_dir()):
            nice = _subject_name(d.name)
            put("study", nice, f"College subject - notes in {d}", "seed:notes", "You", "studies")
    try:
        from openjarvis.tools import jarvis_more as jm
        studies = [n for n in graph()["nodes"] if n["kind"] == "study"]
        live = set()
        for d in jm.upcoming(45):
            title = _clean(d["title"], 80)
            live.add(title.lower())
            words = set(re.findall(r"[a-z]{4,}", title.lower()))
            hit = next((s["title"] for s in studies if words & set(re.findall(r"[a-z]{4,}", s["title"].lower()))), "You")
            put("deadline", title, "Due " + jm.nice_due(d).split(" - ", 1)[-1], "seed:deadlines", hit, "due")
        with _lock, _con() as c:                                 # past deadlines leave the map
            for r in c.execute("select id,title from nodes where source='seed:deadlines'").fetchall():
                if r["title"].lower() not in live:
                    c.execute("delete from links where a=? or b=?", (r["id"], r["id"]))
                    c.execute("delete from nodes where id=?", (r["id"],))
    except Exception:  # noqa: BLE001
        logger.debug("Memory map: deadlines not seeded", exc_info=True)
    try:
        plans = json.loads((DATA / "study-plans.json").read_text(encoding="utf-8"))
        for p in (plans if isinstance(plans, list) else plans.get("plans", [])):
            if p.get("exam_date", "") >= date.today().isoformat() and p.get("subject"):
                put("goal", f"Exam: {p['subject']}", f"Exam on {p['exam_date']} - study plan made by Jarvis",
                    "seed:plans", "You", "preparing for")
    except (OSError, ValueError):
        pass
    cids = [c.strip() for c in _setting("YOUTUBE_CHANNEL").split(",") if c.strip()]      # one id, or several with commas
    if cids:
        said = (f"Their channel (id {cids[0]})" if len(cids) == 1 else
                f"Their {len(cids)} channels (ids {', '.join(cids)})") + "; Jarvis tracks views and ideas"
        with _lock, _con() as c:             # put() only adds: the sentence about the channels before would stay next to it
            row = _find(c, "YouTube channel")
            if row and said not in (row["details"] or ""):
                rest = re.sub(r"Their (?:channel|\d+ channels) \(ids? [^)]*\); Jarvis tracks views and ideas(?:; )?", "", row["details"] or "")
                c.execute("update nodes set details=? where id=?", (rest.removesuffix("; "), row["id"]))
        put("project", "YouTube channel", said, "seed:pc", "You", "runs")
    put("project", "Jarvis", "Their own AI assistant on this PC (voice, tools, memory) plus Jarvis Lite on the "
        "phone", "seed:pc", "You", "built")
    home, desk = Path.home(), Path.home() / "OneDrive" / "Desktop"
    for path, title, details in ((desk / "Youtube Automation", "YouTube Automation", "Project folder on the Desktop"),
                                 (home / "AutoTube", "AutoTube", "Project folder"),
                                 (home / "saferoute-build", "SafeRoute", "Project folder (saferoute-build)"),
                                 (desk / "JARVIS" / "SIH.pptx", "Smart India Hackathon", "Presentation SIH.pptx")):
        if path.exists():
            put("project", title, details, "seed:pc", "You", "works on")
    write_summary()
    return added


# ------------------------------------------------------------------ learning quietly from chats
LEARN_PROMPT = (
    "You keep a MEMORY MAP about one user: EVERY fact about them, big or tiny. From the user's "
    "messages below, pick at most 12 NEW facts about the user's life: people they know (with relation), "
    "places (home town, college), what they study, their projects, goals, upcoming deadlines/exams with dates, "
    "devices they own, likes and preferences. SMALL THINGS COUNT TOO (the user asked for even the tiniest details): favourite apps, websites, games, foods, music, shows, colours and characters; habits and daily routine (when they study, sleep, use the PC or phone); how they like answers and how they talk to AIs; tools, settings and names they chose; small wins, problems they hit and how they solved them; nicknames; opinions they state; what they asked an AI to build and what for. IGNORE: one-off requests and questions ('open youtube', 'what's the "
    "weather'), things about Jarvis itself, guesses, and anything private like passwords, PINs, OTPs, bank, card "
    "or ID numbers, health details. Don't repeat what is already KNOWN (but do return a known title with any NEW "
    "details). Titles are short names (2-5 words); details complete - every detail given (names, dates, places, "
    "numbers, why), in full sentences. kind is one of: person, place, study, project, goal, deadline, device, preference, fact. "
    "link_to may name ONE known title it belongs with. JSON only: "
    '{"memories": [{"kind": "person", "title": "Ravi (best friend)", "details": "Classmate, does the IoT project '
    'with the user", "link_to": "Internet of Things (IoT)"}]}  - or {"memories": []} if nothing lasting.')


def _state() -> dict:
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_state(st: dict) -> None:
    DATA.mkdir(exist_ok=True)
    STATE.write_text(json.dumps(st), encoding="utf-8")


def note_phone_message(text: str) -> None:
    """The phone's questions to the PC go through here, to be learned from in the next pass."""
    text = _clean(text, 1500)
    if text and not is_sensitive(text):
        try:
            with _lock, INBOX.open("a", encoding="utf-8") as f:
                f.write(json.dumps({"at": time.time(), "text": text}) + "\n")
        except OSError:
            pass


def learn_from_chats(max_chars: int = 7000) -> dict:
    st = _state()
    since = float(st.get("chats_at", 0))
    msgs: list[tuple[float, str]] = []
    for f in CHATS.glob("*.json"):
        try:
            if f.stat().st_mtime * 1000 < since:
                continue
            chat = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for m in chat.get("messages", []):
            ts = float(m.get("timestamp") or 0)
            if m.get("role") == "user" and ts > since and (m.get("content") or "").strip():
                msgs.append((ts, _clean(m["content"], 800)))
    try:
        with _lock:
            lines = INBOX.read_text(encoding="utf-8").splitlines() if INBOX.exists() else []
            INBOX.write_text("", encoding="utf-8") if lines else None
        for ln in lines:
            d = json.loads(ln)
            msgs.append((d["at"] * 1000, d["text"]))
    except (OSError, ValueError):
        pass
    newest = max([since] + [t for t, _ in msgs])
    msgs = [m for m in sorted(msgs) if not is_sensitive(m[1]) and len(m[1]) > 12]
    text, size = [], 0
    for _, t in reversed(msgs):                                  # newest first, up to max_chars
        if size + len(t) > max_chars:
            break
        text.append("- " + t)
        size += len(t)
    result = {"messages": len(msgs), "added": 0, "updated": 0}
    if text:
        from openjarvis.server import command_router as cr
        from openjarvis.server.self_care import _json_in
        known = "; ".join(n["title"] for n in graph()["nodes"] if n["kind"] != "me")[:2500]
        got = _json_in(cr._ask_llm(LEARN_PROMPT, f"KNOWN: {known or '(nothing yet)'}\n\nUSER MESSAGES "
                                   f"(newest first):\n" + "\n".join(text), max_tokens=2500)) or {}
        for m in (got.get("memories") or [])[:6]:
            try:
                _, created = upsert(m.get("kind", "fact"), m.get("title", ""), m.get("details", ""), "learned",
                                    m.get("link_to"), respect_forgotten=True)
                result["added" if created else "updated"] += 1
            except (ValueError, AttributeError):
                continue
        write_summary()
    st["chats_at"] = newest
    st["learned_at"] = time.time()
    _save_state(st)
    if result["added"] or result["updated"]:
        logger.warning("Memory map learned from %d messages: %d new, %d updated", result["messages"],
                       result["added"], result["updated"])
    return result


# ------------------------------------------------------------------ gather from everywhere (2026-12-08)
# The user: "i want to take memory from everywhere and add it". One background run reads every source Jarvis
# can reach and adds lasting facts: all past Jarvis chats, resume/certificate-type documents (notes index),
# Gmail (senders + subjects, last 90 days) and chat exports from other AIs that the user drops
# into Desktop\JARVIS\Memory import (ChatGPT / Claude conversations.json or .zip, Gemini Takeout, .txt/.md).
IMPORT_DIR_NAME = "Memory import"
GATHER_PROMPT = (
    "You keep a MEMORY MAP about one user: EVERY fact about them, big or tiny. The text below comes "
    "from {source}. Pick at most {n} NEW facts about the USER's life: their name, college/school and "
    "course, skills, achievements and certificates, people they know (with relation), places, what they study, "
    "projects, goals, organisations/clubs/companies they deal with, events they took part in, devices, likes and "
    "preferences. SMALL THINGS COUNT TOO (the user asked for even the tiniest details): favourite apps, websites, games, foods, music, shows, colours and characters; habits and daily routine (when they study, sleep, use the PC or phone); how they like answers and how they talk to AIs; tools, settings and names they chose; small wins, problems they hit and how they solved them; nicknames; opinions they state; what they asked an AI to build and what for. IGNORE: bare one-off commands that say nothing about the user, ads/newsletters/promotions, other people's private "
    "details, guesses, and anything private like passwords, PINs, OTPs, bank, card or ID numbers, health details. "
    "If the text is requests to an AI or coding assistant, keep only what it reveals about the USER (each project "
    "once, as what it is and why; goals; skills; devices; accounts they own) - NEVER the software's requirements, "
    "screens, settings, file paths, example links, or names of characters/places/items inside what they build, "
    "and never treat words the user asks the AI to write or rename as facts about the user. "
    "In a CHAT, lines marked 'You' are the user. The other person's lines count when they tell something about "
    "the user or something they do together (plans, events, deadlines, hackathons, teams, shared projects, "
    "classes) and for who that person is to the user (one person memory: name and relation/role). Never store "
    "the other person's own private matters, and never their facts as the user's. The chat's title ('Chat: X') is "
    "the OTHER person, never the user's name. Never store phone numbers, handles or roll numbers from a chat or "
    "shared file as the user's - they are usually someone else's. Files shared in a chat: keep what they show "
    "about the user's studies, projects, events and certificates - one memory per subject or project, not the "
    "file's general knowledge (no textbook facts or definitions). A file about another person (their profile, "
    "resume, roll number, awards) belongs to them: at most one person memory with who they are to the user. "
    "Don't repeat what is already KNOWN - but when the text adds NEW details about a known title, return that "
    "title again with only the new details. Titles are short names (2-5 words). DETAILS must be COMPLETE: every "
    "detail the text gives about it - names, roles, dates, times, places, numbers, scores, subjects and codes, "
    "what it is, what the user did and why, how it went - in full sentences (as many as needed). kind is "
    "one of: person, place, study, project, goal, deadline, device, preference, fact. link_to may name ONE known "
    "title it belongs with. JSON only: "
    '{{"memories": [{{"kind": "fact", "title": "...", "details": "...", "link_to": "..."}}]}} - or {{"memories": []}}.')
_gather = {"running": False, "step": "", "done": [], "added": 0, "updated": 0, "at": 0.0, "error": ""}


README_TEXT = """\
HOW TO BRING MEMORIES INTO JARVIS
=================================
Drop the file (or the unzipped folder) into THIS folder. That's all.
Jarvis checks this folder every 5 minutes, reads anything new once, and adds the lasting
facts about you to your memory map. You can also say "gather memories from everywhere".

WHATSAPP  (one chat at a time, on your phone)
  Open a chat > tap the 3 dots (iPhone: the chat name) > More > Export chat > WITHOUT MEDIA.
  Send it to yourself (Gmail, Drive or Nearby Share) and put the .txt or .zip here.
  Good chats to export: your own "message yourself" chat, family, close friends, class groups.

INSTAGRAM
  Profile > menu > Accounts Center > Your information and permissions > Download your information
  > Download or transfer information > your Instagram account > Some of your information
  > tick Messages, Personal information, Your topics, Content (posts) > Download to device
  > Date range: All time, Format: JSON (important), Media quality: Low > Create files.
  Instagram emails you when it is ready (can take a few hours). Put the .zip here.

FACEBOOK  - same steps as Instagram, choosing your Facebook account (Format: JSON).

LINKEDIN  - Settings > Data privacy > Get a copy of your data > "Want something in particular?"
  > tick Profile, Positions, Education, Skills, Certifications, Projects > Request archive. Put the .zip here.

YOUTUBE   - takeout.google.com > Deselect all > tick "YouTube and YouTube Music" > All YouTube data
  included > keep only history + subscriptions > Next > Create export. Put the .zip here.

SPOTIFY   - spotify.com > Account > Privacy settings > Download your data > Account data. Put the .zip here.

CHATGPT   - chatgpt.com > your name > Settings > Data controls > Export data > Confirm export.
  OpenAI emails a download link (can take a few hours). Just download it - Jarvis finds it in
  Downloads by himself (or put the .zip here). ChatGPT's saved memories are NOT in that export:
  Settings > Personalization > Manage memories > select all the text > copy > paste into a
  .txt file here.
CLAUDE    - claude.ai > your name > Settings > Privacy > Export data. Download the emailed .zip
  (Jarvis finds it in Downloads too). Claude Code and Codex chats on this PC are read
  automatically - no export needed.
GEMINI    - takeout.google.com > only "My Activity" > "Gemini Apps". Put the .zip here.
ANYTHING ELSE - .txt or .md notes about yourself.

WHAT JARVIS KEEPS: lasting facts about YOU - your studies, projects, skills, goals, likes, places,
and the people you know with how you know them. From chats he uses YOUR OWN messages (only if he
can't tell which name is you does he read both sides - see the last part).
He skips passwords, OTPs, PINs, bank/card/ID numbers, health details and other people's private
details. Anything you don't want kept: open the memory map, click it, Delete.

If he can't tell which name in a chat is you, add a line to OpenJarvis\\JARVIS-SETTINGS.txt:
  MY_CHAT_NAME=the name your WhatsApp/Instagram shows for you
Files are read once; to read one again, rename it. The files stay on your PC - only the text
Jarvis picks facts from is sent to his AI model (the same one he chats with).
"""


def _import_dir() -> Path:
    try:
        from openjarvis.server.lite_router import _desktop
        return _desktop() / "JARVIS" / IMPORT_DIR_NAME
    except Exception:  # noqa: BLE001
        return Path.home() / "OneDrive" / "Desktop" / "JARVIS" / IMPORT_DIR_NAME


def ensure_import_dir() -> Path:
    d = _import_dir()
    try:
        d.mkdir(parents=True, exist_ok=True)
        old = d / "READ ME - how to bring memories from other AIs.txt"
        if old.exists():
            old.unlink()
        readme = d / "READ ME - how to bring in memories.txt"
        text = README_TEXT.replace("\n", "\r\n")
        if not readme.exists() or readme.read_text(encoding="utf-8", errors="ignore") != text:
            readme.write_text(text, encoding="utf-8", newline="")
    except OSError:
        pass
    return d


def _extract(source: str, text: str, n: int = 30) -> tuple[int, int]:
    from openjarvis.server import command_router as cr
    from openjarvis.server.self_care import _json_in
    known = "; ".join(x["title"] for x in graph()["nodes"] if x["kind"] != "me")[:3000]
    saved_notes = "saved memories" in source                     # an AI's notes about the user: keep it all
    prompt = GATHER_PROMPT.format(source=source, n=n)
    if saved_notes:
        n = 25
        prompt = GATHER_PROMPT.format(source=source, n=n) + (
            " These notes are already about the user: keep every lasting fact, one memory each (exams and dates "
            "as deadlines, each project, each person with their role). KEEP the user's own contact details and "
            "IDs they wrote down - their phone number, email, roll/register number, LinkedIn and GitHub links "
            "(the user asked for these to be kept); still never passwords, OTPs, PINs, card or bank numbers.")
    got = _json_in(cr._ask_llm(prompt, f"KNOWN: {known or '(nothing yet)'}\n\nTEXT:\n{text}",
                               max_tokens=6000)) or {}            # room for complete details (30 facts)
    added = updated = 0
    for m in (got.get("memories") or [])[:n]:
        try:
            word = re.sub(r"^your\s+", "", source).split(" ")[0].lower()
            _, created = upsert(m.get("kind", "fact"), m.get("title", ""), m.get("details", ""),
                                "from:" + re.sub(r"'s$|[^a-z]", "", word), m.get("link_to"),
                                respect_forgotten=True, allow_contact=saved_notes)
            added += created
            updated += not created
        except (ValueError, AttributeError):
            continue
    return added, updated


def _chunks(items: list[str], size: int = 7000, split: bool = False) -> list[str]:
    """Pack texts into pieces of about `size`. A longer text is cut short - or, with split=True, cut into
    several pieces (at line ends), each repeating its "--- ..." header line so the model knows what it reads."""
    out, cur = [], ""
    pieces: list[str] = []
    for it in items:
        if len(it) <= size or not split:
            pieces.append(it[:size])
            continue
        head = it.split("\n", 1)[0] if it.startswith(("--- ", "[Shared file")) else ""
        body, first = it, True
        while body:
            cut = len(body) if len(body) <= size else body.rfind("\n", 0, size)
            cut = cut if cut > size // 2 else min(size, len(body))
            pieces.append(body[:cut] if first or not head else f"{head} (continued)\n{body[:cut]}")
            body, first = body[cut:].lstrip("\n"), False
    for it in pieces:
        if len(cur) + len(it) + 1 > size and cur:
            out.append(cur)
            cur = ""
        cur += it + "\n"
    if cur.strip():
        out.append(cur)
    return out


# ---------------------------------------------------------------- exports dropped into "Memory import"
# 2026-12-09 (the user: "add memory from WhatsApp, instagram and any other sources"). Each file or folder in the
# drop folder is recognised by what is inside it and sorted into a bucket; each bucket is one gather step.
BUCKETS = {
    "whatsapp": "WhatsApp chats",
    "chatfiles": "files, photos and voice notes shared in the user's WhatsApp chats",
    "instagram": "Instagram (profile, interests, posts and messages)",
    "facebook": "Facebook (profile, posts and messages)",
    "linkedin": "LinkedIn profile (education, work, skills, certificates)",
    "spotify": "Spotify listening",
    "youtube": "YouTube subscriptions and searches",
    "claudemem": "Claude's saved memories about the user (notes Claude kept - reliable facts)",
    "chatgptmem": "ChatGPT's saved memories about the user (notes ChatGPT kept - reliable facts)",
    "chatgpt": "ChatGPT chats (exported from chatgpt.com)",
    "claude": "Claude chats (exported from claude.ai)",
    "gemini": "Gemini chats (from Google Takeout)",
    "ai": "chats exported from other AIs (saved memories and more)",
    "text": "notes the user dropped in",
}
_WA = re.compile(r"^\[?(\d{1,4}[./-]\d{1,2}[./-]\d{1,4}),?\s+\d{1,2}[:.]\d{2}(?:[:.]\d{2})?\s*(?:[apAP]\.?\s?[mM]\.?)?\]?"
                 r"\s*[-–]?\s*([^:]{1,60}?):\s(.*)$")
_WA_SKIP = re.compile(r"<media omitted>|^(image|video|audio|sticker|gif|document) omitted|this message was deleted|"
                      r"you deleted this message|<this message was edited>|^null$|end-to-end encrypted|"
                      r"missed (voice|video) call|^https?://\S+$", re.I)
_LINKEDIN = {"profile.csv", "positions.csv", "education.csv", "skills.csv", "certifications.csv", "projects.csv",
             "honors.csv", "languages.csv", "courses.csv", "volunteering.csv", "publications.csv"}


class _Src:
    """A dropped .zip, a folder, or a single file - all read the same way: (name, size, read_bytes)."""

    def __init__(self, f: Path):
        import zipfile
        self.f, self.zip, self.items = f, None, []
        if f.is_dir():
            self.items = [(str(p.relative_to(f)).replace("\\", "/"), p.stat().st_size, p)
                          for p in f.rglob("*") if p.is_file()]
        elif f.suffix.lower() == ".zip":
            self.zip = zipfile.ZipFile(f)
            self.items = [(i.filename, i.file_size, i.filename) for i in self.zip.infolist() if not i.is_dir()]
        else:
            self.items = [(f.name, f.stat().st_size, f)]

    def read(self, ref) -> str:
        raw = self.zip.read(ref) if self.zip else Path(ref).read_bytes()
        return raw.decode("utf-8-sig", "ignore")

    def close(self) -> None:
        if self.zip:
            self.zip.close()


def _fix(s) -> str:
    """Meta (Instagram/Facebook) JSON stores UTF-8 as latin-1 escapes ("Ã©" for "é"): undo that."""
    s = str(s or "")
    try:
        return s.encode("latin-1").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return s


def _string_maps(data, out: dict) -> dict:
    """Every {"string_map_data": {key: {"value": ...}}} inside a Meta export, flattened to key -> value."""
    if isinstance(data, dict):
        for k, v in (data.get("string_map_data") or {}).items():
            if isinstance(v, dict) and v.get("value"):
                out.setdefault(_fix(k), _fix(v["value"]))
        for v in data.values():
            _string_maps(v, out)
    elif isinstance(data, list):
        for v in data:
            _string_maps(v, out)
    return out


def _parse_whatsapp(text: str) -> list[tuple[str, str, str]]:
    """[(date, sender, message)] from a WhatsApp 'Export chat' .txt (Android or iPhone style)."""
    rows: list[list[str]] = []
    for line in text.replace("‎", "").replace(" ", " ").splitlines():
        m = _WA.match(line.strip())
        if m:
            rows.append([m.group(1), m.group(2).strip(), m.group(3)])
        elif rows and line.strip():
            rows[-1][2] += " " + line.strip()                     # a message that runs over several lines
    return [(d, s, _clean(t, 3000)) for d, s, t in rows if not _WA_SKIP.search(t.strip())]


def _looks_whatsapp(text: str) -> bool:
    head = [ln for ln in text.replace("‎", "").replace(" ", " ").splitlines()[:40] if ln.strip()]
    return len(head) >= 2 and sum(bool(_WA.match(ln.strip())) for ln in head) >= max(2, len(head) // 3)


def _pick_me(threads: list[dict], hint: str = "") -> set[str]:
    """Which sender is the user? Their name in JARVIS-SETTINGS (MY_CHAT_NAME), else the Windows user name or the
    export's own profile name, else whoever is in the most chats. Empty if it can't be told."""
    from collections import Counter
    senders = Counter()
    for th in threads:
        for s in {s for _, s, _ in th["msgs"]}:
            senders[s] += 1
    own = _setting("MY_CHAT_NAME")
    if own:
        hit = {s for s in senders if s.lower() == own.lower()}
        if hit:
            return hit
    for h in (hint, own, Path.home().name):
        first = (h or "").split()[0].lower() if (h or "").split() else ""
        if len(first) >= 3:
            hit = {s for s in senders if first in s.lower()}
            if hit:
                return hit
    top = senders.most_common(2)
    if len(threads) >= 2 and top and top[0][1] >= 2 and (len(top) == 1 or top[0][1] > top[1][1]):
        return {top[0][0]}
    return set()


def _chat_texts(threads: list[dict], hint: str = "") -> list[str]:
    """Whole chats, both sides (2026-12-09 the user: "read everything"): the user's lines are marked "You", the
    other person's carry their name. Only secrets (OTPs, card/account numbers...) are left out. Long chats are
    split into pieces later by _chunks(split=True), each piece keeping the chat's header."""
    me = _pick_me(threads, hint)
    out = []
    for th in threads:
        lines = []
        for d, s, t in th["msgs"]:
            if not t.strip() or is_sensitive(t):
                continue
            stamp = f"[{d}] " if d else ""
            lines.append(f"{stamp}{'You' if me and s in me else s}: {t}")
        if lines:
            who = ("'You' is the user; other names are the people they chat with" if me
                   else "the user is one of the people writing")
            out.append(f"--- Chat: {th['name']} ({who})\n" + "\n".join(lines))
    return out


# ---------------------------------------------------------------- files shared inside a WhatsApp chat export
# 2026-12-09 the user ("read everything"): documents, photos and voice notes in a chat export are read too.
# Documents: their text (first ~12,000 characters each). Photos: the vision model reads the text in them (notes,
# timetables, posters, certificates) or says in a line what they show - never what a person looks like. Voice
# notes and videos: Whisper writes down what is said. Results are cached by content, so nothing is read twice.
_DOC_EXT = (".pdf", ".docx", ".pptx", ".xlsx", ".doc", ".csv", ".txt")
_IMG_EXT = (".jpg", ".jpeg", ".png", ".webp")
_AUD_EXT = (".opus", ".ogg", ".m4a", ".mp3", ".aac", ".wav", ".amr", ".mp4", ".3gp", ".mov")
PER_FILE = 40000
SEEN_FILES = DATA / "memory-shared-files.json"


def _xml_txt(xml: str) -> str:
    import html
    xml = re.sub(r"</(w:p|a:p|si|row)>", "\n", xml)
    return html.unescape(re.sub(r"<[^>]+>", " ", xml))


def _nvidia_key() -> str:
    import os
    f = ROOT / "NVIDIA-API-KEY.txt"
    raw = f.read_text(encoding="utf-8-sig") if f.exists() else os.environ.get("NIM_API_KEY", "")
    return re.sub(r"^(NIM_API_KEY|NVIDIA_API_KEY)\s*=\s*", "", raw.strip().strip("\"'")).strip().strip("\"'")


def _see_image(raw: bytes) -> str:
    """What a shared picture says or shows (no description of people)."""
    import base64
    import io
    import urllib.request

    from PIL import Image
    im = Image.open(io.BytesIO(raw)).convert("RGB")
    im.thumbnail((1280, 1280))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=85)
    body = {"model": "nvidia/nemotron-3.5-super-vl-120b-a12b", "max_tokens": 900, "temperature": 0.1,
            "chat_template_kwargs": {"enable_thinking": False}, "messages": [{"role": "user", "content": [
                {"type": "text", "text": "This picture was shared in a WhatsApp chat between college students. If it "
                 "has text (notes, a timetable, poster, certificate, screenshot, slide, form, question paper), "
                 "write the text out and say in a few words what it is. Otherwise say in one sentence what it "
                 "shows (an event, place, object, project). Never describe any person's face, body, age, clothing "
                 "or looks - for photos of people say only something like 'a group photo at a college event'. "
                 "No preamble."},
                {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," +
                                                    base64.b64encode(buf.getvalue()).decode()}}]}]}
    req = urllib.request.Request("https://integrate.api.nvidia.com/v1/chat/completions", method="POST",
                                 data=json.dumps(body).encode("utf-8"),
                                 headers={"Authorization": f"Bearer {_nvidia_key()}", "Accept": "application/json",
                                          "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=120) as r:
        text = json.loads(r.read().decode("utf-8"))["choices"][0]["message"].get("content") or ""
    return re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()


def _hear(raw: bytes, ext: str) -> str:
    """What is said in a shared voice note or video (the running server's Whisper)."""
    from openjarvis.server import command_router as cr
    backend = getattr(getattr(cr._app, "state", None), "speech_backend", None)
    if backend is None:
        return ""
    return (backend.transcribe(raw, format=ext.lstrip(".")).text or "").strip()


def _shared_file_text(name: str, raw: bytes, deep: bool) -> str:
    """'[Shared file: X (kind)]' + what it says, or '' if there's nothing to read. deep: also photos/audio."""
    import hashlib
    import io
    import zipfile
    base = name.rsplit("/", 1)[-1]
    ext = Path(base.lower()).suffix
    key = hashlib.sha1(raw).hexdigest()
    cache = _jload_file(SEEN_FILES)
    if key in cache:
        return cache[key]
    text, kind = "", ext.lstrip(".").upper()
    try:
        if ext == ".pdf":
            import pypdfium2 as pdfium
            pdf = pdfium.PdfDocument(raw)
            try:
                pages, parts, n = len(pdf), [], 0
                for i in range(pages):
                    page = pdf[i]
                    tp = page.get_textpage()
                    parts.append(tp.get_text_range())
                    tp.close()
                    page.close()
                    n += len(parts[-1])
                    if n > PER_FILE:
                        break
                text, kind = "\n".join(parts), f"PDF, {pages} pages"
                if len(text.strip()) < 40 and deep:              # a scanned PDF: look at its first pages
                    seen = []
                    for i in range(min(pages, 3)):
                        buf = io.BytesIO()
                        pdf[i].render(scale=1.6).to_pil().save(buf, "JPEG", quality=85)
                        seen.append(_see_image(buf.getvalue()))
                    text, kind = "\n".join(seen), f"scanned PDF, {pages} pages"
            finally:
                pdf.close()
        elif ext in (".docx", ".pptx", ".xlsx"):
            with zipfile.ZipFile(io.BytesIO(raw)) as z:
                names = z.namelist()
                if ext == ".docx":
                    want = ["word/document.xml"]
                elif ext == ".pptx":
                    want = sorted((n for n in names if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)),
                                  key=lambda n: int(re.search(r"(\d+)\.xml", n).group(1)))
                    kind = f"slides, {len(want)}"
                else:
                    want = [n for n in names if n == "xl/sharedStrings.xml" or n.startswith("xl/worksheets/sheet")]
                text = "\n".join(_xml_txt(z.read(n).decode("utf-8", "ignore")) for n in want if n in names)
        elif ext == ".doc":                                      # old Word: pull the readable text out
            a = " ".join(x.decode("utf-16-le", "ignore") for x in re.findall(rb"(?:[\x20-\x7e]\x00){5,}", raw))
            b = " ".join(x.decode("latin-1") for x in re.findall(rb"[\x20-\x7e]{6,}", raw))
            text = a if len(a) > len(b) / 2 else b
        elif ext in (".txt", ".csv"):
            text = raw.decode("utf-8-sig", "ignore")
        elif ext in _IMG_EXT and deep:
            text, kind = _see_image(raw), "photo"
        elif ext in _AUD_EXT and deep:
            text, kind = _hear(raw, ext), ("video" if ext in (".mp4", ".3gp", ".mov") else "voice note")
            text = f"(what is said) {text}" if text else ""
    except Exception as exc:  # noqa: BLE001  (a damaged file, no vision/voice right now)
        logger.info("Memory map: could not read shared file %s: %s", base, exc)
        return ""
    if not deep and ext in _IMG_EXT + _AUD_EXT:
        return ""
    lines = [ln for ln in re.sub(r"[ \t\r\f\v]+", " ", text).splitlines() if ln.strip() and not is_secret(ln)]
    out = f"[Shared file: {base} ({kind})]\n" + "\n".join(lines)[:PER_FILE] if lines else ""
    cache[key] = out
    try:
        SEEN_FILES.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass
    return out


def _shared_audio(src, name: str, ref, size: int, deep: bool) -> str:  # noqa: ANN001
    """What is said in a shared voice note or video. Streamed to a temp file (videos can be hundreds of MB),
    then written down by the running server's Whisper. Cached by name+size."""
    import os
    import shutil
    import tempfile
    base = name.rsplit("/", 1)[-1]
    ext = Path(base.lower()).suffix
    key = f"audio:{base}|{size}"
    cache = _jload_file(SEEN_FILES)
    if key in cache:
        return cache[key]
    if not deep:
        return ""
    from openjarvis.server import command_router as cr
    backend = getattr(getattr(cr._app, "state", None), "speech_backend", None)
    ensure = getattr(backend, "_ensure_model", None)
    if ensure is None:
        return ""
    tmp = tempfile.NamedTemporaryFile(suffix=ext, delete=False)
    try:
        with tmp:
            with (src.zip.open(ref) if src.zip else open(ref, "rb")) as fh:
                shutil.copyfileobj(fh, tmp, 1 << 20)
        segs, _ = ensure().transcribe(tmp.name, vad_filter=True, condition_on_previous_text=False)
        text = " ".join(s.text.strip() for s in segs).strip()
    except Exception as exc:  # noqa: BLE001
        logger.info("Memory map: could not hear shared file %s: %s", base, exc)
        return ""
    finally:
        try:
            os.unlink(tmp.name)
        except OSError:
            pass
    kind = "video" if ext in (".mp4", ".3gp", ".mov") else "voice note"
    lines = [ln for ln in re.split(r"(?<=[.?!])\s+", text) if ln.strip() and not is_secret(ln)]
    out = f"[Shared file: {base} ({kind})]\n(what is said) " + " ".join(lines)[:PER_FILE] if lines else ""
    cache[key] = out                                    # silent videos too, so they aren't tried again
    try:
        SEEN_FILES.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass
    return out


def _jload_file(p: Path) -> dict:
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _sorted_texts(f: Path, deep: bool = False) -> dict[str, list[str]]:
    """Everything useful in one dropped file/folder, sorted into BUCKETS."""
    out: dict[str, list[str]] = {}
    add = lambda b, t: t and t.strip() and out.setdefault(b, []).append(t)  # noqa: E731
    try:
        src = _Src(f)
    except Exception:  # noqa: BLE001  (bad zip, no access)
        return out
    try:
        names = [n.lower() for n, _, _ in src.items]
        # an AI's saved-memory export (e.g. "claude-memory-2026-12-09.zip" with profile.md, areas/*.md): each note
        # is read on its own, so a dense note isn't squeezed into a 10-fact limit with the others
        fname = f.name.lower()
        notes = "claudemem" if ("claude" in fname and "memor" in fname) else \
            "chatgptmem" if (("chatgpt" in fname or "openai" in fname) and "memor" in fname) else "text"
        meta_kind = "instagram" if ("instagram" in f.name.lower() or any("instagram" in n for n in names)) \
            else "facebook"
        wa_threads, meta_threads, meta_profile = [], [], {}
        from collections import Counter
        plays = Counter()
        chat_zip = any(n.rsplit("/", 1)[-1].startswith("whatsapp chat") or n.endswith("_chat.txt") for n in names)
        for name, size, ref in src.items:
            low, base = name.lower(), name.lower().rsplit("/", 1)[-1]
            if chat_zip and base.endswith(_AUD_EXT) and size < 600_000_000:
                add("chatfiles", _shared_audio(src, name, ref, size, deep))
                continue
            if chat_zip and size < 60_000_000 and base.endswith(_DOC_EXT + _IMG_EXT) and not (
                    base.endswith(".txt") and (base.startswith("whatsapp chat") or base == "_chat.txt")):
                raw = src.zip.read(ref) if src.zip else Path(ref).read_bytes()
                add("chatfiles", _shared_file_text(name, raw, deep))
                continue
            if size > 60_000_000 or base.endswith((".jpg", ".jpeg", ".png", ".mp4", ".webp", ".heic", ".opus",
                                                   ".mp3", ".m4a", ".pdf", ".vcf", ".gif", ".srt", ".html")):
                continue
            try:
                # WhatsApp: "WhatsApp Chat with X.txt" (Android) or "_chat.txt" (iPhone), alone or in its .zip
                if base.endswith(".txt"):
                    text = src.read(ref)
                    if _looks_whatsapp(text) or ((base.startswith("whatsapp chat") or base == "_chat.txt")
                                                 and len(_parse_whatsapp(text)) >= 2):   # long multi-line messages
                        orig = name.rsplit("/", 1)[-1]
                        who = re.sub(r"^whatsapp chat (with|-)\s*", "",
                                     Path(orig).stem if base != "_chat.txt" else f.stem, flags=re.I)
                        wa_threads.append({"name": who.strip() or f.stem, "msgs": _parse_whatsapp(text)})
                    elif size < 2_000_000:
                        add(notes, (f"[{name}] " if notes != "text" else "") + _clean(text, 20000))
                    continue
                if base.endswith(".md") and size < 2_000_000:
                    add(notes, (f"[{name}] " if notes != "text" else "") + _clean(src.read(ref), 20000))
                    continue
                # LinkedIn "Get a copy of your data": a few CSVs about the user's career (never Connections.csv)
                if base in _LINKEDIN:
                    import csv
                    import io
                    rows = list(csv.DictReader(io.StringIO(src.read(ref))))
                    lines = ["; ".join(f"{k}: {_clean(v, 300)}" for k, v in r.items() if k and v and v.strip()
                                       and not re.search(r"email|phone|address|zip", k, re.I)) for r in rows[:60]]
                    add("linkedin", f"[{Path(name).stem}] " + "\n".join(x for x in lines if x))
                    continue
                # YouTube (Google Takeout): subscriptions, recent searches, most-watched channels
                if base == "subscriptions.csv":
                    import csv
                    import io
                    subs = [r.get("Channel Title") or r.get("Channel title") or "" for r in
                            csv.DictReader(io.StringIO(src.read(ref)))]
                    add("youtube", "Subscribed YouTube channels: " + ", ".join(s for s in subs if s)[:4000])
                    continue
                if base.endswith(".json"):
                    data = json.loads(src.read(ref))
                else:
                    continue
                if base in ("search-history.json", "watch-history.json") and isinstance(data, list):
                    if base == "search-history.json":
                        q = [re.sub(r"^Searched for\s+", "", x.get("title", "")) for x in data[:250]
                             if isinstance(x, dict) and str(x.get("title", "")).startswith("Searched for")]
                        add("youtube", "Recent YouTube searches: " + "; ".join(q)[:5000])
                    else:
                        ch = Counter((x.get("subtitles") or [{}])[0].get("name", "") for x in data
                                     if isinstance(x, dict) and x.get("subtitles"))
                        add("youtube", "Most-watched YouTube channels: " +
                            ", ".join(f"{n} ({c})" for n, c in ch.most_common(30) if n))
                    continue
                # Spotify "Download your data": listening history -> most-played artists
                if base.startswith(("streaminghistory", "streaming_history_audio")) and isinstance(data, list):
                    for x in data:
                        if isinstance(x, dict):
                            a = x.get("artistName") or x.get("master_metadata_album_artist_name")
                            if a:
                                plays[a] += int(x.get("msPlayed") or x.get("ms_played") or 0)
                    continue
                if base == "yourlibrary.json" and isinstance(data, dict):
                    for t in data.get("tracks") or []:
                        if isinstance(t, dict) and t.get("artist"):
                            plays[t["artist"]] += 180_000               # a saved song counts like a few plays
                    continue
                # Instagram / Facebook "Download your information" (JSON): chats, profile, interests, posts
                if isinstance(data, dict) and isinstance(data.get("messages"), list) and "participants" in data:
                    if "/message_requests/" in low:
                        continue
                    msgs = [(datetime.fromtimestamp((m.get("timestamp_ms") or 0) / 1000).strftime("%d/%m/%y")
                             if m.get("timestamp_ms") else "", _fix(m.get("sender_name", "")),
                             _clean(_fix(m.get("content", "")), 3000))
                            for m in sorted((m for m in data["messages"] if isinstance(m, dict) and m.get("content")),
                                            key=lambda m: m.get("timestamp_ms") or 0)]
                    msgs = [m for m in msgs if not re.search(r"sent an attachment|liked a message|reacted .* to "
                                                             r"your message|^\S+ (sent|shared) a", m[2], re.I)]
                    meta_threads.append({"name": _fix(data.get("title", "")) or Path(name).parent.name,
                                         "msgs": msgs})
                    continue
                if base in ("personal_information.json", "profile_information.json"):
                    meta_profile.update(_string_maps(data, {}))
                    if base == "profile_information.json":              # Facebook: education, work, city...
                        flat = json.dumps(data, ensure_ascii=False)
                        add(meta_kind, "Profile: " + _fix(_clean(re.sub(r'"(timestamp|uri)":\s*[^,}]+,?', "",
                                                                         flat), 5000)))
                    continue
                if base in ("your_topics.json", "recommended_topics.json") or "your_topics" in low:
                    t = re.findall(r'"value":\s*"((?:[^"\\]|\\.)+)"', json.dumps(data))
                    t = [_fix(json.loads(f'"{v}"')) for v in t]
                    add(meta_kind, "Interests (from the app's own topic list): " + ", ".join(t)[:3000])
                    continue
                if (("/content/posts_" in low or "/posts/your_posts" in low or base.startswith("posts_"))
                        and isinstance(data, (list, dict))):
                    caps = re.findall(r'"(?:title|post)":\s*"((?:[^"\\]|\\.){8,})"', json.dumps(data))
                    add(meta_kind, "The user's own post captions: " +
                        " | ".join(_fix(json.loads(f'"{c}"')) for c in caps[:80])[:5000])
                    continue
                # ChatGPT / Claude / Gemini (as before)
                if low.endswith("conversations.json") or base == "projects.json" or \
                        ("gemini" in low and isinstance(data, list)) or \
                        (isinstance(data, list) and data and isinstance(data[0], dict) and
                         ("mapping" in data[0] or "chat_messages" in data[0])):
                    first = data[0] if isinstance(data, list) and data and isinstance(data[0], dict) else {}
                    which = "chatgpt" if "mapping" in first else "claude" if ("chat_messages" in first or
                                                                             base == "projects.json") else \
                        "gemini" if "gemini" in low else "ai"
                    for t in _ai_texts(data):
                        add(which, t)
                elif "memor" in base:                                    # an AI's saved memories, any shape
                    vals = [v for v in re.findall(r'"((?:[^"\\]|\\.){15,})"', json.dumps(data, ensure_ascii=False))
                            if not re.match(r"^[0-9a-f-]{20,}$|^\d{4}-\d\d-\d\d", v)]
                    if vals:
                        add("ai", "Memories another AI saved about the user:\n" +
                            "\n".join("- " + _clean(json.loads(f'"{v}"'), 500) for v in vals[:400]))
            except (ValueError, UnicodeDecodeError, KeyError, TypeError, OSError):
                continue
        if wa_threads:
            for t in _chat_texts(wa_threads):
                add("whatsapp", t)
        if meta_threads:
            hint = meta_profile.get("Name") or meta_profile.get("Username") or ""
            for t in _chat_texts(meta_threads, hint):
                add(meta_kind, t)
        if meta_profile:
            keep = {k: v for k, v in meta_profile.items()
                    if re.fullmatch(r"name|username|bio|website|category|city|current city|hometown|gender pronouns?",
                                    k, re.I)}
            if keep:
                add(meta_kind, "Profile: " + "; ".join(f"{k}: {v}" for k, v in keep.items()))
        if plays:
            add("spotify", "Most-played artists on Spotify (hours): " +
                ", ".join(f"{a} ({ms / 3_600_000:.1f})" for a, ms in plays.most_common(25)))
    finally:
        src.close()
    return {b: [t for t in ts if not is_sensitive(t[:300]) or b in ("whatsapp", "instagram", "facebook", "chatfiles")
                or (b.endswith("mem") and not is_secret(t))]
            for b, ts in out.items()}


def _ai_texts(data) -> list[str]:
    """User messages from ChatGPT / Claude / Gemini exports."""
    return _texts_from_export_json(data)


def _texts_from_export(f: Path) -> list[str]:
    """Kept for anything that still calls it: every text from one dropped file, all buckets together."""
    return [t for ts in _sorted_texts(f).values() for t in ts]


def _texts_from_export_json(data) -> list[str]:
    """User messages from ChatGPT / Claude / Gemini exports."""
    # 2026-12-09: one text per conversation (its title + the user's messages, in order), secrets dropped per
    # message; ChatGPT's "About you" custom instructions; Claude message text from content blocks too.
    def conv_text(title: str, msgs: list[str]) -> str:
        keep = [_clean(m, 1500) for m in msgs if m and m.strip() and not is_sensitive(m[:600])]
        return (f"--- Conversation: {_clean(title, 120) or '(untitled)'}\n" + "\n".join("- " + m for m in keep)) \
            if keep else ""

    out = []
    if isinstance(data, list):
        for conv in data:
            if not isinstance(conv, dict):
                continue
            if "mapping" in conv:                                       # ChatGPT
                nodes = [(n or {}).get("message") or {} for n in (conv.get("mapping") or {}).values()]
                nodes.sort(key=lambda m: m.get("create_time") or 0)
                msgs = []
                for m in nodes:
                    if (m.get("author") or {}).get("role") != "user":
                        continue
                    c = m.get("content") or {}
                    if c.get("content_type") == "user_editable_context":    # "About you" custom instructions
                        about = " ".join(str(c.get(k) or "") for k in ("user_profile", "user_instructions"))
                        if about.strip():
                            out.append("ChatGPT custom instructions (what the user told ChatGPT about themselves): "
                                       + _clean(about, 3000))
                        continue
                    msgs.append(" ".join(p for p in (c.get("parts") or []) if isinstance(p, str)))
                out.append(conv_text(conv.get("title", ""), msgs))
            elif "chat_messages" in conv:                               # Claude
                msgs = []
                for m in conv.get("chat_messages") or []:
                    if m.get("sender") == "human":
                        t = m.get("text") or " ".join(b.get("text", "") for b in m.get("content") or []
                                                      if isinstance(b, dict) and b.get("type") == "text")
                        msgs.append(t)
                out.append(conv_text(conv.get("name", ""), msgs))
            elif "prompt_template" in conv or ("docs" in conv and "name" in conv):   # Claude projects.json
                about = " ".join(str(conv.get(k) or "") for k in ("name", "description", "prompt_template"))
                if about.strip() and not is_sensitive(about):
                    out.append("Claude project: " + _clean(about, 2000))
            elif "title" in conv and str(conv.get("header", "")).lower().startswith("gemini"):  # Gemini Takeout
                t = re.sub(r"^Prompted\s+", "", conv.get("title", ""))
                if t.strip() and not is_sensitive(t):
                    out.append("- " + _clean(t, 1500))
    return [t for t in out if t]


# ---------------------------------------------------------------- AI chats kept on this PC (2026-12-09)
# "i want all the details from claude, chatgpt to be saved in the memory map": Claude Code keeps every chat in
# ~/.claude/projects/<folder>/<session>.jsonl and OpenAI Codex in ~/.codex/sessions/**.jsonl. Only the user's
# own typed messages are read (no tool output, no system text), each message once (a count per file is kept).
# claude.ai / chatgpt.com chats live online: those come in through their exports (drop folder or Downloads).
QUEUE = DATA / "memory-queue.jsonl"                                # chunks still to read (big histories)
_LOCAL_SKIP = re.compile(r"^(<|this session is being continued|caveat:|\[request interrupted|# agents\.md|"
                         r"\[image|no response requested)", re.I)


def _local_ai_files() -> list[tuple[str, Path]]:
    home = Path.home()
    out = [("Claude Code", p) for p in (home / ".claude" / "projects").glob("*/*.jsonl")]
    out += [("Codex (ChatGPT's coding app)", p) for p in (home / ".codex" / "sessions").rglob("*.jsonl")]
    return out


def _local_ai_messages(path: Path) -> list[str]:
    out = []
    try:
        fh = path.open(encoding="utf-8", errors="ignore")
    except OSError:
        return out
    with fh:
        for line in fh:
            if '"user"' not in line:
                continue
            try:
                o = json.loads(line)
            except ValueError:
                continue
            texts: list = []
            if o.get("type") == "user" and not o.get("isMeta"):                  # Claude Code
                c = (o.get("message") or {}).get("content")
                texts = [c] if isinstance(c, str) else [b.get("text", "") for b in c or []
                                                         if isinstance(b, dict) and b.get("type") == "text"]
            elif o.get("type") == "response_item":                               # Codex
                p = o.get("payload") or {}
                if p.get("type") == "message" and p.get("role") == "user":
                    texts = [b.get("text", "") for b in p.get("content") or []
                             if isinstance(b, dict) and b.get("type") in ("input_text", "text")]
            for t in texts:
                t = (t or "").strip()
                if len(t) >= 15 and not _LOCAL_SKIP.match(t) and not is_sensitive(t[:800]):
                    out.append(_clean(t, 3000))
    return out


def _local_ai_new() -> tuple[list[tuple[str, list[str]]], dict]:
    """New messages since last time, grouped per app+folder. Returns (groups, new counts to save after)."""
    done = dict(_state().get("local_ai", {}))                      # path -> [messages read, file size then]
    groups: dict[str, list[str]] = {}
    for app, f in _local_ai_files():
        try:
            key, size = str(f), f.stat().st_size
            was = done.get(key, [0, -1])
            was = was if isinstance(was, list) else [was, -1]
            if was[1] == size:                                   # unchanged since last time: nothing new
                continue
            msgs = _local_ai_messages(f)
            new = msgs[int(was[0]):]
            done[key] = [len(msgs), size]
            if new:
                where = re.sub(r"^C--Users-[^-]+(-[^-]+)?-(OneDrive-)?(Desktop-)?", "", f.parent.name) \
                    if app == "Claude Code" else "Codex"
                groups.setdefault(f"{app} - project '{where}'", []).extend(new)
        except Exception:  # noqa: BLE001
            logger.exception("Memory map: could not read %s", f)
    return [(k, v) for k, v in groups.items()], done


def _more_files() -> list[tuple[str, Path]]:
    """Small places that hold details about the user: Jarvis's own notes and settings, and the notes Claude
    keeps while building things with the user (never keys: phone pairing, credentials and tokens are not read)."""
    home, out = Path.home(), []
    for name in ("study/coach.json", "deadlines.json", "reminders.json", "buddy.json", "learning-state.json",
                 "learning-settings.json", "apps.json", "youtube-stats.json", "automations.json", "quick-buttons.json",
                 "buddy-idea.json", "upgrades.json", "selfcheck.json"):
        out.append(("Jarvis's own notes and settings about the user", DATA / name))
    out += [("Jarvis's own notes and settings about the user", home / ".openjarvis" / n) for n in ("MEMORY.md", "SOUL.md")]
    out += [("Claude Code's saved memories about the user (notes Claude kept while building things with them)", p)
            for p in (home / ".claude" / "projects").glob("*/memory/*.md") if p.name != "MEMORY.md"]
    for d in ("Jarvis learned", "Jarvis reports", "Jarvis notes"):
        out += [(f"the user's Desktop folder '{d}' (what Jarvis wrote for them)", p)
                for p in (home / "OneDrive" / "Desktop" / d).glob("*.md")]
    return out


def _more_new() -> list[tuple[str, list[str]]]:
    """Files from _more_files() that are new or changed since the last read (read marks in state 'more')."""
    st = _state()
    done = dict(st.get("more", {}))
    groups: dict[str, list[str]] = {}
    for label, f in _more_files():
        try:
            size = f.stat().st_size
            if done.get(str(f)) == size or size < 3:
                continue
            text = f.read_text(encoding="utf-8", errors="ignore")
            if f.name == "MEMORY.md":                               # the map's own summary: not news
                text = re.sub(re.escape(START) + r".*?" + re.escape(END), "", text, flags=re.S)
            done[str(f)] = size
            if text.strip():
                groups.setdefault(label, []).append(f"[{f.name}]\n" + text[:200000])
        except OSError:
            continue
    st = _state()
    st["more"] = done
    _save_state(st)
    return list(groups.items())


def _enqueue(source: str, chunks: list[str]) -> None:
    if not chunks:
        return
    DATA.mkdir(exist_ok=True)
    with _lock, QUEUE.open("a", encoding="utf-8") as fh:
        for ch in chunks:
            fh.write(json.dumps({"source": source, "text": ch}, ensure_ascii=False) + "\n")


def _dequeue(n: int) -> list[dict]:
    with _lock:
        try:
            items = [json.loads(x) for x in QUEUE.read_text(encoding="utf-8").splitlines() if x.strip()]
        except (OSError, ValueError):
            return []
        take, rest = items[:n], items[n:]
        QUEUE.write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in rest), encoding="utf-8")
        return take


def queue_size() -> int:
    try:
        return sum(1 for x in QUEUE.read_text(encoding="utf-8").splitlines() if x.strip())
    except OSError:
        return 0


# exports the user downloaded but didn't move: recognised by what is inside (zips in Downloads, last 120 days)
_EXPORT_SIGNS = re.compile(r"conversations\.json$|/messages/inbox/|^profile\.csv$|positions\.csv$|"
                           r"streaminghistory|streaming_history_audio|takeout/.*(youtube|gemini)|_chat\.txt$|"
                           r"whatsapp chat", re.I)


def _download_exports() -> list[Path]:
    import zipfile
    st = _state()
    skip = set(st.get("dl_skip", []))
    found, newskip = [], []
    dl = Path.home() / "Downloads"
    try:
        zips = [p for p in dl.glob("*.zip") if time.time() - p.stat().st_mtime < 120 * 86400
                and p.stat().st_size < 4_000_000_000]
    except OSError:
        return []
    for p in zips:
        key = f"{p.name}|{p.stat().st_size}"
        if key in skip:
            continue
        try:
            with zipfile.ZipFile(p) as z:
                hit = "whatsapp chat" in p.name.lower() or any(_EXPORT_SIGNS.search(n) for n in z.namelist())
        except (OSError, zipfile.BadZipFile):
            hit = False
        (found if hit else newskip).append(p if hit else key)
    if newskip:
        st = _state()
        st["dl_skip"] = sorted(set(st.get("dl_skip", [])) | set(newskip))[-500:]
        _save_state(st)
    return found


def gather_everywhere(max_calls: int = 48, only_imports: bool = False, fresh: bool = False) -> dict:
    """Read every source (or only new files in the drop folder) and add lasting facts. Runs in the background; progress in gather_status()."""
    from openjarvis.server import command_router as cr
    g = _gather
    g.update(running=True, done=[], added=0, updated=0, error="", at=time.time())
    calls = 0
    if only_imports:
        max_calls = min(max_calls, 12)                           # background passes stay light (every 5 min)

    def run(source: str, chunks: list[str], queue_rest: bool = False) -> None:
        nonlocal calls
        g["step"] = source
        a = u = 0
        for i, ch in enumerate(chunks):
            if calls >= max_calls:
                if queue_rest:                                   # read once only: keep the rest for later passes
                    _enqueue(source, chunks[i:])
                break
            calls += 1
            try:
                x, y = _extract(source, ch)
                a, u = a + x, u + y
            except Exception:  # noqa: BLE001
                logger.exception("Memory map gather: %s failed", source)
        g["added"] += a
        g["updated"] += u
        g["done"].append({"source": source, "added": a, "updated": u, "parts": len(chunks)})

    if fresh:                                                    # read every source again from the start
        stt = _state()
        for k in ("imported", "local_ai", "more", "dl_skip"):
            stt.pop(k, None)
        _save_state(stt)
    try:
        seed()
        if not only_imports:                                    # the hourly drop-folder check skips 1-4
            # 1. every past Jarvis chat (the hourly pass only reads new messages)
            msgs = []
            for f in sorted(CHATS.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
                try:
                    for m in json.loads(f.read_text(encoding="utf-8")).get("messages", []):
                        if m.get("role") == "user" and len((m.get("content") or "").strip()) > 12:
                            t = _clean(m["content"], 3000)
                            if not is_sensitive(t):
                                msgs.append("- " + t)
                except (OSError, ValueError):
                    continue
            run("your Jarvis chats", _chunks(msgs, split=True), queue_rest=True)
            # 2. documents about the user: resume, certificates, internships, awards (from the notes index)
            docs = []
            try:
                con = sqlite3.connect(DATA / "notes-index.db")
                pat = re.compile(r"resume|\bcv\b|certificate|internship|offer|profile|\bbio\b|about me|achievement|award|"
                                 r"participation|hackathon|scholarship|marksheet|transcript", re.I)
                paths = [p for (p,) in con.execute("select path from files") if pat.search(Path(p).name)]
                for p in paths[:60]:
                    text = " ".join(t for (t,) in con.execute("select text from chunks where path=? order by part limit 6", (p,)))
                    if text.strip():
                        docs.append(f"[{Path(p).name}] {_clean(text, 6000)}")
                con.close()
            except sqlite3.Error:
                pass
            run("your documents (resume, certificates)", _chunks(docs, split=True), queue_rest=True)
            # 3. Gmail: who writes to the user and about what (senders + subjects only, last 90 days)
            tools = cr._tools()
            mail = ""
            for search in ("", "{college university hackathon internship certificate course registration}"):
                st, txt = cr._run_tool(tools, "check_email", {"search": search, "unread_only": False, "days": 90,
                                                              "max_results": 40})
                if st == "ok":
                    mail += txt + "\n"
            run("your Gmail (senders and subjects)", _chunks([mail])[:3] if mail.strip() else [])
            # 4. calendar: not read here - the deadline radar already puts calendar exams/deadlines on the map
            #    (seed); reading it again only made duplicates (tested 2026-12-08: 7 of 7 were repeats).
        # 5. exports dropped into Desktop\JARVIS\Memory import: WhatsApp, Instagram, Facebook, LinkedIn,
        #    Spotify, YouTube, other AIs, plain notes (each file/folder read once)
        seen, new_seen = _imports_run(run)
        stt = _state()
        stt["imported"] = sorted(seen | set(new_seen))
        if not only_imports:
            stt["chats_at"] = max(float(stt.get("chats_at", 0)), time.time() * 1000)
        _save_state(stt)
        # 6. AI chats kept on this PC (Claude Code, Codex): only messages not read before
        groups, done_counts = _local_ai_new()
        for label, msgs in groups:
            run(label, _chunks(["- " + m for m in msgs]), queue_rest=True)
        stt = _state()
        stt["local_ai"] = done_counts
        _save_state(stt)
        # 6b. 2026-12-18 "even the tiniest details": Jarvis's own notes and settings, Claude's saved notes
        for label, texts in _more_new():
            run(label, _chunks(texts, split=True), queue_rest=True)
        # 7. what earlier passes had to leave for later (big exports / histories)
        while calls < max_calls:
            items = _dequeue(max_calls - calls)
            if not items:
                break
            for it in items:
                run(it.get("source", "earlier imports"), [it.get("text", "")], queue_rest=True)
        g["queued"] = queue_size()
        write_summary()
    except Exception as exc:  # noqa: BLE001
        logger.exception("Memory map gather failed")
        g["error"] = str(exc)[:200]
    g.update(running=False, step="", at=time.time())
    logger.warning("Memory map gathered from everywhere: %d new, %d updated (%d model calls)", g["added"],
                   g["updated"], calls)
    return dict(g)


def _import_key(f: Path) -> str:
    if f.is_dir():
        files = [p for p in f.rglob("*") if p.is_file()]
        return f"{f.name}|dir|{len(files)}|{sum(p.stat().st_size for p in files)}"
    return ("dl:" if f.parent == Path.home() / "Downloads" else "") + f"{f.name}|{f.stat().st_size}"


def _new_imports() -> list[Path]:
    seen = set(_state().get("imported", []))
    try:
        drop = [f for f in sorted(ensure_import_dir().iterdir()) if not f.name.startswith(("READ ME", "~", "."))]
    except OSError:
        drop = []
    # 2026-12-09: the user keeps exported chats in Desktop\JARVIS\chats - read from there too (no copies needed)
    chats = ensure_import_dir().parent / "chats"
    try:
        drop += [f for f in sorted(chats.iterdir()) if f.is_file() and f.name.lower().startswith("whatsapp chat")
                 and f.name not in {d.name for d in drop}] if chats.is_dir() else []
    except OSError:
        pass
    have = {f.name for f in drop}
    found = drop + [f for f in _download_exports() if f.name not in have]    # same file in both: read once
    return [f for f in found if _import_key(f) not in seen]


def _imports_run(run) -> tuple[set, list]:  # noqa: ANN001
    """Read new files/folders in the drop folder and run one gather step per kind of source."""
    seen = set(_state().get("imported", []))
    buckets: dict[str, list[str]] = {}
    new_seen = []
    for f in _new_imports():
        try:
            for b, ts in _sorted_texts(f, deep=True).items():
                buckets.setdefault(b, []).extend(ts)
            new_seen.append(_import_key(f))
        except Exception:  # noqa: BLE001
            logger.exception("Memory map: could not read %s", f.name)
    for b, label in BUCKETS.items():
        if buckets.get(b):
            size = 2500 if b.endswith("mem") else 7000                 # saved-memory notes: about one per read
            run(label, _chunks(buckets[b], size, split=True), queue_rest=True)  # all of it; the rest waits
    return seen, new_seen


def import_status() -> dict:
    """What is waiting in the drop folder (names only), for the tool and the page."""
    return {"folder": str(_import_dir()), "waiting": [f.name for f in _new_imports()]}


def start_gather(only_imports: bool = False, fresh: bool = False, max_calls: int = 48) -> bool:
    if _gather["running"]:
        return False
    _gather["running"] = True
    threading.Thread(target=gather_everywhere, kwargs={"only_imports": only_imports, "fresh": fresh,
                                                       "max_calls": max_calls}, name="memory-gather",
                     daemon=True).start()
    return True


def gather_status() -> dict:
    return dict(_gather)


def _loop() -> None:
    time.sleep(150)                                              # after the start-up rush
    n = 0
    while True:                                                  # every 5 minutes; the chat pass hourly
        try:
            hourly = n % 12 == 0
            if hourly:
                if n % 72 == 0:
                    seed()
                learn_from_chats()
                buddy_idea()
            if not _gather["running"]:
                if _new_imports():                               # something new dropped in / downloaded
                    time.sleep(60)                               # let a big copy/unzip finish first
                    start_gather(only_imports=True)
                elif queue_size() or (hourly and _local_ai_new()[0]):   # big history still being read; new
                    start_gather(only_imports=True)              # Claude Code / Codex messages (hourly)
        except Exception:  # noqa: BLE001
            logger.exception("Memory map background pass failed")
        n += 1
        time.sleep(300)


# ------------------------------------------------------------------ the buddy's daily "I could learn..." idea
IDEA_FILE = DATA / "buddy-idea.json"
IDEA_START, IDEA_END = "<!-- buddy-idea:start -->", "<!-- buddy-idea:end -->"
IDEA_PROMPT = (
    "You are Jarvis, a personal AI assistant on the user's Windows PC (chat, voice, a desktop buddy, a phone "
    "app). Below is what your desktop buddy recently noticed about the user from their screen, what else you "
    "learned about them lately, the abilities (tools) you already have, and ideas you suggested before.\n"
    "Suggest ONE new ability you could add to yourself that would really help THIS user with what they are "
    "doing now (their studies, projects, tools, deadlines). It must be small and self-contained: one new tool "
    "that works on this PC with Python (files, web lookups, calculations, reminders, study aids, summaries...). "
    "Not something you can already do, not a repeat of an earlier idea, nothing that needs passwords, payments "
    "or sending messages for them. Reply with JSON only: "
    '{"idea": "<one short friendly sentence starting with: I could learn to ...>", '
    '"why": "<one short sentence on how it helps them, naming what the buddy noticed>", '
    '"request": "<a clear instruction for upgrade_myself describing the new ability>"}')


def _idea_block(text: str) -> None:
    try:
        old = MEMORY_MD.read_text(encoding="utf-8") if MEMORY_MD.exists() else ""
        if IDEA_START in old and IDEA_END in old:
            old = (old[:old.index(IDEA_START)].rstrip() + "\n" + old[old.index(IDEA_END) + len(IDEA_END):].lstrip("\n"))
        new = old.rstrip() + ("\n\n" + IDEA_START + "\n" + text + "\n" + IDEA_END + "\n" if text else "\n")
        if new != old:
            MEMORY_MD.write_text(new, encoding="utf-8")
    except Exception:  # noqa: BLE001
        logger.exception("Buddy idea: could not update MEMORY.md")


def buddy_idea(force: bool = False) -> dict | None:
    """2026-12-17: once a day (from 9 am) turn what the buddy learned into one suggestion for a new ability.
    Saved in data/buddy-idea.json (the buddy shows it as a pop-up) and in MEMORY.md, so when the user says
    "yes, learn it" Jarvis knows what to add with upgrade_myself. Nothing is changed without that yes."""
    from openjarvis.server import command_router as cr
    from openjarvis.server.self_care import _json_in
    try:
        st = json.loads(IDEA_FILE.read_text(encoding="utf-8")) if IDEA_FILE.exists() else {}
    except (OSError, ValueError):
        st = {}
    day = date.today().isoformat()
    if st.get("id", "")[:10] == day and not force:
        return None
    if datetime.now().hour < 9 and not force:
        return None
    if st.get("id", "")[:10] and st.get("status") == "new" and st["id"][:10] < day:
        _idea_block("")                                          # yesterday's idea wasn't taken up: drop it
    g = graph()
    nodes = [n for n in g["nodes"] if n["kind"] != "me"]
    seen = sorted((n for n in nodes if n.get("source") == "from:screen"), key=lambda n: -(n["updated"] or 0))[:15]
    if not seen:
        return None
    recent = sorted((n for n in nodes if n.get("source") != "from:screen"), key=lambda n: -(n["updated"] or 0))[:15]
    fmt = lambda ns: "\n".join(f"- [{n['kind']}] {n['title']}: {_clean(n['details'] or '', 140)}" for n in ns)  # noqa: E731
    try:
        from openjarvis.core.registry import ToolRegistry
        tools = ", ".join(sorted(ToolRegistry.keys()))
    except Exception:  # noqa: BLE001
        tools = "(unknown)"
    past = [p.get("idea", "") for p in st.get("past", [])][-20:]
    user = (f"WHAT THE BUDDY NOTICED ON THEIR SCREEN:\n{fmt(seen)}\n\nOTHER RECENT THINGS ABOUT THEM:\n{fmt(recent)}"
            f"\n\nYOUR TOOLS NOW: {tools[:2500]}\n\nEARLIER IDEAS (don't repeat): {'; '.join(past) or '(none)'}")
    got = _json_in(cr._ask_llm(IDEA_PROMPT, user, max_tokens=3000)) or {}
    idea, why, req = (" ".join(str(got.get(k) or "").split()) for k in ("idea", "why", "request"))
    if not (idea and req):
        logger.info("Buddy idea: the model gave no usable idea")
        return None
    new = {"id": day + "-" + str(int(time.time())), "idea": idea[:240], "why": why[:240], "request": req[:800],
           "status": "new", "made": time.time()}
    past_list = (st.get("past", []) + ([{k: st[k] for k in ("id", "idea") if k in st}] if st.get("idea") else []))[-30:]
    IDEA_FILE.write_text(json.dumps({**new, "past": past_list}, indent=1, ensure_ascii=False), encoding="utf-8")
    _idea_block(f"## Today's idea to improve yourself (from what the buddy noticed, {day})\n"
                f"You suggested to the user: \"{new['idea']}\" ({new['why']})\n"
                f"If the user says yes / learn it / do it / go ahead (about this idea), call upgrade_myself with "
                f"this request: {new['request']}\nIf they say no, drop it and don't bring it up again.")
    logger.info("Buddy idea: %s", new["idea"])
    return new


def start(app) -> None:  # noqa: ANN001
    ensure_import_dir()
    threading.Thread(target=_loop, name="memory-map", daemon=True).start()


# ------------------------------------------------------------------ web page + API
router = APIRouter(tags=["memory-map"])


def _guard(request: Request) -> None:
    """The PC itself may read and change the map; through Tailscale it needs the Lite access code."""
    h = request.headers
    remote = (request.client is not None and request.client.host not in ("127.0.0.1", "::1", "localhost")) \
        or "x-forwarded-for" in h or any(k.lower().startswith("tailscale-") for k in h.keys())
    if remote:
        from openjarvis.server.lite_router import _check
        _check(request)


@router.get("/memory-map", response_class=HTMLResponse, include_in_schema=False)
def page() -> HTMLResponse:
    return HTMLResponse(PAGE.read_text(encoding="utf-8"), headers={"Cache-Control": "no-cache"})


@router.get("/v1/memory-map")
def get_map(request: Request) -> dict:
    _guard(request)
    return graph()


@router.post("/v1/memory-map/node")
async def save_node(request: Request) -> dict:
    _guard(request)
    b = await request.json()
    try:
        if b.get("id"):
            update_node(int(b["id"]), b.get("kind", ""), b.get("title", ""), b.get("details", ""))
            nid = int(b["id"])
        else:
            nid, _ = upsert(b.get("kind", "fact"), b.get("title", ""), b.get("details", ""), "you",
                            b.get("link_to") or None, b.get("label", ""), replace=True)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except KeyError:
        raise HTTPException(status_code=404, detail="That memory is gone.")
    write_summary()
    return {"ok": True, "id": nid}


@router.delete("/v1/memory-map/node/{nid}")
def delete_node(nid: int, request: Request) -> dict:
    _guard(request)
    try:
        title = forget(nid)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    write_summary()
    return {"ok": bool(title), "title": title}


# Quiz results (2027-01-02): "Quiz me" on the PC and on the phone read them from their chats and keep them together here.
QUIZ = DATA / "memory-quiz.json"
_quiz_lock = threading.Lock()


def _quiz_entry(e) -> dict | None:
    try:
        of, right, at = int(e["of"]), int(e["right"]), int(e["at"])
        eid, topic = str(e["id"])[:80], _clean(str(e["topic"]), 120)
        qs = [{"q": _clean(str(x["q"]), 300), "ok": bool(x["ok"])} for x in e["qs"][:20]]
    except (KeyError, TypeError, ValueError, OverflowError):
        return None
    return {"id": eid, "topic": topic, "at": at, "right": right, "of": of, "qs": qs} if eid and topic and 0 <= right <= of <= 20 else None


def merge_quizzes(new: list) -> list[dict]:
    with _quiz_lock:
        try:
            old = json.loads(QUIZ.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            old = []
        both = {e["id"]: e for e in old}
        both.update({e["id"]: e for e in map(_quiz_entry, new[:300]) if e})
        log = sorted(both.values(), key=lambda e: e["at"])[-300:]
        if log != old:
            DATA.mkdir(exist_ok=True)
            tmp = QUIZ.with_suffix(".tmp")
            tmp.write_text(json.dumps(log, ensure_ascii=False), encoding="utf-8")
            tmp.replace(QUIZ)
    return log


@router.post("/v1/memory-map/quiz")
async def quizzes(request: Request) -> dict:
    _guard(request)
    b = await request.json()
    new = b.get("log") if isinstance(b, dict) else None
    return {"log": merge_quizzes(new if isinstance(new, list) else [])}


@router.post("/v1/memory-map/link")
async def add_link(request: Request) -> dict:
    _guard(request)
    b = await request.json()
    with _lock, _con() as c:
        ids = {r["id"] for r in c.execute("select id from nodes where id in (?,?)", (int(b["a"]), int(b["b"])))}
        if len(ids) != 2:
            raise HTTPException(status_code=404, detail="Both memories must exist.")
        _link(c, int(b["a"]), int(b["b"]), b.get("label", ""))
    return {"ok": True}


@router.delete("/v1/memory-map/link")
def del_link(a: int, b: int, request: Request) -> dict:
    _guard(request)
    unlink(a, b)
    return {"ok": True}


@router.post("/v1/memory-map/learn")
def learn_now(request: Request) -> dict:
    _guard(request)
    added = seed()
    res = learn_from_chats()
    return {"ok": True, "seeded": added, **res}


@router.post("/v1/lite/memory")
async def phone_sync(request: Request) -> dict:
    """The phone app's memories join the map; the phone gets the map's main memories back (2026-12-08)."""
    from openjarvis.server.lite_router import _check
    _check(request)
    b = await request.json()
    added = 0
    for fact in (b.get("facts") or [])[:200]:
        fact = _clean(fact, 300)
        if not fact or is_sensitive(fact):
            continue
        title = _clean(re.split(r"[.,;:!?]", fact)[0], 60) or fact[:60]
        try:
            _, created = upsert("fact", title, fact if fact != title else "", "phone", respect_forgotten=True)
            added += created
        except ValueError:
            continue
    city = _clean(b.get("city"), 40)
    if city:
        try:
            upsert("place", city, "Home city (from the phone app)", "phone", "You", "lives in", respect_forgotten=True)
        except ValueError:
            pass
    if added or city:
        write_summary()
    g = graph()
    back = [n["title"] + (f" - {n['details']}" if n["details"] else "") for n in
            sorted(g["nodes"], key=lambda n: -(n["updated"] or 0)) if n["kind"] != "me" and n["source"] != "phone"]
    return {"ok": True, "added": added, "facts": [_clean(x, 160) for x in back[:60]]}


@router.post("/v1/memory-map/gather")
def gather_now(request: Request) -> dict:
    _guard(request)
    ensure_import_dir()
    q = request.query_params                                     # ?fresh=1&calls=150: re-read everything
    started = start_gather(fresh=q.get("fresh") == "1", max_calls=min(int(q.get("calls") or 48), 400))
    return {"ok": True, "started": started, **gather_status()}


@router.get("/v1/memory-map/gather")
def gather_progress(request: Request) -> dict:
    _guard(request)
    return gather_status()
