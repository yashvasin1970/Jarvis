"""The window of Jarvis's own terminal (2026-12-31). It only shows what he runs; the commands themselves are run by
src/openjarvis/tools/jarvis_terminal.py, which sends one JSON line per event to this program.

  in :  {"t": "cmd", "n", "text", "folder"}   {"t": "out", "n", "text"}   {"t": "end", "n", "code", "why", "busy"}
  out:  "stop" when the user presses Stop; closing the window ends this program, and with it what is running.
It never takes the keyboard away from the program the user is typing in.
"""

from __future__ import annotations

import ctypes
import json
import queue
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BG, PANEL, EDGE = "#05080d", "#0b1220", "#1d3a5c"
ACCENT, TEXT, MUTED, DANGER, GOOD = "#4cc3ff", "#d5e4f5", "#8aa4c0", "#ff5c6c", "#5fd39a"
IDLE_CLOSE_S, MOST_LINES = 900, 4000


def main() -> int:
    import tkinter as tk

    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Jarvis.Terminal")
    except Exception:  # noqa: BLE001
        pass
    events: queue.Queue = queue.Queue()

    def read() -> None:
        for line in sys.stdin.buffer:
            try:
                events.put(json.loads(line))
            except ValueError:
                continue
        events.put(None)                                     # Jarvis has gone

    threading.Thread(target=read, daemon=True).start()
    root = tk.Tk()
    root.withdraw()
    root.title("Jarvis's terminal")
    root.configure(bg=BG)
    try:
        root.iconbitmap(str(ROOT / "jarvis-round.ico"))
    except Exception:  # noqa: BLE001
        pass
    top = tk.Frame(root, bg=PANEL, highlightbackground=EDGE, highlightthickness=1)
    top.pack(fill="x")
    state = tk.Label(top, text="Ready", fg=ACCENT, bg=PANEL, font=("Segoe UI", 10, "bold"), anchor="w", padx=12, pady=8)
    state.pack(side="left", fill="x", expand=True)

    def stop() -> None:
        try:
            sys.stdout.write("stop\n")
            sys.stdout.flush()
        except (OSError, AttributeError):
            pass
    button = tk.Button(top, text="Stop", command=stop, bg="#1a2740", fg=TEXT, activebackground="#24375a", activeforeground=TEXT, relief="flat", padx=16, pady=3,
                       disabledforeground="#4a5b70", state="disabled", takefocus=0)
    button.pack(side="right", padx=8, pady=6)
    foot = tk.Label(root, text="Jarvis works here. Closing this window stops what is running.", fg=MUTED, bg=BG, font=("Segoe UI", 9), anchor="w", padx=12, pady=5)
    foot.pack(side="bottom", fill="x")
    bar = tk.Scrollbar(root)
    bar.pack(side="right", fill="y")
    box = tk.Text(root, bg=BG, fg=TEXT, insertbackground=BG, relief="flat", font=("Consolas", 10), padx=12, pady=8, wrap="char", width=96, height=26,
                  yscrollcommand=bar.set, state="disabled", selectbackground="#24507a")
    box.pack(fill="both", expand=True)
    bar.configure(command=box.yview)
    for tag, colour in (("folder", MUTED), ("cmd", ACCENT), ("good", GOOD), ("bad", DANGER)):
        box.tag_configure(tag, foreground=colour)
    box.tag_configure("cmd", font=("Consolas", 10, "bold"))
    now = {"running": {}, "last": time.time(), "shown": False, "back": False}

    def write(text: str, tag: str = "") -> None:
        follow = box.yview()[1] > 0.98                       # the user may be reading further up
        box.configure(state="normal")
        for i, part in enumerate(text.split("\r")):          # a progress line rewrites itself
            now["back"] = now["back"] or i > 0
            if part:
                if now["back"] and not part.startswith("\n"):
                    box.delete("end-1c linestart", "end-1c")
                now["back"] = False
                box.insert("end", part, tag)
        extra = int(box.index("end-1c").split(".")[0]) - MOST_LINES
        if extra > 0:
            box.delete("1.0", f"{extra}.0")
        box.configure(state="disabled")
        if follow:
            box.see("end")

    def show() -> None:
        """On the screen, lower right, without taking the keyboard."""
        root.update_idletasks()
        w, h = min(root.winfo_reqwidth(), root.winfo_screenwidth() - 80), min(root.winfo_reqheight(), root.winfo_screenheight() - 160)
        root.geometry(f"{w}x{h}+{root.winfo_screenwidth() - w - 30}+{root.winfo_screenheight() - h - 100}")
        hwnd = None
        if sys.platform == "win32":
            u = ctypes.windll.user32
            u.GetParent.restype = ctypes.c_void_p
            front = u.GetForegroundWindow()
            root.attributes("-alpha", 0.0)
            root.deiconify()
            root.update()
            hwnd = u.GetParent(ctypes.c_void_p(root.winfo_id()))
            if front and hwnd and u.GetForegroundWindow() != front:
                u.SetForegroundWindow(ctypes.c_void_p(front))
            root.attributes("-alpha", 1.0)
        else:
            root.deiconify()
        now["shown"] = True

    def take() -> None:
        try:
            while True:
                e = events.get_nowait()
                if e is None:
                    return root.destroy()
                now["last"] = time.time()
                kind, n = e.get("t"), e.get("n")
                if kind == "cmd":
                    if not now["shown"]:
                        show()
                    if box.index("end-1c") != "1.0":
                        write("\n" if box.get("end-2c") == "\n" else "\n\n")
                    write(f"{e.get('folder', '')}> ", "folder")
                    write(str(e.get("text", "")) + "\n", "cmd")
                    now["running"][n] = time.time()
                elif kind == "out":
                    write(str(e.get("text", "")))
                elif kind == "end":
                    took = time.time() - now["running"].pop(n, time.time())
                    if box.get("end-2c") != "\n":
                        write("\n")
                    good = e.get("code") == 0
                    write(f"{e['why']}\n" if e.get("why") else f"Done in {took:.1f} s\n" if good else f"Ended with error {e.get('code')} after {took:.1f} s\n", "good" if good else "bad")
        except queue.Empty:
            pass
        busy = now["running"]
        state.configure(text=f"Working, {time.time() - min(busy.values()):.0f} s" + (f" ({len(busy)} at once)" if len(busy) > 1 else "") if busy else "Ready")
        button.configure(state="normal" if busy else "disabled")
        if not busy and time.time() - now["last"] > IDLE_CLOSE_S:
            return root.destroy()
        root.after(120, take)

    take()
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
