"""study_coach: adaptive quizzing with spaced repetition (2026-12-17).

The user picked "Exam study coach" ("1 3 4 5 6 2"). Jarvis already makes exam timetables (make_study_plan,
jarvis_more.py) and flashcard / quiz pages (jarvis_study.py). This adds the coaching part:
  - quiz: ONE question at a time in the chat, on the weakest / most overdue topic (or one the user names)
  - answer: marks the user's answer (right / partly / wrong) with an explanation and the model answer
  - spaced repetition per topic: right -> back in 1, 3, 7, 14, 30 days; partly/wrong -> tomorrow, easier
  - topics come from the user's study plans (data/study-plans.json): a topic joins the review queue once its
    study day has come; "quiz me on <topic>" adds any topic
  - progress: how strong each topic is; due: what to revise today
A background pass writes data/study/nudge.json each morning (topics due + next exam); the desktop buddy shows
it as a pop-up. Data: data/study/coach.json; log: logs/study.log.
"""

from __future__ import annotations

import json
import re
import threading
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult
from openjarvis.tools._stubs import BaseTool, ToolSpec

ROOT = Path(__file__).resolve().parents[4]
DIR = ROOT / "data" / "study"
STATE = DIR / "coach.json"
NUDGE = DIR / "nudge.json"
PLANS = ROOT / "data" / "study-plans.json"
LOG = ROOT / "logs" / "study.log"
QUIZ_MODEL = "qwen/qwen4-35b-a3b"          # strong and fast (12-17 speed test); NVIDIA backups via nim.py
STEPS = (1, 3, 7, 14, 30)
LEVELS = ("basic", "basic", "medium", "medium", "exam-level")
_LOCK = threading.RLock()
_started = False


def _log(line: str) -> None:
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with LOG.open("a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + line + "\n")
    except OSError:
        pass


def _load() -> dict:
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"topics": {}, "pending": None}


def _save(st: dict) -> None:
    DIR.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(st, indent=1, ensure_ascii=False), encoding="utf-8")


def _ask(system: str, user: str, max_tokens: int = 2500) -> str:
    from openjarvis.core.types import Message, Role
    from openjarvis.server import command_router as cr

    eng = cr._app.state.engine
    msgs = [Message(role=Role.SYSTEM, content=system), Message(role=Role.USER, content=user)]
    try:
        out = eng.generate(msgs, model=QUIZ_MODEL, temperature=0.4, max_tokens=max_tokens)
    except Exception:  # noqa: BLE001
        out = eng.generate(msgs, model=cr._app.state.model, temperature=0.4, max_tokens=max_tokens)
    text = (out.get("content") if isinstance(out, dict) else str(out)) or ""
    return re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()


def _json(text: str) -> dict:
    m = re.search(r"\{.*\}", text or "", re.S)
    try:
        got = json.loads(m.group(0)) if m else {}
        return got if isinstance(got, dict) else {}
    except ValueError:
        return {}


def _key(subject: str, topic: str) -> str:
    return f"{subject.strip()} :: {topic.strip()}"


def _add(st: dict, subject: str, topic: str) -> dict:
    return st["topics"].setdefault(_key(subject, topic), {"subject": subject.strip(), "topic": topic.strip(),
                                                          "box": 0, "due": str(date.today()), "right": 0,
                                                          "wrong": 0})


def _plans() -> list[dict]:
    try:
        return json.loads(PLANS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


def _sync_from_plans(st: dict) -> None:
    """Topics whose study day has come join the review queue."""
    today = str(date.today())
    for p in _plans():
        if p.get("exam", "") < today:
            continue
        for d in p.get("days", []):
            if d.get("revision") or d.get("date", "9") > today:
                continue
            for t in d.get("topics", []):
                _add(st, p.get("subject", "Study"), str(t))


def _next_exam() -> tuple[str, int] | None:
    today = date.today()
    best = None
    for p in _plans():
        try:
            d = date.fromisoformat(p.get("exam", ""))
        except ValueError:
            continue
        if d >= today and (best is None or d < best[1]):
            best = (p.get("subject", "?"), d)
    return (best[0], (best[1] - today).days) if best else None


def _due(st: dict, subject: str = "") -> list[dict]:
    today = str(date.today())
    return sorted((t for t in st["topics"].values() if t["due"] <= today
                   and (not subject or t["subject"].lower() == subject.lower())),
                  key=lambda t: (t["box"], t["right"] - t["wrong"], t["due"]))


def _daily() -> None:
    while True:
        try:
            if datetime.now().hour >= 9:
                with _LOCK:
                    st = _load()
                    _sync_from_plans(st)
                    _save(st)
                    today = str(date.today())
                    try:
                        old = json.loads(NUDGE.read_text(encoding="utf-8"))
                    except (OSError, ValueError):
                        old = {}
                    due, ex = _due(st), _next_exam()
                    if old.get("day") != today and (due or ex):
                        parts = []
                        if due:
                            parts.append(f"{len(due)} topic(s) to revise today, starting with {due[0]['topic']}")
                        if ex:
                            parts.append(f"{ex[0]} exam in {ex[1]} day(s)")
                        NUDGE.write_text(json.dumps({"day": today, "text": ". ".join(parts) +
                                                     ". Say \"Jarvis, quiz me\" to start."}), encoding="utf-8")
        except Exception as exc:  # noqa: BLE001
            _log(f"daily pass failed: {exc}")
        time.sleep(1800)


def start() -> None:
    global _started
    if not _started:
        _started = True
        threading.Thread(target=_daily, daemon=True, name="study-coach").start()


@ToolRegistry.register("study_coach")
class StudyCoachTool(BaseTool):
    tool_id = "study_coach"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="study_coach",
            description=(
                "Quiz the user in the chat, one question at a time, and track how well they know each topic "
                "(spaced repetition: weak topics come back sooner). Actions: quiz (optional subject / topic - "
                "'quiz me', 'test me on pointers'), answer (the user's reply to the open quiz question - pass "
                "their exact words in text; it is marked and explained), due (what to revise today), progress "
                "(strength per topic). Topics also come from the user's exam plans (make_study_plan). When a quiz "
                "question is open and the user replies with an answer, ALWAYS call action answer. Show the "
                "question / feedback exactly as returned."),
            parameters={"type": "object", "properties": {
                "action": {"type": "string", "enum": ["quiz", "answer", "due", "progress"]},
                "subject": {"type": "string"}, "topic": {"type": "string"},
                "text": {"type": "string", "description": "the user's answer, for action answer"}},
                "required": ["action"]},
            category="study", timeout_seconds=180.0,
        )

    def execute(self, **p: Any) -> ToolResult:
        start()
        a = str(p.get("action") or "quiz").lower()
        fn = getattr(self, "_" + a, None)
        if fn is None:
            return ToolResult(tool_name="study_coach", content=f"Unknown action {a}.", success=False)
        try:
            with _LOCK:
                st = _load()
                _sync_from_plans(st)
                msg = fn(st, p)
                _save(st)
            return ToolResult(tool_name="study_coach", content=msg, success=True)
        except Exception as exc:  # noqa: BLE001
            _log(f"{a} failed: {exc}")
            return ToolResult(tool_name="study_coach", content=f"The study coach hit a snag ({exc}).", success=False)

    def _quiz(self, st: dict, p: dict) -> str:
        subject = " ".join(str(p.get("subject") or "").split())
        topic = " ".join(str(p.get("topic") or "").split())
        if topic:
            t = next((x for x in st["topics"].values() if topic.lower() in x["topic"].lower()
                      and (not subject or x["subject"].lower() == subject.lower())), None) \
                or _add(st, subject or "General", topic)
        else:
            pool = _due(st, subject) or sorted(
                (x for x in st["topics"].values() if not subject or x["subject"].lower() == subject.lower()),
                key=lambda x: (x["box"], x["due"]))
            if not pool:
                return ("Nothing to quiz yet. Say 'quiz me on <topic>' (for example 'quiz me on pointers in C'), "
                        "or make an exam plan first.")
            t = pool[0]
        level = LEVELS[min(t["box"], len(LEVELS) - 1)]
        recent = [x for x in st.get("asked", []) if x.startswith(_key(t["subject"], t["topic"]))][-5:]
        got = _json(_ask(
            "You write ONE exam practice question for a college student. Vary the style (short answer, predict "
            "the output of a code snippet, find the bug, explain why, a small worked problem). Don't repeat the "
            "earlier questions listed. Reply JSON only: "
            '{"question": "...", "answer": "the model answer: 1-4 sentences or short code"}',
            f"SUBJECT: {t['subject']}\nTOPIC: {t['topic']}\nLEVEL: {level}\nEARLIER QUESTIONS: "
            + (" | ".join(r.split(' || ', 1)[-1] for r in recent) or "none")))
        q = str(got.get("question") or "").strip()
        if not q:
            return "I couldn't make a question just now - try again in a moment."
        st["pending"] = {"key": _key(t["subject"], t["topic"]), "q": q, "a": str(got.get("answer") or ""),
                         "t": time.time()}
        st["asked"] = (st.get("asked", []) + [f"{_key(t['subject'], t['topic'])} || {q[:200]}"])[-200:]
        return f"Quiz - {t['topic']} ({t['subject']}, {level})\n\n{q}"

    def _answer(self, st: dict, p: dict) -> str:
        pend, text = st.get("pending"), str(p.get("text") or "").strip()
        if not pend:
            return "There's no open question - say 'quiz me' first."
        if not text:
            return "What's your answer?"
        got = _json(_ask(
            "Mark a student's answer fairly and kindly. Reply JSON only: {\"verdict\": \"right|partly|wrong\", "
            "\"feedback\": \"2-4 sentences: what was right, what was missing or wrong, the key idea to remember\"}",
            f"QUESTION: {pend['q']}\nMODEL ANSWER: {pend['a']}\nSTUDENT ANSWER: {text}", 2000))
        verdict = str(got.get("verdict") or "partly").lower()
        t = st["topics"].get(pend["key"])
        if t:
            if verdict == "right":
                t["right"] += 1
                t["box"] = min(t["box"] + 1, len(STEPS) - 1)
                t["due"] = str(date.today() + timedelta(days=STEPS[t["box"]]))
            else:
                t["wrong"] += 1
                t["box"] = max(0, t["box"] - (1 if verdict == "partly" else 2))
                t["due"] = str(date.today() + timedelta(days=1))
        st["pending"] = None
        _log(f"{pend['key']}: {verdict}")
        mark = {"right": "Correct!", "partly": "Partly right.", "wrong": "Not quite."}.get(verdict, "Marked.")
        nxt = f"\nI'll bring this topic back on {t['due']}." if t else ""
        return (f"{mark} {got.get('feedback', '')}\n\nModel answer: {pend['a']}{nxt}\n\n"
                "Say 'quiz me' for another one.")

    def _due(self, st: dict, p: dict) -> str:
        due = _due(st, str(p.get("subject") or ""))
        ex = _next_exam()
        head = f"Next exam: {ex[0]} in {ex[1]} day(s).\n" if ex else ""
        if not due:
            return head + "Nothing due for revision today."
        return head + f"To revise today ({len(due)}): " + "; ".join(f"{t['topic']} ({t['subject']})" for t in due[:10])

    def _progress(self, st: dict, p: dict) -> str:
        if not st["topics"]:
            return "No topics yet - say 'quiz me on <topic>' to start."
        rows = sorted(st["topics"].values(), key=lambda t: (t["subject"], t["box"]))
        bar = lambda b: "#" * (b + 1) + "." * (len(STEPS) - 1 - b)  # noqa: E731
        return "Progress (more # = stronger):\n" + "\n".join(
            f"- {t['topic']} ({t['subject']}) [{bar(t['box'])}] {t['right']} right, {t['wrong']} wrong, next {t['due']}"
            for t in rows[:40])


start()
