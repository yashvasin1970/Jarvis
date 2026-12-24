"""Local change (2026-11-26): a start-up watchdog for Jarvis's server.

Several times (2026-11-25 and 2026-11-26) the server stopped part-way through starting, after the
"Energy: ..." line, and sat there until someone restarted it - Jarvis looked "running" but never
answered. This watchdog does two things:

* After WRITE_AFTER seconds without finishing start-up it writes what every thread is doing to
  logs/startup-stuck.txt, so the cause can be found. It uses faulthandler's own native thread,
  so it works even when Python itself is frozen (the 2026-11-26 10:16 start left no note while
  this was a Python thread).
* After EXIT_AFTER seconds it writes that again and ends the server. start-jarvis.ps1 then starts
  a fresh one 10 seconds later (it restarts the server whenever it exits, and it also ends one
  that still isn't answering after 15 minutes, in case Python is too frozen for this).

Found with it (2026-11-26): start-up was waiting for the speech model to load onto the graphics
card while the PC was short of memory. speech/faster_whisper.py now loads it in the background.

A normal start takes about 1-4 minutes, so neither limit is reached unless start-up is stuck.
Set OPENJARVIS_STARTUP_WATCHDOG=off to switch it off.
"""

from __future__ import annotations

import faulthandler
import os
import threading
import time
from pathlib import Path

WRITE_AFTER = 300.0   # 5 minutes
EXIT_AFTER = 600.0    # 10 minutes

_done = threading.Event()
_started = False
_t0 = 0.0
_dump_file = None     # kept open for faulthandler's timer


def _log_file() -> Path:
    here = Path.cwd() / "logs"   # start-jarvis.ps1 runs the server from the OpenJarvis folder
    folder = here if here.is_dir() else Path.home() / ".openjarvis"
    return folder / "startup-stuck.txt"


def _write_stacks(path: Path, note: str) -> None:
    try:
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"\n===== {time.strftime('%Y-%m-%d %H:%M:%S')}  {note} =====\n")
            f.flush()
            faulthandler.dump_traceback(file=f, all_threads=True)
    except Exception:
        pass


def _watch(t0: float) -> None:
    if _done.wait(EXIT_AFTER):
        return
    _write_stacks(_log_file(), f"still stuck after {EXIT_AFTER / 60:.0f} minutes (pid {os.getpid()}): "
                               "ending this server so a fresh one starts")
    os._exit(3)


def start() -> None:
    """Call at the very beginning of `serve`."""
    global _started, _t0, _dump_file
    if _started or os.environ.get("OPENJARVIS_STARTUP_WATCHDOG", "on").strip().lower() in ("off", "0", "no"):
        return
    _started = True
    _t0 = time.monotonic()
    try:
        _dump_file = open(_log_file(), "a", encoding="utf-8")
        # Native timer: prints "Timeout (0:05:00)!" and every thread's stack if start-up isn't done.
        faulthandler.dump_traceback_later(WRITE_AFTER, repeat=False, file=_dump_file, exit=False)
    except Exception:
        _dump_file = None
    threading.Thread(target=_watch, args=(_t0,), name="jarvis-startup-watchdog", daemon=True).start()


def done() -> None:
    """Call once the server is listening."""
    _done.set()
    if not _started:
        return
    try:
        faulthandler.cancel_dump_traceback_later()
    except Exception:
        pass
    took = time.monotonic() - _t0
    if took > WRITE_AFTER:
        _write_stacks(_log_file(), f"start-up finished after {took / 60:.1f} minutes (pid {os.getpid()})")
