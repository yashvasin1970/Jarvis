"""Jarvis's own terminal (2026-12-31, the user: "give him his own terminal and browser to work in").

A window of his own on the PC (pc-tools/terminal_window.py) shows every command he runs and what it prints, live. The folder
stays the same from one command to the next, a server or another long program can go on running while he does something else,
and Stop (or closing the window) ends whatever is running there.

What may run is decided here, not by the AI model:
  * commands that only look run at once;
  * for the first other command a window asks; the user can allow just that one, or the whole job: then he may work in THAT
    folder for 30 minutes without asking again;
  * even then he asks for each command that deletes, installs, downloads, pushes, changes Windows or reaches outside the folder.
Programs started here get no keys. This file needs nothing but Python itself (tests/test_terminal.py).
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Callable

ROOT = Path(__file__).resolve().parents[4]
WINDOW = ROOT / "pc-tools" / "terminal_window.py"
NO_WINDOW = 0x08000000 if os.name == "nt" else 0
ALLOW_SECONDS, KEEP, MOST = 1800, 200_000, 4            # a job's permission; characters kept of one command; commands at the same time
COLOURS = re.compile(r"\x1b(\[[0-9;?]*[ -/]*[@-~]|\][^\x07]*\x07?|[@-_])")

LOOK_ONLY = re.compile(
    r"^\s*(cd|dir( /[a-z]+)*( [\w .\\-]+)?|tree( /f)?|ver|whoami|hostname|ipconfig|tasklist|systeminfo|where [\w.-]+|(python|py|node|npm|git|java|gcc|pip|cargo|"
    r"rustc|go|dotnet|docker|uv|code|ffmpeg) (--version|-V|-v|-version|version)|(python -m )?pip (list|show [\w.-]+)|npm (ls|list)( --depth=0)?|git status( -sb?)?|git branch"
    r"( -(a|r|v|vv))?|git log( --oneline)?( -\d+)?)\s*$", re.I)
# Hidden or unusual ways to reach something: always shown to the user first.
TRICKY = re.compile(r"-e(nc|ncodedcommand)?\b\s+[A-Za-z0-9+/=]{20,}|\bfrombase64|%\w+%|\$env:|!\w+!|\\\\[\w.]|~[\\/]|\b(start-process|runas|wmic|mshta|rundll32|regsvr32|certutil|bitsadmin|cscript|wscript)\b"
                    r"|\b(ssh|scp|ftp|sftp|net use)\b|\bgit (remote|config|clone|fetch|pull|checkout|restore|stash|rebase)\b|credential|password|\.env\b|api.?key", re.I)
CD = re.compile(r'^\s*(?:cd|chdir|set-location)\s+(?:/d\s+)?("([^"]+)"|[^&|;<>]+?)\s*(?:(?:&&|;|&)\s*(.*))?$', re.I | re.S)


SCREEN_JOB = re.compile(
    r"\b(take over|control|use|work on|access) (my|the) (screen|pc|computer|laptop|mouse|keyboard)\b.{0,20}?\b(and|to)\b|\bon (my|the) screen\b.{0,40}\b(for me|by yourself)\b|"
    r"\b(fill (in|out|up)?|complete|finish|click through|do) (this|that|the) (form|page|window|task|step|setup|survey)?\b.{0,30}\b(for me|on (my|the) screen)\b", re.I)
TERMINAL_JOB = re.compile(r"\b(in|on|using|with|open|use) (a|the|your|his|your own) (own )?(terminal|command (line|prompt)|cmd|powershell|console)\b|\brun (the |this |a )?command\b|"
                          r"\b(npm|pip|npx|git|node|python) (install|run|test|start|build|init|clone|-m)\b", re.I)


def hint(message: str) -> str:
    """For the chat: which of his three places this job belongs to (his browser has its own hint in jarvis_browser.py)."""
    message = message or ""
    if re.match(r"\W*(how|why|what|when|where|can i|should i|explain)\b", message, re.I):
        return ""
    if SCREEN_JOB.search(message):
        return ("use the take_over_screen tool with the whole task, straight away: you can see and use the user's screen with it; the PC asks the user itself "
                "before anything is sent. If they didn't say what to do there, ask that first")
    if TERMINAL_JOB.search(message):
        return "use the dev_terminal tool (your own terminal), one command after the other, until the job is done; the PC asks the user itself when a click is needed"
    return ""


def _risky() -> tuple:
    """The same list the "Run this command?" window warns about."""
    try:
        spec = importlib.util.spec_from_file_location("command_confirm", ROOT / "pc-tools" / "command_confirm.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod.RISKY
    except Exception:  # noqa: BLE001 - without the list nothing counts as safe
        return ((r"", "It couldn't be checked."),)


def outside(command: str, folder: Path) -> bool:
    """Does it name a place that isn't in *folder*?"""
    if re.search(r"(^|[\s\"'=(/\\])\.\.([\\/\s\"')]|$)", command):
        return True
    base = str(folder).lower().rstrip("\\/")
    for m in re.finditer(r"""([a-z]:[\\/][^"'<>|&;]*)""", command, re.I):
        place = os.path.normpath(m[1]).lower()
        if not (place == base or place.startswith(base + os.sep)):
            return True
    return False


def needs_click(command: str, folder: Path, allowed: tuple[str, float] | None, risky: tuple | None = None) -> bool:
    """*allowed*: (folder, until) when the user has allowed a whole job."""
    if LOOK_ONLY.match(command) and not outside(command, folder):
        return False
    if not allowed or time.time() > allowed[1]:
        return True
    here, base = str(folder).lower(), allowed[0].lower()
    if here != base and not here.startswith(base + os.sep):
        return True
    return bool(TRICKY.search(command)) or outside(command, folder) or any(re.search(p, command, re.I) for p, _ in (risky if risky is not None else _risky()))


def split_cd(command: str) -> tuple[str, str]:
    """'cd site && npm test' -> ('site', 'npm test'); ('', command) when it doesn't start with cd."""
    m = CD.match(command)
    return ((m[2] or m[1]).strip(), (m[3] or "").strip()) if m else ("", command.strip())


def readable(raw: bytes) -> str:
    """Programs print UTF-8 or the old Windows letters."""
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("oem" if os.name == "nt" else "latin-1", "replace")
    return COLOURS.sub("", text).replace("\r\n", "\n")


class Command:
    """One command that runs, or ran."""

    def __init__(self, number: int, text: str, folder: Path) -> None:
        self.number, self.text, self.folder, self.started = number, text, folder, time.time()
        self.proc: subprocess.Popen | None = None
        self.code: int | None = None
        self.out, self.why = "", ""
        self.over = threading.Event()

    def tail(self, limit: int = 7000) -> str:
        lines = [x.rsplit("\r", 1)[-1] for x in self.out.split("\n")]           # a progress line rewrites itself
        text = "\n".join(lines).strip()
        return text if len(text) <= limit else "(...)\n" + text[-limit:]


class Terminal:
    def __init__(self, folder: Path, env: Callable[[], dict], scrub: Callable[[str], str] = lambda t: t, window: bool = True) -> None:
        self.folder, self.env, self.scrub, self.window = folder, env, scrub, window
        self.commands: list[Command] = []
        self.allowed: tuple[str, float] | None = None
        self.shown: subprocess.Popen | None = None
        self.lock = threading.Lock()

    # ---- the window
    def _open(self) -> None:
        if not self.window or (self.shown and self.shown.poll() is None):
            return
        exe = ROOT / "python" / "cpython-3.12-windows-x86_64-none" / "pythonw.exe"
        try:
            self.shown = subprocess.Popen([str(exe if exe.exists() else sys.executable), "-I", str(WINDOW)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                          stderr=subprocess.DEVNULL, env=self.env(), creationflags=NO_WINDOW)
        except OSError:
            self.shown = None
            return
        threading.Thread(target=self._listen, args=(self.shown,), daemon=True, name="jarvis-terminal-window").start()

    def _listen(self, shown: subprocess.Popen) -> None:
        for line in shown.stdout:
            if line.strip() == b"stop":
                self.stop("The user pressed Stop in the terminal window.")
        if shown is self.shown and any(not c.over.is_set() for c in self.commands):       # closed while something was running
            self.stop("The user closed the terminal window.")
        self.allowed = None if shown is self.shown else self.allowed

    def tell(self, **what) -> None:
        if self.shown and self.shown.poll() is None:
            try:
                self.shown.stdin.write((json.dumps(what) + "\n").encode())
                self.shown.stdin.flush()
            except (OSError, ValueError):
                pass

    # ---- the work
    def running(self) -> list[Command]:
        return [c for c in self.commands if not c.over.is_set()]

    def start(self, text: str) -> Command:
        with self.lock:
            c = Command((self.commands[-1].number + 1) if self.commands else 1, text, self.folder)
            self.commands = [*self.commands[-20:], c]
        self._open()
        self.tell(t="cmd", n=c.number, text=self.scrub(text), folder=str(self.folder))
        env = {**self.env(), "PYTHONUTF8": "1", "PYTHONUNBUFFERED": "1", "GIT_TERMINAL_PROMPT": "0", "NO_COLOR": "1"}
        try:
            c.proc = subprocess.Popen(text, cwd=str(self.folder), shell=True, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                      env=env, creationflags=NO_WINDOW, bufsize=0)
        except OSError as exc:
            c.out, c.code = f"It couldn't be started: {exc}", -1
            c.over.set()
            return c
        threading.Thread(target=self._follow, args=(c,), daemon=True, name=f"jarvis-terminal-{c.number}").start()
        return c

    def _follow(self, c: Command) -> None:
        rest = b""
        while True:
            piece = os.read(c.proc.stdout.fileno(), 65536)
            if not piece:
                break
            rest += piece
            cut = max(rest.rfind(b"\n"), rest.rfind(b"\r")) + 1 or (len(rest) if len(rest) > 4000 else 0)
            if cut:
                self._got(c, rest[:cut])
                rest = rest[cut:]
        if rest:
            self._got(c, rest)
        c.code = c.proc.wait()
        self.tell(t="end", n=c.number, code=c.code, why=c.why, busy=len(self.running()) - 1)
        c.over.set()

    def _got(self, c: Command, raw: bytes) -> None:
        text = self.scrub(readable(raw))
        c.out = (c.out + text)[-KEEP:]
        self.tell(t="out", n=c.number, text=text[-20_000:])

    def stop(self, why: str = "Stopped.", number: int = 0) -> list[Command]:
        gone = [c for c in self.running() if not number or c.number == number]
        for c in gone:
            c.why = why
            if not c.proc:
                continue
            if os.name == "nt":                               # with everything it started
                subprocess.run(["taskkill", "/T", "/F", "/PID", str(c.proc.pid)], capture_output=True, creationflags=NO_WINDOW)
            else:
                c.proc.kill()
        for c in gone:
            c.over.wait(8)
        if not number:
            self.allowed = None
        return gone

    def report(self, c: Command) -> str:
        head = f"{c.folder}> {c.text}\n"
        if not c.over.is_set():
            return (head + f"(still running after {time.time() - c.started:.0f} s, number {c.number}; it goes on in the terminal window)\n{c.tail()}\n"
                           "Use action \"wait\" to see more, or \"stop\". You can run other commands meanwhile.")
        return head + (f"({c.why})\n" if c.why else "") + f"(exit code {c.code})\n{c.tail() or '(it printed nothing)'}"
