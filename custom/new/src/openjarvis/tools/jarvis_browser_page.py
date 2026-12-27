"""Jarvis's own web browser: his eyes and hands (2026-12-25, the user: "i want jarvis to do a work by himself like going
into a browser and completing a task"). What to do on a page is decided in jarvis_browser.py.

A Microsoft Edge window with a profile of its own (data/browser-profile), driven through Edge's DevTools connection on
this PC. The user's own browser, tabs and saved passwords are never touched, and their mouse and keyboard stay free.
Pages are read as text with numbers on everything that can be clicked or filled in.
"""

from __future__ import annotations

import ipaddress
import json
import os
import re
import socket
import subprocess
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus, urlsplit

ROOT = Path(__file__).resolve().parents[4]
PROFILE = ROOT / "data" / "browser-profile"
DOWNLOADS = Path.home() / "Downloads" / "Jarvis"
HEADLESS = False                 # tests: no window
ALLOW_LOCAL = False              # tests only: pages served from this PC

SEARCH = "https://duckduckgo.com/?q="
# Money sites are for the user only: he never opens them.
MONEY = re.compile(r"(^|[.-])(onlinesbi|sbi|hdfcbank|icicibank|axisbank|kotak|canarabank|pnbindia|unionbankofindia|"
                   r"indianbank|iob|bankofbaroda|idfcfirstbank|yesbank|[a-z]*netbanking|paytm|phonepe|paypal|razorpay|"
                   r"payu|billdesk|ccavenue|juspay|stripe|zerodha|groww|upstox|binance|coinbase|wazirx|coindcx|"
                   r"[a-z]*bank)\.", re.I)
SAFE_FILES = re.compile(r"\.(pdf|docx?|xlsx?|pptx?|csv|txt|rtf|odt|epub|jpe?g|png|webp|gif|mp3|mp4|ics)$", re.I)


class BrowserError(RuntimeError):
    """Something in the browser didn't work; the text says what, in plain words."""


class BrowserClosed(BrowserError):
    """The window was closed (that is how the user can always stop him)."""


# ------------------------------------------------------------------------------------------------ web addresses
def safe_url(url: str) -> tuple[str, str]:
    """(address, "") when Jarvis may open it, else ("", the reason). Words that aren't an address become a web search."""
    u = " ".join(str(url or "").split())
    if not u:
        return "", "no address was given"
    if not re.match(r"^[a-z][a-z0-9+.-]*:", u, re.I) or re.match(r"^[\w.-]+:\d+(/|$)", u):
        if re.match(r"^(localhost|[\w-]+(\.[\w-]+)+)(:\d+)?([/?#]\S*)?$", u):
            u = "https://" + u
        else:
            return SEARCH + quote_plus(u), ""
    parts = urlsplit(u)
    if parts.scheme.lower() not in ("http", "https"):
        return "", f"'{parts.scheme}:' addresses are off limits"
    host = (parts.hostname or "").lower().rstrip(".")
    if not host or parts.username or parts.password:
        return "", "that isn't a normal web address"
    if MONEY.search(host + "."):
        return "", "bank, payment and trading sites are only for the user"
    if ALLOW_LOCAL:
        return u, ""
    if "." not in host or host.endswith((".local", ".lan", ".internal", ".localhost", ".home", ".arpa")):
        return "", "that address is inside this PC or the home network"
    try:
        found = {a[4][0] for a in socket.getaddrinfo(host, None)}
    except OSError:
        return "", f"the website {host} doesn't exist or isn't reachable"
    if any(not ipaddress.ip_address(a.split("%")[0]).is_global for a in found):
        return "", "that address is inside this PC or the home network"
    return u, ""


# ------------------------------------------------------------------------------------------------ the connection
class Cdp:
    """One DevTools connection. Events go to *on_event* (on the reader thread: it must not wait for answers)."""

    def __init__(self, url: str, on_event) -> None:
        from websockets.sync.client import connect

        self.ws = connect(url, max_size=None, open_timeout=10, ping_interval=None, compression=None, proxy=None)
        self.gone = threading.Event()
        self._n, self._lock, self._waits, self._on_event = 0, threading.Lock(), {}, on_event
        threading.Thread(target=self._read, daemon=True, name="jarvis-browser").start()

    def _read(self) -> None:
        try:
            for raw in self.ws:
                m = json.loads(raw)
                if "id" in m:
                    w = self._waits.pop(m["id"], None)
                    if w:
                        w[1].update(m)
                        w[0].set()
                else:
                    try:
                        self._on_event(m.get("method", ""), m.get("params") or {}, m.get("sessionId") or "")
                    except Exception:  # noqa: BLE001 - one odd event must not end the connection
                        pass
        except Exception:  # noqa: BLE001 - closed
            pass
        self.gone.set()
        for w in list(self._waits.values()):
            w[0].set()

    def post(self, method: str, params: dict | None = None, session: str = "") -> tuple:
        """Send without waiting."""
        with self._lock:
            self._n += 1
            n, w = self._n, (threading.Event(), {})
            self._waits[n] = w
            if self.gone.is_set():
                raise BrowserClosed("the browser window was closed")
            try:
                self.ws.send(json.dumps({"id": n, "method": method, "params": params or {},
                                         **({"sessionId": session} if session else {})}))
            except Exception as exc:  # noqa: BLE001
                raise BrowserClosed("the browser window was closed") from exc
        return n, w

    def call(self, method: str, params: dict | None = None, session: str = "", timeout: float = 20) -> dict:
        n, (done, box) = self.post(method, params, session)
        if not done.wait(timeout):
            self._waits.pop(n, None)
            raise BrowserError(f"the page didn't respond ({method})")
        if not box:
            raise BrowserClosed("the browser window was closed")
        if "error" in box:
            raise BrowserError(str(box["error"].get("message") or box["error"])[:200])
        return box.get("result") or {}

    def close(self) -> None:
        try:
            self.ws.close()
        except Exception:  # noqa: BLE001
            pass


# ------------------------------------------------------------------------------------------------ what runs in the page
# Runs in a world of its own inside the page: the website can't see or change it. READ gives the page as lines of text;
# everything usable gets a number, kept in __jv.els until the next look. "items" is the list of these (number, kind, name):
# never look for them in the text, because a website can write [1] button "Show more" there itself.
READ = r"""
((pages, limit) => {
  const J = globalThis.__jv = globalThis.__jv || {}; J.els = []; J.items = [];
  const vw = innerWidth, vh = innerHeight, lo = -0.3 * vh, hi = pages * vh;
  const SKIP = new Set(['SCRIPT','STYLE','NOSCRIPT','TEMPLATE','HEAD','META','LINK','SVG','svg','PATH','CANVAS','OBJECT','EMBED','AUDIO']);
  const ROLES = new Set(['button','link','checkbox','radio','tab','menuitem','menuitemcheckbox','menuitemradio','option','combobox','switch','textbox','searchbox','slider','spinbutton','treeitem','gridcell']);
  const one = t => (t || '').replace(/\s+/g, ' ').trim();
  const cut = (t, n) => t.length > n ? t.slice(0, n - 1) + '…' : t;
  let lines = [], cur = '', above = 0, below = 0, size = 0;
  const flags = {captcha: false, password: false, frames: []};
  const nl = () => { const t = one(cur); cur = ''; if (t && t !== lines[lines.length - 1]) { size += t.length + 1; lines.push(t); } };
  const words = e => one(e.innerText !== undefined ? e.innerText : e.textContent);
  function byIds(e, attr) { const r = e.getRootNode(); return one((e.getAttribute(attr) || '').split(/\s+/).map(i => i && r.getElementById ? words(r.getElementById(i) || {}) : '').join(' ')); }
  function name(e) {
    const tag = e.tagName, field = tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || e.isContentEditable;
    const aria = one(e.getAttribute('aria-label')) || byIds(e, 'aria-labelledby');
    if (field) {
      const type = (e.type || '').toLowerCase();
      if (tag === 'INPUT' && ['submit', 'button', 'reset', 'image'].includes(type)) return aria || one(e.value || e.alt || e.title) || type;
      const lab = e.labels && e.labels.length ? one([...e.labels].map(l => { const c = l.cloneNode(true); c.querySelectorAll('select,textarea,script,style').forEach(x => x.remove()); return c.textContent; }).join(' ')) : '';
      let near = '';
      if (!lab && !aria && !e.placeholder) {
        const cell = e.closest('td'), row = cell && cell.previousElementSibling, prev = e.previousElementSibling || (e.parentElement && e.parentElement.previousElementSibling);
        near = cut(words(row || prev || {}), 60);
      }
      return lab || aria || one(e.placeholder || e.title) || near || one(e.name || e.id);
    }
    const t = words(e);
    if (t && (t.length > 1 || !aria)) return t;
    const im = e.querySelector && e.querySelector('img[alt],svg title,[aria-label],[title]');
    return aria || one(e.title) || t || (im ? one(im.alt || im.getAttribute('aria-label') || im.getAttribute('title') || im.textContent) : '') || one(e.getAttribute('data-testid') || e.id || '');
  }
  function kind(e) {
    const tag = e.tagName, role = (e.getAttribute('role') || '').toLowerCase(), type = (e.type || '').toLowerCase();
    if (tag === 'INPUT') return ['submit', 'button', 'reset', 'image'].includes(type) ? 'button' : type === 'checkbox' || type === 'radio' ? type : type === 'file' ? 'file upload' : type === 'range' ? 'slider' : ['date', 'time', 'month', 'week', 'datetime-local', 'color', 'password'].includes(type) ? type + ' box' : 'text box';
    if (tag === 'TEXTAREA' || (e.isContentEditable && role !== 'button')) return 'text box';
    if (tag === 'SELECT') return 'dropdown';
    if (role && ROLES.has(role)) return role === 'textbox' || role === 'searchbox' ? 'text box' : role === 'combobox' ? 'dropdown' : role;
    return tag === 'A' ? 'link' : 'button';
  }
  function usable(e, s) {
    const tag = e.tagName;
    if ((tag === 'A' && e.hasAttribute('href')) || tag === 'BUTTON' || tag === 'SELECT' || tag === 'TEXTAREA' || tag === 'SUMMARY') return 2;
    if (tag === 'INPUT') return e.type === 'hidden' ? 0 : 2;
    if (ROLES.has((e.getAttribute('role') || '').toLowerCase())) return 2;
    if (e.isContentEditable && !(e.parentElement && e.parentElement.isContentEditable)) return 2;
    if (e.hasAttribute('onclick')) return 1;
    if (s.cursor === 'pointer' && tag !== 'LABEL' && tag !== 'BODY') { const p = e.parentElement; if (!p || getComputedStyle(p).cursor !== 'pointer') return 1; }
    return 0;
  }
  const INNER = 'a[href],button,input:not([type=hidden]),select,textarea,[role=button],[role=link],[role=checkbox],[role=radio],[role=tab],[role=option],[role=menuitem],[contenteditable=true],[onclick]';
  function mark(e, r) {
    const k = kind(e), n = cut(name(e), k === 'link' ? 170 : 110), i = J.els.push(e); J.items.push([i, k, n]);
    let x = ' [' + i + '] ' + k + ' "' + n + '"';
    if (k === 'checkbox' || k === 'radio' || k === 'switch') x += (e.checked || e.getAttribute('aria-checked') === 'true') ? ' (ticked)' : ' (not ticked)';
    else if (e.tagName === 'SELECT') { const o = [...e.options].map(q => one(q.text)); x += ' (now "' + (e.selectedIndex >= 0 ? o[e.selectedIndex] : '') + '"; choices: ' + cut(o.slice(0, 40).join(' | '), 420) + ')'; }
    else if (k.endsWith('box') || k === 'slider') { const v = e.type === 'password' ? (e.value ? 'filled in' : '') : one(e.value !== undefined ? e.value : e.innerText); x += v ? ' (now "' + cut(v, 90) + '")' : ' (empty)'; if (e.required || e.getAttribute('aria-required') === 'true') x += ' (required)'; }
    if (e.disabled || e.getAttribute('aria-disabled') === 'true') x += ' (greyed out)';
    if (e.getAttribute('aria-selected') === 'true' || e.getAttribute('aria-current') === 'page') x += ' (current)';
    if (e.getAttribute('aria-expanded') === 'true') x += ' (open)';
    if (e.type === 'password') flags.password = true;
    cur += x + ' ';
  }
  const seen = new Set();
  function walk(n, dy) {
    if (size > limit) { below++; return; }
    if (n.nodeType === 3) { const t = n.nodeValue.replace(/\s+/g, ' '); if (t.trim()) cur += t; else if (t) cur += ' '; return; }
    if (n.nodeType === 11) { n.childNodes.forEach(c => walk(c, dy)); return; }
    if (n.nodeType !== 1 || n === J.host || seen.has(n) || SKIP.has(n.tagName)) return;
    const s = n.ownerDocument.defaultView.getComputedStyle(n);
    if (s.display === 'none') return;
    const tag = n.tagName, r = n.getBoundingClientRect(), top = r.top + dy, bot = r.bottom + dy;
    const inline = s.display.startsWith('inline') || s.display === 'contents', cell = s.display === 'table-cell';
    if (s.display !== 'contents' && tag !== 'SLOT') {
      const empty = r.width < 2 || r.height < 2;
      if (empty && (s.overflowX !== 'visible' || s.overflowY !== 'visible')) return;                 // folded away
      if (!empty) {
        if (bot < lo) { above++; return; }
        if (top > hi) { below++; return; }
        if ((r.right < 0 || r.left > vw) && s.position !== 'static') return;                          // parked off-screen
      }
      if (s.visibility === 'hidden' || (+s.opacity === 0 && tag !== 'INPUT' && tag !== 'SELECT')) { if (s.visibility !== 'hidden') return; if (!n.children.length) return; }
    }
    if (tag === 'IFRAME' || tag === 'FRAME') {
      const src = n.src || '';
      if (r.width > 40 && r.height > 40) {
        if (/captcha|challenges\.cloudflare|arkoselabs|turnstile/i.test(src) && !n.closest('.grecaptcha-badge')) flags.captcha = true;
        let d = null; try { d = n.contentDocument; } catch (e) {}
        if (d && d.body) { nl(); walk(d.body, dy + r.top); nl(); }
        else if (src.startsWith('http')) { nl(); let h = ''; try { h = new URL(src).hostname; } catch (e) {} cur += '(a part of the page that comes from ' + h + ' and can\'t be read: ' + cut(one(n.title), 60) + ')'; nl(); flags.frames.push(h); }
      }
      return;
    }
    if (tag === 'BR' || tag === 'HR') { nl(); return; }
    if (!inline && !cell) nl(); else cur += cell && one(cur) ? ' | ' : inline && s.display !== 'inline' ? ' ' : '';
    if (/^H[1-4]$/.test(tag) && !one(cur)) cur += '# ';
    const u = s.visibility === 'hidden' ? 0 : usable(n, s);
    if (u && !(r.width < 2 && r.height < 2 && tag !== 'INPUT')) {
      const nested = u === 1 || (kind(n) !== 'link' && kind(n) !== 'button') ? n.querySelector && !/^(INPUT|SELECT|TEXTAREA)$/.test(tag) && n.querySelector(INNER) : null;
      if (!nested) { mark(n, r); if (!inline) nl(); return; }
      if (u === 2 && !['gridcell', 'treeitem', 'option', 'tab'].includes((n.getAttribute('role') || '').toLowerCase()) && kind(n) !== 'text box') mark(n, r);
    }
    if (!one(n.textContent) && !u) {
      const a = one(n.getAttribute('aria-label') || n.getAttribute('title')), c = String(n.className && n.className.baseVal === undefined ? n.className : '');
      if (/(^|[\s_-])(stars?|rating)/i.test(c) && r.width > 12 && !n.querySelector('input,button,a')) {
        const w = [n, ...n.querySelectorAll('[style*=width]')].map(q => q.style.width).find(q => /%$/.test(q));
        cur += ' (stars: ' + cut(a || (w ? w + ' filled' : one(c)), 60) + ') '; return;
      }
      if (a.length > 1 && (n.getAttribute('role') || '') === 'img') { cur += ' (' + cut(a, 90) + ') '; return; }
    }
    if (tag === 'IMG') { const a = one(n.alt); if (a.length > 2 && r.width > 60) cur += ' (picture: ' + cut(a, 90) + ') '; return; }
    if (tag === 'VIDEO') { cur += ' (video) '; return; }
    if (n.shadowRoot) walk(n.shadowRoot, dy);
    else if (tag === 'SLOT' && n.assignedNodes().length) n.assignedNodes().forEach(c => walk(c, dy));
    else n.childNodes.forEach(c => walk(c, dy));
    if (!inline && !cell) nl();
  }
  // a box on top of the page (cookie question, pop-up, open menu) comes first
  let over = null;
  if (document.body) for (const [x, y] of [[.5, .5], [.5, .85], [.5, .2], [.85, .5]]) {
    let e = document.elementFromPoint(vw * x, vh * y);
    for (; e && e !== document.body && e !== document.documentElement; e = e.parentElement || (e.getRootNode().host || null)) {
      const role = e.getAttribute('role'), st = getComputedStyle(e), b = e.getBoundingClientRect();
      if ((role === 'dialog' || role === 'alertdialog' || e.getAttribute('aria-modal') === 'true' || (st.position === 'fixed' && b.height > vh * .12)) && b.width * b.height > vw * vh * .06 && b.width * b.height < vw * vh * 1.3 && words(e).length > 8) over = e;
    }
    if (over) break;
  }
  let pop = [];
  if (over) { const h0 = lo; walk(over, 0); nl(); pop = lines; lines = []; seen.add(over); above = below = 0; }
  if (document.body) { walk(document.body, 0); nl(); }
  const doc = document.scrollingElement || document.documentElement, all = lines.join('\n');
  if (/\b(verify (that )?you are (a )?human|are you a robot|not a robot|unusual traffic|enter the characters you see|press (and|&) hold)\b/i.test(all.slice(0, 3000) + pop.join(' '))) flags.captcha = true;
  return {url: location.href, title: document.title, lines, pop, items: J.items, above, below, at: Math.round(100 * doc.scrollTop / Math.max(1, doc.scrollHeight)), to: Math.min(100, Math.round(100 * (doc.scrollTop + hi) / Math.max(1, doc.scrollHeight))), ...flags, n: J.els.length};
})
"""

# Where to click for number *id* (0: the box he typed into last), and what that thing is (for the safety rules). "said" is
# the text it has now, both ends when it is long: the name on the list is cut, and a "Next" can have become "Place order".
SPOT = r"""
((id, stay) => {
  const e = id ? (globalThis.__jv && __jv.els || [])[id - 1] : (globalThis.__jv || {}).now;
  if (!e || !e.isConnected) return {gone: true};
  const one = t => (t || '').replace(/\s+/g, ' ').trim();
  if (!stay) e.scrollIntoView({block: 'center', inline: 'center', behavior: 'instant'});
  let dx = 0, dy = 0, bent = false; const frames = [];                 // bent: a frame shown smaller or bigger, where the places don't fit
  for (let w = e.ownerDocument.defaultView; w && w.frameElement; w = w.parent) { const f = w.frameElement, b = f.getBoundingClientRect(); frames.push(f); dx += b.left + f.clientLeft; dy += b.top + f.clientTop; if (Math.abs(b.width - f.offsetWidth) > 2) bent = true; }
  const rs = [...e.getClientRects()].filter(r => r.width > 1 && r.height > 1).sort((a, b) => b.width * b.height - a.width * a.height);
  let target = e, r = rs[0];
  if ((!r || (e.type === 'checkbox' || e.type === 'radio') && +getComputedStyle(e).opacity === 0) && e.labels && e.labels[0]) { target = e.labels[0]; r = target.getBoundingClientRect(); }
  const out = {tag: e.tagName, type: (e.type || '').toLowerCase(), role: (e.getAttribute('role') || '').toLowerCase(), editable: !!e.isContentEditable, href: e.tagName === 'A' ? e.href : (e.closest && e.closest('a[href]') || {}).href || '', rawHref: e.getAttribute('href') || '', field: one([e.name, e.id, e.placeholder, e.getAttribute('aria-label'), e.getAttribute('autocomplete'), e.labels && e.labels[0] && e.labels[0].textContent].join(' ')).slice(0, 200), disabled: !!e.disabled};
  const said = out.editable || /^(TEXTAREA|SELECT)$/.test(e.tagName) || /^(textbox|searchbox|combobox)$/.test(out.role) ? '' : e.tagName !== 'INPUT' ? one(e.innerText) : /^(submit|button|image|reset)$/.test(out.type) ? one(e.value || e.alt) : '';
  out.said = said.length > 400 ? said.slice(0, 200) + ' … ' + said.slice(-200) : said;
  const f = e.form || (e.closest && e.closest('form'));
  if (f) {
    const q = [...f.elements].filter(x => x.type !== 'hidden' && !/^(FIELDSET|OUTPUT)$/.test(x.tagName));
    const sub = [...q, ...f.querySelectorAll('input[type=image]')].filter(x => x.type === 'submit' || x.type === 'image').sort((a, b) => a.compareDocumentPosition(b) & 4 ? -1 : 1)[0];      // f.elements leaves picture buttons out
    out.form = {post: (f.getAttribute('method') || '').toLowerCase() === 'post', fields: q.filter(x => !/submit|button|image|reset/.test(x.type)).length, search: f.getAttribute('role') === 'search' || !!f.querySelector('input[type=search]') || /(?<!re)search/i.test(['action', 'id', 'class'].map(a => (f.getAttribute(a) || '').split('?')[0]).join(' ')),
      submit: sub ? one(sub.innerText || sub.value || sub.getAttribute('aria-label') || sub.alt || sub.title) : '', personal: q.some(x => x.tagName === 'TEXTAREA' || /^(email|tel|password)$/.test(x.type) || /name|mail|phone|mobile|address|birth|dob|pincode|postcode|zip/i.test((x.name || '') + ' ' + (x.id || '') + ' ' + (x.placeholder || '') + ' ' + (x.getAttribute('autocomplete') || '')) && x.type !== 'search' && x.type !== 'radio' && x.type !== 'checkbox')};
  }
  // no real form around it, as on many pages: does it stand close to boxes with the user's details?
  if (!f) for (let p = e.parentElement, n = 0; p && n < 3 && p !== e.ownerDocument.body; p = p.parentElement, n++) if ([...p.querySelectorAll('input,textarea')].some(x => x.offsetWidth && x !== e && (/^(textarea|email|tel)$/.test(x.type) || /^text$/.test(x.type) && /name|mail|phone|mobile|address|birth|dob/i.test(x.name + ' ' + x.id + ' ' + x.placeholder + ' ' + x.autocomplete)))) { out.details = true; break; }
  let box = e; while (box && box.parentElement && getComputedStyle(box).position !== 'fixed' && box.getAttribute('role') !== 'dialog') box = box.parentElement;
  const ask = box ? (box.innerText || '').slice(0, 1500) : '';           // "consent" alone can be about anything, also about a contract
  out.cookies = !!(box && (/cookie/i.test(ask) || /consent/i.test(ask) && /privacy|partners|advertis/i.test(ask)) && box !== document.documentElement && box !== document.body);
  if (!r) return {...out, hidden: true};
  const root = target.getRootNode();
  // another button or link inside this one (a "Follow" on a card, the "terms" in the text beside a tick box): a click there would press that
  const other = h => { const b = h && h.closest && h.closest('button,a[href],[role=button],[role=link],input[type=submit],input[type=image],input[type=button]'); return b && b !== target && b !== e && (target.contains(b) || [...(e.labels || [])].some(l => l.contains(b))) && (target !== e || one(b.innerText) !== one(target.innerText)); };
  const over = (x, y) => { for (const f of frames) { const b = f.getBoundingClientRect(); x += b.left + f.clientLeft; y += b.top + f.clientTop; const h = f.getRootNode().elementFromPoint(x, y); if (h !== f) return h || f; } return null; };      // what lies on top of the frame it is in
  const hit = (x, y) => { const h = root.elementFromPoint ? root.elementFromPoint(x, y) : null; if (other(h)) return h; return h && (h === target || target.contains(h) || h.contains(target) && h.contains(e) && getComputedStyle(h).pointerEvents !== 'none' && target.closest && h.closest('label,a,button') !== null || e.labels && [...e.labels].some(l => l.contains(h))) ? true : h; };
  let cover = null;
  for (const [fx, fy] of [[.5, .5], [.25, .5], [.75, .5], [.5, .25], [.5, .75], [.1, .5], [.9, .5]]) {
    const x = r.left + r.width * fx, y = r.top + r.height * fy;
    if (x < 0 || y < 0 || x > e.ownerDocument.defaultView.innerWidth || y > e.ownerDocument.defaultView.innerHeight) continue;
    let h = hit(x, y); if (h === true) h = over(x, y) || true;
    if (h === true && !bent) return {...out, x: x + dx, y: y + dy};
    if (h !== true) cover = cover || h;
  }
  return {...out, x: r.left + r.width / 2 + dx, y: r.top + r.height / 2 + dy, covered: cover ? one(cover.innerText || cover.id || cover.className || cover.tagName).slice(0, 80) || cover.tagName : 'something'};
})
"""

FOCUS = r"""
((id, clear) => {
  const e = __jv.els[id - 1]; __jv.now = null; if (!e || !e.isConnected) return {gone: true};
  if (e.readOnly || e.disabled) return {locked: true};
  const deep = d => { let a = d.activeElement; while (a && a.shadowRoot && a.shadowRoot.activeElement) a = a.shadowRoot.activeElement; return a; };
  let t = e;
  if (!/^(INPUT|TEXTAREA)$/.test(e.tagName) && !e.isContentEditable) { const i = e.querySelector('input:not([type=hidden]),textarea,[contenteditable=true]'); const a = deep(e.ownerDocument); t = i || (a && /^(INPUT|TEXTAREA)$/.test(a.tagName) ? a : e); }
  if (deep(t.ownerDocument) !== t) t.focus();
  __jv.now = t;
  if (/^(date|time|month|week|datetime-local|color|range)$/.test(t.type || '')) return {special: t.type};
  if (clear) { if (t.select && t.tagName !== 'DIV') t.select(); else { const s = t.ownerDocument.defaultView.getSelection(); s.selectAllChildren(t); } }
  return {ok: true, had: (t.value !== undefined ? t.value : t.innerText || '').length};
})
"""
VALUE = "(() => { const t = globalThis.__jv && __jv.now; return t ? (t.value !== undefined ? t.value : t.innerText || '') : ''; })"
# Enter and Space press whatever has the focus, and Delete removes it (in a mail list: the mail). After a Tab that can be any
# button, so before such a key: what has it? Nothing (free), the box he typed into last (box), or something else (its name).
GUARD = r"""
(() => {
  let e = document.activeElement;
  for (;;) {                                                     // inside shadow roots and frames, down to the thing itself
    let d = null; try { d = e && (e.shadowRoot || e.contentDocument); } catch (x) {}
    if (!d || !d.activeElement) break;
    e = d.activeElement;
  }
  if (!e || e === document.body) return {free: true};
  const press = /^(BUTTON|A|SUMMARY)$/.test(e.tagName) || /^(submit|button|image|reset)$/.test(e.type || '') || /^(button|link)$/.test(e.getAttribute('role') || '');
  if (e === (globalThis.__jv || {}).now && !press) return {box: true};
  return {name: (press && e.value || e.innerText || e.getAttribute('aria-label') || e.placeholder || e.title || '').replace(/\s+/g, ' ').trim().slice(0, 60)};
})
"""
# The button the user is asked about is remembered in the page itself (KEEP), so that their yes presses this one and not
# another "Buy now". GO_BACK scrolls back to where the page was then, because they may have looked around while they were
# asked. KEPT is the number it has in the newest look: 0 = not to be seen, null = gone (the page was reloaded or redrawn).
KEEP = r"""
((id) => {
  const J = globalThis.__jv = globalThis.__jv || {}, e = J.want = (J.els || [])[id - 1]; J.tops = [];
  for (let p = e; p; p = p.parentElement || p.getRootNode().host || (p.ownerDocument.defaultView || {}).frameElement) J.tops.push([p, p.scrollTop]);
})
"""
GO_BACK = r"""
(() => {
  let moved = false;
  for (const [p, y] of (globalThis.__jv || {}).tops || []) if (Math.abs(p.scrollTop - y) > 1) { p.scrollTo({top: y, behavior: 'instant'}); moved = true; }
  return moved;
})
"""
KEPT = "(() => { const J = globalThis.__jv || {}, e = J.want; return e && e.isConnected && e.ownerDocument.defaultView ? J.els.indexOf(e) + 1 : null; })"
SPECIAL = r"""
((text) => { const t = __jv.now; const set = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set; set.call(t, text); t.dispatchEvent(new Event('input', {bubbles: true})); t.dispatchEvent(new Event('change', {bubbles: true})); return t.value; })
"""
CHOOSE = r"""
((id, want) => {
  const e = __jv.els[id - 1]; if (!e || !e.isConnected) return {gone: true};
  if (e.tagName !== 'SELECT') return {notlist: true};
  const k = x => (x || '').toLowerCase().replace(/\s+/g, ' ').trim(), o = [...e.options], w = k(want);
  let i = o.findIndex(x => k(x.text) === w || k(x.value) === w); if (i < 0) i = o.findIndex(x => w && k(x.text).includes(w)); if (i < 0) i = o.findIndex(x => k(x.text) && w.includes(k(x.text)));
  if (i < 0) return {missing: o.map(x => x.text.trim()).slice(0, 40)};
  Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'selectedIndex').set.call(e, i);
  e.dispatchEvent(new Event('input', {bubbles: true})); e.dispatchEvent(new Event('change', {bubbles: true}));
  return {now: o[i].text.trim()};
})
"""
PRESS = "((id) => { const e = __jv.els[id - 1]; if (!e || !e.isConnected) return false; e.click(); return true; })"
TICKED = "((id) => { const e = __jv.els[id - 1]; if (!e || !e.isConnected) return null; if (e.type === 'checkbox' || e.type === 'radio') return e.checked; const a = e.getAttribute('aria-checked'); return a === null ? null : a === 'true'; })"
SCROLL = r"""
((how) => {
  let b = document.scrollingElement || document.documentElement;
  if (b.scrollHeight <= innerHeight + 5) { let best = 0; for (const e of document.querySelectorAll('main,div,section,ul')) { if (e.scrollHeight > e.clientHeight + 60 && e.clientHeight > innerHeight * .3) { const o = getComputedStyle(e).overflowY; if ((o === 'auto' || o === 'scroll') && e.clientHeight * e.clientWidth > best) { best = e.clientHeight * e.clientWidth; b = e; } } } }
  const was = b.scrollTop, h = Math.max(200, (b.clientHeight || innerHeight));
  b.scrollTo({top: how === 'top' ? 0 : how === 'bottom' ? b.scrollHeight : was + (how === 'up' ? -1 : 1) * h * 2.2, behavior: 'instant'});
  return Math.round(b.scrollTop - was);
})
"""
HREF = "((id) => { const e = (globalThis.__jv && __jv.els || [])[id - 1]; if (!e) return ''; const a = e.tagName === 'A' ? e : e.closest('a[href]') || e.querySelector('a[href]'); return a ? a.href : ''; })"
STATE = "(() => [document.readyState, document.body ? document.body.innerText.length : 0, document.querySelectorAll('*').length, location.href])"
# The little blue sign and pointer that show where he is working. Nothing on the page can be clicked through it.
SHOW = r"""
((text, x, y, press) => {
  const J = globalThis.__jv = globalThis.__jv || {};
  if (!document.documentElement) return;
  if (!J.host || !J.host.isConnected) {
    const h = J.host = document.createElement('div'); h.style.cssText = 'all:initial;position:fixed;left:0;top:0;width:0;height:0;pointer-events:none;z-index:2147483647';
    const r = h.attachShadow({mode: 'closed'}), pill = J.pill = document.createElement('div'), dot = J.dot = document.createElement('div');
    pill.style.cssText = 'position:fixed;left:50%;bottom:18px;transform:translateX(-50%);max-width:70vw;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;padding:9px 16px;border-radius:999px;background:#05090eee;color:#eaf4ff;border:1px solid #3a96d6;box-shadow:0 0 18px #4cc3ff66;font:500 13px/1.3 "Segoe UI",sans-serif';
    dot.style.cssText = 'position:fixed;left:0;top:0;width:22px;height:22px;margin:-11px 0 0 -11px;border-radius:50%;border:2px solid #4cc3ff;background:#4cc3ff33;box-shadow:0 0 14px #4cc3ff;transition:transform .28s ease-out;opacity:0';
    r.append(pill, dot); document.documentElement.append(h);
  }
  if (text) J.pill.textContent = 'Jarvis: ' + text;
  if (x !== null) { J.dot.style.opacity = 1; J.dot.style.transform = `translate(${x}px,${y}px)`; if (press && J.dot.animate) J.dot.animate([{boxShadow: '0 0 0 0 #4cc3ffcc'}, {boxShadow: '0 0 0 22px #4cc3ff00'}], {duration: 420}); }
})
"""
HIDE = "((off) => { if (globalThis.__jv && __jv.host) __jv.host.style.display = off ? 'none' : ''; })"


# ------------------------------------------------------------------------------------------------ the browser
PROGRAMS = [Path(os.environ.get(v) or "C:/none") / p for p in ("Microsoft/Edge/Application/msedge.exe",
                                                             "Google/Chrome/Application/chrome.exe")
            for v in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA")]
# A new profile: no Microsoft sign-in (it would copy the user's favourites and passwords in), and no offers to save
# passwords or cards.
FIRST_RUN = {"signin": {"allowed": False, "allowed_on_next_startup": False}, "sync": {"requested": False},
             "credentials_enable_service": False, "credentials_enable_autosignin": False,
             "profile": {"password_manager_enabled": False, "exit_type": "Normal", "name": "Jarvis"},
             "autofill": {"credit_card_enabled": False, "profile_enabled": False},
             "browser": {"has_seen_welcome_page": True, "show_hub_apps_tower": False, "check_default_browser": False}}
FLAGS = ["--remote-debugging-port=0", "--no-first-run", "--no-default-browser-check", "--disable-sync",
         "--hide-crash-restore-bubble", "--disable-background-timer-throttling", "--disable-renderer-backgrounding",
         "--disable-backgrounding-occluded-windows", "--window-size=1280,860",
         "--disable-features=CalculateNativeWinOcclusion,msImplicitSignin,msEdgeSidebarV2,msUndersideButton,Translate"]
# No website may use this window to reach Jarvis himself, this PC or the home network.
NO_LOCAL = "--host-resolver-rules=" + ", ".join(f"MAP {h} ~NOTFOUND" for h in (
    "localhost", "*.localhost", "127.*", "0.0.0.0", "10.*", "192.168.*", "169.254.*", "*.local", "*.lan", "[::1]",
    *(f"172.{n}.*" for n in range(16, 32))))
KEYS = {"enter": ("Enter", "Enter", 13, "\r"), "escape": ("Escape", "Escape", 27, ""), "tab": ("Tab", "Tab", 9, ""),
        "arrowdown": ("ArrowDown", "ArrowDown", 40, ""), "arrowup": ("ArrowUp", "ArrowUp", 38, ""),
        "arrowleft": ("ArrowLeft", "ArrowLeft", 37, ""), "arrowright": ("ArrowRight", "ArrowRight", 39, ""),
        "pagedown": ("PageDown", "PageDown", 34, ""), "pageup": ("PageUp", "PageUp", 33, ""),
        "backspace": ("Backspace", "Backspace", 8, ""), "delete": ("Delete", "Delete", 46, ""),
        "space": (" ", "Space", 32, " ")}


def key_name(name: str) -> str:
    """The key as KEYS knows it, however it is written ("Return", "arrow_down"); "" when there is no such key."""
    k = re.sub(r"[\s_-]", "", str(name)).lower().replace("return", "enter").replace("esc", "escape").replace("escapeape", "escape")
    return k if k in KEYS else ""


GET_FILE = r"""
(async () => {
  const r = await fetch(location.href, {credentials: 'include'}), b = new Uint8Array(await r.arrayBuffer());
  if (!r.ok || b.length > 4e7) return '';
  let s = ''; for (let i = 0; i < b.length; i += 32768) s += String.fromCharCode(...b.subarray(i, i + 32768));
  return btoa(s);
})
"""
FIND = r"""
((text) => {
  const sel = getSelection();
  if (!window.find(text, false, false, true)) return false;
  const n = sel.rangeCount ? sel.getRangeAt(0).startContainer : null, e = n && (n.nodeType === 1 ? n : n.parentElement);
  if (e) e.scrollIntoView({block: 'center', behavior: 'instant'});
  return true;
})
"""


def pdf_lines(path: Path) -> list[str]:
    """The text of a PDF, line by line, with its page numbers."""
    from pypdf import PdfReader

    out, t0 = [], time.time()
    for i, pg in enumerate(PdfReader(str(path)).pages):
        if time.time() - t0 > 25:
            out.append("(the rest of this PDF was not read: it is very long)")
            break
        out.append(f"# page {i + 1}")
        out += [" ".join(x.split()) for x in (pg.extract_text() or "").splitlines() if x.strip()]
    return out


class Browser:
    """One window, one page at a time. Every action answers in plain words what happened."""

    def __init__(self) -> None:
        self.cdp: Cdp | None = None
        self.tab = self.session = ""
        self.world: int | None = None
        self.tabs: dict[str, dict] = {}
        self.news: list[str] = []               # what happened by itself since the last look (messages, downloads)
        self.files: dict[str, str] = {}
        self.pdf: dict | None = None            # a PDF is open: its text is shown instead of the page
        self.saved = ""                         # a PDF that has just been downloaded
        self.confirm = False                    # the user said yes to this step: also say OK to "Are you sure?"
        self.saying = ""

    # ---- opening and closing
    @property
    def is_open(self) -> bool:
        return self.cdp is not None and not self.cdp.gone.is_set()

    def start(self) -> None:
        if not self.is_open:
            PROFILE.mkdir(parents=True, exist_ok=True)
            self.tabs, self.tab, self.session, self.world = {}, "", "", None
            self.cdp = Cdp(self._running() or self._launch(), self._event)
            DOWNLOADS.mkdir(parents=True, exist_ok=True)
            self.cdp.call("Browser.setDownloadBehavior", {"behavior": "allow", "downloadPath": str(DOWNLOADS), "eventsEnabled": True})
            self.cdp.call("Target.setDiscoverTargets", {"discover": True})
        if self.tab not in self.tabs:
            pages = [t["targetId"] for t in self.cdp.call("Target.getTargets")["targetInfos"]
                     if t["type"] == "page" and re.match(r"^(https?:|about:)", t["url"])]
            self._attach(pages[0] if pages else self.cdp.call("Target.createTarget", {"url": "about:blank"})["targetId"])

    def _running(self) -> str:
        """The window may still be open from before Jarvis was restarted."""
        try:
            port, path = (PROFILE / "DevToolsActivePort").read_text().split()[:2]
            with urllib.request.urlopen(f"http://127.0.0.1:{int(port)}/json/version", timeout=1.5) as r:
                ws = json.load(r).get("webSocketDebuggerUrl") or ""
            return ws if ws.endswith(path) else ""
        except (OSError, ValueError):
            return ""

    def _launch(self) -> str:
        exe = next((p for p in PROGRAMS if p.is_file()), None)
        if exe is None:
            raise BrowserError("Microsoft Edge isn't on this PC")
        mark, prefs = PROFILE / "DevToolsActivePort", PROFILE / "Default" / "Preferences"
        mark.unlink(missing_ok=True)
        if not prefs.exists():
            prefs.parent.mkdir(parents=True, exist_ok=True)
            prefs.write_text(json.dumps(FIRST_RUN), encoding="utf-8")
        extra: dict[str, Any] = {}
        if os.name == "nt":
            si = subprocess.STARTUPINFO()
            si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            si.wShowWindow = 4                                   # shown, but the user keeps typing where they were
            extra = {"startupinfo": si, "creationflags": 0x00000008 | 0x00000200}
        subprocess.Popen([str(exe), *FLAGS, f"--user-data-dir={PROFILE}", *(["--headless=new"] if HEADLESS else []),
                          *([] if ALLOW_LOCAL else [NO_LOCAL]),
                          "about:blank"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, close_fds=True, **extra)
        for _ in range(100):
            time.sleep(0.2)
            ws = self._running()
            if ws:
                return ws
        raise BrowserError("Jarvis's browser window didn't open. If one is still open from before, close it and try again")

    def close(self) -> None:
        if self.is_open:
            try:
                self.cdp.call("Browser.close", timeout=5)
            except BrowserError:
                pass
            self.cdp.gone.wait(5)
            self.cdp.close()
        self.cdp = None

    def _attach(self, target: str) -> None:
        self.session = self.cdp.call("Target.attachToTarget", {"targetId": target, "flatten": True})["sessionId"]
        self.tab, self.world = target, None
        for method, params in (("Page.enable", {}), ("Runtime.enable", {}),
                               ("Emulation.setFocusEmulationEnabled", {"enabled": True})):
            self.cdp.call(method, params, self.session)

    def _event(self, method: str, p: dict, session: str) -> None:
        if method in ("Target.targetCreated", "Target.targetInfoChanged"):
            info = p["targetInfo"]
            if info["type"] == "page" and re.match(r"^(https?:|about:|data:|blob:|$)", info.get("url") or ""):
                self.tabs[info["targetId"]] = info               # Edge's own panels (downloads, settings) don't count
            else:
                self.tabs.pop(info["targetId"], None)
        elif method == "Target.targetDestroyed":
            self.tabs.pop(p.get("targetId"), None)
        elif method in ("Runtime.executionContextsCleared", "Page.frameNavigated"):
            if session == self.session and not (p.get("frame") or {}).get("parentId"):
                self.world = None
        elif method == "Page.javascriptDialogOpening":
            kind, yes = p.get("type"), p.get("type") in ("alert", "beforeunload") or self.confirm
            if kind != "beforeunload":
                self.news.append(f'The page showed a message: "{" ".join(str(p.get("message")).split())[:300]}"'
                                 + ("" if kind == "alert" else ' (it was answered with ' + ('OK)' if yes else 'Cancel; if OK is needed, do the step again with "final": true)')))
            self.cdp.post("Page.handleJavaScriptDialog", {"accept": yes}, session)
        elif method == "Browser.downloadWillBegin":
            name = Path(str(p.get("suggestedFilename") or "file")).name
            if SAFE_FILES.search(name):
                self.files[p["guid"]] = name
            else:
                self.news.append(f"A download was stopped: {name} isn't a document, picture or video.")
                self.cdp.post("Browser.cancelDownload", {"guid": p["guid"]})
                self.files[p["guid"]] = ""
        elif method == "Browser.downloadProgress" and p.get("state") in ("completed", "canceled"):
            name = self.files.pop(p["guid"], "")
            if name and p["state"] == "completed":
                path = Path(p.get("filePath") or DOWNLOADS / name)
                self.news.append(f"Saved the file {path}")
                if path.suffix.lower() == ".pdf":
                    self.saved = str(path)

    # ---- running things in the page
    def js(self, fn: str, *args: Any, timeout: float = 15) -> Any:
        code = f"({fn.strip()})({', '.join(json.dumps(a) for a in args)})"
        for tries in range(4):
            try:
                if self.world is None:
                    frame = self.cdp.call("Page.getFrameTree", {}, self.session, 8)["frameTree"]["frame"]["id"]
                    self.world = self.cdp.call("Page.createIsolatedWorld", {"frameId": frame, "worldName": "jarvis"},
                                               self.session, 8)["executionContextId"]
                r = self.cdp.call("Runtime.evaluate", {"expression": code, "contextId": self.world, "returnByValue": True, "awaitPromise": True},
                                  self.session, timeout)
            except BrowserClosed:
                raise
            except BrowserError as exc:                          # the page changed under us: look again
                if tries == 3 or not re.search(r"context|frame|navigat|world", str(exc), re.I):
                    raise
                self.world = None
                time.sleep(0.4)
                continue
            if r.get("exceptionDetails"):
                e = r["exceptionDetails"]
                raise BrowserError("the page couldn't be read: " + str((e.get("exception") or {}).get("description") or e.get("text"))[:200])
            return r["result"].get("value")
        return None

    def settle(self, most: float = 10.0) -> None:
        """Wait until the page has loaded and stopped changing."""
        t0, last, calm = time.time(), None, 0
        time.sleep(0.35)
        while time.time() - t0 < most:
            try:
                st = self.js(STATE, timeout=6)
            except BrowserClosed:
                raise
            except BrowserError:
                last = None
                time.sleep(0.4)
                continue
            if last and st[0] != "loading" and st[3] == last[3] and all(abs(st[k] - last[k]) <= max(12, last[k] * 0.02) for k in (1, 2)):
                calm += 1
                if calm >= (1 if st[0] == "complete" else 3) and (st[1] > 40 or time.time() - t0 > 3):
                    return
            else:
                calm = 0
            last = st
            time.sleep(0.3)

    def _after(self, tabs: set[str], state: list | None) -> str:
        """Follow a new tab, stay out of places that are off limits, and say what changed."""
        self.pdf, had = None, len(self.news)
        self.settle()
        for _ in range(100):                                     # a download that has just started: up to 20 s
            if not any(self.files.values()):
                break
            time.sleep(0.2)
        new = [t for t in list(self.tabs) if t not in tabs]
        told = ""
        if new:
            self._attach(new[-1])
            self.settle()
            told = "it opened in a new tab: "
        elif self.tab not in self.tabs:                          # the page closed itself
            if not self.tabs:
                self.start()
            else:
                self._attach(list(self.tabs)[-1])
        now = self.js(STATE)
        if now[3].startswith("chrome-error:"):
            return told + "that page couldn't be loaded."
        if now[3].startswith("http"):
            _, why = safe_url(now[3])
            if why:
                self.cdp.call("Page.navigate", {"url": "about:blank"}, self.session)
                return f"that led to a page Jarvis may not use ({why}), so it was closed."
        if not new and any(n.startswith("Saved the file") for n in self.news[had:]):
            if self.saved:
                path, self.saved = self.saved, ""
                self._show_pdf(Path(path))
                return "a PDF was downloaded; its text is shown now."
            return "a file was downloaded."
        if self.js("(() => document.contentType)") == "application/pdf":
            return told + self._open_pdf(now[3])
        if new or not state or now[3].split("#")[0] != state[3].split("#")[0]:
            return told + f'now on "{self.js("(() => document.title)")[:90]}" ({now[3][:120]})'
        if abs(now[1] - state[1]) > 5 or abs(now[2] - state[2]) > 2:
            return "the page changed."
        return "nothing on the page seems to have changed."

    def _open_pdf(self, url: str) -> str:
        """The browser shows a PDF: save it, and read its text."""
        import base64
        from urllib.parse import unquote

        try:
            data = base64.b64decode(self.js(GET_FILE, timeout=60) or "")
            if not data.startswith(b"%PDF"):
                raise ValueError("no PDF came")
            name = re.sub(r'[^\w .,()&+-]', "_", unquote(urlsplit(url).path.rsplit("/", 1)[-1])).strip(" .")[:90] or "document"
            path = DOWNLOADS / (name if name.lower().endswith(".pdf") else name + ".pdf")
            for n in range(2, 50):
                if not path.exists() or path.read_bytes() == data:
                    break
                path = path.with_name(f"{re.sub(r' [(][0-9]+[)]$', '', path.stem)} ({n}).pdf")
            DOWNLOADS.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        except BrowserClosed:
            raise
        except Exception as exc:  # noqa: BLE001
            return f"it is a PDF that couldn't be saved ({type(exc).__name__})."
        return self._show_pdf(path, url)

    def _show_pdf(self, path: Path, url: str = "") -> str:
        try:
            lines = pdf_lines(path)
        except Exception as exc:  # noqa: BLE001 - a scan or a locked PDF
            lines = [f"(the text of this PDF can't be read: {type(exc).__name__})"]
        self.pdf = {"path": str(path), "url": url, "lines": lines or ["(this PDF has no text in it, only pictures)"], "at": 0, "next": 0}
        return f"it is a PDF; it was saved as {path} and its text is shown."

    # ---- what he can do
    def open(self, url: str) -> str:
        address, why = safe_url(url)
        if why:
            return f"not opened: {why}."
        tabs = set(self.tabs)
        r = self.cdp.call("Page.navigate", {"url": address}, self.session, timeout=40)
        bad = str(r.get("errorText") or "")
        if bad and "ABORTED" not in bad:
            return f"couldn't open {address[:100]} ({bad.replace('net::ERR_', '').replace('_', ' ').lower()})."
        return self._after(tabs, None)

    def look(self, pages: float = 2.6, limit: int = 13000) -> dict:
        if self.saved:                                           # a downloaded PDF: read it straight away
            path, self.saved = self.saved, ""
            self._show_pdf(Path(path))
        if self.pdf:
            d, size, end = self.pdf, 0, self.pdf["at"]
            while end < len(d["lines"]) and size < limit:
                size, end = size + len(d["lines"][end]) + 1, end + 1
            d["next"], n = end, max(1, len(d["lines"]))
            news, self.news = self.news, []
            if not d["url"]:
                news = [*news, "This is the text of the file that was just saved. Go back to return to the page."]
            return {"url": d["url"] or d["path"], "title": f"the PDF {Path(d['path']).name}", "lines": d["lines"][d["at"]:end], "pop": [], "news": news,
                    "above": d["at"], "below": len(d["lines"]) - end, "at": round(100 * d["at"] / n), "to": round(100 * end / n)}
        page = self.js(READ, pages, limit, timeout=25) or {}
        page["news"], self.news = self.news, []
        self.show()
        return page

    def spot(self, i: int, stay: bool = False) -> dict:
        return self.js(SPOT, int(i), stay) or {"gone": True}

    def _mouse(self, x: float, y: float) -> None:
        for kind, more in (("mouseMoved", {}), ("mousePressed", {"button": "left", "clickCount": 1}),
                           ("mouseReleased", {"button": "left", "clickCount": 1})):
            self.cdp.call("Input.dispatchMouseEvent", {"type": kind, "x": x, "y": y, **more}, self.session, timeout=8)

    def click(self, i: int) -> str:
        first = self.spot(i)                                     # scrolls it into view
        time.sleep(0.15)
        s = self.spot(i, True)
        if s.get("disabled"):
            return "that item is greyed out, so it can't be used yet."
        tabs, state = set(self.tabs), self.js(STATE)
        if not (s.get("gone") or s.get("hidden") or s.get("covered")):
            self.show(x=s["x"], y=s["y"], press=True)
            time.sleep(0.25)
            s = self.spot(i, True)                               # pages move while they load: where is it now, and is it still the same?
        if s.get("gone"):
            return "that item is no longer on the page."
        if re.sub(r"\d+", "", s.get("said") or "") != re.sub(r"\d+", "", first.get("said") or ""):
            return "not done: it has just changed. Look at the page again."
        if s.get("hidden") or s.get("covered"):
            self.js(PRESS, int(i))
        else:
            try:
                self._mouse(s["x"], s["y"])
            except BrowserClosed:
                raise
            except BrowserError:                                 # a minimised window doesn't take mouse clicks
                self.js(PRESS, int(i))
        told = self._after(tabs, state)
        if (s.get("type") in ("checkbox", "radio") or s.get("role") in ("checkbox", "radio", "switch")) and told.startswith(("nothing", "the page")):
            on = self.js(TICKED, int(i))
            if on is not None:
                return "it is now ticked." if on else "it is now not ticked."
        if s.get("covered") and told.startswith("nothing"):
            told += f' Something covers it: "{s["covered"]}".'
        return told

    def type(self, i: int, text: str, enter: bool = False) -> str:
        s = self.spot(i)
        if not s.get("gone") and not s.get("hidden") and not s.get("covered"):
            self.show(x=s["x"], y=s["y"], press=True)
            time.sleep(0.2)
            s = self.spot(i, True)
            try:
                if not (s.get("gone") or s.get("hidden") or s.get("covered")):      # something may have opened on top of it
                    self._mouse(s["x"], s["y"])
            except BrowserClosed:
                raise
            except BrowserError:
                pass
            time.sleep(0.15)
        f = self.js(FOCUS, int(i), True) or {}
        if f.get("gone"):
            return "that box is no longer on the page."
        if f.get("locked"):
            return "that box can't be typed in."
        if f.get("special"):
            got = self.js(SPECIAL, text)
            if got != text:
                return f'the {f["special"]} box didn\'t take "{text}" (dates are written yyyy-mm-dd, times hh:mm).'
        elif not text:
            if f.get("had"):
                self.key("Delete")
        else:
            self.cdp.call("Input.insertText", {"text": text}, self.session)
            time.sleep(0.1)
            if " ".join(text.split())[:40] not in " ".join(str(self.js(VALUE)).split()):
                self.js(FOCUS, int(i), True)                     # some boxes only listen to real key presses
                for ch in re.sub(r"[\x00-\x1f]+", " ", text):    # a line break would be the Enter key, and that sends the form
                    self.cdp.call("Input.dispatchKeyEvent", {"type": "char", "text": ch}, self.session)
        got = " ".join(str(self.js(VALUE)).split())
        if enter:
            return self.key("Enter")
        self.settle(2.5)
        return f'the box now says "{got[:100]}".' if got or not text else "the box is still empty."

    def choose(self, i: int, option: str) -> str:
        r = self.js(CHOOSE, int(i), option) or {}
        if r.get("gone"):
            return "that list is no longer on the page."
        if r.get("notlist"):
            return "that isn't a simple list: click it, then click the option."
        if "missing" in r:
            return f"the list has no '{option}'. It has: {' | '.join(r['missing'])[:400]}"
        self.settle(4)
        return f'"{r["now"]}" is chosen.'

    def key(self, name: str) -> str:
        key = key_name(name)
        if not key:
            return f"the key '{name}' isn't available."
        if key in ("enter", "space", "delete", "backspace"):
            on = self.js(GUARD) or {}
            if not on.get("box") and not (on.get("free") and key in ("enter", "space")):
                what = f'"{on["name"]}" has the focus' if on.get("name") else "the box you typed into last doesn't have the focus"
                return f'not done: {what}, so that key could press or delete something. Click the button for it, with "final": true if it can\'t be taken back.'
        k, tabs, state = KEYS[key], set(self.tabs), self.js(STATE)
        base = {"key": k[0], "code": k[1], "windowsVirtualKeyCode": k[2], "nativeVirtualKeyCode": k[2]}
        self.cdp.call("Input.dispatchKeyEvent", {"type": "keyDown" if k[3] else "rawKeyDown", **base, **({"text": k[3]} if k[3] else {})}, self.session)
        self.cdp.call("Input.dispatchKeyEvent", {"type": "keyUp", **base}, self.session)
        return self._after(tabs, state)

    def scroll(self, how: str) -> str:
        how = how.lower() if how.lower() in ("up", "top", "bottom") else "down"
        if self.pdf:
            d, n = self.pdf, len(self.pdf["lines"])
            step, old = max(20, d["next"] - d["at"]), d["at"]
            d["at"] = max(0, {"down": d["next"] if d["next"] < n else old, "up": old - step, "top": 0, "bottom": n - step}[how])
            return f"scrolled {how}." if d["at"] != old else f"can't scroll {how} any further."
        moved = self.js(SCROLL, how)
        self.settle(3)
        return f"scrolled {how}." if moved else f"can't scroll {'up' if how in ('up', 'top') else 'down'} any further."

    def find(self, text: str) -> str:
        """Jump to some words on this page (or in this PDF)."""
        text = " ".join(text.split())
        if not text:
            return "no words to look for."
        if self.pdf:
            low = text.lower()
            hits = [i for i, x in enumerate(self.pdf["lines"]) if low in x.lower()]
            if not hits:
                return f'"{text[:60]}" is not in this PDF.'
            later = [i for i in hits if i > self.pdf["at"] + 3]
            self.pdf["at"] = max(0, (later or hits)[0] - 3)
            return f'found "{text[:60]}" ({len(hits)} places); this is one of them.'
        ok = self.js(FIND, text)
        self.settle(3)
        return f'found "{text[:60]}" and went there.' if ok else f'"{text[:60]}" is not on this page.'

    def back(self) -> str:
        if self.pdf and not self.pdf["url"]:                     # a downloaded PDF was on top of the page
            self.pdf = None
            return "back on the page."
        h = self.cdp.call("Page.getNavigationHistory", {}, self.session)
        i = h["currentIndex"] - 1
        if i >= 0 and h["entries"][i]["url"] != "about:blank":
            self.cdp.call("Page.navigateToHistoryEntry", {"entryId": h["entries"][i]["id"]}, self.session)
            self.world = None
            time.sleep(0.3)
            return self._after(set(self.tabs), None)
        others = [t for t in self.tabs if t != self.tab]
        if not others:
            return "there is no page to go back to."
        opener = (self.tabs.get(self.tab) or {}).get("openerId")
        old, to = self.tab, opener if opener in others else others[-1]
        self.cdp.call("Target.closeTarget", {"targetId": old})
        self.tabs.pop(old, None)
        self._attach(to)
        return "closed that tab; " + self._after(set(self.tabs), None)

    def picture(self) -> bytes:
        import base64

        self.js(HIDE, True)
        try:
            shot = self.cdp.call("Page.captureScreenshot", {"format": "jpeg", "quality": 75}, self.session, timeout=25)
        finally:
            self.js(HIDE, False)
        return base64.b64decode(shot["data"])

    def link(self, i: int) -> str:
        return str(self.js(HREF, int(i)) or "")

    def show(self, text: str = "", x: float | None = None, y: float | None = None, press: bool = False) -> None:
        """The blue sign at the bottom of the page, and the pointer."""
        self.saying = text or self.saying
        try:
            self.js(SHOW, self.saying, x, y, press, timeout=5)
        except BrowserClosed:
            raise
        except BrowserError:
            pass

    def raise_window(self) -> None:
        """Put the window on top (the user has to do something in it) without taking the keyboard away from them."""
        if os.name != "nt" or HEADLESS:
            return
        try:
            import ctypes
            from ctypes import wintypes as wt

            pids = {p["id"] for p in self.cdp.call("SystemInfo.getProcessInfo")["processInfo"] if p["type"] == "browser"}
            u = ctypes.WinDLL("user32")

            @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
            def each(h, _):
                pid = wt.DWORD()
                u.GetWindowThreadProcessId(h, ctypes.byref(pid))
                if pid.value in pids and u.IsWindowVisible(h) and u.GetWindowTextLengthW(h):
                    if u.IsIconic(h):
                        u.ShowWindow(h, 4)
                    for place in (-1, -2):                       # topmost and back: on top now, not for ever
                        u.SetWindowPos(wt.HWND(h), wt.HWND(place), 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)
                    u.FlashWindow(h, True)
                return True
            u.EnumWindows(each, 0)
        except Exception:  # noqa: BLE001 - only a convenience
            pass


def as_text(page: dict) -> str:
    """What the page says, for the model that decides."""
    out = [f"TITLE: {page.get('title') or '(none)'}", f"ADDRESS: {page.get('url')}"]
    out += [f"NOTE: {n}" for n in page.get("news") or []]
    if page.get("captcha"):
        out.append("NOTE: the website asks to prove a human is here. Only the user may do that.")
    if page.get("pop"):
        out += ["--- a box is open on top of the page; deal with it first ---", *page["pop"], "--- the page behind it ---"]
    where = f"(this is {page.get('at', 0)}% to {page.get('to', 100)}% of the page" + ("; scroll up for more" if page.get("above") else "") + ("; scroll down for more" if page.get("below") else "") + ")"
    return "\n".join([*out, where, *(page.get("lines") or ["(the page is empty)"])])
