"""Jarvis's code runner - the guarded side (2026-11-29, the user's choice from "what should we add to
make it like other ai models": a code & data runner like ChatGPT's data analysis).

Started by image-tools/code_runner.py as:
    python.exe -I -X utf8 launcher.py <code-runner .venv> <run folder> main.py
inside a Windows job object (one process only, memory and time limits, killed when the run ends).
Before the code starts, an audit hook blocks what it must never do:
  - start programs, use the network, the registry, or load DLLs from outside its own libraries;
  - read or list files outside the run folder (your Desktop files are copied in), and write, rename
    or delete outside it.
Blocked actions raise PermissionError, so libraries that try something optional just carry on.
This is a safety net for code written by Jarvis, together with the job object's limits.
"""

import os
import sys

VENV, RUN, MAIN = sys.argv[1], os.path.realpath(sys.argv[2]), sys.argv[3]
CODE_RUNNER = os.path.dirname(os.path.realpath(VENV))
CACHE = os.path.join(CODE_RUNNER, "cache")
SITE = os.path.join(os.path.realpath(VENV), "Lib", "site-packages")

import site  # noqa: E402

site.addsitedir(SITE)
sys.dont_write_bytecode = True        # the libraries' folder is read-only for the code
os.environ["MPLBACKEND"] = "Agg"
os.environ["MPLCONFIGDIR"] = os.path.join(CACHE, "matplotlib")
os.makedirs(os.environ["MPLCONFIGDIR"], exist_ok=True)

_norm = os.path.normcase
FONTS = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "Fonts")
READ_OK = [_norm(p) for p in (RUN, os.path.realpath(sys.prefix), os.path.realpath(sys.base_prefix),
                              os.path.realpath(VENV), CACHE, FONTS)]
WRITE_OK = [_norm(p) for p in (RUN, CACHE)]
DLL_OK = [_norm(p) for p in (os.path.realpath(sys.base_prefix), os.path.realpath(VENV))]

BLOCKED = ("subprocess.", "os.system", "os.exec", "os.spawn", "os.posix_spawn", "os.startfile", "os.kill",
           "_winapi.", "socket.", "webbrowser.", "urllib.", "http.client.", "ftplib.",
           "smtplib.", "imaplib.", "poplib.", "telnetlib.", "nntplib.", "sys.addaudithook", "pty.",
           "msvcrt.", "_ctypes.", "ctypes.call_function", "ctypes.set_errno", "ctypes.addressof",
           "ctypes.string_at", "ctypes.wstring_at", "ctypes.cdata")
PATH_WRITE = ("os.remove", "os.unlink", "os.rmdir", "os.rename", "os.replace", "os.mkdir", "os.chmod",
              "os.link", "os.symlink", "os.truncate", "shutil.rmtree", "shutil.move", "shutil.copyfile",
              "shutil.copytree", "shutil.make_archive", "os.utime")
# Registry: reading the machine-wide part is fine (pandas' dateutil reads the time zones there at
# import); your own part (HKEY_CURRENT_USER, HKEY_USERS, HKEY_CLASSES_ROOT) and any change are refused.
REG_PRIVATE = {0x80000000, 0x80000001, 0x80000003}
REG_WRITE = ("winreg.CreateKey", "winreg.DeleteKey", "winreg.DeleteValue", "winreg.SetValue", "winreg.SaveKey",
             "winreg.LoadKey", "winreg.DisableReflectionKey", "winreg.EnableReflectionKey")
PATH_READ = ("os.listdir", "os.scandir", "os.walk", "os.chdir", "shutil.unpack_archive", "glob.glob")


def _inside(path, roots) -> bool:
    try:
        if isinstance(path, int):            # an already-open file descriptor
            return True
        p = _norm(os.path.realpath(os.fsdecode(path)))
    except Exception:  # noqa: BLE001
        return False
    return any(p == r or p.startswith(r + os.sep) for r in roots)


def _deny(what: str) -> None:
    raise PermissionError(f"Not allowed in Jarvis's code runner: {what}")


def _hook(event: str, args) -> None:
    if event == "open":
        path, mode, flags = (list(args) + [None, None, None])[:3]
        if path is None:
            return
        writing = bool((isinstance(mode, str) and any(c in mode for c in "wax+"))
                       or (isinstance(flags, int) and flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND)))
        if not _inside(path, WRITE_OK if writing else READ_OK):
            _deny(f"{'writing' if writing else 'reading'} {path} (only files in this run's folder)")
        return
    if event == "ctypes.dlopen":
        name = args[0] if args else None
        if name is None or not _inside(name, DLL_OK):
            _deny(f"loading {name}")
        return
    if event.startswith("winreg."):
        if event.startswith(REG_WRITE):
            _deny(event)
        if event in ("winreg.ConnectRegistry", "winreg.OpenKey"):
            if event == "winreg.ConnectRegistry" and args and args[0] is not None:
                _deny("another computer's registry")
            key = args[1] if event == "winreg.ConnectRegistry" else (args[0] if args else None)
            try:
                if int(key) & 0xFFFFFFFF in REG_PRIVATE:      # Python passes it as a signed number
                    _deny("your part of the registry")
            except (TypeError, ValueError):
                pass
        return
    if event.startswith(PATH_WRITE):
        for a in args:
            if isinstance(a, (str, bytes, os.PathLike)) and not _inside(a, WRITE_OK):
                _deny(f"{event} on {a}")
        return
    if event.startswith(PATH_READ):
        for a in args[:1]:
            if isinstance(a, (str, bytes, os.PathLike)) and not _inside(a, READ_OK):
                _deny(f"{event} on {a}")
        return
    if event.startswith(BLOCKED):
        _deny(event)


def _save_figures(started: float) -> list[str]:
    """Charts still open at the end are saved as figure-N.png - unless the code saved its own
    picture already (then it would appear twice)."""
    plt = sys.modules.get("matplotlib.pyplot")
    saved = []
    if plt is None:
        return saved
    try:
        own = [n for n in os.listdir(RUN) if n.lower().endswith((".png", ".jpg", ".jpeg", ".svg", ".pdf"))
               and os.path.getmtime(os.path.join(RUN, n)) >= started]
    except OSError:
        own = []
    if own:
        return saved
    for n in plt.get_fignums():
        name = f"figure-{n}.png"
        try:
            plt.figure(n).savefig(name, dpi=110, bbox_inches="tight")
            saved.append(name)
        except Exception:  # noqa: BLE001
            pass
    return saved


def main() -> int:
    os.chdir(RUN)
    with open(MAIN, encoding="utf-8") as f:
        source = f.read()
    code = compile(source, "main.py", "exec")
    import warnings

    warnings.filterwarnings("ignore", message=".*non-interactive.*")   # plt.show() with no window
    sys.argv = ["main.py"]
    # Python's ctypes looks up kernel32 the moment it is imported (and pandas & co import it), so
    # load it before the guard starts. Calling any Windows function through it is still refused
    # (the "ctypes.call_function" event), and other DLLs still can't be loaded.
    import ctypes  # noqa: F401
    sys.addaudithook(_hook)
    status = 0
    import time

    started = time.time() - 1
    try:
        exec(code, {"__name__": "__main__", "__file__": "main.py"})   # noqa: S102 - this is the point
    except SystemExit as e:
        status = e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
    except BaseException as e:  # noqa: BLE001 - show the error like Python would, without our frames
        import traceback

        tb = e.__traceback__.tb_next if e.__traceback__ else None
        traceback.print_exception(type(e), e, tb, file=sys.stderr)
        status = 1
    finally:
        _save_figures(started)
        sys.stdout.flush()
        sys.stderr.flush()
    return status


if __name__ == "__main__":
    os._exit(main())
