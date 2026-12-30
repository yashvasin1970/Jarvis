"""Features learned from other AIs (2026-12-14, "learn from other ai models and add those features to jarvis").

deep_research   - like ChatGPT / Gemini Deep Research: plans a few questions, searches the web for each,
                  reads the best pages in full, takes notes and writes a cited report as a Word file
                  (Desktop\\Jarvis documents). Runs in the background; Jarvis says when it is ready.
audio_overview  - like Google NotebookLM: turns a file, a link or a topic into a short two-voice podcast
                  (Alex = bm_george, Emma = bf_emma, Kokoro voices) saved as a .wav and played.
make_app        - like Claude Artifacts / ChatGPT Canvas: builds a small one-file web app (budget tracker,
                  quiz, timer...) in Desktop\\Jarvis apps and opens it. It can also change an app it made.

All three run in a background thread and announce the result through the voice bar's inbox
(voice-popup/inbox/<t>.json {"say": ...}), the same way reminders are spoken. Status: data/create-jobs.json."""

from __future__ import annotations

import io
import json
import logging
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult
from openjarvis.tools._stubs import BaseTool, ToolSpec

log = logging.getLogger(__name__)

ROOT = Path.home() / "OpenJarvis"
INBOX = ROOT / "voice-popup" / "inbox"
JOBS = ROOT / "data" / "create-jobs.json"
QUIET = ROOT / "data" / "create-quiet-test"      # while this file exists: don't open or play results (tests)
_LOCK = threading.Lock()
_RUNNING: dict[str, str] = {}          # kind -> what it is working on


def _ok(name: str, text: str, success: bool = True) -> ToolResult:
    return ToolResult(tool_name=name, content=text, success=success)


def _desktop() -> Path:
    for p in (Path.home() / "OneDrive" / "Desktop", Path.home() / "Desktop"):
        if p.is_dir():
            return p
    return Path.home()


def _say(text: str) -> None:
    if QUIET.exists():
        return
    try:
        INBOX.mkdir(parents=True, exist_ok=True)
        (INBOX / f"{time.time():.3f}.json").write_text(json.dumps({"say": text}), encoding="utf-8")
    except OSError:
        pass
    from openjarvis.tools import jarvis_calls      # nobody at the PC? he phones the user instead (2026-12-23)
    jarvis_calls.update(text)


def _job(kind: str, what: str, status: str, result: str = "") -> None:
    with _LOCK:
        try:
            jobs = json.loads(JOBS.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            jobs = []
        jobs.append({"t": time.strftime("%Y-%m-%d %H:%M"), "kind": kind, "what": what[:120], "status": status,
                     "result": result[:400]})
        JOBS.parent.mkdir(parents=True, exist_ok=True)
        JOBS.write_text(json.dumps(jobs[-40:], indent=1), encoding="utf-8")


def _llm(system: str, user: str, max_tokens: int = 900) -> str:
    from openjarvis.server import command_router as cr

    last = None
    for _ in range(3):                       # the AI service sometimes hiccups: try again
        try:
            # room for the "thinking" that reasoning models (the NVIDIA backups) do before answering
            out = cr._ask_llm(system, user, max_tokens=max(max_tokens, 4000), big=True)   # the big brain
            out = re.sub(r"<think>.*?</think>", "", out or "", flags=re.S).strip()
            if out:
                return out
        except Exception as exc:  # noqa: BLE001
            last = exc
        time.sleep(3)
    raise RuntimeError(f"the AI didn't answer ({last.__class__.__name__ if last else 'empty reply'})")


def _background(kind: str, what: str, fn, *args) -> str | None:
    """Start fn in the background; None if one of this kind is already running."""
    with _LOCK:
        if kind in _RUNNING:
            return _RUNNING[kind]
        _RUNNING[kind] = what

    def run():
        try:
            fn(*args)
        except Exception as exc:  # noqa: BLE001
            log.exception("%s failed", kind)
            _job(kind, what, "failed", str(exc))
            _say(f"Sorry, the {kind.replace('_', ' ')} on {what[:60]} didn't work: {exc}")
        finally:
            with _LOCK:
                _RUNNING.pop(kind, None)

    threading.Thread(target=run, daemon=True, name=f"jarvis-{kind}").start()
    return None


def _source_text(about: str) -> tuple[str, str]:
    """(title, text) from a link or a file name; ("", "") when it is just a topic."""
    from openjarvis.tools import jarvis_extra as jx

    about = about.strip()
    if re.match(r"https?://", about):
        got = jx._fetch_url(about)
        if got.get("error"):
            raise RuntimeError(got["error"])
        return got.get("title") or about, " ".join(t for _, t in got.get("segments") or [])
    if re.search(r"\.\w{2,5}$", about) or re.match(r"^[a-zA-Z]:\\", about):
        try:
            got = jx._fetch_file(about)
            return got["title"], " ".join(t for _, t in got["segments"])
        except Exception:  # noqa: BLE001
            pass
    return "", ""


def _search(query: str, n: int = 5) -> list[tuple[str, str, str]]:
    """[(title, url, snippet)] from Jarvis's normal web search."""
    from openjarvis.tools.web_search import WebSearchTool

    try:
        res = WebSearchTool().execute(query=query, max_results=n)
    except Exception:  # noqa: BLE001
        return []
    out = []
    for block in str(res.content or "").split("\n---\n"):
        t = re.search(r"###\s*(.+)", block)
        u = re.search(r"Source:\s*(\S+)", block)
        s = re.search(r"Summary:\s*(.+)", block, re.S)
        if u and u.group(1).startswith("http"):
            out.append(((t.group(1) if t else u.group(1)).strip(), u.group(1).strip(),
                        (s.group(1) if s else "").strip()[:400]))
    return out


def _slug(text: str, n: int = 50) -> str:
    return re.sub(r"[^A-Za-z0-9 ,.'()-]+", "", text).strip()[:n].strip() or "Untitled"


# ======================================================================== deep_research
PLAN_PROMPT = ("You plan web research. Reply in plain text, nothing else:\n"
               "TITLE: <report title, 3-8 words>\n"
               "Q: <web-search query>\n"
               "with exactly {n} Q: lines: short, different queries that together cover the topic well (basics, "
               "latest facts and numbers, pros/cons or different views, practical advice). Today is {today}.")
NOTES_PROMPT = ("You take research notes. From the page below, write 3-8 short bullet points of facts that help "
                "answer the research topic: keep numbers, dates, names. Only use what the page says. If the page "
                "is useless for the topic, reply exactly NONE.")
REPORT_PROMPT = (
    "You write a clear research report for a non-expert, in simple English, using ONLY the numbered source "
    "notes. Cite sources inline like [1] or [2][4] after the facts they support. Markdown only with these "
    "parts:\n## Key findings\n4-7 bullets, the most important answers first.\n## then 3-5 sections with "
    "their own ## headings covering the topic, short paragraphs and bullets.\n## Where sources disagree or "
    "are unsure\n(skip this section if nothing)\n## Bottom line\n2-3 sentences.\nDon't write a title or a "
    "source list (they are added for you). Don't invent facts or sources.")


def _deep_research(topic: str, depth: str) -> None:
    n_q, n_src = (3, 6) if depth == "quick" else (5, 12)
    plan = _llm(PLAN_PROMPT.replace("{n}", str(n_q)).replace("{today}", time.strftime("%d %B %Y")),
                f"Research topic: {topic}", 500)
    t = re.search(r"TITLE:\s*(.+)", plan)
    title = (t.group(1).strip().strip('"*') if t else topic)[:80]
    questions = [q.strip().strip('"*') for q in re.findall(r"^\s*\W*Q\d*\W*:\s*(.+)$", plan, re.M)]
    questions = [q for q in questions if len(q) > 3][:n_q] or [topic]
    log.info("deep_research '%s': %d searches", topic, len(questions))

    seen, picks = set(), []
    with ThreadPoolExecutor(2) as pool:                  # gently: search sites block bursts
        results = list(pool.map(lambda q: _search(q, 6), questions))
    for rank in range(6):                                 # take the best result of each question in turn
        for res in results:
            if rank < len(res):
                t, u, s = res[rank]
                key = re.sub(r"^https?://(www\.)?", "", u).split("#")[0].rstrip("/")
                if key in seen or re.search(r"youtube\.com|youtu\.be|\.pdf$", u, re.I):
                    continue
                seen.add(key)
                picks.append((t, u, s))
    picks = picks[:n_src + 4]                             # a few spare in case pages fail to load
    if not picks:
        raise RuntimeError("the web search found nothing")

    def read(p):
        from openjarvis.tools import jarvis_extra as jx

        t, u, s = p
        try:
            got = jx._fetch_url(u)
            text = " ".join(x for _, x in got.get("segments") or []) if not got.get("error") else ""
        except Exception:  # noqa: BLE001
            text = ""
        text = re.sub(r"\s+", " ", text)
        if len(text) < 400:
            text = s                                       # page wouldn't load: use the search snippet
        if not text:
            return None
        try:
            notes = _llm(NOTES_PROMPT, f"Research topic: {topic}\n\nPAGE: {t}\n{text[:9000]}", 600)
        except Exception:  # noqa: BLE001
            return None
        if notes.strip().upper().startswith("NONE") or len(notes) < 30:
            return None
        return (t, u, notes)

    with ThreadPoolExecutor(3) as pool:
        notes = [x for x in pool.map(read, picks) if x][:n_src]
    if not notes:
        raise RuntimeError("none of the web pages could be read")

    material = "\n\n".join(f"[{i}] {t} ({u})\n{n}" for i, (t, u, n) in enumerate(notes, 1))
    body = _llm(REPORT_PROMPT, f"Research topic: {topic}\n\nSOURCE NOTES\n{material}", 3500)
    sources = "\n".join(f"{i}. {t} - {u}" for i, (t, u, _) in enumerate(notes, 1))
    content = (f"Researched by Jarvis on {time.strftime('%d %B %Y')} from {len(notes)} web pages "
               f"({len(questions)} searches).\n\n{body}\n\n## Sources\n{sources}")

    from openjarvis.tools import jarvis_extra as jx
    import subprocess

    r = subprocess.run([str(jx.FETCH_PY), "-I", str(jx.FETCHER), "save"], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=90, creationflags=0x08000000,
                       input=json.dumps({"title": f"Research - {_slug(title, 70)}", "content": content,
                                         "open": not QUIET.exists()}))
    saved = (r.stdout or "").strip()
    keys = re.search(r"## Key findings\s*(.+?)(\n## |\Z)", body, re.S)
    first = ""
    if keys:
        bullets = [re.sub(r"\[\d+\]", "", b).strip(" -*•") for b in keys.group(1).strip().split("\n") if b.strip()]
        first = " ".join(bullets[:2])
    _job("deep_research", topic, "done", saved)
    _say(f"Your research report on {title} is ready, from {len(notes)} websites. I've opened it in Word. "
         + (f"The main points: {first}" if first else ""))


@ToolRegistry.register("deep_research")
class DeepResearchTool(BaseTool):
    tool_id = "deep_research"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="deep_research",
            description=(
                "DEEP RESEARCH, like ChatGPT/Gemini Deep Research: Jarvis searches the web several times, reads "
                "the best pages in full and writes a report with numbered sources, saved as a Word file that "
                "opens by itself. Takes 2-5 minutes in the background; Jarvis says out loud when it is ready. "
                "Use it when the user says 'research ...', 'deep research ...', 'do a report on ...', 'find out "
                "everything about ...', or wants a thorough comparison (e.g. 'which laptop should I buy under "
                "60k'). For a quick fact, use web_search instead. After it returns, tell the user in one short "
                "sentence that you've started and will tell them when it's ready."),
            parameters={"type": "object", "properties": {
                "topic": {"type": "string", "description": "What to research, in the user's words."},
                "depth": {"type": "string", "enum": ["quick", "thorough"],
                          "description": "'quick' = 3 searches, ~6 pages (about 2 min); 'thorough' (default) = "
                                         "5 searches, ~12 pages."}},
                "required": ["topic"]},
            category="system",
        )

    def execute(self, **params: Any) -> ToolResult:
        topic = str(params.get("topic") or "").strip()
        if not topic:
            return _ok("deep_research", "Tell me what to research.", False)
        depth = "quick" if str(params.get("depth") or "").lower() == "quick" else "thorough"
        busy = _background("deep_research", topic, _deep_research, topic, depth)
        if busy:
            return _ok("deep_research", f"I'm still researching '{busy}'. I'll start the next one after it.",
                       False)
        _job("deep_research", topic, "started")
        return _ok("deep_research", f"Started {depth} research on '{topic}' in the background (about "
                   f"{'2' if depth == 'quick' else '3-5'} minutes). The report will open in Word and I'll say "
                   "when it's ready. Tell the user that in one short sentence.")


# ======================================================================== audio_overview
HOSTS = {"ALEX": "bm_george", "EMMA": "bf_emma"}
SCRIPT_PROMPT = (
    "You write the script of a lively, friendly two-person podcast episode that explains the material to a "
    "student, like NotebookLM's Audio Overview. Hosts: ALEX (curious, asks good questions, sums up) and EMMA "
    "(the explainer, uses simple examples and analogies). About {words} words in total. Start with a hook, "
    "cover the most important ideas in a sensible order, include one memorable example, and end with a "
    "3-point recap and a short goodbye. Natural spoken English: short sentences, small reactions ('Right.', "
    "'Oh, interesting.'), no stage directions, no sound effects, no markdown, no names other than Alex and "
    "Emma. Only use facts from the material (or well-known basics for a topic). Every line must start with "
    "ALEX: or EMMA: . First line: TITLE: <episode title, 3-7 words>.")


def _speak_wav(text: str, voice: str) -> bytes:
    """WAV bytes from Jarvis's own speech endpoint (the same one the voice bar uses). Calling the Kokoro
    backend directly from this thread failed ("module functions cannot set METH_CLASS")."""
    import httpx

    r = httpx.post("http://127.0.0.1:8000/v1/speech/synthesize", json={"text": text, "voice_id": voice},
                   timeout=120)
    r.raise_for_status()
    return r.content


def _audio_overview(about: str, minutes: int) -> None:
    import wave

    title, text = _source_text(about)
    if text:
        material = f"MATERIAL ({title}):\n{re.sub(chr(10) + '+', chr(10), text)[:24000]}"
    else:
        snips = _search(about, 6)
        material = f"TOPIC: {about}\n\nFRESH FACTS FROM THE WEB:\n" + "\n".join(f"- {t}: {s}" for t, _, s in snips)
    words = max(250, min(1500, minutes * 150))
    script = _llm(SCRIPT_PROMPT.replace("{words}", str(words)), material, min(12000, words * 3 + 4000))
    ep = re.search(r"TITLE:\s*(.+)", script)
    ep_title = (ep.group(1).strip().strip('"') if ep else (title or about))[:70]
    lines = [(m.group(1).upper(), m.group(2).strip())
             for m in re.finditer(r"^\s*\**(ALEX|EMMA)\**\s*:\s*(.+)$", script, re.M | re.I) if m.group(2).strip()]
    if len(lines) < 4:
        raise RuntimeError("the podcast script came out empty")

    frames, params = [], None
    for who, line in lines:
        try:
            data = _speak_wav(line, HOSTS[who])
        except Exception:  # noqa: BLE001
            continue                                      # skip one line rather than lose the episode
        with wave.open(io.BytesIO(data)) as w:
            if params is None:
                params = w.getparams()
            elif (w.getnchannels(), w.getsampwidth(), w.getframerate()) != params[:3]:
                continue
            frames.append(w.readframes(w.getnframes()))
        frames.append(b"\x00" * int(params.framerate * 0.35) * params.sampwidth * params.nchannels)  # pause
    if not frames or params is None:
        raise RuntimeError("the voice made no sound")
    folder = _desktop() / "Jarvis documents"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"Audio overview - {_slug(ep_title)}.wav"
    if path.exists():
        path = path.with_name(f"{path.stem} {time.strftime('%H%M')}.wav")
    with wave.open(str(path), "wb") as out:
        out.setparams(params)
        for f in frames:
            out.writeframes(f)
    (path.with_suffix(".txt")).write_text(script, encoding="utf-8")       # the script, to read along
    total = sum(len(f) for f in frames) / (params.sampwidth * params.nchannels)
    mins = total / params.framerate / 60
    _job("audio_overview", about, "done", str(path))
    _say(f"Your audio overview, {ep_title}, is ready. It's about {mins:.0f} minutes long. Playing it now.")
    time.sleep(6)                                         # let Jarvis finish saying that first
    if not QUIET.exists():
        os.startfile(str(path))  # noqa: S606


@ToolRegistry.register("audio_overview")
class AudioOverviewTool(BaseTool):
    tool_id = "audio_overview"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="audio_overview",
            description=(
                "AUDIO OVERVIEW / PODCAST, like Google NotebookLM: turns a document (PDF, Word, notes file), a "
                "web or YouTube link, or just a topic into a short podcast where two hosts, Alex and Emma, "
                "explain it in a friendly conversation. Saved as an audio file in 'Jarvis documents' on the "
                "Desktop (with its script) and played automatically. Takes 1-4 minutes in the background; "
                "Jarvis says when it's ready. Use for 'make a podcast about ...', 'audio overview of ...', "
                "'explain this PDF as a podcast', 'make me something to listen to about ...'. After it returns, "
                "tell the user in one short sentence that you've started."),
            parameters={"type": "object", "properties": {
                "about": {"type": "string", "description": "A file name or full path, a link, or a topic."},
                "minutes": {"type": "integer", "description": "Length, 2-10 minutes (default 5)."}},
                "required": ["about"]},
            category="system",
        )

    def execute(self, **params: Any) -> ToolResult:
        about = str(params.get("about") or "").strip()
        if not about:
            return _ok("audio_overview", "Tell me what the podcast should be about: a file, a link or a topic.",
                       False)
        try:
            minutes = max(2, min(10, int(params.get("minutes") or 5)))
        except (TypeError, ValueError):
            minutes = 5
        busy = _background("audio_overview", about, _audio_overview, about, minutes)
        if busy:
            return _ok("audio_overview", f"I'm still making the podcast about '{busy}'. Try again after it.",
                       False)
        _job("audio_overview", about, "started")
        return _ok("audio_overview", f"Started a {minutes}-minute two-voice podcast about '{about}' in the "
                   "background. It will play by itself when ready (a few minutes). Tell the user that in one "
                   "short sentence.")


# ======================================================================== make_app
APPS = "Jarvis apps"
APP_PROMPT = (
    "You build small, polished single-file web apps. Reply with ONLY one complete HTML document, starting "
    "with <!DOCTYPE html> and ending with </html>, nothing before or after it. Rules: all CSS and JavaScript "
    "inline; NO external files, fonts, CDNs, libraries or network requests (it must work offline); save the "
    "user's data with localStorage so it is still there next time; modern dark look (background #0b1020, "
    "accent #4da3ff, rounded cards, system-ui font), works on a phone and a PC; clear big buttons, friendly "
    "empty states, no lorem ipsum; validate inputs; no alert() for normal use. Keep it under 600 lines and "
    "make sure every button works.")
CHANGE_PROMPT = (
    "You change a single-file web app. Apply the user's change, keep everything else working, and keep the "
    "same rules (inline CSS/JS, no external files or network, localStorage, same look). Reply with ONLY the "
    "full new HTML document, <!DOCTYPE html> to </html>.")


def _html(text: str) -> str:
    text = re.sub(r"^```(?:html)?\s*|```\s*$", "", text.strip(), flags=re.M)
    m = re.search(r"<!DOCTYPE html.*</html>", text, re.S | re.I) or re.search(r"<html.*</html>", text, re.S | re.I)
    if not m:
        (ROOT / "data" / "make-app-last-reply.txt").write_text(text, encoding="utf-8")   # to see what went wrong
        raise RuntimeError("the app code came out incomplete (try a simpler app)")
    return m.group(0)


def _app_dir() -> Path:
    d = _desktop() / APPS
    d.mkdir(parents=True, exist_ok=True)
    return d


def _find_app(name: str) -> Path | None:
    apps = sorted(_app_dir().glob("*.html"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not name:
        return apps[0] if apps else None
    words = [w for w in re.findall(r"[a-z0-9]+", name.lower()) if w not in ("app", "the", "my")]
    best = max(apps, key=lambda p: sum(w in p.stem.lower() for w in words), default=None)
    return best if best and any(w in best.stem.lower() for w in words) else None


def _make_app(what: str, name: str, existing: str) -> None:
    if existing:
        p = Path(existing)
        html = _html(_llm(CHANGE_PROMPT, f"CHANGE: {what}\n\nCURRENT APP:\n{p.read_text(encoding='utf-8')}", 16000))
        p.with_suffix(".html.bak").write_text(p.read_text(encoding="utf-8"), encoding="utf-8")
        p.write_text(html, encoding="utf-8")
        _job("make_app", what, "changed", str(p))
        os.startfile(str(p))  # noqa: S606
        _say(f"Done, I've changed your {p.stem} app and opened it again.")
        return
    html = _html(_llm(APP_PROMPT, f"Build this app: {what}", 16000))
    t = re.search(r"<title>(.*?)</title>", html, re.S | re.I)
    title = _slug(name or (t.group(1) if t else what), 40)
    p = _app_dir() / f"{title}.html"
    if p.exists():
        p = p.with_name(f"{title} {time.strftime('%d %b %H%M')}.html")
    p.write_text(html, encoding="utf-8")
    _job("make_app", what, "done", str(p))
    os.startfile(str(p))  # noqa: S606
    _say(f"Your {title} app is ready and open. It's saved in the Jarvis apps folder on your Desktop, and it "
         "remembers what you type in it.")


@ToolRegistry.register("make_app")
class MakeAppTool(BaseTool):
    tool_id = "make_app"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="make_app",
            description=(
                "BUILD A MINI APP, like Claude Artifacts / ChatGPT Canvas: Jarvis writes a small working app "
                "(budget or expense tracker, habit tracker, to-do list, quiz, flash-card game, timer, "
                "calculator for something specific, simple game...) as one file in the 'Jarvis apps' folder on "
                "the Desktop and opens it in the browser; it saves its data by itself. Also changes an app it "
                "made before ('add a dark mode to my budget app') or lists them. Takes about 1-2 minutes in the "
                "background; Jarvis says when it's ready. Use for 'make me an app ...', 'build a tracker for "
                "...', 'create a small game ...'. Not for a website, web page or landing page (make_website), documents (create_document) or AI helpers "
                "(make_helper). After it returns, tell the user in one short sentence that you're building it."),
            parameters={"type": "object", "properties": {
                "action": {"type": "string", "enum": ["create", "change", "list"],
                           "description": "create (default), change an existing app, or list the apps."},
                "request": {"type": "string", "description": "What the app should do, or the change to make. "
                                                             "Include every detail the user gave."},
                "name": {"type": "string", "description": "Short app name (create), or which app to change."}},
                "required": []},
            category="system",
        )

    def execute(self, **params: Any) -> ToolResult:
        action = str(params.get("action") or "create").lower()
        what = str(params.get("request") or "").strip()
        name = str(params.get("name") or "").strip()
        if action == "list":
            apps = sorted(_app_dir().glob("*.html"), key=lambda p: p.stat().st_mtime, reverse=True)
            return _ok("make_app", "Apps Jarvis made (newest first): " + (", ".join(p.stem for p in apps[:20])
                                                                         or "none yet") + ".")
        if not what:
            return _ok("make_app", "Tell me what the app should do.", False)
        existing = ""
        if action == "change":
            p = _find_app(name or what)
            if not p:
                return _ok("make_app", "I couldn't find that app in the Jarvis apps folder. Say its name, or "
                           "ask me to list the apps.", False)
            existing = str(p)
        busy = _background("make_app", what, _make_app, what, name, existing)
        if busy:
            return _ok("make_app", f"I'm still building '{busy}'. Ask again in a minute.", False)
        _job("make_app", what, "started")
        return _ok("make_app", ("Changing the app " + Path(existing).stem if existing else "Building the app")
                   + " in the background (about 1-2 minutes); it will open by itself and I'll say when it's "
                   "ready. Tell the user that in one short sentence.")
