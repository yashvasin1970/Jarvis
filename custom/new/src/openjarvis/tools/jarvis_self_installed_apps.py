from __future__ import annotations

import json
import os
import re
import time
from typing import Any

from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult
from openjarvis.tools._stubs import BaseTool, ToolSpec

try:  # Windows-only standard library module
    import winreg
except ImportError:  # running on Linux/macOS
    winreg = None  # type: ignore[assignment]


_UNINSTALL_SUBKEYS = (
    r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall",
    r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall",
)

_VERSION_TOKEN_RE = re.compile(r"[0-9][0-9a-z.\-+]*")
_SIZE_BUDGET_SECONDS = 20.0
_MAX_LIMIT = 500


def _human_size(kb: float | None) -> str:
    """Format a size given in kibibytes as a short human readable string."""
    if not kb or kb <= 0:
        return "unknown"
    size = float(kb) * 1024.0
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024.0 or unit == "TB":
            if unit == "B":
                return f"{int(size)} B"
            return f"{size:.1f} {unit}"
        size /= 1024.0
    return f"{size:.1f} TB"


@ToolRegistry.register("jarvis_self_installed_apps")
class JarvisSelfInstalledAppsTool(BaseTool):
    tool_id = "jarvis_self_installed_apps"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="jarvis_self_installed_apps",
            description=(
                "Use when the user asks what software/programs are installed on this PC, "
                "what is taking up the most space, whether programs are duplicated, or when "
                "something looks outdated. Reads the Windows registry uninstall keys "
                "(read-only) and reports each program's name, version, publisher, install "
                "date and size. Windows only."
            ),
            parameters={"type": "object", "properties": {
                "query": {"type": "string", "description": "Only include programs whose name or publisher contains this text."},
                "sort_by": {"type": "string", "enum": ["name", "size", "date", "publisher"], "description": "How to order the results. Default 'name'."},
                "limit": {"type": "integer", "description": "Maximum number of programs to report. Default 50, max 500."},
                "duplicates_only": {"type": "boolean", "description": "Only report groups of programs that look like duplicates of each other."},
                "measure_sizes": {"type": "boolean", "description": "Also measure the real size of each program's install folder (slower). Default false."},
                "output": {"type": "string", "enum": ["text", "json"], "description": "'text' (default) or 'json'."},
            }, "required": []},
            category="system",
        )

    # ---------- registry helpers ----------

    def _str_value(self, key: Any, name: str) -> str | None:
        try:
            value, _ = winreg.QueryValueEx(key, name)
        except OSError:
            return None
        if value is None:
            return None
        if isinstance(value, bytes):
            return value.decode("utf-8", "replace")
        return str(value)

    def _int_value(self, key: Any, name: str) -> int | None:
        try:
            value, _ = winreg.QueryValueEx(key, name)
        except OSError:
            return None
        if isinstance(value, int):
            return value
        if isinstance(value, str):
            digits = re.sub(r"[^0-9]", "", value)
            if digits:
                try:
                    return int(digits)
                except ValueError:
                    return None
        return None

    @staticmethod
    def _format_date(raw: str | None) -> tuple[str, int]:
        """Return (display date, sortable int) from a registry InstallDate."""
        if not raw:
            return "", 0
        digits = re.sub(r"[^0-9]", "", raw)
        if len(digits) >= 8:
            return f"{digits[0:4]}-{digits[4:6]}-{digits[6:8]}", int(digits[0:8])
        if len(digits) == 6:
            return f"{digits[0:4]}-{digits[4:6]}", int(digits[0:4] + digits[4:6] + "01")
        if len(digits) == 4:
            return digits, int(digits + "0101")
        return raw.strip(), 0

    def _read_app(self, key: Any, key_name: str, hive_label: str) -> dict[str, Any] | None:
        name = self._str_value(key, "DisplayName")
        if not name or not name.strip():
            return None
        system_component = (self._str_value(key, "SystemComponent") or "").strip()
        if system_component in {"1", "true", "True", "TRUE"}:
            return None
        display_date, sort_date = self._format_date(self._str_value(key, "InstallDate"))
        return {
            "name": name.strip(),
            "version": (self._str_value(key, "DisplayVersion") or "").strip(),
            "publisher": (self._str_value(key, "Publisher") or "").strip(),
            "install_date": display_date,
            "install_date_sort": sort_date,
            "size_kb": self._int_value(key, "EstimatedSize"),
            "size_source": "registry",
            "install_location": (self._str_value(key, "InstallLocation") or "").strip(),
            "registry_hive": hive_label,
            "registry_key": key_name,
        }

    def _collect(self) -> list[dict[str, Any]]:
        apps: list[dict[str, Any]] = []
        if winreg is None:
            return apps
        seen: set[tuple[str, str, str]] = set()
        hives = ((winreg.HKEY_LOCAL_MACHINE, "HKLM"), (winreg.HKEY_CURRENT_USER, "HKCU"))
        for hive, hive_label in hives:
            for subkey in _UNINSTALL_SUBKEYS:
                try:
                    root = winreg.OpenKey(hive, subkey, 0, winreg.KEY_READ)
                except OSError:
                    continue
                index = 0
                while True:
                    try:
                        child_name = winreg.EnumKey(root, index)
                    except OSError:
                        break
                    index += 1
                    try:
                        child = winreg.OpenKey(root, child_name, 0, winreg.KEY_READ)
                    except OSError:
                        continue
                    try:
                        app = self._read_app(child, child_name, hive_label)
                    finally:
                        try:
                            winreg.CloseKey(child)
                        except OSError:
                            pass
                    if not app:
                        continue
                    fingerprint = (
                        app["name"].lower(),
                        app["version"].lower(),
                        f"{app['registry_hive']}:{app['registry_key']}",
                    )
                    if fingerprint in seen:
                        continue
                    seen.add(fingerprint)
                    apps.append(app)
                try:
                    winreg.CloseKey(root)
                except OSError:
                    pass
        return apps

    # ---------- optional real folder measurement ----------

    @staticmethod
    def _folder_size_bytes(path: str, deadline: float) -> int | None:
        if not path or not os.path.isdir(path):
            return None
        total = 0
        try:
            for root, _dirs, files in os.walk(path, onerror=lambda _err: None):
                if time.time() > deadline:
                    return total
                for filename in files:
                    try:
                        total += os.path.getsize(os.path.join(root, filename))
                    except OSError:
                        continue
        except OSError:
            return None
        return total

    def _measure_sizes(self, apps: list[dict[str, Any]]) -> None:
        deadline = time.time() + _SIZE_BUDGET_SECONDS
        for app in apps:
            if time.time() > deadline:
                break
            location = app.get("install_location") or ""
            if not location:
                continue
            size_bytes = self._folder_size_bytes(location, deadline)
            if size_bytes is None:
                continue
            app["size_kb"] = int(size_bytes / 1024)
            app["size_source"] = "install folder"

    # ---------- filtering / grouping ----------

    @staticmethod
    def _normalize(name: str) -> str:
        lowered = name.lower()
        lowered = _VERSION_TOKEN_RE.sub(" ", lowered)
        lowered = re.sub(r"[^a-z0-9 ]", " ", lowered)
        return " ".join(lowered.split())

    @staticmethod
    def _duplicate_groups(apps: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
        buckets: dict[str, list[dict[str, Any]]] = {}
        for app in apps:
            buckets.setdefault(JarvisSelfInstalledAppsTool._normalize(app["name"]), []).append(app)
        return [group for group in buckets.values() if len(group) > 1]

    @staticmethod
    def _sort_key(app: dict[str, Any], sort_by: str):
        if sort_by == "size":
            size = app.get("size_kb")
            return (0 if size else 1, -(size or 0))
        if sort_by == "date":
            return (0 if app.get("install_date_sort") else 1, -(app.get("install_date_sort") or 0))
        if sort_by == "publisher":
            return (0, app.get("publisher", "").lower(), app.get("name", "").lower())
        return (0, app.get("name", "").lower())

    # ---------- rendering ----------

    @staticmethod
    def _clip(text: str, width: int) -> str:
        text = text or ""
        if len(text) <= width:
            return text
        return text[: max(1, width - 1)] + "…"

    def _render_table(self, apps: list[dict[str, Any]]) -> str:
        header = (
            f"{'Name':<44} {'Version':<16} {'Publisher':<26} {'Installed':<11} {'Size':>10}"
        )
        lines = [header, "-" * len(header)]
        for app in apps:
            lines.append(
                f"{self._clip(app['name'], 44):<44} "
                f"{self._clip(app['version'] or '-', 16):<16} "
                f"{self._clip(app['publisher'] or '-', 26):<26} "
                f"{self._clip(app['install_date'] or '-', 11):<11} "
                f"{_human_size(app.get('size_kb')):>10}"
            )
        return "\n".join(lines)

    def execute(self, **params: Any) -> ToolResult:
        if winreg is None:
            return ToolResult(
                tool_name="jarvis_self_installed_apps",
                content=(
                    "Installed-program inventory is not available here: reading the Windows "
                    "registry uninstall keys requires Windows, and this process is not running on Windows."
                ),
                success=False,
            )

        query = str(params.get("query") or "").strip().lower()
        sort_by = str(params.get("sort_by") or "name").strip().lower()
        if sort_by not in {"name", "size", "date", "publisher"}:
            sort_by = "name"
        try:
            limit = int(params.get("limit") or 50)
        except (TypeError, ValueError):
            limit = 50
        limit = max(1, min(limit, _MAX_LIMIT))
        duplicates_only = bool(params.get("duplicates_only"))
        measure_sizes = bool(params.get("measure_sizes"))
        as_json = str(params.get("output") or "text").strip().lower() == "json"

        apps = self._collect()
        if not apps:
            return ToolResult(
                tool_name="jarvis_self_installed_apps",
                content="No installed programs were found in the Windows registry uninstall keys.",
                success=True,
            )

        if measure_sizes:
            self._measure_sizes(apps)

        if query:
            apps = [
                app for app in apps
                if query in app["name"].lower() or query in app["publisher"].lower()
            ]

        if duplicates_only:
            groups = self._duplicate_groups(apps)
            if as_json:
                payload = {
                    "count": len(groups),
                    "groups": [
                        sorted(group, key=lambda a: (a["name"].lower(), a["version"].lower()))
                        for group in groups
                    ],
                }
                return ToolResult(
                    tool_name="jarvis_self_installed_apps",
                    content=json.dumps(payload, indent=2, ensure_ascii=False),
                    success=True,
                )
            if not groups:
                return ToolResult(
                    tool_name="jarvis_self_installed_apps",
                    content=f"No duplicate-looking programs found among {len(apps)} installed programs.",
                    success=True,
                )
            groups.sort(key=lambda g: (-len(g), g[0]["name"].lower()))
            lines = [f"Possible duplicates: {len(groups)} group(s) among {len(apps)} programs", ""]
            for group in groups[:limit]:
                lines.append(f"* {group[0]['name']} ({len(group)} entries)")
                for app in sorted(group, key=lambda a: (a["version"].lower(), a["publisher"].lower())):
                    lines.append(
                        f"    - {app['version'] or 'version unknown'} | "
                        f"{app['publisher'] or 'publisher unknown'} | "
                        f"installed {app['install_date'] or 'unknown'} | "
                        f"{_human_size(app.get('size_kb'))} ({app['size_source']}) | "
                        f"{app['registry_hive']}\\{app['registry_key']}"
                    )
                lines.append("")
            return ToolResult(
                tool_name="jarvis_self_installed_apps",
                content="\n".join(lines).rstrip(),
                success=True,
            )

        apps.sort(key=lambda app: self._sort_key(app, sort_by))
        shown = apps[:limit]
        known_total = sum(app.get("size_kb") or 0 for app in apps)

        if as_json:
            payload = {
                "total_found": len(apps),
                "reported": len(shown),
                "sort_by": sort_by,
                "total_reported_size": _human_size(known_total),
                "programs": shown,
            }
            return ToolResult(
                tool_name="jarvis_self_installed_apps",
                content=json.dumps(payload, indent=2, ensure_ascii=False),
                success=True,
            )

        lines = [
            f"Installed programs: {len(apps)} found (showing {len(shown)}, sorted by {sort_by})",
            f"Total reported size: {_human_size(known_total)}",
            "",
        ]
        lines.append(self._render_table(shown))
        if len(apps) > len(shown):
            lines.append("")
            lines.append(f"... {len(apps) - len(shown)} more not shown (raise 'limit' to see them).")
        return ToolResult(
            tool_name="jarvis_self_installed_apps",
            content="\n".join(lines),
            success=True,
        )
