"""ask_council: three different AI models answer a big question, then one combined answer (2026-12-17).

The user picked "Council for big decisions" ("1 3 4 5 6 2"). For decisions and opinion questions ("Python or C
first?", "which laptop", "should I...") Jarvis asks three models from different makers at the same time, then
the big model writes one answer: where they agree, where they differ, and a clear recommendation.
Logged to logs/council.log.
"""

from __future__ import annotations

import concurrent.futures as cf
import re
import time
from pathlib import Path
from typing import Any

from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult
from openjarvis.tools._stubs import BaseTool, ToolSpec

ROOT = Path(__file__).resolve().parents[4]
LOG = ROOT / "logs" / "council.log"
# three different brains (GLM was too slow in the 12-17 speed test: 186 s); the first one also sums up. Nano steps in if one
# is down. (2026-12-25: Nemotron Ultra is no longer open to this NVIDIA account; Lightning took its chair at the table.)
MEMBERS = ("qwen/qwen4-35b-a3b", "nvidia/nemotron-3.5-super-vl-120b-a12b", "nvidia/nemotron-3.5-lightning-30b-a3b")
SPARE = "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning"
NAMES = {"qwen/qwen4-35b-a3b": "Qwen", "nvidia/nemotron-3.5-super-vl-120b-a12b": "Nemotron Super",
         "nvidia/nemotron-3.5-lightning-30b-a3b": "Nemotron Lightning", SPARE: "Nemotron Nano",
         "gemini-3.8-flash": "Google Gemini", "gpt-5.4": "OpenAI GPT"}
# 2026-12-18: the user's own API keys add outside models to the council (when the key is saved and has credit)
CLOUD_MEMBERS = (("GEMINI_API_KEY", "gemini-3.8-flash"), ("OPENAI_API_KEY", "gpt-5.4"))


def _members() -> tuple:
    import os
    eng = _engine()
    for _ in range(5):                                # unwrap telemetry/other wrappers
        if hasattr(eng, "cloud_ok"):
            break
        inner = getattr(eng, "_inner", None) or getattr(eng, "_engine", None)
        if inner is None:
            break
        eng = inner
    extra = [m for k, m in CLOUD_MEMBERS
             if os.environ.get(k) and getattr(eng, "cloud_ok", lambda _m: False)(m)]
    _log(f"members: {', '.join(NAMES.get(m, m) for m in MEMBERS + tuple(extra))} (engine {type(eng).__name__})")
    return MEMBERS + tuple(extra)

MEMBER_PROMPT = ("You are one adviser on a small panel helping a person with a decision or a hard question. "
                 "Give your honest view in at most 180 words: your answer or recommendation, the 2-3 reasons that "
                 "matter most, and one risk or thing to watch. Be concrete, no filler.")
CHAIR_PROMPT = ("You chair a panel of AI advisers. Below are their separate answers to the user's question. Write "
                "ONE answer for the user, at most 220 words, in plain words: start with the recommendation; then "
                "'They agree:' (the common points), 'They differ:' (real disagreements, saying who thinks what), and "
                "a final one-line 'My call:'. Don't invent points none of them made.")


def _log(line: str) -> None:
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with LOG.open("a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + line + "\n")
    except OSError:
        pass


def _engine():
    from openjarvis.server import command_router as cr
    return cr._app.state.engine


def _ask(model: str, system: str, user: str, max_tokens: int = 2500) -> str:
    from openjarvis.core.types import Message, Role

    out = _engine().generate([Message(role=Role.SYSTEM, content=system), Message(role=Role.USER, content=user)],
                             model=model, temperature=0.4, max_tokens=max_tokens)
    if isinstance(out, dict) and out.get("_fallback_model"):
        raise RuntimeError(f"{model} unavailable")     # don't show Qwen's answer under Gemini's name
    text = (out.get("content") if isinstance(out, dict) else str(out)) or ""
    return re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()


def council(question: str, context: str = "") -> str:
    user = question + (f"\n\nAbout the person: {context}" if context else "")
    t0 = time.time()
    views: dict[str, str] = {}
    members = _members()
    ex = cf.ThreadPoolExecutor(max_workers=len(members))
    futs = {ex.submit(_ask, m, MEMBER_PROMPT, user): m for m in members}
    done, late = cf.wait(futs, timeout=150)          # a slow member is left out, not waited for
    ex.shutdown(wait=False)
    for f in done:
        m = futs[f]
        try:
            txt = f.result()
            if txt:
                views[m] = txt
        except Exception as exc:  # noqa: BLE001
            _log(f"member {m} failed ({exc.__class__.__name__})")
    for f in late:
        _log(f"member {futs[f]} too slow, left out")
    if len(views) < 3:
        try:
            txt = _ask(SPARE, MEMBER_PROMPT, user)
            if txt:
                views[SPARE] = txt
        except Exception:  # noqa: BLE001
            pass
    if not views:
        raise RuntimeError("none of the advisers answered")
    panel = "\n\n".join(f"[{NAMES.get(m, m)}]\n{v}" for m, v in views.items())
    try:
        final = _ask(MEMBERS[0], CHAIR_PROMPT, f"QUESTION: {question}\n\nPANEL:\n{panel}", max_tokens=3000)
    except Exception:  # noqa: BLE001
        final = _ask(MEMBERS[1], CHAIR_PROMPT, f"QUESTION: {question}\n\nPANEL:\n{panel}", max_tokens=3000)
    who = ", ".join(NAMES.get(m, m) for m in views)
    _log(f"{len(views)} advisers ({who}) in {time.time() - t0:.0f} s: {question[:100]!r}")
    return f"{final}\n\n(Asked a council of {len(views)} AI models: {who}.)"


@ToolRegistry.register("ask_council")
class AskCouncilTool(BaseTool):
    tool_id = "ask_council"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="ask_council",
            description=(
                "Ask a council of three different AI models (Qwen, Nemotron Super, Nemotron Lightning) and get one combined "
                "answer showing where they agree and differ, with a recommendation. Takes about 30 seconds. Use it for "
                "BIG decisions only (career, studies, money, a costly purchase), or when the user says 'ask the "
                "council' / 'what do other AIs think'. Never for small everyday choices (tea or coffee, a film, food, "
                "clothes), simple facts or PC commands: answer those yourself at once. Pass what you know about the "
                "user that matters in 'context'. Give the user the result as it is."),
            parameters={"type": "object", "properties": {
                "question": {"type": "string", "description": "the decision or question, in full"},
                "context": {"type": "string", "description": "relevant facts about the user (studies, goals...)"}},
                "required": ["question"]},
            category="system", timeout_seconds=300.0,
        )

    def execute(self, **params: Any) -> ToolResult:
        q = " ".join(str(params.get("question") or "").split())
        if not q:
            return ToolResult(tool_name="ask_council", content="What should I ask the council?", success=False)
        try:
            return ToolResult(tool_name="ask_council", content=council(q, str(params.get("context") or "")),
                              success=True)
        except Exception as exc:  # noqa: BLE001
            return ToolResult(tool_name="ask_council", success=False,
                              content=f"The council couldn't meet just now ({exc}). I'll answer myself instead.")
