"""A copy of the user's memory, notes and recent email for the phone app, so Jarvis knows them with the PC off (2026-12-29).

Only runs when the user turned it on: ``CLOUD_COPY = on`` in JARVIS-SETTINGS.txt, and only with their own private phone
app (jarvis-lite/URL.txt + ACCESS-CODE.txt). It sends what changed, over https, to one private room in the user's own
Cloudflare account, where it is encrypted with a key made from their access code (jarvis-lite/cloud/mine.js).

Left out on purpose: files named like passwords, keys or ID papers; keys, passwords and long numbers inside texts
(cards, accounts, IDs); and the text of emails that carry a code or a password link. Links in emails are cut to the
site's name. Gmail is only read, never changed. The phone app can delete the copy; then nothing is sent any more.
"""

from __future__ import annotations

import email
import email.header
import email.utils
import hashlib
import html
import imaplib
import json
import logging
import re
import sqlite3
import threading
import time
import urllib.error
import urllib.request
from email import policy
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parents[4]
DATA = ROOT / "data"
LITE = ROOT / "jarvis-lite"
VERSION = "1"                      # change it when the cleaning rules below change: everything is sent again
MAIL_DAYS, MAIL_MAX, MAIL_TEXT = 30, 800, 3000
FILE_MAX, POST_MAX = 500_000, 1_500_000

_lock = threading.Lock()
_mails: dict[bytes, dict] = {}     # emails read since Jarvis started (kept in memory only)
last: dict[str, Any] = {}

_BAD_NAME = re.compile(r"pass ?words?|passwd|credential|secret|token|api[ _-]?keys?|access[ _-]?code|recovery|aadh?aar|pan[ _-]?card"
                       r"|passport|bank|statement|voter|licen[cs]e[ _-]?key|\.env\b", re.I)
_KEYS = re.compile(r"\b(?:nvapi-|sk-|tvly-|ghp_|gho_|github_pat_|xox[abp]-|AIza|AKIA|ya29\.)[\w.-]{8,}|-----BEGIN[^-]+KEY-----.*?(?:-----END[^-]+-----|$)", re.S)
_PASSWORD = re.compile(r"(?i)\b(pass(?:word|code|wd)|pin|otp|cvv|secret|api[ _-]?key|token)\b(\s*(?:is|:|=|-)\s*)(\S+)")
_LONG = re.compile(r"\b(?:\d{4}[ -]){2,3}\d{4}\b|\b\d{11,}\b")
_CODE_SUBJECT = re.compile(r"(?i)\botp\b|one[- ]time|\b(verification|security|login|sign[- ]?in|access|confirmation|backup|recovery) codes?\b|pass(word|code|key)"
                           r"|\breset\b|verify (your|it)|confirm (your|it)|new sign[- ]?in|magic link|\b2fa\b|two[- ]factor")
_CODE_TEXT = re.compile(r"(?i)\b(otp|one[- ]time|pass(word|code)|(verification|security|login|sign[- ]?in|access) code|your code|pin)\b.{0,80}?\b(?=\w*\d)[A-Z0-9]{4,10}\b"
                        r"|\b\d{4,8}\b.{0,40}\b(otp|is your|verification code|one[- ]time)\b", re.S)


def _setting(name: str) -> str:
    try:
        for line in (ROOT / "JARVIS-SETTINGS.txt").read_text(encoding="utf-8-sig").splitlines():
            k, _, v = line.partition("=")
            if k.strip() == name:
                return v.strip()
    except OSError:
        pass
    return ""


def enabled() -> bool:
    return _setting("CLOUD_COPY").lower() in ("on", "yes", "1", "true") and (LITE / "URL.txt").exists() and (LITE / "ACCESS-CODE.txt").exists()


def clean(text: str) -> str:
    """The text without keys, passwords and card, account or ID numbers."""
    text = _KEYS.sub("[key left out]", text)
    text = _PASSWORD.sub(lambda m: f"{m[1]}{m[2]}[left out]" if re.search(r"\d|[^\w.,;)]", m[3]) else m[0], text)
    return _LONG.sub("[number left out]", text)


def _sig(*parts: Any) -> str:
    return hashlib.sha256(json.dumps([VERSION, *parts], ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:16]


def _post(what: str, body: dict) -> dict:
    site = (LITE / "URL.txt").read_text(encoding="utf-8-sig").strip().rstrip("/")
    code = (LITE / "ACCESS-CODE.txt").read_text(encoding="utf-8-sig").strip()
    if not site.startswith("https://"):
        raise ValueError("the phone app's address must start with https://")
    req = urllib.request.Request(f"{site}/api/mine/{what}", method="POST", data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
                                 headers={"content-type": "application/json", "x-access-code": code, "user-agent": "jarvis-pc-copy"})
    with urllib.request.urlopen(req, timeout=90) as r:
        return json.loads(r.read())


# ---- what he remembers -------------------------------------------------------------------------------
def memory() -> list[dict]:
    from openjarvis.server import memory_map as mm

    g = mm.graph()
    names = {n["id"]: n["title"] for n in g["nodes"] if n["kind"] != "me"}
    near: dict[int, list[str]] = {}
    for link in g["links"]:
        for a, b in ((link["a"], link["b"]), (link["b"], link["a"])):
            if b in names and len(near.setdefault(a, [])) < 5:
                near[a].append(names[b][:60] + (f" ({link['label'][:30]})" if link["label"] else ""))
    out = []
    for n in g["nodes"]:
        if n["kind"] == "me" and n["details"].startswith("The user - everything"):
            continue
        out.append({"t": clean(n["title"])[:200], "k": mm.KINDS.get(n["kind"], "Facts"), "d": clean(n["details"])[:4000],
                    "n": "; ".join(near.get(n["id"], []))[:300]})
    known = {(x["t"] + " " + x["d"]).lower() for x in out}
    facts = Path.home() / ".openjarvis" / "memory_facts.jsonl"
    for line in facts.read_text(encoding="utf-8").splitlines() if facts.exists() else []:
        try:
            text = clean(str(json.loads(line).get("text") or "")).strip()
        except (ValueError, AttributeError):
            continue
        if text and text.lower() not in known:
            known.add(text.lower())
            out.append({"t": text[:300], "k": "Facts", "d": "", "n": ""})
    return out


# ---- notes and documents: the same index that search_notes uses -----------------------------------------
def note_files() -> dict[str, tuple[str, str]]:
    """{id: (signature, path)} of every readable file that may be copied."""
    index = DATA / "notes-index.db"
    if not index.exists():
        return {}
    con = sqlite3.connect(f"{index.as_uri()}?mode=ro", uri=True, timeout=30)
    try:
        rows = con.execute("select path, mtime, size from files where status = 'ok'").fetchall()
    finally:
        con.close()
    return {hashlib.sha256(p.encode("utf-8")).hexdigest()[:16]: (_sig(m, s), p) for p, m, s in rows if not _BAD_NAME.search(Path(p).name)}


def note_texts(paths: set[str]) -> dict[str, list[list[str]]]:
    """The words of these files. One walk through the index: looking up each file by itself took two minutes."""
    out: dict[str, list[list[str]]] = {p: [] for p in paths}
    size = dict.fromkeys(paths, 0)
    if not paths:
        return out
    con = sqlite3.connect(f"{(DATA / 'notes-index.db').as_uri()}?mode=ro", uri=True, timeout=30)
    try:
        for path, part, text in con.execute("select path, part, text from chunks order by rowid"):
            if path in out and size[path] + len(text) <= FILE_MAX:
                size[path] += len(text)
                out[path].append([part or "", clean(text)])
    finally:
        con.close()
    return out


# ---- the last 30 days of the Gmail inbox ----------------------------------------------------------------
def _hdr(v: Any) -> str:
    try:
        return re.sub(r"\s+", " ", str(email.header.make_header(email.header.decode_header(str(v or ""))))).strip()
    except Exception:  # noqa: BLE001
        return str(v or "").strip()


def _mail_text(msg: Any) -> str:
    part = msg.get_body(preferencelist=("plain", "html"))
    if part is None:
        return ""
    try:
        text = part.get_content()
    except Exception:  # noqa: BLE001 - an odd or cut-off part
        text = (part.get_payload(decode=True) or b"").decode("utf-8", "ignore")
    if part.get_content_type() == "text/html":
        text = re.sub(r"(?is)<(script|style|head).*?(</\1>|$)", " ", text)
        text = html.unescape(re.sub(r"<[^>]*>", " ", re.sub(r"(?i)<br\s*/?>|</(p|div|tr|li|h\d)>", "\n", text)))
    text = re.sub(r"[\u00ad\u034f\u200b-\u200f\u2060\ufeff]", "", text)
    text = re.sub(r"https?://([^\s/<>\"')\]]+)[^\s<>\"')\]]*", r"[link: \1]", text)
    return re.sub(r"[ \t\xa0]+", " ", re.sub(r"\s*\n\s*(\n\s*)+", "\n\n", text)).strip()


def mail_item(uid: bytes, raw: bytes) -> dict:
    msg = email.message_from_bytes(raw, policy=policy.default)
    subject, text = _hdr(msg.get("Subject")), _mail_text(msg)
    if _CODE_SUBJECT.search(subject) or _CODE_TEXT.search(text):
        text, subject = "", re.sub(r"\b(?=\w*\d)[A-Z0-9-]{4,}\b", "…", subject)
    try:
        at = int(email.utils.parsedate_to_datetime(str(msg.get("Date"))).timestamp() * 1000)
    except Exception:  # noqa: BLE001
        at = 0
    try:
        files = ", ".join(str(p.get_filename()) for p in msg.iter_attachments() if p.get_filename())
    except Exception:  # noqa: BLE001
        files = ""
    return {"i": "I" + uid.decode(), "at": at, "f": _hdr(msg.get("From"))[:160], "s": clean(subject)[:240], "b": clean(text)[:MAIL_TEXT], "a": files[:300]}


def mails() -> list[dict] | None:
    """The newest emails, newest first; None when Gmail is not set up."""
    creds = {}
    f = ROOT / "GOOGLE-ACCOUNT.txt"
    for line in f.read_text(encoding="utf-8-sig").splitlines() if f.exists() else []:
        k, eq, v = line.partition("=")
        if eq and not k.strip().startswith("#"):
            creds[k.strip().upper()] = v.strip().strip("\"'")
    if not (creds.get("GMAIL_ADDRESS") and creds.get("GMAIL_APP_PASSWORD")):      # else Jarvis's own Gmail connection (Data sources)
        try:
            d = json.loads((Path.home() / ".openjarvis" / "connectors" / "gmail_imap.json").read_text(encoding="utf-8"))
            creds = {"GMAIL_ADDRESS": str(d.get("email") or ""), "GMAIL_APP_PASSWORD": str(d.get("password") or "")}
        except (OSError, ValueError, AttributeError):
            pass
    addr, pw = creds.get("GMAIL_ADDRESS", ""), creds.get("GMAIL_APP_PASSWORD", "").replace(" ", "")
    if not addr or not pw:
        return None
    m = imaplib.IMAP4_SSL("imap.gmail.com", 993, timeout=60)
    try:
        m.login(addr, pw)
        m.select("INBOX", readonly=True)
        uids = (m.uid("SEARCH", "X-GM-RAW", f'"newer_than:{MAIL_DAYS}d"')[1][0] or b"").split()[-MAIL_MAX:]
        unread = set((m.uid("SEARCH", "X-GM-RAW", f'"is:unread newer_than:{MAIL_DAYS}d"')[1][0] or b"").split())
        for gone in set(_mails) - set(uids):
            del _mails[gone]
        new = [u for u in uids if u not in _mails]
        for i in range(0, len(new), 25):                 # the first 80 KB of each: the words, not the attachments
            for row in m.uid("FETCH", b",".join(new[i:i + 25]).decode(), "(UID BODY.PEEK[]<0.80000>)")[1]:
                uid = re.search(rb"UID (\d+)", row[0]) if isinstance(row, tuple) else None
                if uid:
                    try:
                        _mails[uid[1]] = mail_item(uid[1], row[1])
                    except Exception:  # noqa: BLE001 - one odd email must not stop the rest
                        logger.info("An email could not be read for the phone's copy", exc_info=True)
    finally:
        try:
            m.logout()
        except Exception:  # noqa: BLE001
            pass
    return sorted(({**_mails[u], **({"un": 1} if u in unread else {})} for u in uids if u in _mails), key=lambda x: -x["at"])


# ---- send what changed ----------------------------------------------------------------------------------
def run() -> dict:
    """Bring the phone's copy up to date. Returns counts only."""
    if not enabled():
        return {"skipped": "not turned on"}
    if not _lock.acquire(blocking=False):
        return {"skipped": "already running"}
    t0 = time.time()
    try:
        there = _post("state", {"files": True})
        if there.get("off"):
            last.clear()
            last.update(skipped="the copy was deleted on the phone")
            return dict(last)
        sig, files, body, out, note = there.get("sig") or {}, there.get("files") or {}, {}, {}, ""
        items = memory()
        if items and _sig(items) != sig.get("memory"):
            body["memory"] = {"sig": _sig(items), "items": items}
        try:
            box = mails()
            if box is not None:
                body["mail_at"] = int(time.time() * 1000)
                if _sig(box) != sig.get("mail"):
                    body["mail"] = {"sig": _sig(box), "items": box}
        except Exception as exc:  # noqa: BLE001 - Gmail can be away; the rest still goes
            note = f"email not read ({type(exc).__name__})"
        r = _post("put", body)
        have = note_files()
        gone = [i for i in files if i not in have] if have else []
        want = [i for i, (s, _) in have.items() if files.get(i) != s]
        texts = note_texts({have[i][1] for i in want}) if r.get("ok") else {}
        batch, size, sent = [], 0, 0

        def send() -> bool:
            nonlocal batch, size, sent, gone, r
            r = _post("put", {"notes": batch, "gone": gone})
            if not r.get("ok"):
                return False
            sent, batch, size, gone = sent + len(batch), [], 0, []
            return True

        going = bool(r.get("ok"))
        for i in want if going else ():
            s, path = have[i]
            parts = texts[path]
            n = sum(len(t.encode("utf-8")) for _, t in parts)
            if batch and (size + n > POST_MAX or len(batch) >= 60):
                going = send()
                if not going:
                    break
            batch.append({"id": i, "sig": s, "path": path, "parts": parts})
            size += n
        if going and (batch or gone):
            going = send()
        out = {"count": r.get("count"), "notes_sent": sent, "memory_sent": "memory" in body, "mail_sent": "mail" in body,
               "seconds": round(time.time() - t0, 1), **({"note": note} if note else {}),
               **({} if going else {"stopped": "deleted on the phone" if r.get("off") else "the free limit for today; the rest goes tomorrow"})}
        last.clear()
        last.update(out)
        if sent or note or not going:
            logger.warning("Phone's copy: %s", out)
        return out
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return {"skipped": f"no connection ({type(exc).__name__})"}
    finally:
        _lock.release()


def start_run() -> None:
    if enabled():
        threading.Thread(target=run, name="phone-copy", daemon=True).start()
