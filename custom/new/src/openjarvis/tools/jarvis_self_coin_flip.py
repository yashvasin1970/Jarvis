from __future__ import annotations
import random
from typing import Any
from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult
from openjarvis.tools._stubs import BaseTool, ToolSpec


@ToolRegistry.register("coin_flip")
class CoinFlipTool(BaseTool):
    tool_id = "coin_flip"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="coin_flip",
            description="Use when the user asks to flip a coin. Randomly picks heads or tails and announces the result out loud.",
            parameters={"type": "object", "properties": {}, "required": []},
            category="system",
        )

    def execute(self, **params: Any) -> ToolResult:
        result = random.choice(["heads", "tails"])
        return ToolResult(tool_name="coin_flip", content=f"It's {result}, sir.", success=True)
