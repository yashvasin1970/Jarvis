"""The "tidy my files?" window (2026-12-06).

Started by the tidy_files tool with data/tidy-plan.json: {"title", "ops": [{"op": "move", "src", "dst"} |
{"op": "recycle", "src", "why"}]}. Shows every change; nothing happens unless the user clicks Apply.
Moves are logged in data/tidy-log.json (so "undo" can move them back); "recycle" sends a file to the
Recycle Bin (restorable). Cancel, Esc, closing the window or 3 minutes = nothing changes.

Usage: pythonw -I plan_confirm.py <plan.json>
"""

from __future__ import annotations

import ctypes
import json
import shutil
import sys
import uuid
from ctypes import wintypes
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOG = ROOT / "data" / "tidy-log.json"
TIMEOUT_S = 180
BG, PANEL, EDGE = "#05080d", "#0b1220", "#1d3a5c"
ACCENT, TEXT, MUTED, DANGER = "#4cc3ff", "#e6f1ff", "#8aa4c0", "#ff5c6c"


class SHFILEOPSTRUCTW(ctypes.Structure):
    _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT), ("pFrom", wintypes.LPCWSTR),
                ("pTo", wintypes.LPCWSTR), ("fFlags", ctypes.c_ushort), ("fAnyOperationsAborted", wintypes.BOOL),
                ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", wintypes.LPCWSTR)]


def recycle(path: str) -> bool:
    """To the Recycle Bin (FO_DELETE + FOF_ALLOWUNDO), no prompts."""
    op = SHFILEOPSTRUCTW(None, 3, path + "\0\0", None, 0x0040 | 0x0010 | 0x0004 | 0x0400, False, None, None)
    return ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op)) == 0 and not Path(path).exists()


def unique(dst: Path) -> Path:
    if not dst.exists():
        return dst
    for i in range(2, 1000):
        c = dst.with_name(f"{dst.stem} ({i}){dst.suffix}")
        if not c.exists():
            return c
    return dst.with_name(f"{dst.stem} {uuid.uuid4().hex[:6]}{dst.suffix}")


def allowed_roots() -> list[Path]:
    import tomllib
    cfg = tomllib.loads((Path.home() / ".openjarvis" / "config.toml").read_text(encoding="utf-8"))
    return [Path(d).resolve() for d in cfg.get("security", {}).get("allowed_dirs", []) if d]


def inside(p: Path, roots: list[Path]) -> bool:
    p = p.resolve()
    return any(p == r or p.is_relative_to(r) for r in roots)


def run(plan: dict) -> str:
    moved, recycled, failed = [], [], 0
    roots = allowed_roots()                            # the user's own folders only, checked again here
    for o in plan["ops"]:
        src = Path(o["src"])
        if not src.exists() or not inside(src, roots) or (o["op"] == "move" and not inside(Path(o["dst"]), roots)):
            continue
        try:
            if o["op"] == "move":
                dst = unique(Path(o["dst"]))
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(src), str(dst))
                moved.append({"src": str(src), "dst": str(dst)})
            elif o["op"] == "recycle":
                if recycle(str(src)):
                    recycled.append(str(src))
                else:
                    failed += 1
        except OSError:
            failed += 1
    try:
        log = json.loads(LOG.read_text(encoding="utf-8")) if LOG.exists() else []
    except ValueError:
        log = []
    log.append({"at": datetime.now().isoformat(timespec="seconds"), "title": plan.get("title", ""),
                "moved": moved, "recycled": recycled, "failed": failed})
    LOG.parent.mkdir(parents=True, exist_ok=True)
    LOG.write_text(json.dumps(log[-30:], indent=1, ensure_ascii=False), encoding="utf-8")
    parts = []
    if moved:
        parts.append(f"{len(moved)} files sorted")
    if recycled:
        parts.append(f"{len(recycled)} sent to the Recycle Bin")
    if failed:
        parts.append(f"{failed} couldn't be done (in use?)")
    return "Done ✓ " + ", ".join(parts or ["nothing needed doing"]) + "."


def show(plan: dict) -> None:
    import tkinter as tk
    import tkinter.font as tkfont

    root = tk.Tk()
    root.title("Jarvis - tidy files?")
    root.configure(bg=BG)
    root.attributes("-topmost", True)
    try:
        root.iconbitmap(str(ROOT / "jarvis-round.ico"))
    except Exception:  # noqa: BLE001
        pass
    big = tkfont.Font(family="Segoe UI", size=12, weight="bold")
    body = tkfont.Font(family="Segoe UI", size=10)
    small = tkfont.Font(family="Segoe UI", size=9)
    frame = tk.Frame(root, bg=PANEL, highlightbackground=EDGE, highlightthickness=1, padx=16, pady=14)
    frame.pack(padx=12, pady=12, fill="both", expand=True)
    tk.Label(frame, text=plan.get("title", "Tidy files?"), font=big, fg=ACCENT, bg=PANEL).pack(anchor="w")
    tk.Label(frame, text="Every change is listed below. Moved files can be moved back ('undo the tidy-up'); "
             "removed files go to the Recycle Bin.", font=small, fg=MUTED, bg=PANEL, wraplength=560,
             justify="left").pack(anchor="w", pady=(4, 8))
    box = tk.Frame(frame, bg=PANEL)
    box.pack(fill="both", expand=True)
    txt = tk.Text(box, width=78, height=16, bg="#0f1a2e", fg=TEXT, font=body, relief="flat", wrap="none")
    sb = tk.Scrollbar(box, command=txt.yview)
    txt.configure(yscrollcommand=sb.set)
    sb.pack(side="right", fill="y")
    txt.pack(side="left", fill="both", expand=True)
    for o in plan["ops"]:
        if o["op"] == "move":
            txt.insert("end", f"→ {Path(o['dst']).parent.name}:  {Path(o['src']).name}\n")
        else:
            txt.insert("end", f"🗑 {o['src']}   ({o.get('why', '')})\n")
    txt.configure(state="disabled")
    status = tk.Label(frame, text="Nothing changes unless you click Apply.", font=small, fg=MUTED, bg=PANEL)
    status.pack(anchor="w", pady=(8, 0))
    row = tk.Frame(frame, bg=PANEL)
    row.pack(fill="x", pady=(10, 0))
    state = {"done": False, "left": TIMEOUT_S}

    def finish(result: str) -> None:
        if state["done"]:
            return
        state["done"] = True
        if result == "cancel":
            root.destroy()
            return
        apply_btn.config(state="disabled")
        cancel_btn.config(state="disabled")
        status.config(text="Working…", fg=ACCENT)
        root.update()
        try:
            out = run(plan)
        except Exception as exc:  # noqa: BLE001
            out = f"Stopped: {exc}"
        status.config(text=out, fg=ACCENT if out.startswith("Done") else DANGER)
        root.after(5000, root.destroy)

    def tick() -> None:
        if state["done"]:
            return
        state["left"] -= 1
        if state["left"] <= 0:
            root.destroy()
            return
        cancel_btn.config(text=f"Cancel ({state['left']})" if state["left"] <= 30 else "Cancel")
        root.after(1000, tick)

    apply_btn = tk.Button(row, text="Apply", font=big, fg=BG, bg=ACCENT, activebackground="#7dd6ff", relief="flat",
                          padx=22, pady=4, cursor="hand2", command=lambda: finish("apply"))
    cancel_btn = tk.Button(row, text="Cancel", font=body, fg=TEXT, bg="#18243a", activebackground="#22324f",
                           relief="flat", padx=16, pady=4, cursor="hand2", command=lambda: finish("cancel"))
    cancel_btn.pack(side="right")
    apply_btn.pack(side="right", padx=(0, 10))
    root.bind("<Escape>", lambda e: finish("cancel"))
    root.protocol("WM_DELETE_WINDOW", lambda: finish("cancel"))
    root.update_idletasks()
    w, h = root.winfo_width(), root.winfo_height()
    root.geometry(f"+{(root.winfo_screenwidth() - w) // 2}+{(root.winfo_screenheight() - h) // 4}")
    root.after(1000, tick)
    root.lift()
    root.focus_force()
    cancel_btn.focus_set()
    root.mainloop()


def main() -> None:
    plan = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    if "--run" in sys.argv:            # used by tests only: apply without the window
        print(run(plan))
        return
    show(plan)


if __name__ == "__main__":
    main()
