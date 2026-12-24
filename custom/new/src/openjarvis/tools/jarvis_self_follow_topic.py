"""Follow Topic Tool — track evolving topics with persistent markdown notebooks."""

from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult
from openjarvis.tools._stubs import BaseTool, ToolSpec


# Topic notebook directory
TOPICS_DIR = Path("OpenJarvis/data/topics")
TOPICS_DIR.mkdir(parents=True, exist_ok=True)

# Search angles for comprehensive updates
SEARCH_ANGLES = [
    "latest news and announcements",
    "financial performance and funding",
    "product launches and updates",
    "key people and leadership changes",
    "competitive landscape and market position",
]


def _sanitize_topic_name(name: str) -> str:
    """Convert topic name to safe filename."""
    return "".join(c if c.isalnum() or c in "-_" else "_" for c in name.strip().lower())


def _notebook_path(topic: str) -> Path:
    """Get the notebook file path for a topic."""
    return TOPICS_DIR / f"{_sanitize_topic_name(topic)}.md"


def _load_notebook(topic: str) -> Optional[str]:
    """Load notebook content if it exists."""
    path = _notebook_path(topic)
    if path.exists():
        return path.read_text(encoding="utf-8")
    return None


def _save_notebook(topic: str, content: str) -> None:
    """Save notebook content."""
    path = _notebook_path(topic)
    path.write_text(content, encoding="utf-8")


def _list_topics() -> List[str]:
    """List all tracked topics."""
    topics = []
    for f in TOPICS_DIR.glob("*.md"):
        # Convert filename back to readable topic name
        name = f.stem.replace("_", " ").title()
        topics.append(name)
    return sorted(topics)


def _create_initial_notebook(topic: str) -> str:
    """Create a new notebook with template structure."""
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    return f"""# {topic}

> **Topic Tracking Notebook**  
> Created: {now}  
> Last Updated: {now}

## 📸 Current Picture
*Brief overview of the current state of this topic.*

## 📅 Timeline
| Date | Event | Source |
|------|-------|--------|
| {now} | Topic tracking started | — |

## 🔢 Key Numbers
| Metric | Value | Date | Source |
|--------|-------|------|--------|

## 🔗 Source Links
| Date | Title | URL | Type |
|------|-------|-----|------|

## 📝 Notes
*Additional observations and context.*
"""


def _merge_update_into_notebook(existing: str, topic: str, search_results: List[Dict], angle: str) -> str:
    """Use AI to merge new findings into the notebook. This is a simplified version - in production would call LLM."""
    # For now, we'll append new findings in a structured way
    # A real implementation would call an LLM to intelligently merge
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    
    new_entries = []
    for result in search_results[:5]:  # Limit to top 5 per angle
        title = result.get("title", "Untitled")
        url = result.get("url", "")
        snippet = result.get("snippet", "")[:300]
        if url:
            new_entries.append(f"| {now} | {title} | {url} | {angle} |")
    
    if not new_entries:
        return existing
    
    # Insert into Source Links table
    lines = existing.split("\n")
    source_links_idx = -1
    for i, line in enumerate(lines):
        if line.strip().startswith("## 🔗 Source Links"):
            source_links_idx = i
            break
    
    if source_links_idx >= 0:
        # Find the table header and add after it
        for i in range(source_links_idx, len(lines)):
            if lines[i].strip().startswith("| Date"):
                # Found header, next line should be separator
                insert_idx = i + 2
                for entry in new_entries:
                    lines.insert(insert_idx, entry)
                    insert_idx += 1
                break
    
    # Also update "Last Updated" timestamp
    for i, line in enumerate(lines):
        if "**Last Updated:**" in line:
            lines[i] = f"> Last Updated: {now}"
            break
    
    return "\n".join(lines)


def _background_update(topic: str, tool_executor: Any) -> None:
    """Run topic update in background thread."""
    try:
        existing = _load_notebook(topic)
        if not existing:
            return
        
        all_results = []
        for angle in SEARCH_ANGLES:
            query = f"{topic} {angle} 2024 2025"
            try:
                # Call web_search tool
                result = tool_executor.execute("web_search", {"query": query, "max_results": 5})
                if result.success and result.content:
                    # Parse results - web_search returns formatted text, we need to extract
                    # For simplicity, we'll treat the content as search results
                    search_data = [{"title": f"Result for {angle}", "url": "", "snippet": result.content[:500]}]
                    all_results.extend(search_data)
            except Exception:
                pass
            time.sleep(0.5)  # Rate limiting
        
        if all_results:
            # Merge each angle's results
            updated = existing
            for angle in SEARCH_ANGLES:
                angle_results = [r for r in all_results if angle in r.get("title", "")]
                if angle_results:
                    updated = _merge_update_into_notebook(updated, topic, angle_results, angle)
            
            _save_notebook(topic, updated)
    except Exception:
        pass  # Silently fail background updates


@ToolRegistry.register("follow_topic")
class FollowTopicTool(BaseTool):
    """Track evolving topics with persistent markdown notebooks and background research."""
    
    tool_id = "follow_topic"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="follow_topic",
            description=(
                "Track evolving topics (companies, technologies, trends) with persistent notebooks. "
                "Actions: follow (start tracking), unfollow (stop tracking), list (show all topics), "
                "update (research a topic now), ask (answer questions from notebook). "
                "Notebooks stored as markdown in OpenJarvis/data/topics/ with timeline, key numbers, sources."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["follow", "unfollow", "list", "update", "ask"],
                        "description": "Action to perform"
                    },
                    "topic": {
                        "type": "string",
                        "description": "Topic name (e.g., 'OpenAI', 'Tesla', 'quantum computing')"
                    },
                    "question": {
                        "type": "string",
                        "description": "Question to ask about the topic (for 'ask' action)"
                    },
                    "background": {
                        "type": "boolean",
                        "description": "Run update in background thread (for 'update' action)",
                        "default": True
                    }
                },
                "required": ["action"]
            },
            category="research",
        )

    def execute(self, **params: Any) -> ToolResult:
        action = params.get("action")
        topic = params.get("topic", "").strip()
        question = params.get("question", "").strip()
        background = params.get("background", True)
        
        # Get tool executor for web_search calls
        from openjarvis.tools._stubs import ToolExecutor
        executor = ToolExecutor()
        
        if action == "follow":
            if not topic:
                return ToolResult(
                    tool_name="follow_topic",
                    content="Error: 'topic' is required for follow action",
                    success=False
                )
            
            path = _notebook_path(topic)
            if path.exists():
                return ToolResult(
                    tool_name="follow_topic",
                    content=f"Already tracking '{topic}'. Notebook exists at {path}",
                    success=True
                )
            
            notebook = _create_initial_notebook(topic)
            _save_notebook(topic, notebook)
            
            return ToolResult(
                tool_name="follow_topic",
                content=f"Started tracking '{topic}'. Created notebook at {path}\n\n{notebook}",
                success=True
            )
        
        elif action == "unfollow":
            if not topic:
                return ToolResult(
                    tool_name="follow_topic",
                    content="Error: 'topic' is required for unfollow action",
                    success=False
                )
            
            path = _notebook_path(topic)
            if not path.exists():
                return ToolResult(
                    tool_name="follow_topic",
                    content=f"Not tracking '{topic}' (no notebook found)",
                    success=False
                )
            
            path.unlink()
            return ToolResult(
                tool_name="follow_topic",
                content=f"Stopped tracking '{topic}'. Notebook deleted.",
                success=True
            )
        
        elif action == "list":
            topics = _list_topics()
            if not topics:
                return ToolResult(
                    tool_name="follow_topic",
                    content="No topics currently being tracked.",
                    success=True
                )
            
            lines = ["**Tracked Topics:**\n"]
            for t in topics:
                path = _notebook_path(t)
                mtime = datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
                lines.append(f"- **{t}** (updated: {mtime})")
            
            return ToolResult(
                tool_name="follow_topic",
                content="\n".join(lines),
                success=True
            )
        
        elif action == "update":
            if not topic:
                return ToolResult(
                    tool_name="follow_topic",
                    content="Error: 'topic' is required for update action",
                    success=False
                )
            
            existing = _load_notebook(topic)
            if not existing:
                return ToolResult(
                    tool_name="follow_topic",
                    content=f"Not tracking '{topic}'. Use 'follow' action first.",
                    success=False
                )
            
            if background:
                # Run in background thread
                thread = threading.Thread(target=_background_update, args=(topic, executor), daemon=True)
                thread.start()
                return ToolResult(
                    tool_name="follow_topic",
                    content=f"Background update started for '{topic}'. Check back in a moment.",
                    success=True
                )
            else:
                # Run synchronously
                _background_update(topic, executor)
                updated = _load_notebook(topic)
                return ToolResult(
                    tool_name="follow_topic",
                    content=f"Update complete for '{topic}'.\n\n{updated}",
                    success=True
                )
        
        elif action == "ask":
            if not topic:
                return ToolResult(
                    tool_name="follow_topic",
                    content="Error: 'topic' is required for ask action",
                    success=False
                )
            if not question:
                return ToolResult(
                    tool_name="follow_topic",
                    content="Error: 'question' is required for ask action",
                    success=False
                )
            
            existing = _load_notebook(topic)
            if not existing:
                return ToolResult(
                    tool_name="follow_topic",
                    content=f"Not tracking '{topic}'. Use 'follow' action first.",
                    success=False
                )
            
            # For now, return the notebook content so the LLM can answer
            # In a full implementation, this would use RAG or LLM to answer from the notebook
            return ToolResult(
                tool_name="follow_topic",
                content=f"Notebook for '{topic}':\n\n{existing}\n\n---\n*Use this context to answer: {question}*",
                success=True
            )
        
        else:
            return ToolResult(
                tool_name="follow_topic",
                content=f"Unknown action: {action}",
                success=False
            )
