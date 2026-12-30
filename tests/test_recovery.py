"""Undoing an update: the old version, its settings and nothing else."""
import importlib.util
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from tests._kit import APP, INSTALLER, ready


@unittest.skipUnless(os.name == "nt", "Windows only")
class Recovery(unittest.TestCase):
    def run_it(self, action, root, home):
        return subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(APP / "restore-previous.ps1"), action, "-Root", str(root),
                               "-JarvisHome", str(home), "-FilesOnly"], capture_output=True, text=True, timeout=120)

    def test_save_break_restore(self):
        with tempfile.TemporaryDirectory() as t:
            root, home = Path(t) / "Open Jarvis", Path(t) / "home"

            def put(rel, text, base=root):
                (base / rel).parent.mkdir(parents=True, exist_ok=True)
                (base / rel).write_text(text)

            def get(rel, base=root):
                return (base / rel).read_text() if (base / rel).exists() else None
            self.assertEqual(self.run_it("restore", root if root.mkdir(parents=True) else root, home).returncode, 2, "nothing saved: nothing to restore")
            for rel in ("src/pyproject.toml", "src/src/a.py", "src/.venv/Scripts/python.exe", "pc-tools/tool.py", "start-jarvis.ps1", "version.txt", "data/chats.json",
                        "NVIDIA-API-KEY.txt"):
                put(rel, "old")
            put("config.toml", "old", home)
            r = self.run_it("save", root, home)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertFalse((root / "previous-version" / "src" / ".venv").exists(), "packages are not copied")
            self.assertFalse(list((root / "previous-version").rglob("NVIDIA-API-KEY.txt")), "the key is never copied")
            for rel in ("src/src/a.py", "src/src/new.py", "src/.venv/Scripts/python.exe", "pc-tools/tool.py", "start-jarvis.ps1", "version.txt", "data/chats.json",
                        "update-in-progress.txt"):
                put(rel, "new")
            put("config.toml", "new", home)
            r = self.run_it("restore", root, home)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            for rel in ("src/src/a.py", "pc-tools/tool.py", "start-jarvis.ps1", "version.txt", "NVIDIA-API-KEY.txt"):
                self.assertEqual(get(rel), "old", rel)
            self.assertEqual(get("config.toml", home), "old")
            self.assertIsNone(get("src/src/new.py"), "files of the bad version are gone")
            self.assertIsNone(get("update-in-progress.txt"))
            self.assertEqual(get("data/chats.json"), "new", "chats made since stay")
            self.assertEqual(get("src/.venv/Scripts/python.exe"), "new", "packages stay")

    def test_failed_update_in_the_installer_brings_the_old_version_back(self):
        """Runs the installer's own copy-first and failure steps, with an error in between."""
        text = (INSTALLER / "install.ps1").read_text(encoding="ascii")
        fail = text[text.index("function Fail("):text.index("function Ask(")]
        first = text[text.index("$Src = Join-Path $Root 'src'"):text.index("Expand-Zip (Join-Path $Kit 'source")]
        trap = next(x for x in text.splitlines() if x.startswith("trap {"))
        with tempfile.TemporaryDirectory() as t:
            root = Path(t) / "Open Jarvis"
            for rel in ("src/pyproject.toml", "src/a.py", "src/uv.lock", "src/.venv/Scripts/python.exe"):
                (root / rel).parent.mkdir(parents=True, exist_ok=True)
                (root / rel).write_text("old")
            script = Path(t) / "update.ps1"
            script.write_text(f"$ErrorActionPreference='Stop'\n$Kit='{INSTALLER}'\n$Root='{root}'\n$JarvisHome='{t}'\n$Log='x'\n$script:Updating=$false\n{trap}\n"
                              "function Say($text, $color) { $text }\nfunction Stop-ExistingJarvis {}\n" + fail + first +
                              "\n'new' | Out-File (Join-Path $Src 'a.py') -Encoding ascii\nthrow 'the update broke'\n")
            r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)], capture_output=True, text=True, timeout=120)
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            self.assertIn("the update broke", r.stdout)
            self.assertIn("previous version of Jarvis is back", r.stdout)
            self.assertEqual((root / "src" / "a.py").read_text(), "old")
            self.assertFalse((root / "update-in-progress.txt").exists())

    def test_half_finished_copy_is_not_used(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            (root / "previous-version" / "src").mkdir(parents=True)
            self.assertEqual(self.run_it("restore", root, root).returncode, 2)


@unittest.skipUnless(os.name == "nt", "Windows only")
class OldNumber(unittest.TestCase):
    """After a reboot Windows gives the server's old process number to another program; Jarvis must start all the same."""

    def test_only_the_server_itself_counts(self):
        # the one file by itself: the whole command line would need packages that the tests do not install
        spec = importlib.util.spec_from_file_location("daemon_cmd", ready() / "src" / "src" / "openjarvis" / "cli" / "daemon_cmd.py")
        daemon_cmd = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(daemon_cmd)

        with tempfile.TemporaryDirectory() as t, mock.patch.object(daemon_cmd, "_PID_FILE", Path(t) / "server.pid"):
            daemon_cmd._PID_FILE.write_text(str(os.getpid()))
            self.assertTrue(daemon_cmd._registered_pid_alive(os.getpid()))              # running, and it wrote the note itself
            with mock.patch.object(daemon_cmd, "_windows_image_name", return_value=None):
                self.assertFalse(daemon_cmd._registered_pid_alive(os.getpid()))         # a Windows service: its name is kept secret
            old = time.time() - 86400
            os.utime(daemon_cmd._PID_FILE, (old, old))
            self.assertFalse(daemon_cmd._registered_pid_alive(os.getpid()))             # another Python, started after the note
