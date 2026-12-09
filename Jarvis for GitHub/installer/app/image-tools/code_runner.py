"""Jarvis's code runner - the starting side (2026-11-29, a code & data runner like ChatGPT's).

Each run gets its own folder, OpenJarvis\\code-runner\\runs\\run-<time>-<id>, with the code as main.py
and copies of any Desktop files it needs (the originals are never touched). The code then runs:
  - in the code runner's own Python (code-runner\\.venv: numpy, pandas, matplotlib, openpyxl, scipy,
    sympy), started as one plain python.exe with a clean environment (no keys, no Jarvis settings);
  - inside a Windows job object: no other processes, at most 1.5 GB of memory, killed after the
    time limit (default 30 s, up to 120 s) or when the run ends;
  - behind launcher.py's guard: no programs, network, registry or files outside its folder.
Files it makes (charts, CSV, Excel...) are copied to Desktop\\Jarvis code\\<run>; charts are also
shown in the chat (served by the server at /v1/command/code-file/<run>/<name>).
"""

from __future__ import annotations

import ctypes
import os
import re
import shutil
import subprocess
import sys
import time
import uuid
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent                 # OpenJarvis
CR = ROOT / "code-runner"
RUNS = CR / "runs"
VENV = CR / ".venv"
LAUNCHER = CR / "launcher.py"
PYTHON = ROOT / "python" / "cpython-3.12-windows-x86_64-none" / "python.exe"
if not PYTHON.exists():
    # 2026-11-30, setup kit: other installs may only have the version-named folder; use the Python
    # this add-on itself runs on (image-tools\.venv's base) or any cpython-3.12* in python\.
    _base = Path(sys.base_prefix) / "python.exe"
    _found = sorted((ROOT / "python").glob("cpython-3.12*-windows-x86_64-none/python.exe"))
    PYTHON = _base if _base.exists() else (_found[-1] if _found else PYTHON)
# that folder is a junction (shortcut) to cpython-3.12.16-...: the sandbox is given the real one
PYTHON_REAL = PYTHON.resolve()
KEEP_DAYS = 3
MAX_OUT = 12_000
MEMORY_LIMIT = 1536 * 2**20
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".svg", ".gif", ".webp"}

# ---- Windows job object -------------------------------------------------------------------------
_k32 = ctypes.WinDLL("kernel32", use_last_error=True)


class _IoCounters(ctypes.Structure):
    _fields_ = [(n, ctypes.c_ulonglong) for n in ("ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
                                                  "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]


class _BasicLimits(ctypes.Structure):
    _fields_ = [("PerProcessUserTimeLimit", ctypes.c_longlong), ("PerJobUserTimeLimit", ctypes.c_longlong),
                ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD), ("SchedulingClass", wintypes.DWORD)]


class _ExtendedLimits(ctypes.Structure):
    _fields_ = [("BasicLimitInformation", _BasicLimits), ("IoInfo", _IoCounters),
                ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]


_k32.CreateJobObjectW.restype = wintypes.HANDLE
_k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
_k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
_k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
_k32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
_k32.CloseHandle.argtypes = [wintypes.HANDLE]
_k32.QueryInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                                           ctypes.c_void_p]


def _make_job() -> int:
    job = _k32.CreateJobObjectW(None, None)
    if not job:
        raise OSError(ctypes.get_last_error(), "CreateJobObject failed")
    info = _ExtendedLimits()
    info.BasicLimitInformation.LimitFlags = 0x8 | 0x100 | 0x400 | 0x2000   # active process, process memory,
    info.BasicLimitInformation.ActiveProcessLimit = 1                       # die on crash, kill on close
    info.ProcessMemoryLimit = MEMORY_LIMIT
    if not _k32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)):
        _k32.CloseHandle(job)
        raise OSError(ctypes.get_last_error(), "SetInformationJobObject failed")
    return job


def _peak_mb(job: int) -> int:
    info = _ExtendedLimits()
    if _k32.QueryInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info), None):
        return int(info.PeakProcessMemoryUsed / 2**20)
    return 0


# ---- helpers ------------------------------------------------------------------------------------
def _clean_env(run: Path) -> dict:
    sysroot = os.environ.get("SystemRoot", r"C:\Windows")
    tmp = run / "tmp"
    tmp.mkdir(exist_ok=True)
    return {
        "SystemRoot": sysroot, "SYSTEMDRIVE": os.environ.get("SYSTEMDRIVE", "C:"),
        "PATH": str(Path(sysroot) / "System32"), "TEMP": str(tmp), "TMP": str(tmp),
        "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1", "OPENBLAS_NUM_THREADS": "2",
        "OMP_NUM_THREADS": "2", "MPLBACKEND": "Agg", "NUMBA_DISABLE_JIT": "1",
        # Windows needs these to start a process in an AppContainer (it sets up the container's own
        # folder from them); the code still can't open anything there that wasn't granted.
        **{k: os.environ[k] for k in ("USERPROFILE", "LOCALAPPDATA", "APPDATA", "HOMEDRIVE", "HOMEPATH",
                                      "USERNAME", "ProgramData", "ALLUSERSPROFILE", "windir") if os.environ.get(k)},
    }


def _cleanup_old() -> None:
    # a run stopped while the chart library was writing its cache can leave a lock file behind
    for lock in (CR / "cache").rglob("*.matplotlib-lock"):
        try:
            if time.time() - lock.stat().st_mtime > 180:
                lock.unlink()
        except OSError:
            pass
    if not RUNS.is_dir():
        return
    cutoff = time.time() - KEEP_DAYS * 86400
    for d in RUNS.iterdir():
        try:
            if d.is_dir() and d.stat().st_mtime < cutoff:
                shutil.rmtree(d, ignore_errors=True)
        except OSError:
            pass


def _trim(text: str, limit: int = MAX_OUT) -> str:
    text = text.replace("\r\n", "\n")
    if len(text) <= limit:
        return text
    return text[: limit // 2] + f"\n... ({len(text) - limit} characters cut) ...\n" + text[-limit // 2:]


def _ensure_container() -> None:
    """One-time: give the AppContainer read access to Python and the runner, write access to its runs."""
    import appcontainer

    _, sid = appcontainer.container_sid()
    marker = CR / ".container-ready"
    if marker.exists() and marker.read_text(encoding="utf-8").strip() == sid:
        return
    RUNS.mkdir(parents=True, exist_ok=True)
    (CR / "cache").mkdir(parents=True, exist_ok=True)
    appcontainer.grant(sid, str(PYTHON_REAL.parent))
    appcontainer.grant(sid, str(CR))
    appcontainer.grant(sid, str(RUNS), write=True)
    appcontainer.grant(sid, str(CR / "cache"), write=True)
    marker.write_text(sid, encoding="utf-8")


def ready() -> str | None:
    """None when the runner can be used, else why not."""
    if not (VENV / "Lib" / "site-packages" / "pandas").is_dir():
        return "The code runner's libraries aren't installed (code-runner\\.venv)."
    if not PYTHON.exists() or not LAUNCHER.exists():
        return "The code runner's files are missing."
    return None


def allowed_roots(desktop: Path | None = None) -> list[Path]:
    """The user's own folders Jarvis may read (2026-12-06, "All my files"): [security] allowed_dirs
    in ~/.openjarvis/config.toml (user-profile folders + D:). Falls back to the Desktop."""
    try:
        import tomllib
        cfg = tomllib.loads((Path.home() / ".openjarvis" / "config.toml").read_text(encoding="utf-8"))
        dirs = [Path(d).resolve() for d in cfg.get("security", {}).get("allowed_dirs", []) if d]
        if dirs:
            return dirs
    except Exception:  # noqa: BLE001
        pass
    return [desktop.resolve()] if desktop else []


def is_allowed(p: Path, desktop: Path | None = None) -> bool:
    return any(p == r or p.is_relative_to(r) for r in allowed_roots(desktop))


def run(code: str, desktop: Path, files: list[str] | None = None, stdin: str = "", timeout: float = 30) -> dict:
    """Run Python code safely. `files`: Desktop files to copy in (by path or name). Returns a dict.
    Smart App Control sometimes refuses a library file for a moment (seen with spaCy and Pillow
    here): then the run is tried once more after a short pause."""
    r = _run_once(code, desktop, files, stdin, timeout)
    if "Application Control policy has blocked" in r.get("stderr", ""):
        time.sleep(3)
        r = _run_once(code, desktop, files, stdin, timeout)
    return r


def _run_once(code: str, desktop: Path, files: list[str] | None, stdin: str, timeout: float) -> dict:
    problem = ready()
    if problem:
        return {"ok": False, "error": problem}
    code = (code or "").strip()
    if not code:
        return {"ok": False, "error": "No code to run."}
    if len(code) > 40_000:
        return {"ok": False, "error": "That code is too long to run here (over 40,000 characters)."}
    timeout = max(3.0, min(120.0, float(timeout or 30)))
    # the chart library builds its font list the first time (about half a minute here): allow for it
    if "matplotlib" in code and not list((CR / "cache" / "matplotlib").glob("fontlist-*.json")):
        timeout = max(timeout, 120.0)
    _cleanup_old()

    run_id = f"run-{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"
    folder = RUNS / run_id
    folder.mkdir(parents=True)
    (folder / "main.py").write_text(code, encoding="utf-8")

    copied, refused = [], []
    desk = desktop.resolve()
    for f in files or []:
        p = Path(str(f).strip().strip('"'))
        if not p.is_absolute():
            p = desk / p
        try:
            p = p.resolve()
            if not is_allowed(p, desk):               # the user's own folders only (was: Desktop)
                raise ValueError(p)
        except (OSError, ValueError):
            refused.append(str(f))
            continue
        if p.is_file() and p.stat().st_size <= 200 * 2**20:
            shutil.copy2(p, folder / p.name)
            copied.append(p.name)
        else:
            refused.append(str(f))
    before = {q.name: q.stat().st_mtime for q in folder.iterdir() if q.is_file()}

    job = _make_job()
    t0 = time.time()
    try:
        import appcontainer

        _ensure_container()
        code_, out, err, timed_out = appcontainer.run(
            [str(PYTHON_REAL), "-I", "-X", "utf8", str(LAUNCHER), str(VENV), str(folder), "main.py"],
            str(folder), _clean_env(folder), (stdin or "").encode("utf-8"), timeout, job)
        peak = _peak_mb(job)
    except OSError as exc:
        return {"ok": False, "error": f"The code runner's safe box didn't start: {exc}"}
    finally:
        _k32.CloseHandle(job)

    class _P:   # what the rest expects
        returncode = code_
    proc = _P()
    took = time.time() - t0

    outputs = []
    for q in sorted(folder.iterdir()):
        if q.is_file() and q.name != "main.py" and before.get(q.name) != q.stat().st_mtime:
            outputs.append(q.name)
    saved_to = None
    if outputs:
        saved_to = desktop / "Jarvis code" / run_id
        saved_to.mkdir(parents=True, exist_ok=True)
        for name in outputs:
            shutil.copy2(folder / name, saved_to / name)

    stdout = _trim(out.decode("utf-8", "replace"))
    stderr = _trim(err.decode("utf-8", "replace"), 6000)
    return {
        "ok": proc.returncode == 0 and not timed_out, "exit_code": proc.returncode, "timed_out": timed_out,
        "seconds": round(took, 2), "peak_mb": peak, "stdout": stdout, "stderr": stderr, "run": run_id,
        "inputs": copied, "refused": refused, "outputs": outputs,
        "images": [n for n in outputs if Path(n).suffix.lower() in IMAGE_EXT],
        "saved_to": str(saved_to) if saved_to else None,
        "memory_hit": peak >= MEMORY_LIMIT / 2**20 * 0.97,
    }


_RUN_RE = re.compile(r"^run-\d{8}-\d{6}-[0-9a-f]{6}$")


def file_for(run_id: str, name: str) -> Path | None:
    """The served path of a run's output (charts in the chat), or None if it isn't one."""
    if not _RUN_RE.match(run_id or "") or not name or "/" in name or "\\" in name or name.startswith("."):
        return None
    p = (RUNS / run_id / name)
    try:
        p.resolve().relative_to(RUNS.resolve())
    except (OSError, ValueError):
        return None
    return p if p.is_file() and p.name != "main.py" else None
