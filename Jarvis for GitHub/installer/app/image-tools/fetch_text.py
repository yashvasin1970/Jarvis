"""Helper for the `summarize` tool (2026-12-09). Runs with the image-tools venv, which has the
YouTube-transcript and web-article libraries:

  fetch_text.py fetch <url>   -> JSON {"title", "url", "kind": "youtube"|"web", "segments": [[secs, text], ...]}
                                 or {"error": "..."}
  fetch_text.py save          -> reads JSON {"title", "content", "open"} on stdin, makes a Word document
                                 in Desktop\\Jarvis documents (same as create_document), prints its message.
  fetch_text.py docx <path>   -> reads JSON {"title", "content"} on stdin, writes a Word file at <path>
                                 (convert_files pdf_to_word).
"""

from __future__ import annotations

import json
import re
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import image_tools_server as its  # noqa: E402

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/130 Safari/537.36"


def youtube(url: str, vid: str) -> dict:
    from youtube_transcript_api import YouTubeTranscriptApi

    title = ""
    try:
        req = urllib.request.Request("https://www.youtube.com/oembed?format=json&url=https://www.youtube.com/watch?v="
                                     + vid, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=20) as r:
            meta = json.loads(r.read().decode("utf-8"))
        title = f"{meta.get('title', '')} (by {meta.get('author_name', 'unknown')})"
    except Exception:  # noqa: BLE001
        pass
    try:
        tl = YouTubeTranscriptApi().list(vid)
        try:
            tr = tl.find_transcript(["en", "en-IN", "en-US", "en-GB"])
        except Exception:  # noqa: BLE001 - no English: take any, translated to English if possible
            tr = next(iter(tl))
            if tr.is_translatable and not tr.language_code.startswith("en"):
                try:
                    tr = tr.translate("en")
                except Exception:  # noqa: BLE001
                    pass
        segs = [[float(s.start), re.sub(r"\s+", " ", s.text).strip()] for s in tr.fetch()]
    except Exception as exc:  # noqa: BLE001
        return {"title": title, "url": url, "error": f"no transcript ({exc.__class__.__name__}): the video may have "
                                                       "no captions, or YouTube blocked the request"}
    return {"title": title or vid, "url": url, "kind": "youtube", "segments": [s for s in segs if s[1]]}


def web(url: str) -> dict:
    import trafilatura

    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=30) as r:
            raw = r.read(8_000_000)
            charset = r.headers.get_content_charset() or "utf-8"
        html_text = raw.decode(charset, "replace")
    except Exception as exc:  # noqa: BLE001
        return {"url": url, "error": f"couldn't open the page ({exc.__class__.__name__}: {exc})"}
    text = trafilatura.extract(html_text, url=url, include_comments=False, include_tables=True,
                               favor_recall=True) or ""
    meta = trafilatura.extract_metadata(html_text, default_url=url)
    title = (meta.title if meta and meta.title else "") or url
    if not text.strip():
        return {"title": title, "url": url, "error": "the page has no readable text (it may need a login or be "
                                                     "mostly pictures or video)"}
    return {"title": title, "url": url, "kind": "web", "segments": [[0, text]]}


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    if mode == "fetch":
        url = sys.argv[2].strip()
        if not re.match(r"^https?://", url, re.I):
            url = "https://" + url
        vid = its._youtube_id(url) if "youtu" in url else None
        print(json.dumps(youtube(url, vid) if vid else web(url), ensure_ascii=False))
    elif mode == "save":
        sys.stdin.reconfigure(encoding="utf-8")
        req = json.loads(sys.stdin.read())
        print(its.tool_create_document(req["title"], req["content"], "word", bool(req.get("open", True))))
    elif mode == "docx":     # convert_files pdf_to_word: write a .docx at the given path
        sys.stdin.reconfigure(encoding="utf-8")
        req = json.loads(sys.stdin.read())
        out = Path(sys.argv[2])
        out.write_bytes(its._docx(req["title"], req["content"]))
        print(json.dumps({"saved": str(out)}))
    else:
        print(json.dumps({"error": "usage: fetch <url> | save"}))


if __name__ == "__main__":
    main()
