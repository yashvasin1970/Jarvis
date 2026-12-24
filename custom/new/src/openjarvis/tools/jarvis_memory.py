"""memory_map tool (2026-12-08, "i want a memory map"): Jarvis remembers, recalls and forgets things about
the user in the memory map (server/memory_map.py, data/memory-map.db), and can open the map on screen."""

from __future__ import annotations

import os
from typing import Any

from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult
from openjarvis.tools._stubs import BaseTool, ToolSpec


def _ok(text: str, success: bool = True) -> ToolResult:
    return ToolResult(tool_name="memory_map", content=text, success=success)


@ToolRegistry.register("memory_map")
class MemoryMapTool(BaseTool):
    tool_id = "memory_map"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="memory_map",
            description=(
                "Your long-term MEMORY MAP of the user: people they know, places, what they study, projects, goals, "
                "deadlines, devices, likes and facts, all connected. action 'remember' (kind, title, details, "
                "link_to) whenever the user says 'remember...' or tells you something lasting about themselves "
                "(a friend's name, their college, a goal, a device they bought, a preference) - title is a short "
                "name, details COMPLETE (every detail the user gave: names, dates, places, numbers, why). 'recall' (query) to look things up before answering personal questions "
                "('who is Ravi', 'what projects am I doing'). 'forget' (title) when asked to forget. 'link' (title, "
                "link_to, label) connects two memories. 'show' opens the map on the PC screen. 'summary' lists what "
                "you know. 'gather' fills the map from everywhere (all past chats, resume/certificate documents, "
                "Gmail, and exports the user drops in the Desktop folder JARVIS / Memory import: WhatsApp chats, "
                "Instagram, Facebook, LinkedIn, YouTube, Spotify, ChatGPT/Claude/Gemini) in the background. "
                "'imports' explains how to export from WhatsApp/Instagram/ChatGPT/Claude etc. and lists files "
                "waiting. Claude Code and Codex chats on this PC are read automatically (hourly); ChatGPT/Claude "
                "website chats need their data export - downloaded export zips are found in Downloads by "
                "themselves. Big histories are read in batches every 5 minutes until done. Jarvis cannot read "
                "WhatsApp or Instagram directly - the user exports them. Never store passwords, PINs, "
                "OTPs, card or account numbers."),
            parameters={"type": "object", "properties": {
                "action": {"type": "string", "enum": ["remember", "recall", "forget", "link", "show", "summary", "gather",
                                                      "imports"]},
                "kind": {"type": "string", "enum": ["person", "place", "study", "project", "goal", "deadline",
                                                    "device", "preference", "fact", "idea"]},
                "title": {"type": "string", "description": "Short name of the memory, e.g. 'Ravi (best friend)'."},
                "details": {"type": "string", "description": "Everything to remember about it, in full sentences."},
                "link_to": {"type": "string", "description": "Title of another memory it belongs with (optional)."},
                "label": {"type": "string", "description": "How they're connected, e.g. 'classmate', 'studies'."},
                "query": {"type": "string", "description": "What to look up (for recall)."}},
                "required": ["action"]},
            category="memory",
        )

    def execute(self, **params: Any) -> ToolResult:
        from openjarvis.server import memory_map as mm

        action = str(params.get("action") or "recall").lower()
        title = str(params.get("title") or "").strip()
        try:
            if action == "remember":
                if not title:
                    return _ok("Give a short title for the memory.", False)
                _, created = mm.upsert(params.get("kind") or "fact", title, params.get("details") or "", "chat",
                                       params.get("link_to") or None, params.get("label") or "")
                mm.write_summary()
                return _ok(("Remembered" if created else "Updated the memory") + f" '{title}' in the memory map.")
            if action == "forget":
                gone = mm.forget(title=title or str(params.get("query") or ""))
                mm.write_summary()
                return _ok(f"Forgot '{gone}'." if gone else "There is no memory with that title - use recall to "
                           "find its exact title first.", bool(gone))
            if action == "link":
                ok = mm.link_titles(title, str(params.get("link_to") or ""), params.get("label") or "")
                return _ok("Connected them on the map." if ok else "Both memories must exist (check titles with "
                           "recall).", ok)
            if action == "show":
                os.startfile("http://127.0.0.1:8000/memory-map")  # noqa: S606
                return _ok("The memory map is open on the PC screen.")
            if action == "gather":
                started = mm.start_gather()
                d = mm.ensure_import_dir()
                return _ok(("Started gathering memories from everywhere: all your past chats, your resume and "
                            "certificates, Gmail and any WhatsApp/Instagram/Facebook/LinkedIn/YouTube/Spotify/AI "
                            f"exports in {d}. It takes a few minutes; the memory map fills in as it goes." if started
                            else "I'm already gathering memories - it will finish in a few minutes."))
            if action == "imports":
                st = mm.import_status()
                waiting = st["waiting"]
                os.startfile(st["folder"])  # noqa: S606
                return _ok(f"Opened the drop folder {st['folder']} on the PC. "
                           + (f"Waiting to be read: {len(waiting)} item(s); I read them within 5 minutes. "
                              if waiting else "Nothing new is waiting in it. ")
                           + "How to export (tell the user the part they need): WhatsApp - open a chat > 3 dots > More "
                           "> Export chat > Without media, send it to yourself and put the .txt/.zip in the folder. "
                           "ChatGPT - chatgpt.com > Settings > Data controls > Export data, then just download the "
                           "emailed zip (found in Downloads automatically); saved memories: Settings > "
                           "Personalization > Manage memories, copy into a .txt in the folder. Claude - claude.ai > "
                           "Settings > Privacy > Export data, download the emailed zip. "
                           "Instagram/Facebook - Accounts Center > Your information and permissions > Download your "
                           "information > Some of your information (Messages, Personal information, Your topics, "
                           "Content) > Download to device, Format JSON, All time; put the .zip in the folder when the "
                           "email arrives. LinkedIn - Settings > Data privacy > Get a copy of your data. YouTube - "
                           "takeout.google.com, only YouTube. Spotify - Account > Privacy settings > Download your "
                           "data. Full steps are in the READ ME file in that folder.")
            if action == "summary":
                return _ok(mm.summary_text(3500))
            hits = mm.search(str(params.get("query") or title))
            if not hits:
                return _ok("Nothing about that in the memory map yet.")
            lines = []
            for h in hits:
                line = f"- [{mm.KINDS.get(h['kind'], h['kind'])}] {h['title']}"
                if h["details"]:
                    line += f": {h['details']}"
                if h["near"]:
                    line += f" | connected to: {', '.join(h['near'])}"
                lines.append(line)
            return _ok("\n".join(lines))
        except ValueError as exc:
            return _ok(str(exc), False)
