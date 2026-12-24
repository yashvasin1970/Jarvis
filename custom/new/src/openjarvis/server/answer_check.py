"""Double-check hard answers with a second, different AI model (2026-12-17).

The user picked "Double-checks his own answers" first ("1 3 4 5 6 2"). When a chat answer came from the big
model (a hard question, see model_router.py), a second model from a different family reads the question and
the answer and looks for real mistakes: wrong facts, wrong code, wrong maths, misleading claims. If it finds
one, a short correction is added under the answer ("Double-check: ..."); if the answer is fine, nothing is
added. Every check is logged to logs/answer-check.log. Switch off: create data/answer-check-off.txt.
"""

from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[4]
LOG = ROOT / "logs" / "answer-check.log"
OFF = ROOT / "data" / "answer-check-off.txt"
# A different family from the one that wrote the answer catches different mistakes.
CHECK_FOR_QWEN = ("nvidia/nemotron-3.5-super-vl-120b-a12b", "nvidia/nemotron-3.5-lightning-30b-a3b")
CHECK_FOR_NEMOTRON = ("qwen/qwen4-35b-a3b", "nvidia/nemotron-3.5-super-vl-120b-a12b")

# Everyday answers: the quick checkers (24-12: Qwen gave no answer for 45 s; this one took about 5 s)
CHECK_FAST = ("nvidia/nemotron-3.5-super-vl-120b-a12b", "nvidia/nemotron-3.5-lightning-30b-a3b")
MAX_WAIT = 35.0             # the chat never waits longer than this for a check

PROMPT = (
    "You are a strict, careful reviewer. Below is a user's question and an assistant's answer. Check the answer "
    "for REAL mistakes only: wrong facts, wrong or non-compiling code, wrong maths or logic, or a claim that "
    "would mislead the user. Ignore style, length, tone and small omissions.\n"
    "Assume any live information (time, web, the user's own files) is right: you can't see it.\n"
    "If the answer has no real mistake, reply with exactly: OK\n"
    "If it has one, reply with 'FIX:' followed by at most 3 short sentences saying what is wrong and what is "
    "right. Do not repeat the whole answer.")


def _log(line: str) -> None:
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with LOG.open("a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + line + "\n")
    except OSError:
        pass


# 2026-12-24: everyday answers too, when a mistake would matter (study, maths, code, health, money, "is it true")
MATTERS = re.compile(
    r"\b(explain|why|how (does|do|is|are|to)|prove|derive|solve|calculate|formula|equation|integrate|differentiate|"
    r"difference between|define|definition|what (is|are) (a|an|the) |code|program|function|algorithm|pointer|complexity|"
    r"exam|is it (true|safe)|dose|medicine|symptom|interest rate|tax)\b", re.I)
LIVE = re.compile(r"\b(weather|news|today|tomorrow|email|mail|calendar|remind|files?|folder|battery|screen|price|score|my)\b|"
                  r"Note for Jarvis: the user was", re.I)


def worth_it(question: str, answer: str) -> bool:
    """A factual answer from the everyday model that a checker can judge without seeing the user's PC or the web."""
    q = re.sub(r"\(Note for Jarvis: (?!the user was).*?\)\s*$", "", question, flags=re.S)
    return bool(len(answer) >= 300 and MATTERS.search(q) and not LIVE.search(q) and not re.search(r"https?://|[A-Z]:\\", answer))


def wanted(model: str, question: str, answer: str) -> bool:
    """Check only answers to hard questions (Qwen or the 550B brain), long enough to be worth it."""
    if OFF.exists() or not question or not answer or len(answer) < 200:
        return False
    try:
        from openjarvis.server.command_router import BIG_MODEL
        from openjarvis.server.model_router import CHAT_BIG
    except Exception:  # noqa: BLE001
        return False
    return model in (BIG_MODEL, CHAT_BIG) or worth_it(question, answer)


def check(engine: Any, question: str, answer: str, model: str = "") -> str:
    """'' when the answer looks right (or no checker answered), else a short correction to show."""
    from openjarvis.core.types import Message, Role

    msgs = [Message(role=Role.SYSTEM, content=PROMPT),
            Message(role=Role.USER, content=f"QUESTION:\n{question[:4000]}\n\nANSWER:\n{answer[:12000]}")]
    t0 = time.time()
    try:
        from openjarvis.server.command_router import BIG_MODEL
    except Exception:  # noqa: BLE001
        BIG_MODEL = ""
    checkers = CHECK_FOR_QWEN if model.startswith("qwen/") else CHECK_FOR_NEMOTRON if model == BIG_MODEL else CHECK_FAST
    for model in checkers:
        try:
            out = engine.generate(msgs, model=model, temperature=0.0, max_tokens=2500)
            text = (out.get("content") if isinstance(out, dict) else str(out)) or ""
            text = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
        except Exception as exc:  # noqa: BLE001
            _log(f"checker {model} failed ({exc.__class__.__name__})")
            continue
        if not text:
            continue
        if re.match(r"^\W*OK\W*$", text, re.I) or not re.search(r"\bFIX\s*:", text, re.I):
            _log(f"OK ({model}, {time.time() - t0:.1f} s) {question[:80]!r}")
            return ""
        fix = " ".join(re.split(r"\bFIX\s*:", text, maxsplit=1, flags=re.I)[1].split())[:700]
        _log(f"FIX ({model}, {time.time() - t0:.1f} s) {question[:80]!r}: {fix[:200]}")
        return fix
    return ""
