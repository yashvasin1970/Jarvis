"""More Jarvis abilities (2026-12-06, the user picked "add all" from: ask your notes, study planner,
file tidy-up, safety backup, deadline radar; the YouTube helper is in image-tools and "full Jarvis on
the phone" in server/lite_router.py).

* search_notes     - the user's notes, PDFs, Word and PowerPoint files on D: and in their own folders
                     are indexed (data/notes-index.db, SQLite full-text search; refreshed every 6 h by
                     the self-doctor) so Jarvis can answer from them, citing file and page.
* make_study_plan  - spreads a subject's topics over the days before an exam (last day(s) for
                     revision), saves a checklist page in Desktop\\JARVIS\\Study and sets one reminder
                     per study day (data/reminders.json, fired by pc-tools).
* tidy_files       - "clean my Downloads" (sort files into folders) or "find duplicate files": a plan
                     first; nothing moves until the user clicks Apply in a window (pc-tools/plan_confirm.py);
                     duplicates go to the Recycle Bin (restorable); moves can be undone.
* backup_files     - a weekly copy of the user's important files (D: documents) to OneDrive\\Jarvis Backup
                     (the self-doctor runs it; this tool shows the status or runs it now).
* deadlines        - deadlines found each morning in Gmail and the calendar (server/self_care.py runs
                     the scan), plus ones the user adds; warned about 3 days ahead on the PC and phone.
"""

from __future__ import annotations

import hashlib
import html
import json
import logging
import os
import re
import shutil
import sqlite3
import subprocess
import threading
import time
import uuid
import zipfile
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult
from openjarvis.tools._stubs import BaseTool, ToolSpec

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parents[4]                 # OpenJarvis
DATA = ROOT / "data"
USER = Path.home()
PC_PYTHONW = ROOT / "python" / "cpython-3.12-windows-x86_64-none" / "pythonw.exe"


def _desktop() -> Path:
    try:
        from openjarvis.server.lite_router import _desktop as d
        return d()
    except Exception:  # noqa: BLE001
        return USER / "OneDrive" / "Desktop"


def _setting(name: str, default: str = "") -> str:
    try:
        for line in (ROOT / "JARVIS-SETTINGS.txt").read_text(encoding="utf-8-sig").splitlines():
            k, sep, v = line.partition("=")
            if sep and not k.strip().startswith("#") and k.strip() == name and v.strip():
                return v.strip()
    except OSError:
        pass
    return default


def _allowed_roots() -> list[Path]:
    try:
        import tomllib
        cfg = tomllib.loads((USER / ".openjarvis" / "config.toml").read_text(encoding="utf-8"))
        return [Path(d).resolve() for d in cfg.get("security", {}).get("allowed_dirs", []) if d]
    except Exception:  # noqa: BLE001
        return [_desktop().resolve()]


def _allowed(p: Path) -> bool:
    try:
        p = p.resolve()
    except OSError:
        return False
    return any(p == r or p.is_relative_to(r) for r in _allowed_roots())


def _jload(p: Path, default):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _jsave(p: Path, data) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    tmp.replace(p)


def _ok(name: str, text: str, success: bool = True) -> ToolResult:
    return ToolResult(tool_name=name, content=text, success=success)


# ================================================================== 1. notes index + search_notes
INDEX = DATA / "notes-index.db"
NOTE_EXTS = {".pdf", ".docx", ".pptx", ".txt", ".md"}
SKIP_DIRS = {"jarvis", "jarvis code", "node_modules", ".git", "$recycle.bin", "system volume information",
             "appdata", "__pycache__", ".venv"}
MAX_FILE = 80 * 2**20
_index_lock = threading.Lock()
_index_state: dict[str, Any] = {"running": False, "last": None}


def note_roots() -> list[Path]:
    extra = [p.strip() for p in _setting("NOTES_FOLDERS", "").split(";") if p.strip()]
    roots = [Path("D:/"), USER / "Documents", USER / "Downloads", USER / "OneDrive" / "Documents", _desktop()]
    roots += [Path(p) for p in extra]
    out = []
    for r in roots:
        if r.exists() and _allowed(r) and r.resolve() not in [o.resolve() for o in out]:
            out.append(r)
    return out


def _db() -> sqlite3.Connection:
    DATA.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(INDEX, timeout=30)
    con.execute("create table if not exists files(path text primary key, mtime real, size integer, parts integer, status text)")
    con.execute("create virtual table if not exists chunks using fts5(path unindexed, part unindexed, text, "
                "tokenize='porter unicode61')")
    return con


def _xml_text(xml: str) -> str:
    xml = re.sub(r"</(w:p|a:p)>", "\n", xml)
    xml = re.sub(r"<[^>]+>", "", xml)
    return html.unescape(xml)


def _extract(p: Path) -> list[tuple[str, str]]:
    """-> [(part label, text)]: 'p. 3' for PDF pages, 'slide 2', or '' for plain chunks."""
    ext = p.suffix.lower()
    if ext == ".pdf":
        import pypdfium2 as pdfium
        out = []
        pdf = pdfium.PdfDocument(str(p))
        try:
            for i in range(min(len(pdf), 600)):
                page = pdf[i]
                tp = page.get_textpage()
                out.append((f"p. {i + 1}", tp.get_text_range()))
                tp.close()
                page.close()
        finally:
            pdf.close()
        return out
    if ext == ".pptx":
        out = []
        with zipfile.ZipFile(p) as z:
            slides = sorted((n for n in z.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)),
                            key=lambda n: int(re.search(r"(\d+)", n.rsplit("/", 1)[1]).group(1)))
            for n in slides:
                out.append((f"slide {re.search(r'(\d+)', n.rsplit('/', 1)[1]).group(1)}",
                            _xml_text(z.read(n).decode("utf-8", "ignore"))))
        return out
    if ext == ".docx":
        with zipfile.ZipFile(p) as z:
            text = _xml_text(z.read("word/document.xml").decode("utf-8", "ignore"))
    else:
        text = p.read_text(encoding="utf-8", errors="ignore")
    text = text[:2_000_000]
    return [("", text[i:i + 1800]) for i in range(0, len(text), 1500)]


def build_index(force: bool = False) -> dict:
    """Index new or changed files; forget deleted ones. Safe to call often (only changes are read)."""
    if not _index_lock.acquire(blocking=False):
        return {"busy": True}
    _index_state["running"] = True
    t0 = time.time()
    added = removed = failed = no_text = 0
    try:
        con = _db()
        known = {r[0]: (r[1], r[2]) for r in con.execute("select path, mtime, size from files")}
        seen = set()
        for root in note_roots():
            for dirpath, dirnames, filenames in os.walk(root):
                dirnames[:] = [d for d in dirnames if d.lower() not in SKIP_DIRS and not d.startswith(".")]
                for fn in filenames:
                    p = Path(dirpath) / fn
                    if p.suffix.lower() not in NOTE_EXTS or fn.startswith("~$"):
                        continue
                    try:
                        st = p.stat()
                    except OSError:
                        continue
                    key = str(p)
                    if key in seen:
                        continue
                    seen.add(key)
                    if st.st_size > MAX_FILE or st.st_size == 0:
                        continue
                    if not force and known.get(key) == (st.st_mtime, st.st_size):
                        continue
                    try:
                        parts = [(lab, re.sub(r"[ \t]+", " ", txt).strip()) for lab, txt in _extract(p)]
                        parts = [(lab, txt) for lab, txt in parts if len(txt) > 20]
                        status = "ok" if parts else "no text (scanned?)"
                        no_text += 0 if parts else 1
                    except Exception as exc:  # noqa: BLE001
                        parts, status = [], f"unreadable: {exc.__class__.__name__}"
                        failed += 1
                    with con:
                        con.execute("delete from chunks where path = ?", (key,))
                        con.executemany("insert into chunks(path, part, text) values (?,?,?)",
                                        [(key, lab, txt) for lab, txt in parts])
                        con.execute("insert or replace into files values (?,?,?,?,?)",
                                    (key, st.st_mtime, st.st_size, len(parts), status))
                    added += 1
        for key in set(known) - seen:
            with con:
                con.execute("delete from chunks where path = ?", (key,))
                con.execute("delete from files where path = ?", (key,))
            removed += 1
        total = con.execute("select count(*), sum(status = 'ok') from files").fetchone()
        con.close()
        res = {"files": total[0], "readable": total[1] or 0, "updated": added, "removed": removed,
               "failed": failed, "no_text": no_text, "seconds": round(time.time() - t0, 1),
               "at": datetime.now().strftime("%Y-%m-%d %H:%M")}
        _index_state["last"] = res
        logger.warning("Notes index: %s", res)
        return res
    finally:
        _index_state["running"] = False
        _index_lock.release()


_STOP = set("a an and are as at be by can do does for from how i in is it me my of on or the this to was "
            "what when where which who why will with about tell explain give show find notes note file".split())


def search(query: str, n: int = 6) -> list[dict]:
    words = [w for w in re.findall(r"[\w']+", query.lower()) if len(w) > 1 and w not in _STOP][:12]
    if not words or not INDEX.exists():
        return []
    con = _db()
    try:
        q = " OR ".join(f'"{w}"*' for w in words)
        rows = con.execute("select path, part, snippet(chunks, 2, '', '', ' … ', 60), bm25(chunks) "
                           "from chunks where chunks match ? order by bm25(chunks) limit ?", (q, n * 3)).fetchall()
    except sqlite3.OperationalError:
        rows = []
    finally:
        con.close()
    out, per_file = [], {}
    for path, part, snip, score in rows:
        if per_file.get(path, 0) >= 2:
            continue
        per_file[path] = per_file.get(path, 0) + 1
        out.append({"file": Path(path).name, "folder": str(Path(path).parent), "path": path, "where": part,
                    "text": re.sub(r"\s+", " ", snip).strip()})
        if len(out) >= n:
            break
    return out


@ToolRegistry.register("search_notes")
class SearchNotesTool(BaseTool):
    tool_id = "search_notes"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="search_notes",
            description=(
                "Search INSIDE the user's own notes and documents (college NOTES, SYLLABUS, assignments, "
                "certificates, PDFs, Word and PowerPoint files on D:, in Documents, Downloads and on the Desktop) "
                "and get the matching passages with file name and page. Use it whenever the user asks about "
                "something that may be in their notes ('what's in unit 3', 'explain X from my notes', 'which file "
                "has Y', 'what's on my syllabus'). Answer from the passages and say which file and page; to read a "
                "whole file use pdf_extract or read_document on its path. action 'status' shows what is indexed; "
                "'reindex' rereads changed files now."),
            parameters={"type": "object", "properties": {
                "query": {"type": "string", "description": "Key words to look for, e.g. 'thermodynamics second law'."},
                "action": {"type": "string", "enum": ["search", "status", "reindex"]}}, "required": []},
            category="study",
        )

    def execute(self, **params: Any) -> ToolResult:
        action = str(params.get("action") or "search").lower()
        if action == "reindex":
            res = build_index()
            if res.get("busy"):
                return _ok("search_notes", "The notes are being indexed right now; try again in a minute.")
            return _ok("search_notes", f"Notes re-indexed: {res['readable']} readable files ({res['updated']} new or "
                       f"changed, {res['no_text']} scanned files without text) in {res['seconds']} s.")
        if action == "status" or not str(params.get("query") or "").strip():
            if not INDEX.exists():
                return _ok("search_notes", "The notes haven't been indexed yet; it starts a few minutes after "
                           "Jarvis starts. Use action 'reindex' to do it now.")
            con = _db()
            total, ok = con.execute("select count(*), sum(status = 'ok') from files").fetchone()
            scanned = con.execute("select count(*) from files where status like 'no text%'").fetchone()[0]
            con.close()
            busy = " (indexing right now)" if _index_state["running"] else ""
            return _ok("search_notes", f"{ok or 0} of {total} note files are searchable{busy}; {scanned} are scanned "
                       f"images without text. Folders: " + ", ".join(str(r) for r in note_roots()))
        hits = search(str(params["query"]))
        if not hits:
            msg = "Nothing in the user's notes matches that."
            if _index_state["running"]:
                msg += " (The notes are still being indexed - try again in a minute.)"
            return _ok("search_notes", msg + " Try other key words, or say it isn't in their notes.")
        lines = [f"{i + 1}. {h['file']}{' (' + h['where'] + ')' if h['where'] else ''} - {h['folder']}\n   "
                 f"\"{h['text'][:700]}\"" for i, h in enumerate(hits)]
        return _ok("search_notes", "From the user's own notes (best matches first):\n" + "\n".join(lines)
                   + "\nAnswer from these passages, naming the file (and page). If they don't answer it, say so.")


# ================================================================== 2. make_study_plan
REMINDERS = DATA / "reminders.json"
PLANS = DATA / "study-plans.json"


def _parse_day(s: str, today: date) -> date | None:
    s = (s or "").strip().lower()
    if not s:
        return None
    if s == "today":
        return today
    if s == "tomorrow":
        return today + timedelta(days=1)
    m = re.match(r"in (\d+) days?", s)
    if m:
        return today + timedelta(days=int(m.group(1)))
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d %B %Y", "%d %b %Y", "%B %d %Y", "%b %d %Y", "%d %B", "%d %b"):
        try:
            d = datetime.strptime(s.replace(",", ""), fmt).date()
            if "%Y" not in fmt:
                d = d.replace(year=today.year)
                if d < today:
                    d = d.replace(year=today.year + 1)
            return d
        except ValueError:
            continue
    return None


def _add_reminders(items: list[tuple[float, str]], tag: str) -> list[int]:
    rems = _jload(REMINDERS, [])
    ids = []
    nxt = max([r.get("id", 0) for r in rems] + [0]) + 1
    for due, text in items:
        rems.append({"id": nxt, "text": text, "due": due, "repeat": "none", "created": time.time(), "plan": tag})
        ids.append(nxt)
        nxt += 1
    _jsave(REMINDERS, rems)
    return ids


_PLAN_PAGE = """<!doctype html><html><head><meta charset="utf-8"><title>{title}</title>
<style>body{{font:16px/1.5 'Segoe UI',system-ui,sans-serif;background:#05080d;color:#e6f1ff;max-width:760px;margin:30px auto;padding:0 18px}}
h1{{color:#4cc3ff;font-weight:600;margin-bottom:4px}}.sub{{color:#8aa4c0;margin-bottom:22px}}
.day{{display:flex;gap:14px;align-items:flex-start;padding:12px 14px;margin:8px 0;border:1px solid #1d3a5c;border-radius:12px;background:#0b1220}}
.day.done{{opacity:.45}}.day.rev{{border-color:#b98a2e}}.date{{min-width:120px;color:#8aa4c0}}input{{width:20px;height:20px;margin-top:3px}}
.today{{outline:2px solid #4cc3ff}}</style></head><body>
<h1>{title}</h1><div class="sub">Exam on {exam} · about {hours} h a day · tick each day off as you go (saved in this browser)</div>
{rows}
<script>const k='plan-{pid}';const s=JSON.parse(localStorage.getItem(k)||'{{}}');
document.querySelectorAll('.day').forEach(d=>{{const c=d.querySelector('input');c.checked=!!s[d.dataset.d];d.classList.toggle('done',c.checked);
c.onchange=()=>{{s[d.dataset.d]=c.checked;localStorage.setItem(k,JSON.stringify(s));d.classList.toggle('done',c.checked)}}}});
const t=new Date().toISOString().slice(0,10);const td=document.querySelector('[data-d="'+t+'"]');if(td){{td.classList.add('today');td.scrollIntoView({{block:'center'}})}}</script>
</body></html>"""


@ToolRegistry.register("make_study_plan")
class MakeStudyPlanTool(BaseTool):
    tool_id = "make_study_plan"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="make_study_plan",
            description=(
                "Make a day-by-day study timetable for an exam: spreads the topics over the days before the exam "
                "(keeping the last day(s) for revision), saves a tick-off checklist page in JARVIS\\Study and opens "
                "it, and sets a reminder for each study day saying what to study. FIRST get the real topics: from "
                "the user's syllabus with search_notes (e.g. query 'syllabus <subject> unit') or pdf_extract on the "
                "syllabus file; ask for the exam date if not given. action 'list' shows plans, 'cancel' removes a "
                "plan's reminders. Offer flashcards/quizzes per topic afterwards (make_flashcards, make_quiz)."),
            parameters={"type": "object", "properties": {
                "action": {"type": "string", "enum": ["make", "list", "cancel"]},
                "subject": {"type": "string"},
                "exam_date": {"type": "string", "description": "e.g. 2026-12-20, '20 Dec' or 'in 10 days'"},
                "topics": {"type": "array", "items": {"type": "string"},
                           "description": "Topics/units in study order, from the syllabus."},
                "hours_per_day": {"type": "number", "description": "Default 2."},
                "start": {"type": "string", "description": "First study day: 'today' or 'tomorrow' (default) or a date."},
                "remind_at": {"type": "string", "description": "Daily reminder time HH:MM, 24-hour (default 18:00)."},
                "revision_days": {"type": "integer", "description": "Days before the exam kept for revision (default 1)."}},
                "required": []},
            category="study",
        )

    def execute(self, **params: Any) -> ToolResult:
        action = str(params.get("action") or "make").lower()
        plans = _jload(PLANS, [])
        if action == "list":
            if not plans:
                return _ok("make_study_plan", "No study plans yet.")
            return _ok("make_study_plan", "Study plans: " + "; ".join(
                f"{p['subject']} (exam {p['exam']}, {len(p['days'])} days, page {p['page']})" for p in plans))
        if action == "cancel":
            subj = str(params.get("subject") or "").lower()
            hit = [p for p in plans if subj and subj in p["subject"].lower()] or plans[-1:]
            if not hit:
                return _ok("make_study_plan", "There's no study plan to cancel.")
            p = hit[-1]
            rems = [r for r in _jload(REMINDERS, []) if r.get("plan") != p["id"]]
            _jsave(REMINDERS, rems)
            _jsave(PLANS, [x for x in plans if x["id"] != p["id"]])
            return _ok("make_study_plan", f"Cancelled the {p['subject']} plan's reminders (the page stays on the Desktop).")
        subject = re.sub(r"[<>:\"/\\|?*]+", " ", str(params.get("subject") or "")).strip()[:60]
        topics = [str(t).strip() for t in (params.get("topics") or []) if str(t).strip()][:80]
        today = date.today()
        exam = _parse_day(str(params.get("exam_date") or ""), today)
        if not subject or not topics:
            return _ok("make_study_plan", "I need the subject and its topics (get them from the syllabus with "
                       "search_notes or pdf_extract first).", False)
        if not exam:
            return _ok("make_study_plan", "When is the exam? (Ask the user for the date.)", False)
        start = _parse_day(str(params.get("start") or "tomorrow"), today) or today + timedelta(days=1)
        rev = max(0, min(5, int(params.get("revision_days") or 1)))
        days_total = (exam - start).days
        if days_total < 1:
            return _ok("make_study_plan", f"The exam ({exam:%d %b}) is too close to plan days for it; suggest a "
                       "quick revision of the most important topics instead.", False)
        rev = min(rev, max(0, days_total - 1))
        study_days = days_total - rev
        hours = float(params.get("hours_per_day") or 2)
        m = re.fullmatch(r"(\d{1,2})[:.](\d{2})", str(params.get("remind_at") or "18:00").strip())
        hh, mm = (int(m.group(1)), int(m.group(2))) if m else (18, 0)
        # topics spread evenly over the study days, in order
        per = [[] for _ in range(study_days)]
        for i, t in enumerate(topics):
            per[min(study_days - 1, i * study_days // len(topics))].append(t)
        days = []
        for i in range(days_total):
            d = start + timedelta(days=i)
            if i < study_days:
                todo = per[i] or ["Catch up / practice questions on: " + ", ".join(per[i - 1] if i else topics[:1])]
                days.append({"date": d.isoformat(), "topics": todo, "revision": False})
            else:
                days.append({"date": d.isoformat(), "topics": ["Revision: all topics, past papers, weak spots"],
                             "revision": True})
        pid = uuid.uuid4().hex[:8]
        study = _desktop() / "JARVIS" / "Study"
        study.mkdir(parents=True, exist_ok=True)
        page = study / f"{subject} - study plan.html"
        rows = "\n".join(
            f'<div class="day{" rev" if d["revision"] else ""}" data-d="{d["date"]}"><input type="checkbox">'
            f'<div class="date">{datetime.fromisoformat(d["date"]):%a %d %b}</div><div>'
            + "<br>".join(html.escape(t) for t in d["topics"]) + "</div></div>" for d in days)
        page.write_text(_PLAN_PAGE.format(title=html.escape(f"{subject} - study plan"), exam=f"{exam:%A %d %B}",
                                          hours=f"{hours:g}", rows=rows, pid=pid), encoding="utf-8")
        rem_items = []
        for d in days:
            due = datetime.fromisoformat(d["date"]).replace(hour=hh, minute=mm).timestamp()
            if due > time.time() + 60:
                rem_items.append((due, f"Study time, sir - {subject}: " + "; ".join(d["topics"])[:200]))
        rem_items.append((datetime.combine(exam - timedelta(days=1), datetime.min.time()).replace(hour=20).timestamp(),
                          f"Your {subject} exam is tomorrow, sir. Early night - you've got this."))
        rem_items = [x for x in rem_items if x[0] > time.time() + 60]
        _add_reminders(rem_items, pid)
        plans.append({"id": pid, "subject": subject, "exam": exam.isoformat(), "page": str(page), "days": days,
                      "made": datetime.now().isoformat(timespec="minutes")})
        _jsave(PLANS, plans[-20:])
        try:
            os.startfile(str(page))  # noqa: S606 - our own page
        except OSError:
            pass
        first = days[0]
        return _ok("make_study_plan", (
            f"Study plan made and opened: {study_days} study days + {rev} revision day(s) before the exam on "
            f"{exam:%a %d %b}, {len(topics)} topics, page {page}. {len(rem_items)} reminders set at {hh:02d}:{mm:02d}. "
            f"First day ({datetime.fromisoformat(first['date']):%a %d %b}): {'; '.join(first['topics'])}. "
            "Tell the user briefly and offer flashcards or a quiz for the first topic."))


# ================================================================== 3. tidy_files
TIDY_PLAN = DATA / "tidy-plan.json"
TIDY_LOG = DATA / "tidy-log.json"
KINDS = {
    "Pictures": {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".heic", ".svg", ".tif", ".tiff"},
    "Documents": {".pdf", ".doc", ".docx", ".ppt", ".pptx", ".xls", ".xlsx", ".csv", ".txt", ".md", ".odt", ".rtf"},
    "Videos": {".mp4", ".mkv", ".mov", ".avi", ".webm", ".m4v", ".3gp"},
    "Music": {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".opus"},
    "Archives": {".zip", ".rar", ".7z", ".tar", ".gz"},
    "Installers": {".exe", ".msi", ".msix", ".appx", ".apk"},
}
BUSY_EXTS = {".crdownload", ".part", ".tmp", ".download", ".partial"}


def _unique(dst: Path) -> Path:
    if not dst.exists():
        return dst
    for i in range(2, 1000):
        c = dst.with_name(f"{dst.stem} ({i}){dst.suffix}")
        if not c.exists():
            return c
    return dst.with_name(f"{dst.stem} {uuid.uuid4().hex[:6]}{dst.suffix}")


def _folder_arg(s: str) -> Path | None:
    s = (s or "").strip().strip('"')
    named = {"downloads": USER / "Downloads", "desktop": _desktop(), "documents": USER / "Documents",
             "d": Path("D:/"), "d:": Path("D:/"), "d drive": Path("D:/")}
    p = named.get(s.lower()) or (Path(s) if s else USER / "Downloads")
    return p if p.exists() and p.is_dir() and _allowed(p) else None


def _hash(p: Path, full: bool) -> str:
    h = hashlib.sha1()
    with p.open("rb") as f:
        if full:
            for b in iter(lambda: f.read(1 << 20), b""):
                h.update(b)
        else:
            h.update(f.read(65536))
    return h.hexdigest()


def plan_sort(folder: Path, recycle_old_installers: bool) -> list[dict]:
    ops, cut = [], time.time() - 3600
    for p in sorted(folder.iterdir()):
        if not p.is_file() or p.name.lower() in ("desktop.ini", "thumbs.db") or p.suffix.lower() in BUSY_EXTS:
            continue
        try:
            st = p.stat()
        except OSError:
            continue
        if st.st_mtime > cut:                                    # still being downloaded/used
            continue
        kind = next((k for k, exts in KINDS.items() if p.suffix.lower() in exts), None)
        if kind == "Installers" and recycle_old_installers and st.st_mtime < time.time() - 60 * 86400:
            ops.append({"op": "recycle", "src": str(p), "why": "installer older than 2 months"})
        elif kind:
            ops.append({"op": "move", "src": str(p), "dst": str(folder / kind / p.name)})
    return ops


def plan_duplicates(folder: Path) -> list[dict]:
    by_size: dict[int, list[Path]] = {}
    n = 0
    for dirpath, dirnames, filenames in os.walk(folder):
        dirnames[:] = [d for d in dirnames if d.lower() not in SKIP_DIRS and not d.startswith(".")]
        for fn in filenames:
            p = Path(dirpath) / fn
            try:
                size = p.stat().st_size
            except OSError:
                continue
            if size >= 4096:
                by_size.setdefault(size, []).append(p)
            n += 1
            if n > 40000:
                break
    ops = []
    for size, group in by_size.items():
        if len(group) < 2:
            continue
        quick: dict[str, list[Path]] = {}
        for p in group:
            try:
                quick.setdefault(_hash(p, False), []).append(p)
            except OSError:
                pass
        for same in quick.values():
            if len(same) < 2:
                continue
            full: dict[str, list[Path]] = {}
            for p in same:
                try:
                    full.setdefault(_hash(p, True) if size > 65536 else "x", []).append(p)
                except OSError:
                    pass
            for copies in full.values():
                if len(copies) < 2:
                    continue
                # keep the copy outside Downloads with the shortest name, i.e. the "original"
                copies.sort(key=lambda q: ("downloads" in str(q).lower(), bool(re.search(r"\(\d+\)|copy", q.name, re.I)),
                                           len(str(q))))
                keep = copies[0]
                for extra in copies[1:]:
                    ops.append({"op": "recycle", "src": str(extra), "why": f"same as {keep}"})
    return ops


def _launch_confirm(plan_file: Path) -> None:
    exe = PC_PYTHONW if PC_PYTHONW.exists() else Path(str(PC_PYTHONW).replace("pythonw", "python"))
    subprocess.Popen([str(exe), "-I", str(ROOT / "pc-tools" / "plan_confirm.py"), str(plan_file)],
                     close_fds=True, creationflags=0x08000000)


@ToolRegistry.register("tidy_files")
class TidyFilesTool(BaseTool):
    tool_id = "tidy_files"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="tidy_files",
            description=(
                "Tidy the user's files. mode 'sort' (e.g. 'clean my Downloads'): files in a folder go into "
                "Pictures, Documents, Videos, Music, Archives and Installers sub-folders (optionally old installers "
                "to the Recycle Bin). mode 'duplicates' ('find duplicate files on D:'): exact copies go to the "
                "Recycle Bin, keeping one. action 'scan' makes a plan and reports it - then call action 'apply', "
                "which shows the user a window listing every change; NOTHING happens unless they click Apply. "
                "action 'undo' moves the last sorted files back. Folder: 'downloads' (default), 'desktop', "
                "'documents', 'd' or a full path in the user's own folders."),
            parameters={"type": "object", "properties": {
                "action": {"type": "string", "enum": ["scan", "apply", "undo"]},
                "mode": {"type": "string", "enum": ["sort", "duplicates"]},
                "folder": {"type": "string"},
                "recycle_old_installers": {"type": "boolean", "description": "sort: also bin installers over 2 months old."}},
                "required": ["action"]},
            category="files",
        )

    def execute(self, **params: Any) -> ToolResult:
        action = str(params.get("action") or "scan").lower()
        if action == "undo":
            log = _jload(TIDY_LOG, [])
            last = next((e for e in reversed(log) if not e.get("undone") and e.get("moved")), None)
            if not last:
                return _ok("tidy_files", "There's no tidy-up of mine to undo.")
            back = 0
            for m in reversed(last["moved"]):
                src, dst = Path(m["dst"]), Path(m["src"])
                if src.exists() and not dst.exists():
                    shutil.move(str(src), str(dst))
                    back += 1
                    try:
                        src.parent.rmdir()                      # the sort folder, if now empty
                    except OSError:
                        pass
            last["undone"] = True
            _jsave(TIDY_LOG, log)
            binned = len(last.get("recycled", []))
            return _ok("tidy_files", f"Moved {back} files back where they were."
                       + (f" {binned} files that went to the Recycle Bin can be restored from there." if binned else ""))
        mode = str(params.get("mode") or "sort").lower()
        if action == "apply":
            plan = _jload(TIDY_PLAN, None)
            if not plan or not plan.get("ops"):
                return _ok("tidy_files", "There's no plan yet: scan first.", False)
            if time.time() - plan.get("at", 0) > 3600:
                return _ok("tidy_files", "That plan is over an hour old; scan again first.", False)
            _launch_confirm(TIDY_PLAN)
            return _ok("tidy_files", "NOT DONE YET. A window on the user's screen lists every change with Apply and "
                       "Cancel; nothing moves unless they click Apply. Tell them briefly.")
        folder = _folder_arg(str(params.get("folder") or "downloads"))
        if not folder:
            return _ok("tidy_files", "That folder isn't one of the user's own folders (or doesn't exist).", False)
        ops = plan_duplicates(folder) if mode == "duplicates" else plan_sort(folder, bool(params.get("recycle_old_installers")))
        ops = [o for o in ops if _allowed(Path(o["src"]))][:3000]
        if not ops:
            return _ok("tidy_files", f"{folder} is already tidy - nothing to {'remove' if mode == 'duplicates' else 'sort'}.")
        moves = [o for o in ops if o["op"] == "move"]
        bins = [o for o in ops if o["op"] == "recycle"]
        size = sum(Path(o["src"]).stat().st_size for o in bins if Path(o["src"]).exists())
        title = (f"Tidy {folder.name or folder}: sort {len(moves)} files" if mode == "sort"
                 else f"Remove {len(bins)} duplicate files in {folder.name or folder}")
        _jsave(TIDY_PLAN, {"id": uuid.uuid4().hex[:8], "at": time.time(), "mode": mode, "folder": str(folder),
                           "title": title, "ops": ops})
        by_kind: dict[str, int] = {}
        for o in moves:
            k = Path(o["dst"]).parent.name
            by_kind[k] = by_kind.get(k, 0) + 1
        summary = ", ".join(f"{n} to {k}" for k, n in sorted(by_kind.items(), key=lambda x: -x[1]))
        ex = "; ".join(Path(o["src"]).name for o in (bins or moves)[:6])
        return _ok("tidy_files", (
            f"PLAN (nothing changed yet): {title}. "
            + (f"Moves: {summary}. " if moves else "")
            + (f"To the Recycle Bin: {len(bins)} files, {size / 2**20:.1f} MB (restorable). " if bins else "")
            + f"Examples: {ex}. Tell the user the plan in a sentence or two and ask if you should go ahead; if yes, "
            "call tidy_files with action 'apply' (the user then confirms in a window)."))


# ================================================================== 4. backup
BACKUP_SKIP_DEFAULT = "YOUTUBE;Youtube Automation"


def backup_sources() -> list[Path]:
    raw = _setting("BACKUP_FOLDERS", "D:\\")
    return [Path(p.strip()) for p in raw.split(";") if p.strip() and Path(p.strip()).exists() and _allowed(Path(p.strip()))]


def backup_dest() -> Path:
    return USER / "OneDrive" / "Jarvis Backup"


def run_backup() -> dict:
    """Copy new and changed files (never deletes anything in the backup). Returns counts."""
    skip = {s.strip().lower() for s in _setting("BACKUP_SKIP", BACKUP_SKIP_DEFAULT).split(";") if s.strip()}
    skip |= {"$recycle.bin", "system volume information"}
    dest_root = backup_dest()
    copied = same = failed = 0
    size = 0
    t0 = time.time()
    for src in backup_sources():
        name = f"{src.drive[0]} drive" if src == Path(src.anchor) else src.name
        for dirpath, dirnames, filenames in os.walk(src):
            dirnames[:] = [d for d in dirnames if d.lower() not in skip and not d.startswith(".")]
            rel = Path(dirpath).relative_to(src)
            for fn in filenames:
                s = Path(dirpath) / fn
                d = dest_root / name / rel / fn
                try:
                    st = s.stat()
                    if d.exists():
                        dt = d.stat()
                        if dt.st_size == st.st_size and abs(dt.st_mtime - st.st_mtime) < 2:
                            same += 1
                            continue
                    d.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(s, d)
                    if d.stat().st_size != st.st_size:
                        raise OSError("size differs after copy")
                    copied += 1
                    size += st.st_size
                except OSError:
                    failed += 1
    res = {"at": datetime.now().strftime("%Y-%m-%d %H:%M"), "copied": copied, "unchanged": same, "failed": failed,
           "mb": round(size / 2**20, 1), "seconds": round(time.time() - t0, 1), "to": str(dest_root),
           "from": [str(s) for s in backup_sources()]}
    _jsave(DATA / "backup-status.json", res)
    return res


@ToolRegistry.register("backup_files")
class BackupFilesTool(BaseTool):
    tool_id = "backup_files"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="backup_files",
            description=(
                "The weekly safety backup of the user's important files (their D: drive documents: notes, "
                "certificates, forms, resume... - not the big YouTube video folders) to OneDrive\\Jarvis Backup, "
                "which OneDrive keeps in the cloud. action 'status' (default) says when it last ran and what it "
                "copied; 'now' runs it straight away. It only adds and updates copies; it never deletes."),
            parameters={"type": "object", "properties": {"action": {"type": "string", "enum": ["status", "now"]}},
                        "required": []},
            category="files",
        )

    def execute(self, **params: Any) -> ToolResult:
        if str(params.get("action") or "status").lower() == "now":
            r = run_backup()
            return _ok("backup_files", f"Backup done: {r['copied']} files copied ({r['mb']} MB), {r['unchanged']} already "
                       f"up to date, {r['failed']} failed, in {r['seconds']} s -> {r['to']}.")
        r = _jload(DATA / "backup-status.json", None)
        if not r:
            return _ok("backup_files", "No backup has run yet; it runs by itself once a week (the first soon after "
                       "Jarvis starts). Use action 'now' to run it now.")
        return _ok("backup_files", f"Last backup {r['at']}: {r['copied']} files copied ({r['mb']} MB), {r['unchanged']} "
                   f"unchanged, {r['failed']} failed. From {', '.join(r['from'])} to {r['to']}. Next one about a week "
                   "after that.")


# ================================================================== 5. deadlines
DEADLINES = DATA / "deadlines.json"


def load_deadlines() -> list[dict]:
    return _jload(DEADLINES, [])


def merge_deadlines(found: list[dict], source: str) -> int:
    items = load_deadlines()
    keys = {(d["title"].lower()[:60], d["due"]) for d in items}
    new = 0
    for f in found:
        title = re.sub(r"\s+", " ", str(f.get("title") or "")).strip()[:120]
        due = str(f.get("due") or "")[:10]
        if not title or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", due):
            continue
        if (title.lower()[:60], due) in keys:
            continue
        items.append({"id": uuid.uuid4().hex[:6], "title": title, "due": due, "time": str(f.get("time") or "")[:5],
                      "source": source, "done": False, "added": date.today().isoformat()})
        keys.add((title.lower()[:60], due))
        new += 1
    cutoff = (date.today() - timedelta(days=30)).isoformat()
    _jsave(DEADLINES, [d for d in items if d["due"] >= cutoff])
    return new


def upcoming(days: int = 14) -> list[dict]:
    today, end = date.today().isoformat(), (date.today() + timedelta(days=days)).isoformat()
    return sorted((d for d in load_deadlines() if not d.get("done") and today <= d["due"] <= end),
                  key=lambda d: (d["due"], d.get("time") or ""))


def nice_due(d: dict) -> str:
    day = date.fromisoformat(d["due"])
    left = (day - date.today()).days
    when = "today" if left == 0 else "tomorrow" if left == 1 else f"{day:%a %d %b} ({left} days)"
    return f"{d['title']} - {when}" + (f" at {d['time']}" if d.get("time") else "")


@ToolRegistry.register("deadlines")
class DeadlinesTool(BaseTool):
    tool_id = "deadlines"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="deadlines",
            description=(
                "The user's deadline radar: hackathon, assignment, exam, form and registration deadlines that "
                "Jarvis finds every morning in their Gmail and calendar, plus ones they add. Jarvis warns them on "
                "the PC and phone 3 days ahead. action 'list' (default; upcoming 30 days), 'scan' (check email and "
                "calendar now), 'add' (title + due date), 'done' (title words - stops the warnings)."),
            parameters={"type": "object", "properties": {
                "action": {"type": "string", "enum": ["list", "scan", "add", "done"]},
                "title": {"type": "string"},
                "due": {"type": "string", "description": "for add: e.g. 2026-12-20 or '20 Dec'"}},
                "required": []},
            category="productivity",
        )

    def execute(self, **params: Any) -> ToolResult:
        action = str(params.get("action") or "list").lower()
        if action == "scan":
            try:
                from openjarvis.server import self_care
                r = self_care.scan_deadlines(notify=False)
            except Exception as exc:  # noqa: BLE001
                return _ok("deadlines", f"The scan failed: {exc}", False)
            action = "list"
            prefix = f"Scanned {r.get('emails', 0)} emails and the calendar: {r.get('new', 0)} new deadlines. "
        else:
            prefix = ""
        if action == "add":
            due = _parse_day(str(params.get("due") or ""), date.today())
            title = str(params.get("title") or "").strip()
            if not title or not due:
                return _ok("deadlines", "Give the deadline's title and date.", False)
            merge_deadlines([{"title": title, "due": due.isoformat()}], "added by the user")
            return _ok("deadlines", f"Added: {title} on {due:%a %d %b}. I'll warn the user 3 days before.")
        if action == "done":
            words = str(params.get("title") or "").lower()
            items = load_deadlines()
            hit = [d for d in items if words and words in d["title"].lower() and not d.get("done")]
            if not hit:
                return _ok("deadlines", "No open deadline matches that.")
            for d in hit:
                d["done"] = True
            _jsave(DEADLINES, items)
            return _ok("deadlines", "Marked done: " + "; ".join(d["title"] for d in hit))
        up = upcoming(30)
        if not up:
            return _ok("deadlines", prefix + "No deadlines in the next 30 days that I know of.")
        return _ok("deadlines", prefix + "Upcoming deadlines: " + "; ".join(nice_due(d) for d in up[:15]))
