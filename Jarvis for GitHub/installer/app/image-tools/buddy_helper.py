"""Helper for the `visual_explain` tool (2026-12-11, the floating buddy's explain cards). Runs with the
image-tools venv (same libraries and NVIDIA key as image_tools_server):

  buddy_helper.py look <question>        -> JSON {"text": what the screen shows} (the screenshot is only
                                            sent to the vision model, never saved; the buddy steps aside)
  buddy_helper.py read <question>        -> like look, but if the online vision model is down it falls back to
                                            Windows' own offline OCR (screen_ocr.ps1): JSON {"text", "how"}
  buddy_helper.py picture <prompt> <out> -> makes one picture (FLUX, wide) at <out>; JSON {"ok": true} or
                                            {"error": "..."}
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import image_tools_server as its  # noqa: E402


def picture(prompt: str, out: str) -> dict:
    w, h = its.SHAPES["wide"]
    problems = []
    for model, make_body, timeout in its.MODELS[:2]:       # the two quick models only
        try:
            img = its.generate(model, make_body(prompt[:2000], w, h, 0), timeout)
        except Exception as exc:  # noqa: BLE001
            problems.append(f"{model.split('/')[1]}: {exc.__class__.__name__}")
            continue
        Path(out).write_bytes(img)
        return {"ok": True}
    return {"error": "; ".join(problems) or "no picture"}


def ocr(test_image: str = "") -> str:
    """Text on the screen via Windows' built-in OCR (offline). The buddy steps aside while it is taken."""
    import subprocess

    aside = its.ROOT / "data" / "buddy-aside"
    cmd = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
           str(Path(__file__).resolve().parent / "screen_ocr.ps1")]
    if test_image:
        cmd += ["-TestImage", test_image]
    try:
        aside.write_text("ocr", encoding="utf-8")
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
                           creationflags=0x08000000)
    finally:
        try:
            aside.unlink()
        except OSError:
            pass
    return (r.stdout or "").strip()


def read(question: str) -> dict:
    test = its.ROOT / "data" / "buddy-test-screen.png"
    test_img = None
    try:
        if time.time() - test.stat().st_mtime < 120:
            from PIL import Image, ImageGrab

            test_img = Image.open(test).convert("RGB")
            test_img.load()
            ImageGrab.grab = lambda *a, **k: test_img
    except OSError:
        pass
    try:
        text = its.tool_look_at_screen(question)
        if text and not text.startswith("Couldn't look"):
            return {"text": text, "how": "vision"}
        text = ocr(str(test) if test_img is not None else "")
        if text:
            return {"text": "Text read from the screen (Windows OCR, may have small mistakes such as 0 for O):\n"
                            + text[:12000], "how": "ocr"}
        return {"text": "Couldn't look at the screen right now (no text found)."}
    finally:
        if test_img is not None:
            try:
                test.unlink()
            except OSError:
                pass


def main() -> None:
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "look":
        # Testing without the user's real screen: a fresh data/buddy-test-screen.png (under 2 minutes old)
        # is used instead of a screenshot, once, then deleted.
        test = its.ROOT / "data" / "buddy-test-screen.png"
        try:
            if time.time() - test.stat().st_mtime < 120:
                from PIL import Image, ImageGrab

                img = Image.open(test).convert("RGB")
                img.load()
                test.unlink()
                ImageGrab.grab = lambda *a, **k: img
        except OSError:
            pass
        result = {"text": its.tool_look_at_screen(sys.argv[2] if len(sys.argv) > 2 else "")}
    elif cmd == "read":
        result = read(sys.argv[2] if len(sys.argv) > 2 else "")
    elif cmd == "picture" and len(sys.argv) > 3:
        result = picture(sys.argv[2], sys.argv[3])
    else:
        result = {"error": "usage: look <question> | picture <prompt> <out>"}
    sys.stdout.write(json.dumps(result) + "\n")


if __name__ == "__main__":
    main()
