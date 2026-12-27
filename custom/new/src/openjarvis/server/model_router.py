"""Automatic model choice for each chat message, learned from the user (2026-12-17).

The user: "make it automatic, learn which question needs which model and do accordingly".

Jarvis has two brains on NVIDIA:
  FAST = his everyday model (nemotron-3.5-bolt-e4b, ~1-2 s) - quick questions and PC commands
  BIG  = CHAT_BIG (Qwen 4, slower, thinks before it answers) - hard questions
"Think hard" = BIG with three times the room to think (room_for), used even when the question looks easy.

For every message route() decides, in this order:
  1. the user asked for it: "think hard / carefully / in depth / deeply"            -> BIG
     "quick / quickly / short answer / briefly"                                       -> FAST
  2. a complaint about the last answer ("that's wrong", "explain better", "try again", "not what I asked"...)
     while the last answer came from FAST -> this message goes to BIG, and the LAST question is learned as
     "needs the big model"; "too long / too slow / just tell me" after a BIG answer -> learned as "fast is fine"
  3. learned: a question that shares enough words with one learned before goes the learned way
  4. rules: short PC commands and small talk -> FAST; "explain why / step by step / compare / write code /
     essay / analyse / prove / plan..." or a long, complex message (OpenJarvis's complexity score) -> BIG
  5. otherwise FAST

What it learned is kept in OpenJarvis/data/model-router.json (at most 300 examples); every choice is logged
to logs/model-router.log. Only messages sent with Jarvis's default model are routed - a model picked by hand
in the chat's model list is left alone.
"""

from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path

# 2026-12-25 test (12 hard maths and code questions with known answers): Qwen 4 solved 11 and Nemotron Super 10, neither gave
# a wrong answer, but Super needed about twice the time and room, and a chat answer has only 4,096 tokens.
CHAT_BIG = "qwen/qwen4-35b-a3b"          # hard chat questions: strong and fast, calls tools well
# "think hard" used Nemotron Ultra 550B until NVIDIA closed it to this account (404); now Qwen with more room.
HARD_ROOM = 12_000

ROOT = Path(__file__).resolve().parents[4]                       # OpenJarvis
STATE = ROOT / "data" / "model-router.json"
LOG = ROOT / "logs" / "model-router.log"
_LOCK = threading.Lock()
_last: dict = {}                                                 # the previous routed message

ASK_BIG = re.compile(r"\b(think (hard|harder|carefully|deeply|it through)|in (depth|detail)|deep(ly)? (dive|explain)"
                     r"|use (your|the) big (brain|model)|be thorough)\b", re.I)
ASK_FAST = re.compile(r"(^\W*quick\b|\b(quickly|quick (answer|question|one)|short answer|briefly|in short|"
                      r"in one line|tl;?dr)\b)", re.I)
COMPLAIN = re.compile(r"^\W*(no[,.!]|nope|wrong|that'?s (wrong|not (right|correct|it|what))|not (right|correct|what i "
                      r"(asked|meant))|incorrect|you'?re wrong|try again|explain (it )?(better|again|more)|i (still )?"
                      r"don'?t (get|understand)|that doesn'?t (work|make sense)|it doesn'?t work|still (wrong|not))", re.I)
TOO_MUCH = re.compile(r"^\W*(too (long|slow|much)|just (tell|give) me|shorter|keep it short|faster)", re.I)
QUICK = re.compile(r"^\W*(hi|hello|hey|thanks|thank you|ok(ay)?|good (morning|night|evening)|open|close|play|pause|"
                   r"stop|resume|next|volume|mute|unmute|lock|shut ?down|restart|sleep|set (a |an )?(timer|alarm|"
                   r"reminder)|remind me|what'?s the (time|date|weather)|what time|weather|call|send|take a "
                   r"screenshot|screenshot|turn (on|off)|search for|google)\b", re.I)
HARD = re.compile(r"\b(explain (why|how)|why (does|do|is|are|did)|how (does|do) .{3,40} work|step[- ]by[- ]step|"
                  r"compare|comparison|difference between|pros and cons|analy[sz]e|analysis|prove|proof|derive|"
                  r"debug|fix (my|this|the) (code|program|bug)|write (a|an|the|me a) (program|code|function|script|"
                  r"essay|report|letter|story|article|plan)|algorithm|complexity|optimi[sz]e|strategy|plan (for|my)|"
                  r"evaluate|critique|review (my|this)|summari[sz]e (this|the|my)|solve|calculate .{10,}|"
                  r"what (would|should) (i|you)|how is .{3,40} doing|implications|in detail)\b", re.I)
STOP = set("""the a an and or but if then than that this these those what which who whom whose when where why how
is are was were be been being do does did have has had i me my you your it its of to in on at for with about from
by as into like can could would should will just please tell give show make get want need know think jarvis sir
there their them they he she his her we our us not no yes some any more most very really also""".split())


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9+#]{3,}", (text or "").lower()) if w not in STOP}


def _load() -> dict:
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"examples": [], "counts": {}}


def _save(st: dict) -> None:
    try:
        STATE.parent.mkdir(parents=True, exist_ok=True)
        STATE.write_text(json.dumps(st, indent=1, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def _log(line: str) -> None:
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with LOG.open("a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + line + "\n")
    except OSError:
        pass


def _learn(st: dict, query: str, want: str, why: str) -> None:
    words = sorted(_words(query))
    if len(words) < 2:
        return
    ex = [e for e in st.get("examples", []) if set(e["words"]) != set(words)]
    ex.append({"words": words, "want": want, "why": why, "q": query[:120], "t": int(time.time())})
    st["examples"] = ex[-300:]
    _log(f"LEARNED {want.upper()}: {query[:100]!r} ({why})")


def _learned_choice(st: dict, query: str) -> tuple[str, str] | None:
    w = _words(query)
    if len(w) < 2:
        return None
    best, best_score = None, 0.0
    for e in st.get("examples", []):
        ew = set(e["words"])
        common = len(w & ew)
        need = 1 if min(len(ew), len(w)) <= 2 else 2          # short questions: one strong shared word is enough
        if common < need or (common == 1 and max(len(x) for x in (w & ew)) < 4):
            continue
        score = common / max(1, min(len(ew), len(w)))
        if score >= 0.5 and score > best_score:
            best, best_score = e, score
    if best:
        return best["want"], f"like an earlier question ({best['q'][:50]!r})"
    return None


def decide(query: str, tier: str = "") -> tuple[str, str]:
    """('big' | 'fast', reason) for one message, learning from complaints about the previous answer."""
    q = " ".join(str(query or "").split())
    with _LOCK:
        st = _load()
        prev = dict(_last)
        recent = prev and time.time() - prev.get("t", 0) < 15 * 60
        choice = None
        if ASK_BIG.search(q):
            choice = ("ultra", "you asked me to think hard - the big brain, with more room to think")
            if recent and len(_words(q)) < 3 and prev.get("q"):          # "think harder" about the last one
                _learn(st, prev["q"], "big", "you asked me to think harder about it")
        elif ASK_FAST.search(q):
            choice = ("fast", "you asked for a quick answer")
        elif recent and COMPLAIN.search(q):
            if prev.get("want") == "fast":
                _learn(st, prev["q"], "big", "you weren't happy with the quick answer")
                choice = ("big", "the quick answer wasn't good enough - trying with the big brain")
            else:
                choice = ("big", "a follow-up on a hard question")
        elif recent and TOO_MUCH.search(q) and prev.get("want") == "big":
            _learn(st, prev["q"], "fast", "you wanted it quicker / shorter")
            choice = ("fast", "you wanted quicker answers")
        if choice is None:
            choice = _learned_choice(st, q)
        if choice is None:
            if QUICK.search(q) and len(q) < 120:
                choice = ("fast", "a quick command / small talk")
            elif HARD.search(q) or tier in ("complex", "very_complex") or len(q) > 600:
                choice = ("big", "a hard question" + (f" ({tier})" if tier in ("complex", "very_complex") else ""))
            else:
                choice = ("fast", "an everyday question")
        counts = st.setdefault("counts", {})
        counts[choice[0]] = counts.get(choice[0], 0) + 1
        _save(st)
        _last.clear()
        _last.update({"q": q, "want": choice[0], "t": time.time()})
    return choice


def room_for(query: str, usual: int) -> int:
    """How long an answer may get, thinking included (tokens): more when the user asked to think hard."""
    return max(usual, HARD_ROOM) if ASK_BIG.search(str(query or "")[:4000]) else usual


def route(query: str, model: str, default_model: str, tier: str = "") -> str:
    """The model to use for this chat message (only when it was sent with Jarvis's default model)."""
    if not query or (model and model != default_model):
        return model
    want, why = decide(query, tier)
    chosen = {"ultra": CHAT_BIG, "big": CHAT_BIG}.get(want, model or default_model)
    _log(f"{want.upper():5} {query[:90]!r} - {why}")
    return chosen
