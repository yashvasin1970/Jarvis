"""The grey suggestion in the message box: what the user will probably ask next (2026-12-25, "add this feature to him", a
picture of a typing box with a grey line in it, ready to be used).

* After each answer a quick side model guesses the next message in the user's own words. The box shows it in grey; Tab (or a tap
  on the phone) puts it in the box. Nothing is ever sent by itself.
* On the empty home page no model is asked: something the user has typed around this time on other days comes back in their own
  words (frontend/src/lib/nextMessage.ts).
* No obvious next message = no suggestion. Never something that sends, buys, shares or deletes, and nothing private.
* The phone app uses the same prompt and rules in the cloud (jarvis-lite/build.py reads PROMPT, BAD and RISKY from here).

Off switch: Settings > "Suggest my next message", or create data/next-message-off.txt.
"""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Request

ROOT = Path(__file__).resolve().parents[4]
OFF = ROOT / "data" / "next-message-off.txt"
# test with 11 sample chats (25-12): Super guessed well in 0.4-1.4 s; Lightning was as fast but often copied the example or missed the point
MODELS = ("nvidia/nemotron-3.5-super-vl-120b-a12b", "nvidia/nemotron-3.5-lightning-30b-a3b")

PROMPT = (
    "You guess the next message a person will type to their assistant, for a grey suggestion in their empty message box.\n"
    "Write it exactly as THIS person would type it: their language, their style (lower case if they write that way), 2 to 10 words, "
    "one line, no quotes, no full stop.\n"
    "Good guesses, best first: the next step they clearly need after the last answer; checking that something really worked; "
    "the obvious follow-up question. Mind the time now: if something was due to happen before now, they want to know whether it did. Be specific: use the names and things from the conversation, never just \"tell me more\". It must "
    "make sense without any extra words from them.\n"
    "Never: thanks, praise, yes, ok or no; a question the assistant would ask; something already answered; anything that sends, "
    "buys, books, pays, shares or deletes (guess a harmless look or question about it instead); passwords or private details; facts "
    "that are not in the conversation.\n"
    "Reply with JSON only: {\"finished\": true or false, \"need\": \"what they need next, in a few words\", \"message\": \"...\"}\n"
    "finished = true when they have what they wanted: after a thank you or goodbye, after a simple fact, or when nothing stands out. "
    "Then message is \"\". Never repeat something the assistant says it has already done.")
# said by an assistant, not by the user, or no message at all
BAD = (r"^\W*(none|n/a|null|yes|yeah|yep|ok(ay)?|no|nope|sure|thanks?|thank you|great|perfect|nice|hi|hello|hey|good (morning|afternoon|evening|night))\b\W*$"
       r"|^\W*(thanks|thank you|sure|certainly|of course|would you like|do you want|shall i|should i help|let me (know|check|look)|i can |i'll |i will |i have |here (is|are)|"
       r"how (can|may) i|is there anything|anything else|the user|next message|suggestion)\b|\bsir\b")
RISKY = (r"\b(delete|erase|wipe|uninstall|format|remove (all|every|my)|send|forward|post|publish|share|pay|buy|order|purchase|book|"
         r"transfer|donate|subscribe|unsubscribe|password|passcode|otp|pin|cvv|shut ?down|factory reset)\b")

router = APIRouter()


def tidy(text: str, earlier: list[str] | None = None) -> str:
    """The model's guess, or '' when it is not a usable message."""
    t = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S)
    try:
        d = json.loads(t[t.index("{"):t.rindex("}") + 1])
        t = "" if d.get("finished") is True else str(d.get("message") or "")
    except (ValueError, AttributeError):
        return ""
    t = " ".join(t.split()).strip("\"'`*\u201c\u201d\u2018\u2019 ").rstrip(".")
    if not 3 <= len(t) <= 90 or len(t.split()) > 14 or re.search(BAD, t, re.I) or re.search(RISKY, t, re.I) or re.search(r"[<>{}\[\]|]|https?:", t):
        return ""
    # "phone number is 9876543210": nobody had said that number, and one tap would have put it on a website (30-12)
    said = re.sub(r"[\s()+-]", "", " ".join(earlier or []).lower())
    if any(re.sub(r"[\s()+-]", "", x.lower()) not in said for x in re.findall(r"\+?\d[\d\s()-]{4,}\d|\S+@\S+", t)):
        return ""
    plain = re.sub(r"\W+", " ", t.lower()).strip()
    return "" if any(re.sub(r"\W+", " ", e.lower()).strip() == plain for e in (earlier or [])) else t


def question(messages: list[dict], now: str) -> tuple[str, list[str]] | None:
    """(what the side model reads, what the user said before), or None when there is nothing to guess."""
    if not messages or messages[-1].get("role") != "assistant" or "```ask" in str(messages[-1].get("content") or ""):
        return None                                               # nothing yet, still busy, or he asked: the card has the answers
    said = [str(m.get("content") or "") for m in messages if m.get("role") == "user"]
    talk = "\n\n".join(("PERSON: " if m.get("role") == "user" else "ASSISTANT: ")
                       + (lambda c: c if len(c) <= 1200 else c[:700] + " [...] " + c[-450:])(str(m.get("content") or "").strip())
                       for m in messages[-8:])
    return f"Time now: {now}\n\nTHE CONVERSATION SO FAR\n{talk}\n\nThe person's next message:", said


def guess(engine: Any, messages: list[dict], now: str = "") -> str:
    from openjarvis.core.types import Message, Role

    asked = None if OFF.exists() else question(messages, now)
    if asked is None:
        return ""
    user, said = asked
    for model in MODELS:
        try:
            out = engine.generate([Message(role=Role.SYSTEM, content=PROMPT), Message(role=Role.USER, content=user)], model=model,
                                  temperature=0.2, max_tokens=120, chat_template_kwargs={"enable_thinking": False})
        except Exception:  # noqa: BLE001
            continue
        return tidy((out.get("content") if isinstance(out, dict) else str(out)) or "", said)
    return ""


@router.post("/v1/next-message")
async def next_message(request: Request) -> dict:
    d = await request.json()
    rows = [m for m in (d.get("messages") or []) if isinstance(m, dict) and m.get("role") in ("user", "assistant")][-8:]
    try:
        text = await asyncio.wait_for(asyncio.to_thread(guess, request.app.state.engine, rows, str(d.get("now") or "")[:80]), 12)
    except (TimeoutError, asyncio.TimeoutError):
        text = ""
    return {"text": text}
