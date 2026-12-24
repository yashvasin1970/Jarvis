from __future__ import annotations

import os
import shutil
import time
from typing import Any

from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult
from openjarvis.tools._stubs import BaseTool, ToolSpec


@ToolRegistry.register("jarvis_self_system")
class JarvisSelfSystemTool(BaseTool):
    tool_id = "jarvis_self_system"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="jarvis_self_system",
            description="Use when the user asks for the PC's current CPU usage, memory usage, or free disk space. Works offline using only Python standard libraries.",
            parameters={"type": "object", "properties": {}, "required": []},
            category="system",
        )

    def _read_cpu_times(self) -> tuple[int, int] | None:
        """Return (idle, total) jiffies from /proc/stat, or None if unavailable."""
        try:
            with open("/proc/stat", "r") as f:
                line = f.readline()
            parts = line.split()
            if not parts or parts[0] != "cpu" or len(parts) < 5:
                return None
            values = [int(x) for x in parts[1:]]
            idle = values[3] + (values[4] if len(values) > 4 else 0)
            total = sum(values)
            return idle, total
        except (OSError, ValueError, IndexError):
            return None

    def _cpu_percent(self) -> float:
        first = self._read_cpu_times()
        if first is None:
            return -1.0
        time.sleep(0.2)
        second = self._read_cpu_times()
        if second is None:
            return -1.0
        idle_delta = second[0] - first[0]
        total_delta = second[1] - first[1]
        if total_delta <= 0:
            return -1.0
        return max(0.0, min(100.0, 100.0 * (1.0 - idle_delta / total_delta)))

    def _memory_info(self) -> dict[str, Any] | None:
        """Return memory info from /proc/meminfo, or None if unavailable."""
        try:
            meminfo: dict[str, int] = {}
            with open("/proc/meminfo", "r") as f:
                for line in f:
                    if ":" not in line:
                        continue
                    key, val = line.split(":", 1)
                    num = ""
                    for ch in val:
                        if ch.isdigit():
                            num += ch
                        elif num:
                            break
                    if num:
                        meminfo[key.strip()] = int(num)
            total = meminfo.get("MemTotal", 0)
            available = meminfo.get("MemAvailable", meminfo.get("MemFree", 0))
            if total <= 0:
                return None
            used = total - available
            return {
                "total_gb": round(total / 1024 / 1024, 2),
                "available_gb": round(available / 1024 / 1024, 2),
                "used_gb": round(used / 1024 / 1024, 2),
                "percent": round((used / total) * 100.0, 1),
            }
        except OSError:
            return None

    def _disk_info(self) -> dict[str, Any] | None:
        try:
            total, used, free = shutil.disk_usage("/")
            return {
                "total_gb": round(total / (1024 ** 3), 2),
                "used_gb": round(used / (1024 ** 3), 2),
                "free_gb": round(free / (1024 ** 3), 2),
                "percent": round((used / total) * 100.0, 1) if total else 0.0,
            }
        except OSError:
            return None

    def execute(self, **params: Any) -> ToolResult:
        cpu = self._cpu_percent()
        mem = self._memory_info()
        disk = self._disk_info()

        lines: list[str] = []
        if cpu >= 0:
            lines.append(f"CPU usage: {cpu:.1f}%")
        else:
            lines.append("CPU usage: unavailable on this platform")

        if mem:
            lines.append(
                f"Memory: {mem['used_gb']} GB used / {mem['total_gb']} GB total "
                f"({mem['percent']}% used, {mem['available_gb']} GB available)"
            )
        else:
            lines.append("Memory: unavailable on this platform")

        if disk:
            lines.append(
                f"Disk (/): {disk['free_gb']} GB free / {disk['total_gb']} GB total "
                f"({disk['percent']}% used)"
            )
        else:
            lines.append("Disk: unavailable on this platform")

        content = "\n".join(lines)
        return ToolResult(tool_name="jarvis_self_system", content=content, success=True)
