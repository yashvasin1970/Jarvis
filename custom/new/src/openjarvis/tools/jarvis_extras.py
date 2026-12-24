"""Five more abilities (2026-12-18, the user: "do all").

1. run_c            - runs C programs. This PC's Smart App Control blocks any freshly compiled program (and
                      DLL), and security settings are never changed, so C runs on Compiler Explorer
                      (godbolt.org, gcc). Offline, Microsoft's compiler (Build Tools, already installed) still
                      checks the code for errors. code_until_works uses this for C (language "c").
2. watch_video      - Google Gemini (the user's own key) watches a YouTube video and makes notes / a summary /
                      a quiz; saved on the Desktop in "Jarvis notes".
3. (read_long)      - asks Gemini with the WHOLE document when it fits (jarvis_capable.py uses _gemini here).
4. self_check       - tests his brains and tools for real (chat, Qwen, vision model, tools list, Python and C
                      runners, memory, voice, Gemini) every night at 04:00, tries each failure again, and tells
                      the user through the self-doctor's notifications only if something is still broken.
                      Also on demand ("check all your abilities").
5. weekly_report    - every Sunday at 19:00: what was studied, quiz results, new memories, what Jarvis did,
                      upcoming deadlines and a plan; saved to Desktop "Jarvis reports" and spoken briefly.

Log: logs/extras.log. Schedule state: data/extras-schedule.json.
"""

from __future__ import annotations

import concurrent.futures as cf
import json
import os
import re
import sqlite3
import subprocess
import tempfile
import threading
import time
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from openjarvis.core.registry import ToolRegistry
from openjarvis.tools._stubs import BaseTool, ToolSpec
from openjarvis.tools.jarvis_capable import (QWEN, ROOT, SUPER, _ask, _chat, _desktop, _result, _run_python,
                                             _say)

LOG = ROOT / "logs" / "extras.log"
SCHED = ROOT / "data" / "extras-schedule.json"
GEMINI = "gemini-3.8-flash"
UA = {"User-Agent": "jarvis-c-runner", "Accept": "application/json"}
VCVARS = Path(r"C:\Program Files (x86)\Microsoft Visual Studio\2022\BuildTools\VC\Auxiliary\Build\vcvars64.bat")


def _log(line: str) -> None:
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with LOG.open("a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + line + "\n")
    except OSError:
        pass


# ------------------------------------------------------------------ Gemini (the user's key)
def gemini_ready() -> bool:
    return bool(os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY"))


def _gemini(parts: Any, system: str = "", timeout: int = 300) -> str:
    """One Gemini answer (thinking 'low': ~40 s instead of ~130 s on this key). Raises if it fails."""
    key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    if not key:
        raise RuntimeError("no Gemini key saved in Settings")
    from google import genai
    from google.genai import types

    client = genai.Client(api_key=key, http_options=types.HttpOptions(timeout=timeout * 1000))
    cfg = types.GenerateContentConfig(system_instruction=system or None,
                                      thinking_config=types.ThinkingConfig(thinking_level="low"))
    last: Exception | None = None
    # busy (503) or rate-limited (429): wait a little, then try Gemini's slightly older models
    for i, model in enumerate((GEMINI, GEMINI, "gemini-3.7-flash", "gemini-3.5-flash")):
        if i:
            time.sleep((0, 15, 5, 5)[i])
        try:
            r = client.models.generate_content(model=model, contents=parts, config=cfg)
            text = (r.text or "").strip()
            if text:
                if model != GEMINI:
                    _log(f"Gemini: {GEMINI} busy, {model} answered")
                return text
            last = RuntimeError("Gemini gave an empty answer")
        except Exception as exc:  # noqa: BLE001
            last = exc
            if not any(k in str(exc) for k in ("503", "429", "UNAVAILABLE", "RESOURCE_EXHAUSTED", "500")):
                raise
    raise last or RuntimeError("Gemini didn't answer")


# ------------------------------------------------------------------ 1. C programs
_CC: dict = {}


def _godbolt_compiler() -> str:
    if _CC.get("id") and time.time() - _CC.get("t", 0) < 86400:
        return _CC["id"]
    try:
        req = urllib.request.Request("https://godbolt.org/api/compilers/c?fields=id,name,semver", headers=UA)
        cs = [c for c in json.load(urllib.request.urlopen(req, timeout=20))
              if c["id"].startswith("cg") and "x86-64 gcc" in c["name"].lower()]
        cs.sort(key=lambda c: [int(x) if x.isdigit() else 0 for x in str(c.get("semver", "0")).split(".")])
        _CC.update(id=cs[-1]["id"], t=time.time())
    except Exception:  # noqa: BLE001
        _CC.setdefault("id", "cg162")
    return _CC["id"]


def _local_check(code: str) -> str:
    """Compile-only check with Microsoft's compiler (works offline; the program itself can't run here)."""
    if not VCVARS.exists():
        return ""
    d = Path(tempfile.mkdtemp(prefix="jarvis-c-"))
    (d / "main.c").write_text(code, encoding="utf-8")
    try:
        out = subprocess.run(f'call "{VCVARS}" >nul 2>&1 && cl /nologo /W3 /Zs main.c', shell=True, cwd=d,
                             capture_output=True, text=True, timeout=90,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return (out.stdout + out.stderr).replace("main.c\n", "", 1).strip() or "no errors found"
    except Exception as exc:  # noqa: BLE001
        return f"(local check failed: {exc})"


def run_c(code: str, stdin: str = "", flags: str = "-O1 -Wall -Wextra -std=c17 -lm") -> dict:
    """Compile and run C. Returns the same shape as the Python runner: ok, exit_code, stdout, stderr."""
    body = {"source": code, "options": {"userArguments": flags,
                                        "executeParameters": {"stdin": stdin or ""},
                                        "compilerOptions": {"executorRequest": True},
                                        "filters": {"execute": True}}}
    try:
        req = urllib.request.Request(f"https://godbolt.org/api/compiler/{_godbolt_compiler()}/compile",
                                     data=json.dumps(body).encode(), headers={**UA, "Content-Type": "application/json"})
        r = json.load(urllib.request.urlopen(req, timeout=90))
    except Exception as exc:  # noqa: BLE001
        check = _local_check(code)
        return {"error": f"I couldn't reach the online C runner ({type(exc).__name__}), so the program wasn't "
                         f"run. Compile check on this PC: {check or 'not available'}"}
    build = r.get("buildResult") or {}
    txt = lambda xs: "\n".join(x.get("text", "") for x in xs or [])  # noqa: E731
    if build.get("code", 0) != 0:
        return {"ok": False, "exit_code": build.get("code"), "stdout": "",
                "stderr": "COMPILE ERRORS:\n" + txt(build.get("stderr"))}
    warn = txt(build.get("stderr"))
    timed = bool(r.get("timedOut")) or "timed out" in txt(r.get("stderr")).lower()
    code_ = r.get("code", 0)
    return {"ok": code_ == 0 and not timed, "exit_code": code_, "timed_out": timed,
            "stdout": txt(r.get("stdout")),
            "stderr": ("COMPILER WARNINGS:\n" + warn + "\n" if warn else "") + txt(r.get("stderr"))}


@ToolRegistry.register("run_c")
class RunCTool(BaseTool):
    tool_id = "run_c"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="run_c",
            description=(
                "Compile and run a C program (gcc, C17) and get its output, warnings and errors. Optional stdin "
                "for programs that read input with scanf. Use for the user's C code and C examples. To WRITE "
                "a C program that must work, use code_until_works with language 'c' instead."),
            parameters={"type": "object", "properties": {
                "code": {"type": "string", "description": "the complete C program"},
                "stdin": {"type": "string", "description": "input to type into the program (optional)"}},
                "required": ["code"]},
            category="code", timeout_seconds=150.0,
        )

    def execute(self, **p: Any) -> Any:
        r = run_c(str(p.get("code") or ""), str(p.get("stdin") or ""))
        if "error" in r:
            return _result("run_c", r["error"], False)
        head = ("TIMED OUT" if r.get("timed_out") else "OK" if r["ok"] else f"FAILED (exit code {r['exit_code']})")
        return _result("run_c", f"{head}\nOUTPUT:\n{r['stdout'][-4000:]}\n{r['stderr'][-3000:]}", r["ok"])


# ------------------------------------------------------------------ 2. YouTube videos
YT = re.compile(r"https?://(www\.|m\.)?(youtube\.com/(watch\?v=|shorts/|live/)|youtu\.be/)[\w-]{6,}[^\s]*", re.I)


@ToolRegistry.register("watch_video")
class WatchVideoTool(BaseTool):
    tool_id = "watch_video"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="watch_video",
            description=(
                "Watch a YouTube video (sound and picture, using Google Gemini) and do what the user asks: "
                "study notes, a summary, key points with timestamps, a quiz, the code shown on screen, answer "
                "a question about it. Takes 1-4 minutes. Notes are saved on the Desktop in 'Jarvis notes'. "
                "Use whenever the user gives a YouTube link and wants to know or learn what's in it."),
            parameters={"type": "object", "properties": {
                "url": {"type": "string", "description": "the YouTube link"},
                "request": {"type": "string", "description": "what to make, e.g. 'study notes', 'a 10-question "
                                                             "quiz', 'what does he say about pointers?'"}},
                "required": ["url"]},
            category="media", timeout_seconds=600.0,
        )

    def execute(self, **p: Any) -> Any:
        m = YT.search(str(p.get("url") or ""))
        if not m:
            return _result("watch_video", "That doesn't look like a YouTube link.", False)
        if not gemini_ready():
            return _result("watch_video", "Watching videos needs a Google Gemini key: paste it in Settings -> "
                                          "API Keys -> Google, then restart me.", False)
        url = m.group(0)
        want = str(p.get("request") or "").strip() or "detailed study notes"
        from google.genai import types

        prompt = (f"The user asks: {want}\n\nWatch the whole video (speech and what is shown on screen). Give "
                  "a title line first ('# <video title>'), then the answer, in clear Markdown, with timestamps "
                  "(mm:ss) for key moments. If code or formulas are shown, copy them exactly.")
        t0 = time.time()
        try:
            text = _gemini([types.Part(file_data=types.FileData(file_uri=url)), types.Part(text=prompt)],
                           timeout=480)
        except Exception as exc:  # noqa: BLE001
            _log(f"watch_video FAILED {url}: {type(exc).__name__}: {str(exc)[:200]}")
            busy = "429" in str(exc) or "503" in str(exc) or "RESOURCE_EXHAUSTED" in str(exc)
            return _result("watch_video", "Gemini is busy right now (free plan limit) - try again in a few minutes."
                           if busy else f"I couldn't watch that video ({type(exc).__name__}). It may be private, "
                                        "age-restricted or too long.", False)
        title = (re.search(r"^#\s*(.+)", text, re.M) or [None, "video"])[1]
        folder = _desktop() / "Jarvis notes"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / (re.sub(r"[^\w -]+", "", title)[:60].strip() + f" - {time.strftime('%Y-%m-%d %H%M')}.md")
        path.write_text(f"{text}\n\nSource: {url}\n", encoding="utf-8")
        _log(f"watch_video ok in {time.time() - t0:.0f}s: {url} -> {path.name}")
        return _result("watch_video", f"{text}\n\n(Saved to {path})")


# ------------------------------------------------------------------ 4. self-check
def _check(name: str, fn) -> tuple[str, bool, str]:
    try:
        ok, detail = fn()
    except Exception as exc:  # noqa: BLE001
        ok, detail = False, f"{type(exc).__name__}: {str(exc)[:150]}"
    return name, bool(ok), detail


def _engine_direct(model: str) -> tuple[bool, str]:
    from openjarvis.core.types import Message, Role
    from openjarvis.server import command_router as cr

    t0 = time.time()
    out = cr._app.state.engine.generate([Message(role=Role.USER, content="What is 7 times 6? Reply with the "
                                                                          "number only.")],
                                        model=model, temperature=0.0, max_tokens=3000)
    text = (out.get("content") if isinstance(out, dict) else str(out)) or ""
    if isinstance(out, dict) and out.get("_fallback_model"):
        return False, f"didn't answer - {out['_fallback_model']} stood in"
    return "42" in text, f"{time.time() - t0:.0f}s" + ("" if "42" in text else f", said {text[:60]!r}")


def _http_ok(path: str) -> tuple[bool, str]:
    with urllib.request.urlopen("http://127.0.0.1:8000" + path, timeout=30) as r:
        return r.status == 200, f"HTTP {r.status}"


def _tools_ok() -> tuple[bool, str]:
    with urllib.request.urlopen("http://127.0.0.1:8000/v1/tools", timeout=60) as r:
        names = {t.get("name") for t in json.load(r).get("tools", [])}
    need = {"big_task", "code_until_works", "solve_carefully", "read_long", "ask_council", "run_c", "watch_video"}
    missing = need - names
    return not missing, f"{len(names)} tools" + (f", missing {sorted(missing)}" if missing else "")


def _voice_ok() -> tuple[bool, str]:
    out = subprocess.run(["powershell", "-NoProfile", "-Command",
                          "(Get-CimInstance Win32_Process | ? { $_.CommandLine -match 'jarvis_voice' }).Count"],
                         capture_output=True, text=True, timeout=40,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    n = int((out.stdout or "0").strip() or 0)
    return n > 0, "voice bar running" if n else "voice bar not running"


def _gemini_ok() -> tuple[bool, str]:
    if not gemini_ready():
        return True, "no key saved (skipped)"
    return "42" in _gemini("What is 7 times 6? Reply with the number only.", timeout=150), "answered"


CHECKS = [
    ("chat", lambda: (lambda t: ("OK" in t.upper(), t[:40]))(_chat("Reply with just the word OK.", 180))),
    ("Qwen brain", lambda: _engine_direct(QWEN)),
    ("vision brain", lambda: _engine_direct(SUPER)),
    ("tools", _tools_ok),
    ("memory", lambda: _http_ok("/v1/memory/stats")),
    ("speech", lambda: _http_ok("/v1/speech/health")),
    ("voice bar", _voice_ok),
    ("Python runner", lambda: (lambda r: (r.get("ok") and "4" in (r.get("stdout") or ""), str(r.get("stdout")
                                                                                           or r)[:60]))(
        _run_python("print(2+2)", 60))),
    ("C runner", lambda: (lambda r: (r.get("ok") and "4" in r.get("stdout", ""), r.get("error", "")[:80]
                                     or r.get("stdout", "")[:40]))(
        run_c('#include <stdio.h>\nint main(void){printf("%d\\n",2+2);return 0;}'))),
    ("Gemini", _gemini_ok),
]


def self_check(retry: bool = True, in_chat: bool = False) -> dict:
    # 2026-12-21: asked from a chat ("check yourself"), the chat check can't pass - Jarvis answers one chat at a
    # time, so its test message waits behind the very chat that asked. That chat working is the proof itself.
    checks = [(n, (lambda: (True, "answering you right now")) if n == "chat" and in_chat else fn) for n, fn in CHECKS]
    t0 = time.time()
    with cf.ThreadPoolExecutor(len(checks)) as ex:
        res = list(ex.map(lambda c: _check(*c), checks))
    if retry and any(not ok for _, ok, _ in res):          # most failures are a brief hiccup: try those again
        time.sleep(60)
        again = {n: _check(n, fn) for n, fn in checks if any(r[0] == n and not r[1] for r in res)}
        res = [again.get(n, (n, ok, d)) for n, ok, d in res]
    out = {"time": time.strftime("%Y-%m-%d %H:%M"), "seconds": round(time.time() - t0),
           "results": [{"check": n, "ok": ok, "detail": d} for n, ok, d in res]}
    bad = [r for r in out["results"] if not r["ok"]]
    try:
        doc = {}
        from openjarvis.server import self_care
        doc = self_care.run_checks(fix=True, notify=False)     # phone link, voice engine, memory, disk
        out["doctor"] = {k: doc.get(k) for k in ("problems", "fixed")}
    except Exception as exc:  # noqa: BLE001
        out["doctor"] = {"error": str(exc)[:120]}
    (ROOT / "data" / "selfcheck.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    _log(f"self_check: {len(res) - len(bad)}/{len(res)} ok in {out['seconds']}s"
         + (f"; broken: {', '.join(r['check'] for r in bad)}" if bad else ""))
    return out


def _check_text(out: dict) -> str:
    rows = [f"{'OK ' if r['ok'] else 'BROKEN'}  {r['check']}: {r['detail']}" for r in out["results"]]
    doc = out.get("doctor") or {}
    extra = ""
    if doc.get("problems"):
        extra += "\nSelf-doctor problems: " + "; ".join(map(str, doc["problems"]))
    if doc.get("fixed"):
        extra += "\nSelf-doctor fixed: " + "; ".join(map(str, doc["fixed"]))
    return f"Self-check at {out['time']} ({out['seconds']} s):\n" + "\n".join(rows) + extra


@ToolRegistry.register("self_check")
class SelfCheckTool(BaseTool):
    tool_id = "self_check"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="self_check",
            description=(
                "Test ALL of Jarvis's abilities for real right now - chat, the Qwen and vision brains, the tools, "
                "memory, speech, the voice bar, the Python and C runners, Gemini - plus the self-doctor's checks "
                "(phone link, disk), and report what works and what's broken. Runs by itself every night at "
                "04:00. Use for 'check yourself / test all your abilities / is everything working?'. Takes "
                "about 1-3 minutes. action 'last' shows the last result without running again."),
            parameters={"type": "object", "properties": {"action": {"type": "string", "enum": ["run", "last"]}}},
            category="system", timeout_seconds=420.0,
        )

    def execute(self, **p: Any) -> Any:
        f = ROOT / "data" / "selfcheck.json"
        if str(p.get("action") or "run") == "last" and f.exists():
            return _result("self_check", _check_text(json.loads(f.read_text(encoding="utf-8"))))
        return _result("self_check", _check_text(self_check(in_chat=True)))


# ------------------------------------------------------------------ 5. weekly report
REPORT_PROMPT = (
    "You are Jarvis, writing the user's weekly report (they are a computer-science student: AI and C). From the "
    "facts below write a friendly, specific report in Markdown, under 400 words: 1) What you studied (topics, "
    "quiz results: right/wrong per topic, topics due for review), 2) What I learned about you (a few of the new "
    "memories), 3) What I did for you (tools used, big jobs, programs written), 4) Coming up (deadlines in the "
    "next 2 weeks), 5) Plan for next week: 3-5 concrete, doable suggestions. Never invent facts that aren't "
    "below; say plainly when there's little data.")


def _since(days: int) -> float:
    return time.time() - days * 86400


def _log_count(name: str, pattern: str, days: int = 7) -> int:
    f = ROOT / "logs" / name
    if not f.exists():
        return 0
    cut = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")
    n = 0
    with f.open(encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if line[:10] >= cut and re.search(pattern, line):
                n += 1
    return n


def _report_facts() -> str:
    facts: list[str] = []
    try:
        coach = json.loads((ROOT / "data" / "study" / "coach.json").read_text(encoding="utf-8"))
        topics = [f"{t.get('subject')} / {t.get('topic')}: right {t.get('right', 0)}, wrong {t.get('wrong', 0)}, "
                  f"next review {t.get('due')}" for t in (coach.get("topics") or {}).values()]
        facts.append("STUDY TOPICS:\n" + ("\n".join(topics) or "none yet"))
    except Exception:  # noqa: BLE001
        facts.append("STUDY TOPICS: none recorded")
    try:
        con = sqlite3.connect(ROOT / "data" / "memory-map.db")
        rows = con.execute("select kind, title from nodes where created >= ? order by created desc limit 25",
                           (_since(7),)).fetchall()
        total = con.execute("select count(*) from nodes").fetchone()[0]
        con.close()
        facts.append(f"NEW MEMORIES THIS WEEK ({len(rows)} shown, {total} in total):\n"
                     + "\n".join(f"- {k}: {t}" for k, t in rows))
    except Exception:  # noqa: BLE001
        pass
    acts = {"big jobs": _log_count("capable.log", r"task \S+ started"),
            "programs tested": _log_count("capable.log", r"code_until_works (OK|NOT)"),
            "careful solves": _log_count("capable.log", r"solve_carefully"),
            "long documents read": _log_count("capable.log", r"read_long loaded"),
            "project edits": _log_count("capable.log", r"project_work"),
            "council meetings": _log_count("council.log", r"advisers \("),
            "videos watched": _log_count("extras.log", r"watch_video ok"),
            "hard questions (big brain)": _log_count("model-router.log", r"^\S+ \S+ (BIG|ULTRA)"),
            "everyday questions": _log_count("model-router.log", r"^\S+ \S+ FAST")}
    facts.append("WHAT JARVIS DID THIS WEEK: " + ", ".join(f"{k}: {v}" for k, v in acts.items()))
    try:
        dl = json.loads((ROOT / "data" / "deadlines.json").read_text(encoding="utf-8"))
        today = datetime.now().strftime("%Y-%m-%d")
        soon = (datetime.now() + timedelta(days=14)).strftime("%Y-%m-%d")
        up = [f"- {d.get('due')} {d.get('time') or ''} {d.get('title')}" for d in dl
              if not d.get("done") and today <= str(d.get("due")) <= soon]
        facts.append("DEADLINES (next 14 days):\n" + ("\n".join(sorted(up)) or "none known"))
    except Exception:  # noqa: BLE001
        pass
    sc = ROOT / "data" / "selfcheck.json"
    if sc.exists():
        last = json.loads(sc.read_text(encoding="utf-8"))
        bad = [r["check"] for r in last.get("results", []) if not r["ok"]]
        facts.append(f"LAST SELF-CHECK {last.get('time')}: " + (f"broken: {', '.join(bad)}" if bad else "all OK"))
    return "\n\n".join(facts)


def weekly_report(speak: bool = False) -> tuple[str, Path]:
    text = _ask(QWEN, REPORT_PROMPT, _report_facts(), 4000, 0.4)
    folder = _desktop() / "Jarvis reports"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"Week to {time.strftime('%Y-%m-%d')}.md"
    path.write_text(f"# Jarvis weekly report - week to {time.strftime('%d %b %Y')}\n\n{text}\n", encoding="utf-8")
    _log(f"weekly_report saved {path.name}")
    if speak:
        short = _ask(QWEN, "Say this report in 3 short spoken sentences for the user (no Markdown), ending with "
                           "'The full report is in Jarvis reports on your Desktop.'", text, 600, 0.3)
        _say(short)
    return text, path


@ToolRegistry.register("weekly_report")
class WeeklyReportTool(BaseTool):
    tool_id = "weekly_report"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="weekly_report",
            description=(
                "Make the user's weekly report now: what they studied and quiz results, what Jarvis learned "
                "about them, what Jarvis did for them, upcoming deadlines and a plan for next week. Made "
                "automatically every Sunday at 7 pm; use when the user asks for their report / week summary / "
                "how their week went. Saved to Desktop 'Jarvis reports'."),
            parameters={"type": "object", "properties": {}},
            category="productivity", timeout_seconds=240.0,
        )

    def execute(self, **p: Any) -> Any:
        text, path = weekly_report()
        return _result("weekly_report", f"{text}\n\n(Saved to {path})")


# ------------------------------------------------------------------ the schedule (inside the server only)
def _server_up() -> bool:
    try:
        from openjarvis.server import command_router as cr
        return getattr(cr, "_app", None) is not None
    except Exception:  # noqa: BLE001
        return False


def _loop() -> None:
    time.sleep(120)
    while True:
        try:
            if _server_up():
                st = json.loads(SCHED.read_text(encoding="utf-8")) if SCHED.exists() else {}
                now = datetime.now()
                today = now.strftime("%Y-%m-%d")
                if now.hour >= 4 and st.get("selfcheck") != today:
                    st["selfcheck"] = today
                    SCHED.write_text(json.dumps(st), encoding="utf-8")
                    out = self_check()
                    bad = [r["check"] for r in out["results"] if not r["ok"]]
                    if bad:
                        try:
                            from openjarvis.server import self_care
                            self_care.tell("Jarvis self-check", f"Not working this morning: {', '.join(bad)}. "
                                                                "Ask me 'check yourself' for details.")
                        except Exception:  # noqa: BLE001
                            pass
                week = now.strftime("%G-W%V")
                if now.weekday() == 6 and now.hour >= 19 and st.get("weekly") != week:
                    st["weekly"] = week
                    SCHED.write_text(json.dumps(st), encoding="utf-8")
                    weekly_report(speak=now.hour < 22)
        except Exception as exc:  # noqa: BLE001
            _log(f"schedule problem: {type(exc).__name__}: {str(exc)[:200]}")
        time.sleep(60)


if not any(t.name == "jarvis-extras" for t in threading.enumerate()):
    threading.Thread(target=_loop, name="jarvis-extras", daemon=True).start()
