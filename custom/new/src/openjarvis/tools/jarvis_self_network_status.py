from __future__ import annotations

import platform
import re
import shutil
import subprocess
from typing import Any

from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult
from openjarvis.tools._stubs import BaseTool, ToolSpec


DEFAULT_HOSTS = ["1.1.1.1", "www.google.com"]

_WIFI_FIELDS = {
    "ssid": r"^\s*SSID\s*:\s*(.+)$",
    "state": r"^\s*State\s*:\s*(.+)$",
    "bssid": r"^\s*BSSID\s*:\s*(.+)$",
    "radio_type": r"^\s*Radio type\s*:\s*(.+)$",
    "channel": r"^\s*Channel\s*:\s*(.+)$",
    "receive_rate": r"^\s*Receive rate \(Mbps\)\s*:\s*(.+)$",
    "transmit_rate": r"^\s*Transmit rate \(Mbps\)\s*:\s*(.+)$",
    "signal": r"^\s*Signal\s*:\s*(.+)$",
}


def _run(cmd: list[str], timeout: float = 25.0) -> tuple[int, str]:
    """Run a command, returning (returncode, combined output). Never raises."""
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            errors="replace",
        )
    except FileNotFoundError:
        return 127, ""
    except subprocess.TimeoutExpired:
        return 124, ""
    except Exception as exc:  # pragma: no cover - defensive
        return 1, f"error: {exc}"
    out = proc.stdout or ""
    err = proc.stderr or ""
    if err.strip():
        out = f"{out}\n{err}" if out else err
    return proc.returncode, out


def _parse_wifi(text: str) -> dict[str, Any]:
    info: dict[str, Any] = {}
    for key, pattern in _WIFI_FIELDS.items():
        match = re.search(pattern, text, re.IGNORECASE | re.MULTILINE)
        if match:
            info[key] = match.group(1).strip()
    signal_raw = info.get("signal", "")
    digits = re.search(r"(\d+)", signal_raw or "")
    if digits:
        info["signal_percent"] = int(digits.group(1))
    return info


def _wifi_status() -> dict[str, Any]:
    if shutil.which("netsh") is None:
        return {"available": False, "reason": "netsh not found (not Windows?)"}
    code, out = _run(["netsh", "wlan", "show", "interfaces"], timeout=15.0)
    if code != 0 or not out.strip():
        return {"available": False, "reason": "netsh wlan show interfaces failed"}
    info = _parse_wifi(out)
    info["available"] = True
    return info


def _ping(host: str, count: int) -> dict[str, Any]:
    is_windows = platform.system().lower().startswith("win")
    cmd = ["ping", "-n" if is_windows else "-c", str(count), "-w", "1500", host]
    code, out = _run(cmd, timeout=count * 3 + 12)
    result: dict[str, Any] = {"host": host, "sent": count, "ok": False}
    if not out.strip():
        result["error"] = "ping produced no output"
        return result

    ms_values = [int(m) for m in re.findall(r"(\d+)\s*ms", out, re.IGNORECASE)]
    ttl_hits = len(re.findall(r"(?i)ttl\s*=", out))
    if ttl_hits:
        received = ttl_hits
    elif len(ms_values) >= 3:
        received = len(ms_values) - 3
    else:
        received = 0
    result["received"] = received
    result["loss_percent"] = round(100.0 * (count - received) / count, 1) if count else None

    if len(ms_values) >= 3:
        result["min_ms"], result["max_ms"], result["avg_ms"] = ms_values[-3:]
    elif ms_values:
        result["avg_ms"] = ms_values[-1]

    if received == 0:
        result["error"] = "no replies"
        return result
    result["ok"] = True
    if code != 0 and "unreachable" in out.lower():
        result["error"] = "host unreachable"
    return result


def _verdict(wifi: dict[str, Any], pings: list[dict[str, Any]]) -> str:
    notes: list[str] = []
    signal = wifi.get("signal_percent")
    if isinstance(signal, int):
        if signal >= 70:
            notes.append("Wi-Fi signal is strong.")
        elif signal >= 40:
            notes.append("Wi-Fi signal is fair - you may lose speed through walls.")
        else:
            notes.append("Wi-Fi signal is weak - this is a likely cause of slowness.")
    for p in pings:
        if not p.get("ok"):
            notes.append(f"{p['host']}: no response - connection or host problem.")
            continue
        avg = p.get("avg_ms")
        loss = p.get("loss_percent") or 0
        if loss:
            notes.append(f"{p['host']}: {loss}% packet loss - connection is unstable.")
        elif isinstance(avg, (int, float)) and avg > 150:
            notes.append(f"{p['host']}: {avg} ms is high - link latency is the bottleneck.")
        elif isinstance(avg, (int, float)) and avg < 60:
            notes.append(f"{p['host']}: {avg} ms - network looks healthy, slow page is likely the site.")
    return " ".join(notes) if notes else "No verdict available."


@ToolRegistry.register("network_status")
class NetworkStatusTool(BaseTool):
    tool_id = "network_status"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="network_status",
            description=(
                "Use when the user asks about their Wi-Fi/connection quality, signal strength, "
                "link speed, or wants to know whether a slow page is their network or the website. "
                "Reports the Wi-Fi SSID, signal strength percentage, receive/transmit link speed, "
                "and ping latency plus packet loss to a couple of hosts."
            ),
            parameters={"type": "object", "properties": {
                "hosts": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Hostnames or IPs to ping (default: 1.1.1.1 and www.google.com).",
                },
                "count": {
                    "type": "integer",
                    "description": "Number of pings per host, 1-10 (default 4).",
                },
            }, "required": []},
            category="system",
        )

    def execute(self, **params: Any) -> ToolResult:
        hosts = params.get("hosts") or DEFAULT_HOSTS
        if isinstance(hosts, str):
            hosts = [h for h in re.split(r"[,\s]+", hosts) if h]
        hosts = [str(h).strip() for h in list(hosts)[:5] if str(h).strip()] or DEFAULT_HOSTS

        try:
            count = int(params.get("count") or 4)
        except (TypeError, ValueError):
            count = 4
        count = max(1, min(count, 10))

        wifi = _wifi_status()
        pings = [_ping(host, count) for host in hosts]

        lines: list[str] = ["=== Wi-Fi ==="]
        if wifi.get("available"):
            ssid = wifi.get("ssid") or "(unknown)"
            state = wifi.get("state") or "(unknown)"
            lines.append(f"Network (SSID): {ssid}  [state: {state}]")
            signal = wifi.get("signal_percent")
            lines.append(
                f"Signal strength: {wifi.get('signal', 'n/a')}"
                + (f" ({signal}%)" if isinstance(signal, int) else "")
            )
            rx = wifi.get("receive_rate")
            tx = wifi.get("transmit_rate")
            if rx or tx:
                lines.append(f"Link speed: {rx or 'n/a'} Mbps down / {tx or 'n/a'} Mbps up")
            extras = []
            if wifi.get("channel"):
                extras.append(f"channel {wifi['channel']}")
            if wifi.get("radio_type"):
                extras.append(str(wifi["radio_type"]))
            if wifi.get("bssid"):
                extras.append(f"BSSID {wifi['bssid']}")
            if extras:
                lines.append("Details: " + ", ".join(extras))
        else:
            lines.append(f"Unavailable: {wifi.get('reason', 'unknown error')}")

        lines.append("")
        lines.append(f"=== Ping ({count} packets each) ===")
        for p in pings:
            if p.get("ok"):
                lines.append(
                    f"{p['host']}: avg {p.get('avg_ms', '?')} ms "
                    f"(min {p.get('min_ms', '?')} / max {p.get('max_ms', '?')}), "
                    f"loss {p.get('loss_percent', '?')}%"
                )
            else:
                lines.append(f"{p['host']}: FAILED - {p.get('error', 'no reply')}")

        lines.append("")
        lines.append("Verdict: " + _verdict(wifi, pings))

        return ToolResult(
            tool_name="network_status",
            content="\n".join(lines),
            success=True,
            data={"wifi": wifi, "pings": pings},
        )
