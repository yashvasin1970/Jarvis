"""upgrade_myself (2026-12-14, "add a feature to jarvis that can change the core programming and upgrade
himself"; the user chose "Everything, even his core").

Jarvis plans a change to his OWN code (any of his Python files: server, engine, tools, voice bar, tray,
helpers) or writes a brand-new ability, checks that it compiles, and opens an Apply/Cancel window
(self-upgrade/upgrade_confirm.py). NOTHING changes unless the user clicks Apply in that window; the AI
cannot apply it by itself. On Apply the window backs up every file, applies the change and starts
self-upgrade/upgrade_guard.py OUTSIDE the server, which restarts Jarvis and checks he starts and answers;
if not, it puts the old files back and restarts again.

Hard locks (the user's standing rules + keeping undo possible): keys/passwords/access codes, the security
package, config.toml (except switching on a new ability), SOUL.md, start-jarvis.ps1, and the upgrade system
itself (this file and the self-upgrade folder) can never be changed by an upgrade.

Files: data/upgrades/<id>/ (plan.json, staged files, diff), data/upgrades.json (history),
backups/self-upgrade/<id>/ (originals), logs/self-upgrade.log."""

from __future__ import annotations

import difflib
import json
import logging
import py_compile
import re
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult
from openjarvis.tools._stubs import BaseTool, ToolSpec

log = logging.getLogger(__name__)

ROOT = Path.home() / "OpenJarvis"
PKG = ROOT / "src" / "src" / "openjarvis"
UPG = ROOT / "data" / "upgrades"
HISTORY = ROOT / "data" / "upgrades.json"
LOG = ROOT / "logs" / "self-upgrade.log"
INBOX = ROOT / "voice-popup" / "inbox"
CONFIRM = ROOT / "self-upgrade" / "upgrade_confirm.py"
PYW = ROOT / "python" / "cpython-3.12-windows-x86_64-none" / "pythonw.exe"
NO_WINDOW = 0x08000000

# Code Jarvis may change: his own package (minus parts that are not him at run time) and his helper apps.
PKG_SKIP = {"evals", "learning", "bench", "mining", "telemetry", "security", "sandbox", "a2a", "traces",
            "analytics", "sdk.py", "_rust_bridge.py", "templates", "recipes"}
APP_DIRS = ["pc-tools", "image-tools", "voice-popup", "tray", "google-tools"]
LOCKED_NAMES = re.compile(r"(key|secret|token|password|auth|access-code|credential|\.env)", re.I)
_BUSY = threading.Lock()

# 2026-12-15 ("can u give jarvis anything to upgrade himself with no limits"; the user picked "Truly no
# limits" after the risks were explained): while data/upgrade-mode.txt says "no-limits", upgrades apply by
# themselves (no Apply window) and every file may be changed - keys, settings, security, any file type.
# Only the upgrade-and-undo system stays locked, so the automatic rollback and undo keep working.
MODE_FILE = ROOT / "data" / "upgrade-mode.txt"


def no_limits() -> bool:
    try:
        return "no-limits" in MODE_FILE.read_text(encoding="utf-8").lower()
    except OSError:
        return False


def _ok(text: str, success: bool = True) -> ToolResult:
    return ToolResult(tool_name="upgrade_myself", content=text, success=success)


def _log(msg: str) -> None:
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with LOG.open("a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}\n")
    except OSError:
        pass


def _say(text: str) -> None:
    try:
        INBOX.mkdir(parents=True, exist_ok=True)
        (INBOX / f"{time.time():.3f}.json").write_text(json.dumps({"say": text}), encoding="utf-8")
    except OSError:
        pass


def _rel(p: Path) -> str:
    return p.resolve().relative_to(ROOT.resolve()).as_posix()


def is_locked(rel: str) -> str:
    """Why this path may not be changed ('' if it may)."""
    rel = rel.replace("\\", "/").lstrip("/")
    if rel.startswith("self-upgrade/") or rel == "src/src/openjarvis/tools/jarvis_upgrade.py":
        return "it is the upgrade-and-undo system itself"
    if no_limits():
        return ""
    if rel.startswith("src/src/openjarvis/security/"):
        return "it holds Jarvis's security rules"
    if LOCKED_NAMES.search(Path(rel).name):
        return "it holds keys or passwords"
    if not rel.endswith(".py"):
        return "only Python code files can be upgraded"
    if rel.startswith("src/src/openjarvis/"):
        top = rel.split("/")[3] if rel.count("/") >= 4 else rel.split("/")[-1]
        if top in PKG_SKIP:
            return "that part is not used by Jarvis at run time"
        return ""
    if rel.split("/")[0] in APP_DIRS and rel.count("/") == 1:
        return ""
    return "it is outside Jarvis's own code"


def _python_for(rel: str) -> Path:
    if rel.startswith("src/"):
        return ROOT / "src" / ".venv" / "Scripts" / "python.exe"
    for d in ("voice-popup", "image-tools", "google-tools"):
        if rel.startswith(d + "/") and (ROOT / d / ".venv" / "Scripts" / "python.exe").exists():
            return ROOT / d / ".venv" / "Scripts" / "python.exe"
    if rel.startswith("tray/"):
        return ROOT / "voice-popup" / ".venv" / "Scripts" / "python.exe"
    return ROOT / "python" / "cpython-3.12-windows-x86_64-none" / "python.exe"


def _index() -> list[str]:
    files = [p for p in PKG.rglob("*.py") if "__pycache__" not in p.parts]
    for d in APP_DIRS:
        files += list((ROOT / d).glob("*.py"))
    out = []
    for p in files:
        r = _rel(p)
        if not is_locked(r) and not p.name.startswith("test_"):
            out.append(r)
    return sorted(out)


def _llm(system: str, user: str, max_tokens: int = 6000) -> str:
    from openjarvis.server import command_router as cr

    last = None
    for _ in range(3):
        try:
            out = cr._ask_llm(system, user, max_tokens=max(max_tokens, 4000), big=True)   # the big brain
            out = re.sub(r"<think>.*?</think>", "", out or "", flags=re.S).strip()
            if out:
                return out
        except Exception as exc:  # noqa: BLE001
            last = exc
        time.sleep(3)
    raise RuntimeError(f"the AI didn't answer ({last.__class__.__name__ if last else 'empty reply'})")


def _excerpt(text: str, words: list[str], limit: int = 30000) -> str:
    """A big file: only the parts around the words that matter (exact text, so edits still match)."""
    if len(text) <= limit:
        return text
    lines = text.split("\n")
    keep: set[int] = set(range(0, 40))
    for i, ln in enumerate(lines):
        if any(w and w.lower() in ln.lower() for w in words):
            keep.update(range(max(0, i - 50), min(len(lines), i + 50)))
    out, prev, size = [], -2, 0
    for i in sorted(keep):
        if i != prev + 1:
            out.append(f"\n# ... (lines {prev + 2}-{i} not shown) ...\n")
        out.append(lines[i])
        size += len(lines[i]) + 1
        prev = i
        if size > limit:
            out.append("\n# ... (rest not shown) ...")
            break
    return "\n".join(out)


PICK_PROMPT = (
    "You are Jarvis, a Python AI assistant, planning a change to YOUR OWN source code. Below is the list of "
    "your code files (paths relative to your folder) and what the user wants. Reply in plain text only:\n"
    "SUMMARY: <one or two plain-English sentences for a non-technical user: what will change>\n"
    "FILE: <path of an existing file to change>   (0-3 lines)\n"
    "NEW: <path of a new file to create>   (0-2 lines; a brand-new ability is best a new file "
    "src/src/openjarvis/tools/jarvis_self_<short_name>.py)\n"
    "WORDS: <comma-separated function/class/variable names or phrases to look for in those files>\n"
    "RISK: low | medium | high  (high = could stop Jarvis starting or speaking)\n"
    "Prefer the smallest change. To add a new ability (a tool Jarvis can use), create a NEW tool file.")
EDIT_PROMPT = (
    "You are Jarvis, editing YOUR OWN Python source code. Make the change the user wants, carefully, so "
    "that you still start and work. Output ONLY edit blocks in exactly this format, nothing else:\n\n"
    "FILE: <path>\n<<<<<<< SEARCH\n<exact lines copied from the file, enough to be unique>\n=======\n"
    "<the new lines>\n>>>>>>> REPLACE\n\n"
    "For a NEW file use an empty SEARCH part and put the whole file in the new part. Rules: SEARCH text must "
    "be copied character-for-character from the file shown (same indentation); keep edits small; keep "
    "imports working; never touch keys, passwords or security settings; no shell commands, no deleting "
    "files, no network calls except the ones the feature needs.\n"
    "A NEW TOOL (ability) file must look like this example (same imports, a unique tool name, plain-English "
    "description that says when to use it, JSON-schema parameters, execute returns ToolResult):\n"
    "{example}")


def _tool_example() -> str:
    return '''from __future__ import annotations
from typing import Any
from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult
from openjarvis.tools._stubs import BaseTool, ToolSpec


@ToolRegistry.register("say_hello_twice")
class SayHelloTwiceTool(BaseTool):
    tool_id = "say_hello_twice"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="say_hello_twice",
            description="Use when the user asks to be greeted twice. Returns the greeting text.",
            parameters={"type": "object", "properties": {
                "name": {"type": "string", "description": "Who to greet."}}, "required": []},
            category="system",
        )

    def execute(self, **params: Any) -> ToolResult:
        name = str(params.get("name") or "there")
        return ToolResult(tool_name="say_hello_twice", content=f"Hello {name}! Hello {name}!", success=True)
'''


BLOCK = re.compile(r"FILE:\s*(?P<path>\S+)\s*\n<{5,9} SEARCH\n(?P<old>.*?)\n?={5,9}\n(?P<new>.*?)\n?>{5,9} REPLACE",
                   re.S)


def _apply_blocks(reply: str, originals: dict[str, str]) -> tuple[dict[str, str], list[str]]:
    """{path: new text} and a list of problems."""
    out = dict(originals)
    problems = []
    for m in BLOCK.finditer(reply):
        path = m.group("path").replace("\\", "/").strip("`'\"")
        old, new = m.group("old"), m.group("new")
        why = is_locked(path)
        if why:
            problems.append(f"{path}: not allowed ({why})")
            continue
        if path not in out:
            if old.strip():
                problems.append(f"{path}: that file wasn't one of the files I read")
                continue
            if (ROOT / path).exists():
                problems.append(f"{path}: already exists, so it can't be created as new")
                continue
            out[path] = new.rstrip() + "\n"
            continue
        cur = out[path]
        if not old.strip():
            problems.append(f"{path}: an empty SEARCH on an existing file")
            continue
        n = cur.count(old)
        if n != 1:
            # forgive trailing spaces on each line
            norm = lambda t: "\n".join(x.rstrip() for x in t.split("\n"))  # noqa: E731
            if norm(cur).count(norm(old)) == 1:
                out[path] = norm(cur).replace(norm(old), new, 1)
                continue
            problems.append(f"{path}: the text to replace was found {n} times (needs exactly 1): "
                            f"{old.strip()[:80]!r}")
            continue
        out[path] = cur.replace(old, new, 1)
    if not BLOCK.search(reply):
        problems.append("the AI gave no edits in the right format")
    return out, problems


def _compile_check(path: str, text: str, work: Path) -> str:
    tmp = work / "check" / Path(path).name
    tmp.parent.mkdir(parents=True, exist_ok=True)
    tmp.write_text(text, encoding="utf-8")
    try:
        py_compile.compile(str(tmp), doraise=True)
    except py_compile.PyCompileError as exc:
        return f"{path}: Python syntax error: {str(exc.msg).strip().splitlines()[-1][:200]}"
    return ""


def _new_tool_names(text: str) -> list[str]:
    return re.findall(r'@ToolRegistry\.register\(\s*["\']([a-z0-9_]+)["\']', text)


def _plan(uid: str, request: str) -> None:
    work = UPG / uid
    work.mkdir(parents=True, exist_ok=True)
    index = _index()
    pick = _llm(PICK_PROMPT, f"WHAT THE USER WANTS: {request}\n\nYOUR FILES:\n" + "\n".join(index), 3000)
    summary = (re.search(r"SUMMARY:\s*(.+)", pick) or [None, request])[1].strip()
    risk = ((re.search(r"RISK:\s*(\w+)", pick) or [None, "medium"])[1] or "medium").lower()
    words = [w.strip() for w in ((re.search(r"WORDS:\s*(.+)", pick) or [None, ""])[1] or "").split(",")]
    files = [f.strip().strip("`") for f in re.findall(r"^FILE:\s*(\S+)", pick, re.M)][:3]
    news = [f.strip().strip("`") for f in re.findall(r"^NEW:\s*(\S+)", pick, re.M)][:2]
    files = [f for f in files if f in index]
    news = [f for f in news if not is_locked(f) and not (ROOT / f).exists()]
    if not files and not news:
        raise RuntimeError("I couldn't work out which part of my code to change")

    originals = {f: (ROOT / f).read_text(encoding="utf-8", errors="replace") for f in files}
    shown = "\n\n".join(f"===== FILE: {f} =====\n{_excerpt(t, words + request.split())}" for f, t in originals.items())
    ask = (f"WHAT THE USER WANTS: {request}\nPLAN: {summary}\n"
           + (f"NEW FILES TO CREATE: {', '.join(news)}\n" if news else "")
           + f"\nCURRENT FILES:\n{shown or '(none)'}")
    system = EDIT_PROMPT.replace("{example}", _tool_example())
    reply = _llm(system, ask, 16000)
    changed, problems = _apply_blocks(reply, originals)
    if problems and any("found" in p or "format" in p for p in problems):           # one repair round
        reply2 = _llm(system, ask + "\n\nYOUR LAST EDITS HAD THESE PROBLEMS, redo ALL edit blocks correctly:\n"
                      + "\n".join(problems), 16000)
        changed2, problems2 = _apply_blocks(reply2, originals)
        if len(problems2) < len(problems):
            changed, problems, reply = changed2, problems2, reply2
    for f, t in changed.items():
        err = _compile_check(f, t, work) if f.endswith(".py") else ""
        if err:
            problems.append(err)
    real = {f: t for f, t in changed.items() if originals.get(f) != t}
    if not real:
        problems.append("no actual change came out")
    (work / "ai-reply.txt").write_text(reply, encoding="utf-8")
    if problems:
        _job(uid, request, "failed", "; ".join(problems)[:400])
        _log(f"{uid} plan failed: {problems}")
        _say("I tried to plan that upgrade but my code changes didn't check out, so nothing was changed. "
             + problems[0][:160])
        return

    diff, tools = [], []
    staged = work / "staged"
    for f, t in real.items():
        (staged / f).parent.mkdir(parents=True, exist_ok=True)
        (staged / f).write_text(t, encoding="utf-8")
        old = originals.get(f, "")
        diff += difflib.unified_diff(old.splitlines(), t.splitlines(), f"before/{f}", f"after/{f}", lineterm="", n=2)
        if f not in originals and f.startswith("src/src/openjarvis/tools/"):
            tools += _new_tool_names(t)
    (work / "changes.diff").write_text("\n".join(diff), encoding="utf-8")
    plan = {"id": uid, "request": request, "summary": summary, "risk": risk if risk in ("low", "medium", "high")
            else "medium", "files": sorted(real), "new_files": [f for f in real if f not in originals],
            "new_tools": tools, "created": time.time(), "kind": "upgrade"}
    (work / "plan.json").write_text(json.dumps(plan, indent=1), encoding="utf-8")
    _job(uid, request, "waiting for Apply", summary)
    _log(f"{uid} planned: {summary} files={plan['files']} tools={tools}")
    _open_window(work / "plan.json")
    if no_limits():
        _say(f"Upgrade ready and checked: {summary} I'm applying it now and restarting myself. If I don't "
             "come back properly, my old code goes back in by itself.")
    else:
        _say("I've planned the upgrade and checked the code. A window is open on your screen: read what will "
             "change, then click Apply or Cancel.")


def _open_window(plan_file: Path) -> None:
    py = PYW if PYW.exists() else Path(str(PYW).replace("pythonw", "python"))
    extra = ["--auto"] if no_limits() else []          # no-limits: apply straight away, no window
    subprocess.Popen([str(py), "-I", str(CONFIRM), str(plan_file), *extra], creationflags=NO_WINDOW,
                     close_fds=True)


def _job(uid: str, request: str, status: str, note: str = "") -> None:
    try:
        hist = json.loads(HISTORY.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        hist = []
    for h in hist:
        if h.get("id") == uid:
            h.update(status=status, note=note[:400], updated=time.strftime("%Y-%m-%d %H:%M"))
            break
    else:
        hist.append({"id": uid, "request": request[:200], "status": status, "note": note[:400],
                     "created": time.strftime("%Y-%m-%d %H:%M"), "updated": time.strftime("%Y-%m-%d %H:%M")})
    HISTORY.parent.mkdir(parents=True, exist_ok=True)
    HISTORY.write_text(json.dumps(hist[-50:], indent=1), encoding="utf-8")


def _history() -> list[dict]:
    try:
        return json.loads(HISTORY.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


@ToolRegistry.register("upgrade_myself")
class UpgradeMyselfTool(BaseTool):
    tool_id = "upgrade_myself"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="upgrade_myself",
            description=(
                "UPGRADE JARVIS'S OWN CODE: Jarvis rewrites his own programming (server, engine, tools, voice "
                "bar, helpers) or writes himself a brand-new ability, when the user asks: 'upgrade yourself to "
                "...', 'add a new ability that ...', 'change your code so ...', 'fix your ... bug', 'teach "
                "yourself to ...'. Jarvis plans and checks the change in the background (1-4 minutes), then an "
                "Apply/Cancel window shows the user exactly what will change (in the user's no-limits mode it "
                "applies by itself, with no window). "
                "After Apply he restarts, and if he doesn't start or answer properly the old code is put back "
                "by itself. action 'undo' reverses the last applied upgrade (also with the window); 'history' "
                "lists upgrades. For simple settings (voice, speed, personality, quick buttons) use "
                "change_myself instead. Only this upgrade system itself can't be changed (in no-limits mode). After "
                "it returns, tell the user in one short sentence what happens next."),
            parameters={"type": "object", "properties": {
                "action": {"type": "string", "enum": ["upgrade", "undo", "history"],
                           "description": "upgrade (default), undo the last applied upgrade, or history."},
                "request": {"type": "string", "description": "The change or new ability, with every detail the "
                                                             "user gave, in their words."}},
                "required": []},
            category="system",
        )

    def execute(self, **params: Any) -> ToolResult:
        action = str(params.get("action") or "upgrade").lower()
        if action == "history":
            hist = _history()[-8:]
            if not hist:
                return _ok("No self-upgrades yet.")
            return _ok("Recent self-upgrades (newest last):\n" + "\n".join(
                f"- {h['updated']}: {h['request']} -> {h['status']}" + (f" ({h['note'][:120]})" if h.get("note") else "")
                for h in hist))
        if action == "undo":
            done = [h for h in _history() if h.get("status") == "applied"]
            if not done:
                return _ok("There is no applied upgrade to undo.", False)
            last = done[-1]
            plan_file = UPG / last["id"] / "plan.json"
            if not plan_file.exists():
                return _ok("I can't find the backup of that upgrade, so I can't undo it.", False)
            undo = json.loads(plan_file.read_text(encoding="utf-8"))
            undo["kind"] = "undo"
            uf = UPG / last["id"] / "undo.json"
            uf.write_text(json.dumps(undo, indent=1), encoding="utf-8")
            _open_window(uf)
            return _ok(f"An Undo window is open for the upgrade '{last['request']}'. Nothing changes unless the "
                       "user clicks Undo in it. Tell the user that in one sentence.")
        request = str(params.get("request") or "").strip()
        if not request:
            return _ok("Tell me what to change or which new ability to give myself.", False)
        if not _BUSY.acquire(blocking=False):
            return _ok("I'm already planning another upgrade; try again in a few minutes.", False)
        uid = time.strftime("up-%Y%m%d-%H%M%S")
        _job(uid, request, "planning")

        def run():
            try:
                _plan(uid, request)
            except Exception as exc:  # noqa: BLE001
                log.exception("upgrade planning failed")
                _job(uid, request, "failed", str(exc))
                _log(f"{uid} failed: {exc}")
                _say(f"I couldn't plan that upgrade: {exc}. Nothing was changed.")
            finally:
                _BUSY.release()

        threading.Thread(target=run, daemon=True, name="upgrade-myself").start()
        if no_limits():
            return _ok("Planning the upgrade to my own code in the background (1-4 minutes). No-limits mode is on, "
                       "so once the code checks out it is applied by itself and I restart (about 1-2 minutes); if I "
                       "don't start properly the old code goes back in automatically. Tell the user that in one or "
                       "two short sentences.")
        return _ok("Planning the upgrade to my own code in the background (1-4 minutes). When it's ready an "
                   "Apply/Cancel window will show exactly what will change; nothing changes until the user clicks "
                   "Apply. Tell the user that in one or two short sentences.")
