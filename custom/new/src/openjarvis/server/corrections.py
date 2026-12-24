"""Learn permanently from the user's corrections (2026-12-17).

The user picked "Learns from your corrections" ("1 3 4 5 6 2"). When a message corrects Jarvis or states a
changed fact ("no, my exam is on the 20th", "actually I use Linux now", "I don't like that app", "it's not X,
it's Y"), a background job compares it with what Jarvis already remembers - the memory map and the
automatically learned facts - and FIXES the old memory instead of adding a second, conflicting one:
  - memory-map items that the correction changes are updated in place (never deleted - the user's rule)
  - learned facts that the correction makes wrong are dropped, and the corrected fact is added
  - something new and lasting is added to the memory map
Logged to logs/corrections.log.
"""

from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[4]
LOG = ROOT / "logs" / "corrections.log"

CUE = re.compile(
    r"^\W*(no\b|nope|wrong|actually|correction|not quite|that'?s not|that is not|it'?s not|it is not|you'?re wrong|"
    r"you got (it|that) wrong|i (don'?t|do not|no longer|never) |i'?m not |i am not |my .{2,40} (is|are|was) (not|"
    r"actually|now|on|in|at)\b|i (now|moved|switched|changed|stopped|started)\b|remember that|from now on|"
    r"please remember|it'?s (actually|now)\b|it was\b.{0,30}\bnot\b)", re.I)

PROMPT = (
    "You keep an assistant's long-term memory about its user correct. The user just said something that may "
    "correct the assistant or state a changed, lasting fact about themselves. You get: the assistant's last "
    "reply, the user's message, related MEMORY ITEMS (id, kind, title, details) and LEARNED FACTS (index, text).\n"
    "Return JSON only:\n"
    '{"is_lasting_correction": true|false,\n'
    ' "update": [{"id": <memory item id>, "title": "...", "details": "..."}],   // items now wrong: corrected text\n'
    ' "add": [{"kind": "fact|preference|deadline|study|project|goal|person|place|device", "title": "...", '
    '"details": "..."}],                                                       // new lasting facts, if any\n'
    ' "drop_facts": [<index>, ...],                                            // learned facts now wrong\n'
    ' "fact": "<the corrected fact as one short sentence about the user, or empty>"}\n'
    "Only lasting facts about the user (dates, likes, studies, tools, people, plans). A correction of a one-off "
    "answer (e.g. a wrong calculation) is not lasting: is_lasting_correction false. Never store passwords, PINs, "
    "card or bank numbers. Keep titles short; put the full corrected detail in details.")


def _log(line: str) -> None:
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with LOG.open("a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + line + "\n")
    except OSError:
        pass


def maybe_learn(user_text: str, last_reply: str, memory_service: Any = None) -> bool:
    """Start the background fix-up when the message looks like a correction. True if started."""
    text = " ".join(str(user_text or "").split())
    if not text or len(text) > 600 or not CUE.search(text):
        return False
    threading.Thread(target=_learn, args=(text, str(last_reply or "")[:1500], memory_service),
                     daemon=True, name="correction").start()
    return True


def _learn(text: str, last_reply: str, svc: Any) -> None:
    from openjarvis.server import command_router as cr
    from openjarvis.server import memory_map as mm
    from openjarvis.server.self_care import _json_in

    try:
        items = mm.search(text + " " + last_reply[:300], limit=10)
        mem = "\n".join(f"- id {n['id']} [{n['kind']}] {n['title']}: {mm._clean(n.get('details') or '', 200)}"
                        for n in items) or "(none)"
        store = getattr(svc, "_store", None) if svc is not None else None
        facts = store.list() if store is not None else []
        words = {w for w in re.findall(r"[a-z0-9]{4,}", text.lower())}
        rel = [(i, f.text) for i, f in enumerate(facts) if words & set(re.findall(r"[a-z0-9]{4,}", f.text.lower()))]
        fl = "\n".join(f"- {i}: {t}" for i, t in rel[:25]) or "(none)"
        got = _json_in(cr._ask_llm(PROMPT, f"ASSISTANT'S LAST REPLY: {last_reply or '(none)'}\n\nUSER: {text}\n\n"
                                            f"MEMORY ITEMS:\n{mem}\n\nLEARNED FACTS:\n{fl}", max_tokens=3000)) or {}
        if not got.get("is_lasting_correction"):
            _log(f"not a lasting correction: {text[:100]!r}")
            return
        done = []
        ids = {n["id"]: n for n in items}
        for u in got.get("update") or []:
            try:
                n = ids.get(int(u.get("id")))
                if n and (u.get("title") or u.get("details")):
                    mm.update_node(n["id"], n["kind"], u.get("title") or n["title"], u.get("details") or n["details"])
                    done.append(f"updated #{n['id']} {u.get('title') or n['title']!r}")
            except (TypeError, ValueError):
                continue
        for a in got.get("add") or []:
            try:
                mm.upsert(a.get("kind", "fact"), a.get("title", ""), a.get("details", ""), "learned:correction")
                done.append(f"added {a.get('title')!r}")
            except (ValueError, AttributeError):
                continue
        drop = {int(i) for i in (got.get("drop_facts") or []) if str(i).lstrip("-").isdigit()}
        drop &= {i for i, _ in rel}
        if store is not None and (drop or got.get("fact")):
            try:
                from openjarvis.memory.store import _cross_process_lock
                with store._lock, _cross_process_lock(store._lock_path()):
                    store._sync_from_disk_locked()
                    gone = [store._facts[i].text for i in sorted(drop) if i < len(store._facts)]
                    store._facts = [f for f in store._facts if f.text not in gone]
                    store._flush()
                for g in gone:
                    done.append(f"dropped fact {g[:60]!r}")
            except Exception as exc:  # noqa: BLE001
                _log(f"couldn't drop old facts ({exc})")
            if got.get("fact"):
                try:
                    store.add(str(got["fact"])[:300], source="correction")
                    done.append(f"fact {str(got['fact'])[:60]!r}")
                except Exception:  # noqa: BLE001
                    pass
        if done:
            mm.write_summary()
        _log(f"{text[:100]!r} -> " + ("; ".join(done) or "nothing to change"))
    except Exception as exc:  # noqa: BLE001
        _log(f"failed for {text[:80]!r}: {exc}")
