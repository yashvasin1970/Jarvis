from __future__ import annotations

import re
from datetime import datetime, date, timezone, timedelta
from typing import Any, Optional

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    ZoneInfo = None  # type: ignore[assignment]

from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult
from openjarvis.tools._stubs import BaseTool, ToolSpec

if ZoneInfo is not None:
    _KOLKATA = ZoneInfo("Asia/Kolkata")
else:  # pragma: no cover
    _KOLKATA = timezone(timedelta(hours=5, minutes=30))

_MONTHS = {
    "jan": 1, "january": 1,
    "feb": 2, "february": 2,
    "mar": 3, "march": 3,
    "apr": 4, "april": 4,
    "may": 5,
    "jun": 6, "june": 6,
    "jul": 7, "july": 7,
    "aug": 8, "august": 8,
    "sep": 9, "september": 9,
    "oct": 10, "october": 10,
    "nov": 11, "november": 11,
    "dec": 12, "december": 12,
}


def _ymd(day: int, mon_name: str, year: int) -> Optional[date]:
    month = _MONTHS.get(mon_name)
    if month is None:
        return None
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _current_or_next(day: int, mon_name: str, today: date) -> Optional[date]:
    month = _MONTHS.get(mon_name)
    if month is None:
        return None
    try:
        candidate = date(today.year, month, day)
    except ValueError:
        return None
    if candidate < today:
        try:
            candidate = date(today.year + 1, month, day)
        except ValueError:
            pass
    return candidate


def _parse_date(text: str) -> Optional[date]:
    s = re.sub(r"(\d+)(st|nd|rd|th)\b", r"\1", text.strip(), flags=re.IGNORECASE)
    today = datetime.now(_KOLKATA).date()

    # ISO: 2027-01-15
    try:
        return date.fromisoformat(s)
    except ValueError:
        pass

    # DD Month YYYY / DD Mon YYYY  (e.g. 25 December 2026, 15 Jan 2027)
    m = re.fullmatch(r"(\d{1,2})\s+([A-Za-z]+)\s+(\d{4})", s)
    if m:
        return _ymd(int(m.group(1)), m.group(2).lower(), int(m.group(3)))

    # DD Month / DD Mon  (e.g. 25 December, 15 Jan) -> this year, or next if passed
    m = re.fullmatch(r"(\d{1,2})\s+([A-Za-z]+)", s)
    if m:
        return _current_or_next(int(m.group(1)), m.group(2).lower(), today)

    # Month DD YYYY / Mon DD YYYY  (e.g. December 25 2026, Jan 15 2027)
    m = re.fullmatch(r"([A-Za-z]+)\s+(\d{1,2})\s+(\d{4})", s)
    if m:
        return _ymd(int(m.group(2)), m.group(1).lower(), int(m.group(3)))

    # Month DD / Mon DD  (e.g. December 25, Jan 15) -> this year, or next if passed
    m = re.fullmatch(r"([A-Za-z]+)\s+(\d{1,2})", s)
    if m:
        return _current_or_next(int(m.group(2)), m.group(1).lower(), today)

    return None


@ToolRegistry.register("days_until")
class DaysUntilTool(BaseTool):
    tool_id = "days_until"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="days_until",
            description="Use when the user asks how many days are left until a date, or how many days ago it was. Accepts dates like '25 December', '2027-01-15', '15 Jan 2027'.",
            parameters={"type": "object", "properties": {
                "date": {"type": "string", "description": "Target date, e.g. '25 December', '2027-01-15', '15 Jan 2027'."}},
                "required": ["date"]},
            category="system",
        )

    def execute(self, **params: Any) -> ToolResult:
        text = str(params.get("date") or "").strip()
        if not text:
            return ToolResult(tool_name="days_until", content="Please give me a date.", success=False)
        target = _parse_date(text)
        if target is None:
            return ToolResult(tool_name="days_until", content=(
                f"I couldn't understand '{text}' as a date. Try '25 December', '2027-01-15' or '15 Jan 2027'."
            ), success=False)
        today = datetime.now(_KOLKATA).date()
        delta = (target - today).days
        if delta > 0:
            content = f"{delta} day{'s' if delta != 1 else ''} until {target:%d %B %Y}."
        elif delta < 0:
            content = f"{-delta} day{'s' if -delta != 1 else ''} ago (it was {target:%d %B %Y})."
        else:
            content = f"That's today, {target:%d %B %Y}."
        return ToolResult(tool_name="days_until", content=content, success=True)
