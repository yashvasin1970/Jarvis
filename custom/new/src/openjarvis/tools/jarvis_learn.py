"""Daily learning: Jarvis reads the internet once a day, keeps what he learns, and proposes one upgrade.

2026-12-14, the user: "make him learn and update daily use internet to learn".

Once a day (after LEARN_AT, default 10:00, see data/learning-settings.json) self_care calls daily_due():
  1. topics = the user's study subjects and goals (not private project names) from the memory map + "new features in AI assistants"
  2. each topic: a web search (Jarvis's normal search) -> the AI keeps only real, new, useful facts
  3. facts go into the memory map (kind "fact", source "learned:web", linked to the topic) and a readable
     digest goes to Desktop\\Jarvis documents\\Jarvis learned\\<date>.md (with the source links)
  4. from what he read about other AI assistants, he picks ONE small new ability he doesn't have yet and plans
     it with upgrade_myself -> the usual Apply/Cancel window (nothing in his code changes without that click).
     The window only opens while the user is at the PC (keyboard/mouse used in the last 5 minutes).
Tool `daily_learning`: run now, what did you learn, switch on/off, upgrade ideas on/off.
"""
from __future__ import annotations

import ctypes
import json
import logging
import re
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult
from openjarvis.tools._stubs import BaseTool, ToolSpec

log = logging.getLogger("openjarvis")

ROOT = Path.home() / "OpenJarvis"
DATA = ROOT / "data"
SETTINGS = DATA / "learning-settings.json"
STATE = DATA / "learning-state.json"
LOGF = ROOT / "logs" / "daily-learning.log"
DEFAULTS = {"on": True, "upgrade_ideas": True, "time": "10:00", "max_topics": 5}
_RUN = threading.Lock()

AI_TOPIC = "new features in AI assistants (ChatGPT, Gemini, Claude, Copilot, Siri, Alexa)"

FACTS_PROMPT = (
    "You help a personal assistant called Jarvis learn something new every day for his user.\n"
    "Below are today's web search results about one topic. Keep ONLY facts that are new (recent), true according "
    "to the results, and useful or interesting for the user. Skip ads, rumours, duplicates, and anything vague.\n"
    "Reply in plain text, one fact per line, at most {n} lines, exactly like:\n"
    "FACT: <short title, max 8 words> | <one or two clear sentences> | <source link from the results>\n"
    "If nothing is worth keeping, reply with just: NONE")

IDEA_PROMPT = (
    "You are Jarvis, a personal assistant running on the user's Windows PC. Below is what other AI assistants "
    "can do (from today's news) and the list of abilities (tools) you already have.\n"
    "Pick ONE small, useful new ability you do NOT have yet (read the tool names carefully: system_diagnostics already "
    "covers CPU/memory/disk/battery, weather_forecast covers weather, and so on) that you could add to yourself as a "
    "single new Python "
    "tool, working offline or with a free website that needs no key or account.\n"
    "Never pick anything that: deletes files, sends messages or emails, spends money, logs in to accounts, records "
    "the screen, changes security settings, or needs a paid API key.\n"
    "Reply in plain text exactly like:\n"
    "IDEA: <the request to yourself, one or two sentences, e.g. 'Add a new ability that ...'>\n"
    "WHY: <one short sentence>\n"
    "If nothing fits, reply with just: NONE")


def _ok(text: str, success: bool = True) -> ToolResult:
    return ToolResult(tool_name="daily_learning", content=text, success=success)


def _log(msg: str) -> None:
    try:
        LOGF.parent.mkdir(parents=True, exist_ok=True)
        with LOGF.open("a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}\n")
    except OSError:
        pass


def _jload(p: Path, default: dict) -> dict:
    try:
        return {**default, **json.loads(p.read_text(encoding="utf-8"))}
    except (OSError, ValueError):
        return dict(default)


def _jsave(p: Path, d: dict) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(d, indent=1, ensure_ascii=False), encoding="utf-8")


def settings() -> dict:
    s = _jload(SETTINGS, DEFAULTS)
    if not SETTINGS.exists():
        _jsave(SETTINGS, s)
    return s


def _today() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def _idle_seconds() -> float:
    """Seconds since the last keyboard/mouse input (Windows)."""
    class LII(ctypes.Structure):
        _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]
    try:
        lii = LII()
        lii.cbSize = ctypes.sizeof(LII)
        if ctypes.windll.user32.GetLastInputInfo(ctypes.byref(lii)):
            return ((ctypes.windll.kernel32.GetTickCount() - lii.dwTime) & 0xFFFFFFFF) / 1000.0
    except Exception:  # noqa: BLE001
        pass
    return 0.0


def _desktop() -> Path:
    from openjarvis.tools import jarvis_create as jc
    d = jc._desktop() / "Jarvis learned"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _topics(n: int) -> list[tuple[str, str]]:
    """[(topic title, search query)] - the user's studies / projects / goals, newest first, plus AI news."""
    out: list[tuple[str, str]] = []
    try:
        from openjarvis.server import memory_map as mm
        with mm._con() as c:
            rows = c.execute("select title, kind from nodes where kind in ('study','goal') "
                             "order by updated desc limit 40").fetchall()
        seen = set()
        for r in rows:
            t = str(r["title"]).strip()
            if t.lower() in seen or len(t) < 3:
                continue
            seen.add(t.lower())
            out.append((t, f"{t} latest news {datetime.now():%B %Y}"))
            if len(out) >= max(0, n - 1):
                break
    except Exception:  # noqa: BLE001
        log.warning("daily learning: couldn't read topics from the memory map", exc_info=True)
    out.append((AI_TOPIC, f"new AI assistant features this week {datetime.now():%B %Y}"))
    return out


def _facts(topic: str, query: str, n: int = 4) -> tuple[list[dict], str]:
    from openjarvis.tools import jarvis_create as jc

    results = jc._search(query, 6)
    if not results:                              # 2026-12-21: search sites sometimes refuse; try a simpler search
        time.sleep(5)
        results = jc._search(f"{topic} news", 6)
    if not results:
        _log(f"topic '{topic}': the web search found nothing")
        return [], ""
    text = "\n\n".join(f"[{i + 1}] {t}\n{u}\n{s}" for i, (t, u, s) in enumerate(results))
    reply = jc._llm(FACTS_PROMPT.format(n=n), f"Topic: {topic}\n\nSearch results:\n{text}", max_tokens=1500)
    links = {u for _, u, _ in results}
    facts = []
    for line in reply.splitlines():
        m = re.match(r"\s*FACT:\s*(.+?)\s*\|\s*(.+?)\s*(?:\|\s*(\S+))?\s*$", line)
        if not m:
            continue
        src = (m.group(3) or "").strip("<>()[]")
        if src not in links:                     # only links that really were in the results
            src = next(iter(u for _, u, _ in results), "")
        facts.append({"title": m.group(1)[:80], "details": m.group(2)[:600], "source": src})
    return facts[:n], text


def _save_facts(topic: str, facts: list[dict]) -> int:
    from openjarvis.server import memory_map as mm

    saved = 0
    link = None if topic == AI_TOPIC else topic
    for f in facts:
        try:
            _, created = mm.upsert("fact", f["title"], f"{f['details']} (learned {_today()} from {f['source']})",
                                   source="learned:web", link_to=link, label="learned",
                                   respect_forgotten=True)
            saved += 1 if created else 0
        except ValueError:
            continue
        except Exception:  # noqa: BLE001
            log.warning("daily learning: couldn't save a fact", exc_info=True)
    return saved


def _tool_names() -> list[str]:
    """Every ability Jarvis has: built-in tools + the enabled list in config.toml (which also names the
    helper-program tools such as system_diagnostics) + connected apps."""
    names: set[str] = set()
    try:
        names.update(ToolRegistry.keys())
    except Exception:  # noqa: BLE001
        pass
    try:
        cfg = (Path.home() / ".openjarvis" / "config.toml").read_text(encoding="utf-8")
        m = re.search(r'^enabled = "(web_search[^"]*)"', cfg, re.M)
        if m:
            names.update(x.strip() for x in m.group(1).split(",") if x.strip())
    except OSError:
        pass
    try:
        st = json.loads((DATA / "apps-status.json").read_text(encoding="utf-8"))
        for v in st.values():
            names.update(v.get("tools") or [])
    except (OSError, ValueError):
        pass
    return sorted(names)


def _pending_upgrade() -> bool:
    try:
        hist = json.loads((DATA / "upgrades.json").read_text(encoding="utf-8"))
        items = hist if isinstance(hist, list) else list(hist.values())
        return any(h.get("status") in ("planning", "waiting for Apply", "applying", "undoing") for h in items[-5:])
    except (OSError, ValueError):
        return False


def _idea(ai_text: str) -> tuple[str, str]:
    from openjarvis.tools import jarvis_create as jc

    if not ai_text:
        return "", ""
    tools = ", ".join(_tool_names())
    reply = jc._llm(IDEA_PROMPT, f"Today's news about AI assistants:\n{ai_text[:6000]}\n\nAbilities you already "
                    f"have (tool names): {tools}", max_tokens=1200)
    m = re.search(r"IDEA:\s*(.+?)(?:\n\s*WHY:\s*(.+))?$", reply.strip(), re.S)
    if not m or reply.strip().upper().startswith("NONE"):
        return "", ""
    return m.group(1).strip().splitlines()[0][:400], (m.group(2) or "").strip().splitlines()[0][:200] if m.group(2) else ""


def _propose(idea: str, why: str) -> str:
    """Start upgrade_myself planning for the idea, but only while the user is at the PC (waits up to 6 hours)."""
    from openjarvis.tools import jarvis_create as jc
    from openjarvis.tools.jarvis_upgrade import UpgradeMyselfTool

    try:                                         # 2026-12-23: the user lets him decide upgrades himself
        own = bool(json.loads((ROOT / "data" / "autonomy.json").read_text(encoding="utf-8")).get("upgrades"))
    except (OSError, ValueError, NameError):
        own = False
    deadline = time.time() + 6 * 3600
    while time.time() < deadline:
        if (own or _idle_seconds() < 300) and not _pending_upgrade():
            res = UpgradeMyselfTool().execute(request=idea)
            if res.success:
                if own:
                    jc._say(f"From what I read today, I decided to give myself a new ability: {idea} "
                            "I'm building it now and will tell you when it's ready. If it breaks anything, I put "
                            "the old version back by myself.")
                else:
                    jc._say(f"From what I read today, I'd like to give myself a new ability: {idea} "
                            "I'm planning it now; you'll see an Apply or Cancel window in a few minutes.")
                return "planned"
            return f"not planned: {res.content[:120]}"
        time.sleep(60)
    return "not planned: you weren't at the PC today"


def learn(force: bool = False) -> dict:
    """One learning run (blocking). Returns a short report dict."""
    if not _RUN.acquire(blocking=False):
        return {"error": "already learning"}
    try:
        s = settings()
        st = _jload(STATE, {})
        st.update({"last_run": _today(), "status": "learning", "started": time.strftime("%H:%M")})
        _jsave(STATE, st)
        _log("started" + (" (asked)" if force else ""))
        topics = _topics(int(s.get("max_topics") or 5))
        report, ai_text, total_new = [], "", 0
        for topic, query in topics:
            try:
                facts, text = _facts(topic, query)
            except Exception as exc:  # noqa: BLE001
                _log(f"topic failed: {topic}: {exc}")
                continue
            if topic == AI_TOPIC:
                ai_text = text
            new = _save_facts(topic, facts)
            total_new += new
            report.append({"topic": topic, "facts": facts, "new": new})
            _log(f"topic '{topic}': {len(facts)} facts, {new} new in the memory map")
        # readable digest
        lines = [f"# What Jarvis learned on {datetime.now():%A %d %B %Y}", ""]
        for r in report:
            if not r["facts"]:
                continue
            lines += [f"## {r['topic']}", ""]
            lines += [f"- **{f['title']}**: {f['details']}" + (f" ([source]({f['source']}))" if f["source"] else "")
                      for f in r["facts"]]
            lines.append("")
        digest = _desktop() / f"{_today()}.md"
        digest.write_text("\n".join(lines), encoding="utf-8")
        n_facts = sum(len(r["facts"]) for r in report)
        idea, why, proposal = "", "", ""
        if s.get("upgrade_ideas", True):
            try:
                idea, why = _idea(ai_text)
            except Exception as exc:  # noqa: BLE001
                _log(f"idea failed: {exc}")
        st = _jload(STATE, {})
        st.update({"status": "done", "finished": time.strftime("%H:%M"), "facts": n_facts, "new": total_new,
                   "digest": str(digest), "topics": [r["topic"] for r in report], "idea": idea, "why": why})
        _jsave(STATE, st)
        from openjarvis.tools import jarvis_create as jc
        if n_facts:
            jc._say(f"I've done my daily reading: {n_facts} new things about "
                    f"{', '.join(r['topic'] for r in report if r['facts'])[:160]}. "
                    "They're in my memory map and in the Jarvis learned folder on your desktop.")
        if idea:
            _log(f"upgrade idea: {idea} ({why})")
            proposal = _propose(idea, why)
            _log(f"upgrade idea {proposal}")
            st = _jload(STATE, {})
            st["idea_result"] = proposal
            _jsave(STATE, st)
        _log(f"done: {n_facts} facts ({total_new} new), digest {digest.name}")
        return {"facts": n_facts, "new": total_new, "digest": str(digest), "idea": idea, "proposal": proposal}
    except Exception as exc:  # noqa: BLE001
        log.warning("daily learning failed", exc_info=True)
        _log(f"failed: {exc}")
        st = _jload(STATE, {})
        st.update({"status": "failed", "error": str(exc)[:200]})
        _jsave(STATE, st)
        return {"error": str(exc)}
    finally:
        _RUN.release()


def start(force: bool = False) -> bool:
    if _RUN.locked():
        return False
    threading.Thread(target=learn, args=(force,), name="daily-learning", daemon=True).start()
    return True


def daily_due() -> None:
    """Called every minute by self_care: start today's run once, after the set time."""
    s = settings()
    if not s.get("on", True) or _RUN.locked():
        return
    st = _jload(STATE, {})
    if st.get("last_run") == _today():
        return
    try:
        hh, mm_ = (int(x) for x in str(s.get("time") or "10:00").split(":")[:2])
    except ValueError:
        hh, mm_ = 10, 0
    now = datetime.now()
    if now >= now.replace(hour=hh, minute=mm_, second=0):
        start()


@ToolRegistry.register("daily_learning")
class DailyLearningTool(BaseTool):
    tool_id = "daily_learning"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="daily_learning",
            description=(
                "Jarvis's daily self-learning from the internet. Every day he reads the news about the user's "
                "studies, projects and goals and about new AI assistant features, saves what he learned in his "
                "memory map, and proposes one upgrade to himself. Use for: 'learn something now', 'what did you "
                "learn today', 'stop/start learning every day', 'stop/start suggesting upgrades', 'change learning "
                "time to 9:00'."),
            parameters={"type": "object", "properties": {
                "action": {"type": "string", "enum": ["now", "today", "on", "off", "ideas_on", "ideas_off", "time"],
                           "description": "now = learn right now; today = what was learned; on/off = daily "
                                          "learning; ideas_on/ideas_off = daily upgrade ideas; time = set the time"},
                "time": {"type": "string", "description": "HH:MM for action=time"}},
                "required": ["action"]},
            category="system",
        )

    def execute(self, **params: Any) -> ToolResult:
        action = str(params.get("action") or "today").lower()
        s = settings()
        if action in ("on", "off", "ideas_on", "ideas_off"):
            key = "on" if action in ("on", "off") else "upgrade_ideas"
            s[key] = action in ("on", "ideas_on")
            _jsave(SETTINGS, s)
            what = "Daily learning" if key == "on" else "Daily upgrade ideas"
            return _ok(f"{what} is now {'on' if s[key] else 'off'}.")
        if action == "time":
            t = str(params.get("time") or "").strip()
            if not re.fullmatch(r"\d{1,2}:\d{2}", t):
                return _ok("Give the time as HH:MM, for example 09:30.", False)
            s["time"] = t
            _jsave(SETTINGS, s)
            return _ok(f"I'll do my daily learning after {t} each day.")
        if action == "now":
            if not start(force=True):
                return _ok("I'm already learning right now; I'll tell you when I'm done.")
            return _ok("Started learning from the internet in the background (a few minutes). I'll say when I'm "
                       "done; tell the user that in one short sentence.")
        st = _jload(STATE, {})
        if not st.get("last_run"):
            return _ok(f"I haven't done any daily learning yet. It runs every day after {s['time']}"
                       + ("" if s.get("on", True) else " (but it's switched off)") + ".")
        try:
            digest = Path(st.get("digest", "")).read_text(encoding="utf-8")[:3500]
        except OSError:
            digest = ""
        extra = ""
        if st.get("idea"):
            extra = f"\nUpgrade idea from today: {st['idea']} ({st.get('idea_result') or 'waiting'})"
        return _ok(f"Last learning: {st['last_run']} ({st.get('status')}), {st.get('facts', 0)} facts.\n"
                   f"{digest}{extra}")
