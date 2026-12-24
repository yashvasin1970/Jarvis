"""Skills, like Claude's: saved know-how Jarvis loads when a request matches.

2026-12-15, the user: "add skills like claude".

A skill is a folder in OpenJarvis\\skills\\<name>\\ with a SKILL.md file - the same format as Claude's skills:
    ---
    name: study-notes
    description: When to use it (Jarvis reads this to decide)
    ---
    The instructions Jarvis follows when the skill is used.
Other text files in the folder (examples, templates, reference notes) can be read with action "read".
Script files in a skill are never run (Jarvis has no shell; that stays off).

Claude skills can be dropped in as they are (a folder or a .zip with SKILL.md), or imported with action "import".
Skills switched off are listed in data/skills-off.json. The page /skills shows them all.
"""
from __future__ import annotations

import json
import logging
import re
import shutil
import time
import zipfile
from pathlib import Path
from typing import Any

from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult
from openjarvis.tools._stubs import BaseTool, ToolSpec

log = logging.getLogger("openjarvis")

ROOT = Path.home() / "OpenJarvis"
SKILLS = ROOT / "skills"
REMOVED = ROOT / "skills-removed"
OFF = ROOT / "data" / "skills-off.json"
TEXT_EXT = {".md", ".txt", ".json", ".csv", ".yaml", ".yml", ".html", ".xml", ".toml", ".ini", ".py", ".js", ".ps1"}
MAX_READ = 20000

MAKE_PROMPT = (
    "You write a 'skill' for a personal assistant called Jarvis: a short instruction file he follows whenever a "
    "matching request comes in. Use the user's description below. Reply with the file only, in exactly this form:\n"
    "---\nname: <short-lowercase-name-with-dashes>\ndescription: <one or two sentences: what it does and WHEN to use "
    "it, with the words a user would say>\n---\n# <Title>\n\n<Clear step-by-step instructions, the format of the "
    "answer, tone, and what to avoid. Use bullet points. At most 400 words.>")


def _ok(text: str, success: bool = True) -> ToolResult:
    return ToolResult(tool_name="use_skill", content=text, success=success)


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:50] or "skill"


def parse(md: str) -> tuple[dict, str]:
    """(front matter, body) of a SKILL.md."""
    meta: dict = {}
    body = md
    m = re.match(r"^﻿?---\s*\n(.*?)\n---\s*\n?(.*)$", md, re.S)
    if m:
        body = m.group(2)
        key = None
        for line in m.group(1).splitlines():
            kv = re.match(r"^([A-Za-z_-]+):\s*(.*)$", line)
            if kv:
                key = kv.group(1).lower()
                meta[key] = kv.group(2).strip().strip('"').strip("'")
            elif key and line.startswith((" ", "\t")):            # folded multi-line value
                meta[key] = (meta[key] + " " + line.strip()).strip()
        for k in ("description",):
            if meta.get(k) in (">", "|", ">-", "|-"):
                meta[k] = ""
    return meta, body.strip()


def _off() -> set[str]:
    try:
        return set(json.loads(OFF.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return set()


def _set_off(names: set[str]) -> None:
    OFF.parent.mkdir(parents=True, exist_ok=True)
    OFF.write_text(json.dumps(sorted(names)), encoding="utf-8")


def all_skills() -> list[dict]:
    """Every skill: {name, folder, description, on, files}."""
    SKILLS.mkdir(parents=True, exist_ok=True)
    off = _off()
    out = []
    for f in sorted(SKILLS.glob("*/SKILL.md")) + sorted(SKILLS.glob("*/skill.md")):
        try:
            meta, body = parse(f.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            continue
        name = meta.get("name") or f.parent.name
        if any(s["folder"] == f.parent.name for s in out):
            continue
        files = sorted(str(p.relative_to(f.parent)).replace("\\", "/") for p in f.parent.rglob("*")
                       if p.is_file() and p.name.lower() != "skill.md")[:40]
        out.append({"name": name, "folder": f.parent.name, "description": meta.get("description", "")[:600],
                    "on": f.parent.name not in off and name not in off, "files": files,
                    "updated": time.strftime("%Y-%m-%d", time.localtime(f.stat().st_mtime))})
    return out


def find(name: str) -> dict | None:
    key = _slug(name)
    skills = all_skills()
    for s in skills:
        if _slug(s["name"]) == key or _slug(s["folder"]) == key:
            return s
    for s in skills:                                   # loose match: "notes" -> "study-notes"
        if key and (key in _slug(s["name"]) or key in _slug(s["folder"])):
            return s
    return None


def read_skill(s: dict) -> str:
    md = (SKILLS / s["folder"] / "SKILL.md")
    if not md.exists():
        md = SKILLS / s["folder"] / "skill.md"
    return md.read_text(encoding="utf-8", errors="replace")


def save_skill(text: str, old_folder: str = "") -> dict:
    """Write a SKILL.md (from the page or from make). Returns the skill."""
    meta, body = parse(text)
    if not meta.get("name") or not meta.get("description"):
        raise ValueError("A skill needs a name and a description at the top (between --- lines).")
    if not body:
        raise ValueError("A skill needs instructions under the --- lines.")
    folder = old_folder or _slug(meta["name"])
    d = SKILLS / folder
    d.mkdir(parents=True, exist_ok=True)
    (d / "SKILL.md").write_text(text.strip() + "\n", encoding="utf-8")
    return find(folder) or {"name": meta["name"], "folder": folder}


def remove_skill(s: dict) -> str:
    REMOVED.mkdir(parents=True, exist_ok=True)
    dest = REMOVED / f"{s['folder']}-{time.strftime('%Y%m%d-%H%M%S')}"
    shutil.move(str(SKILLS / s["folder"]), str(dest))
    return str(dest)


def set_on(s: dict, on: bool) -> None:
    off = _off() - {s["name"], s["folder"]}
    if not on:
        off.add(s["folder"])
    _set_off(off)


def import_skill(path: str) -> list[str]:
    """Bring in Claude-style skills from a folder or a .zip (each folder that has a SKILL.md)."""
    p = Path(path.strip().strip('"'))
    if not p.exists():
        raise ValueError(f"I can't find {p}.")
    added = []
    tmp = None
    try:
        if p.is_file() and p.suffix.lower() in (".zip", ".skill"):
            tmp = ROOT / "data" / f"skill-import-{time.time():.0f}"
            with zipfile.ZipFile(p) as z:
                for info in z.infolist():                     # no absolute paths or ../ in the zip
                    target = (tmp / info.filename).resolve()
                    if not str(target).startswith(str(tmp.resolve())):
                        raise ValueError("That zip has unsafe file paths, so I didn't open it.")
                z.extractall(tmp)
            p = tmp
        if not p.is_dir():
            raise ValueError("Give me a skill folder or a .zip file.")
        for md in list(p.glob("SKILL.md")) + list(p.rglob("*/SKILL.md")):
            src = md.parent
            meta, _ = parse(md.read_text(encoding="utf-8", errors="replace"))
            folder = _slug(meta.get("name") or src.name)
            dest = SKILLS / folder
            if dest.exists():
                remove_skill({"folder": folder})              # keep the old copy in skills-removed
            shutil.copytree(src, dest)
            added.append(meta.get("name") or folder)
    finally:
        if tmp is not None:
            shutil.rmtree(tmp, ignore_errors=True)
    if not added:
        raise ValueError("I didn't find any SKILL.md file there.")
    return added


def make_skill(what: str) -> dict:
    from openjarvis.tools import jarvis_create as jc

    text = jc._llm(MAKE_PROMPT, what, max_tokens=1500).strip()
    text = re.sub(r"^```[a-z]*\n|\n```$", "", text).strip()
    if not text.startswith("---"):
        text = f"---\nname: {_slug(what)[:40]}\ndescription: {what[:200]}\n---\n{text}"
    return save_skill(text)


def skill_list_text() -> str:
    on = [s for s in all_skills() if s["on"]]
    if not on:
        return "(no skills yet)"
    return "\n".join(f"- {s['name']}: {s['description'][:220]}" for s in on[:40])


@ToolRegistry.register("use_skill")
class UseSkillTool(BaseTool):
    tool_id = "use_skill"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="use_skill",
            description=(
                "Skills are saved know-how (like Claude's skills). BEFORE answering, if the request matches a skill "
                "below, call use_skill(action='use', name=...) and follow its instructions exactly.\n"
                f"Skills:\n{skill_list_text()}\n"
                "Other actions: 'list' (show skills), 'make' (the user asks to create/teach a new skill: put what it "
                "should do in 'what'), 'read' (a file inside a skill), 'on'/'off', 'remove', 'import' (a Claude "
                "skill folder or .zip at 'path'), 'page' (open the Skills page)."),
            parameters={"type": "object", "properties": {
                "action": {"type": "string", "enum": ["use", "list", "make", "read", "on", "off", "remove", "import",
                                                      "page"]},
                "name": {"type": "string", "description": "the skill's name"},
                "what": {"type": "string", "description": "for make: what the new skill should do, in detail"},
                "file": {"type": "string", "description": "for read: file inside the skill folder"},
                "path": {"type": "string", "description": "for import: folder or .zip"}},
                "required": ["action"]},
            category="system",
        )

    def execute(self, **params: Any) -> ToolResult:
        action = str(params.get("action") or "list").lower()
        name = str(params.get("name") or "").strip()
        try:
            if action == "list":
                skills = all_skills()
                if not skills:
                    return _ok("There are no skills yet. Say 'make a skill that ...' or open the Skills page.")
                return _ok("Skills:\n" + "\n".join(
                    f"- {s['name']}{'' if s['on'] else ' (off)'}: {s['description'][:160]}" for s in skills))
            if action == "page":
                import webbrowser
                webbrowser.open("http://127.0.0.1:8000/skills")
                return _ok("Opened the Skills page.")
            if action == "make":
                what = str(params.get("what") or name).strip()
                if len(what) < 8:
                    return _ok("Tell me what the skill should do (when to use it and how).", False)
                s = make_skill(what)
                return _ok(f"New skill saved: '{s['name']}'. {s.get('description', '')}\nI'll use it from now on "
                           "whenever a request matches. You can change it on the Skills page.")
            if action == "import":
                added = import_skill(str(params.get("path") or ""))
                return _ok(f"Imported {len(added)} skill(s): {', '.join(added)}.")
            s = find(name) if name else None
            if not s:
                return _ok(f"I don't have a skill called '{name}'. Skills: "
                           + (", ".join(x["name"] for x in all_skills()) or "none"), False)
            if action in ("on", "off"):
                set_on(s, action == "on")
                return _ok(f"Skill '{s['name']}' is now {action}.")
            if action == "remove":
                remove_skill(s)
                return _ok(f"Removed the skill '{s['name']}' (a copy is kept in the skills-removed folder).")
            if action == "read":
                rel = str(params.get("file") or "").replace("\\", "/").lstrip("/")
                target = (SKILLS / s["folder"] / rel).resolve()
                if not str(target).startswith(str((SKILLS / s["folder"]).resolve())) or not target.is_file():
                    return _ok(f"No file '{rel}' in that skill. Files: {', '.join(s['files']) or 'none'}", False)
                if target.suffix.lower() not in TEXT_EXT:
                    return _ok("That file isn't text, so I can't read it.", False)
                return _ok(target.read_text(encoding="utf-8", errors="replace")[:MAX_READ])
            # use
            if not s["on"]:
                return _ok(f"The skill '{s['name']}' is switched off. Answer normally.", False)
            _, body = parse(read_skill(s))
            files = (f"\n\nFiles in this skill (read one with action='read', file=...): {', '.join(s['files'])}. "
                     "Scripts are never run." if s["files"] else "")
            return _ok(f"SKILL '{s['name']}' - follow these instructions for this request:\n\n{body[:MAX_READ]}{files}")
        except ValueError as exc:
            return _ok(str(exc), False)
        except Exception as exc:  # noqa: BLE001
            log.warning("use_skill failed", exc_info=True)
            return _ok(f"The skill action failed: {exc}", False)
