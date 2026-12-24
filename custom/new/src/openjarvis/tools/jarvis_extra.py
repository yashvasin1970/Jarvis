"""File converter + summaries (2026-12-09; the user picked these two from "add more things").

* convert_files - PDFs and photos: Word/PowerPoint/Excel/photos/text -> PDF (Office does the
                  Office files, so they look exactly as in Office), merge, split, take out or remove
                  pages, rotate, shrink a PDF, shrink photos, PDF -> Word, PDF -> pictures.
                  The original files are never changed: results are saved NEXT TO the first file,
                  with a new name. Only the user's own folders (security allowed_dirs) are reachable.
* summarize     - summary of a whole YouTube video (its captions, any length, with timestamps), a web
                  article, or a document on the PC (PDF/Word/PowerPoint/text). Long things are read in
                  parts and then combined. Can also save the summary as a Word document.
                  The fetching runs in the image-tools venv (image-tools/fetch_text.py).
"""

from __future__ import annotations

import io
import json
import logging
import os
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult
from openjarvis.tools._stubs import BaseTool, ToolSpec
from openjarvis.tools.jarvis_more import ROOT, USER, _allowed, _desktop, _ok

logger = logging.getLogger(__name__)

NO_WINDOW = 0x08000000
OFFICE_WORD = {".doc", ".docx", ".rtf", ".odt", ".txt", ".md", ".htm", ".html"}
OFFICE_PPT = {".ppt", ".pptx", ".pps", ".ppsx", ".odp"}
OFFICE_XL = {".xls", ".xlsx", ".xlsm", ".csv", ".ods"}
FETCHER = ROOT / "image-tools" / "fetch_text.py"
FETCH_PY = ROOT / "image-tools" / ".venv" / "Scripts" / "python.exe"
PHOTO = {".jpg", ".jpeg", ".png", ".bmp", ".gif", ".tif", ".tiff", ".webp", ".heic"}


# ============================================================ finding the user's files
def _search_roots() -> list[Path]:
    roots = [_desktop(), USER / "Downloads", USER / "Documents", USER / "OneDrive" / "Documents",
             USER / "OneDrive" / "Pictures", USER / "Pictures", Path("D:/")]
    return [r for r in roots if r.exists() and _allowed(r)]


def _find(name: str) -> Path:
    """A full path, or a file name (with or without extension, any case) searched in the usual folders."""
    raw = str(name or "").strip().strip('"')
    if not raw:
        raise ValueError("no file given")
    p = Path(os.path.expandvars(raw)).expanduser()
    if p.is_absolute():
        if not p.exists():
            raise ValueError(f"{p.name} doesn't exist")
        if not _allowed(p):
            raise ValueError(f"{p.name} is in a folder Jarvis isn't allowed to touch")
        return p
    if "/" in raw or "\\" in raw:   # a partial path like "Documents/Some folder/file.pdf"
        rel = Path(raw.replace("/", "\\"))
        for base in [USER, USER / "OneDrive", _desktop(), *_search_roots()]:
            for cand in (base / rel, base / Path(*rel.parts[1:]) if len(rel.parts) > 1 else None):
                if cand and cand.is_file() and _allowed(cand):
                    return cand
        raw = rel.name                # else search for the file name alone
    want = raw.lower()
    stem_only = Path(want).suffix == ""
    best: list[tuple[int, float, Path]] = []
    for root in _search_roots():
        seen = 0
        for dirpath, dirs, files in os.walk(root):
            depth = len(Path(dirpath).relative_to(root).parts)
            dirs[:] = [d for d in dirs if not d.startswith((".", "$")) and d.lower() not in
                       {"node_modules", "appdata", "__pycache__", ".venv", "system volume information"}]
            if depth >= 4:
                dirs[:] = []
            for f in files:
                seen += 1
                fl = f.lower()
                score = 0
                if fl == want or (stem_only and Path(fl).stem == want):
                    score = 3
                elif want in fl:
                    score = 1
                if score:
                    fp = Path(dirpath) / f
                    try:
                        best.append((score, fp.stat().st_mtime, fp))
                    except OSError:
                        pass
            if seen > 60_000:
                break
    if not best:
        raise ValueError(f"couldn't find a file called '{raw}' on the Desktop, Downloads, Documents, Pictures or D:")
    best.sort(key=lambda t: (-t[0], -t[1]))
    return best[0][2]


def _files(params: dict) -> list[Path]:
    got = params.get("files") or params.get("file") or []
    if isinstance(got, str):
        got = [g for g in re.split(r"[\n;]|,(?=\s*[A-Za-z]:\\)", got) if g.strip()]
    return [_find(g) for g in got]


def _out(first: Path, label: str, ext: str) -> Path:
    base = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", f"{first.stem} ({label})").strip(" .")[:120]
    out = first.with_name(base + ext)
    n = 2
    while out.exists():
        out = first.with_name(f"{base} {n}{ext}")
        n += 1
    return out


def _size(n: int) -> str:
    return f"{n / 2**20:.1f} MB" if n >= 2**20 else f"{max(1, n // 1024)} KB"


def _pages(spec: str, count: int) -> list[int]:
    """'1-3, 5, 8-' -> zero-based page numbers (in the order given, no repeats)."""
    out: list[int] = []
    spec = str(spec or "").lower().replace("to", "-").replace("and", ",")
    if spec.strip() in ("", "all"):
        return list(range(count))
    for part in re.split(r"[,\s]+", spec.strip()):
        if not part:
            continue
        if part == "last":
            nums = [count]
        elif "-" in part:
            a, _, b = part.partition("-")
            a = int(a) if a.strip().isdigit() else 1
            b = count if b.strip() in ("", "end", "last") else int(b) if b.strip().isdigit() else count
            nums = list(range(a, b + 1)) if a <= b else list(range(a, b - 1, -1))
        elif part.isdigit():
            nums = [int(part)]
        else:
            raise ValueError(f"I don't understand the pages '{spec}'")
        for n in nums:
            if not 1 <= n <= count:
                raise ValueError(f"page {n} doesn't exist (the PDF has {count} pages)")
            if n - 1 not in out:
                out.append(n - 1)
    return out


# ============================================================ Office (Word, PowerPoint, Excel) via COM
_PS_OFFICE = r"""
$ErrorActionPreference = 'Stop'
$in = $env:JV_IN; $out = $env:JV_OUT; $kind = $env:JV_KIND
if ($kind -eq 'word') {
  $app = New-Object -ComObject Word.Application; $app.Visible = $false; $app.DisplayAlerts = 0
  try {
    $d = $app.Documents.Open($in, $false, $true, $false); $d.ExportAsFixedFormat($out, 17)
    $d.Close($false)
  } finally { if ($app.Documents.Count -eq 0) { $app.Quit() } }
} elseif ($kind -eq 'ppt') {
  $app = New-Object -ComObject PowerPoint.Application
  try { $p = $app.Presentations.Open($in, -1, 0, 0); $p.SaveAs($out, 32); $p.Close() }
  finally { if ($app.Presentations.Count -eq 0) { $app.Quit() } }
} elseif ($kind -eq 'excel') {
  $app = New-Object -ComObject Excel.Application; $app.Visible = $false; $app.DisplayAlerts = $false
  try { $wb = $app.Workbooks.Open($in, 0, $true); $wb.ExportAsFixedFormat(0, $out); $wb.Close($false) }
  finally { if ($app.Workbooks.Count -eq 0) { $app.Quit() } }
}
'OK'
"""


def _kill_stuck_office(since: float) -> None:
    """A hidden Office copy that this conversion started and that got stuck (never the user's own windows:
    only copies started for automation, after `since`)."""
    try:
        import psutil

        for pr in psutil.process_iter(["name", "cmdline", "create_time"]):
            if (str(pr.info["name"]).upper() in ("WINWORD.EXE", "POWERPNT.EXE", "EXCEL.EXE")
                    and "-Embedding" in " ".join(pr.info["cmdline"] or []) and pr.info["create_time"] >= since - 2):
                pr.kill()
    except Exception:  # noqa: BLE001
        pass


def _office(kind: str, src: Path, out: Path) -> None:
    import time

    env = dict(os.environ, JV_IN=str(src), JV_OUT=str(out), JV_KIND=kind)
    t0 = time.time()
    try:
        r = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                            "-Command", _PS_OFFICE], env=env, capture_output=True, text=True, timeout=180,
                           creationflags=NO_WINDOW)
    except subprocess.TimeoutExpired:
        _kill_stuck_office(t0)
        raise
    if not out.exists():
        err = (r.stderr or r.stdout or "").strip().splitlines()
        if kind == "ppt":   # 2026-12-09: Office on this PC is unlicensed; PowerPoint then refuses automation
            raise RuntimeError(
                "PowerPoint on this PC isn't activated, so it won't let Jarvis open slides. Quick way: open the "
                "file in PowerPoint, press Ctrl+P, pick the printer 'Microsoft Print to PDF' and click Print")
        raise RuntimeError("Office couldn't convert it" + (f" ({err[0][:200]})" if err else ""))


def _to_pdf_one(src: Path, out: Path) -> None:
    ext = src.suffix.lower()
    if ext == ".pdf":
        out.write_bytes(src.read_bytes())
    elif ext in PHOTO:
        _photos_pdf([src], out)
    elif ext in OFFICE_WORD:
        _office("word", src, out)
    elif ext in OFFICE_PPT:
        _office("ppt", src, out)
    elif ext in OFFICE_XL:
        _office("excel", src, out)
    else:
        raise ValueError(f"I can't turn {ext or 'that kind of'} files into PDF")


def _open_photo(p: Path):
    from PIL import Image, ImageOps

    if p.suffix.lower() == ".heic":
        raise ValueError(f"{p.name} is a HEIC (iPhone) photo; save it as JPG first")
    im = ImageOps.exif_transpose(Image.open(p))
    if im.mode in ("RGBA", "LA", "P"):
        im = im.convert("RGBA")
        bg = Image.new("RGB", im.size, "white")
        bg.paste(im, mask=im.split()[-1])
        return bg
    return im.convert("RGB")


def _photos_pdf(photos: list[Path], out: Path) -> None:
    ims = [_open_photo(p) for p in photos]
    ims[0].save(out, "PDF", resolution=150.0, save_all=True, append_images=ims[1:])


# ============================================================ the actions
def _act_to_pdf(files: list[Path], p: dict) -> tuple[str, list[Path]]:
    if all(f.suffix.lower() in PHOTO for f in files) and len(files) > 1:
        out = _out(files[0], "photos", ".pdf")
        _photos_pdf(files, out)
        return f"Put {len(files)} photos into one PDF ({len(files)} pages, {_size(out.stat().st_size)})", [out]
    outs = []
    for f in files:
        if f.suffix.lower() == ".pdf":
            continue
        out = _out(f, "PDF", ".pdf")
        _to_pdf_one(f, out)
        outs.append(out)
    if not outs:
        return "Those are already PDFs", []
    return f"Made {len(outs)} PDF{'s' if len(outs) > 1 else ''}", outs


def _act_merge(files: list[Path], p: dict) -> tuple[str, list[Path]]:
    from pypdf import PdfWriter

    if len(files) < 2:
        raise ValueError("give at least two files to merge")
    w = PdfWriter()
    with tempfile.TemporaryDirectory() as tmp:
        for i, f in enumerate(files):
            src = f
            if f.suffix.lower() != ".pdf":
                src = Path(tmp) / f"{i}.pdf"
                _to_pdf_one(f, src)
            w.append(str(src))
        out = _out(files[0], "merged", ".pdf")
        with open(out, "wb") as fh:
            w.write(fh)
    return f"Merged {len(files)} files into one PDF of {len(w.pages)} pages ({_size(out.stat().st_size)})", [out]


def _reader(f: Path):
    from pypdf import PdfReader

    if f.suffix.lower() != ".pdf":
        raise ValueError(f"{f.name} isn't a PDF")
    r = PdfReader(str(f))
    if r.is_encrypted:
        try:
            if not r.decrypt(""):
                raise ValueError
        except Exception:  # noqa: BLE001
            raise ValueError(f"{f.name} is password-protected; open it, then print/save it as a PDF without "
                             "a password first") from None
    return r


def _act_pick(files: list[Path], p: dict, remove: bool) -> tuple[str, list[Path]]:
    from pypdf import PdfWriter

    f = files[0]
    if not p.get("pages"):
        raise ValueError("say which pages, e.g. '2-5' or '1, 3, 7'")
    r = _reader(f)
    chosen = _pages(p.get("pages"), len(r.pages))
    keep = [i for i in range(len(r.pages)) if i not in chosen] if remove else chosen
    if not keep:
        raise ValueError("that would leave no pages")
    w = PdfWriter()
    for i in keep:
        w.add_page(r.pages[i])
    out = _out(f, "without some pages" if remove else f"pages {p.get('pages')}".replace(",", " "), ".pdf")
    with open(out, "wb") as fh:
        w.write(fh)
    what = f"Removed {len(chosen)} page(s)" if remove else f"Took out {len(keep)} page(s)"
    return f"{what}: the new PDF has {len(keep)} pages", [out]


def _act_split(files: list[Path], p: dict) -> tuple[str, list[Path]]:
    from pypdf import PdfWriter

    f = files[0]
    r = _reader(f)
    folder = f.with_name(f"{f.stem} (pages)")
    n = 2
    while folder.exists():
        folder = f.with_name(f"{f.stem} (pages {n})")
        n += 1
    folder.mkdir()
    every = max(1, int(p.get("every") or 1))
    outs = []
    for start in range(0, len(r.pages), every):
        w = PdfWriter()
        for i in range(start, min(start + every, len(r.pages))):
            w.add_page(r.pages[i])
        end = min(start + every, len(r.pages))
        name = f"page {start + 1}" if every == 1 else f"pages {start + 1}-{end}"
        out = folder / f"{f.stem} - {name}.pdf"
        with open(out, "wb") as fh:
            w.write(fh)
        outs.append(out)
    return f"Split it into {len(outs)} PDFs in a new folder '{folder.name}'", [folder]


def _act_rotate(files: list[Path], p: dict) -> tuple[str, list[Path]]:
    from pypdf import PdfWriter

    f = files[0]
    r = _reader(f)
    angle = int(p.get("angle") or 90)
    if angle % 90:
        raise ValueError("turn by 90, 180 or 270 degrees")
    which = set(_pages(p.get("pages") or "all", len(r.pages)))
    w = PdfWriter()
    for i, page in enumerate(r.pages):
        w.add_page(page)
        if i in which:
            w.pages[-1].rotate(angle)
    out = _out(f, "turned", ".pdf")
    with open(out, "wb") as fh:
        w.write(fh)
    return f"Turned {len(which)} page(s) by {angle} degrees", [out]


def _act_shrink_pdf(files: list[Path], p: dict) -> tuple[str, list[Path]]:
    from PIL import Image
    from pypdf import PdfWriter

    strong = str(p.get("strength") or "").lower() in ("strong", "max", "maximum", "high", "small")
    side, quality = (1100, 45) if strong else (1700, 65)
    msgs, outs = [], []
    for f in files:
        r = _reader(f)
        w = PdfWriter(clone_from=r)
        for page in w.pages:
            try:
                for img in page.images:
                    im = img.image
                    if im is None or min(im.size) < 64:
                        continue
                    if max(im.size) > side:
                        im.thumbnail((side, side), Image.LANCZOS)
                    if im.mode not in ("RGB", "L"):
                        im = im.convert("RGB")
                    img.replace(im, quality=quality)
            except Exception as exc:  # noqa: BLE001 - odd image formats: leave that page's images as they are
                logger.debug("shrink: skipped images on a page: %s", exc)
            try:
                page.compress_content_streams()
            except Exception:  # noqa: BLE001
                pass
        w.compress_identical_objects(remove_duplicates=True, remove_unreferenced=True)
        buf = io.BytesIO()
        w.write(buf)
        before, after = f.stat().st_size, buf.tell()
        if after >= before * 0.95:
            msgs.append(f"{f.name} is already as small as I can make it ({_size(before)})"
                        + ("" if strong else "; try strength 'strong'"))
            continue
        out = _out(f, "smaller", ".pdf")
        out.write_bytes(buf.getvalue())
        outs.append(out)
        msgs.append(f"{f.name}: {_size(before)} -> {_size(after)} ({100 - after * 100 // before}% smaller)")
    return "; ".join(msgs), outs


def _act_shrink_photos(files: list[Path], p: dict) -> tuple[str, list[Path]]:
    strong = str(p.get("strength") or "").lower() in ("strong", "max", "maximum", "high", "small")
    side, quality = (1280, 65) if strong else (1920, 80)
    outs, before, after = [], 0, 0
    for f in files:
        if f.suffix.lower() not in PHOTO:
            raise ValueError(f"{f.name} isn't a photo")
        im = _open_photo(f)
        im.thumbnail((side, side))
        out = _out(f, "small", ".jpg")
        im.save(out, "JPEG", quality=quality, optimize=True, progressive=True)
        before += f.stat().st_size
        after += out.stat().st_size
        outs.append(out)
    return (f"Made {len(outs)} smaller photo{'s' if len(outs) > 1 else ''}: {_size(before)} -> {_size(after)} "
            "in total"), outs


def _paragraphs(text: str) -> list[str]:
    """PDF text comes as one line per printed line: join lines back into paragraphs."""
    paras, cur = [], ""
    for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = line.strip()
        if not line:
            if cur:
                paras.append(cur)
            cur = ""
            continue
        bullet = bool(re.match(r"^([-•●▪*]|\d{1,2}[.)])\s", line))
        if cur and (bullet or (cur.endswith((".", "!", "?", ":")) and line[:1].isupper()) or len(cur) > 1500):
            paras.append(cur)
            cur = ""
        if bullet:
            line = "- " + re.sub(r"^[•●▪*]\s*", "", line)
        cur = (cur[:-1] if cur.endswith("-") and not cur.endswith(" -") else cur + " ") + line if cur else line
    if cur:
        paras.append(cur)
    return [re.sub(r"\s+", " ", x).replace("|", "/") for x in paras]


def _act_pdf_to_word(files: list[Path], p: dict) -> tuple[str, list[Path]]:
    """Text -> editable Word file. Built by Jarvis itself (Office on this PC is unlicensed, and Word can't
    save files in that mode). Keeps the words and paragraphs; not the exact layout or pictures."""
    import pypdfium2 as pdfium

    outs, notes = [], []
    for f in files:
        if f.suffix.lower() != ".pdf":
            raise ValueError(f"{f.name} isn't a PDF")
        pdf = pdfium.PdfDocument(str(f))
        try:
            blocks, words = [], 0
            for i in range(len(pdf)):
                tp = pdf[i].get_textpage()
                text = tp.get_text_bounded() or ""
                tp.close()
                paras = _paragraphs(text)
                words += sum(len(x.split()) for x in paras)
                if len(pdf) > 1:
                    blocks.append(f"## Page {i + 1}")
                blocks += paras or ["(no text on this page - it may be a picture)"]
        finally:
            pdf.close()
        if words < 5:
            notes.append(f"{f.name} has no text to copy (it's scanned pictures); use pdf_to_images instead")
            continue
        out = _out(f, "Word", ".docx")
        r = subprocess.run([str(FETCH_PY), "-I", str(FETCHER), "docx", str(out)], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=120, creationflags=NO_WINDOW,
                           input=json.dumps({"title": f.stem, "content": "\n\n".join(blocks)}))
        if not out.exists():
            raise RuntimeError("making the Word file failed" + (f" ({r.stderr.strip()[-200:]})" if r.stderr else ""))
        outs.append(out)
        notes.append(f"{f.name}: {words:,} words copied")
    if not outs:
        raise ValueError("; ".join(notes))
    return ("Turned it into an editable Word file (" + "; ".join(notes) + "). It keeps the text and paragraphs, "
            "not the exact layout or pictures"), outs


def _act_pdf_to_images(files: list[Path], p: dict) -> tuple[str, list[Path]]:
    import pypdfium2 as pdfium

    f = files[0]
    if f.suffix.lower() != ".pdf":
        raise ValueError(f"{f.name} isn't a PDF")
    pdf = pdfium.PdfDocument(str(f))
    try:
        which = _pages(p.get("pages") or "all", len(pdf))
        if len(which) > 200:
            raise ValueError("that's more than 200 pages; pick some pages")
        folder = f.with_name(f"{f.stem} (pictures)")
        n = 2
        while folder.exists():
            folder = f.with_name(f"{f.stem} (pictures {n})")
            n += 1
        folder.mkdir()
        for i in which:
            img = pdf[i].render(scale=2).to_pil().convert("RGB")
            img.save(folder / f"{f.stem} - page {i + 1}.jpg", "JPEG", quality=88)
    finally:
        pdf.close()
    return f"Saved {len(which)} page picture(s) in a new folder '{folder.name}'", [folder]


ACTIONS = {
    "to_pdf": _act_to_pdf,
    "merge_pdfs": _act_merge,
    "extract_pages": lambda f, p: _act_pick(f, p, False),
    "remove_pages": lambda f, p: _act_pick(f, p, True),
    "split_pdf": _act_split,
    "rotate_pdf": _act_rotate,
    "shrink_pdf": _act_shrink_pdf,
    "shrink_photos": _act_shrink_photos,
    "pdf_to_word": _act_pdf_to_word,
    "pdf_to_images": _act_pdf_to_images,
}


def _show(paths: list[Path], open_it: bool) -> None:
    if not paths or not open_it:
        return
    try:
        target = paths[0]
        if len(paths) == 1:
            os.startfile(str(target))
        else:   # several new files: open their folder with the first one selected
            subprocess.Popen(["explorer.exe", f"/select,{target}"], creationflags=NO_WINDOW)
    except OSError:
        pass


@ToolRegistry.register("convert_files")
class ConvertFilesTool(BaseTool):
    tool_id = "convert_files"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="convert_files",
            description=(
                "File converter for PDFs and photos. Actions: 'to_pdf' (Word, PowerPoint, Excel, text or photos -> "
                "PDF; several photos become ONE PDF), 'merge_pdfs' (join files into one PDF in the order given; "
                "Word/PowerPoint/photos are converted first), 'extract_pages' (copy some pages into a new PDF), "
                "'remove_pages', 'split_pdf' (one PDF per page, or per `every` pages), 'rotate_pdf' (angle 90/180/"
                "270, optional pages), 'shrink_pdf' (smaller file size for email/upload portals; strength "
                "'normal' or 'strong'), 'shrink_photos' (smaller JPGs), 'pdf_to_word' (editable .docx with the PDF's text; not the exact layout), "
                "'pdf_to_images' (JPG per page). files: full paths or just file names (Jarvis searches the "
                "Desktop, Downloads, Documents, Pictures and D:). The originals are never changed: new files are "
                "saved next to the first file and opened. Use for 'convert to PDF', 'combine/join these PDFs', "
                "'make my photos into a PDF', 'reduce/compress PDF size', 'split this PDF', 'remove page 3', "
                "'PDF to Word', 'rotate this PDF'."),
            parameters={"type": "object", "properties": {
                "action": {"type": "string", "enum": list(ACTIONS)},
                "files": {"type": "array", "items": {"type": "string"},
                          "description": "The files, in order (paths or names)."},
                "pages": {"type": "string", "description": "e.g. '2-5', '1, 3, 7', 'last'."},
                "angle": {"type": "integer", "description": "rotate_pdf: 90 (clockwise), 180 or 270."},
                "strength": {"type": "string", "enum": ["normal", "strong"],
                             "description": "shrink_pdf / shrink_photos: 'strong' makes smaller, lower-quality files."},
                "every": {"type": "integer", "description": "split_pdf: pages per new file (default 1)."},
                "open": {"type": "boolean", "description": "Open the result afterwards (default true)."}},
                "required": ["action", "files"]},
            category="productivity",
        )

    def execute(self, **params: Any) -> ToolResult:
        action = str(params.get("action") or "").strip().lower()
        fn = ACTIONS.get(action)
        if not fn:
            return _ok("convert_files", f"Unknown action '{action}'. Use one of: {', '.join(ACTIONS)}.", False)
        try:
            files = _files(params)
            if not files:
                return _ok("convert_files", "Which file(s)? Give their names.", False)
            msg, outs = fn(files, params)
        except ModuleNotFoundError as exc:
            return _ok("convert_files", f"A part of the converter is missing ({exc.name}); the self-repair puts it "
                                        "back at the next restart.", False)
        except subprocess.TimeoutExpired:
            return _ok("convert_files", "Office took too long (over 3 minutes) and was stopped.", False)
        except Exception as exc:  # noqa: BLE001
            return _ok("convert_files", f"Couldn't do it: {exc}", False)
        _show(outs, params.get("open", True) is not False)
        where = ""
        if outs:
            where = (f" Saved next to the original as '{outs[0].name}'" + (f" (+{len(outs) - 1} more)" if len(outs) > 1
                     else "") + ". The original wasn't changed. [Internal path, don't read it aloud: "
                     f"{outs[0]}]")
        return _ok("convert_files", msg + "." + where)


# ============================================================ summarize
CHUNK = 11_000
MAX_PARTS = 14

PART_PROMPT = (
    "You are making notes on PART {n} of {total} of {kind} titled \"{title}\". Write 4-10 bullet points with the "
    "important facts, ideas, steps, numbers and names in this part, in plain simple English. {ts}No intro, just "
    "the bullets.")
FINAL_PROMPT = (
    "Summarise {kind} titled \"{title}\" for the user, in plain simple English. Format:\n"
    "1. One or two sentences: what it is about.\n"
    "2. 'Key points:' - {npoints} bullet points with the most useful information (facts, steps, numbers, advice).\n"
    "{ts_line}"
    "3. 'Bottom line:' one sentence.\n"
    "Only use what is in the text. Don't add a title or anything else.")


def _fmt_t(s: float) -> str:
    s = int(s)
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"


def _fetch_url(url: str) -> dict:
    if not FETCH_PY.exists():
        raise RuntimeError("the web-reading part of Jarvis (image-tools) is missing")
    r = subprocess.run([str(FETCH_PY), "-I", str(FETCHER), "fetch", url], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=120, creationflags=NO_WINDOW)
    try:
        return json.loads((r.stdout or "").strip().splitlines()[-1])
    except (ValueError, IndexError):
        raise RuntimeError("couldn't read that link" + (f" ({r.stderr.strip()[-200:]})" if r.stderr else "")) from None


def _fetch_file(name: str) -> dict:
    from openjarvis.tools._zip_read import doc_text

    f = _find(name)
    if f.stat().st_size > 80 * 2**20:
        raise ValueError(f"{f.name} is over 80 MB")
    text = doc_text(f.name, f.read_bytes()) or ""
    if not text.strip():
        raise ValueError(f"{f.name} has no readable text (it may be only pictures or scanned pages)")
    return {"title": f.name, "kind": "file", "segments": [[0, text]], "url": str(f)}


def _chunks(segs: list, timed: bool) -> list[str]:
    parts, cur, last_mark = [], "", -999.0
    for start, text in segs:
        piece = text
        if timed and start - last_mark >= 30:
            piece = f"[{_fmt_t(start)}] {text}"
            last_mark = start
        while len(piece) > CHUNK:       # one huge article: cut it at sentence ends
            cut = piece.rfind(". ", 0, CHUNK) + 1 or CHUNK
            parts.append((cur + " " + piece[:cut]).strip())
            cur, piece = "", piece[cut:]
        if len(cur) + len(piece) > CHUNK:
            parts.append(cur.strip())
            cur = ""
        cur += " " + piece
    if cur.strip():
        parts.append(cur.strip())
    if len(parts) > MAX_PARTS:          # very long: fewer, bigger parts (each still fits the model)
        k = -(-len(parts) // MAX_PARTS)
        parts = [" ".join(parts[i:i + k]) for i in range(0, len(parts), k)]
    return parts


@ToolRegistry.register("summarize")
class SummarizeTool(BaseTool):
    tool_id = "summarize"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="summarize",
            description=(
                "Summarise a WHOLE YouTube video (from its captions, any length, with timestamps of the key "
                "moments), a web article, or a document on the PC (PDF, Word, PowerPoint, text; give its name or "
                "path in `file`). Long ones are read in parts, so nothing is skipped. ALWAYS use this for 'summarise "
                "this video/article/PDF', 'what is this video about', 'key points of ...', 'notes from this "
                "lecture video', 'tl;dr'. detail: 'short' or 'detailed'. save=true also saves the summary as a "
                "Word document (say so when the user asks for notes to keep). After it returns, give the user the "
                "summary in your own words (for voice, keep it brief). To ask other questions about a video use "
                "youtube_transcript; about a page, read_webpage."),
            parameters={"type": "object", "properties": {
                "url": {"type": "string", "description": "YouTube or web link."},
                "file": {"type": "string", "description": "Or: a document on the PC (name or path)."},
                "detail": {"type": "string", "enum": ["short", "detailed"]},
                "save": {"type": "boolean", "description": "Also save as a Word document (default false)."}},
                "required": []},
            category="productivity",
        )

    def execute(self, **params: Any) -> ToolResult:
        url, fname = str(params.get("url") or "").strip(), str(params.get("file") or "").strip()
        if url and not re.match(r"^(https?://|www\.|[\w-]+\.[a-z]{2,}/)", url, re.I) and not fname:
            url, fname = "", url        # the model put a file name in url
        if not url and not fname:
            return _ok("summarize", "Give the YouTube/web link or the file to summarise.", False)
        try:
            got = _fetch_url(url) if url else _fetch_file(fname)
        except Exception as exc:  # noqa: BLE001
            return _ok("summarize", f"Couldn't read it: {exc}", False)
        if got.get("error"):
            return _ok("summarize", f"{got.get('title') or 'That link'}: {got['error']}.", False)
        title, segs = got.get("title") or "untitled", got.get("segments") or []
        timed = got.get("kind") == "youtube"
        kind = {"youtube": "a YouTube video", "web": "a web article"}.get(got.get("kind"), "a document")
        total_chars = sum(len(t) for _, t in segs)
        length = f" ({_fmt_t(segs[-1][0])} long)" if timed and segs else ""
        parts = _chunks(segs, timed)
        detailed = str(params.get("detail") or "").lower() == "detailed"
        from openjarvis.server import command_router as cr

        try:
            if len(parts) == 1:
                material = parts[0]
            else:
                ts = "Keep the [m:ss] time of each point at its start. " if timed else ""
                notes = []
                for i, part in enumerate(parts, 1):
                    notes.append(f"PART {i}:\n" + cr._ask_llm(
                        PART_PROMPT.format(n=i, total=len(parts), kind=kind, title=title, ts=ts), part, 700))
                material = "\n\n".join(notes)
            ts_line = ("   'Key moments:' 3-6 lines of [m:ss] - what happens there (times from the text).\n"
                       if timed else "")
            summary = cr._ask_llm(FINAL_PROMPT.format(kind=kind, title=title, ts_line=ts_line,
                                                      npoints="8-12" if detailed else "4-6"),
                                  material, 1600 if detailed else 900).strip()
        except Exception as exc:  # noqa: BLE001
            return _ok("summarize", f"Read it, but the summary failed ({exc.__class__.__name__}: {exc}).", False)
        if not summary:
            return _ok("summarize", "Read it, but the AI returned an empty summary; try again.", False)
        head = (f"Summary of {kind} \"{title}\"{length}, read in full ({total_chars:,} characters"
                + (f", {len(parts)} parts" if len(parts) > 1 else "") + "):\n\n")
        saved = ""
        if params.get("save"):
            content = f"Source: {got.get('url', '')}\n\n{summary}"
            try:
                r = subprocess.run([str(FETCH_PY), "-I", str(FETCHER), "save"], capture_output=True, text=True,
                                   encoding="utf-8", errors="replace", timeout=60, creationflags=NO_WINDOW,
                                   input=json.dumps({"title": f"Summary - {title}"[:90], "content": content,
                                                     "open": True}))
                saved = "\n\n" + (r.stdout.strip() or "Saving the Word document failed.")
            except Exception as exc:  # noqa: BLE001
                saved = f"\n\nSaving the Word document failed ({exc.__class__.__name__})."
        return _ok("summarize", head + summary + saved)

