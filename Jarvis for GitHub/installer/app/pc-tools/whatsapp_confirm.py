"""The "Send this WhatsApp message?" window (2026-11-30).

Started by pc-tools' send_whatsapp tool with a small JSON file: {"name", "number", "text"}.
Nothing is sent unless the user clicks Send (or presses Ctrl+Enter) here. Then WhatsApp Desktop
opens that exact chat with the text filled in (whatsapp://send?phone=...&text=...), and once
WhatsApp is the window in front, Enter is pressed for the user. If WhatsApp doesn't come to the
front in time, nothing is pressed: the message waits in WhatsApp for the user to send it.
Cancel, Esc, closing the window or 2 minutes without an answer = nothing is sent.

Usage: pythonw -I whatsapp_confirm.py <request.json>   (--self-test: check the helpers, no window)
"""

from __future__ import annotations

import ctypes
import json
import os
import sys
import time
import urllib.parse
from ctypes import wintypes
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOG = ROOT / "logs" / "whatsapp.log"
TIMEOUT_S = 120

BG, PANEL, EDGE = "#05080d", "#0b1220", "#1d3a5c"
ACCENT, TEXT, MUTED, DANGER = "#4cc3ff", "#e6f1ff", "#8aa4c0", "#ff5c6c"

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)


def log(msg: str) -> None:
    try:
        LOG.parent.mkdir(exist_ok=True)
        with LOG.open("a", encoding="utf-8") as f:
            f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} {msg}\n")
    except OSError:
        pass


def wa_link(number: str, text: str) -> str:
    return "whatsapp://send?" + urllib.parse.urlencode({"phone": number.lstrip("+"), "text": text},
                                                       quote_via=urllib.parse.quote)


def foreground_exe() -> str:
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return ""
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    h = kernel32.OpenProcess(0x1000, False, pid.value)          # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(1024)
        if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return os.path.basename(buf.value)
        return ""
    finally:
        kernel32.CloseHandle(h)


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class INPUT(ctypes.Structure):
    class _U(ctypes.Union):
        _fields_ = [("ki", KEYBDINPUT), ("pad", ctypes.c_byte * 32)]
    _anonymous_ = ("u",)
    _fields_ = [("type", wintypes.DWORD), ("u", _U)]


def press_enter() -> None:
    inputs = (INPUT * 2)()
    for i, flags in enumerate((0, 0x0002)):                     # key down, KEYEVENTF_KEYUP
        inputs[i].type = 1                                      # INPUT_KEYBOARD
        inputs[i].ki = KEYBDINPUT(0x0D, 0, flags, 0, 0)
    user32.SendInput(2, inputs, ctypes.sizeof(INPUT))


def deliver(name: str, number: str, text: str) -> str:
    """Open the chat with the text, then press Enter once WhatsApp is in front. Returns a status."""
    os.startfile(wa_link(number, text))  # noqa: S606 - our own whatsapp: link
    end = time.time() + 12
    while time.time() < end:
        if foreground_exe().lower().startswith("whatsapp"):
            time.sleep(2.0)                                     # let the chat and the text load
            if foreground_exe().lower().startswith("whatsapp"):
                press_enter()
                log(f"sent to {name} ({number[:-4]}****), {len(text)} chars")
                return "sent"
        time.sleep(0.25)
    log(f"opened for {name} but WhatsApp didn't come to the front; left for the user to send")
    return "opened"


def show(req: dict) -> None:
    import tkinter as tk
    import tkinter.font as tkfont

    name, number, text = req["name"], req["number"], req["text"]
    root = tk.Tk()
    root.title("Jarvis - send WhatsApp message?")
    root.configure(bg=BG)
    root.attributes("-topmost", True)
    root.resizable(False, False)
    try:
        root.iconbitmap(str(ROOT / "jarvis-round.ico"))
    except Exception:  # noqa: BLE001
        pass
    big = tkfont.Font(family="Segoe UI", size=12, weight="bold")
    body = tkfont.Font(family="Segoe UI", size=11)
    small = tkfont.Font(family="Segoe UI", size=9)

    frame = tk.Frame(root, bg=PANEL, highlightbackground=EDGE, highlightthickness=1, padx=18, pady=16)
    frame.pack(padx=12, pady=12)
    tk.Label(frame, text="Send this WhatsApp message?", font=big, fg=ACCENT, bg=PANEL).pack(anchor="w")
    shown_number = number if number.startswith("+") else "+" + number
    tk.Label(frame, text=f"To: {name}   ({shown_number})", font=body, fg=TEXT, bg=PANEL).pack(anchor="w", pady=(10, 4))
    msg = tk.Label(frame, text=text, font=body, fg=TEXT, bg="#0f1a2e", justify="left", wraplength=380,
                   padx=10, pady=8, anchor="w")
    msg.pack(fill="x", pady=(0, 10))
    status = tk.Label(frame, text="Nothing is sent unless you click Send.", font=small, fg=MUTED, bg=PANEL)
    status.pack(anchor="w")
    row = tk.Frame(frame, bg=PANEL)
    row.pack(fill="x", pady=(12, 0))
    state = {"done": False, "left": TIMEOUT_S}

    def finish(result: str) -> None:
        if state["done"]:
            return
        state["done"] = True
        if result == "cancel":
            log(f"cancelled by the user ({name})")
            root.destroy()
            return
        send_btn.config(state="disabled")
        cancel_btn.config(state="disabled")
        status.config(text="Opening WhatsApp…", fg=ACCENT)
        root.attributes("-topmost", False)
        root.withdraw()                                          # let WhatsApp take the front
        root.update()
        outcome = deliver(name, number, text)
        root.deiconify()
        root.attributes("-topmost", True)
        status.config(text=("Sent ✓" if outcome == "sent"
                            else "It's open in WhatsApp - press Enter there to send it."),
                      fg=ACCENT if outcome == "sent" else DANGER)
        root.after(3500, root.destroy)

    def tick() -> None:
        if state["done"]:
            return
        state["left"] -= 1
        if state["left"] <= 0:
            log(f"no answer in {TIMEOUT_S} s; not sent ({name})")
            root.destroy()
            return
        cancel_btn.config(text=f"Cancel ({state['left']})" if state["left"] <= 30 else "Cancel")
        root.after(1000, tick)

    send_btn = tk.Button(row, text="Send", font=big, fg=BG, bg=ACCENT, activebackground="#7dd6ff",
                         relief="flat", padx=22, pady=4, cursor="hand2", command=lambda: finish("send"))
    cancel_btn = tk.Button(row, text="Cancel", font=body, fg=TEXT, bg="#18243a", activebackground="#22324f",
                           relief="flat", padx=16, pady=4, cursor="hand2", command=lambda: finish("cancel"))
    cancel_btn.pack(side="right")
    send_btn.pack(side="right", padx=(0, 10))
    root.bind("<Escape>", lambda e: finish("cancel"))
    root.bind("<Control-Return>", lambda e: finish("send"))
    root.protocol("WM_DELETE_WINDOW", lambda: finish("cancel"))
    root.update_idletasks()
    w, h = root.winfo_width(), root.winfo_height()
    root.geometry(f"+{(root.winfo_screenwidth() - w) // 2}+{(root.winfo_screenheight() - h) // 3}")
    root.after(1000, tick)
    root.lift()
    root.focus_force()
    cancel_btn.focus_set()                                      # Enter/Space alone never sends
    root.mainloop()


def main() -> None:
    if "--self-test" in sys.argv:
        print(wa_link("+919876543210", "Running late, be there in 10 & sorry!"))
        print("foreground:", foreground_exe() or "(none)")
        return
    path = Path(sys.argv[1])
    try:
        req = json.loads(path.read_text(encoding="utf-8"))
    finally:
        try:
            path.unlink()
        except OSError:
            pass
    if "--auto" in sys.argv[2:]:                 # 2026-12-23: the user lets Jarvis send these himself
        log(f"sending on Jarvis's own decision to {req.get('name')}")
        deliver(req["name"], req["number"], req["text"])
        return
    log(f"asking the user about a message to {req.get('name')}")
    show(req)


if __name__ == "__main__":
    main()
