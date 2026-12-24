"""The live list of steps under an answer while Jarvis works on it (2026-12-24, "when he is working on a problem make
show like this": a checklist with a spinner on the current step).

* A quick side model names the steps (3-6) while Jarvis is already working, so the answer is never held up. Small talk
  and one-step questions get no list.
* The ticks are real: a step is only ticked off when the tool it stands for has finished, the answer has started, and so
  on. A planned step that turned out not to be needed is taken off the list, never ticked. Tools nobody planned are added.
* Long tools report their own parts with ``note("Running the tests")``.

Off switch: create data/live-steps-off.txt. Log: logs/live-steps.log.
"""

from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[4]
LOG = ROOT / "logs" / "live-steps.log"
OFF = ROOT / "data" / "live-steps-off.txt"
PLANNER = "nvidia/nemotron-3.5-lightning-30b-a3b"         # about 1 s; Qwen and Bolt took over 40 s for this (24-12)
HIDDEN = {"calculator", "think"}                          # small helpers: that is just thinking
WORK = re.compile(r"(calculate|compute|check|find|search|solve|work out|compare|verify|test|run|look|analy[sz]e|determine)\b", re.I)  # not writing
WRITE, CHECK = "Write the answer", "Double-check the answer"

GREETING = re.compile(r"\b(hi|hello|hey|yo|good (morning|afternoon|evening|night)|how are you( doing| feeling)?( today)?|jarvis|sir|my friend|buddy|thanks|thank you|so much|very much)\b", re.I)   # just being polite: no list for that

PROMPT = (
    "You name the steps an assistant is about to take for the user's message, for a small on-screen checklist. You don't answer the message.\n"
    'Reply with JSON only: {"steps": [{"text": "...", "tools": ["tool_name"]}]}\n'
    "- text: 2 to 6 plain words, starting with a verb, specific to this message (\"Check Ooty's weather\", \"Work out the speeds\"), in the "
    "user's language, no full stop.\n"
    "- tools: which of the assistant's tools do that step, exact names from the list. Only plan a tool the message really needs. "
    "[] for thinking or writing.\n"
    "- One step per separate thing to find or do; then at most one thinking step; the last step is always writing the reply, specific too "
    "(\"Write the packing list\").\n"
    '- Small talk, a simple fact, or one quick action (open an app, set a timer, the time, the weather): {"steps": []}\n')


def _log(line: str) -> None:
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        if LOG.exists() and LOG.stat().st_size > 500_000:
            LOG.replace(LOG.with_suffix(".old.log"))
        with LOG.open("a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + line + "\n")
    except OSError:
        pass


def _bare(question: str) -> str:
    return re.sub(r"\n\n\(Note for Jarvis:.*\Z", "", question or "", flags=re.S).strip()


def worth_planning(question: str) -> bool:
    q = GREETING.sub(" ", _bare(question))
    return not OFF.exists() and (len(re.findall(r"\w+", q)) >= 5 or bool(re.search(r"\d.*[=+*/^-]|\b(solve|fix|make|build|plan|research|explain|prove)\b", q, re.I)))


def clean(raw: Any, tools: set[str]) -> list[dict]:
    """The model's list, made safe: known tools only, one thinking step in a row, and a writing step at the end."""
    out: list[dict] = []
    for s in (raw.get("steps") if isinstance(raw, dict) else None) or []:
        text = " ".join(str(s.get("text") or "").split()).rstrip(".") if isinstance(s, dict) else ""
        if not text:
            continue
        given = s.get("tools") if isinstance(s.get("tools"), list) else []
        known = [t for t in given if isinstance(t, str) and t in tools]
        if given and not known:
            continue                                        # a tool he doesn't have: nothing could ever tick it off
        out.append({"text": text[:80], "tools": known})
        if len(out) == 7:
            break
    if not out:
        return []
    last = out.pop() if not out[-1]["tools"] and not WORK.match(out[-1]["text"]) else {"text": WRITE, "tools": []}
    merged: list[dict] = []
    for s in out:
        if not s["tools"] and merged and not merged[-1]["tools"]:
            continue                                        # two thinking steps in a row can't be told apart
        merged.append(s)
    return merged + [last] if merged else []


def make_plan(engine: Any, question: str, before: str, tools: list[str]) -> list[dict]:
    from openjarvis.core.types import Message, Role

    tools = [t for t in tools if t not in HIDDEN]
    user = (f"TOOLS: {', '.join(tools)}\n\n" + (f"THE ASSISTANT'S LAST REPLY (for context): {before[-400:]}\n\n" if before else "")
            + f"MESSAGE: {_bare(question)[:2000]}")
    msgs = [Message(role=Role.SYSTEM, content=PROMPT), Message(role=Role.USER, content=user)]
    t0 = time.time()
    try:
        out = engine.generate(msgs, model=PLANNER, temperature=0.0, max_tokens=400, chat_template_kwargs={"enable_thinking": False})
        text = re.sub(r"<think>.*?</think>", "", (out.get("content") if isinstance(out, dict) else str(out)) or "", flags=re.S)
        steps = clean(json.loads(text[text.index("{"):text.rindex("}") + 1]), set(tools))
    except Exception as exc:  # noqa: BLE001
        _log(f"no list: failed after {time.time() - t0:.1f}s ({type(exc).__name__})")
        return []
    _log(f"{len(steps)} steps in {time.time() - t0:.1f}s")
    return steps


def build(plan: list[dict], events: list[tuple[str, str, bool]]) -> list[dict]:
    """The list as it stands after *events*; [] when there is nothing worth showing. Always worked out from the start, so
    a plan that arrives late still gets the right ticks."""
    steps = [{"text": s["text"], "tools": s["tools"], "kind": "tool" if s["tools"] else "think", "status": "pending"} for s in plan]
    if steps:
        steps[-1]["kind"] = "write"
    else:
        steps = [{"text": WRITE, "tools": [], "kind": "write", "status": "pending"}]
    running: list[tuple[str, dict]] = []
    writing = checking = finished = False

    def close_parts(step: dict, status: str) -> None:
        for s in steps:
            if s.get("of") is step and s["status"] == "active":
                s["status"] = status

    for kind, name, good in events:
        if name in HIDDEN and kind != "part":
            continue
        if kind == "tool_start":
            writing = False
            mine = [s for s in steps if s["kind"] == "tool" and name in s["tools"]]
            step = next((s for s in mine if s["status"] == "pending"), None) or (mine[-1] if mine else None)
            if step is None:
                step = {"text": "", "tool": name, "tools": [name], "kind": "tool", "status": "pending"}
                at = next((i for i, s in enumerate(steps) if s["kind"] != "tool" and s["status"] == "pending" and not s.get("of")), len(steps))
                steps.insert(at, step)
            step["status"] = "active"
            for s in steps[:steps.index(step)]:
                if s["kind"] == "think":
                    s["status"] = "done"
            running.append((name, step))
        elif kind == "tool_end":
            hit = next((r for r in running if r[0] == name), None)
            if hit:
                running.remove(hit)
                if not any(r[1] is hit[1] for r in running):
                    hit[1]["status"] = "done" if good else "failed"
                    close_parts(hit[1], hit[1]["status"])
        elif kind == "part" and running:
            step = running[-1][1]
            if step.get("tool"):                            # a big tool that does the whole job: its parts replace the plan
                steps = [s for s in steps if not (s["kind"] in ("tool", "think") and s["status"] == "pending")]
            close_parts(step, "done")
            at = max(i for i, s in enumerate(steps) if s is step or s.get("of") is step)
            steps.insert(at + 1, {"text": name, "tools": [], "kind": "part", "status": "active", "of": step})
        elif kind == "write":
            writing = True
        elif kind == "reset":
            writing = False
        elif kind == "check":
            writing = checking = True
        elif kind == "finish":
            writing = finished = True

    if writing:
        steps = [s for s in steps if not (s["kind"] == "tool" and s["status"] == "pending")]
        for s in steps:
            if s["kind"] == "think" or (s["kind"] == "write" and (checking or finished)):
                s["status"] = "done"
        if checking:
            steps.append({"text": CHECK, "tools": [], "kind": "check", "status": "done" if finished else "active"})
    if not finished and not any(s["status"] == "active" for s in steps):
        nxt = next((s for s in steps if s["status"] == "pending"), None)
        if nxt:
            nxt["status"] = "active"                        # he is thinking towards this one
    if not plan and sum(s["kind"] == "tool" for s in steps) < 2 and not any(s["kind"] == "part" for s in steps):
        return []
    return [{"text": s["text"], "status": s["status"], **({"tool": s["tool"]} if s.get("tool") else {}),
             **({"part": True} if s["kind"] == "part" else {})} for s in steps]


class LiveSteps:
    """One answer's list. *send* gets the new list whenever it changed (called from any thread)."""

    def __init__(self, send: Callable[[list[dict]], None]) -> None:
        self._send, self._lock = send, threading.Lock()
        self._plan: list[dict] = []
        self._events: list[tuple[str, str, bool]] = []
        self._last: list[dict] = []
        self._over = False

    def plan(self, steps: list[dict]) -> None:
        with self._lock:
            self._plan = steps
            self._update()

    def event(self, kind: str, name: str = "", good: bool = True) -> None:
        with self._lock:
            if kind == "write" and self._events and self._events[-1][0] == "write":
                return
            self._events.append((kind, name, good))
            self._update()
            self._over = self._over or kind == "finish"

    def _update(self) -> None:
        if self._over:
            return
        now = build(self._plan, self._events)
        if now != self._last:
            self._last = now
            self._send(now)


_current: LiveSteps | None = None


def set_current(steps: LiveSteps | None) -> None:
    """The answer being worked on now (agent runs are one at a time, so there is only one)."""
    global _current
    _current = steps


def note(text: str) -> None:
    """For long tools: 'now I'm doing this part'. Does nothing when no list is on screen."""
    cur = _current
    if cur is not None:
        try:
            cur.event("part", text[:80])
        except Exception:  # noqa: BLE001 - never disturb the tool's own work
            pass


def start_planning(steps: LiveSteps, engine: Any, question: str, before: str, tools: list[str]) -> None:
    if engine is None or not worth_planning(question):
        return

    def work() -> None:
        plan = make_plan(engine, question, before, tools)
        if plan:
            steps.plan(plan)
    threading.Thread(target=work, name="live-steps", daemon=True).start()
