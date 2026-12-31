"""Jarvis's own terminal (2026-12-31): which commands need a click, the folder that stays, long programs, Stop. Nothing is asked and no
window opens here; the commands are real but harmless."""
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from tests._kit import ready

ready()
from openjarvis.tools import jarvis_dev as dev  # noqa: E402
from openjarvis.tools import jarvis_terminal as jt  # noqa: E402

PY = f'"{sys.executable}"'


class Rules(unittest.TestCase):
    def setUp(self):
        self.dir = Path(r"C:\Users\me\Desktop\Jarvis code" if os.name == "nt" else "/home/me/code")
        self.job = (str(self.dir), time.time() + 60)

    def asks(self, command, job=True, folder=None):
        return jt.needs_click(command, folder or self.dir, self.job if job else None)

    def test_only_looking_runs_at_once(self):
        for c in ("dir", "git status", "python --version", "npm ls --depth=0", "git log --oneline -5"):
            self.assertFalse(self.asks(c, job=False), c)
        for c in ("python app.py", "npm test", "dir & del x", "git status && npm i", "type .env"):
            self.assertTrue(self.asks(c, job=False), c)

    def test_a_whole_job(self):
        for c in ("python app.py", "npm test", "node build.js", "mkdir site", "git add -A", 'git commit -m "first version"', "python -m unittest"):
            self.assertFalse(self.asks(c), c)

    def test_even_then_some_need_a_click(self):
        for c in ("del *.py", "rmdir /s /q site", "npm install left-pad", "pip install requests", "npx thing", "git push", "git reset --hard", "curl http://x.y",
                  "reg add HKCU\\x", "shutdown /s", "taskkill /im x", "python ..\\other.py", "copy a.txt C:\\Users\\me\\Documents", "type %APPDATA%\\x",
                  "powershell -enc SQBFAFgAIAAoAE4AZQB3AC0A", "start-process x", "git clone https://github.com/a/b", "echo $env:USERNAME", "type .env", "type \\\\server\\x"):
            self.assertTrue(self.asks(c), c)

    def test_only_in_that_folder_and_only_for_a_while(self):
        self.assertFalse(self.asks("npm test", folder=self.dir / "site"))
        self.assertTrue(self.asks("npm test", folder=self.dir.parent))
        self.assertTrue(self.asks("npm test", folder=self.dir.parent / (self.dir.name + " 2")))
        self.assertTrue(jt.needs_click("npm test", self.dir, (str(self.dir), time.time() - 1)))

    @unittest.skipUnless(os.name == "nt", "Windows paths")
    def test_its_own_full_path_is_fine(self):
        self.assertFalse(jt.outside(f'python "{self.dir}\\a.py"', self.dir))
        self.assertTrue(jt.outside(f'python "{self.dir}\\..\\a.py"', self.dir))

    def test_cd(self):
        self.assertEqual(jt.split_cd("cd site && npm test"), ("site", "npm test"))
        self.assertEqual(jt.split_cd('cd /d "my site"'), ("my site", ""))
        self.assertEqual(jt.split_cd("npm test"), ("", "npm test"))


class Hints(unittest.TestCase):
    def test_which_place(self):
        for q in ("take over my screen and add a guest", "use my computer to rename the album", "fill in this form for me", "do this on my screen for me"):
            self.assertIn("take_over_screen", jt.hint(q), q)
        for q in ("open your terminal and run the tests", "run npm install in the quiz folder", "run the command ipconfig"):
            self.assertIn("dev_terminal", jt.hint(q), q)
        for q in ("what is a terminal?", "how do I use my computer to edit videos", "good morning", "complete my homework for me", "what is on my screen", "what does npm install do"):
            self.assertEqual(jt.hint(q), "", q)


class Work(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.term = jt.Terminal(self.dir, dev._env, lambda t: dev.SECRET_TEXT.sub("***", t), window=False)
        self.addCleanup(self.term.stop)
        self.clicks, self.answer = [], 3

        def asked(command, folder, why, *a, also="", **k):
            self.clicks.append((command, also))
            return self.answer
        for name, value in {"_terminal": self.term, "_asked": asked, "_log": lambda line: None, "_guard": lambda p: Path(p).resolve(), "_code_home": lambda: self.dir}.items():
            p = mock.patch.object(dev, name, value)
            p.start()
            self.addCleanup(p.stop)
        (self.dir / "hi.py").write_text("print('hello from the terminal')")
        (self.dir / "slow.py").write_text("import time\nprint('started')\ntime.sleep(60)")
        (self.dir / "bad.py").write_text("print('nvapi-' + 'a' * 30)\nraise SystemExit(3)")

    def do(self, **p):
        return dev.DevTerminalTool().execute(**p)

    def test_no_click_no_command(self):
        r = self.do(action="run", command=f"{PY} hi.py", why="test")
        self.assertFalse(r.success)
        self.assertEqual(self.term.commands, [])

    def test_one_command_and_a_whole_job(self):
        self.answer = 0
        r = self.do(action="run", command=f"{PY} hi.py", why="test")
        self.assertTrue(r.success, r.content)
        self.assertIn("hello from the terminal", r.content)
        self.assertIsNone(self.term.allowed)
        self.term.allowed = (str(self.dir), time.time() + 60)
        self.clicks.clear()
        self.do(action="run", command="echo again")
        self.assertEqual(self.clicks, [])
        self.do(action="run", command="del nothing.txt")
        self.assertEqual(self.clicks, [("del nothing.txt", "")])                  # never offered for a whole job
        self.term.stop()
        self.assertIsNone(self.term.allowed)

    def test_the_folder_stays(self):
        (self.dir / "site").mkdir()
        self.assertIn("Now in", self.do(action="run", command="cd site").content)
        self.assertEqual(self.term.folder.name, "site")
        self.assertFalse(self.do(action="run", command="cd nowhere").success)
        self.assertEqual(self.term.folder.name, "site")

    def test_error_and_keys(self):
        self.answer = 0
        r = self.do(action="run", command=f"{PY} bad.py")
        self.assertFalse(r.success)
        self.assertIn("exit code 3", r.content)
        self.assertNotIn("nvapi-", r.content)

    def test_a_long_program_goes_on_and_can_be_stopped(self):
        self.answer = 0
        t0 = time.time()
        r = self.do(action="run", command=f"{PY} slow.py", seconds=4)
        self.assertIn("still running", r.content)
        self.assertIn("started", r.content)
        self.assertIn("two", self.do(action="run", command="echo two").content)
        self.assertIn("Stopped", self.do(action="stop").content)
        self.assertEqual(self.term.running(), [])
        self.assertLess(time.time() - t0, 40)


if __name__ == "__main__":
    unittest.main()
