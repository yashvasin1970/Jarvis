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
2026-12-25: it goes on watching while Jarvis runs (watch_freezes). start-jarvis.ps1 restarts a server that hasn't
answered for 2.5 minutes, but nobody could see why it froze. When the server's own loop is stuck for FREEZE_AFTER
seconds, what every thread is doing goes to logs/freeze.txt. To see it at any other moment: make the (empty) file
logs/dump-now.txt.

The likeliest reason: this PC often has little free memory (video work, many browser tabs), so Windows moves most of
Jarvis to the disk, and then Python's own clean-up, which walks through everything he has, waits for the disk with the
whole server standing still. settle() takes what exists after the start out of that walk and asks Windows to leave
KEEP_MB of him in memory. A clean-up that still takes long is noted in freeze.txt too.

Set OPENJARVIS_STARTUP_WATCHDOG=off to switch it off.
"""

from __future__ import annotations

import asyncio
import faulthandler
import gc
import os
import threading
import time
from pathlib import Path

WRITE_AFTER = 300.0   # 5 minutes
EXIT_AFTER = 600.0    # 10 minutes
FREEZE_AFTER = 45.0   # while running
KEEP_MB = 500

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


def keep_in_memory(mb: int) -> bool:
    """Windows only: this program's most used parts stay in memory, up to mb megabytes."""
    if os.name != "nt":
        return False
    import ctypes
    from ctypes import wintypes as w

    k, a = ctypes.WinDLL("kernel32", use_last_error=True), ctypes.WinDLL("advapi32", use_last_error=True)

    class Privilege(ctypes.Structure):
        _pack_ = 4
        _fields_ = [("count", w.DWORD), ("luid", ctypes.c_int64), ("attributes", w.DWORD)]

    k.GetCurrentProcess.restype = w.HANDLE
    a.OpenProcessToken.argtypes = (w.HANDLE, w.DWORD, ctypes.POINTER(w.HANDLE))
    a.LookupPrivilegeValueW.argtypes = (w.LPCWSTR, w.LPCWSTR, ctypes.POINTER(ctypes.c_int64))
    a.AdjustTokenPrivileges.argtypes = (w.HANDLE, w.BOOL, ctypes.POINTER(Privilege), w.DWORD, ctypes.c_void_p, ctypes.c_void_p)
    k.SetProcessWorkingSetSizeEx.argtypes = (w.HANDLE, ctypes.c_size_t, ctypes.c_size_t, w.DWORD)
    me, token, luid = k.GetCurrentProcess(), w.HANDLE(), ctypes.c_int64()
    if a.OpenProcessToken(me, 0x28, ctypes.byref(token)):                       # may read and adjust its own rights
        if a.LookupPrivilegeValueW(None, "SeIncreaseWorkingSetPrivilege", ctypes.byref(luid)):
            a.AdjustTokenPrivileges(token, False, ctypes.byref(Privilege(1, luid.value, 2)), 0, None, None)
        k.CloseHandle(token)
    return bool(k.SetProcessWorkingSetSizeEx(me, mb << 20, 8 << 30, 0x1 | 0x8))  # firm minimum, no maximum


def settle(note=None) -> None:
    """Everything that exists now is here to stay: Python's clean-up needn't walk through it again."""
    gc.collect()
    gc.freeze()
    if note is None:
        return
    began = [0.0]

    def timed(phase: str, info: dict) -> None:
        if phase == "start":
            began[0] = time.monotonic()
        elif time.monotonic() - began[0] > 3:
            note(f"Python's clean-up (generation {info.get('generation')}) took {time.monotonic() - began[0]:.0f} s")

    gc.callbacks.append(timed)


async def watch_freezes() -> None:
    """Runs on the server's own loop. Every few seconds it winds up faulthandler's native timer again; a loop that is
    stuck can't, so the timer goes off and writes every thread's stack (this works even when Python itself is frozen)."""
    if not _started:
        return
    path = _log_file().with_name("freeze.txt")
    asked = path.with_name("dump-now.txt")
    try:
        if path.exists() and path.stat().st_size > 1_500_000:
            path.replace(path.with_name("freeze.old.txt"))
        f = open(path, "a", encoding="utf-8")
    except OSError:
        return

    def note(what: str) -> None:
        try:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')}  {what}\n")
            f.flush()
        except (OSError, ValueError):
            pass

    try:
        kept = keep_in_memory(KEEP_MB)
    except Exception:  # noqa: BLE001 - it only makes him faster
        kept = False
    settle(note)
    note(f"started; {KEEP_MB} MB kept in memory: {'yes' if kept else 'no'}")
    rounds = 0
    while True:
        rounds += 1
        if rounds == 180:                               # after ~15 minutes the voice and the tools are loaded too
            settle()
        faulthandler.dump_traceback_later(FREEZE_AFTER, repeat=False, file=f, exit=False)
        t0 = time.monotonic()
        await asyncio.sleep(5)
        late = time.monotonic() - t0 - 5
        if late > 10:
            note(f"the server was stuck for {late:.0f} s")
        try:
            if asked.exists():
                asked.unlink()
                _write_stacks(path, "asked for with dump-now.txt")
        except OSError:
            pass
