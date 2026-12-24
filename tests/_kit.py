"""Unpacks the Jarvis source from the installer into .build, so the tests run on exactly what people install."""
import shutil
import sys
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
KIT = REPO / "Jarvis for GitHub"
INSTALLER = KIT / "installer"
APP = INSTALLER / "app"
ROOT = REPO / ".build" / "OpenJarvis"
SRC = ROOT / "src" / "src"
ZIP = INSTALLER / "source" / "jarvis-source.zip"


def ready() -> Path:
    stamp = ROOT / "stamp.txt"
    want = f"{ZIP.stat().st_size}-{int(ZIP.stat().st_mtime)}"
    if not stamp.exists() or stamp.read_text() != want:
        shutil.rmtree(ROOT, ignore_errors=True)
        for d in ("src", "logs", "data"):
            (ROOT / d).mkdir(parents=True)
        with zipfile.ZipFile(ZIP) as z:
            z.extractall(ROOT / "src")
        shutil.copytree(APP, ROOT, dirs_exist_ok=True)
        stamp.write_text(want)
    for p in (str(SRC), str(ROOT / "pc-tools")):
        if p not in sys.path:
            sys.path.insert(0, p)
    return ROOT
