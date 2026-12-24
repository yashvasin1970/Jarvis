"""Local change (2026-12-09, the user: "make jarvis read zip files").

Read what is inside a .zip: a list of everything in it, then the text of the readable files (text, PDF, Word,
PowerPoint, Excel), within a size budget so a big archive doesn't flood the chat. One file inside can be read on
its own with ``inner``. Nothing is extracted to disk; huge or nested members are only listed.
"""

from __future__ import annotations

import html
import io
import re
import zipfile
from pathlib import Path

TEXT_EXT = {".txt", ".md", ".csv", ".json", ".xml", ".html", ".htm", ".log", ".py", ".c", ".h", ".cpp", ".java",
            ".js", ".ts", ".css", ".sql", ".yaml", ".yml", ".ini", ".toml", ".srt", ".tex"}
DOC_EXT = {".pdf", ".docx", ".pptx", ".xlsx", ".doc"}
KIND = {**dict.fromkeys((".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".heic"), "picture"),
        **dict.fromkeys((".mp4", ".mov", ".3gp", ".mkv", ".avi"), "video"),
        **dict.fromkeys((".opus", ".mp3", ".m4a", ".wav", ".ogg", ".aac"), "audio"),
        **dict.fromkeys((".zip", ".rar", ".7z"), "archive")}
MEMBER_MAX = 25_000_000            # a file inside bigger than this (uncompressed) is only listed
SECRET_NAME = re.compile(r"(^|/)(\.env|id_rsa|id_ed25519|credentials|.*\.pem|.*\.key|.*api[-_ ]?key.*|auth\.json)$",
                         re.I)


def _xml_text(xml: str) -> str:
    xml = re.sub(r"</(w:p|a:p|si|row)>", "\n", xml)
    return html.unescape(re.sub(r"<[^>]+>", " ", xml))


def doc_text(name: str, raw: bytes) -> str:
    """Text of one document (by its extension); '' if it has none."""
    ext = Path(name.lower()).suffix
    if ext in TEXT_EXT:
        return raw.decode("utf-8-sig", "replace")
    if ext == ".pdf":
        import pypdfium2 as pdfium
        pdf = pdfium.PdfDocument(raw)
        try:
            parts = []
            for i in range(min(len(pdf), 300)):
                page = pdf[i]
                tp = page.get_textpage()
                parts.append(f"[page {i + 1}] " + tp.get_text_range())
                tp.close()
                page.close()
            return "\n".join(parts)
        finally:
            pdf.close()
    if ext in (".docx", ".pptx", ".xlsx"):
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            names = z.namelist()
            if ext == ".docx":
                want = ["word/document.xml"]
            elif ext == ".pptx":
                want = sorted((n for n in names if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)),
                              key=lambda n: int(re.search(r"(\d+)\.xml", n).group(1)))
            else:
                want = [n for n in names if n == "xl/sharedStrings.xml" or n.startswith("xl/worksheets/sheet")]
            return "\n".join(_xml_text(z.read(n).decode("utf-8", "ignore")) for n in want if n in names)
    if ext == ".doc":
        a = " ".join(x.decode("utf-16-le", "ignore") for x in re.findall(rb"(?:[\x20-\x7e]\x00){5,}", raw))
        b = " ".join(x.decode("latin-1") for x in re.findall(rb"[\x20-\x7e]{6,}", raw))
        return a if len(a) > len(b) / 2 else b
    return ""


def _size(n: int) -> str:
    return f"{n / 1_048_576:.1f} MB" if n >= 1_048_576 else f"{max(1, n // 1024)} KB"


def read_zip(path: Path, inner: str = "", budget: int = 30_000) -> str:
    """A listing of the zip plus the text of its readable files (or just `inner`)."""
    try:
        z = zipfile.ZipFile(path)
    except zipfile.BadZipFile:
        return f"{path.name} isn't a readable zip file (damaged, or another kind of archive)."
    with z:
        infos = [i for i in z.infolist() if not i.is_dir()]
        if inner:
            want = inner.replace("\\", "/").strip("/").lower()
            hit = [i for i in infos if i.filename.lower() == want] or \
                  [i for i in infos if i.filename.lower().endswith("/" + want) or want in i.filename.lower()]
            if not hit:
                return f"No file called '{inner}' inside {path.name}."
            i = hit[0]
            if SECRET_NAME.search(i.filename):
                return f"{i.filename} looks like a secrets/keys file, so Jarvis won't read it."
            if i.file_size > MEMBER_MAX:
                return f"{i.filename} is too big to read here ({_size(i.file_size)})."
            text = doc_text(i.filename, z.read(i))
            if not text.strip():
                kind = KIND.get(Path(i.filename.lower()).suffix, "file")
                return f"{i.filename} is a {kind} with no text Jarvis can read."
            return f"=== {i.filename} (inside {path.name}) ===\n{text[:max(budget, 60_000)]}"
        total = sum(i.file_size for i in infos)
        lines = [f"{path.name}: {len(infos)} files, {_size(total)} unpacked."]
        counts: dict[str, int] = {}
        for i in infos:
            ext = Path(i.filename.lower()).suffix
            k = "document" if ext in DOC_EXT else "text" if ext in TEXT_EXT else KIND.get(ext, "other")
            counts[k] = counts.get(k, 0) + 1
        lines.append("Kinds: " + ", ".join(f"{v} {k}" for k, v in sorted(counts.items(), key=lambda x: -x[1])))
        lines.append("Files:")
        for i in infos[:150]:
            lines.append(f"- {i.filename} ({_size(i.file_size)})")
        if len(infos) > 150:
            lines.append(f"- ... and {len(infos) - 150} more")
        readable = [i for i in infos if Path(i.filename.lower()).suffix in TEXT_EXT | DOC_EXT
                    and i.file_size <= MEMBER_MAX and not SECRET_NAME.search(i.filename)]
        # the main text first (e.g. a WhatsApp chat), then smaller files before big ones
        readable.sort(key=lambda i: (not i.filename.lower().endswith(".txt"), i.file_size))
        left, shown, skipped = budget, 0, []
        body = []
        for n, i in enumerate(readable):
            if left < 800:
                skipped.append(i.filename)
                continue
            try:
                text = re.sub(r"[ \t]+", " ", doc_text(i.filename, z.read(i))).strip()
            except Exception:  # noqa: BLE001  (a damaged file inside)
                continue
            if not text:
                continue
            more = len(readable) - n - 1                  # leave room for the files still to come
            piece = text[:left if not more else max(3000, left // 2 if n == 0 else left // min(more + 1, 4))]
            body.append(f"\n=== {i.filename} ===\n{piece}" + ("\n[... cut short]" if len(text) > len(piece) else ""))
            left -= len(piece)
            shown += 1
        lines += body
        if skipped:
            lines.append(f"\n[{len(skipped)} more readable files not shown to keep this short - read one with "
                         f"file_read path='{path}' inner='<file name>': " + "; ".join(skipped[:30]) + "]")
        if not readable:
            lines.append("\n(No text files or documents inside - only pictures/audio/video or other files.)")
        return "\n".join(lines)
