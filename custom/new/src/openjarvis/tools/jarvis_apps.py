"""Connect apps the easy way: the /apps page (one click, or paste one key) + the connect_app tool.

2026-12-15, the user: "make connecting apps easier to jarvis".

Apps are MCP servers reached by a web link (the same thing Claude's connectors use). They are saved in
OpenJarvis/data/apps.json as [{"id", "name", "url", "token", "on"}]; mcp/loader.py adds them at start-up and
their tools are always allowed (cli/serve.py). The result of each connection is in data/apps-status.json.
Keys are typed on the page by the user; the page only works on this PC (never through the phone link).
"""
from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse

from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult
from openjarvis.tools._stubs import BaseTool, ToolSpec

log = logging.getLogger("openjarvis")

ROOT = Path.home() / "OpenJarvis"
APPS = ROOT / "data" / "apps.json"
STATUS = ROOT / "data" / "apps-status.json"
PAGE = Path(__file__).resolve().parent.parent / "server" / "apps_page.html"
SKILLS_PAGE = Path(__file__).resolve().parent.parent / "server" / "skills_page.html"

# Ready-made apps. needs: "" = nothing, "token" = paste a key, "url_key" = the key goes into the link.
CATALOG = [
    {"id": "zapier", "name": "Zapier - 8,000+ apps", "needs": "token",
     "url": "https://mcp.zapier.com/api/mcp/mcp",
     "what": "One key connects Gmail, Google Sheets, Notion, Slack, Instagram, Trello, Todoist and thousands more. "
             "You choose exactly which actions Jarvis may use.",
     "how": "Open mcp.zapier.com and sign in (free). Make a new MCP server, add the apps and actions you want "
            "Jarvis to use, then open its Connect tab and copy the API key (the Bearer token). Paste it below.",
     "link": "https://mcp.zapier.com"},
    {"id": "github", "name": "GitHub", "needs": "token",
     "url": "https://api.githubcopilot.com/mcp/",
     "what": "Your repositories, issues and pull requests.",
     "how": "On github.com open Settings > Developer settings > Personal access tokens > Fine-grained tokens > "
            "Generate new token. Give it read access to what Jarvis should see, then copy the token and paste it "
            "below.",
     "link": "https://github.com/settings/personal-access-tokens/new"},
    {"id": "tavily", "name": "Tavily web search", "needs": "url_key",
     "url": "https://mcp.tavily.com/mcp/?tavilyApiKey={KEY}",
     "what": "A stronger web search and page reader for research (free monthly allowance).",
     "how": "Sign up at app.tavily.com (free), copy your API key from the dashboard and paste it below.",
     "link": "https://app.tavily.com"},
    {"id": "deepwiki", "name": "DeepWiki", "needs": "",
     "url": "https://mcp.deepwiki.com/mcp",
     "what": "Explains any public GitHub project: what it does and how its code works. No account needed.",
     "how": "", "link": "https://deepwiki.com"},
    {"id": "context7", "name": "Context7 coding docs", "needs": "",
     "url": "https://mcp.context7.com/mcp",
     "what": "Up-to-date documentation for programming libraries, so coding answers aren't outdated.",
     "how": "", "link": "https://context7.com"},
    {"id": "huggingface", "name": "Hugging Face", "needs": "",
     "url": "https://huggingface.co/mcp",
     "what": "Search AI models, datasets, research papers and demo apps.",
     "how": "", "link": "https://huggingface.co"},
    {"id": "mslearn", "name": "Microsoft Learn", "needs": "",
     "url": "https://learn.microsoft.com/api/mcp",
     "what": "Official answers about Windows, Office, Excel, Azure and other Microsoft products.",
     "how": "", "link": "https://learn.microsoft.com"},
]

BUILT_IN = [
    ("PC apps, files and settings", "open apps, folders, files and Windows settings"),
    ("Gmail and Google Calendar", "read mail, find events, add events"),
    ("Your phone", "notifications, reminders, the Jarvis phone app"),
    ("Web search and web pages", "search and read any page"),
    ("Pictures", "create images"),
    ("Memory map", "what Jarvis knows about you"),
]


def _ok(text: str, success: bool = True) -> ToolResult:
    return ToolResult(tool_name="connect_app", content=text, success=success)


def load_apps() -> list[dict]:
    try:
        d = json.loads(APPS.read_text(encoding="utf-8"))
        return d if isinstance(d, list) else []
    except (OSError, ValueError):
        return []


def save_apps(apps: list[dict]) -> None:
    APPS.parent.mkdir(parents=True, exist_ok=True)
    APPS.write_text(json.dumps(apps, indent=1), encoding="utf-8")


def status() -> dict:
    try:
        return json.loads(STATUS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def test_connection(url: str, token: str = "") -> dict:
    """Connect once and list the app's tools (no restart). {"ok", "tools"|"error"}"""
    from openjarvis.mcp.client import MCPClient
    from openjarvis.mcp.transport import StreamableHTTPTransport

    client = None
    try:
        client = MCPClient(StreamableHTTPTransport(url=url, token=token or None, request_timeout=30.0))
        client.initialize()
        tools = client.list_tools()
        names = [getattr(t, "name", None) or (t.get("name") if isinstance(t, dict) else str(t)) for t in tools]
        return {"ok": True, "tools": names}
    except Exception as exc:  # noqa: BLE001
        msg = str(exc)
        if "401" in msg or "403" in msg or "Unauthorized" in msg:
            msg = "The app said the key is wrong or missing (check you copied all of it)."
        elif "404" in msg:
            msg = "That link doesn't lead to an app connection (404). Check the link."
        return {"ok": False, "error": msg[:300]}
    finally:
        try:
            if client:
                client.close()
        except Exception:  # noqa: BLE001
            pass


def _mask(app: dict) -> dict:
    a = dict(app)
    if a.get("token"):
        a["token"] = "••••" + a["token"][-4:]
    if a.get("key_in_url"):
        a["url"] = a["url"].split("?")[0] + "?…key hidden…"
    return a


def overview() -> dict:
    st = status()
    apps = [dict(_mask(a), status=st.get(a["name"])) for a in load_apps()]
    connected = {a.get("id") for a in load_apps()}
    return {"apps": apps, "catalog": [c for c in CATALOG if c["id"] not in connected],
            "built_in": [{"name": n, "what": w} for n, w in BUILT_IN]}


def _restart(why: str) -> None:
    (ROOT / "logs" / "restart-request.txt").write_text(f"apps {why} {time.ctime()}", encoding="utf-8")


# ---------------------------------------------------------------- web page + API (this PC only)
router = APIRouter(tags=["apps"])


def _local_only(request: Request) -> None:
    h = request.headers
    remote = (request.client is not None and request.client.host not in ("127.0.0.1", "::1", "localhost")) \
        or "x-forwarded-for" in h or any(k.lower().startswith("tailscale-") for k in h.keys())
    if remote:
        raise HTTPException(403, "Apps and skills can only be changed on the PC itself.")


@router.get("/apps", response_class=HTMLResponse, include_in_schema=False)
def apps_page(request: Request) -> HTMLResponse:
    _local_only(request)
    return HTMLResponse(PAGE.read_text(encoding="utf-8"), headers={"Cache-Control": "no-cache"})


@router.get("/v1/apps")
def apps_list(request: Request) -> dict:
    _local_only(request)
    return overview()


@router.post("/v1/apps/connect")
async def apps_connect(request: Request) -> dict:
    """{id} for a catalog app (+ key), or {name, url, key} for any other app. Tests first, then saves."""
    _local_only(request)
    b = await request.json()
    key = str(b.get("key") or "").strip()
    cat = next((c for c in CATALOG if c["id"] == b.get("id")), None)
    if cat:
        name, url, token, key_in_url = cat["name"], cat["url"], "", False
        if cat["needs"] == "token":
            if not key:
                raise HTTPException(400, "Paste the key first.")
            token = key
        elif cat["needs"] == "url_key":
            if not key:
                raise HTTPException(400, "Paste the key first.")
            url, key_in_url = url.replace("{KEY}", key), True
        app_id = cat["id"]
    else:
        name = str(b.get("name") or "").strip()[:60]
        url = str(b.get("url") or "").strip()
        if not name or not url.startswith("https://"):
            raise HTTPException(400, "Give the app a name and an https:// link.")
        token, key_in_url = key, False
        app_id = "custom-" + "".join(ch for ch in name.lower() if ch.isalnum())[:30]
    result = test_connection(url, token)
    if not result["ok"]:
        return {"ok": False, "error": result["error"]}
    apps = [a for a in load_apps() if a.get("id") != app_id]
    apps.append({"id": app_id, "name": name, "url": url, "token": token, "key_in_url": key_in_url, "on": True,
                 "added": time.strftime("%Y-%m-%d %H:%M")})
    save_apps(apps)
    if b.get("restart", True):
        _restart(f"connect {name}")
    return {"ok": True, "tools": result["tools"], "restarting": bool(b.get("restart", True))}


@router.post("/v1/apps/remove")
async def apps_remove(request: Request) -> dict:
    _local_only(request)
    b = await request.json()
    apps = load_apps()
    keep = [a for a in apps if a.get("id") != b.get("id")]
    if len(keep) == len(apps):
        raise HTTPException(404, "No such app.")
    save_apps(keep)
    _restart("disconnect")
    return {"ok": True}


# ---------------------------------------------------------------- skills page API
@router.get("/skills", response_class=HTMLResponse, include_in_schema=False)
def skills_page(request: Request) -> HTMLResponse:
    _local_only(request)
    return HTMLResponse(SKILLS_PAGE.read_text(encoding="utf-8"), headers={"Cache-Control": "no-cache"})


@router.get("/v1/skills")
def skills_list(request: Request) -> dict:
    _local_only(request)
    from openjarvis.tools import jarvis_skills as js
    out = []
    for s in js.all_skills():
        try:
            s["text"] = js.read_skill(s)
        except OSError:
            s["text"] = ""
        out.append(s)
    return {"skills": out, "folder": str(js.SKILLS)}


@router.post("/v1/skills/save")
async def skills_save(request: Request) -> dict:
    _local_only(request)
    from openjarvis.tools import jarvis_skills as js
    b = await request.json()
    try:
        s = js.save_skill(str(b.get("text") or ""), str(b.get("folder") or ""))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"ok": True, "skill": s}


@router.post("/v1/skills/make")
async def skills_make(request: Request) -> dict:
    _local_only(request)
    from openjarvis.tools import jarvis_skills as js
    b = await request.json()
    what = str(b.get("what") or "").strip()
    if len(what) < 8:
        raise HTTPException(400, "Describe the skill in a sentence or two.")
    import asyncio
    try:
        s = await asyncio.to_thread(js.make_skill, what)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(500, f"Couldn't write the skill: {exc}") from exc
    return {"ok": True, "skill": s}


@router.post("/v1/skills/action")
async def skills_action(request: Request) -> dict:
    _local_only(request)
    from openjarvis.tools import jarvis_skills as js
    b = await request.json()
    action = b.get("action")
    if action == "open-folder":
        import os
        js.SKILLS.mkdir(parents=True, exist_ok=True)
        os.startfile(str(js.SKILLS))  # noqa: S606
        return {"ok": True}
    if action == "import":
        try:
            return {"ok": True, "added": js.import_skill(str(b.get("path") or ""))}
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
    s = js.find(str(b.get("folder") or ""))
    if not s:
        raise HTTPException(404, "No such skill.")
    if action in ("on", "off"):
        js.set_on(s, action == "on")
    elif action == "remove":
        js.remove_skill(s)
    else:
        raise HTTPException(400, "Unknown action.")
    return {"ok": True}


# ---------------------------------------------------------------- tool
@ToolRegistry.register("connect_app")
class ConnectAppTool(BaseTool):
    tool_id = "connect_app"

    @property
    def spec(self) -> ToolSpec:
        names = ", ".join(c["name"] for c in CATALOG)
        return ToolSpec(
            name="connect_app",
            description=(
                "Connect Jarvis to other apps and services (like Claude's connectors). Use when the user wants to "
                "connect / link / add an app (Notion, Google Sheets, Slack, GitHub, Instagram, Trello, ...) or asks "
                "which apps are connected. action 'page' opens the Apps page where they connect with one click or "
                f"by pasting one key (ready-made: {names}; Zapier covers almost any other app). action 'list' says "
                "what is connected. Never ask the user to paste keys in chat: keys go on the Apps page."),
            parameters={"type": "object", "properties": {
                "action": {"type": "string", "enum": ["page", "list"]},
                "app": {"type": "string", "description": "the app the user wants, if they named one"}},
                "required": ["action"]},
            category="system",
        )

    def execute(self, **params: Any) -> ToolResult:
        action = str(params.get("action") or "list").lower()
        app = str(params.get("app") or "").strip()
        if action == "page":
            import webbrowser
            webbrowser.open("http://127.0.0.1:8000/apps")
            hint = ""
            if app:
                match = next((c for c in CATALOG if app.lower().split()[0] in c["name"].lower()), None)
                hint = (f" '{match['name']}' is on the page: {match['how'] or 'just click Connect.'}" if match else
                        f" '{app}' isn't a ready-made card, so the easy way is the Zapier card (it covers {app} and "
                        "thousands of other apps), or 'Any other app' if the app gives you its own MCP link.")
            return _ok("Opened the Apps page on the PC." + hint + " Keys are pasted on that page, never in chat. "
                       "Tell the user this briefly.")
        ov = overview()
        lines = [f"- {a['name']}: " + ("connected" if (a.get("status") or {}).get("ok") else
                 ("not working: " + (a.get("status") or {}).get("error", "")) if a.get("status") else
                 "saved, connects at the next restart") for a in ov["apps"]]
        return _ok("Built in: " + ", ".join(b["name"] for b in ov["built_in"]) + ".\nConnected apps:\n"
                   + ("\n".join(lines) or "- none yet") + "\nMore can be connected on the Apps page.")


# ---------------------------------------------------------------------------------------------------------
# The floating buddy's word helper (2026-12-15): double-click a word anywhere and the buddy shows its meaning
# (the Tamil word was taken out at the user's request). A direct, tool-free model call (much faster than a whole chat turn). Local only.
WORD_PROMPT = (
    "You are a pocket dictionary for a student. Reply in exactly this form and nothing else:\n"
    "MEANING: <a simple meaning in at most 18 words, fitting the context if one is given>")


@router.post("/v1/buddy/word")
async def buddy_word(request: Request):
    import asyncio
    import re

    from openjarvis.server import command_router as cr

    _local_only(request)
    b = await request.json()
    word = re.sub(r"[^\w\s'-]", "", str(b.get("word") or ""))[:60].strip()
    ctx = " ".join(str(b.get("context") or "").split())[:300]
    if not word:
        return JSONResponse({"ok": False})
    try:
        text = await asyncio.to_thread(cr._ask_llm, WORD_PROMPT,
                                       f"Word: {word}" + (f"\nContext: {ctx}" if ctx else ""), 900)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"ok": False, "error": exc.__class__.__name__})
    raw = text or ""
    text = re.sub(r"<think>.*?</think>", "", raw, flags=re.S)
    text = re.sub(r"^.*</think>", "", text, flags=re.S).replace("**", "")
    mean = re.search(r"MEANING\s*:\s*(.+)", text, re.I)
    if not mean:                                     # no labels: use the first real line as the meaning
        first = next((ln.strip() for ln in text.splitlines() if len(ln.strip()) > 3), "")
        mean = re.match(r"(.+)", first) if first else None
    if not mean:
        log.info("buddy word: no answer (%d chars back)", len(raw))
    meaning = mean.group(1).strip()[:200] if mean else ""
    meaning = re.split(r"\s*TAMIL\s*:", meaning, flags=re.I)[0].strip()
    return JSONResponse({"ok": bool(meaning), "word": word, "meaning": meaning})


# Faster lessons (2026-12-15): the buddy's Explain button makes the lesson card directly with the visual_explain
# tool instead of a whole chat turn first (about 70 s -> 10-20 s). Returns the script he says. Local only.
@router.post("/v1/buddy/lesson")
async def buddy_lesson(request: Request):
    import asyncio
    import re

    from openjarvis.tools.jarvis_buddy import VisualExplainTool

    _local_only(request)
    b = await request.json()
    topic = " ".join(str(b.get("topic") or "").split())[:1500]
    about = "screen" if b.get("about") == "screen" else "topic"
    if about == "topic" and not topic:
        return JSONResponse({"ok": False, "error": "no topic"})
    res = await asyncio.to_thread(lambda: VisualExplainTool().execute(topic=topic, about=about))
    text = getattr(res, "content", "") or ""
    if not getattr(res, "success", False):
        return JSONResponse({"ok": False, "error": text[:300]})
    m = re.search(r"markdown, nothing before it\): (.*)$", text, re.S)
    return JSONResponse({"ok": True, "say": (m.group(1) if m else text).strip()[:3000]})


# Save a lesson card as a page in Desktop\JARVIS\Study (2026-12-15, the card's Save button).
@router.post("/v1/buddy/save-lesson")
async def buddy_save_lesson(request: Request):
    import base64
    import html
    import time as _t
    from pathlib import Path as _P

    from openjarvis.tools.jarvis_study import _safe, _study_dir

    _local_only(request)
    card = await request.json()
    title = str(card.get("title") or "Lesson")[:80]
    steps = [str(s)[:300] for s in (card.get("steps") or [])][:8]
    flow = [str(s)[:40] for s in (card.get("flow") or [])][:8]
    say = str(card.get("say") or "")[:3000]
    pic = ""
    img = _P(str(card.get("image") or ""))
    cards_dir = _P.home() / "OpenJarvis" / "data" / "buddy-cards"
    try:
        if img.is_file() and img.resolve().parent == cards_dir.resolve():
            pic = "data:image/jpeg;base64," + base64.b64encode(img.read_bytes()).decode()
    except OSError:
        pic = ""
    e = html.escape
    flow_html = " <span class=ar>&rarr;</span> ".join(f"<span class=chip>{e(f)}</span>" for f in flow)
    steps_html = "".join(f"<li>{e(s)}</li>" for s in steps)
    page = f"""<!doctype html><html><head><meta charset=utf-8><title>{e(title)}</title>
<meta name=viewport content="width=device-width,initial-scale=1"><style>
body{{background:#05080c;color:#eaf4ff;font:17px/1.6 'Segoe UI',sans-serif;margin:0;padding:32px}}
.card{{max-width:760px;margin:auto;background:linear-gradient(#0e1826,#05080c);border:1.5px solid #3a96d6;
border-radius:20px;padding:28px}}.tag{{color:#4cc3ff;font-size:12px;letter-spacing:2px}}h1{{margin:6px 0 18px}}
img{{width:100%;border-radius:12px;border:1px solid #3a96d6;margin-bottom:16px}}
.chip{{display:inline-block;background:#102842;border:1px solid #3a96d6;border-radius:99px;padding:3px 14px;
color:#bfe6ff;font-weight:600;margin:4px 0}}.ar{{color:#4cc3ff}}ol{{padding-left:22px}}li{{margin:10px 0}}
.say{{color:#8ea5bc;border-top:1px solid #1f3550;margin-top:20px;padding-top:14px}}
.when{{color:#8ea5bc;font-size:13px}}</style></head><body><div class=card>
<div class=tag>LESSON</div><h1>{e(title)}</h1>{f'<img src="{pic}" alt="">' if pic else ''}
<div>{flow_html}</div><ol>{steps_html}</ol>
{f'<div class=say><b>What Jarvis said:</b> {e(say)}</div>' if say else ''}
<p class=when>Saved {_t.strftime('%d %b %Y, %H:%M')}</p></div></body></html>"""
    path = _study_dir() / f"Lesson - {_safe(title)}.html"
    n = 2
    while path.exists():
        path = _study_dir() / f"Lesson - {_safe(title)} ({n}).html"
        n += 1
    path.write_text(page, encoding="utf-8")
    return JSONResponse({"ok": True, "path": str(path), "folder": str(_study_dir())})


# Learn about the user from the screen (2026-12-15, the user: "read the screen and understand about me to save it
# in memory map", "every second"). The buddy checks the window in front every second; when you settle on a new
# page/document it sends that window's TEXT (read with UI Automation - no picture of the screen is taken).
# Texts are collected here and, every few minutes, Jarvis picks out lasting facts ABOUT THE USER for the memory
# map. Private things (chats, mail, banking, passwords, InPrivate windows, exams) are skipped by the buddy and
# secrets are never stored (memory_map's own filters).
_SCREEN_BUF: list = []
_SCREEN_STATE = {"busy": False, "last": 0.0}


def _screen_digest() -> None:
    from openjarvis.server import memory_map as mm

    try:
        items, _SCREEN_BUF[:] = list(_SCREEN_BUF), []
        if not items:
            return
        parts = [f"[{it['app']}] {it['title']}\n{it['text']}" for it in items]
        text = ("These are windows the user had open on their PC (title, then the text shown). Keep ONLY lasting "
                "facts ABOUT THE USER: what they study (subjects, units, college), their projects and what they "
                "build, the apps/tools they use, their interests, goals and deadlines. Do NOT store the content of "
                "articles, videos or pages themselves, and nothing about other people's private messages.\n\n"
                + "\n\n---\n\n".join(parts))[:9000]
        added, updated = mm._extract("your screen", text, 8)
        if added or updated:
            mm.write_summary()
        log.info("screen learn: %d windows read -> %d new, %d updated memories", len(items), added, updated)
    except Exception:  # noqa: BLE001
        log.exception("screen learn failed")
    finally:
        _SCREEN_STATE["busy"] = False
        _SCREEN_STATE["last"] = __import__("time").time()


@router.post("/v1/memory/screen-now")
async def memory_screen_now(request: Request):
    """Which window is in front (title only, kept in memory; a private one clears it)."""
    from openjarvis.server import chat_context, memory_map as mm

    _local_only(request)
    b = await request.json()
    title = " ".join(str(b.get("title") or "").split())[:150]
    chat_context.set_now(" ".join(str(b.get("app") or "").split())[:40], title,
                         bool(b.get("private")) or mm.is_secret(title))
    return JSONResponse({"ok": True})


@router.post("/v1/memory/screen-learn")
async def memory_screen_learn(request: Request):
    import threading
    import time as _t

    from openjarvis.server import memory_map as mm

    _local_only(request)
    b = await request.json()
    app = " ".join(str(b.get("app") or "").split())[:40]
    title = " ".join(str(b.get("title") or "").split())[:150]
    text = " ".join(str(b.get("text") or "").split())[:2500]
    if len(text) < 40 or mm.is_secret(title):
        return JSONResponse({"ok": False, "why": "too little text"})
    from openjarvis.server import chat_context

    chat_context.set_text(app, title, text)       # (for "what does this mean?" questions, 2026-12-24)
    _SCREEN_BUF.append({"t": _t.time(), "app": app, "title": title, "text": text})
    del _SCREEN_BUF[:-12]                         # at most 12 windows per read
    total = sum(len(i["text"]) for i in _SCREEN_BUF)
    due = total > 7000 or _t.time() - _SCREEN_BUF[0]["t"] > 300
    if due and not _SCREEN_STATE["busy"] and _t.time() - _SCREEN_STATE["last"] > 120:
        _SCREEN_STATE["busy"] = True
        threading.Thread(target=_screen_digest, daemon=True, name="screen-learn").start()
    return JSONResponse({"ok": True, "waiting": len(_SCREEN_BUF)})
