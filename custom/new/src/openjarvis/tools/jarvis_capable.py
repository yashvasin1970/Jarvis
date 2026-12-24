"""Six abilities that bring Jarvis closer to the top AI models, on the free NVIDIA models (2026-12-18).

The user: "i dont want to use fable i want jarvis to be as capable as doing all the things it can do" ->
"do all 6 things". Smaller models make up for being less clever by spending more time and checking themselves:

  big_task          a big job on his own: plan -> do each step with all his tools -> check it -> fix -> report
  code_until_works  write code, RUN it, read the errors, fix, repeat until it works (saved to the Desktop)
  solve_carefully   hard maths / logic / reasoning: 3 independent solutions, compared, the agreed one checked
  read_long         whole books, long PDFs, Word files, project folders: read in parts with notes, then answer
  project_work      change a whole project folder (many files) with a backup first and an optional test run
  look_closely      a picture in detail: the vision model on the whole picture AND each quarter, plus OCR

Logs: logs/capable.log. Data: data/longread (read_long), data/big-tasks (big_task),
backups/projects (project_work zips).
"""

from __future__ import annotations

import base64
import concurrent.futures as cf
import io
import json
import re
import subprocess
import sys
import threading
import time
import urllib.request
import uuid
import zipfile
from pathlib import Path
from typing import Any

from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult
from openjarvis.server.answer_plan import note
from openjarvis.tools._stubs import BaseTool, ToolSpec

ROOT = Path(__file__).resolve().parents[4]
LOG = ROOT / "logs" / "capable.log"
INBOX = ROOT / "voice-popup" / "inbox"
KEY_FILE = ROOT / "NVIDIA-API-KEY.txt"

QWEN = "qwen/qwen4-35b-a3b"                            # strong + fast (17-12 speed test)
SUPER = "nvidia/nemotron-3.5-super-vl-120b-a12b"       # strong, sees pictures
ULTRA = "nvidia/nemotron-3-ultra-550b-a55b"            # strongest, slow
LIGHT = "nvidia/nemotron-3.5-lightning-30b-a3b"        # spare
SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build", ".next", ".idea", ".vs",
             "bin", "obj", "target", ".mypy_cache", ".pytest_cache"}
TEXT_EXT = {".py", ".js", ".ts", ".tsx", ".jsx", ".html", ".htm", ".css", ".scss", ".json", ".md", ".txt", ".c",
            ".h", ".cpp", ".hpp", ".java", ".kt", ".cs", ".go", ".rs", ".rb", ".php", ".sql", ".yml", ".yaml",
            ".toml", ".ini", ".cfg", ".xml", ".csv", ".bat", ".ps1", ".sh", ".vue", ".svelte", ".dart", ".swift",
            ".log", ".tex", ".r", ".m"}
FORBIDDEN = (r"c:\windows", r"c:\program files", r"c:\programdata", r"c:\$recycle.bin")


# ================================================================== shared helpers
def _log(line: str) -> None:
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with LOG.open("a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + line + "\n")
    except OSError:
        pass


def _say(text: str) -> None:
    try:
        INBOX.mkdir(parents=True, exist_ok=True)
        (INBOX / f"{time.time():.3f}.json").write_text(json.dumps({"say": text}), encoding="utf-8")
    except OSError:
        pass
    from openjarvis.tools import jarvis_calls      # nobody at the PC? he phones the user instead (2026-12-23)
    jarvis_calls.update(text)


def _ask(model: str, system: str, user: str, max_tokens: int = 4000, temperature: float = 0.3) -> str:
    """One answer from one model; falls back to Qwen, then the spare, if that model fails."""
    from openjarvis.core.types import Message, Role
    from openjarvis.server import command_router as cr

    eng = cr._app.state.engine
    msgs = [Message(role=Role.SYSTEM, content=system), Message(role=Role.USER, content=user)]
    last: Exception | None = None
    max_tokens = max(max_tokens, 3000)          # Qwen thinks first; a small budget came back empty (18-12)
    for m in dict.fromkeys((model, QWEN, LIGHT)):
        try:
            out = eng.generate(msgs, model=m, temperature=temperature, max_tokens=max_tokens)
            text = (out.get("content") if isinstance(out, dict) else str(out)) or ""
            text = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
            if text:
                return text
        except Exception as exc:  # noqa: BLE001
            last = exc
    raise RuntimeError(f"no model answered ({last})")


def _json(text: str) -> Any:
    text = re.sub(r"^```(?:json)?|```$", "", (text or "").strip(), flags=re.M)
    for pat in (r"\{.*\}", r"\[.*\]"):
        m = re.search(pat, text, re.S)
        if m:
            try:
                return json.loads(m.group(0))
            except ValueError:
                continue
    return None


def _code_block(text: str) -> str:
    m = re.findall(r"```(?:[a-zA-Z0-9_+-]*)\n(.*?)```", text or "", re.S)
    return (max(m, key=len) if m else (text or "")).strip()


def _desktop() -> Path:
    import ctypes

    class GUID(ctypes.Structure):
        _fields_ = [("a", ctypes.c_ulong), ("b", ctypes.c_ushort), ("c", ctypes.c_ushort),
                    ("d", ctypes.c_ubyte * 8)]

    try:
        u = uuid.UUID("B4BFCC3A-DB2C-424C-B029-7FE99A87C641")              # FOLDERID_Desktop (follows OneDrive)
        g = GUID(u.fields[0], u.fields[1], u.fields[2], (ctypes.c_ubyte * 8)(*u.bytes[8:]))
        p = ctypes.c_wchar_p()
        if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(g), 0, None, ctypes.byref(p)) == 0:
            try:
                return Path(p.value)
            finally:
                ctypes.windll.ole32.CoTaskMemFree(p)
    except Exception:  # noqa: BLE001
        pass
    return Path.home() / "Desktop"


def _resolve(path: str) -> Path:
    """A path the user named: absolute, or relative to the Desktop / home."""
    s = str(path or "").strip().strip('"').strip("'")
    if not s:
        raise ValueError("No path given.")
    p = Path(s).expanduser()
    if not p.is_absolute():
        for base in (_desktop(), _desktop() / "JARVIS", Path.home()):
            if (base / s).exists():
                return (base / s).resolve()
        p = _desktop() / s
    return p.resolve()


def _safe_place(p: Path) -> None:
    low = str(p).lower()
    if any(low.startswith(f) for f in FORBIDDEN) or len(p.parts) <= 2:
        raise PermissionError(f"I won't change files in {p} - it's a system folder or a whole drive.")


def _run_python(code: str, timeout: float = 60) -> dict:
    """Runs Python in Jarvis's locked-down code runner (no keys, memory/time limits)."""
    tools_dir = str(ROOT / "image-tools")
    if tools_dir not in sys.path:
        sys.path.insert(0, tools_dir)
    import code_runner  # noqa: PLC0415

    return code_runner.run(code, _desktop(), [], "", timeout)


def _result_text(r: dict) -> str:
    if "error" in r:
        return "RUNNER PROBLEM: " + r["error"]
    head = ("TIMED OUT" if r.get("timed_out") else "MEMORY LIMIT" if r.get("memory_hit")
            else "OK" if r.get("ok") else f"FAILED (exit code {r.get('exit_code')})")
    return f"{head}\nSTDOUT:\n{(r.get('stdout') or '')[-3000:]}\nSTDERR:\n{(r.get('stderr') or '')[-3000:]}"


def _result(name: str, text: str, ok: bool = True) -> ToolResult:
    return ToolResult(tool_name=name, content=text, success=ok)


# ================================================================== 1. big_task
TASKS = ROOT / "data" / "big-tasks"
_running: dict[str, threading.Event] = {}

PLAN_PROMPT = (
    "You plan a big job for Jarvis, a personal AI assistant on the user's Windows PC. Jarvis has tools for: web "
    "search and reading pages, files and folders (read/write/edit/move anywhere), running PowerShell commands "
    "(shell_exec), running Python (run_code), opening apps and websites, making documents, images, apps "
    "(make_app), deep research, email drafts, calendar, reminders, the memory map, and more.\n"
    "Split the job into 3-10 concrete steps, in order. Each step is ONE instruction Jarvis can carry out in one "
    "go with his tools, and says what it should produce (a file path, an answer, a list). Put results in "
    "Desktop\\JARVIS\\Tasks\\<short-task-name> unless the user named a place. Never delete the user's files - "
    "move to a backup folder instead.\n"
    'Reply JSON only: {"name": "short-task-name", "steps": ["...", "..."], "done_when": "how to know it worked"}')

CHECK_PROMPT = (
    "You check one step of a job an assistant is doing. Given the step and the assistant's report, did the step "
    'really succeed? Reply JSON only: {"ok": true|false, "problem": "what is wrong or missing (empty if ok)", '
    '"keep": "1-2 sentences of facts later steps need (paths, names, results)"}')


def _chat(text: str, timeout: int = 900) -> str:
    """Ask Jarvis himself (all his tools) to do something; returns his reply."""
    body: dict[str, Any] = {"messages": [{"role": "user", "content": text}], "stream": False}
    try:
        from openjarvis.server import command_router as cr
        body["model"] = cr._app.state.model
    except Exception:  # noqa: BLE001
        body["model"] = ""
    req = urllib.request.Request("http://127.0.0.1:8000/v1/chat/completions", json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    out = json.loads(urllib.request.urlopen(req, timeout=timeout).read())
    return (out["choices"][0]["message"].get("content") or "").strip()


def _task_save(t: dict) -> None:
    TASKS.mkdir(parents=True, exist_ok=True)
    (TASKS / f"{t['id']}.json").write_text(json.dumps(t, indent=1, ensure_ascii=False), encoding="utf-8")


def _task_run(t: dict, stop: threading.Event) -> None:
    notes: list[str] = []
    try:
        for i, step in enumerate(t["steps"]):
            if stop.is_set():
                t["status"] = "stopped"
                break
            t["current"] = i + 1
            _task_save(t)
            ctx = ("\n".join(f"- {n}" for n in notes[-8:])) or "(nothing yet)"
            report, verdict = "", {}
            for attempt in range(3):
                msg = (f"[Big job '{t['name']}', step {i + 1} of {len(t['steps'])}. Do NOT call big_task.]\n"
                       f"The whole job: {t['goal']}\nWhat earlier steps found:\n{ctx}\n\n"
                       f"Do this step now with your tools: {step}\n"
                       + (f"\nThe last try had this problem - fix it: {verdict.get('problem')}\n" if attempt else "")
                       + "Then report briefly what you did and what it produced (paths, results).")
                try:
                    report = _chat(msg)
                except Exception as exc:  # noqa: BLE001
                    report = f"(Jarvis couldn't do it: {exc})"
                verdict = _json(_ask(QWEN, CHECK_PROMPT, f"STEP: {step}\n\nREPORT: {report}", 800)) or {"ok": True}
                if verdict.get("ok"):
                    break
            t["log"].append({"step": step, "report": report[:1500], "ok": bool(verdict.get("ok")),
                             "problem": verdict.get("problem", "")})
            if verdict.get("keep"):
                notes.append(str(verdict["keep"])[:400])
            _task_save(t)
            _log(f"task {t['id']} step {i + 1}: {'ok' if verdict.get('ok') else 'NOT ok'}")
        if t["status"] == "running":
            bad = [x for x in t["log"] if not x["ok"]]
            summary = _ask(QWEN, "Summarise for the user, in 3-6 plain sentences, what this job achieved, where "
                                 "the results are, and anything that didn't work. No jargon.",
                           json.dumps({"job": t["goal"], "steps": t["log"]}, ensure_ascii=False)[:12000], 900)
            t["status"], t["summary"] = ("done with problems" if bad else "done"), summary
            _say(f"Your big job '{t['name']}' is finished. " + summary[:600])
    except Exception as exc:  # noqa: BLE001
        t["status"], t["summary"] = "failed", f"It stopped with an error: {exc}"
        _say(f"Your big job '{t['name']}' stopped with a problem.")
    finally:
        t["finished"] = time.strftime("%Y-%m-%d %H:%M")
        _task_save(t)
        _running.pop(t["id"], None)
        _log(f"task {t['id']} {t['status']}")


@ToolRegistry.register("big_task")
class BigTaskTool(BaseTool):
    tool_id = "big_task"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="big_task",
            description=(
                "Do a BIG multi-step job on your own in the background, like a person would over an hour: e.g. "
                "'build me a website for my club', 'organise all my college notes into folders by subject', "
                "'research laptops under 60k and make a comparison document', 'set up a Python project for X'. "
                "It plans the steps, does each one with all your tools, checks each result and fixes failures, "
                "and tells the user when it's done. Actions: start (goal), status (id, optional), stop (id), list. "
                "Use only for jobs needing several steps; do ordinary requests directly."),
            parameters={"type": "object", "properties": {
                "action": {"type": "string", "enum": ["start", "status", "stop", "list"]},
                "goal": {"type": "string", "description": "the whole job, in the user's words plus any details"},
                "id": {"type": "string"}}, "required": ["action"]},
            category="system", timeout_seconds=180.0,
        )

    def execute(self, **p: Any) -> ToolResult:
        a = str(p.get("action") or "start").lower()
        if a == "start":
            goal = str(p.get("goal") or "").strip()
            if not goal:
                return _result("big_task", "What's the job?", False)
            plan = _json(_ask(QWEN, PLAN_PROMPT, goal, 2500)) or {}
            steps = [str(s) for s in (plan.get("steps") or []) if str(s).strip()][:10]
            if not steps:
                return _result("big_task", "I couldn't plan that job - try describing it a bit more.", False)
            tid = time.strftime("%m%d-%H%M%S")
            t = {"id": tid, "name": str(plan.get("name") or "job")[:40], "goal": goal, "steps": steps,
                 "done_when": plan.get("done_when", ""), "status": "running", "current": 0, "log": [],
                 "started": time.strftime("%Y-%m-%d %H:%M")}
            _task_save(t)
            stop = threading.Event()
            _running[tid] = stop
            threading.Thread(target=_task_run, args=(t, stop), daemon=True, name=f"big-task-{tid}").start()
            _log(f"task {tid} started: {goal[:120]!r} ({len(steps)} steps)")
            return _result("big_task", f"Started big job {tid} '{t['name']}' in the background - {len(steps)} "
                           "steps:\n" + "\n".join(f"{i + 1}. {s}" for i, s in enumerate(steps))
                           + "\nI'll say when it's finished; ask 'how's the big job going?' any time.")
        files = sorted(TASKS.glob("*.json"), key=lambda f: f.stat().st_mtime, reverse=True) if TASKS.exists() else []
        if a == "list":
            rows = [json.loads(f.read_text(encoding="utf-8")) for f in files[:10]]
            return _result("big_task", "\n".join(f"- {t['id']} {t['name']}: {t['status']}" for t in rows)
                           or "No big jobs yet.")
        tid = str(p.get("id") or "").strip()
        f = (TASKS / f"{tid}.json") if tid else (files[0] if files else None)
        if not f or not f.exists():
            return _result("big_task", "I don't have that job.", False)
        t = json.loads(f.read_text(encoding="utf-8"))
        if a == "stop":
            ev = _running.get(t["id"])
            if ev:
                ev.set()
                return _result("big_task", f"Stopping '{t['name']}' after the step it's on.")
            return _result("big_task", f"'{t['name']}' isn't running ({t['status']}).")
        done = "\n".join(f"{'OK' if x['ok'] else 'PROBLEM'} - {x['step']}" for x in t["log"])
        return _result("big_task", f"Job {t['id']} '{t['name']}': {t['status']}, step {t.get('current', 0)} of "
                       f"{len(t['steps'])}.\n{done}\n{t.get('summary', '')}".strip())


# ================================================================== 2. code_until_works
CODE_PROMPT = (
    "You write a complete, runnable Python 3.12 program for the task. It runs with no internet and no keyboard "
    "input, in an empty folder; numpy, pandas, matplotlib, sympy, scipy and Pillow are available. Save any output "
    "files in the current folder. At the end, print a short result and run a few self-checks with assert so "
    "mistakes show up as errors. Reply with ONE ```python code block only.")
FIX_PROMPT = ("Your program failed or gave a wrong result. Fix it. Reply with the complete corrected program in "
              "ONE ```python code block only.")
CODE_PROMPT_C = (
    "You write a complete, runnable C17 program for the task (compiled with gcc -Wall -Wextra -lm on Linux; "
    "standard library only). It gets no keyboard input unless INPUT is given. Free what you malloc, check "
    "bounds, and avoid undefined behaviour. At the end print a short result and check a few results with "
    "assert() from <assert.h> so mistakes show up as errors. Reply with ONE ```c code block only.")
FIX_PROMPT_C = ("Your C program failed to compile, crashed, or gave a wrong result. Fix it (fix warnings too). "
                "Reply with the complete corrected program in ONE ```c code block only.")
C_TASK = re.compile(r"\b(in|using|with) C\b(?![+#])|\bC (program|code|function|example)|\bANSI C\b|\.c\b")
JUDGE_CODE = ('Does this program\'s output show the task was done correctly? Reply JSON only: {"ok": true|false, '
              '"problem": "what is wrong (empty if ok)"}')


@ToolRegistry.register("code_until_works")
class CodeUntilWorksTool(BaseTool):
    tool_id = "code_until_works"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="code_until_works",
            description=(
                "Write a Python or C program for a task AND make sure it works: it runs the code, reads any errors "
                "or wrong results, fixes them and tries again (up to 6 rounds), then saves the working program "
                "on the Desktop in 'Jarvis code'. Use whenever the user wants a program, script, calculation, "
                "data processing or a chart made with code. Optional 'code' to test/fix existing code instead. "
                "Show the user the final code and output it returns."),
            parameters={"type": "object", "properties": {
                "task": {"type": "string", "description": "what the program must do, with all details"},
                "code": {"type": "string", "description": "existing code to test and fix (optional)"},
                "language": {"type": "string", "enum": ["python", "c"],
                             "description": "c for C programs (default python)"},
                "stdin": {"type": "string", "description": "input to type into a C program (optional)"},
                "name": {"type": "string", "description": "short file name, e.g. marks_average"}},
                "required": ["task"]},
            category="code", timeout_seconds=600.0,
        )

    def execute(self, **p: Any) -> ToolResult:
        try:
            return self._go(p)
        except Exception as exc:  # noqa: BLE001
            import traceback
            _log("code_until_works FAILED: " + traceback.format_exc()[-1500:])
            return _result("code_until_works", f"The code tester hit a problem ({exc}).", False)

    def _go(self, p: dict) -> ToolResult:
        task = str(p.get("task") or "").strip()
        _log(f"code_until_works start: {task[:80]!r}")
        if not task:
            return _result("code_until_works", "What should the program do?", False)
        lang = str(p.get("language") or "").lower()
        is_c = lang == "c" or (not lang and bool(C_TASK.search(task + " " + str(p.get("code") or ""))))
        stdin = str(p.get("stdin") or "")
        fence = "c" if is_c else "python"
        note("Write the program")
        code = str(p.get("code") or "").strip() or _code_block(_ask(
            QWEN, CODE_PROMPT_C if is_c else CODE_PROMPT, task + (f"\n\nINPUT:\n{stdin}" if stdin else ""),
            6000, 0.2))
        if is_c:
            from openjarvis.tools.jarvis_extras import run_c
        history, out, ok = [], "", False
        for rnd in range(1, 7):
            note("Run and test it" if rnd == 1 else f"Test it again (round {rnd})")
            r = run_c(code, stdin) if is_c else _run_python(code, 60)
            out = _result_text(r)
            if "error" in r and "No code" not in r["error"]:
                return _result("code_until_works", out, False)
            problem = ""
            if r.get("ok"):
                try:
                    verdict = _json(_ask(QWEN, JUDGE_CODE, f"TASK: {task}\n\nOUTPUT:\n{out}", 600)) or {"ok": True}
                except RuntimeError:
                    verdict = {"ok": True}          # it ran cleanly and its own asserts passed
                ok = bool(verdict.get("ok"))
                problem = str(verdict.get("problem") or "")
            history.append(f"round {rnd}: {'works' if ok else (problem or out.splitlines()[0])}")
            if ok:
                break
            note("Fix what went wrong")
            code = _code_block(_ask(QWEN if rnd % 2 else SUPER, FIX_PROMPT_C if is_c else FIX_PROMPT,
                                    f"TASK: {task}\n\nPROGRAM:\n```{fence}\n{code}\n```\n\nRESULT:\n{out}\n\n"
                                    + (f"PROBLEM: {problem}" if problem else ""), 6000, 0.2))
        name = re.sub(r"[^\w-]+", "_", str(p.get("name") or "program")).strip("_")[:40] or "program"
        folder = _desktop() / "Jarvis code"
        folder.mkdir(parents=True, exist_ok=True)
        ext = ".c" if is_c else ".py"
        path = folder / f"{name}{ext}"
        if path.exists():
            path = folder / f"{name}-{time.strftime('%H%M%S')}{ext}"
        path.write_text(code, encoding="utf-8")
        _log(f"code_until_works {'OK' if ok else 'NOT ok'} after {len(history)} rounds: {task[:80]!r}")
        head = (f"It works (after {len(history)} round{'s' * (len(history) > 1)} of testing)." if ok else
                f"I couldn't get it fully working in {len(history)} rounds - here's the closest version.")
        return _result("code_until_works", f"{head} Saved to {path}\n\n```{fence}\n{code}\n```\n\nLast run:\n"
                       f"{out[:2500]}\n\nTesting rounds: " + "; ".join(history), ok)


# ================================================================== 3. solve_carefully
SOLVER = ("Solve the problem carefully, step by step. Check your work. End with a line 'FINAL ANSWER: ...' "
          "giving just the answer.")
JUDGE = ("Several solvers worked on the same problem independently. Compare their reasoning and final answers. "
         "If they disagree, work out which is right by re-checking the steps yourself. If a numeric answer can be "
         "checked with a short Python program, include one in a ```python block that prints the answer. Then "
         "give the user the solution: a clear step-by-step explanation and 'Answer: ...'. Mention in one short "
         "line whether the solvers agreed.")


@ToolRegistry.register("solve_carefully")
class SolveCarefullyTool(BaseTool):
    tool_id = "solve_carefully"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="solve_carefully",
            description=(
                "Think much harder about a tough problem: maths, physics, logic puzzles, tricky reasoning, exam "
                "problems, 'what is the output of this code', proofs, estimates. Three AI models solve it "
                "independently, the answers are compared, disagreements are re-checked, and numbers are verified "
                "by running code. Takes 30-90 s. Use for problems with a definite answer where getting it right "
                "matters; not for opinions (ask_council) or simple facts."),
            parameters={"type": "object", "properties": {"problem": {"type": "string"}}, "required": ["problem"]},
            category="system", timeout_seconds=400.0,
        )

    def execute(self, **p: Any) -> ToolResult:
        prob = str(p.get("problem") or "").strip()
        if not prob:
            return _result("solve_carefully", "What's the problem?", False)
        t0 = time.time()
        runs = [(QWEN, 0.2), (SUPER, 0.3), (QWEN, 0.7)]
        sols: list[str] = []
        note("Solve it three separate ways")
        with cf.ThreadPoolExecutor(3) as ex:
            futs = [ex.submit(_ask, m, SOLVER, prob, 6000, temp) for m, temp in runs]
            for f in futs:
                try:
                    sols.append(f.result(timeout=300))
                except Exception:  # noqa: BLE001
                    pass
        if not sols:
            return _result("solve_carefully", "The solvers didn't answer just now - try again in a moment.", False)
        finals = [(re.findall(r"FINAL ANSWER:\s*(.+)", s) or ["?"])[-1].strip() for s in sols]
        panel = "\n\n".join(f"[Solver {i + 1}]\n{s[-3500:]}" for i, s in enumerate(sols))
        note("Compare the solutions")
        answer = _ask(QWEN, JUDGE, f"PROBLEM:\n{prob}\n\n{panel}", 6000, 0.1)
        check = ""
        code = re.findall(r"```python\n(.*?)```", answer, re.S)
        if code:
            r = _run_python(code[-1], 30)
            if r.get("ok") and (r.get("stdout") or "").strip():
                check = f"\n\n(Checked by running code: {(r['stdout'] or '').strip()[:300]})"
            answer = re.sub(r"```python\n.*?```", "", answer, flags=re.S).strip()
        _log(f"solve_carefully {len(sols)} solvers {time.time() - t0:.0f}s finals={finals}: {prob[:80]!r}")
        return _result("solve_carefully", answer + check)


# ================================================================== 4. read_long
LONG = ROOT / "data" / "longread"
CHUNK = 7000
NOTE_PROMPT = ("Make dense study notes of this part of a longer document: key points, definitions, names, "
               "numbers, dates, formulas, code ideas. Max 180 words. Start with a 6-word topic line.")


def _extract(p: Path) -> list[tuple[str, str]]:
    """[(label, text)] - pages for a PDF, the whole text for other files, files for a folder."""
    ext = p.suffix.lower()
    if p.is_dir():
        out = []
        for f in sorted(p.rglob("*")):
            if len(out) >= 400:
                break
            if f.is_file() and not (set(f.relative_to(p).parts) & SKIP_DIRS) and \
                    (f.suffix.lower() in TEXT_EXT | {".pdf", ".docx", ".pptx"}) and f.stat().st_size < 3_000_000:
                for label, txt in _extract(f):
                    out.append((f"{f.relative_to(p)}" + (f" {label}" if label else ""), txt))
        return out
    if ext == ".pdf":
        from pypdf import PdfReader
        r = PdfReader(str(p))
        return [(f"p{i + 1}", (pg.extract_text() or "")) for i, pg in enumerate(r.pages)]
    if ext in (".docx", ".pptx"):
        with zipfile.ZipFile(p) as z:
            names = (["word/document.xml"] if ext == ".docx" else
                     sorted((n for n in z.namelist() if re.match(r"ppt/slides/slide\d+\.xml", n)),
                            key=lambda n: int(re.findall(r"\d+", n)[-1])))
            parts = []
            for n in names:
                xml = z.read(n).decode("utf-8", "replace")
                xml = re.sub(r"</w:p>|</a:p>", "\n", xml)
                parts.append((f"slide{re.findall(r'[0-9]+', n)[-1]}" if ext == ".pptx" else "",
                              re.sub(r"<[^>]+>", "", xml)))
            return parts
    raw = p.read_bytes()
    for enc in ("utf-8-sig", "utf-16", "cp1252"):
        try:
            return [("", raw.decode(enc))]
        except UnicodeDecodeError:
            continue
    return [("", raw.decode("utf-8", "replace"))]


def _chunks(parts: list[tuple[str, str]]) -> list[dict]:
    out, buf, labels = [], "", []
    for label, txt in parts:
        txt = re.sub(r"[ \t]+", " ", txt).strip()
        if not txt:
            continue
        while txt:
            room = CHUNK - len(buf)
            buf += (f"\n[{label}]\n" if label else "\n") + txt[:room]
            labels.append(label)
            txt = txt[room:]
            if len(buf) >= CHUNK:
                out.append({"where": _span(labels), "text": buf})
                buf, labels = "", []
    if buf.strip():
        out.append({"where": _span(labels), "text": buf})
    return out


def _span(labels: list[str]) -> str:
    labels = [x for x in labels if x]
    if not labels:
        return ""
    return labels[0] if labels[0] == labels[-1] else f"{labels[0]} - {labels[-1]}"


def _words(s: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]{3,}", s.lower()))


@ToolRegistry.register("read_long")
class ReadLongTool(BaseTool):
    tool_id = "read_long"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="read_long",
            description=(
                "Read something too long to read at once - a whole book or long PDF, a long Word/PowerPoint "
                "file, or a whole folder (notes, a code project) - and answer questions about any part of it. "
                "action load (path) reads it all in parts, makes notes and an overview (takes 1-5 min for big "
                "files); action ask (question, optional id - NO path needed, it uses the last loaded document) answers and says where it found it "
                "(page/file); action list shows what's loaded. Use instead of pdf_extract/read_document when the "
                "file is long (more than ~20 pages) or the user asks about a whole folder."),
            parameters={"type": "object", "properties": {
                "action": {"type": "string", "enum": ["load", "ask", "list"]},
                "path": {"type": "string"}, "question": {"type": "string"},
                "id": {"type": "string", "description": "which loaded document (default: the latest)"}},
                "required": ["action"]},
            category="files", timeout_seconds=600.0,
        )

    def execute(self, **p: Any) -> ToolResult:
        a = str(p.get("action") or "ask").lower()
        LONG.mkdir(parents=True, exist_ok=True)
        docs = sorted(LONG.glob("*.json"), key=lambda f: f.stat().st_mtime, reverse=True)
        if a == "list":
            rows = [json.loads(f.read_text(encoding="utf-8")) for f in docs[:15]]
            return _result("read_long", "\n".join(f"- {d['id']}: {d['name']} ({len(d['chunks'])} parts)"
                                                  for d in rows) or "Nothing loaded yet.")
        if a == "load":
            try:
                src = _resolve(str(p.get("path") or ""))
                if not src.exists():
                    return _result("read_long", f"I can't find {src}.", False)
                chunks = _chunks(_extract(src))
            except Exception as exc:  # noqa: BLE001
                return _result("read_long", f"I couldn't read that ({exc}).", False)
            if not chunks:
                return _result("read_long", "I found no readable text in it (a scanned PDF needs OCR first).", False)
            chunks = chunks[:300]
            t0 = time.time()

            def note(c: dict) -> str:
                try:
                    return _ask(QWEN, NOTE_PROMPT, c["text"], 700)
                except Exception:  # noqa: BLE001
                    return c["text"][:600]
            with cf.ThreadPoolExecutor(6) as ex:
                for c, n in zip(chunks, ex.map(note, chunks)):
                    c["note"] = n
            overview = _ask(QWEN, "From these notes on the parts of one document (or folder), write an overview "
                                  "for the user: what it is, its main sections/topics in order, and 5-8 key "
                                  "takeaways. Under 300 words.",
                            "\n\n".join(f"[{c['where'] or i + 1}] {c['note']}" for i, c in enumerate(chunks))[:60000],
                            1800)
            did = re.sub(r"[^\w-]+", "-", src.stem.lower())[:30].strip("-") + "-" + time.strftime("%m%d%H%M")
            doc = {"id": did, "name": src.name, "path": str(src), "overview": overview, "chunks": chunks}
            (LONG / f"{did}.json").write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
            chars = sum(len(c["text"]) for c in chunks)
            _log(f"read_long loaded {src.name}: {len(chunks)} parts, {chars} chars, {time.time() - t0:.0f}s")
            return _result("read_long", f"Read all of {src.name} ({len(chunks)} parts, about {chars // 5000} "
                           f"pages of text) - id {did}.\n\n{overview}\n\nAsk me anything about it.")
        q = str(p.get("question") or "").strip()
        if not q:
            return _result("read_long", "What do you want to know?", False)
        did = str(p.get("id") or "").strip()
        f = next((d for d in docs if d.stem == did or (did and did.lower() in d.stem)), docs[0] if docs else None)
        if not f:
            return _result("read_long", "Nothing is loaded yet - give me the file or folder first.", False)
        doc = json.loads(f.read_text(encoding="utf-8"))
        # 2026-12-18: with the user's Gemini key, Gemini reads the WHOLE document at once when it fits
        full = sum(len(c["text"]) for c in doc["chunks"])
        if full <= 700_000:
            try:
                from openjarvis.tools.jarvis_extras import _gemini, gemini_ready
                if gemini_ready():
                    t0 = time.time()
                    whole = "\n\n".join(f"=== part {i} ({c['where']}) ===\n{c['text']}"
                                         for i, c in enumerate(doc["chunks"]))
                    ans = _gemini(f"DOCUMENT: {doc['name']}\n\n{whole}\n\nQUESTION: {q}",
                                  system="Answer the question from the whole document. Be precise; quote key lines "
                                         "when useful; say which page/file/part the answer is from. If the "
                                         "document doesn't contain it, say so.", timeout=240)
                    _log(f"read_long ask via Gemini ({full} chars) in {time.time() - t0:.0f}s")
                    return _result("read_long", ans + "\n\n(Read the whole document with Google Gemini.)")
            except Exception as exc:  # noqa: BLE001
                _log(f"read_long Gemini failed ({type(exc).__name__}), using the parts")
        qw = _words(q)
        scored = sorted(range(len(doc["chunks"])), key=lambda i: -(
            2 * len(qw & _words(doc["chunks"][i]["note"])) + len(qw & _words(doc["chunks"][i]["text"]))))
        notes = "\n".join(f"[{c['where'] or i + 1}] {c['note'][:300]}" for i, c in enumerate(doc["chunks"]))[:20000]
        pick = _json(_ask(QWEN, "Which parts (numbers in brackets, or labels) most likely answer the question? "
                                "Reply JSON: {\"parts\": [indexes from 0]} with up to 4 indexes.",
                          f"QUESTION: {q}\n\nPARTS (index: note):\n" + "\n".join(
                              f"{i}: {c['note'][:200]}" for i, c in enumerate(doc['chunks']))[:20000], 300)) or {}
        idx = [i for i in (pick.get("parts") or []) if isinstance(i, int) and 0 <= i < len(doc["chunks"])]
        for i in scored:
            if len(idx) >= 6:
                break
            if i not in idx:
                idx.append(i)
        ctx = "\n\n".join(f"=== part {i} ({doc['chunks'][i]['where']}) ===\n{doc['chunks'][i]['text']}" for i in idx)
        ans = _ask(QWEN, "Answer the question from the document parts below (and the overview). Be precise; quote "
                         "key lines when useful; say which page/file/part the answer is from. If the parts don't "
                         "contain it, say so and say what they do cover.",
                   f"DOCUMENT: {doc['name']}\nOVERVIEW: {doc['overview'][:2000]}\n\nQUESTION: {q}\n\n{ctx}"
                   f"\n\nALL PART NOTES (for context):\n{notes[:6000]}", 3000)
        return _result("read_long", ans)


# ================================================================== 5. project_work
PICK_FILES = ('You edit a software project. From the file list, pick the files you need to read to do the '
              'change (max 15). Reply JSON only: {"files": ["relative/path", ...]}')
EDIT_PROMPT = (
    "You are an expert programmer changing a project. Make the requested change completely and correctly, "
    "keeping the project's style. Reply JSON only:\n"
    '{"edits": [{"path": "relative/path", "action": "write", "content": "the WHOLE new file"} | '
    '{"path": "...", "action": "replace", "old": "exact existing text", "new": "replacement"}],\n'
    ' "summary": "what you changed, 2-4 sentences", "test": "a command to check it, or empty"}\n'
    "Use replace for small changes in big files (old must match exactly, once); write for new or small files.")


def _backup(folder: Path) -> Path:
    dest = ROOT / "backups" / "projects"
    dest.mkdir(parents=True, exist_ok=True)
    z = dest / f"{folder.name}-{time.strftime('%Y%m%d-%H%M%S')}.zip"
    with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as zf:
        for f in folder.rglob("*"):
            if f.is_file() and not (set(f.relative_to(folder).parts) & SKIP_DIRS) and f.stat().st_size < 50_000_000:
                zf.write(f, f.relative_to(folder))
    return z


@ToolRegistry.register("project_work")
class ProjectWorkTool(BaseTool):
    tool_id = "project_work"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="project_work",
            description=(
                "Change a whole project folder like a programmer: add a feature, fix a bug, refactor, translate, "
                "update many files at once. It backs the folder up first (zip in OpenJarvis\\backups\\projects), "
                "reads the files it needs, edits them, and if a test command is given (or it suggests one) runs "
                "it and fixes failures (up to 3 rounds). Also works for folders of documents/notes. Give the "
                "folder path and the change."),
            parameters={"type": "object", "properties": {
                "folder": {"type": "string"}, "change": {"type": "string"},
                "test_command": {"type": "string", "description": "optional, e.g. 'python -m pytest' or 'npm test'"}},
                "required": ["folder", "change"]},
            category="code", timeout_seconds=900.0,
        )

    def execute(self, **p: Any) -> ToolResult:
        try:
            folder = _resolve(str(p.get("folder") or ""))
            _safe_place(folder)
        except (ValueError, PermissionError) as exc:
            return _result("project_work", str(exc), False)
        if not folder.is_dir():
            return _result("project_work", f"{folder} isn't a folder I can find.", False)
        change = str(p.get("change") or "").strip()
        files = [f for f in folder.rglob("*") if f.is_file() and not (set(f.relative_to(folder).parts) & SKIP_DIRS)
                 and f.suffix.lower() in TEXT_EXT and f.stat().st_size < 300_000][:600]
        tree = "\n".join(f"{f.relative_to(folder).as_posix()} ({f.stat().st_size // 1024} KB)" for f in files)
        backup = _backup(folder)
        picked = (_json(_ask(QWEN, PICK_FILES, f"CHANGE: {change}\n\nFILES:\n{tree[:30000]}", 800)) or {}).get("files")
        picked = [x for x in (picked or []) if (folder / x).is_file()][:15]
        if not picked and len(files) <= 15:
            picked = [f.relative_to(folder).as_posix() for f in files]
        test = str(p.get("test_command") or "").strip()
        changed: set[str] = set()
        feedback, summary, test_out = "", "", ""
        for rnd in range(1, 4):
            body = "\n\n".join(f"=== {x} ===\n{(folder / x).read_text(encoding='utf-8', errors='replace')[:40000]}"
                               for x in picked)
            plan = _json(_ask(QWEN, EDIT_PROMPT, f"CHANGE: {change}\n\nALL FILES:\n{tree[:15000]}\n\nFILES YOU READ:"
                                                 f"\n{body[:120000]}" + (f"\n\nLAST TEST FAILED:\n{feedback}"
                                                                         if feedback else ""), 16000, 0.2)) or {}
            problems = []
            for e in plan.get("edits") or []:
                rel = str(e.get("path") or "").replace("\\", "/").lstrip("/")
                target = (folder / rel).resolve()
                if not rel or folder not in target.parents:
                    problems.append(f"skipped unsafe path {rel!r}")
                    continue
                try:
                    if e.get("action") == "replace":
                        old = target.read_text(encoding="utf-8")
                        if old.count(e.get("old", "")) != 1 or not e.get("old"):
                            problems.append(f"{rel}: the text to replace wasn't found exactly once")
                            continue
                        target.write_text(old.replace(e["old"], e.get("new", ""), 1), encoding="utf-8")
                    else:
                        target.parent.mkdir(parents=True, exist_ok=True)
                        target.write_text(str(e.get("content", "")), encoding="utf-8")
                    changed.add(rel)
                    if rel not in picked:
                        picked.append(rel)
                except OSError as exc:
                    problems.append(f"{rel}: {exc}")
            summary = str(plan.get("summary") or summary)
            test = test or str(plan.get("test") or "")
            if not test:
                break
            try:
                r = subprocess.run(test, shell=True, cwd=folder, capture_output=True, text=True, timeout=300,
                                   encoding="utf-8", errors="replace", creationflags=0x08000000)
                test_out = f"exit {r.returncode}\n{(r.stdout or '')[-2500:]}\n{(r.stderr or '')[-2500:]}"
                ok = r.returncode == 0
            except subprocess.TimeoutExpired:
                test_out, ok = "the test ran over 5 minutes", False
            if ok and not problems:
                break
            feedback = test_out + ("\n" + "\n".join(problems) if problems else "")
        _log(f"project_work {folder} changed {sorted(changed)}; test={test!r}")
        return _result("project_work", f"{summary}\n\nChanged files: {', '.join(sorted(changed)) or 'none'}\n"
                       f"Backup of the folder before the change: {backup}\n"
                       + (f"Test `{test}`: {test_out[:1500]}" if test else "No test command was run."),
                       bool(changed))


# ================================================================== 6. look_closely
def _key() -> str:
    raw = KEY_FILE.read_text(encoding="utf-8-sig") if KEY_FILE.exists() else ""
    key = re.sub(r"^(NIM_API_KEY|NVIDIA_API_KEY)\s*=\s*", "", raw.strip().strip("\"'")).strip().strip("\"'")
    if not key.startswith("nvapi-"):
        raise RuntimeError("No NVIDIA key found")
    return key


def _vision(img: Any, prompt: str, max_tokens: int = 1200) -> str:
    buf = io.BytesIO()
    img.convert("RGB").save(buf, "JPEG", quality=90)
    body = {"model": SUPER, "max_tokens": max_tokens, "temperature": 0.1,
            "chat_template_kwargs": {"enable_thinking": False}, "messages": [{"role": "user", "content": [
                {"type": "text", "text": prompt},
                {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,"
                                                          + base64.b64encode(buf.getvalue()).decode()}}]}]}
    req = urllib.request.Request("https://integrate.api.nvidia.com/v1/chat/completions", method="POST",
                                 data=json.dumps(body).encode(), headers={
                                     "Authorization": f"Bearer {_key()}", "Content-Type": "application/json",
                                     "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=150) as r:
        data = json.loads(r.read().decode("utf-8"))
    return re.sub(r"<think>.*?</think>", "", data["choices"][0]["message"].get("content") or "", flags=re.S).strip()


def _ocr(path: Path) -> str:
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                            str(ROOT / "image-tools" / "screen_ocr.ps1"), "-TestImage", str(path)],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
                           creationflags=0x08000000)
        out = (r.stdout or "").strip()
        got = json.loads(out) if out.startswith("{") else {"text": out}
        return str(got.get("text") or "")[:6000]
    except Exception:  # noqa: BLE001
        return ""


@ToolRegistry.register("look_closely")
class LookCloselyTool(BaseTool):
    tool_id = "look_closely"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="look_closely",
            description=(
                "Study a picture in fine detail: diagrams, circuit/flow charts, graphs, tables, handwritten notes, "
                "maths on paper, dense screenshots, slides, code in a photo. It reads the text with OCR, looks at "
                "the whole picture and at each quarter zoomed in, then combines it all into one careful answer. "
                "Slower than look_at_image (30-90 s) - use when detail matters or look_at_image missed things."),
            parameters={"type": "object", "properties": {
                "path": {"type": "string", "description": "the picture file"},
                "question": {"type": "string", "description": "what to find out (default: explain it fully)"}},
                "required": ["path"]},
            category="vision", timeout_seconds=400.0,
        )

    def execute(self, **p: Any) -> ToolResult:
        from PIL import Image, ImageOps

        try:
            path = _resolve(str(p.get("path") or ""))
            img = ImageOps.exif_transpose(Image.open(path)).convert("RGB")
        except Exception as exc:  # noqa: BLE001
            return _result("look_closely", f"I couldn't open that picture ({exc}).", False)
        q = str(p.get("question") or "").strip() or "Explain everything in this picture in detail."
        w, h = img.size
        if max(w, h) < 900:
            img = img.resize((w * 2, h * 2), Image.LANCZOS)
            w, h = img.size
        whole = img.copy()
        whole.thumbnail((1600, 1600))
        views = [("whole picture", whole)]
        if max(w, h) >= 700:
            for name, box in (("top-left", (0, 0, w * 0.55, h * 0.55)), ("top-right", (w * 0.45, 0, w, h * 0.55)),
                              ("bottom-left", (0, h * 0.45, w * 0.55, h)), ("bottom-right", (w * 0.45, h * 0.45, w, h))):
                part = img.crop(tuple(int(v) for v in box))
                part.thumbnail((1400, 1400))
                views.append((name + " quarter (zoomed)", part))
        prompt = ("Look at this {where} very carefully. Transcribe ALL text, numbers, labels, symbols and code "
                  "exactly. Describe diagrams/graphs/tables precisely (axes, values, connections, rows). "
                  "Question it should help answer: " + q)
        t0 = time.time()
        found: list[str] = []
        with cf.ThreadPoolExecutor(5) as ex:
            futs = [(n, ex.submit(_vision, v, prompt.format(where=n))) for n, v in views]
            ocr = _ocr(path)
            for n, f in futs:
                try:
                    found.append(f"[{n}]\n{f.result(timeout=200)}")
                except Exception as exc:  # noqa: BLE001
                    found.append(f"[{n}] (couldn't look: {exc.__class__.__name__})")
        ans = _ask(QWEN, "You combine several close looks at ONE picture (whole + zoomed quarters, which overlap) "
                         "and OCR text into one careful answer to the user's question. Prefer the zoomed views "
                         "and OCR for exact text; remove duplicates; say if something is unreadable. If the "
                         "picture has a problem to solve, solve it step by step.",
                   f"QUESTION: {q}\n\nOCR TEXT:\n{ocr or '(none)'}\n\n" + "\n\n".join(found), 4000, 0.2)
        _log(f"look_closely {path.name} {len(views)} views {time.time() - t0:.0f}s")
        return _result("look_closely", ans)
