"""Jarvis working on the user's screen (2026-12-31): what he may press, what he asks about, what he never does, and how he goes on
from one step to the next. No mouse, no keyboard, no AI model: the window, his hands and the answers are made up."""
import importlib.util
import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from tests._kit import ready

ROOT = ready()
if os.name != "nt":
    raise unittest.SkipTest("Windows only")
sys.path.insert(0, str(ROOT / "image-tools"))
_spec = importlib.util.spec_from_file_location("screen_operator", ROOT / "image-tools" / "screen_operator.py")
so = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(so)
import screen_reader as sr  # noqa: E402


def thing(n, kind, name, **more):
    t = sr.Thing(kind, name, (0, 0, 100, 20), object())
    t.id = n
    for k, v in more.items():
        setattr(t, k, v)
    return t


def screen(*things, title="Guest list", app="planner.exe", words=()):
    s = sr.Screen(7, title, app)
    s.things = {t.id: t for t in things}
    s.rows = [t.line() for t in things] + list(words)
    return s


MANY = [thing(n, 50004, f"box {n}") for n in range(20, 45)]


class Rules(unittest.TestCase):
    def rule(self, name, kind=50000, s=None, **k):
        return so.press_rule(name, s or screen(*MANY), kind, **k)

    def test_harmless(self):
        for name in ("Save", "Next", "Add guest", "Search", "Open", "Cancel", "File"):
            self.assertEqual(self.rule(name), "", name)

    def test_asks_first(self):
        for name in ("Send", "Post", "Submit request", "Publish", "Send invitations", "Share"):
            self.assertEqual(self.rule(name), "ask", name)
        self.assertEqual(self.rule("Finish it", claimed=True), "ask")

    def test_the_users_own(self):
        for name in ("Pay now", "Buy now", "Place order", "Delete all guests", "Install", "Uninstall", "Sign up"):
            self.assertEqual(self.rule(name), "never", name)

    def test_yes_belongs_to_its_question(self):
        s = screen(thing(1, 50000, "Yes"), thing(2, 50000, "No"), words=("Delete these 14 files for ever?",))
        self.assertEqual(self.rule("Yes", s=s), "never")

    def test_keys(self):
        s = screen(*MANY)
        self.assertEqual(so.key_rule("win+r", "planner.exe", s, None)[0], "no")
        self.assertEqual(so.key_rule("alt+f4", "planner.exe", s, None)[0], "no")
        self.assertEqual(so.key_rule("delete", "explorer.exe", s, None)[0], "no")
        self.assertEqual(so.key_rule("ctrl+s", "planner.exe", s, None)[0], "")
        self.assertEqual(so.key_rule("enter", "msedge.exe", s, thing(1, 50004, "Message"))[0], "ask")
        self.assertEqual(so.key_rule("enter", "msedge.exe", s, thing(1, 50004, "Search the web"))[0], "")
        self.assertEqual(so.key_rule("enter", "planner.exe", s, thing(1, 50000, "Pay now"))[0], "never")

    def test_reading_the_answer(self):
        self.assertEqual(so.parse('Sure! ```json\n{"say": "x", "do": [{"act": "click", "id": 3}]}```')["do"], [{"act": "click", "id": 3}])
        self.assertEqual(so.parse('{"act": "done", "text": "ok"}')["do"][0]["act"], "done")
        self.assertEqual(so.parse("no idea")["do"], [])

    def test_a_password_is_never_shown(self):
        t = thing(3, 50004, "Password", secret=True, value="hunter2")
        self.assertNotIn("hunter2", t.line())

    def test_did_it_work(self):
        self.assertTrue(so.worked('typed "Ravi" into the box "Name"'))
        self.assertFalse(so.worked('typed "Ravi" into the box "Name", but the box now says ""'))
        self.assertFalse(so.worked('click 12: there is no such number in the list'))


class Hands:
    def __init__(self):
        self.done = []

    def click(self, x, y, button="left", double=False):
        self.done.append(("click", x, y))

    def keys(self, combo):
        self.done.append(("key", combo))

    def type_text(self, text, stop=None):
        self.done.append(("type", text))


class Work(unittest.TestCase):
    """One step at a time, with made-up answers of the model."""

    def go(self, plans, s, yes=False, check='{"ok": true}', there=None):
        tmp = Path(tempfile.mkdtemp())
        world = SimpleNamespace(windows=lambda: [(7, s.title, s.app)], front=lambda: 7, extras=lambda h: (), activate=lambda h: True, covered=lambda h, p: False,
                                glance=lambda: None, open=lambda w: "Opened", every=lambda: [7])
        voice = SimpleNamespace(quiet=threading.Event(), say=lambda t: None, silence=lambda: None, wait=lambda n=0: None)
        op = so.Operator(None, {"task": "add Ravi"}, world, Hands(), voice)
        op.watch = SimpleNamespace(ok=True, took_over=threading.Event(), reason="", armed_at=0, close=lambda: None)
        n = iter(range(1, 999))
        op.reader = SimpleNamespace(place=lambda t: (t.id, t.id), value=lambda t: there, focused=lambda: None, options=lambda t, p=None: [("Class 8", 8), ("Class 9", 9)],
                                    pick=lambda t, o: self.picked.append(o) or True)
        self.picked, asked, answers = [], [], iter([json.dumps(p) for p in plans])

        def read(ocr=True):
            s.rows = [r for r in s.rows if not r.startswith("tick")] + [f"tick {next(n)}"]
            return s

        def think(prompt, hard=False, max_tokens=900):
            return check if "They say:" in prompt else next(answers)
        with mock.patch.multiple(so, think=think, log=lambda *a: None, OPERATOR_FLAG=tmp / "flag", OPERATOR_STOP=tmp / "stop", DATA=tmp, window_title=lambda h: s.title,
                                 blocked_reason=lambda h: None, is_jarvis_chat=lambda t: False), mock.patch.object(so.time, "sleep", lambda x: None), \
                mock.patch.object(op, "read", read), mock.patch.object(op, "question", lambda what, lines, room: asked.append(what) or yes):
            res = op.operate()
        return res, op.hands.done, asked

    def test_a_form(self):
        s = screen(thing(1, 50004, "Name"), thing(2, 50003, "Class"), thing(3, 50000, "Add guest"), *MANY)
        res, done, asked = self.go([{"say": "Filling it in.", "do": [{"act": "type", "id": 1, "text": "Ravi"}, {"act": "choose", "id": 2, "text": "class 9"}, {"act": "click", "id": 3}]},
                                    {"do": [{"act": "done", "text": "Ravi is on the list."}]}], s)
        self.assertEqual(res["status"], "done")
        self.assertEqual(done, [("click", 1, 1), ("type", "Ravi"), ("click", 3, 3)])
        self.assertEqual((self.picked, asked), ([9], []))

    def test_nothing_more_after_a_failed_step(self):
        s = screen(thing(1, 50003, "Class"), thing(3, 50000, "Add guest"), *MANY)
        res, done, _ = self.go([{"do": [{"act": "choose", "id": 1, "text": "Class 12"}, {"act": "click", "id": 3}]}, {"do": [{"act": "ask", "text": "Which class?"}]}], s)
        self.assertEqual((res["status"], done), ("needs_you", []))

    def test_send_only_with_a_yes(self):
        s = screen(thing(1, 50000, "Send"), *MANY)
        for yes, want, clicks in ((False, "handed_over", []), (True, "done", [("click", 1, 1)])):
            res, done, asked = self.go([{"do": [{"act": "click", "id": 1}]}, {"do": [{"act": "done", "text": "Sent."}]}], s, yes)
            self.assertEqual((res["status"], done, len(asked)), (want, clicks, 1))

    def test_paying_is_never_even_asked(self):
        s = screen(thing(1, 50000, "Pay now"), *MANY)
        res, done, asked = self.go([{"do": [{"act": "click", "id": 1}]}], s, True)
        self.assertEqual((res["status"], done, asked), ("handed_over", [], []))

    def test_the_users_own_text_is_never_wiped(self):
        area, end = thing(1, 50030, "Text editor"), {"do": [{"act": "done", "text": "It is there."}]}
        area.multi = True
        for old, extra, want in (("My notes", {}, [("key", "ctrl+end"), ("type", "\nHello")]), ("My notes\r", {}, [("key", "ctrl+end"), ("type", "Hello")]),
                                 ("My notes", {"replace": True}, [("key", "ctrl+a"), ("type", "Hello")]), ("My notes " * 60, {"replace": True}, [("key", "ctrl+end"), ("type", "\nHello")]),
                                 ("", {}, [("type", "Hello")])):
            _, done, _ = self.go([{"do": [{"act": "type", "id": 1, "text": "Hello", **extra}]}, end], screen(area, *MANY), there=old)
            self.assertEqual(done[1:], want, (old[:10], extra))

    def test_no_password(self):
        s = screen(thing(1, 50004, "Password", secret=True), *MANY)
        res, done, _ = self.go([{"do": [{"act": "type", "id": 1, "text": "tiger123"}]}], s)
        self.assertEqual((res["status"], done), ("needs_you", []))

    def test_a_wrong_done_is_sent_back_and_told(self):
        s = screen(thing(1, 50000, "Add guest"), *MANY)
        res, _, _ = self.go([{"do": [{"act": "click", "id": 1}]}] + [{"do": [{"act": "done", "text": "Added."}]}] * 4, s, check='{"ok": false, "missing": "the meal"}')
        self.assertEqual(res["status"], "done")
        self.assertIn("the meal", res["summary"])


if __name__ == "__main__":
    unittest.main()
