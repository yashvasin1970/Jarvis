"""Start a program inside a Windows AppContainer (2026-11-29, for Jarvis's code runner).

An AppContainer is the sandbox Windows uses for Store apps and browser tabs: the program can only
open files and folders whose permissions name the container (granted once by `grant()`), has no
network unless given a capability (none are given), and can't touch other apps' windows. Together
with a job object (one process, memory and time limits) it holds even if code calls Windows itself.
"""

from __future__ import annotations

import ctypes
import msvcrt
import os
import subprocess
import threading
from ctypes import wintypes

NAME = "Jarvis.CodeRunner"

_userenv = ctypes.WinDLL("userenv", use_last_error=True)
_advapi = ctypes.WinDLL("advapi32", use_last_error=True)
_k32 = ctypes.WinDLL("kernel32", use_last_error=True)

_userenv.CreateAppContainerProfile.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_void_p,
                                               wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p)]
_userenv.CreateAppContainerProfile.restype = ctypes.c_long
_userenv.DeriveAppContainerSidFromAppContainerName.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_void_p)]
_userenv.DeriveAppContainerSidFromAppContainerName.restype = ctypes.c_long
_advapi.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR)]
_advapi.FreeSid.argtypes = [ctypes.c_void_p]
_k32.LocalFree.argtypes = [ctypes.c_void_p]


def container_sid() -> tuple[ctypes.c_void_p, str]:
    """(SID pointer, "S-1-15-2-...") of Jarvis's code-runner container, created the first time."""
    sid = ctypes.c_void_p()
    hr = _userenv.CreateAppContainerProfile(NAME, "Jarvis code runner", "Runs code written by Jarvis safely",
                                            None, 0, ctypes.byref(sid))
    if hr != 0:   # already exists (0x800700B7) - look it up
        sid = ctypes.c_void_p()
        hr = _userenv.DeriveAppContainerSidFromAppContainerName(NAME, ctypes.byref(sid))
        if hr != 0:
            raise OSError(f"AppContainer profile unavailable (HRESULT 0x{hr & 0xFFFFFFFF:08X})")
    text = wintypes.LPWSTR()
    if not _advapi.ConvertSidToStringSidW(sid, ctypes.byref(text)):
        raise ctypes.WinError(ctypes.get_last_error())
    s = text.value
    _k32.LocalFree(text)
    return sid, s


def grant(sid_text: str, folder: str, write: bool = False) -> None:
    """Let the container read (and, with write, change) a folder and everything in it."""
    rights = "(OI)(CI)(M)" if write else "(OI)(CI)(RX)"
    r = subprocess.run(["icacls", folder, "/grant", f"*{sid_text}:{rights}", "/Q"], capture_output=True, text=True,
                       creationflags=0x08000000)
    if r.returncode != 0:
        raise OSError(f"Couldn't give the code runner access to {folder}: {r.stdout.strip()} {r.stderr.strip()}")


# ---- CreateProcess with security capabilities -----------------------------------------------------
class _SecurityCapabilities(ctypes.Structure):
    _fields_ = [("AppContainerSid", ctypes.c_void_p), ("Capabilities", ctypes.c_void_p),
                ("CapabilityCount", wintypes.DWORD), ("Reserved", wintypes.DWORD)]


class _StartupInfo(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("lpReserved", wintypes.LPWSTR), ("lpDesktop", wintypes.LPWSTR),
                ("lpTitle", wintypes.LPWSTR), ("dwX", wintypes.DWORD), ("dwY", wintypes.DWORD),
                ("dwXSize", wintypes.DWORD), ("dwYSize", wintypes.DWORD), ("dwXCountChars", wintypes.DWORD),
                ("dwYCountChars", wintypes.DWORD), ("dwFillAttribute", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
                ("wShowWindow", wintypes.WORD), ("cbReserved2", wintypes.WORD), ("lpReserved2", ctypes.c_void_p),
                ("hStdInput", wintypes.HANDLE), ("hStdOutput", wintypes.HANDLE), ("hStdError", wintypes.HANDLE)]


class _StartupInfoEx(ctypes.Structure):
    _fields_ = [("StartupInfo", _StartupInfo), ("lpAttributeList", ctypes.c_void_p)]


class _ProcessInformation(ctypes.Structure):
    _fields_ = [("hProcess", wintypes.HANDLE), ("hThread", wintypes.HANDLE), ("dwProcessId", wintypes.DWORD),
                ("dwThreadId", wintypes.DWORD)]


class _SecurityAttributes(ctypes.Structure):
    _fields_ = [("nLength", wintypes.DWORD), ("lpSecurityDescriptor", ctypes.c_void_p), ("bInheritHandle", wintypes.BOOL)]


_k32.InitializeProcThreadAttributeList.argtypes = [ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD,
                                                   ctypes.POINTER(ctypes.c_size_t)]
_k32.UpdateProcThreadAttribute.argtypes = [ctypes.c_void_p, wintypes.DWORD, ctypes.c_size_t, ctypes.c_void_p,
                                           ctypes.c_size_t, ctypes.c_void_p, ctypes.c_void_p]
_k32.DeleteProcThreadAttributeList.argtypes = [ctypes.c_void_p]
_k32.CreatePipe.argtypes = [ctypes.POINTER(wintypes.HANDLE), ctypes.POINTER(wintypes.HANDLE),
                            ctypes.POINTER(_SecurityAttributes), wintypes.DWORD]
_k32.SetHandleInformation.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD]
_k32.CreateProcessW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, ctypes.c_void_p, ctypes.c_void_p, wintypes.BOOL,
                                wintypes.DWORD, ctypes.c_void_p, wintypes.LPCWSTR, ctypes.POINTER(_StartupInfoEx),
                                ctypes.POINTER(_ProcessInformation)]
_k32.ResumeThread.argtypes = [wintypes.HANDLE]
_k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
_k32.WaitForSingleObject.restype = wintypes.DWORD
_k32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
_k32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
_k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
_k32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
_k32.CloseHandle.argtypes = [wintypes.HANDLE]

_SECURITY_CAPABILITIES = 0x20009
_HANDLE_LIST = 0x20002


def _pipe(child_reads: bool) -> tuple[int, int]:
    """(parent end, child end); only the child's end can be inherited."""
    sa = _SecurityAttributes(ctypes.sizeof(_SecurityAttributes), None, True)
    r, w = wintypes.HANDLE(), wintypes.HANDLE()
    if not _k32.CreatePipe(ctypes.byref(r), ctypes.byref(w), ctypes.byref(sa), 0):
        raise ctypes.WinError(ctypes.get_last_error())
    parent, child = (w, r) if child_reads else (r, w)
    _k32.SetHandleInformation(parent, 1, 0)                 # HANDLE_FLAG_INHERIT off for our end
    return parent.value, child.value


def run(argv: list[str], cwd: str, env: dict, stdin: bytes, timeout: float, job: int) -> tuple[int | None, bytes, bytes, bool]:
    """Run argv in the container and the job. Returns (exit code, stdout, stderr, timed_out)."""
    sid, _ = container_sid()
    caps = _SecurityCapabilities(sid.value, None, 0, 0)
    size = ctypes.c_size_t()
    _k32.InitializeProcThreadAttributeList(None, 2, 0, ctypes.byref(size))
    attrs = ctypes.create_string_buffer(size.value)
    if not _k32.InitializeProcThreadAttributeList(attrs, 2, 0, ctypes.byref(size)):
        raise ctypes.WinError(ctypes.get_last_error())
    in_w, in_r = _pipe(child_reads=True)
    out_r, out_w = _pipe(child_reads=False)
    err_r, err_w = _pipe(child_reads=False)
    handles = (wintypes.HANDLE * 3)(in_r, out_w, err_w)
    pi = _ProcessInformation()
    try:
        if not _k32.UpdateProcThreadAttribute(attrs, 0, _SECURITY_CAPABILITIES, ctypes.byref(caps),
                                              ctypes.sizeof(caps), None, None):
            raise ctypes.WinError(ctypes.get_last_error())
        if not _k32.UpdateProcThreadAttribute(attrs, 0, _HANDLE_LIST, handles, ctypes.sizeof(handles), None, None):
            raise ctypes.WinError(ctypes.get_last_error())
        si = _StartupInfoEx()
        si.StartupInfo.cb = ctypes.sizeof(_StartupInfoEx)
        si.StartupInfo.dwFlags = 0x100                       # STARTF_USESTDHANDLES
        si.StartupInfo.hStdInput, si.StartupInfo.hStdOutput, si.StartupInfo.hStdError = in_r, out_w, err_w
        si.lpAttributeList = ctypes.cast(attrs, ctypes.c_void_p)
        block = "".join(f"{k}={v}\0" for k, v in sorted(env.items(), key=lambda kv: kv[0].upper())) + "\0"
        env_buf = ctypes.create_unicode_buffer(block, len(block))
        cmd = ctypes.create_unicode_buffer(subprocess.list2cmdline(argv))
        flags = 0x00080000 | 0x00000004 | 0x08000000 | 0x00004000 | 0x00000400
        # EXTENDED_STARTUPINFO_PRESENT | CREATE_SUSPENDED | CREATE_NO_WINDOW | BELOW_NORMAL | UNICODE_ENVIRONMENT
        if not _k32.CreateProcessW(argv[0], cmd, None, None, True, flags, env_buf, cwd, ctypes.byref(si),
                                   ctypes.byref(pi)):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        _k32.DeleteProcThreadAttributeList(attrs)
        for h in (in_r, out_w, err_w):
            _k32.CloseHandle(h)
        _advapi.FreeSid(sid)

    try:
        if not _k32.AssignProcessToJobObject(job, pi.hProcess):
            _k32.TerminateProcess(pi.hProcess, 1)
            raise OSError("Couldn't put the code in its job (limits); it was stopped.")
        _k32.ResumeThread(pi.hThread)

        out_f = os.fdopen(msvcrt.open_osfhandle(out_r, os.O_RDONLY), "rb")
        err_f = os.fdopen(msvcrt.open_osfhandle(err_r, os.O_RDONLY), "rb")
        in_f = os.fdopen(msvcrt.open_osfhandle(in_w, 0), "wb")
        chunks: dict[str, list[bytes]] = {"out": [], "err": []}

        def pump(f, key):
            total = 0
            while True:
                b = f.read(65536)
                if not b:
                    break
                if total < 4 * 2**20:                         # keep at most 4 MB of output
                    chunks[key].append(b)
                total += len(b)

        threads = [threading.Thread(target=pump, args=(out_f, "out"), daemon=True),
                   threading.Thread(target=pump, args=(err_f, "err"), daemon=True)]
        for t in threads:
            t.start()
        try:
            if stdin:
                in_f.write(stdin)
            in_f.close()
        except OSError:
            pass
        timed_out = _k32.WaitForSingleObject(pi.hProcess, int(timeout * 1000)) == 0x102   # WAIT_TIMEOUT
        if timed_out:
            _k32.TerminateJobObject(job, 1)
            _k32.WaitForSingleObject(pi.hProcess, 5000)
        for t in threads:
            t.join(5)
        code = wintypes.DWORD()
        _k32.GetExitCodeProcess(pi.hProcess, ctypes.byref(code))
        for f in (out_f, err_f):
            try:
                f.close()
            except OSError:
                pass
        return (None if timed_out else int(code.value)), b"".join(chunks["out"]), b"".join(chunks["err"]), timed_out
    finally:
        _k32.CloseHandle(pi.hThread)
        _k32.CloseHandle(pi.hProcess)
