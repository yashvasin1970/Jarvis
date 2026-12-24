"""Chats shared between the PC and the phone (2026-12-01, "Continue on phone").

The web app used to keep chats only in the browser that showed them (localStorage), so the phone
(the same app over Tailscale) saw an empty list. Now every device sends its chats here and asks
for what changed elsewhere (frontend: src/lib/chatSync.ts). Stored as one JSON file per chat in
~/.openjarvis/chats; deleted chats leave a small marker in chats/deleted so the delete reaches
the other devices too. The newer copy (the chat's own updatedAt) wins.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from pathlib import Path
from typing import Any, Dict

from fastapi import APIRouter, HTTPException, Request

from openjarvis.core.paths import get_config_dir

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/v1/chats", tags=["chats"])

_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_MAX = 25 * 2**20
_lock = threading.Lock()


def _dir() -> Path:
    d = get_config_dir() / "chats"
    (d / "deleted").mkdir(parents=True, exist_ok=True)
    return d


def _check(chat_id: str) -> None:
    if not _ID.match(chat_id or ""):
        raise HTTPException(status_code=400, detail="bad chat id")


def _read(p: Path) -> Dict[str, Any] | None:
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _write(p: Path, data: Dict[str, Any]) -> None:
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    tmp.replace(p)


@router.get("/sync")
async def sync(since: float = 0.0):
    """Chats and deletions that reached the server after `since` (the server's own clock)."""
    now = time.time()
    d = _dir()
    chats, deleted = [], []
    with _lock:
        for p in d.glob("*.json"):
            c = _read(p)
            if c and float(c.get("_server_ts", 0)) > since:
                chats.append({k: v for k, v in c.items() if k != "_server_ts"})
        for p in (d / "deleted").glob("*.json"):
            t = _read(p)
            if t and float(t.get("_server_ts", 0)) > since:
                deleted.append({"id": p.stem, "at": t.get("at", 0)})
    return {"now": now, "chats": chats, "deleted": deleted}


@router.put("/{chat_id}")
async def save(chat_id: str, request: Request):
    _check(chat_id)
    body = await request.body()
    if len(body) > _MAX:
        raise HTTPException(status_code=413, detail="chat too large")
    try:
        conv = json.loads(body)
    except ValueError:
        raise HTTPException(status_code=400, detail="not JSON") from None
    if not isinstance(conv, dict) or conv.get("id") != chat_id or not isinstance(conv.get("messages"), list):
        raise HTTPException(status_code=400, detail="not a chat")
    d = _dir()
    with _lock:
        tomb = _read(d / "deleted" / f"{chat_id}.json")
        if tomb and float(tomb.get("at", 0)) >= float(conv.get("updatedAt", 0)):
            return {"ok": False, "reason": "deleted"}           # deleted elsewhere after this edit
        cur = _read(d / f"{chat_id}.json")
        if cur and float(cur.get("updatedAt", 0)) > float(conv.get("updatedAt", 0)):
            return {"ok": False, "reason": "newer copy on the server"}
        conv["_server_ts"] = time.time()
        _write(d / f"{chat_id}.json", conv)
        (d / "deleted" / f"{chat_id}.json").unlink(missing_ok=True)
    return {"ok": True}


@router.delete("/{chat_id}")
async def delete(chat_id: str, at: float = 0.0):
    _check(chat_id)
    d = _dir()
    at = at or time.time() * 1000
    with _lock:
        cur = _read(d / f"{chat_id}.json")
        if cur and float(cur.get("updatedAt", 0)) > at:
            return {"ok": False, "reason": "edited again after the delete"}
        (d / f"{chat_id}.json").unlink(missing_ok=True)
        _write(d / "deleted" / f"{chat_id}.json", {"at": at, "_server_ts": time.time()})
    return {"ok": True}
