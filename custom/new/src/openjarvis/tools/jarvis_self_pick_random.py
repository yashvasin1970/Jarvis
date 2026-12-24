from __future__ import annotations
import random
from typing import Any
from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult
from openjarvis.tools._stubs import BaseTool, ToolSpec


@ToolRegistry.register("pick_random")
class PickRandomTool(BaseTool):
    tool_id = "pick_random"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="pick_random",
            description="Use when the user wants one item chosen at random from a list. Accepts a comma-separated, space-separated, or single string of items and announces the chosen item.",
            parameters={"type": "object", "properties": {
                "items": {"type": "string", "description": "Items to choose from, separated by commas or spaces."}}, "required": []},
            category="system",
        )

    def execute(self, **params: Any) -> ToolResult:
        raw = params.get("items") or ""
        if isinstance(raw, list):
            parts = [str(x) for x in raw]
        else:
            text = str(raw).strip()
            if not text:
                return ToolResult(tool_name="pick_random", content="The list is empty. Please provide some items to pick from.", success=True)
            if "," in text:
                parts = [p.strip() for p in text.split(",")]
            else:
                parts = text.split()
        items = [p for p in parts if p]
        if not items:
            return ToolResult(tool_name="pick_random", content="The list is empty. Please provide some items to pick from.", success=True)
        if len(items) == 1:
            return ToolResult(tool_name="pick_random", content=f"Only one item provided: {items[0]}", success=True)
        chosen = random.choice(items)
        return ToolResult(tool_name="pick_random", content=f"I picked: {chosen}", success=True)
