"""Jarvis Lite (the phone app) controlling this PC and swapping files with it (2026-12-06).

The phone reaches this server over the private Tailscale link (the same way it borrows Jarvis's
voice). Every call here must carry the Lite access code (jarvis-lite/ACCESS-CODE.txt) in the
"x-access-code" header, so a browser on the tailnet that only knows the address can't use it.

* POST /v1/lite/control {"command": ...}  lock, play_pause, next, previous, volume_up,
                                           volume_down, mute, battery
* GET  /v1/lite/status                     battery and the PC's name
* GET  /v1/lite/files?dir=<sub folder>     what is on the Desktop (only the Desktop)
* GET  /v1/lite/file?path=<file>           download one Desktop file
* PUT  /v1/lite/upload?name=<file name>    save the request body on the Desktop
* POST /v1/lite/chat {"messages": [...]}     ask the PC's full Jarvis (all tools) from the phone
"""

from __future__ import annotations

import ctypes
import hmac
import json
import os
import re
import socket
import time
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse

from openjarvis.server import ask_card

router = APIRouter(prefix="/v1/lite", tags=["lite"])

_CODE_FILE = Path(__file__).resolve().parents[4] / "jarvis-lite" / "ACCESS-CODE.txt"
_MAX_UPLOAD = 500 * 2**20
_HIDDEN = {"desktop.ini", "thumbs.db"}


def _check(request: Request) -> None:
    try:
        want = _CODE_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        raise HTTPException(status_code=503, detail="Jarvis Lite is not set up on this PC")
    got = request.headers.get("x-access-code", "")
    if not want or not hmac.compare_digest(got.encode(), want.encode()):
        raise HTTPException(status_code=401, detail="wrong access code")


def _desktop() -> Path:
    """The real Desktop folder (OneDrive moves it), from Windows itself."""
    try:
        from ctypes import wintypes

        # FOLDERID_Desktop {B4BFCC3A-DB2C-424C-B029-7FE99A87C641}, little-endian fields
        raw = bytearray(16)
        raw[0:4] = (0xB4BFCC3A).to_bytes(4, "little")
        raw[4:6] = (0xDB2C).to_bytes(2, "little")
        raw[6:8] = (0x424C).to_bytes(2, "little")
        raw[8:16] = bytes.fromhex("B0297FE99A87C641")
        guid = (ctypes.c_byte * 16).from_buffer_copy(bytes(raw))
        out = wintypes.LPWSTR()
        if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(out)) == 0:
            p = Path(out.value)
            ctypes.windll.ole32.CoTaskMemFree(out)
            if p.is_dir():
                return p
    except Exception:
        pass
    return Path.home() / "Desktop"


def _inside(rel: str) -> Path:
    """A path under the Desktop; anything that escapes it is refused."""
    root = _desktop().resolve()
    p = (root / (rel or "")).resolve()
    if p != root and root not in p.parents:
        raise HTTPException(status_code=400, detail="only the Desktop")
    return p


def _battery() -> dict:
    try:
        import psutil

        b = psutil.sensors_battery()
    except Exception:
        b = None
    if b is None:
        return {"percent": None, "plugged": None, "minutes_left": None}
    left = b.secsleft if isinstance(b.secsleft, int) and b.secsleft > 0 else None
    return {"percent": round(b.percent), "plugged": bool(b.power_plugged),
            "minutes_left": round(left / 60) if left else None}


def _battery_text() -> str:
    b = _battery()
    if b["percent"] is None:
        return "This PC has no battery reading."
    s = f"Battery {b['percent']}%"
    if b["plugged"]:
        s += ", charging" if b["percent"] < 100 else ", plugged in"
    elif b["minutes_left"]:
        h, m = divmod(b["minutes_left"], 60)
        s += f", about {h} h {m} min left" if h else f", about {m} min left"
    return s + "."


_KEYS = {"play_pause": 0xB3, "next": 0xB0, "previous": 0xB1,
         "volume_up": 0xAF, "volume_down": 0xAE, "mute": 0xAD}


def _key(vk: int, times: int = 1) -> None:
    u = ctypes.windll.user32
    for _ in range(times):
        u.keybd_event(vk, 0, 1, 0)        # KEYEVENTF_EXTENDEDKEY
        u.keybd_event(vk, 0, 1 | 2, 0)    # ... | KEYEVENTF_KEYUP
        time.sleep(0.02)


@router.post("/control")
async def control(request: Request) -> dict:
    _check(request)
    body = await request.json()
    cmd = str(body.get("command", "")).strip().lower()
    if cmd == "lock":
        ok = bool(ctypes.windll.user32.LockWorkStation())
        return {"ok": ok, "text": "PC locked." if ok else "The PC could not be locked."}
    if cmd in ("phone_clear_lock", "phone_lock", "phone_clear"):   # 2026-12-10: the PC clears/locks the phone (ADB)
        import asyncio
        from openjarvis.tools.jarvis_phone import clear_and_lock
        ok, text = await asyncio.to_thread(clear_and_lock, cmd != "phone_lock", cmd != "phone_clear")
        return {"ok": ok, "text": text}
    if cmd == "battery":
        return {"ok": True, "text": _battery_text(), "battery": _battery()}
    if cmd in _KEYS:
        _key(_KEYS[cmd], 5 if cmd in ("volume_up", "volume_down") else 1)   # 5 steps = about 10%
        return {"ok": True, "text": {"play_pause": "Play/pause pressed.", "next": "Next track.",
                                      "previous": "Previous track.", "volume_up": "Volume up.",
                                      "volume_down": "Volume down.", "mute": "Mute switched."}[cmd]}
    raise HTTPException(status_code=400, detail="unknown command")


@router.get("/status")
def status(request: Request) -> dict:
    _check(request)
    return {"ok": True, "pc": socket.gethostname(), "battery": _battery(), "battery_text": _battery_text()}


@router.get("/files")
def files(request: Request, dir: str = "") -> dict:
    _check(request)
    folder = _inside(dir)
    if not folder.is_dir():
        raise HTTPException(status_code=404, detail="no such folder")
    items = []
    for e in folder.iterdir():
        if e.name.lower() in _HIDDEN or e.name.startswith(("~$", ".")):
            continue
        try:
            st = e.stat()
            items.append({"name": e.name, "dir": e.is_dir(), "size": 0 if e.is_dir() else st.st_size,
                          "modified": int(st.st_mtime)})
        except OSError:
            continue
    items.sort(key=lambda x: (not x["dir"], -x["modified"]))
    root = _desktop().resolve()
    return {"dir": "" if folder == root else str(folder.relative_to(root)).replace("\\", "/"), "items": items[:500]}


@router.get("/file")
def file(request: Request, path: str):
    _check(request)
    p = _inside(path)
    if not p.is_file():
        raise HTTPException(status_code=404, detail="no such file")
    return FileResponse(p, filename=p.name)


_BAD = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


@router.put("/upload")
async def upload(request: Request, name: str) -> dict:
    _check(request)
    clean = _BAD.sub("_", os.path.basename(name or "")).strip(" .")[:150] or "from-phone"
    root = _desktop()
    dest = root / clean
    stem, ext = os.path.splitext(clean)
    n = 1
    while dest.exists():
        n += 1
        dest = root / f"{stem} ({n}){ext}"
    tmp = dest.with_name(dest.name + ".part")
    size = 0
    try:
        with open(tmp, "wb") as f:
            async for chunk in request.stream():
                size += len(chunk)
                if size > _MAX_UPLOAD:
                    raise HTTPException(status_code=413, detail="file too big (500 MB at most)")
                f.write(chunk)
        tmp.replace(dest)
    finally:
        if tmp.exists():
            tmp.unlink(missing_ok=True)
    return {"ok": True, "saved_as": dest.name, "size": size}


# --- Full Jarvis on the phone (2026-12-06, "add all") ----------------------------------------
# When the PC is on, the phone's chat goes to the PC's own Jarvis (all his tools: notes, files,
# email, reminders, study plans...) instead of the lighter cloud relay. Actions happen on the PC.
_PHONE_NOTE = ("The user is talking to you from the Jarvis Lite app on their phone, away from the PC. "
               "Anything you open, play or show happens on the PC screen, not the phone, so say so when it "
               "matters. Keep replies short and easy to read on a phone. Files can only be sent to the "
               "phone from the Desktop (the phone app's Files tab). Flashcards you make (make_flashcards, "
               "with open=false) are sent to the phone automatically, with a 'Study now' button.")


_CALL_NOTE = ("You are on a live PHONE CALL with the user right now; every word you write is spoken "
              "aloud. Talk the way a person does on the phone: usually one or two short sentences (under "
              "35 words), contractions, everyday words. React to what they just said, then answer. Say "
              "one thing at a time and offer the rest instead of reciting it. No lists, headings, bold, "
              "links, emoji or symbols; say times and numbers the way people say them. Don't end every "
              "turn with a question, never say 'How may I assist you', and use 'sir' only now and then. "
              "Their words come from speech recognition and may be misheard: take the likely meaning, or "
              "ask briefly if it is really unclear. Give a long answer only if they ask for the detail.")


def _cards_since(started: float) -> list[dict]:
    """Flashcards made just now -> "Study now" on the phone."""
    return [{"type": "cards", "title": d["title"], "cards": d["cards"], "pc": d["id"]} for d in _decks() if d["made"] >= started][:3]


CHECK = "Double-check the answer"         # as in answer_plan.py


def _sse(name: str, data: dict) -> str:
    return f"event: {name}\ndata: {json.dumps(data)}\n\n"


async def _with_steps(lines, started: float):
    """2026-12-24, "add the checklist to the phone app too": the PC's own answer stream (*lines*) turned into what the
    phone needs: `steps` each time the list changes, then one `done` (or `failed`: the phone's cloud Jarvis answers)."""
    reply, event, failed = "", "", False
    try:
        async for line in lines:
            if line.startswith("event: "):
                event = line[7:].strip()
            elif not line:
                event = ""
            elif line.startswith("data: ") and line != "data: [DONE]":
                data = json.loads(line[6:])
                if event == "steps":
                    yield _sse("steps", data)
                    if reply.strip() and data["steps"] and data["steps"][-1]["text"] == CHECK and data["steps"][-1]["status"] == "active":
                        yield _sse("draft", {"reply": reply.strip()})     # the check can take a while: show the answer already
                elif event == "content_reset":
                    reply = ""
                elif not event:
                    choice = (data.get("choices") or [{}])[0]
                    text = (choice.get("delta") or {}).get("content") or ""
                    failed = failed or bool(text and choice.get("finish_reason"))   # that is how an error arrives
                    reply += text
    except Exception as exc:  # noqa: BLE001
        yield _sse("failed", {"detail": f"PC Jarvis didn't answer ({type(exc).__name__})"})
        return
    if failed or not reply.strip():
        yield _sse("failed", {"detail": "PC Jarvis gave no answer"})
        return
    yield _sse("done", {"ok": True, "reply": reply.strip(), "used": ["pc"], "actions": _cards_since(started)})


@router.post("/chat")
async def chat(request: Request):
    _check(request)
    body = await request.json()
    msgs = []
    for m in (body.get("messages") or [])[-12:]:
        role = m.get("role")
        text = str(m.get("content") or "").strip()
        if role in ("user", "assistant") and text:
            msgs.append({"role": role, "content": ask_card.clip(text, 6000)})
    if not msgs or msgs[-1]["role"] != "user":
        raise HTTPException(status_code=400, detail="no question")
    note = _PHONE_NOTE + ("\n" + _CALL_NOTE if body.get("call") else "")     # a spoken call: short, natural turns
    msgs.insert(0, {"role": "system", "content": note})
    try:                                     # the memory map learns from phone questions too (2026-12-08)
        from openjarvis.server import memory_map
        memory_map.note_phone_message(msgs[-1]["content"])
    except Exception:  # noqa: BLE001
        pass
    model = getattr(request.app.state, "model", None) or "nvidia/nemotron-3.5-bolt-e4b"
    import httpx

    port = request.url.port or 8000
    started = time.time() * 1000 - 2000
    url = f"http://127.0.0.1:{port}/v1/chat/completions"
    cards = bool(body.get("cards")) and not body.get("call")     # this phone app can draw a question with options (2026-12-25)
    if body.get("steps") and not body.get("call"):
        async def lines():
            async with httpx.AsyncClient(timeout=300) as client:
                async with client.stream("POST", url, json={"model": model, "messages": msgs, "stream": True, "live_steps": True, "cards": cards}) as r:
                    r.raise_for_status()
                    async for line in r.aiter_lines():
                        yield line
        return StreamingResponse(_with_steps(lines(), started), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache"})
    try:
        async with httpx.AsyncClient(timeout=300) as client:
            r = await client.post(url, json={"model": model, "messages": msgs, "stream": False, "cards": cards})
        r.raise_for_status()
        reply = (r.json()["choices"][0]["message"].get("content") or "").strip()
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"PC Jarvis didn't answer ({type(exc).__name__})")
    if not reply:
        raise HTTPException(status_code=502, detail="PC Jarvis gave an empty answer")
    return {"ok": True, "reply": reply, "used": ["pc"], "actions": _cards_since(started)}


# --- Flash cards on the phone (2026-12-09): the decks Jarvis made on the PC (JARVIS\Study) ------
def _decks() -> list[dict]:
    try:
        from openjarvis.tools.jarvis_study import flashcard_decks
        return flashcard_decks()
    except Exception:  # noqa: BLE001
        return []


@router.get("/flashcards")
def flashcards(request: Request) -> dict:
    _check(request)
    return {"decks": _decks()[:200]}
