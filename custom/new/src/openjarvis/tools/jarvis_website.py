"""make_website (2026-12-30, "improve website creation"): real websites with their own pictures, checked before they are shown.

Before, a website came from make_app (one dark app page) or dev_project (code without a single picture). Now, in the background:
  1. brief     what it is for, colours, fonts, sections, pictures; facts the user did not give are never made up but marked [like this]
  2. pictures  painted at the same time by the picture studio (image-tools: paint)
  3. page      one index.html, written by the big model, a second one stands by
  4. check     opened in a hidden Edge at PC and phone width: errors, dead links, missing pictures, sideways scrolling; an AI looks at both
  5. repair    small exact replacements (or the whole page again), at most twice
Saved in Desktop\\Jarvis websites\\<name>; a change keeps the old version in the folder "earlier". Nothing is put on the internet.
The phone app builds with the same words (jarvis-lite/build.py reads BRIEF, BUILD and CHANGE from this file)."""

from __future__ import annotations

import base64
import functools
import html as _h
import http.server
import json
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult
from openjarvis.tools import jarvis_create as jc
from openjarvis.tools._stubs import BaseTool, ToolSpec
from openjarvis.tools.jarvis_dev import NO_WINDOW, ROOT, _env

SITES = "Jarvis websites"
# Compared on 2026-12-30 with the same brief: Qwen's page was the best (57 s), Ultra's nearly as good (28 s) but it made up prices, Super's hero broke.
SUPER, QWEN, LIGHT, ULTRA = "nvidia/nemotron-3.5-super-vl-120b-a12b", "qwen/qwen4-35b-a3b", "nvidia/nemotron-3.5-lightning-30b-a3b", "nvidia/nemotron-3-ultra-550b-a55b"

BRIEF = """You are the lead of a design studio that is known for websites with a character of their own. Plan a one-page website from the request. Reply with JSON only:
{"refuse": "", "name": "short name", "job": "the one thing a visitor should do or learn", "look": "2-3 sentences: the one memorable idea, the mood, how the page is laid out", "colours": {"background": "#", "surface": "#", "text": "#", "soft_text": "#", "accent": "#", "on_accent": "#"}, "fonts": {"headings": "", "text": ""}, "sections": [{"id": "menu", "heading": "...", "shows": "what stands there and in which form (list, table, split picture and text, timeline, big quote, form...)"}], "pictures": [{"file": "hero", "shape": "wide", "prompt": "...", "alt": "..."}], "missing": ["phone number"]}
- refuse: normally "". A short reason only when the site is to deceive or harm: a copy of a real company's or bank's site or login page, a fake shop, collecting passwords or card numbers, hate, sexual content.
- Take colours, fonts and layout from the subject itself: its materials, its place, its time of day. Not the usual cream page with a serif and terracotta, not black with one neon colour, not purple gradients, unless the subject asks for it. Text must be easy to read: at least 4.5 to 1 against what is behind it.
- fonts: two that suit the subject, by their exact Google Fonts names, such as Fraunces, Bricolage Grotesque, Space Grotesk, DM Serif Display, Archivo, Sora, Outfit, Manrope, Figtree, Karla, Work Sans, Lora, Newsreader, Playfair Display, Baloo 2, Poppins, Hind, Bebas Neue, Oswald, Zilla Slab, Libre Franklin.
- sections: 4 to 7, only what this visitor needs, each in a different form.
- pictures: 2 to 4. file: one lower-case word. shape: wide, square or tall. prompt: 40 to 80 English words, one clear subject, setting, light and colours that fit the palette, medium; the same style in all of them; no lettering in a picture; no recognisable real person. The first one is the hero.
- NEVER make up facts about a real business or person: no founding year, address, phone number, price, opening hours, names, reviews, awards or numbers the user did not give. List in "missing" what they still have to tell (at most 6)."""
BUILD = """You are a senior web designer who writes the code too. Write the complete one-page website from the brief. Reply with ONLY the HTML document, <!DOCTYPE html> to </html>, nothing around it.
Code: one file; all CSS in one <style>, JavaScript only where it does something; no libraries; the only thing from outside is one Google Fonts link with display=swap and fitting system fonts behind it. Pictures: <img> with the given src, alt, width and height, object-fit: cover, at most 600px high, loading="lazy" except the hero; use every given picture exactly once, and no other picture address: a list of items that have no picture of their own is set as text, never with the same picture again and again. Small icons as inline SVG, never emoji. lang, a title, a meta description, viewport, one h1, header/main/footer, visible keyboard focus, prefers-reduced-motion.
Design: follow the brief's look, colours (as CSS variables) and fonts. The hero shows at once what this is, with one clear button; its height at most min(88svh, 760px). A clear type scale with clamp(), line length under 70 characters, generous and even spacing, a different layout for every section, details that belong to this subject. Avoid what makes a page look machine-made: rows of identical rounded cards with a soft shadow, a small capital label above every heading, gradients as decoration, one coloured word in the headline, everything centred, sections that fade in on scrolling.
Text on a picture always has a dark or light layer behind it so that it is easy to read. A hero with the picture behind the words is built like this and not otherwise: the section is display: grid; position: relative; overflow: hidden with a min-height; the img is position: absolute; inset: 0; width: 100%; height: 100%; object-fit: cover; the layer is position: absolute; inset: 0; the words are position: relative; z-index: 2 with max-width and padding.
Phone: works from 340 px wide without sideways scrolling; tap targets of 44 px; the menu stays inside its bar: with more than three links it becomes a button that opens it; grids become one column; wide tables scroll inside their own box.
Words: short, specific, natural, in the language of the request. No lorem ipsum, no empty praise. Facts the user did not give are never made up: where one is needed write a short placeholder in square brackets, such as [phone number], as few as possible; never invent reviews, prices, people, years, numbers or promises (free entry, home delivery, open every day, honest guarantees). When a list needs items the user did not name (dishes, products, projects), write 3 to 6 plausible plain ones without prices and above them one small line: [examples, tell me your own].
Everything works: every menu link leads to a section that exists; buttons do what they say; a form checks its fields and then opens the visitor's mail or WhatsApp with the message filled in when an address or number is given, otherwise it says on the page that it is not connected yet. Keep it under 700 lines and finish the document."""
CHANGE = """You change an existing one-page website. Do exactly what is asked, keep everything else as it is, and keep it working on a phone. Reply with replacements only, each in this form, and nothing else:
<<<<
text exactly as it stands in the page now (whole lines, long enough to occur only once)
====
the new text
>>>>
Colours usually need only their CSS variable. To add something, replace a line with itself plus the new lines. For a new picture add a line of its own: PICTURE file | wide, square or tall | English prompt of 40 to 80 words without lettering or a real person, and use it as src="images/file.jpg". Facts nobody gave you stay placeholders in square brackets."""
LOOK = """These are screenshots of one website: the first at PC width, the second at phone width. Look at them like a strict art director before the client sees it. Reply with JSON only: {"faults": ["..."], "score": 0-10}
List only faults a visitor would really notice, at most 5, the worst first, each with the place and what to do: text that is hard to read or runs over a picture or another text, things cut off, overlapping or badly aligned, big empty holes, a missing or broken picture, a cramped or broken phone layout. No matters of taste. [] when it is good. Text in square brackets is a placeholder on purpose."""


def _tool_file():
    """The picture studio lives in the image-tools helper; it is loaded once from its file."""
    import importlib.util

    if "jarvis_image_tools" not in sys.modules:
        spec = importlib.util.spec_from_file_location("jarvis_image_tools", ROOT / "image-tools" / "image_tools_server.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        sys.modules["jarvis_image_tools"] = mod
    return sys.modules["jarvis_image_tools"]


# ---- the models: read as a stream, so a long page is never cut off by a silent line --------------------
def _write(system: str, user: Any, max_tokens: int, models: tuple = (SUPER, QWEN, LIGHT), first: float = 25, limit: float = 170,
           temperature: float = 0.6) -> str:
    key, last = _tool_file().api_key(), ""
    for model in models:
        body = {"model": model, "max_tokens": max_tokens, "temperature": temperature, "stream": True, "chat_template_kwargs": {"enable_thinking": False},
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
        req = urllib.request.Request("https://integrate.api.nvidia.com/v1/chat/completions", method="POST", data=json.dumps(body).encode("utf-8"),
                                     headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json", "Accept": "text/event-stream"})
        t, out, why = time.time(), [], ""
        try:
            with urllib.request.urlopen(req, timeout=first) as r:
                for line in r:
                    if time.time() - t > limit:
                        raise TimeoutError("too slow")
                    if line.startswith(b"data: {"):
                        ch = (json.loads(line[6:]).get("choices") or [{}])[0]
                        out.append((ch.get("delta") or {}).get("content") or "")
                        why = ch.get("finish_reason") or why
            text = re.sub(r"<think>.*?</think>", "", "".join(out), flags=re.S).strip()
            if text and why != "length":
                return text
            last = f"{model.split('/')[-1]}: " + ("cut off" if text else "empty")
        except Exception as exc:  # noqa: BLE001 - busy or slow: the next one
            last = f"{model.split('/')[-1]}: {exc.__class__.__name__}"
    raise RuntimeError(f"no AI model finished it ({last})")


def _json(text: str) -> dict:
    d = json.loads(text[text.index("{"):text.rindex("}") + 1])
    if not isinstance(d, dict):
        raise ValueError("no object")
    return d


def plan(request: str) -> dict:
    for go in range(2):
        try:
            d = _json(_write(BRIEF, f"The request: {request}", 3000, (SUPER, QWEN) if go == 0 else (QWEN, LIGHT), limit=70))
            break
        except ValueError:
            if go:
                raise RuntimeError("the plan came out garbled") from None
    pics, seen = [], set()
    for p in d.get("pictures") or []:
        f = re.sub(r"[^a-z0-9]+", "-", str(p.get("file") or "").lower()).strip("-")[:24]
        if f and f not in seen and p.get("prompt") and len(pics) < 4:
            seen.add(f)
            pics.append({"file": f, "shape": p.get("shape") if p.get("shape") in ("wide", "square", "tall") else "wide", "prompt": str(p["prompt"])[:1200],
                         "alt": str(p.get("alt") or "")[:160]})
    d["pictures"] = pics
    return d


def paint_all(pics: list[dict], folder: Path) -> list[dict]:
    """Paints them side by side; -> those that worked."""
    it = _tool_file()
    (folder / "images").mkdir(parents=True, exist_ok=True)

    def one(p: dict) -> dict | None:
        for _ in range(2):
            try:
                img = it.paint(p["prompt"] + " No text or letters.", p["shape"])
                (folder / "images" / f"{p['file']}.jpg").write_bytes(img)
                return p
            except Exception as exc:  # noqa: BLE001 - a page without this picture is better than no page
                if "used up" in str(exc):
                    break
        return None

    with ThreadPoolExecutor(4) as ex:
        return [p for p in ex.map(one, pics) if p]


SIZE = {"wide": (1360, 768), "square": (1024, 1024), "tall": (768, 1360)}


def tidy(page: str) -> str:
    """One whole document; heights that fill any screen get an end (a tall window would show nothing but the hero)."""
    m = re.search(r"<!DOCTYPE html.*</html>", page, re.S | re.I)
    if not m:
        raise RuntimeError("the page came out incomplete")
    page = m.group(0)
    if "<!--base-->" not in page:                               # a picture keeps its shape when the page's own CSS forgets to say so
        page = re.sub(r"</title>", "</title>\n<!--base--><style>:where(img,video,svg){max-width:100%}:where(img){height:auto}</style>", page, count=1, flags=re.I)
    page = re.sub(r"(©|&copy;)(\s*)20\d\d(?!\s*[-–\d])", lambda y: f"{y[1]}{y[2]}{time.strftime('%Y')}", page)            # models write the year they learned
    return re.sub(r"((?:min-)?height:\s*)(?:9\d|100)[sdl]?vh", r"\1min(88svh, 760px)", page)


def build(brief: dict, request: str, pics: list[dict]) -> str:
    have = "\n".join(f'- src="images/{p["file"]}.jpg" width="{SIZE[p["shape"]][0]}" height="{SIZE[p["shape"]][1]}": {p["alt"] or p["prompt"][:120]}' for p in pics)
    user = f"THE REQUEST: {request}\n\nTHE BRIEF: {json.dumps({k: v for k, v in brief.items() if k not in ('refuse', 'pictures')}, ensure_ascii=False)}\n\nTHE PICTURES:\n{have or 'none: design with type, colour and inline SVG'}"
    return tidy(_write(BUILD, user, 16000, (QWEN, ULTRA, SUPER), temperature=0.7))


def patch(page: str, answer: str) -> tuple[str, int, int]:
    """Puts the replacements in; -> (page, done, not found)."""
    done = bad = 0
    for old, new in re.findall(r"<{4,}[^\n]*\n(.*?)\n={4,}[^\n]*\n(.*?)\n?>{4,}", answer, re.S):
        if page.count(old) != 1:                               # the same lines with other spaces in front
            rx = r"\n".join(r"[ \t]*" + re.escape(ln.strip()) + r"[ \t]*" for ln in old.strip().splitlines())
            hits = list(re.finditer(rx, page)) if old.strip() else []
            if len(hits) != 1:
                bad += 1
                continue
            page = page[:hits[0].start()] + new + page[hits[0].end():]
        else:
            page = page.replace(old, new)
        done += 1
    return page, done, bad


def change(page: str, wish: str, folder: Path) -> str:
    """The page with *wish* done; new pictures are painted into *folder*."""
    answer = _write(CHANGE, f"THE CHANGE: {wish}\n\nTHE PAGE NOW:\n{page}", 9000, (SUPER, QWEN), temperature=0.2)
    new, done, bad = patch(page, answer)
    pics = [{"file": f, "shape": s, "prompt": p, "alt": ""} for f, s, p in re.findall(r"^PICTURE\s+([a-z0-9-]{1,24})(?:\.jpg)?\s*\|\s*(wide|square|tall)\s*\|\s*(.{20,1200})$", answer, re.M)][:3]
    if not done or bad > done:
        new = _write("You change an existing one-page website. Do exactly what is asked, keep everything else as it is. Reply with ONLY the whole new HTML document.",
                     f"THE CHANGE: {wish}\n\nTHE PAGE NOW:\n{page}", 16000, (SUPER, QWEN), temperature=0.2)
    if pics:
        paint_all(pics, folder)
    return tidy(new)


# ---- the check -------------------------------------------------------------------------------------------
FRAME = """<!DOCTYPE html><meta charset=utf-8><style>*{margin:0}body{display:flex;gap:10px;align-items:flex-start;background:#888}iframe{border:0;flex:none;height:%(h)dpx}</style>
<iframe id=a style="width:1280px" src="/index.html"></iframe><iframe id=b style="width:390px" src="/index.html"></iframe><script>
const look=(f,w)=>{const d=f.contentDocument,e=d.documentElement,o={high:e.scrollHeight,wide:e.scrollWidth,out:[],gone:[],dead:[],bent:[],pale:[],over:[],cut:[],tall:[]};
if(e.scrollWidth>w+2)for(const x of d.body.querySelectorAll('*')){const b=x.getBoundingClientRect();if(b.width&&b.right>w+2&&o.out.length<4&&![...x.children].some(c=>c.getBoundingClientRect().right>w+2))o.out.push(x.tagName.toLowerCase()+(typeof x.className==='string'&&x.className.trim()?'.'+x.className.trim().split(/\\s+/).join('.'):''))}
for(const i of d.images){const b=i.getBoundingClientRect(),z=f.contentWindow.getComputedStyle(i);if(!i.naturalWidth)o.gone.push(i.getAttribute('src'));else if(b.width>40&&z.objectFit==='fill'&&Math.abs(Math.log(b.width/b.height*i.naturalHeight/i.naturalWidth))>.2)o.bent.push(i.getAttribute('src'));if(b.height>(w>600?860:700)&&!['absolute','fixed'].includes(z.position))o.tall.push(i.getAttribute('src'))}
const rgb=c=>{const m=c.match(/[\\d.]+/g)||[0,0,0,0];return m.length<4?[...m.map(Number),1]:m.map(Number)},lum=c=>{const v=c.slice(0,3).map(x=>(x/=255)<=.03928?x/12.92:((x+.055)/1.055)**2.4);return .2126*v[0]+.7152*v[1]+.0722*v[2]},texts=[];
for(const x of d.body.querySelectorAll('*')){const t=[...x.childNodes].filter(n=>n.nodeType===3).map(n=>n.data.trim()).join(' ').trim();if(t.length<2||['SCRIPT','STYLE','OPTION','NOSCRIPT'].includes(x.tagName)||x.closest('svg'))continue;
const b=x.getBoundingClientRect(),z=f.contentWindow.getComputedStyle(x);if(b.width<4||b.height<4||z.visibility!=='visible'||b.right<0||b.bottom<0||!x.checkVisibility({opacityProperty:true,visibilityProperty:true}))continue;
let back=null;for(let y=x;y;y=y.parentElement){const q=f.contentWindow.getComputedStyle(y),c=rgb(q.backgroundColor);if(q.backgroundImage!=='none'||(y!==x&&['absolute','fixed'].includes(q.position)&&c[3]<.9)){back='?';break}if(c[3]>.9){back=c;break}}
if(!back)back=[255,255,255];if([...d.images].some(i=>{const a=i.getBoundingClientRect();return a.left<b.right&&a.right>b.left&&a.top<b.bottom&&a.bottom>b.top}))back='?';
if(back!=='?'&&rgb(z.color)[3]>.5){const l=lum(rgb(z.color)),m=lum(back),k=(Math.max(l,m)+.05)/(Math.min(l,m)+.05);if(k<2.6)o.pale.push([k,'"'+t.slice(0,40)+'" ('+k.toFixed(1)+' to 1)'])}
if((b.top<-3||b.right>w+4&&b.left<w)&&x.closest('header,nav')&&b.top<200)o.menu=1;else if(z.position!=='fixed'&&b.left<w&&b.right>w+4&&o.cut.length<3&&!o.out.length&&!x.closest('table,pre'))o.cut.push('"'+t.slice(0,40)+'"');
if(b.top<-3&&!x.closest('header,nav')&&o.cut.length<3)o.cut.push('"'+t.slice(0,40)+'" (at the top)');
if(!['fixed','sticky'].includes(z.position)&&!x.closest('header,nav')&&z.display!=='inline')texts.push([b,t,x])}
for(let i=0;i<texts.length&&o.over.length<3;i++)for(let j=i+1;j<Math.min(texts.length,i+14);j++){const[a,s,x]=texts[i],[b,t,y]=texts[j];if(x.contains(y)||y.contains(x))continue;const w2=Math.min(a.right,b.right)-Math.max(a.left,b.left),h2=Math.min(a.bottom,b.bottom)-Math.max(a.top,b.top);if(w2>12&&h2>10){o.over.push('"'+s.slice(0,30)+'" and "'+t.slice(0,30)+'"');break}}
for(const a of d.querySelectorAll('a[href^="#"]')){const h=a.getAttribute('href').slice(1);if(h&&h!=='top'&&!d.getElementById(decodeURIComponent(h))&&!o.dead.includes('#'+h))o.dead.push('#'+h)}
o.pale=o.pale.sort((a,b)=>a[0]-b[0]).slice(0,5).map(a=>a[1]);return o};
addEventListener('load',()=>{const A=document.getElementById('a'),B=document.getElementById('b');for(const f of [A,B])for(const i of f.contentDocument.images)i.loading='eager';
setTimeout(()=>fetch('/__told',{method:'POST',body:JSON.stringify([look(A,1280),look(B,390)])}),2500)})</script>"""


class _Site(http.server.SimpleHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802
        m = re.match(r"/__look\?h=(\d+)", self.path)
        if not m:
            return super().do_GET()
        body = (FRAME % {"h": int(m[1])}).encode("utf-8")
        self.send_response(200)
        self.send_header("content-type", "text/html; charset=utf-8")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self) -> None:  # noqa: N802
        self.server.told = json.loads(self.rfile.read(int(self.headers.get("content-length") or 0)))        # type: ignore[attr-defined]
        self.send_response(204)
        self.end_headers()

    def log_message(self, *a: Any) -> None:
        pass


def _edge(done: Callable[[], bool], *args: str) -> str:
    """One run of a hidden Edge, closed as soon as *done* (Edge itself often stays open after its work: 30-12). -> what its console said"""
    edge = next((e for e in (r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe", r"C:\Program Files\Microsoft\Edge\Application\msedge.exe") if Path(e).exists()), "")
    if not edge:
        return ""
    tmp = Path(tempfile.mkdtemp(prefix="jarvis-look-"))
    try:
        with (tmp / "said.txt").open("wb") as log:
            p = subprocess.Popen([edge, "--headless=new", "--disable-gpu", "--no-first-run", "--disable-extensions", "--hide-scrollbars", "--enable-logging=stderr",
                                  f"--user-data-dir={tmp / 'edge'}", *args], stdout=subprocess.DEVNULL, stderr=log, env=_env(), creationflags=NO_WINDOW)
            end = time.monotonic() + 40
            while time.monotonic() < end and not done() and p.poll() is None:
                time.sleep(0.25)
            while time.monotonic() < end and not done() and p.poll() == 0:                   # it handed the work to a child of its own
                time.sleep(0.25)
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], capture_output=True, creationflags=NO_WINDOW)
        return (tmp / "said.txt").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _whole(png: Path) -> bool:
    try:
        return png.read_bytes()[-8:-4] == b"IEND"
    except OSError:
        return False


def invented(page: str, said: str) -> list[str]:
    """Prices, phone numbers, addresses of a mailbox and founding years that nobody gave him."""
    text = " ".join(_h.unescape(re.sub(r"<(script|style)\b.*?</\1>|<[^>]+>", " ", page, flags=re.S | re.I)).split())
    known, out = re.sub(r"[\s,.-]", "", said.lower()), []
    for what, rx in (("price", r"(?:₹|\$|€|£|\bRs\.?|\bINR)\s?\d[\d,]*(?:\.\d+)?"), ("phone number", r"(?<![\d₹])\+?\d[\d -]{8,13}\d(?!\d)"), ("e-mail address", r"[\w.+-]+@[\w-]+\.[\w.]+"),
                     ("year", r"\b(?:since|est\.?|established|founded(?: in)?)\s+(?:19|20)\d\d\b")):
        made_up = [x for x in dict.fromkeys(re.findall(rx, text, re.I)) if re.sub(r"\D", "", x) not in known or (what == "e-mail address" and re.sub(r"[\s,.-]", "", x.lower()) not in known)]
        if made_up:
            out.append(f"made up, nobody said so: the {what} {', '.join(made_up[:12])}. Write [{what}] there instead, everywhere it stands")
    return out


def repeats(page: str) -> list[str]:
    """One picture shown again and again (the same cake for six kinds of cake)."""
    seen = re.findall(r"<img\b[^>]*?\bsrc\s*=\s*[\"']images/([a-z0-9-]+)\.jpg", page, re.I)
    return [f"the picture images/{x}.jpg is shown {seen.count(x)} times: show it once, large, on one side, and beside it all the items as one text list with a short line each, no grid of cards" for x in dict.fromkeys(seen) if seen.count(x) > 2]


def inspect(folder: Path, shots: Path | None = None) -> tuple[list[str], list[Path]]:
    """Opens the page like a visitor, at PC and phone width at once. -> (faults that can be measured, screenshots: PC, phone)"""
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(_Site, directory=str(folder)))
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    at, pictures = f"http://127.0.0.1:{srv.server_address[1]}", []
    faults = ["the text 'lorem ipsum' is still in the page"] if "lorem ipsum" in (folder / "index.html").read_text(encoding="utf-8").lower() else []
    try:
        srv.told = None                                         # type: ignore[attr-defined]
        for _ in range(2):
            said = _edge(lambda: srv.told is not None, "--remote-debugging-port=0", "--window-size=1690,800", f"{at}/__look?h=800")        # type: ignore[attr-defined]
            if srv.told:                                        # type: ignore[attr-defined]
                break
        pc, phone = srv.told or ({}, {})                        # type: ignore[attr-defined]
        if shots and pc:
            high = max(800, min(max(int(pc["high"]), int(phone["high"])), 7000))
            _edge(lambda: _whole(shots / "both.png"), f"--window-size=1690,{high}", "--virtual-time-budget=6000", f"--screenshot={shots / 'both.png'}", f"{at}/__look?h={high}")
            try:
                from PIL import Image

                both = Image.open(shots / "both.png").convert("RGB")
                for name, x, w, d in (("pc", 0, 1280, pc), ("phone", 1290, 390, phone)):
                    both.crop((x, 0, x + w, min(int(d["high"]), high))).save(shots / f"{name}.png")
                    pictures.append(shots / f"{name}.png")
            except (ImportError, OSError):
                pictures = []
    finally:
        srv.shutdown()
        srv.server_close()
    for d, name, w in ((pc, "PC", 1280), (phone, "phone", 390)):
        if d.get("wide", 0) > w + 2:
            faults.append(f"at {name} width ({w} px) the page scrolls sideways ({d['wide']} px wide)" + (f"; these stick out: {', '.join(d['out'])}" if d["out"] else ""))
        faults += [f"at {name} width this text can hardly be read against its background: {x}" for x in d.get("pale", []) if name == "PC" or x not in pc.get("pale", [])]
        if d.get("menu"):
            faults.append(f"at {name} width the menu does not fit into its bar: under 720 px hide the links and show a button (three lines, aria-expanded) that opens them in a column under the bar, each 44 px high; a tap on a link closes it again")
        faults += [f"at {name} width this text runs out of the page or its bar: {x}" for x in d.get("cut", [])]
        faults += [f"at {name} width these texts lie on top of each other: {x}" for x in d.get("over", [])]
    faults += [f"the picture {x} is stretched out of shape (give it object-fit: cover, or height: auto)" for x in dict.fromkeys(pc.get("bent", []) + phone.get("bent", []))][:3]
    faults += [f"the picture {x} is so tall that it leaves a big empty hole beside or under it: give it max-height: 560px with object-fit: cover, and let its section be only as high as what is in it" for x in dict.fromkeys(pc.get("tall", []) + phone.get("tall", []))][:3]
    faults += [f"the link {x} leads nowhere" for x in pc.get("dead", [])[:4]] + [f"the picture {x} does not load" for x in dict.fromkeys(pc.get("gone", []) + phone.get("gone", []))][:4]
    errors = re.findall(r"CONSOLE[:(]\d+\)?\]\s*\"(.*?)\", source: (\S*) \((\d+)\)", said, re.S)
    faults += list(dict.fromkeys(f"the browser reports: {t[:250]} (line {ln})" for t, src, ln in errors if "index.html" in src and re.search(r"error|failed|not defined|cannot", t, re.I) and "404" not in t))[:4]
    return faults, pictures


def judge(shots: list[Path]) -> tuple[list[str], int]:
    """An AI looks at the screenshots; ([], 0) when there are none or nobody can look just now."""
    if len(shots) < 2:
        return [], 0
    import io

    from PIL import Image

    parts: list[dict] = [{"type": "text", "text": "PC width first, then phone width."}]
    for p, box in zip(shots, ((900, 3600), (390, 3600))):
        im = Image.open(p).convert("RGB")
        im.thumbnail(box)
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=80)
        parts.append({"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()}})
    try:                                                        # only NVIDIA's big eyes: the small spare ones saw faults that were not there (30-12)
        d = _json(_write(LOOK, parts, 900, (SUPER,), first=15, limit=40, temperature=0))
    except Exception:  # noqa: BLE001
        return [], 0
    faults = [": ".join(str(v) for v in x.values()) if isinstance(x, dict) else str(x) for x in d.get("faults") or []]
    return [x[:300] for x in faults][:5], int(float(d.get("score") or 0))


def finish(folder: Path, said: str, wish: str = "") -> list[str]:
    """Checks the page and repairs it, at most twice. -> what is still wrong"""
    index = folder / "index.html"
    with tempfile.TemporaryDirectory(prefix="jarvis-site-") as tmp:
        hard, shots = inspect(folder, Path(tmp))
        page = index.read_text(encoding="utf-8")
        hard += invented(page, said) + repeats(page)
        soft, score = judge(shots)
    for _ in range(2):
        if not (hard or (soft and score < 8)):
            break
        before = index.read_text(encoding="utf-8")
        try:
            after = change(before, "Repair these faults and nothing else" + (f" (the user had just asked: {wish})" if wish else "") + ":\n- " + "\n- ".join(hard + soft), folder)
        except RuntimeError:
            break
        index.write_text(after, encoding="utf-8")
        again = inspect(folder)[0] + invented(after, said) + repeats(after)
        if len(again) > len(hard):                              # worse than before: put it back
            index.write_text(before, encoding="utf-8")
            break
        hard, soft = again, []
    return hard


# ---- the tool ----------------------------------------------------------------------------------------------
def _home() -> Path:
    d = jc._desktop() / SITES
    d.mkdir(parents=True, exist_ok=True)
    return d


def _sites() -> list[Path]:
    return sorted((p.parent for p in _home().glob("*/index.html")), key=lambda p: (p / "index.html").stat().st_mtime, reverse=True)


def _find(name: str) -> Path | None:
    sites = _sites()
    words = [w for w in re.findall(r"[^\W_]+", name.lower()) if w not in ("website", "site", "web", "page", "the", "my")]
    if not words:
        return sites[0] if sites else None
    best = max(sites, key=lambda p: sum(w in p.name.lower() for w in words), default=None)
    return best if best and any(w in best.name.lower() for w in words) else None


def _open(folder: Path) -> None:
    if not jc.QUIET.exists():
        import os

        os.startfile(str(folder / "index.html"))  # noqa: S606


def _placeholders(page: str) -> list[str]:
    text = re.sub(r"<(script|style).*?</\1>|<[^>]+>", " ", page, flags=re.S)
    found = (x.strip() for x in re.findall(r"\[([^\[\]\n]{3,50})\]", text))
    return list(dict.fromkeys(x for x in found if not re.match(r"examples?\b|e\.g\.", x, re.I)))[:8]       # his own note "[examples, tell me your own]" is not a question


def make(request: str, name: str = "") -> Path:
    brief = plan(request)
    if len(str(brief.get("refuse") or "")) > 3:
        raise RuntimeError(f"I can't make that one. {brief['refuse']}")
    title = jc._slug(name or str(brief.get("name") or request), 40)
    folder = _home() / title
    if folder.exists():
        folder = _home() / f"{title} {time.strftime('%d %b %H%M')}"
    folder.mkdir(parents=True)
    try:
        pics = paint_all(brief["pictures"], folder)
        (folder / "index.html").write_text(build(brief, request, pics), encoding="utf-8")
    except Exception:
        shutil.rmtree(folder, ignore_errors=True)               # nothing in it but what was made a moment ago
        raise
    (folder / "earlier").mkdir(exist_ok=True)
    (folder / "earlier" / "what you asked for.txt").write_text(request + "\n", encoding="utf-8")          # so that he knows later which facts are yours
    left = finish(folder, request)
    need = _placeholders((folder / "index.html").read_text(encoding="utf-8"))
    jc._job("make_website", request, "done", str(folder) + (f" | still wrong: {'; '.join(left)}" if left else "") + (f" | needs: {', '.join(need)}" if need else ""))
    _open(folder)
    jc._say(f"Your {title} website is ready and open. It's in the Jarvis websites folder on your Desktop."
            + (f" Please tell me these so I can fill them in: {', '.join(need[:5])}." if need else "")
            + (f" One thing I couldn't get right: {left[0]}." if left else ""))
    return folder


def alter(folder: Path, wish: str) -> None:
    index, old = folder / "index.html", folder / "earlier"
    page = index.read_text(encoding="utf-8")
    new = change(page, wish, folder)
    old.mkdir(exist_ok=True)
    (old / f"index {time.strftime('%Y-%m-%d %H%M%S')}.html").write_text(page, encoding="utf-8")
    index.write_text(new, encoding="utf-8")
    told = old / "what you asked for.txt"
    said = (told.read_text(encoding="utf-8") if told.exists() else page) + wish + "\n"
    if told.exists():
        told.write_text(said, encoding="utf-8")
    left = finish(folder, said, wish)
    jc._job("make_website", wish, "changed", str(folder) + (f" | still wrong: {'; '.join(left)}" if left else ""))
    _open(folder)
    jc._say(f"Done, I've changed your {folder.name} website and opened it again." + (f" One thing isn't right yet: {left[0]}." if left else ""))


@ToolRegistry.register("make_website")
class MakeWebsiteTool(BaseTool):
    tool_id = "make_website"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="make_website",
            description=(
                "MAKE A WEBSITE: a complete, good-looking one-page website (shop, restaurant, portfolio, school, event, club, product, "
                "landing page, invitation...) with its own painted pictures, checked at PC and phone size and then opened. Also changes a "
                "website it made ('make the header blue', 'add my phone number', 'put in a gallery') or lists them. Takes about 2-4 minutes "
                "in the background; Jarvis says when it is ready. Use it for every 'make/build/design a website, web page or landing page'. "
                "Not for a tracker, game or calculator (make_app), nor for a program or a site with a server or database (dev_project). Pass on "
                "every fact the user gave; never add facts of your own. Do not ask for more first: what is missing gets a marked placeholder. "
                "Nothing is put on the internet. After it returns, say in one short sentence that you are building it."),
            parameters={"type": "object", "properties": {
                "action": {"type": "string", "enum": ["create", "change", "list"], "description": "create (default), change an existing website, or list them"},
                "request": {"type": "string", "description": "What the website is for, with every detail and wish of the user in their meaning, or the change to make"},
                "name": {"type": "string", "description": "Short name (create), or which website to change; leave out for the latest one"}}, "required": []},
            category="system",
        )

    def execute(self, **params: Any) -> ToolResult:
        def ok(text: str, good: bool = True) -> ToolResult:
            return ToolResult(tool_name="make_website", content=text, success=good)

        action, what, name = (str(params.get(k) or "").strip() for k in ("action", "request", "name"))
        if action == "list":
            return ok("Websites Jarvis made (newest first): " + (", ".join(p.name for p in _sites()[:20]) or "none yet") + ".")
        if not what:
            return ok("Tell me what the website is for.", False)
        if action == "change":
            folder = _find(name)
            if not folder:
                return ok("I couldn't find that website in the Jarvis websites folder. Say its name, or ask me to list them.", False)
            busy = jc._background("make_website", what, alter, folder, what[:3000])
        else:
            busy = jc._background("make_website", what, make, what[:4000], name)
        if busy:
            return ok(f"I'm still working on '{busy[:80]}'. Ask again in a few minutes.", False)
        jc._job("make_website", what, "started")
        return ok((f"Changing the website {folder.name}" if action == "change" else "Building the website") + " in the background (about 2-4 minutes); it opens "
                  "by itself and I say when it is ready. Tell the user that in one short sentence.")


