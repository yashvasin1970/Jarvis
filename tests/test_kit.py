"""The installer itself: every file is there, every script can be read, and each tool program really starts."""
import json
import os
import re
import subprocess
import sys
import tomllib
import unittest
from pathlib import Path

from tests._kit import APP, INSTALLER, KIT, ready

ROOT = ready()
WINDOWS = os.name == "nt"


def talk(script: Path) -> list[str]:
    """Start a tool program the way Jarvis does and ask for its list of tools."""
    lines = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05", "capabilities": {},
              "clientInfo": {"name": "test", "version": "1"}}},
             {"jsonrpc": "2.0", "method": "notifications/initialized"},
             {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}]
    r = subprocess.run([sys.executable, "-I", "-X", "utf8", str(script)], input="\n".join(map(json.dumps, lines)) + "\n", capture_output=True,
                       text=True, encoding="utf-8", timeout=60)
    for line in r.stdout.splitlines():
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if d.get("id") == 2:
            return [t["name"] for t in d["result"]["tools"]]
    raise AssertionError(f"{script.name} did not list its tools:\n{r.stderr[-1500:]}")


class Kit(unittest.TestCase):
    def test_python_files_are_valid(self):
        for f in [*INSTALLER.rglob("*.py"), *(ROOT / "src" / "src").rglob("*.py")]:
            with self.subTest(f.name):
                compile(f.read_bytes(), str(f), "exec", dont_inherit=True)

    def test_settings_template(self):
        text = (INSTALLER / "config-template.toml").read_text(encoding="utf-8")
        cfg = tomllib.loads(re.sub(r"\{\{J_\w+\}\}", '"x"', text).replace("{{PORT}}", "8000"))
        names = cfg["tools"]["enabled"].split(",")
        self.assertEqual(len(names), len(set(names)), "a tool is listed twice")
        self.assertNotIn("shell_exec", names, "a new install must not run commands without asking")

    def test_no_personal_files(self):
        bad = {"nvidia-api-key.txt", "google-account.txt", "jarvis-settings.txt", "credentials.toml", "memory.md", "user.md"}
        self.assertFalse([f for f in KIT.rglob("*") if f.name.lower() in bad])

    @unittest.skipUnless(WINDOWS, "Windows only")
    def test_powershell_scripts_can_be_read(self):
        for f in INSTALLER.rglob("*.ps1"):
            cmd = ("$e=$null; [void][Management.Automation.Language.Parser]::ParseFile($env:F,[ref]$null,[ref]$e); "
                   "$e | % { $_.ToString() }; exit $e.Count")
            r = subprocess.run(["powershell", "-NoProfile", "-Command", cmd], env={**os.environ, "F": str(f)}, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, f"{f.name}: {r.stdout}")

    @unittest.skipUnless(WINDOWS, "Windows only")
    def test_pc_tools_start(self):
        names = talk(ROOT / "pc-tools" / "pc_tools_server.py")
        self.assertIn("weather_forecast", names)
        self.assertGreater(len(names), 20)

    @unittest.skipUnless(WINDOWS, "Windows only")
    def test_windows_that_ask_first_load(self):
        for name in ("command_confirm", "change_confirm", "plan_confirm", "whatsapp_confirm"):
            code = f"import sys; sys.path.insert(0, r'{ROOT / 'pc-tools'}'); import {name}"
            r = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, timeout=60)
            self.assertEqual(r.returncode, 0, f"{name}: {r.stderr[-800:]}")

    def test_app_files_are_complete(self):
        """Every helper file that the code names is really in the installer."""
        need = set()
        for f in [*APP.rglob("*.py"), *(ROOT / "src" / "src" / "openjarvis" / "tools").glob("jarvis_*.py")]:
            need |= set(re.findall(r'"(pc-tools|image-tools|voice-popup)" / "([\w-]+\.(?:py|ps1))"', f.read_text(encoding="utf-8")))
        missing = [f"{d}/{n}" for d, n in need if not (APP / d / n).exists()]
        self.assertFalse(missing, f"left out of the installer: {missing}")
