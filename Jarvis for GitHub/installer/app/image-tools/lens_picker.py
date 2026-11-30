"""Jarvis Lens: draw a box around anything on the screen (added 2026-11-09).

    python -I lens_picker.py <output folder> [timeout seconds]

The screen freezes (dimmed) and the user drags a box around what they want Jarvis to look at.
Only that part is saved, as "lens-<date>-<time>.png" in the output folder (Jarvis uses
Desktop\\Jarvis uploads). Esc, a right-click or the X closes it without saving anything.
Prints one JSON line: {"path", "name", "width", "height", "size"}, {"cancelled": true} or
{"error": "..."}.

If the Jarvis chat window is in front (Lens was started from its button), it steps aside while the
screen is captured, so the picture shows what is behind it, then moves back underneath the picker.
It is moved off-screen and back rather than minimized, because Windows won't let a background
program re-activate a window (minimizing is only the fallback).

Used by the chat's Lens button (POST /v1/attachments/lens) and by the screen_lens tool (voice).
"""
from __future__ import annotations

import ctypes
import json
import sys
import time
from ctypes import wintypes
from pathlib import Path

# "Black and blue" since 2026-11-29 (the user's "match them" - like the chat and the voice bar). The
# names are kept; was "Red and gold" from 2026-11-24 (backups\lens_picker.py.red-gold-2026-11-29),
# before that gold #f2b64c, clay, then Midnight mono silver.
GOLD = "#4cc3ff"         # box outline and the "Lens" title
GOLD_SOFT = "#bfe6ff"    # corner marks and the scan line
PANEL = "#070b11"
PANEL_EDGE = "#1f4f78"
TEXT = "#eaf4ff"
TEXT_DIM = "#8ea5bc"
_MOVE_ONLY = 0x1 | 0x4 | 0x10 | 0x200   # SWP_NOSIZE | NOZORDER | NOACTIVATE | NOOWNERZORDER


def _user32():
    u = ctypes.windll.user32
    H = wintypes.HWND
    for name, args, res in (
            ("GetTopWindow", [H], H), ("GetWindow", [H, wintypes.UINT], H),
            ("GetWindowLongW", [H, ctypes.c_int], ctypes.c_long),
            ("IsWindowVisible", [H], wintypes.BOOL), ("IsIconic", [H], wintypes.BOOL),
            ("GetWindowTextLengthW", [H], ctypes.c_int),
            ("GetWindowTextW", [H, wintypes.LPWSTR, ctypes.c_int], ctypes.c_int),
            ("GetWindowRect", [H, ctypes.POINTER(wintypes.RECT)], wintypes.BOOL),
            ("ShowWindow", [H, ctypes.c_int], wintypes.BOOL),
            ("SetWindowPos", [H, H, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT],
             wintypes.BOOL),
            ("GetAncestor", [H, wintypes.UINT], H), ("GetForegroundWindow", [], H),
            ("SetForegroundWindow", [H], wintypes.BOOL), ("BringWindowToTop", [H], wintypes.BOOL),
            ("GetWindowThreadProcessId", [H, ctypes.c_void_p], wintypes.DWORD),
            ("AttachThreadInput", [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL], wintypes.BOOL),
            ("GetSystemMetrics", [ctypes.c_int], ctypes.c_int),
            ("GetAsyncKeyState", [ctypes.c_int], ctypes.c_short)):
        f = getattr(u, name)
        f.argtypes, f.restype = args, res
    return u


def _is_jarvis_title(title: str) -> bool:
    # Edge app window ("OpenJarvis") or a normal Edge tab ("OpenJarvis - Personal - Microsoft Edge")
    return title in ("Jarvis", "OpenJarvis") or title.startswith(
        ("Jarvis - ", "Jarvis and ", "OpenJarvis - ", "OpenJarvis and "))  # renamed 2026-11-29


def _front_jarvis_window(u) -> int | None:
    """The Jarvis chat window if it is the front app window, else None (topmost bars are skipped)."""
    dwm = ctypes.windll.dwmapi
    h = u.GetTopWindow(None)
    for _ in range(3000):
        if not h:
            return None
        if u.IsWindowVisible(h) and not u.IsIconic(h):
            ex = u.GetWindowLongW(h, -20)                                    # GWL_EXSTYLE
            cloaked = ctypes.c_int(0)
            dwm.DwmGetWindowAttribute(wintypes.HWND(h), 14, ctypes.byref(cloaked), 4)   # DWMWA_CLOAKED
            r = wintypes.RECT()
            u.GetWindowRect(h, ctypes.byref(r))
            n = u.GetWindowTextLengthW(h)
            if (not cloaked.value and not ex & 0x88 and n                    # 0x88 = topmost | tool window
                    and (r.right - r.left) > 200 and (r.bottom - r.top) > 150):
                buf = ctypes.create_unicode_buffer(n + 1)
                u.GetWindowTextW(h, buf, n + 1)
                return h if _is_jarvis_title(buf.value) else None
        h = u.GetWindow(h, 2)                                                # GW_HWNDNEXT
    return None


class _Aside:
    """Moves the Jarvis chat window out of the way, and back."""

    def __init__(self, u):
        self.u, self.h, self.home, self.minimized = u, None, None, False
        self.mini, self.mini_home = None, None

    def _mini_aside(self) -> None:
        """The small "Jarvis answer" window (screen button) steps aside too, if it is open."""
        try:
            f = self.u.FindWindowW
            f.argtypes, f.restype = [ctypes.c_wchar_p, ctypes.c_wchar_p], wintypes.HWND
            h = f(None, "Jarvis answer")
            if h and self.u.IsWindowVisible(h) and not self.u.IsIconic(h):
                r = wintypes.RECT()
                self.u.GetWindowRect(h, ctypes.byref(r))
                self.mini, self.mini_home = h, (r.left, r.top)
                self.u.SetWindowPos(h, None, -32000, -32000, 0, 0, _MOVE_ONLY)
        except Exception:  # noqa: BLE001
            self.mini = None

    def step_aside(self) -> None:
        self._mini_aside()
        try:
            self.h = _front_jarvis_window(self.u)
        except Exception:  # noqa: BLE001
            self.h = None
        if not self.h and self.mini:
            time.sleep(0.15)
        if not self.h:
            return
        r = wintypes.RECT()
        self.u.GetWindowRect(self.h, ctypes.byref(r))
        self.home = (r.left, r.top)
        self.u.SetWindowPos(self.h, None, -32000, -32000, 0, 0, _MOVE_ONLY)
        time.sleep(0.25)
        self.u.GetWindowRect(self.h, ctypes.byref(r))
        if r.left > -30000:                                    # didn't move: minimize instead
            self.u.ShowWindow(self.h, 6)                       # SW_MINIMIZE
            self.minimized = True
            time.sleep(0.6)                                    # let the animation finish

    def come_back(self) -> None:
        mini, self.mini = self.mini, None
        if mini:
            try:
                self.u.SetWindowPos(mini, None, self.mini_home[0], self.mini_home[1], 0, 0, _MOVE_ONLY)
            except Exception:  # noqa: BLE001
                pass
        h, self.h = self.h, None
        if not h:
            return
        try:
            if self.minimized:
                self.u.ShowWindow(h, 4)                        # SW_SHOWNOACTIVATE (under the picker)
            else:
                self.u.SetWindowPos(h, None, self.home[0], self.home[1], 0, 0, _MOVE_ONLY)
        except Exception:  # noqa: BLE001
            pass


def _unique(folder: Path, stem: str, ext: str) -> Path:
    dest, n = folder / f"{stem}{ext}", 1
    while dest.exists():
        dest = folder / f"{stem} ({n}){ext}"
        n += 1
    return dest


def _round_rect(cv, x1, y1, x2, y2, r, **kw):
    pts = [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
           x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]
    return cv.create_polygon(pts, smooth=True, **kw)


def pick(folder: Path, timeout: float = 90.0) -> dict:
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)        # real pixels on every screen
    except Exception:  # noqa: BLE001
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:  # noqa: BLE001
            pass
    import tkinter as tk

    from PIL import Image, ImageGrab, ImageTk

    u = _user32()
    aside = _Aside(u)
    try:
        aside.step_aside()
        shot = ImageGrab.grab(all_screens=True).convert("RGB")
        vx, vy = u.GetSystemMetrics(76), u.GetSystemMetrics(77)            # virtual screen origin
        W, H = shot.size

        root = tk.Tk()
        root.withdraw()
        root.overrideredirect(True)
        root.attributes("-topmost", True)
        root.geometry(f"{W}x{H}{vx:+d}{vy:+d}")
        root.configure(bg="black")
        s = max(1.0, root.winfo_fpixels("1i") / 96.0)                       # display scale (1.25 = 125 %)
        cv = tk.Canvas(root, width=W, height=H, highlightthickness=0, bd=0, bg="black", cursor="crosshair")
        cv.pack()
        dim = Image.blend(shot, Image.new("RGB", shot.size, (3, 7, 14)), 0.6)   # navy dim (was red-black)
        dim_tk = ImageTk.PhotoImage(dim, master=root)
        bright_tk = ImageTk.PhotoImage(shot, master=root)
        region = tk.PhotoImage(master=root)
        cv.create_image(0, 0, image=dim_tk, anchor="nw")
        reg_item = cv.create_image(0, 0, image=region, anchor="nw", state="hidden")

        # hint at the top: "Lens  Drag a box around anything ...  Esc to cancel  X"
        f_big = ("Segoe UI Semibold", -round(15 * s))
        f_small = ("Segoe UI", -round(13 * s))
        # on the main screen (the one at 0,0), not centred across all screens
        cx, ty = -vx + u.GetSystemMetrics(0) // 2, -vy + round(30 * s)
        t1 = cv.create_text(0, ty, text="Lens", fill=GOLD, font=f_big, anchor="w", tags="hint")
        t2 = cv.create_text(0, ty, text="Drag a box around anything you want Jarvis to look at",
                            fill=TEXT, font=f_small, anchor="w", tags="hint")
        t3 = cv.create_text(0, ty, text="Esc to cancel", fill=TEXT_DIM, font=f_small, anchor="w", tags="hint")
        t4 = cv.create_text(0, ty, text="✕", fill=TEXT_DIM, font=f_big, anchor="w", tags=("hint", "close"))
        gap = round(16 * s)
        widths = [cv.bbox(t)[2] - cv.bbox(t)[0] for t in (t1, t2, t3, t4)]
        total = sum(widths) + gap * 3
        x = cx - total // 2
        for t, w in zip((t1, t2, t3, t4), widths):
            cv.coords(t, x, ty)
            x += w + gap
        pad_x, pad_y = round(22 * s), round(13 * s)
        pill = _round_rect(cv, cx - total // 2 - pad_x, ty - pad_y - round(6 * s), cx + total // 2 + pad_x,
                           ty + pad_y + round(6 * s), round(20 * s), fill=PANEL, outline=PANEL_EDGE,
                           width=max(1, round(s)), tags="hint")
        cv.tag_lower(pill, t1)
        cv.tag_bind("close", "<Button-1>", lambda e: finish(None))
        cv.tag_bind("close", "<Enter>", lambda e: cv.itemconfigure(t4, fill=TEXT))
        cv.tag_bind("close", "<Leave>", lambda e: cv.itemconfigure(t4, fill=TEXT_DIM))

        state = {"start": None, "box": None, "result": {"cancelled": True}, "done": False}
        deco: list[int] = []

        def clear_deco():
            for i in deco:
                cv.delete(i)
            deco.clear()

        def draw_box(x1, y1, x2, y2):
            clear_deco()
            w, h = x2 - x1, y2 - y1
            if w < 2 or h < 2:
                cv.itemconfigure(reg_item, state="hidden")
                return
            root.tk.call(str(region), "copy", str(bright_tk), "-from", x1, y1, x2, y2, "-to", 0, 0, "-shrink")
            cv.coords(reg_item, x1, y1)
            cv.itemconfigure(reg_item, state="normal")
            deco.append(cv.create_rectangle(x1, y1, x2, y2, outline=GOLD, width=max(1, round(1.5 * s))))
            L = max(6, min(round(26 * s), w // 3, h // 3))
            t = max(3, round(4 * s))
            for (px, py, dx, dy) in ((x1, y1, 1, 1), (x2, y1, -1, 1), (x1, y2, 1, -1), (x2, y2, -1, -1)):
                deco.append(cv.create_line(px, py + dy * L, px, py, px + dx * L, py, fill=GOLD_SOFT, width=t,
                                           capstyle="round", joinstyle="round"))

        def norm(e):
            x0, y0 = state["start"]
            x, y = min(max(e.x, 0), W), min(max(e.y, 0), H)
            return min(x0, x), min(y0, y), max(x0, x), max(y0, y)

        def press(e):
            root.focus_force()
            state["start"] = (min(max(e.x, 0), W), min(max(e.y, 0), H))
            cv.itemconfigure("hint", state="hidden")

        def motion(e):
            if state["start"] is not None:
                state["box"] = norm(e)
                draw_box(*state["box"])

        def release(e):
            if state["start"] is None:
                return
            box = norm(e)
            state["start"] = None
            x1, y1, x2, y2 = box
            if x2 - x1 < round(10 * s) or y2 - y1 < round(10 * s):      # just a click: wait for a real box
                clear_deco()
                cv.itemconfigure(reg_item, state="hidden")
                cv.itemconfigure(t2, text="Hold the mouse button down and drag to draw a box")
                cv.itemconfigure("hint", state="normal")
                return
            draw_box(*box)
            scan(box, 0)

        def scan(box, i):
            """A short blue scan line over the chosen part, then save it."""
            x1, y1, x2, y2 = box
            n = 9
            if i <= n:
                y = y1 + (y2 - y1) * i / n
                line = cv.create_line(x1, y, x2, y, fill=GOLD_SOFT, width=max(2, round(2 * s)))
                deco.append(line)
                root.after(26, lambda: (cv.delete(line), scan(box, i + 1)))
                return
            finish(box)

        def finish(box):
            if state["done"]:
                return
            state["done"] = True
            if box:
                x1, y1, x2, y2 = box
                crop = shot.crop((x1, y1, x2, y2))
                folder.mkdir(parents=True, exist_ok=True)
                dest = _unique(folder, "lens-" + time.strftime("%Y%m%d-%H%M%S"), ".png")
                crop.save(dest, "PNG")
                state["result"] = {"path": str(dest), "name": dest.name, "width": crop.width,
                                   "height": crop.height, "size": dest.stat().st_size}
            root.destroy()

        def watch_esc():                     # works even before the picker has the keyboard focus
            if state["done"]:
                return
            if u.GetAsyncKeyState(0x1B) & 0x8000:
                finish(None)
                return
            root.after(40, watch_esc)

        cv.bind("<ButtonPress-1>", press)
        cv.bind("<B1-Motion>", motion)
        cv.bind("<ButtonRelease-1>", release)
        cv.bind("<Button-3>", lambda e: finish(None))
        root.bind("<Escape>", lambda e: finish(None))
        root.after(int(timeout * 1000), lambda: finish(None))

        root.deiconify()
        root.update()
        # Ask for the keyboard focus (Windows often refuses a background program; Esc still works
        # through watch_esc, and the first click gives the picker the focus anyway).
        try:
            me = u.GetAncestor(root.winfo_id(), 2)             # GA_ROOT
            fg = u.GetForegroundWindow()
            mine = ctypes.windll.kernel32.GetCurrentThreadId()
            theirs = u.GetWindowThreadProcessId(fg, None) if fg else 0
            if theirs and theirs != mine:
                u.AttachThreadInput(mine, theirs, True)
            u.BringWindowToTop(me)
            u.SetForegroundWindow(me)
            if theirs and theirs != mine:
                u.AttachThreadInput(mine, theirs, False)
            root.focus_force()
        except Exception:  # noqa: BLE001
            pass
        root.after(80, aside.come_back)                        # the chat window returns under the picker
        root.after(120, watch_esc)
        root.mainloop()
        return state["result"]
    finally:
        aside.come_back()


def main() -> None:
    if len(sys.argv) < 2:
        print(json.dumps({"error": "usage: lens_picker.py <output folder> [timeout seconds]"}))
        return
    timeout = float(sys.argv[2]) if len(sys.argv) > 2 else 90.0
    try:
        result = pick(Path(sys.argv[1]), timeout)
    except Exception as exc:  # noqa: BLE001
        result = {"error": f"{exc.__class__.__name__}: {exc}"}
    sys.stdout.write(json.dumps(result) + "\n")
    sys.stdout.flush()


if __name__ == "__main__":
    main()
