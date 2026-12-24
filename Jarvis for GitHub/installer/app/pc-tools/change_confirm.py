"""The "Jarvis wants to change himself" window (2026-12-06).

Started by pc-tools' change_myself tool with a small JSON file: {"id", "item", "new", "undo_of"}.
Nothing changes unless the user clicks Apply (or presses Ctrl+Enter). For a new voice or speed,
"Hear it" plays a sample first. Cancel, Esc, closing the window or 2 minutes = nothing changes.

Usage: pythonw -I change_confirm.py <request.json>
"""

from __future__ import annotations

import io
import json
import sys
import threading
import urllib.request
import wave
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import self_change as sc  # noqa: E402

TIMEOUT_S = 120
BG, PANEL, EDGE = "#05080d", "#0b1220", "#1d3a5c"
ACCENT, TEXT, MUTED, DANGER = "#4cc3ff", "#e6f1ff", "#8aa4c0", "#ff5c6c"
LABELS = {
    "voice": "His voice", "voice_speed": "Speaking speed", "voice_volume": "Voice loudness",
    "voice_polish": "Voice 'AI' finish", "voice_ack": "'One moment, sir' after (seconds)",
    "popup_hotkey": "Ctrl+Shift opens the pop-up", "city": "Home city", "voice_words": "Words to hear right",
    "briefing_time": "Morning gathering time", "personality_add": "New rule for how he behaves",
    "personality_remove": "Remove this rule", "button_add": "New quick button", "button_remove": "Remove quick button",
}


def log(msg: str) -> None:
    try:
        with (sc.LOGS / "self-change.log").open("a", encoding="utf-8") as f:
            f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} {msg}\n")
    except OSError:
        pass


def sample(item: str, value: str) -> bytes:
    voice = value if item == "voice" else sc.current("voice") or "bm_george"
    speed = float(value) if item == "voice_speed" else float(sc.current("voice_speed") or 1.0)
    port = sc.setting("PORT", "8000") or "8000"
    req = urllib.request.Request(f"http://127.0.0.1:{port}/v1/speech/synthesize", method="POST",
                                 data=json.dumps({"text": "Good day, sir. This is how I would sound.",
                                                  "voice_id": voice, "speed": speed}).encode(),
                                 headers={"content-type": "application/json"})
    with urllib.request.urlopen(req, timeout=600) as r:
        return r.read()


def show(req: dict) -> None:
    import tkinter as tk
    import tkinter.font as tkfont
    import winsound

    item, new = req["item"], req["new"]
    old = sc.current(item)
    root = tk.Tk()
    root.title("Jarvis - change himself?")
    root.configure(bg=BG)
    root.attributes("-topmost", True)
    root.resizable(False, False)
    try:
        root.iconbitmap(str(sc.ROOT / "jarvis-round.ico"))
    except Exception:  # noqa: BLE001
        pass
    big = tkfont.Font(family="Segoe UI", size=12, weight="bold")
    body = tkfont.Font(family="Segoe UI", size=11)
    small = tkfont.Font(family="Segoe UI", size=9)

    frame = tk.Frame(root, bg=PANEL, highlightbackground=EDGE, highlightthickness=1, padx=18, pady=16)
    frame.pack(padx=12, pady=12)
    title = "Undo a change?" if req.get("undo_of") else "Jarvis wants to change himself"
    tk.Label(frame, text=title, font=big, fg=ACCENT, bg=PANEL).pack(anchor="w")
    tk.Label(frame, text=LABELS.get(item, item), font=body, fg=MUTED, bg=PANEL).pack(anchor="w", pady=(10, 2))
    if item not in ("personality_add", "personality_remove", "button_add", "button_remove"):
        tk.Label(frame, text=f"Now:  {sc.describe(item, old) or '(not set)'}", font=body, fg=TEXT, bg=PANEL,
                 justify="left", wraplength=400).pack(anchor="w")
    tk.Label(frame, text=("New:  " if item not in ("personality_remove", "button_remove") else "")
             + sc.describe(item, new), font=body, fg=TEXT, bg="#0f1a2e", justify="left", wraplength=400,
             padx=10, pady=8, anchor="w").pack(fill="x", pady=(4, 8))
    needs = sc.ITEMS[item][2]
    note = {"server": "Jarvis restarts himself (about a minute) to use it; his first spoken answer after that "
                      "takes a little longer.",
            "voicebar": "The voice bar restarts (a few seconds) to use it."}.get(needs, "It works straight away.")
    tk.Label(frame, text=note + " A backup is saved, and 'undo that' puts it back.", font=small, fg=MUTED,
             bg=PANEL, justify="left", wraplength=400).pack(anchor="w")
    status = tk.Label(frame, text="Nothing changes unless you click Apply.", font=small, fg=MUTED, bg=PANEL)
    status.pack(anchor="w", pady=(6, 0))
    row = tk.Frame(frame, bg=PANEL)
    row.pack(fill="x", pady=(12, 0))
    state = {"done": False, "left": TIMEOUT_S}

    def finish(result: str) -> None:
        if state["done"]:
            return
        state["done"] = True
        if result == "cancel":
            log(f"cancelled by the user: {item} -> {new!r}")
            root.destroy()
            return
        apply_btn.config(state="disabled")
        cancel_btn.config(state="disabled")
        try:
            outcome = sc.apply(req)
        except Exception as exc:  # noqa: BLE001
            outcome = f"Not changed - something went wrong: {exc}"
        log(f"applied ({outcome[:60]}): {item} -> {new!r}")
        status.config(text=outcome, fg=ACCENT if outcome.startswith("Done") else DANGER)
        root.after(4000, root.destroy)

    def hear() -> None:
        hear_btn.config(state="disabled", text="Loading…")
        status.config(text="Making a sample (the first one can take a minute)…", fg=MUTED)

        def work() -> None:
            try:
                wav = sample(item, new)
                with wave.open(io.BytesIO(wav)):
                    pass
                root.after(0, lambda: status.config(text="Playing the sample.", fg=MUTED))
                winsound.PlaySound(wav, winsound.SND_MEMORY)
                msg = "That's the sample. Apply to keep it."
            except Exception as exc:  # noqa: BLE001
                msg = f"Couldn't make a sample ({str(exc)[:60]})."
            root.after(0, lambda: (status.config(text=msg, fg=MUTED), hear_btn.config(state="normal", text="▶ Hear it")))

        threading.Thread(target=work, daemon=True).start()

    def tick() -> None:
        if state["done"]:
            return
        state["left"] -= 1
        if state["left"] <= 0:
            log(f"no answer in {TIMEOUT_S} s; not changed: {item}")
            root.destroy()
            return
        cancel_btn.config(text=f"Cancel ({state['left']})" if state["left"] <= 30 else "Cancel")
        root.after(1000, tick)

    apply_btn = tk.Button(row, text="Apply", font=big, fg=BG, bg=ACCENT, activebackground="#7dd6ff",
                          relief="flat", padx=22, pady=4, cursor="hand2", command=lambda: finish("apply"))
    cancel_btn = tk.Button(row, text="Cancel", font=body, fg=TEXT, bg="#18243a", activebackground="#22324f",
                           relief="flat", padx=16, pady=4, cursor="hand2", command=lambda: finish("cancel"))
    hear_btn = tk.Button(row, text="▶ Hear it", font=body, fg=TEXT, bg="#18243a", activebackground="#22324f",
                         relief="flat", padx=12, pady=4, cursor="hand2", command=hear)
    cancel_btn.pack(side="right")
    apply_btn.pack(side="right", padx=(0, 10))
    if item in ("voice", "voice_speed"):
        hear_btn.pack(side="left")
    root.bind("<Escape>", lambda e: finish("cancel"))
    root.bind("<Control-Return>", lambda e: finish("apply"))
    root.protocol("WM_DELETE_WINDOW", lambda: finish("cancel"))
    root.update_idletasks()
    w, h = root.winfo_width(), root.winfo_height()
    root.geometry(f"+{(root.winfo_screenwidth() - w) // 2}+{(root.winfo_screenheight() - h) // 3}")
    root.after(1000, tick)
    root.lift()
    root.focus_force()
    cancel_btn.focus_set()                                      # Enter/Space alone never applies
    root.mainloop()


def main() -> None:
    path = Path(sys.argv[1])
    try:
        req = json.loads(path.read_text(encoding="utf-8"))
    finally:
        try:
            path.unlink()
        except OSError:
            pass
    log(f"asking the user: {req.get('item')} -> {req.get('new')!r}")
    show(req)


if __name__ == "__main__":
    main()
