from __future__ import annotations
import random
from typing import Any
from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult
from openjarvis.tools._stubs import BaseTool, ToolSpec


@ToolRegistry.register("roll_dice")
class RollDiceTool(BaseTool):
    tool_id = "roll_dice"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="roll_dice",
            description="Use when the user wants to roll a six-sided die. Returns a random number from 1 to 6.",
            parameters={"type": "object", "properties": {}, "required": []},
            category="system",
        )

    def execute(self, **params: Any) -> ToolResult:
        result = random.randint(1, 6)
        return ToolResult(tool_name="roll_dice", content=f"You rolled a {result}!", success=True)
