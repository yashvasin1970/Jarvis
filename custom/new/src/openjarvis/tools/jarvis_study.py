"""Study helper (2026-12-01; the user picked "Study helper. Quiz you from a PDF, make flashcards, or
summarise a lecture recording").

- transcribe_recording: a lecture/class recording (audio or video on the Desktop) -> a transcript
  saved in Desktop\\JARVIS\\Study, returned so Jarvis can summarise it, make notes, cards or a quiz.
  It goes through Jarvis's own listening engine (Whisper on the graphics card) via the local
  /v1/speech/transcribe endpoint, so a long recording gets a long time limit.
- make_flashcards: a flip-card page (shuffle, "got it / again", keyboard) + an Anki-ready CSV.
- make_quiz: a multiple-choice quiz page with instant feedback, explanations, score and
  "retry the ones I missed".
Pages are single offline HTML files in Desktop\\JARVIS\\Study and open in the browser.
Quizzing inside the chat needs no tool: Jarvis asks one question at a time (see make_quiz's text).
"""

from __future__ import annotations

import csv
import html
import json
import logging
import os
import re
import time
from pathlib import Path
from typing import Any, List

from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult
from openjarvis.tools._stubs import BaseTool, ToolSpec

logger = logging.getLogger(__name__)

AUDIO_VIDEO = {".mp3", ".wav", ".m4a", ".aac", ".ogg", ".opus", ".flac", ".wma", ".webm",
               ".mp4", ".mkv", ".mov", ".avi", ".m4v", ".3gp"}
MAX_BYTES = 700 * 2**20
RETURN_CHARS = 45_000


def _jarvis_folder() -> Path:
    base = os.environ.get("OPENJARVIS_TASK_RESULTS_DIR", "").strip()
    return Path(base).expanduser().parent if base else Path.home() / "Desktop" / "JARVIS"


def _desktop() -> Path:
    return _jarvis_folder().parent


def _study_dir() -> Path:
    d = _jarvis_folder() / "Study"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _safe(name: str, default: str = "Study") -> str:
    s = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', " ", name or "").strip(" .")
    return (s[:60] or default)


def _find_on_desktop(path: str) -> Path | None:
    """A file the user named: full path or just the file name (searched on the Desktop)."""
    p = Path(path.strip().strip('"'))
    desk = _desktop().resolve()
    cands = [p] if p.is_absolute() else [desk / p]
    if not p.is_absolute() or not p.exists():
        name = p.name.lower()
        for root, _dirs, files in os.walk(desk):
            for f in files:
                if f.lower() == name:
                    cands.append(Path(root) / f)
            if len(cands) > 6:
                break
    for c in cands:
        try:
            r = c.resolve()
            r.relative_to(desk)                      # Desktop files only (like the file tools)
            if r.is_file():
                return r
        except (OSError, ValueError):
            continue
    return None


def _port() -> str:
    try:
        root = Path(__file__).resolve().parents[4]   # ...\OpenJarvis
        for line in (root / "JARVIS-SETTINGS.txt").read_text(encoding="utf-8-sig").splitlines():
            k, sep, v = line.partition("=")
            if sep and k.strip().upper() == "PORT" and v.strip():
                return v.strip()
    except OSError:
        pass
    return "8000"


def _open(p: Path) -> None:
    try:
        os.startfile(str(p))  # noqa: S606 - our own generated page
    except OSError:
        logger.debug("could not open %s", p, exc_info=True)


# ------------------------------------------------------------------ transcribe_recording

@ToolRegistry.register("transcribe_recording")
class TranscribeRecordingTool(BaseTool):
    tool_id = "transcribe_recording"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="transcribe_recording",
            description=(
                "Turn a lecture, class or meeting RECORDING (audio or video file on the user's Desktop, e.g. "
                "'lecture 5.mp3' or a full path) into text, saved as a transcript in the JARVIS\\Study folder. "
                "Then summarise it, make notes, flashcards (make_flashcards) or a quiz (make_quiz) as the user "
                "asked. Long recordings take a minute or two - tell the user to wait."),
            parameters={"type": "object", "properties": {
                "path": {"type": "string", "description": "File name or full path of the recording."},
                "language": {"type": "string", "description": "Optional language code, e.g. 'en', 'ta', 'hi'."}},
                "required": ["path"]},
            category="study",
            timeout_seconds=1500,
        )

    def execute(self, **params: Any) -> ToolResult:
        f = _find_on_desktop(str(params.get("path") or ""))
        if f is None:
            return ToolResult(tool_name="transcribe_recording", success=False,
                              content="I couldn't find that recording on the Desktop. Ask for the exact file name.")
        if f.suffix.lower() not in AUDIO_VIDEO:
            return ToolResult(tool_name="transcribe_recording", success=False, content=(
                f"{f.name} isn't an audio or video file. For PDFs use pdf_extract; Word/PowerPoint: read_document."))
        if f.stat().st_size > MAX_BYTES:
            return ToolResult(tool_name="transcribe_recording", success=False,
                              content="That recording is over 700 MB - too big. Ask the user for a shorter part.")
        import httpx

        t0 = time.time()
        data = {"warmup": "1"}
        if params.get("language"):
            data["language"] = str(params["language"])
        try:
            with f.open("rb") as fh:
                r = httpx.post(f"http://127.0.0.1:{_port()}/v1/speech/transcribe",
                               files={"file": (f.name, fh, "application/octet-stream")}, data=data,
                               timeout=httpx.Timeout(1400.0, connect=10.0))
            r.raise_for_status()
            res = r.json()
        except Exception as exc:  # noqa: BLE001
            return ToolResult(tool_name="transcribe_recording", success=False,
                              content=f"Transcribing failed: {exc}")
        text = (res.get("text") or "").strip()
        if not text:
            return ToolResult(tool_name="transcribe_recording", success=False,
                              content="No speech was heard in that recording.")
        mins = (res.get("duration_seconds") or 0) / 60
        # readable paragraphs: break after sentences, ~6 sentences each
        sents = re.split(r"(?<=[.!?])\s+", text)
        paras = [" ".join(sents[i:i + 6]) for i in range(0, len(sents), 6)]
        out = _study_dir() / f"{_safe(f.stem)} - transcript.txt"
        out.write_text(f"Transcript of {f.name} ({mins:.0f} min), made by Jarvis {time.strftime('%d %b %Y')}\n\n"
                       + "\n\n".join(paras) + "\n", encoding="utf-8")
        cut = text if len(text) <= RETURN_CHARS else text[:RETURN_CHARS] + " [...transcript continues in the file]"
        return ToolResult(tool_name="transcribe_recording", success=True, content=(
            f"Transcribed {f.name}: {mins:.0f} minutes of audio in {time.time() - t0:.0f} s, {len(text.split())} words. "
            f"Saved: {out}\nNow do what the user asked with it, and put any summary or notes they asked for IN "
            f"YOUR ANSWER (not only in files).\n\nTRANSCRIPT:\n{cut}"))


# ------------------------------------------------------------------ pages

_STYLE = """
:root{--bg:#05080d;--panel:#0b1220;--edge:#1d3a5c;--acc:#4cc3ff;--text:#e6f1ff;--muted:#8aa4c0;--ok:#3ddc97;--bad:#ff5c6c}
@media (prefers-color-scheme: light){:root{--bg:#f3f7fc;--panel:#ffffff;--edge:#c9daf0;--acc:#0a7fd1;--text:#0c1a2b;--muted:#51677f}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:16px/1.5 "Segoe UI",system-ui,sans-serif}
main{max-width:760px;margin:0 auto;padding:28px 16px 60px}h1{font-size:24px;margin:0 0 4px}.sub{color:var(--muted);margin:0 0 22px}
button{font:inherit;border:1px solid var(--edge);background:var(--panel);color:var(--text);border-radius:10px;padding:9px 16px;cursor:pointer}
button:hover{border-color:var(--acc)}button.main{background:var(--acc);color:#05080d;border-color:var(--acc);font-weight:600}
.row{display:flex;gap:10px;flex-wrap:wrap;align-items:center}.bar{height:6px;background:var(--edge);border-radius:4px;overflow:hidden;margin:14px 0}
.bar i{display:block;height:100%;background:var(--acc);width:0;transition:width .3s}
"""

_CARDS = """<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>__TITLE__ - flashcards</title><style>__STYLE__
.card{perspective:1200px;height:300px;margin:8px 0 18px;cursor:pointer}
.inner{position:relative;width:100%;height:100%;transition:transform .5s;transform-style:preserve-3d}
.card.flip .inner{transform:rotateY(180deg)}
.face{position:absolute;inset:0;backface-visibility:hidden;border:1px solid var(--edge);border-radius:16px;background:var(--panel);
display:flex;align-items:center;justify-content:center;text-align:center;padding:28px;font-size:21px;overflow:auto;white-space:pre-wrap}
.back{transform:rotateY(180deg);border-color:var(--acc)}.tag{position:absolute;top:12px;left:16px;font-size:12px;color:var(--muted);letter-spacing:.08em}
.done{text-align:center;padding:40px 0;font-size:20px}
</style></head><body><main><h1>__TITLE__</h1><p class="sub">__COUNT__ cards &middot; click the card or press Space to flip &middot; &larr; &rarr; to move</p>
<div class="bar"><i id="bar"></i></div><div id="area"></div>
<div class="row" id="ctl"><button onclick="go(-1)">&larr; Back</button><button onclick="flip()">Flip</button>
<button class="main" onclick="mark(true)">Got it</button><button onclick="mark(false)">Again</button>
<span style="flex:1"></span><button onclick="shuffle()">Shuffle</button><span class="sub" id="stat" style="margin:0"></span></div>
</main><script>
const ALL=__DATA__;let deck=ALL.map((c,i)=>i),pos=0,known=new Set();
// 2026-12-09: progress is remembered between visits; cards you knew go last, "Again" cards come back this round
const KEY='jarvis-fc:'+document.title+':'+ALL.length;try{JSON.parse(localStorage.getItem(KEY)||'[]').forEach(i=>{if(i<ALL.length)known.add(i)})}catch(e){}
function save(){try{localStorage.setItem(KEY,JSON.stringify([...known]))}catch(e){}}
deck.sort((a,b)=>known.has(a)-known.has(b));
const area=document.getElementById('area');
function esc(s){return String(s).replace(/[&<>]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;'}[c]))}
function draw(){if(pos>=deck.length){const left=ALL.length-known.size;area.innerHTML='<div class="done">'+(left?('Round done. '+known.size+' of '+ALL.length+' known. <br><br><button class="main" onclick="again()">Practise the '+left+' left</button>'):'All '+ALL.length+' cards known. Well done!<br><br><button class="main" onclick="restart()">Start over</button>')+'</div>';stat();return}
const c=ALL[deck[pos]];area.innerHTML='<div class="card" id="card" onclick="flip()"><div class="inner"><div class="face front"><span class="tag">QUESTION '+(pos+1)+' / '+deck.length+'</span>'+esc(c.front)+'</div><div class="face back"><span class="tag">ANSWER</span>'+esc(c.back)+'</div></div></div>';stat()}
function stat(){document.getElementById('stat').textContent=known.size+' / '+ALL.length+' known';document.getElementById('bar').style.width=(100*known.size/ALL.length)+'%'}
function flip(){const c=document.getElementById('card');if(c)c.classList.toggle('flip')}
function go(d){pos=Math.max(0,Math.min(deck.length,pos+d));draw()}
function mark(ok){if(pos>=deck.length)return;const i=deck[pos];if(ok)known.add(i);else{known.delete(i);if(deck.indexOf(i,pos+1)<0&&deck.length<ALL.length*3)deck.push(i)}pos++;save();draw()}
function shuffle(){for(let i=deck.length-1;i>0;i--){const j=Math.floor(Math.random()*(i+1));[deck[i],deck[j]]=[deck[j],deck[i]]}pos=0;draw()}
function again(){deck=ALL.map((c,i)=>i).filter(i=>!known.has(i));pos=0;draw()}
function restart(){known.clear();save();deck=ALL.map((c,i)=>i);pos=0;draw()}
document.addEventListener('keydown',e=>{if(e.key===' '){e.preventDefault();flip()}else if(e.key==='ArrowRight')go(1);else if(e.key==='ArrowLeft')go(-1)});
draw();</script></body></html>"""

_QUIZ = """<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>__TITLE__ - quiz</title><style>__STYLE__
.q{border:1px solid var(--edge);border-radius:16px;background:var(--panel);padding:22px;margin:8px 0 16px}
.q h2{font-size:19px;margin:0 0 16px;white-space:pre-wrap}.opt{display:block;width:100%;text-align:left;margin:8px 0;padding:12px 14px}
.opt.right{border-color:var(--ok);background:color-mix(in srgb,var(--ok) 16%,var(--panel))}
.opt.wrong{border-color:var(--bad);background:color-mix(in srgb,var(--bad) 16%,var(--panel))}
.why{margin-top:12px;color:var(--muted);white-space:pre-wrap}.big{font-size:42px;font-weight:700;color:var(--acc)}
.rev{border-top:1px solid var(--edge);padding:10px 0}.rev b{color:var(--bad)}
</style></head><body><main><h1>__TITLE__</h1><p class="sub">__COUNT__ questions &middot; pick an answer, or press 1-4</p>
<div class="bar"><i id="bar"></i></div><div id="area"></div></main><script>
const ALL=__DATA__;let order=ALL.map((q,i)=>i),pos=0,score=0,answered=false,missed=[];
const area=document.getElementById('area');
function esc(s){return String(s).replace(/[&<>]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;'}[c]))}
function draw(){document.getElementById('bar').style.width=(100*pos/order.length)+'%';
if(pos>=order.length){const pct=Math.round(100*score/order.length);let h='<div class="q" style="text-align:center"><div class="big">'+score+' / '+order.length+'</div><p>'+(pct>=80?'Excellent!':pct>=50?'Good - review the ones below.':'Keep going - review the ones below and try again.')+'</p>';
if(missed.length)h+='<div class="row" style="justify-content:center"><button class="main" onclick="retry()">Retry the '+missed.length+' I missed</button><button onclick="restart()">Start over</button></div></div>'+missed.map(i=>{const q=ALL[i];return '<div class="rev">'+esc(q.question)+'<br>Answer: <b style="color:var(--ok)">'+esc(q.options[q.answer])+'</b>'+(q.explanation?'<div class="why">'+esc(q.explanation)+'</div>':'')+'</div>'}).join('');
else h+='<button class="main" onclick="restart()">Start over</button></div>';area.innerHTML=h;return}
const q=ALL[order[pos]];answered=false;area.innerHTML='<div class="q"><div class="sub" style="margin:0 0 6px">Question '+(pos+1)+' of '+order.length+'</div><h2>'+esc(q.question)+'</h2>'+q.options.map((o,k)=>'<button class="opt" id="o'+k+'" onclick="pick('+k+')">'+(k+1)+'. '+esc(o)+'</button>').join('')+'<div id="why"></div></div>'}
function pick(k){if(answered)return;answered=true;const i=order[pos],q=ALL[i];document.getElementById('o'+q.answer).classList.add('right');
if(k===q.answer)score++;else{document.getElementById('o'+k).classList.add('wrong');missed.push(i)}
document.getElementById('why').innerHTML=(q.explanation?'<div class="why">'+esc(q.explanation)+'</div>':'')+'<div class="row" style="margin-top:14px"><button class="main" onclick="next()">'+(pos+1<order.length?'Next &rarr;':'See my score')+'</button></div>'}
function next(){pos++;draw()}
function retry(){order=missed.slice();missed=[];pos=0;score=0;draw()}
function restart(){order=ALL.map((q,i)=>i);missed=[];pos=0;score=0;draw()}
document.addEventListener('keydown',e=>{const n=parseInt(e.key);if(n>=1&&n<=9&&!answered&&pos<order.length){const q=ALL[order[pos]];if(n<=q.options.length)pick(n-1)}else if(e.key==='Enter'&&answered)next()});
draw();</script></body></html>"""


def _page(template: str, title: str, count: int, data: Any) -> str:
    js = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    return (template.replace("__STYLE__", _STYLE).replace("__TITLE__", html.escape(title))
            .replace("__COUNT__", str(count)).replace("__DATA__", js))


_DECK_DATA = re.compile(r"const ALL=(\[.*?\]);let deck=", re.S)


def flashcard_decks() -> list[dict]:
    """Every flip-card page in JARVIS\\Study (the phone app lists these; 2026-12-09)."""
    out = []
    for p in _study_dir().glob("* - flashcards.html"):
        try:
            m = _DECK_DATA.search(p.read_text(encoding="utf-8"))
            cards = json.loads(m.group(1).replace("<\\/", "</")) if m else []
        except (OSError, ValueError):
            continue
        if cards:
            out.append({"id": p.name[: -len(" - flashcards.html")], "title": p.name[: -len(" - flashcards.html")],
                        "count": len(cards), "made": int(p.stat().st_mtime * 1000), "cards": cards})
    return sorted(out, key=lambda d: -d["made"])


@ToolRegistry.register("make_flashcards")
class MakeFlashcardsTool(BaseTool):
    tool_id = "make_flashcards"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="make_flashcards",
            description=(
                "(If the user at the PC just asks for flash cards without giving material, use screen_flashcards: "
                "it reads their screen.) Make study flashcards from notes, a PDF/document (read it first with pdf_extract / "
                "read_document) or a lecture transcript: a flip-card page that opens in the browser (shuffle, "
                "'got it' / 'again'), plus a CSV for Anki, saved in JARVIS\\Study. Write clear, short cards "
                "that test one fact or idea each, drawn only from the material (usually 10-30). For a topic with "
                "no material, write correct cards from your own knowledge (search the web first if unsure). "
                "The cards also appear in the user's phone app (menu > Flash cards), which remembers progress "
                "and brings back the cards they got wrong. When the user is chatting from the phone, set "
                "open=false (nobody is at the PC)."),
            parameters={"type": "object", "properties": {
                "title": {"type": "string", "description": "e.g. 'Matrices - eigenvalues'"},
                "cards": {"type": "array", "items": {"type": "object", "properties": {
                    "front": {"type": "string"}, "back": {"type": "string"}}, "required": ["front", "back"]}},
                "open": {"type": "boolean", "description": "Open the page now (default true)."}},
                "required": ["title", "cards"]},
            category="study",
        )

    def execute(self, **params: Any) -> ToolResult:
        title = _safe(str(params.get("title") or ""), "Flashcards")
        cards = [{"front": str(c.get("front", "")).strip(), "back": str(c.get("back", "")).strip()}
                 for c in (params.get("cards") or []) if isinstance(c, dict)]
        cards = [c for c in cards if c["front"] and c["back"]][:300]
        if not cards:
            return ToolResult(tool_name="make_flashcards", success=False, content="No cards were given.")
        d = _study_dir()
        page = d / f"{title} - flashcards.html"
        page.write_text(_page(_CARDS, title, len(cards), cards), encoding="utf-8")
        with (d / f"{title} - flashcards (Anki).csv").open("w", newline="", encoding="utf-8-sig") as fh:
            w = csv.writer(fh)
            w.writerows([c["front"], c["back"]] for c in cards)
        if params.get("open", True) is not False:
            _open(page)
        return ToolResult(tool_name="make_flashcards", success=True, content=(
            f"{len(cards)} flashcards saved{' and opened' if params.get('open', True) is not False else ''}: {page} "
            "(also an Anki CSV next to it). Tell the user how to use it: click or Space to flip, 'Got it' / "
            "'Again' (missed cards come back), Shuffle; progress is remembered. They are also in the phone app "
            "under menu > Flash cards. Also include in your answer anything else they asked for."))


@ToolRegistry.register("make_quiz")
class MakeQuizTool(BaseTool):
    tool_id = "make_quiz"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="make_quiz",
            description=(
                "Make a multiple-choice practice quiz page from study material (read the PDF/document first, or "
                "transcribe a recording): opens in the browser with instant feedback, explanations, a score and "
                "'retry the ones I missed'; saved in JARVIS\\Study. Questions must come from the material, with "
                "4 options, one correct, and a one-line explanation. If the user would rather be quizzed IN THE "
                "CHAT or by voice, don't use this tool: ask one question at a time, wait for their answer, say if "
                "it's right with a short explanation, keep score, and give the score at the end."),
            parameters={"type": "object", "properties": {
                "title": {"type": "string"},
                "questions": {"type": "array", "items": {"type": "object", "properties": {
                    "question": {"type": "string"},
                    "options": {"type": "array", "items": {"type": "string"}},
                    "answer": {"type": "integer", "description": "0-based index of the correct option."},
                    "explanation": {"type": "string"}}, "required": ["question", "options", "answer"]}},
                "open": {"type": "boolean", "description": "Open the page now (default true)."}},
                "required": ["title", "questions"]},
            category="study",
        )

    def execute(self, **params: Any) -> ToolResult:
        title = _safe(str(params.get("title") or ""), "Quiz")
        qs: List[dict] = []
        for q in params.get("questions") or []:
            if not isinstance(q, dict):
                continue
            opts = [str(o).strip() for o in (q.get("options") or []) if str(o).strip()][:6]
            ans = q.get("answer")
            if isinstance(ans, str):                        # the answer given as text or a letter
                a = ans.strip()
                ans = (opts.index(a) if a in opts else
                       ("abcdef".index(a.lower()) if len(a) == 1 and a.lower() in "abcdef" else None))
            if not str(q.get("question", "")).strip() or len(opts) < 2 or not isinstance(ans, int) \
                    or not 0 <= ans < len(opts):
                continue
            qs.append({"question": str(q["question"]).strip(), "options": opts, "answer": ans,
                       "explanation": str(q.get("explanation") or "").strip()})
        if not qs:
            return ToolResult(tool_name="make_quiz", success=False,
                              content="No valid questions (each needs a question, 2+ options and the right answer).")
        page = _study_dir() / f"{title} - quiz.html"
        page.write_text(_page(_QUIZ, title, len(qs), qs[:200]), encoding="utf-8")
        if params.get("open", True) is not False:
            _open(page)
        return ToolResult(tool_name="make_quiz", success=True, content=(
            f"A {len(qs)}-question quiz is saved and opened: {page}. Tell the user: pick an answer (or press 1-4), "
            "see why, and retry the ones they missed at the end."))
