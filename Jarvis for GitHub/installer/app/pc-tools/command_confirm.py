"""The "Run this command?" window of developer mode (2026-12-24).

Usage: pythonw -I command_confirm.py <request.json>   request: {"title", "command", "folder", "why"}
Exit code 0 = the user clicked Run, 4 = the second button ("also", e.g. "Allow this whole job"). Anything else (Cancel, Esc, closing it, 2 minutes without an answer) = no.
Enter does NOT approve, so typing in another app when the window pops up can't start a command.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TIMEOUT_S = 120
BG, PANEL, EDGE = "#05080d", "#0b1220", "#1d3a5c"
ACCENT, TEXT, MUTED, DANGER = "#4cc3ff", "#e6f1ff", "#8aa4c0", "#ff5c6c"
RISKY = (
    (r"\b(del|erase|rd|rmdir|rm|remove-item|clean -\w*f|reset --hard)\b", "It can delete files or throw away changes."),
    (r"\b(format|diskpart|bcdedit|reg|regedit|schtasks|netsh|sc|icacls|takeown|set-executionpolicy)\b", "It changes Windows itself."),
    (r"\b(shutdown|restart-computer|taskkill|stop-process)\b", "It can close programs or turn the PC off."),
    (r"(iex|invoke-expression|curl|wget|invoke-webrequest|iwr)\b", "It downloads something from the internet."),
    (r"\b(npm|npx|pip|pip3|uv|winget|choco|cargo) +(install|i|add|ci|exec|run|-y)\b|\bnpx\b", "It installs or runs other people's code."),
    (r"\bpush\b", "It sends your code to the internet (GitHub)."),
)


def warnings(command: str) -> list[str]:
    return [why for pat, why in RISKY if re.search(pat, command, re.I)]


def main() -> int:
    req = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    import tkinter as tk

    answer = {"ok": False, "also": False, "left": int(req.get("seconds") or TIMEOUT_S)}
    root = tk.Tk()
    root.title("Jarvis - " + str(req.get("title") or "run this command?"))
    root.configure(bg=BG)
    root.attributes("-topmost", True)
    root.resizable(False, False)
    try:
        root.iconbitmap(str(ROOT / "jarvis-round.ico"))
    except Exception:  # noqa: BLE001
        pass
    f = tk.Frame(root, bg=PANEL, highlightbackground=EDGE, highlightthickness=1, padx=18, pady=16)
    f.pack(padx=12, pady=12)

    def label(text: str, color: str = TEXT, size: int = 10, bold: bool = False, pady=(0, 6)) -> None:
        tk.Label(f, text=text, fg=color, bg=PANEL, font=("Segoe UI", size, "bold" if bold else "normal"), wraplength=520,
                 justify="left").pack(anchor="w", pady=pady)

    label(str(req.get("title") or "Run this command?"), ACCENT, 13, True)
    if req.get("why"):
        label("Jarvis says: " + str(req["why"])[:300])
    command = str(req["command"])
    box = tk.Text(f, width=66, height=min(12, max(2, command.count("\n") + 1 + len(command) // 66)), bg="#0f1a2e", fg=TEXT, relief="flat",
                  font=("Consolas", 10), padx=10, pady=8, wrap="char")
    box.insert("1.0", command)
    box.configure(state="disabled")
    box.pack(fill="x", pady=(2, 8))
    if req.get("folder"):
        label("In folder: " + str(req["folder"]), MUTED, 9)
    if req.get("also_note"):
        label(str(req["also_note"]), MUTED, 9)
    for w in [] if req.get("note") else warnings(command):       # "note": not a command but a button on the screen (screen_operator.py)
        label("⚠ " + w, DANGER, 10, True, (0, 2))
    left = tk.Label(f, text="", fg=MUTED, bg=PANEL, font=("Segoe UI", 9))
    left.pack(anchor="w", pady=(6, 0))
    row = tk.Frame(f, bg=PANEL)
    row.pack(fill="x", pady=(12, 0))

    def done(ok: bool) -> None:
        answer["ok"] = ok
        root.destroy()

    cancel = tk.Button(row, text=str(req.get("cancel") or "Cancel"), command=lambda: done(False), bg="#1a2740", fg=TEXT, relief="flat", padx=16, pady=6)
    cancel.pack(side="right")
    tk.Button(row, text=str(req.get("button") or "Run"), command=lambda: done(True), bg=ACCENT, fg="#04121f", relief="flat", padx=20, pady=6,
              takefocus=0, font=("Segoe UI", 10, "bold")).pack(side="right", padx=(0, 10))
    if req.get("also"):
        def whole() -> None:
            answer["also"] = True
            root.destroy()
        tk.Button(row, text=str(req["also"]), command=whole, bg="#17406a", fg=TEXT, relief="flat", padx=14, pady=6, takefocus=0).pack(side="right", padx=(0, 10))
    root.bind("<Escape>", lambda _e: done(False))
    root.protocol("WM_DELETE_WINDOW", lambda: done(False))
    cancel.focus_set()

    def tick() -> None:
        if answer["left"] <= 0:
            return done(False)
        left.configure(text=f"{req.get('note') or 'Nothing runs unless you click.'} Closes by itself in {answer['left']} s.")
        answer["left"] -= 1
        root.after(1000, tick)

    root.update_idletasks()
    w, h = root.winfo_reqwidth(), root.winfo_reqheight()
    root.geometry(f"+{(root.winfo_screenwidth() - w) // 2}+{max(20, (root.winfo_screenheight() - h) // 3)}")
    tick()
    root.mainloop()
    return 0 if answer["ok"] else 4 if answer["also"] else 3


if __name__ == "__main__":
    sys.exit(main())
