"""A normal share of the PC for Jarvis (2026-12-25).

Jarvis is started by a Windows scheduled task. Windows gives such tasks, and everything they start, the lowest
everyday rank unless told otherwise: "below normal" processor time, LOW disk priority and memory priority 2 (normal
is 5). So while a video was rendering, Windows took Jarvis's memory first and read it back from the disk last: even a
tiny clean-up took 6 seconds, starting took 4 to 6 minutes, and the whole server stood still for minutes until the
watch loop restarted it (measured on 2026-12-25; logs/freeze.txt).

This puts a program back to normal, never above it: other programs are not pushed aside. New programs inherit it.

* fair_share.apply()                       this program (called first thing in `serve`)
* python -I fair_share.py <pid> [<pid>...]  other programs of the same user (the start script does its own loop, so the
                                            server, the voice bar and the helpers all inherit it)
"""

from __future__ import annotations

import sys

NORMAL_CLASS, NORMAL_DISK, NORMAL_MEMORY = 0x20, 2, 5
LOWER = (0x40, 0x4000)                    # idle, below normal


def _windows():
    import ctypes
    from ctypes import wintypes as w

    k = ctypes.WinDLL("kernel32", use_last_error=True)
    nt = ctypes.WinDLL("ntdll")
    k.OpenProcess.restype = w.HANDLE
    k.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
    k.GetPriorityClass.argtypes = [w.HANDLE]
    k.SetPriorityClass.argtypes = [w.HANDLE, w.DWORD]
    k.CloseHandle.argtypes = [w.HANDLE]
    for f in (k.GetProcessInformation, k.SetProcessInformation):
        f.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD]
    nt.NtQueryInformationProcess.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.ULONG, ctypes.c_void_p]
    nt.NtSetInformationProcess.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.ULONG]
    return ctypes, w, k, nt


def look(pid: int) -> dict | None:
    """{'cpu': class, 'disk': 0-4, 'memory': 1-5} of a program, or None."""
    ctypes, w, k, nt = _windows()
    h = k.OpenProcess(0x1000, False, pid)                       # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return None
    try:
        disk, mem = w.ULONG(99), w.ULONG(99)
        nt.NtQueryInformationProcess(h, 33, ctypes.byref(disk), 4, None)      # ProcessIoPriority
        k.GetProcessInformation(h, 0, ctypes.byref(mem), 4)                   # ProcessMemoryPriority
        return {"cpu": k.GetPriorityClass(h), "disk": disk.value, "memory": mem.value}
    finally:
        k.CloseHandle(h)


def raise_to_normal(pid: int) -> bool:
    """Lift whatever is below normal up to normal. True when all three are normal (or better) afterwards."""
    now = look(pid)
    if now is None:
        return False
    ctypes, w, k, nt = _windows()
    h = k.OpenProcess(0x1000 | 0x0200, False, pid)              # ... | PROCESS_SET_INFORMATION
    if not h:
        return False
    try:
        if now["cpu"] in LOWER:
            k.SetPriorityClass(h, NORMAL_CLASS)
        if now["disk"] < NORMAL_DISK:
            v = w.ULONG(NORMAL_DISK)
            nt.NtSetInformationProcess(h, 33, ctypes.byref(v), 4)
        if now["memory"] < NORMAL_MEMORY:
            v = w.ULONG(NORMAL_MEMORY)
            k.SetProcessInformation(h, 0, ctypes.byref(v), 4)
    finally:
        k.CloseHandle(h)
    after = look(pid) or {}
    return bool(after) and after["cpu"] not in LOWER and after["disk"] >= NORMAL_DISK and after["memory"] >= NORMAL_MEMORY


def apply() -> bool:
    """This program. Never raises: a normal share is nice to have, not a reason to stop starting."""
    if sys.platform != "win32":
        return True
    import os
    try:
        return raise_to_normal(os.getpid())
    except Exception:  # noqa: BLE001
        return False


if __name__ == "__main__":
    for arg in sys.argv[1:]:
        if arg.isdigit():
            before = look(int(arg))
            done = raise_to_normal(int(arg))
            print(arg, before, "->", look(int(arg)), "ok" if done else "NOT CHANGED")
