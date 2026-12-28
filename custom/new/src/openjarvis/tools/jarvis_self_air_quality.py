"""Native, key-less air quality tool backed by Open-Meteo's Air Quality API."""

from __future__ import annotations

import json
import urllib.parse
import urllib.request
from typing import Any

from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult
from openjarvis.tools._stubs import BaseTool, ToolSpec

_TOOL_NAME = "get_air_quality"
_AIR_QUALITY_URL = "https://air-quality-api.open-meteo.com/v1/air-quality"
_GEOCODING_URL = "https://geocoding-api.open-meteo.com/v1/search"
_CURRENT_VARIABLES = (
    "pm2_5,pm10,ozone,nitrogen_dioxide,sulphur_dioxide,carbon_monoxide,"
    "european_aqi,us_aqi"
)
_REQUEST_TIMEOUT = 20.0


def _fetch_json(url: str, params: dict[str, Any]) -> dict[str, Any]:
    query = urllib.parse.urlencode(params)
    full_url = f"{url}?{query}"
    with urllib.request.urlopen(full_url, timeout=_REQUEST_TIMEOUT) as response:
        body = response.read()
    return json.loads(body.decode("utf-8"))


def _resolve_location(params: dict[str, Any]) -> tuple[float, float, str] | None:
    latitude = params.get("latitude")
    longitude = params.get("longitude")
    if isinstance(latitude, (int, float)) and isinstance(longitude, (int, float)):
        return float(latitude), float(longitude), f"{latitude},{longitude}"

    location_name = str(params.get("location", "") or "").strip()
    if not location_name:
        try:
            from openjarvis.core.config import load_config

            config = load_config()
            air_cfg = getattr(config.tools, "air_quality", None)
            if air_cfg is not None:
                location_name = str(getattr(air_cfg, "default_location", "") or "").strip()
            if not location_name:
                weather_cfg = getattr(config.tools, "weather", None)
                if weather_cfg is not None:
                    location_name = str(
                        getattr(weather_cfg, "default_location", "") or ""
                    ).strip()
        except Exception:
            pass

    if not location_name:
        return None

    try:
        data = _fetch_json(
            _GEOCODING_URL,
            {"name": location_name, "count": 1, "language": "en", "format": "json"},
        )
    except Exception:
        return None

    results = data.get("results")
    if not isinstance(results, list) or not results:
        return None
    entry = results[0]
    if not isinstance(entry, dict):
        return None
    latitude = entry.get("latitude")
    longitude = entry.get("longitude")
    if not isinstance(latitude, (int, float)) or not isinstance(longitude, (int, float)):
        return None
    label = str(entry.get("name") or location_name)
    country = entry.get("country")
    if country:
        label = f"{label}, {country}"
    return float(latitude), float(longitude), label


def _window_advice(pm2_5: Any, ozone: Any, nitrogen_dioxide: Any) -> str:
    shut = False
    reasons: list[str] = []
    if isinstance(pm2_5, (int, float)) and not isinstance(pm2_5, bool) and pm2_5 > 35:
        shut = True
        reasons.append(f"PM2.5 {pm2_5} µg/m³ is high")
    if isinstance(ozone, (int, float)) and not isinstance(ozone, bool) and ozone > 100:
        shut = True
        reasons.append(f"ozone {ozone} µg/m³ is high")
    if (
        isinstance(nitrogen_dioxide, (int, float))
        and not isinstance(nitrogen_dioxide, bool)
        and nitrogen_dioxide > 40
    ):
        shut = True
        reasons.append(f"nitrogen dioxide {nitrogen_dioxide} µg/m³ is high")
    if shut:
        return "Keep the windows shut: " + "; ".join(reasons) + "."
    return "Open the windows: air quality looks fine right now."


@ToolRegistry.register("get_air_quality")
class AirQualityTool(BaseTool):
    """Fetch current air quality for a saved or given location."""

    tool_id = _TOOL_NAME
    is_local = False

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name=_TOOL_NAME,
            description=(
                "Get current air quality (PM2.5, ozone, nitrogen dioxide and AQI) "
                "for a location, plus a short 'open the windows' or 'keep them shut' "
                "recommendation. Uses the saved location when none is provided."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "location": {
                        "type": "string",
                        "description": "City or place name. Defaults to saved location.",
                    },
                    "latitude": {
                        "type": "number",
                        "description": "Latitude (used together with longitude).",
                    },
                    "longitude": {
                        "type": "number",
                        "description": "Longitude (used together with latitude).",
                    },
                },
                "additionalProperties": False,
            },
            category="air_quality",
            latency_estimate=1.5,
            timeout_seconds=30.0,
            required_capabilities=["network:fetch"],
            metadata={"provider": "open-meteo", "requires_api_key": False},
        )

    def execute(self, **params: Any) -> ToolResult:
        resolved = _resolve_location(params)
        if resolved is None:
            return ToolResult(
                tool_name=_TOOL_NAME,
                content=(
                    "No location provided and no saved location found. "
                    "Pass a location or configure [tools.air_quality].default_location."
                ),
                success=False,
            )
        latitude, longitude, label = resolved

        try:
            data = _fetch_json(
                _AIR_QUALITY_URL,
                {
                    "latitude": latitude,
                    "longitude": longitude,
                    "current": _CURRENT_VARIABLES,
                    "timezone": "auto",
                },
            )
        except Exception:
            return ToolResult(
                tool_name=_TOOL_NAME,
                content="Air quality lookup failed unexpectedly.",
                success=False,
            )

        current = data.get("current")
        if not isinstance(current, dict):
            return ToolResult(
                tool_name=_TOOL_NAME,
                content="Air quality data was not returned by the provider.",
                success=False,
            )

        pm2_5 = current.get("pm2_5")
        pm10 = current.get("pm10")
        ozone = current.get("ozone")
        nitrogen_dioxide = current.get("nitrogen_dioxide")
        sulphur_dioxide = current.get("sulphur_dioxide")
        carbon_monoxide = current.get("carbon_monoxide")
        european_aqi = current.get("european_aqi")
        us_aqi = current.get("us_aqi")
        time = current.get("time")

        lines = [f"Air quality for {label} (as of {time}):"]
        if isinstance(pm2_5, (int, float)) and not isinstance(pm2_5, bool):
            lines.append(f"• PM2.5: {pm2_5} µg/m³")
        if isinstance(pm10, (int, float)) and not isinstance(pm10, bool):
            lines.append(f"• PM10: {pm10} µg/m³")
        if isinstance(ozone, (int, float)) and not isinstance(ozone, bool):
            lines.append(f"• Ozone: {ozone} µg/m³")
        if isinstance(nitrogen_dioxide, (int, float)) and not isinstance(nitrogen_dioxide, bool):
            lines.append(f"• Nitrogen dioxide: {nitrogen_dioxide} µg/m³")
        if isinstance(sulphur_dioxide, (int, float)) and not isinstance(sulphur_dioxide, bool):
            lines.append(f"• Sulphur dioxide: {sulphur_dioxide} µg/m³")
        if isinstance(carbon_monoxide, (int, float)) and not isinstance(carbon_monoxide, bool):
            lines.append(f"• Carbon monoxide: {carbon_monoxide} µg/m³")
        if isinstance(european_aqi, (int, float)) and not isinstance(european_aqi, bool):
            lines.append(f"• European AQI: {european_aqi}")
        if isinstance(us_aqi, (int, float)) and not isinstance(us_aqi, bool):
            lines.append(f"• US AQI: {us_aqi}")
        lines.append("• Pollen: not reported by Open-Meteo's free air-quality endpoint.")
        lines.append("")
        lines.append(_window_advice(pm2_5, ozone, nitrogen_dioxide))

        return ToolResult(
            tool_name=_TOOL_NAME,
            content="\n".join(lines),
            success=True,
            metadata={
                "provider": "open-meteo",
                "location": label,
                "latitude": latitude,
                "longitude": longitude,
            },
        )


__all__ = ["AirQualityTool"]
