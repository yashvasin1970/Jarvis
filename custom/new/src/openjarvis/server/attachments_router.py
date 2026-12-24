"""Local change (2026-11-08): chat attachments (the user asked to import pictures and files).

POST /v1/attachments (multipart, field "files", one or more) saves each file into a
"Jarvis uploads" folder inside the first ``[security] allowed_dirs`` folder (the Desktop), so
Jarvis's tools, which may only touch the Desktop, can open it. It returns the saved name, full
path, size and kind of each file. Program and script files are refused, nothing is ever
overwritten ("name (1).ext" instead), and each file may be at most 50 MB. The server itself only
listens on this PC (plus the user's own Tailscale devices).

Local change (2026-11-09): Lens. POST /v1/attachments/lens opens the Lens picker
(image-tools\\lens_picker.py, in the Jarvis folder) on this PC's screen: the user draws a box around
part of the screen and only that part is saved, as "lens-<date>-<time>.png" in the same uploads
folder. Returns the same {"files": [...]} as an upload, or {"cancelled": true}.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
from pathlib import Path
from typing import List

from fastapi import APIRouter, File, HTTPException, UploadFile

router = APIRouter(prefix="/v1/attachments", tags=["attachments"])

MAX_BYTES = 50 * 1024 * 1024
MAX_ZIP_BYTES = 1024 * 1024 * 1024        # 2026-12-09: zips (e.g. WhatsApp exports with media) up to 1 GB
UPLOADS_FOLDER = "Jarvis uploads"
# Never stored: things that run when double-clicked.
BLOCKED = {
    ".exe", ".msi", ".msix", ".appx", ".bat", ".cmd", ".com", ".ps1", ".psm1", ".vbs", ".vbe", ".js",
    ".jse", ".wsf", ".wsh", ".scr", ".pif", ".lnk", ".url", ".reg", ".hta", ".cpl", ".jar", ".dll",
    ".sys", ".msc", ".iso", ".img", ".vhd", ".vhdx", ".application", ".gadget", ".inf",
}
KINDS = {
    **dict.fromkeys((".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif", ".tif", ".tiff", ".heic"), "picture"),
    ".pdf": "PDF",
    **dict.fromkeys((".docx", ".xlsx", ".pptx"), "document"),
    **dict.fromkeys((".txt", ".md", ".csv", ".json", ".log", ".xml", ".html", ".htm"), "text"),
    ".zip": "zip archive (read it with file_read)",
}


def _uploads_dir() -> Path:
    from openjarvis.tools._paths import resolve_allowed_dirs

    dirs = resolve_allowed_dirs(None)
    if not dirs:
        raise HTTPException(500, "No Desktop folder is set up for Jarvis ([security] allowed_dirs).")
    folder = Path(dirs[0]).expanduser() / UPLOADS_FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _safe_name(name: str | None) -> str:
    base = Path((name or "file").replace("\\", "/")).name
    base = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", base).strip(" .")
    return (base or "file")[:120]


@router.post("")
async def upload_attachments(files: List[UploadFile] = File(...)) -> dict:
    folder = _uploads_dir()
    saved = []
    for upload in files:
        name = _safe_name(upload.filename)
        stem, ext = Path(name).stem, Path(name).suffix.lower()
        if ext in BLOCKED:
            raise HTTPException(400, f"For safety, Jarvis doesn't accept {ext} files.")
        limit = MAX_ZIP_BYTES if ext == ".zip" else MAX_BYTES
        dest, n = folder / name, 1
        while dest.exists():
            dest = folder / f"{stem} ({n}){ext}"
            n += 1
        size = 0
        with open(dest, "wb") as out:                     # streamed, so a big zip never sits in memory
            while chunk := await upload.read(1 << 20):
                size += len(chunk)
                if size > limit:
                    out.close()
                    dest.unlink(missing_ok=True)
                    raise HTTPException(413, f"{name} is bigger than {limit // 1_048_576} MB.")
                out.write(chunk)
        saved.append({"name": dest.name, "path": str(dest), "size": size, "kind": KINDS.get(ext, "file")})
    return {"files": saved}


_lens_open = threading.Lock()


def _lens_script() -> Path:
    exe = Path(sys.executable)
    roots = [Path(os.environ["JARVIS_ROOT"])] if os.environ.get("JARVIS_ROOT") else []
    if len(exe.parents) > 3:
        roots.append(exe.parents[3])          # <Jarvis folder>\src\.venv\Scripts\python.exe
    roots.append(Path.cwd())                  # start-jarvis.ps1 runs the server in the Jarvis folder
    for root in roots:
        script = root / "image-tools" / "lens_picker.py"
        if script.is_file():
            return script
    raise HTTPException(500, "Lens isn't installed (image-tools\\lens_picker.py is missing).")


@router.post("/lens")
def open_lens() -> dict:
    """Runs in a worker thread: the picker waits for the user (it closes itself after 90 s)."""
    if not _lens_open.acquire(blocking=False):
        raise HTTPException(409, "Lens is already open: draw a box, or press Esc to close it.")
    try:
        folder, script = _uploads_dir(), _lens_script()
        # the image add-on's own Python (it always has Pillow), else this server's
        py = script.parent / ".venv" / "Scripts" / "python.exe"
        try:
            run = subprocess.run([str(py) if py.is_file() else sys.executable, "-I", str(script), str(folder), "90"],
                                 capture_output=True, text=True, encoding="utf-8", errors="replace",
                                 timeout=150, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except subprocess.TimeoutExpired:
            return {"cancelled": True}
        lines = (run.stdout or "").strip().splitlines()
        try:
            out = json.loads(lines[-1]) if lines else {}
        except ValueError:
            out = {}
        if out.get("path") and Path(out["path"]).is_file():
            p = Path(out["path"])
            return {"files": [{"name": p.name, "path": str(p), "size": p.stat().st_size, "kind": "picture"}]}
        if out.get("cancelled"):
            return {"cancelled": True}
        why = out.get("error") or (run.stderr or "").strip()[-300:] or f"exit code {run.returncode}"
        raise HTTPException(500, f"Lens couldn't open ({why}).")
    finally:
        _lens_open.release()
