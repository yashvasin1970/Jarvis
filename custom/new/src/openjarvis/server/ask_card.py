"""Question cards (2026-12-25, the user, with a picture: "when jarvis wants have multiple options and want my opinion make
him ask like this"): the question, the options A, B, C with a line about each, his own pick marked "Recommended", and
"Something else" to type or say anything.

In an answer a card is a small block of plain text, so every part of Jarvis can read it:

    ```ask
    Can I close the frozen program? The autopilot waits for it.
    A. Yes, close it (recommended)
    Only the frozen program is closed; the autopilot then goes on.
    B. No, I'll do it
    Restart the PC when it suits you.
    ```

* He writes the block himself (SOUL.md says when and how).
* When his browser job needs the user, that question becomes a card by itself (jarvis_browser.card).
* When he lists options in normal words and asks which one, a quick side model turns that part into a card.
* The chat window (AskCard.tsx) and the phone app draw it. Everything else - the voice bar, WhatsApp, older apps - gets
  the same question in normal sentences.

Off switch: create data/ask-cards-off.txt (then he asks in normal sentences everywhere). Log: logs/ask-card.log.
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[4]
LOG = ROOT / "logs" / "ask-card.log"
OFF = ROOT / "data" / "ask-cards-off.txt"
SIDE_MODELS = ("nvidia/nemotron-3.5-lightning-30b-a3b", "nvidia/nemotron-3.5-super-vl-120b-a12b")
MAX_WAIT = 12.0                              # the answer is on screen already: never hold the chat up longer than this

BLOCK = re.compile(r"[ \t]*```[ \t]*ask\b[^\n]*\n(.*?)(?:\n[ \t]*```[ \t]*(?=\n|\Z)|```[ \t]*(?=\n|\Z)|\Z)", re.S | re.I)
OPTION = re.compile(r"^\s*(?:[-*•]\s+)?(?:\*\*|__)?\(?([A-Ha-h]|[1-8])(?:\*\*|__)?\s?[.):](?:\*\*|__)?\s+(\S.*)$")
BEST = re.compile(r"\s*[(\[]\s*(?:i(?:'d| would)? )?(?:recommend(?:ed)?|my (?:pick|choice)|best (?:choice|pick|option))\s*[)\]]|\s+[-–—]\s*recommended\s*$", re.I)
OTHER = re.compile(r"^\W*(something|anything) else\b|^\W*(other|none of (these|those|the above))\W*$", re.I)


def _log(line: str) -> None:
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        if LOG.exists() and LOG.stat().st_size > 300_000:
            LOG.replace(LOG.with_suffix(".old.log"))
        with LOG.open("a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + line + "\n")
    except OSError:
        pass


def _bare(text: Any) -> str:
    """One line without markdown."""
    t = re.sub(r"\[([^\]]+)\]\([^)\s]*\)", r"\1", str(text or ""))
    t = re.sub(r"\*\*|__|`|^\s*#{1,6}\s+", "", t, flags=re.M)
    return " ".join(t.split())


def card(question: Any, options: Any) -> dict | None:
    """A checked card, or None when there is nothing to choose."""
    q, out = _bare(question)[:700], []
    for o in options if isinstance(options, (list, tuple)) else []:
        o = {"title": o} if isinstance(o, str) else o if isinstance(o, dict) else {}
        raw, detail = _bare(o.get("title")), _bare(o.get("detail"))
        title = BEST.sub("", raw).strip(" .") if BEST.search(raw) else raw
        best = bool(o.get("best")) or title != raw and bool(BEST.search(raw)) or bool(BEST.search(detail))
        detail = BEST.sub("", detail).strip()
        if not detail and len(title) > 48:                   # "Title - what it means" on one line
            m = re.match(r"(.{2,60}?)\s*(?: [-–—] |: |\. )\s*(.{4,})$", title)
            title, detail = (m[1], m[2]) if m else (title, "")
        title = title.rstrip(".")
        if title and not OTHER.match(title) and title.lower() not in [x["title"].lower() for x in out]:
            out.append({"title": title[:110], "detail": detail[:300], "best": best and not any(x["best"] for x in out)})
    return {"question": q, "options": out[:6]} if len(q) >= 3 and len(out) >= 2 else None


def parse(body: str) -> dict | None:
    """The text between ```ask and ``` -> a card."""
    head: list[str] = []
    options: list[dict] = []
    for line in str(body or "").strip().splitlines():
        m = OPTION.match(line)
        if m and m[1].upper() in (chr(65 + len(options)), str(len(options) + 1)):
            options.append({"title": m[2], "detail": ""})
        elif options:
            options[-1]["detail"] += " " + line.strip()
        else:
            head.append(line)
    return card(" ".join(head), options)


def block(c: dict) -> str:
    lines = [c["question"]]
    for i, o in enumerate(c["options"]):
        lines.append(f"{chr(65 + i)}. {o['title']}" + (" (recommended)" if o["best"] else ""))
        if o["detail"]:
            lines.append(o["detail"])
    return "```ask\n" + "\n".join(lines) + "\n```"


def say(c: dict) -> str:
    """The same question in normal sentences, for the voice bar and for apps that can't draw a card."""
    full = sum(len(o["title"]) + len(o["detail"]) for o in c["options"]) <= 420
    lines = [c["question"]]
    for i, o in enumerate(c["options"]):
        end = "" if re.search(r"[.!?]$", o["title"]) else "."
        lines.append(f"{chr(65 + i)}: {o['title']}" + (" (recommended)" if o["best"] else "") + end + (f" {o['detail']}" if o["detail"] and full else ""))
    return "\n".join(lines)


def take(text: str) -> tuple[str, dict | None]:
    """(the answer without its card, the card). A block that isn't a proper card becomes normal text again."""
    found: list[dict] = []

    def one(m: re.Match) -> str:
        c = parse(m[1])
        if c is None:
            return m[1].strip()
        found.append(c)
        return f"\x00{len(found) - 1}\x00"
    rest = BLOCK.sub(one, text or "")
    for i, c in enumerate(found):                            # one card for each answer: the last one
        rest = rest.replace(f"\x00{i}\x00", "" if i == len(found) - 1 else say(c))
    return re.sub(r"\n{3,}", "\n\n", rest).strip() if found or rest != text else text, found[-1] if found else None


def clip(text: str, room: int) -> str:
    """Shorten a message, but never cut its card off."""
    if len(text) <= room:
        return text
    rest, c = take(text)
    tail = "\n\n" + block(c) if c else ""
    return rest[:max(0, room - len(tail))] + tail


# ------------------------------------------------------------------------------------------------ options in normal words
ASKS = re.compile(r"\b(which (one|of (these|those|them|the)|option|do you|would you|should|version|way|approach|plan)|would you (like|prefer|rather)|do you (want|prefer)|"
                  r"should i|shall i|want me to|what would you like|how (would you like|do you want|should i)|your (call|choice|pick|decision)|"
                  r"(tell me|let me know|say) which|pick (one|a)|choose (one|a|between)|can i|may i|is it ok(ay)?)\b", re.I)
IDLE = re.compile(r"\b(something else|anything else|move on|leave it|another (topic|question|subject)|that('s| is) (all|enough)|stop here|(more|further) (details?|information|info|about|on)|(go|dig) (into|deeper)|(hear|know|learn|read|see) more|expand on|elaborate)\b", re.I)      # "shall we move on?" is an offer, not a choice
LISTED = re.compile(r"^\s*(?:[-*•]|\(?(?:\d|[A-Fa-f])[.):])\s+\S", re.M)


def asks_to_choose(answer: str) -> bool:
    """The answer ends with a question between things (cheap test; the side model decides)."""
    parts = [p for p in re.split(r"\n\s*\n", (answer or "").strip()) if p.strip()]
    if not parts or "```" in answer[-1500:]:
        return False
    tail = "\n".join(parts[-3:])[-1500:]
    asked = [s for s in re.split(r"(?<=[?!.:])\s+|\n", tail) if ASKS.search(s) and not IDLE.search(s) and ("?" in s or re.search(r"which|your (call|choice|pick|decision)|pick|choose", s, re.I))]
    if not asked:
        return False
    return len(LISTED.findall("\n".join(parts[-4:]))) >= 2 or any(re.search(r"\bor\b", s, re.I) for s in asked)


PROMPT = """You turn the end of an assistant's reply into a question card with buttons. The parts of the reply are numbered.

If the reply ends by asking the user to choose between 2 to 5 things, or it can't go on without the user's yes, reply with JSON only:
{"from": 3, "question": "...", "options": [{"title": "...", "detail": "...", "best": false}]}
- from: the number of the first part that belongs to the question or to the list of options. The parts before it stay as they are.
- question: what the user has to decide and the one or two facts they need for it, in the reply's own words and language. 1 to 3 sentences.
- options: only the choices the reply itself offers. title: 1 to 7 words, what the user would say. detail: one short sentence from the reply about what it means or what happens then, "" if the reply says nothing about it. best: true only for one the reply itself recommends.

Reply with {"from": 0} when it is a quiz or test question, only a polite offer after a finished answer ("Would you like me to explain more, or is that enough?"), a question about something only the user knows (a name, a date, an address), or no question."""


def from_words(answer: str, engine: Any) -> tuple[str, dict | None]:
    """Options written in normal words -> (the answer without them, a card)."""
    from openjarvis.core.types import Message, Role

    parts = [p for p in re.split(r"\n\s*\n", answer.strip()) if p.strip()]
    first = max(0, len(parts) - 14)
    shown = "\n\n".join(f"[{i + 1}] {p[:1500]}" for i, p in enumerate(parts) if i >= first)
    msgs = [Message(role=Role.SYSTEM, content=PROMPT), Message(role=Role.USER, content=shown[-9000:])]
    t0 = time.time()
    for model in SIDE_MODELS:
        if time.time() - t0 > MAX_WAIT - 4:
            break
        try:
            out = engine.generate(msgs, model=model, temperature=0.0, max_tokens=700, chat_template_kwargs={"enable_thinking": False})
            text = re.sub(r"<think>.*?</think>", "", (out.get("content") if isinstance(out, dict) else str(out)) or "", flags=re.S)
            d = json.loads(text[text.index("{"):text.rindex("}") + 1], strict=False)
            at = int(d.get("from") or 0)
        except Exception as exc:  # noqa: BLE001
            _log(f"{model.split('/')[-1]} failed ({type(exc).__name__}, {time.time() - t0:.1f}s)")
            continue
        c = card(d.get("question"), d.get("options")) if 1 <= at <= len(parts) else None
        if c is None or not _honest(c, answer):
            _log(f"no card from the words ({time.time() - t0:.1f}s)")
            return answer, None
        _log(f"card from the words: {len(c['options'])} options ({time.time() - t0:.1f}s)")
        gone = "\n\n".join(parts[at - 1:])
        kept = len(c["question"]) + sum(len(o["title"]) + len(o["detail"]) for o in c["options"])
        return (answer if len(gone) > 2 * kept + 200 else "\n\n".join(parts[:at - 1])), c      # never lose what he said
    return answer, None


def _honest(c: dict, answer: str) -> bool:
    """Every option was really in the answer."""
    have = set(re.findall(r"\w+", answer.lower()))
    for o in c["options"]:
        words = [w for w in re.findall(r"\w+", o["title"].lower()) if len(w) > 2 and w not in ("yes", "the", "and", "not", "don", "please", "keep", "leave", "this", "that", "now")]
        if words and sum(w in have for w in words) < len(words) / 2:
            return False
    return True


# ------------------------------------------------------------------------------------------------ the finished answer
def finish(answer: str, cards: bool = False, engine: Any = None) -> str:
    """The answer as it goes out: with its card at the end, or the question in normal sentences (*cards* = the app can
    draw them)."""
    cards = cards and not OFF.exists()
    text, c = take(answer or "")
    web = None
    try:
        from openjarvis.tools import jarvis_browser

        web = jarvis_browser.card()
    except Exception:  # noqa: BLE001 - no browser worker here
        pass
    if web:
        c = web
        if web["question"] in " ".join(text.split()):        # he asked it himself as well
            text = re.sub(r"\s+".join(map(re.escape, web["question"].split())), "", text).strip()
    elif c is None and cards and engine is not None and asks_to_choose(text):
        text, c = from_words(text, engine)
    if c is None:
        return text
    return (text.strip() + "\n\n" + (block(c) if cards else say(c))).strip()
