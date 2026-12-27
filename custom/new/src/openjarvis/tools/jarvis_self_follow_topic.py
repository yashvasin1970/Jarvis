"""follow_topic: keep learning about a changing topic ("how OpenAI is doing") in a notebook of its own.

One markdown file per topic in data/topics: the current picture, a dated timeline, key numbers, the findings and
their source links. An update searches the web from five angles and adds only what the notebook does not have yet.
No AI model is called here: 'ask' hands the findings that fit the question to the chat model, which answers.

2026-12-26 repair: every call failed (ToolExecutor() was made without its tools), and even then nothing would have
been saved: the web search gives text blocks, not the list this file expected, and the folder was looked for in the
program's working folder. Now every answer says what was really saved, or why nothing was.
"""

from __future__ import annotations

import concurrent.futures as cf
import re
import threading
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult
from openjarvis.tools._stubs import BaseTool, ToolSpec

ROOT = Path(__file__).resolve().parents[4]
TOPICS_DIR = ROOT / "data" / "topics"      # made when the first notebook is saved, not just by loading this file

# What one update searches for, next to the topic's name
SEARCH_ANGLES = {
    "news": "latest news and announcements",
    "money": "financial performance and funding",
    "products": "product launches and updates",
    "people": "key people and leadership changes",
    "competition": "competitive landscape and market position",
}
SEARCH_LIMIT = 100                         # seconds for one update: a search site that blocks can take minutes
FOLLOW_WAIT, UPDATE_WAIT = 60, 20          # seconds the answer waits for the search, to tell what came out of it
ASK_MAX = 7000                             # characters of notebook handed to the chat model
Row = tuple[str, str, str, str]            # title, web address, text, day the page was published ("" = not given)
_LOCK = threading.Lock()                   # a notebook is read, added to and saved in one go
_RUNNING: set[str] = set()                 # notebooks being updated right now
_SMALL = set("a about an and are at doing for from going has have how in is it its latest me new news now of on or s "
             "say tell that the their there this to up was what when where which who why will with".split())
# what counts as a key number: money, percentages and big amounts
_NUMBER = re.compile(r"[$€£₹]\s?\d[\d.,]*(?:\s?(?:trillion|billion|million|crore|lakh|tn|bn|[tbmk])\b)?|"
                     r"\d[\d.,]*(?:\s?(?:%|(?:percent|trillion|billion|million|crore|lakh)\b)|(?-i:[BM]\b))", re.I)


# ---------------------------------------------------------------------------------------- the notebook
def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def _clean(text: Any, limit: int) -> str:
    """One line without table bars, cut at a word."""
    text = " ".join(str(text).replace("|", "-").split())
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + "..."


def _dated(text: str) -> tuple[str, str]:
    """("2026-12-11", the rest) of a search text that starts with its page's date ("Dec 11, 2026 · ..." or "3 days ago ·
    ..."). It is taken off, or the same page would look new every day: tomorrow it says "4 days ago"."""
    head, _, rest = re.sub(r"\s+[·•—–-]\s+", "\0", text, count=1).partition("\0")
    ago = re.fullmatch(r"(\d+) (minute|hour|day|week|month|year)s? ago", head)
    if ago:
        days = {"minute": 1 / 1440, "hour": 1 / 24, "day": 1, "week": 7, "month": 30, "year": 365}[ago[2]]
        return (datetime.now() - timedelta(days=int(ago[1]) * days)).strftime("%Y-%m-%d"), rest
    for form in ("%b %d, %Y", "%B %d, %Y", "%d %b %Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(head, form).strftime("%Y-%m-%d"), rest
        except ValueError:
            pass
    return "", text


def _notebook_path(topic: str) -> Path:
    return TOPICS_DIR / (re.sub(r'[<>:"/\\|?*.\x00-\x20]+', "_", topic.strip().lower()) + ".md")


def _load_notebook(path: Path) -> str | None:
    return path.read_text(encoding="utf-8-sig", errors="replace") if path.exists() else None


def _save_notebook(path: Path, text: str) -> None:
    """Written beside it and then swapped, so a crash can't leave half a notebook."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def _create_initial_notebook(topic: str) -> str:
    return f"""# {topic}

- Following since: {_now()}
- Last checked: never
- Last problem: none

## Current picture
(nothing found yet)

## Timeline
| Published (or found) | What | Link |
|----------------------|------|------|

## Key numbers
| Published (or found) | Number | Said in | Link |
|----------------------|--------|---------|------|

## Findings

## Source links
| Found | Title | Link | Found by |
|-------|-------|------|----------|

## Notes
"""


def _section(text: str, heading: str) -> list[str]:
    """The lines of one part of the notebook."""
    m = re.search(rf"(?ms)^## {re.escape(heading)}[ \t]*\n(.*?)(?=^## |\Z)", text)
    return [line for line in m.group(1).splitlines() if line.strip()] if m else []


def _add(text: str, heading: str, new: list[str], replace: bool = False) -> str:
    """Put lines at the top of a part (in a table: under its header). A part deleted by hand comes back."""
    if not new:
        return text
    lines = text.rstrip().split("\n")
    at = next((i for i, line in enumerate(lines) if line.strip() == f"## {heading}"), -1)
    if at < 0:
        lines += ["", f"## {heading}"]
        at = len(lines) - 1
    end = next((i for i in range(at + 1, len(lines)) if lines[i].startswith("## ")), len(lines))
    if replace:
        lines[at + 1:end] = [*new, ""]
    else:
        top = next((i + 1 for i in range(at + 1, end) if re.fullmatch(r"\|[-:| ]+\|", lines[i].strip())), at + 1)
        lines[top:top] = new
    return "\n".join(lines) + "\n"


def _stamp(text: str, name: str, value: str) -> str:
    """Set one of the lines at the top ("- Last checked: ...")."""
    line = f"- {name}: {value}"
    out, n = re.subn(rf"(?m)^- {name}:.*$", lambda _: line, text, count=1)
    return out if n else text.replace("\n", f"\n\n{line}\n", 1)


def _state(text: str) -> str:
    """How fresh a notebook is, in words."""
    def top(name: str) -> str:
        m = re.search(rf"(?m)^- {name}:[ \t]*(.+)$", text)
        return m.group(1).strip() if m else "unknown"
    n, problem = len(_section(text, "Findings")), top("Last problem")
    return (f"{n} finding{'' if n == 1 else 's'} saved, last checked: {top('Last checked')}"
            + (f", last problem: {problem}" if problem not in ("none", "unknown") else ""))


def _topics() -> list[tuple[str, Path]]:
    """[(name as it was given, notebook)] of every followed topic."""
    out = []
    for f in sorted(TOPICS_DIR.glob("*.md")):
        out.append(((_load_notebook(f) or "").split("\n", 1)[0].removeprefix("#").strip() or f.stem, f))
    return out


def _words(text: str) -> set[str]:
    """The words that say what it is about (split at signs, not by \\w: "C++" and Indian scripts stay whole)."""
    return {w for w in re.split(r"[\s.,;:!?()\"'’/\\-]+", text.lower()) if w} - _SMALL


def _find(topic: str, exact: bool) -> tuple[str, Path] | None:
    """The followed topic that is meant: the same name, else the only one that has its words ("OpenAI" finds
    "how OpenAI is doing"). Deleting a notebook needs the exact name."""
    path, words, known = _notebook_path(topic), _words(topic), _topics()
    same = [t for t in known if t[1].name == path.name]
    near = [t for t in known if words and words <= _words(t[0])]
    return same[0] if same else near[0] if len(near) == 1 and not exact else None


# ---------------------------------------------------------------------------------------- searching and saving
def _search(query: str) -> tuple[list[Row], str]:
    """(results, or why there are none) from Jarvis's normal web search, read the way jarvis_create does it."""
    from openjarvis.tools.web_search import WebSearchTool

    try:
        res = WebSearchTool().execute(query=query, max_results=5)
    except Exception as exc:  # noqa: BLE001
        return [], _clean(f"{type(exc).__name__}: {exc}", 120)
    rows = []
    for block in str(res.content or "").split("\n---\n"):
        t = re.search(r"###\s*(.+)", block)
        u = re.search(r"Source:\s*(\S+)", block)
        s = re.search(r"Summary:\s*(.+)", block, re.S)
        if u and u.group(1).startswith("http"):
            day, body = _dated(s.group(1).strip() if s else "")
            rows.append((_clean(t.group(1) if t else u.group(1), 120), u.group(1).replace("|", "%7C"), _clean(body, 400), day))
    # a search that broke down still answers "No results found."; the reason is only in its details
    why = (res.metadata or {}).get("fallback_reason") or ("" if res.success else res.content)
    return rows, "" if rows else "no pages found" + (f" ({_clean(why, 120)})" if why else "")


def _search_all(topic: str) -> tuple[dict[str, list[Row]], str]:
    """({angle: results}, what went wrong). Two searches at a time: the free search sites block bursts."""
    pool = cf.ThreadPoolExecutor(2, thread_name_prefix="follow-topic")
    try:
        jobs = {pool.submit(_search, f"{topic} {words} {datetime.now().year}"): angle
                for angle, words in SEARCH_ANGLES.items()}
        cf.wait(jobs, timeout=SEARCH_LIMIT)
        found: dict[str, list[Row]] = {}
        problems: dict[str, str] = {}
        for job, angle in jobs.items():
            rows, why = job.result() if job.done() else ([], "it took too long")
            if rows:
                found[angle] = rows
            else:
                problems[angle] = why
        return found, f"{', '.join(problems)}: {'; '.join(dict.fromkeys(problems.values()))}" if problems else ""
    finally:
        pool.shutdown(wait=False, cancel_futures=True)


def _merge(text: str, found: dict[str, list[Row]]) -> tuple[str, int, int]:
    """Add what the notebook does not have yet. Returns (notebook, new findings, new source links)."""
    today, pages = _now()[:10], set()
    findings, links, numbers, events = [], [], [], []
    for angle, rows in found.items():
        for title, url, body, day in rows:
            page, what = url.split("#")[0].rstrip("/"), f"**{title}**: {body} Source: {url} (found "
            saved = max((d if d[0].isdigit() else seen for d, seen in re.findall(
                rf"(?m)^- (\S+) .*Source: {re.escape(url)} \(found ([\d-]+)\)", text)), default="")
            # Not new: found from two angles, says the same as before, or is no younger than what was saved from this page
            # (each search site shows another piece of the same old page).
            known = page in pages or what in text or (saved and day and day <= saved)
            pages.add(page)
            if known:
                continue
            findings.append(f"- {day or '(no date)'} [{angle}] {what}{today})")
            events.append(f"| {day or today} | {title} | {url} |")
            if not saved:
                links.append(f"| {today} | {title} | {url} | {angle} |")
            said = next((s for s in re.split(r"(?<=[.!?])\s+", body) if _NUMBER.search(s)), "")
            if said:
                number = _NUMBER.search(said).group(0).strip(" .,")
                numbers.append(f"| {day or today} | {number} | {_clean(said, 200)} | {url} |")
    if not findings:
        return text, 0, 0
    text = _add(_add(text, "Findings", findings), "Source links", links)
    text = _add(text, "Key numbers", numbers[:10])
    old = _section(text, "Timeline")               # the timeline is kept in order, newest day first
    rows = [r for r in old if re.match(r"\| \d{4}-", r)]
    text = _add(text, "Timeline", [r for r in old if r not in rows]
                + sorted(events + rows, key=lambda r: r[:12], reverse=True), replace=True)
    newest = [next((line for line in _section(text, "Findings") if f" [{angle}] " in line), "") for angle in SEARCH_ANGLES]
    return _add(text, "Current picture", [line for line in newest if line], replace=True), len(findings), len(links)


def _update(topic: str, path: Path) -> tuple[bool, str]:
    """Search, save what is new and say what really happened: (it worked, in words). Never raises."""
    try:
        found, problem = _search_all(topic)
        with _LOCK:                                # searching took a while: use the notebook as it is now
            text = _load_notebook(path)
            if text is None:
                return False, f"'{topic}' was unfollowed while I was searching, so nothing was saved."
            if not found:
                _save_notebook(path, _stamp(text, "Last problem", f"{_now()}, the web search gave nothing ({_clean(problem, 200)})"))
                return False, f"The web search gave nothing about '{topic}', so nothing was saved ({problem}). Try again later."
            text, new, links = _merge(text, found)
            text = _stamp(text, "Last checked", f"{_now()} ({new} new)")
            _save_notebook(path, _stamp(text, "Last problem", "none"))
        said = (f"Saved {new} new finding{'' if new == 1 else 's'} and {links} new source link{'' if links == 1 else 's'} about "
                f"'{topic}' in {path}." if new else
                f"I searched the web for '{topic}': everything it found is in the notebook already, so nothing was added.")
        if problem:
            said += f" Only {len(found)} of the {len(SEARCH_ANGLES)} searches worked (nothing for {problem})."
        return True, said + ("\nThe current picture:\n" + "\n".join(_section(text, "Current picture")) if new else "")
    except Exception as exc:  # noqa: BLE001 - also runs in the background: the reason has to reach the answer
        return False, f"The update of '{topic}' stopped, so nothing was saved: {type(exc).__name__}: {exc}"


def _run_update(topic: str, path: Path, wait: float) -> tuple[bool, str]:
    """The update in a thread of its own; the answer waits a little, so it can tell what came out of it."""
    with _LOCK:
        if path.name in _RUNNING:
            return True, f"An update of '{topic}' is running already; look with 'ask' or 'list' in a minute."
        _RUNNING.add(path.name)
    out: list[tuple[bool, str]] = []

    def work() -> None:
        try:
            out.append(_update(topic, path))
        finally:
            with _LOCK:
                _RUNNING.discard(path.name)

    thread = threading.Thread(target=work, daemon=True, name="follow-topic")
    thread.start()
    thread.join(wait)
    return out[0] if out else (True, f"Still searching the web for '{topic}'; nothing is saved yet. Look with 'ask' or "
                                     "'list' in a minute or two: it also says so there if the search failed.")


# ---------------------------------------------------------------------------------------- answering
def _pick(topic: str, text: str, question: str) -> str:
    """All of the notebook when it is short, else its summary and the findings that share most words with the question."""
    if len(text) <= ASK_MAX:
        return text
    want = {w[:6] for w in _words(question) - _words(topic)}         # "revenues" also finds "revenue"
    picture = _section(text, "Current picture")
    rows = [r for r in _section(text, "Findings") if r not in picture]
    score = {r: sum(w in r.lower() for w in want) for r in rows}
    fits = [r for r in sorted(rows, key=lambda r: -score[r]) if score[r]]      # equal ones stay newest first
    head = ("Findings that fit the question:" if fits else "The newest other findings:" if not want else
            "No other finding shares a word with the question. The newest ones:")
    parts = ["Current picture:", *picture, "", head, *(fits or rows)]
    notes = _clean(" ".join(_section(text, "Notes")), 1000)
    out = f"Notes: {notes}\n\n" if notes else ""
    for part in parts:
        if len(out) + len(part) > ASK_MAX:
            break
        out += part + "\n"
    return out


@ToolRegistry.register("follow_topic")
class FollowTopicTool(BaseTool):
    """Keep a notebook with sources about each topic the user follows."""

    tool_id = "follow_topic"
    is_local = False                       # hands back text from web pages: checked for hidden orders like web_search

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="follow_topic",
            description=(
                "Keep learning about a changing topic (a company, a technology, a trend) in a notebook with sources: 'follow "
                "...', 'keep an eye on ...', 'which topics do you follow', questions about a followed topic. Actions: follow "
                "(make the notebook and search the web a first time), update (search again now, add what is new), ask (what "
                "the notebook says about a question: answer from it and name the sources), list (followed topics and how fresh "
                "they are), unfollow (stop; deletes the notebook). The answer says what was really saved, or why nothing was: "
                "tell the user exactly that."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["follow", "unfollow", "list", "update", "ask"],
                        "description": "What to do",
                    },
                    "topic": {
                        "type": "string",
                        "description": "Short topic name (e.g. 'OpenAI', 'Tesla', 'quantum computing'); not needed for list",
                    },
                    "question": {
                        "type": "string",
                        "description": "For ask: the user's question about the topic",
                    },
                    "background": {
                        "type": "boolean",
                        "description": "For update: true = answer after 20 seconds at most, false = wait until it is finished",
                        "default": True,
                    },
                },
                "required": ["action"],
            },
            category="research",
            timeout_seconds=float(SEARCH_LIMIT + 80),
        )

    def execute(self, **params: Any) -> ToolResult:
        try:
            success, text = self._do(
                str(params.get("action") or "").strip().lower(), " ".join(str(params.get("topic") or "").split()),
                str(params.get("question") or "").strip(),
                str(params.get("background", True)).strip().lower() not in ("false", "no", "0"))
        except OSError as exc:
            success, text = False, f"I couldn't read or save the notebook, so nothing was changed: {exc}"
        return ToolResult(tool_name="follow_topic", content=text, success=success)

    def _do(self, action: str, topic: str, question: str, background: bool) -> tuple[bool, str]:
        known = _topics()
        names = ("Followed topics: " + ", ".join(name for name, _ in known) if known else "No topic is followed yet") + "."
        if action == "list":
            return True, names if not known else f"Following {len(known)} topic{'' if len(known) == 1 else 's'}:\n" + "\n".join(
                f"- {name}: {_state(_load_notebook(path) or '')}" for name, path in known)
        if action not in ("follow", "unfollow", "update", "ask"):
            return False, f"Unknown action '{action}'. Use follow, unfollow, list, update or ask."
        if not topic:
            return False, f"Which topic? {names}"
        if action == "follow":
            if len(topic) > 80:
                return False, "That is too long for a name. Give the topic in a few words."
            path = next((p for name, p in known if _words(topic) and _words(name) == _words(topic)), _notebook_path(topic))
            text = _load_notebook(path)            # "how OpenAI is doing" is the same topic as "OpenAI"
            if text and _section(text, "Findings"):
                return True, f"'{topic}' is followed already ({_state(text)}). Use update to look for news, ask to read it."
            if text is None:
                with _LOCK:
                    _save_notebook(path, _create_initial_notebook(topic))
            worked, said = _run_update(topic, path, FOLLOW_WAIT)
            return worked, f"'{topic}' is followed now.\n{said}"
        hit = _find(topic, exact=action == "unfollow")
        if hit is None:
            return False, f"'{topic}' is not followed. {names} Use follow to start with a new one."
        name, path = hit
        if action == "unfollow":
            with _LOCK:
                path.unlink()
            return True, f"Stopped following '{name}' and deleted its notebook."
        if action == "update":
            return _run_update(name, path, UPDATE_WAIT if background else SEARCH_LIMIT + 60)
        text = _load_notebook(path) or ""
        if not _section(text, "Findings") and not _section(text, "Notes"):
            return False, f"The notebook about '{name}' is still empty ({_state(text)}), so it can't answer. Use update first."
        return True, (f"From the notebook about '{name}' ({_state(text)}):\n\n{_pick(name, text, question)}\n---\n"
                      f"Answer from this: {question or 'what is the newest state?'} Name the sources and their dates. If it "
                      "isn't in there, say so; update looks for news.")
