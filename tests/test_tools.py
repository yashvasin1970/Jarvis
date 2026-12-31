"""Single tools and the thinking around them. No internet and no AI model is needed: answers are made up."""
import http.client
import os
import shutil
import sqlite3
import stat
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from tests._kit import ready

ready()
from openjarvis.tools import jarvis_dev as dev  # noqa: E402
from openjarvis.tools import jarvis_terminal  # noqa: E402

WINDOWS = os.name == "nt"


class Folder(unittest.TestCase):
    """A made-up project in a temporary folder; nobody clicks Run unless the test says so."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.dir, onexc=lambda f, p, e: (os.chmod(p, stat.S_IWRITE), f(p)))
        self.asked, self.click = [], False
        for name, new in (("_guard", lambda p: p.resolve()), ("_quick", lambda *a, **k: self.answer), ("_ask", lambda *a, **k: self.answer),
                          ("_approved", lambda cmd, *a, **k: (self.asked.append(cmd), self.click)[1])):
            p = mock.patch.object(dev, name, new)
            p.start()
            self.addCleanup(p.stop)
        self.answer = "Update files"

    def put(self, rel, text):
        f = self.dir / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text, encoding="utf-8")
        return f


class Project(Folder):
    def do(self, action):
        return dev.DevProjectTool().execute(action=action, path=str(self.dir))

    def test_reports_failing_and_passing_tests(self):
        self.put("tests/__init__.py", "")
        self.put("tests/test_calc.py", "import unittest\nfrom calc import add\nclass T(unittest.TestCase):\n    def test(self):\n        self.assertEqual(add(2, 3), 5)\n")
        self.put("calc.py", "def add(a, b):\n    return a - b\n")
        self.assertIn("FAIL", self.do("test").content)
        self.put("calc.py", "def add(a, b):\n    return a  +  b\n")
        self.assertTrue(self.do("test").content.startswith("All tests pass"))

    def test_finds_syntax_errors(self):
        self.put("bad.py", "def x(:\n  pass\n")
        self.put("bad.json", "{a}")
        text = self.do("errors").content
        self.assertIn("bad.py, line 1", text)
        self.assertIn("bad.json", text)


class Private(unittest.TestCase):
    def test_stays_out_of_private_places(self):
        home = Path.home()
        for p in (dev.ROOT, dev.ROOT / "src", home, home / ".ssh", home / "AppData" / "Roaming" / "x", Path(r"C:\Windows\System32")):
            if WINDOWS or "Windows" not in str(p):
                with self.subTest(str(p)), self.assertRaises(PermissionError):
                    dev._guard(p)


class Git(Folder):
    def do(self, action, **k):
        return dev.DevGitTool().execute(action=action, folder=str(self.dir), **k)

    def test_save_branch_and_push(self):
        self.do("init")
        self.put("a.txt", "x")
        self.assertTrue(self.do("commit", message='first; $(x) & "q"').success)
        self.assertIn("first; $(x)", self.do("history").content)
        self.assertIn("login-page", self.do("new_branch", name="login page").content)
        self.assertFalse(self.do("new_branch", name="--orphan").success)
        bare = self.dir.parent / (self.dir.name + ".git")
        self.addCleanup(shutil.rmtree, bare, onexc=lambda f, p, e: (os.chmod(p, stat.S_IWRITE), f(p)))
        subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
        subprocess.run(["git", "-C", str(self.dir), "remote", "add", "origin", str(bare)], check=True)
        self.assertFalse(self.do("push").success, "pushing needs a click")
        self.click = True
        self.assertTrue(self.do("push").success)

    def test_never_saves_secrets(self):
        self.do("init")
        f = self.put(".env", "A=1")
        self.assertFalse(self.do("commit", message="m").success)
        f.unlink()
        self.put("k.py", "k = 's" + "k-" + "a" * 30 + "'")
        self.assertFalse(self.do("commit", message="m").success)


@unittest.skipUnless(WINDOWS, "Windows only")
class Terminal(Folder):
    def setUp(self):
        super().setUp()
        term = jarvis_terminal.Terminal(self.dir, dev._env, window=False)          # no window, and nobody is really asked
        self.addCleanup(term.stop)
        for name, new in (("_terminal", term), ("_asked", lambda cmd, *a, **k: (self.asked.append(cmd), 0 if self.click else 3)[1])):
            p = mock.patch.object(dev, name, new)
            p.start()
            self.addCleanup(p.stop)

    def do(self, command):
        return dev.DevTerminalTool().execute(command=command, why="test", folder=str(self.dir))

    def test_only_harmless_commands_skip_the_question(self):
        self.assertTrue(self.do("whoami").success)
        self.assertEqual(self.asked, [])
        for c in ("git status & del x", "dir > a.txt", "node -e 1", "git log --output=x", "where x | cmd", "pip list && x", "git status\ndel x", "git branch -D",
                  "npm install x"):
            with self.subTest(c):
                n = len(self.asked)
                self.assertFalse(self.do(c).success)
                self.assertEqual(len(self.asked), n + 1)

    def test_runs_after_a_click(self):
        self.click = True
        self.do("echo hi>made.txt")
        self.assertTrue((self.dir / "made.txt").exists())

    def test_risky_commands_are_marked(self):
        import command_confirm as cc
        for c in ("del /q x", "npm install y", "git push"):
            self.assertTrue(cc.warnings(c), c)
        self.assertFalse(cc.warnings("python main.py"))


class Database(Folder):
    def setUp(self):
        super().setUp()
        self.db = self.dir / "s.db"
        c = sqlite3.connect(self.db)
        c.execute("create table buy(name text, amount int)")
        c.executemany("insert into buy values(?,?)", [("Asha", 50), ("Ravi", 90)])
        c.commit()
        c.close()

    def do(self, **k):
        return dev.DevDatabaseTool().execute(**{"path": str(self.db), **k})

    def test_answers_a_question(self):
        self.answer = "```sql\nselect name from buy order by amount desc limit 1;\n```"
        self.assertIn("Ravi", self.do(question="who spent most").content)

    def test_can_only_read(self):
        for q in ("delete from buy", "drop table buy", "attach 'x.db' as y", "pragma journal_mode=wal", "update buy set amount=1"):
            with self.subTest(q):
                self.assertFalse(self.do(action="sql", sql=q).success)
        self.assertIn("2 rows", self.do().content)

    def test_csv_numbers_sort_as_numbers(self):
        f = self.put("m.csv", "Name;Marks\nA;9\nB;10\n")
        self.assertIn("| B |", self.do(path=str(f), action="sql", sql="select name from data order by marks desc limit 1").content)


class Website(Folder):
    def test_preview_server_only_shows_the_site(self):
        self.put("secret.txt", "s")
        self.put("site/index.html", "<h1>Shop</h1>")
        self.put("site/.env", "s")
        site = dev._serve(self.dir / "site")
        self.addCleanup(dev._sites.pop, str(self.dir / "site"), None)

        def code(path, host="127.0.0.1"):
            h = http.client.HTTPConnection("127.0.0.1", site.server_address[1], timeout=5)
            h.putrequest("GET", path, skip_host=True)
            h.putheader("Host", host)
            h.endheaders()
            return h.getresponse().status
        self.assertEqual(code("/"), 200)
        for path, host in (("/.env", "127.0.0.1"), ("/../secret.txt", "127.0.0.1"), ("/%2e%2e/secret.txt", "127.0.0.1"), ("/", "evil.example")):
            with self.subTest(path + " " + host):
                self.assertNotEqual(code(path, host), 200)

    def test_other_peoples_sites_are_refused(self):
        self.assertFalse(dev.DevWebsiteTool().execute(path="https://example.com").success)


class Models(unittest.TestCase):
    def test_silent_model_is_replaced_and_tested_in_the_background(self):
        import openjarvis.engine.multi as m
        calls, up, quiet = [], [False], "qwen/qwen4-35b-a3b"

        class Engine:
            def generate(self, msgs, model, **k):
                calls.append(model)
                if model == quiet and not up[0]:
                    time.sleep(2)
                    raise RuntimeError("silent")
                return {"content": "hi"}
        with mock.patch.object(m, "health_put", lambda *a: None), mock.patch.object(m, "health_get", lambda k: {}):
            x = m.MultiEngine.__new__(m.MultiEngine)
            x._engines, x._is_nim, x._engine_for = [], lambda q: True, lambda q: Engine()
            x.engine_key_for, x._backup_for = lambda q: "nim", lambda q, e: None
            x.generate([], model=quiet)
            self.assertEqual(calls, [quiet, x.NIM_BACKUP])
            x._nim_bad_until[quiet] = time.time() - 1
            t = time.time()
            x.generate([], model=quiet)
            self.assertLess(time.time() - t, 1.5, "nobody waits for a silent model twice")
            time.sleep(3)
            up[0], x._nim_bad_until[quiet] = True, time.time() - 1
            x.generate([], model=quiet)
            time.sleep(1.5)
            calls.clear()
            x.generate([], model=quiet)
            self.assertEqual(calls, [quiet], "used again once it answers")


class Chat(unittest.TestCase):
    def test_short_chats_are_sent_unchanged_and_long_ones_shortened(self):
        from openjarvis.server import chat_context as c
        from openjarvis.server.models import ChatMessage
        with tempfile.TemporaryDirectory() as t, mock.patch.object(c, "STORE", Path(t) / "s.json"):
            chat = [ChatMessage(role=("user", "assistant")[i % 2], content=f"message {i}") for i in range(31)]
            self.assertEqual(c.shorten(chat[:5], None), chat[:5])
            c.shorten(chat, lambda *a, **k: "They talked about numbers and counted up in order, one message at a time.")
            for _ in range(200):
                time.sleep(.05)
                if (Path(t) / "s.json").exists():
                    break
            time.sleep(.5)
            short = c.shorten(chat, lambda *a, **k: "x")
            self.assertLess(len(short), len(chat))
            self.assertIn("counted up", short[0].content)
            self.assertEqual(short[-1].content, "message 30")

    def test_answer_check_is_only_for_answers_that_matter(self):
        from openjarvis.server import answer_check as a
        self.assertFalse(a.worth_it("hi", "Hello!"))
        self.assertFalse(a.worth_it("what's the weather today", "It is sunny. " * 60))


if __name__ == "__main__":
    unittest.main()
