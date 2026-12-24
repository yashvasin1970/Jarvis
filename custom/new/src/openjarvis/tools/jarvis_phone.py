"""phone_control tool (2026-12-10, "close background apps on the phone and then lock it"): Jarvis on the PC
reaches the user's Android phone over ADB (Google platform-tools in OpenJarvis/tools/platform-tools, signed by
Google) - Wireless debugging, paired once with a 6-digit code. After each connection the phone is switched to
fixed port 5555 (`adb tcpip 5555`, lasts until the phone restarts) so it can be reached over Tailscale too.

Clearing uses `am kill-all` (Android's own "kill background processes"): apps' background processes close,
but nothing is force-stopped, so WhatsApp etc. still get messages. Locking presses the power key."""

from __future__ import annotations

import json
import re
import subprocess
import time
from pathlib import Path
from typing import Any

from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult
from openjarvis.tools._stubs import BaseTool, ToolSpec

_ROOT = Path.home() / "OpenJarvis"
ADB = _ROOT / "tools" / "platform-tools" / "adb.exe"
STATE = _ROOT / "data" / "phone-adb.json"
_NOWIN = 0x08000000  # CREATE_NO_WINDOW

SETUP = ("One-time phone setup: 1) Settings > About phone > tap 'Build number' 7 times (turns on Developer "
         "options). 2) Settings > System > Developer options > turn on 'Wireless debugging' (phone on Wi-Fi). "
         "3) Tap 'Wireless debugging' > 'Pair device with pairing code'. 4) Tell Jarvis: 'pair my phone, code "
         "<6 digits>, address <the IP:port shown under the code>'. After the phone restarts, only step 2 is "
         "needed again (turn Wireless debugging back on).")


def _ok(text: str, success: bool = True) -> ToolResult:
    return ToolResult(tool_name="phone_control", content=text, success=success)


def _adb(*args: str, timeout: float = 15) -> tuple[int, str]:
    try:
        p = subprocess.run([str(ADB), *args], capture_output=True, text=True, timeout=timeout,
                           creationflags=_NOWIN, encoding="utf-8", errors="replace")
        return p.returncode, (p.stdout + p.stderr).strip()
    except subprocess.TimeoutExpired:
        return 1, "timed out"
    except OSError as exc:
        return 1, str(exc)


def _state() -> dict:
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save(**kw: Any) -> None:
    st = _state()
    st.update(kw)
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(st, indent=1), encoding="utf-8")


def _tailscale_phone() -> str:
    """The phone's Tailscale address (first Android peer), if Tailscale knows one."""
    for exe in ("tailscale", r"C:\Program Files\Tailscale\tailscale.exe"):
        try:
            p = subprocess.run([exe, "status", "--json"], capture_output=True, text=True, timeout=8,
                               creationflags=_NOWIN, encoding="utf-8", errors="replace")
            peers = (json.loads(p.stdout or "{}").get("Peer") or {}).values()
            for peer in peers:
                if str(peer.get("OS", "")).lower() == "android" and peer.get("TailscaleIPs"):
                    return peer["TailscaleIPs"][0]
        except (OSError, ValueError, subprocess.TimeoutExpired):
            continue
    return ""


def _online() -> list[str]:
    _, out = _adb("devices", timeout=10)
    return [ln.split()[0] for ln in out.splitlines()[1:] if ln.strip().endswith("\tdevice")]


def _pin_5555(serial: str) -> None:
    """Make the phone listen on fixed port 5555 (until it restarts), so it is reachable over Tailscale."""
    if serial.endswith(":5555"):
        return
    ip = ""
    _, out = _adb("-s", serial, "shell", "ip", "-f", "inet", "addr", "show", "wlan0")
    m = re.search(r"inet (\d+\.\d+\.\d+\.\d+)", out)
    if m:
        ip = m.group(1)
    rc, _ = _adb("-s", serial, "tcpip", "5555")
    if rc == 0:
        _save(wifi_ip=ip or _state().get("wifi_ip", ""))
        time.sleep(2)


def _connect() -> str:
    """Return a connected device serial, trying everything; '' if the phone can't be reached."""
    devs = _online()
    ts = _tailscale_phone()
    if devs:
        fixed = [d for d in devs if d.endswith(":5555")]
        if fixed:
            return fixed[0]
        _pin_5555(devs[0])                     # auto-connected over Wi-Fi: also open port 5555 for Tailscale
        for again in (f"{_state().get('wifi_ip', '')}:5555", f"{ts}:5555" if ts else ""):
            if again and not again.startswith(":"):
                _adb("connect", again, timeout=8)
                if again in _online():
                    _save(last=again)
                    return again
        devs = _online()
        return devs[0] if devs else ""
    st = _state()
    cands = []
    for ip in (ts, st.get("wifi_ip", "")):
        if ip:
            cands.append(f"{ip}:5555")
    # Wireless debugging's own (changing) port, found on the local Wi-Fi
    _, out = _adb("mdns", "services", timeout=8)
    cands += re.findall(r"_adb-tls-connect\._tcp\.?\s+(\d+\.\d+\.\d+\.\d+:\d+)", out)
    if st.get("last"):
        cands.append(st["last"])
    for addr in dict.fromkeys(cands):
        _adb("connect", addr, timeout=8)
        if addr in _online():
            _save(last=addr)
            if not addr.endswith(":5555"):
                _pin_5555(addr)
                for again in (f"{ts}:5555" if ts else "", f"{_state().get('wifi_ip', '')}:5555"):
                    if again and again != ":5555":
                        _adb("connect", again, timeout=8)
                        if again in _online():
                            _save(last=again)
                            return again
            return addr
    devs = _online()
    return devs[0] if devs else ""


def _awake(serial: str) -> bool:
    _, out = _adb("-s", serial, "shell", "dumpsys", "power")
    m = re.search(r"mWakefulness=(\w+)", out)
    return (m.group(1) == "Awake") if m else True


def clear_and_lock(clear: bool = True, lock: bool = True) -> tuple[bool, str]:
    if not ADB.exists():
        return False, "The ADB tool is missing from OpenJarvis/tools/platform-tools."
    serial = _connect()
    if not serial:
        paired = _state().get("paired")
        return False, ("I can't reach the phone. " + (
            "Wireless debugging is probably off (it switches off when the phone restarts): on the phone go to "
            "Settings > System > Developer options and turn on 'Wireless debugging', then ask again. The phone "
            "needs to be on Wi-Fi or Tailscale." if paired else "The phone isn't paired yet. " + SETUP))
    done = []
    if clear:
        before = _adb("-s", serial, "shell", "ps", "-A", "-o", "NAME")[1].count("\n")
        rc, out = _adb("-s", serial, "shell", "am", "kill-all")
        after = _adb("-s", serial, "shell", "ps", "-A", "-o", "NAME")[1].count("\n")
        if rc != 0:
            return False, f"The phone refused to clear background apps ({out[:200]})."
        gone = max(0, before - after)
        done.append(f"cleared background apps ({gone} background process{'es' if gone != 1 else ''} closed)"
                    if gone else "cleared background apps")
    if lock:
        if _awake(serial):
            _adb("-s", serial, "shell", "input", "keyevent", "26")   # power key: screen off + lock
            time.sleep(1)
        done.append("locked the phone" if not _awake(serial) else "tried to lock the phone (screen still on)")
    return True, "Done: " + " and ".join(done) + "."


@ToolRegistry.register("phone_control")
class PhoneControlTool(BaseTool):
    tool_id = "phone_control"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="phone_control",
            description=(
                "Control the user's Android PHONE from the PC over ADB. action 'clear_and_lock' (default) closes "
                "the phone's background apps and then locks it - use it for 'close my phone apps and lock it', "
                "'clear my phone', 'lock my phone'. 'clear' only closes background apps; 'lock' only locks. "
                "'pair' (address, code) pairs the phone once: the user reads the 6-digit code and IP:port from "
                "Settings > Developer options > Wireless debugging > Pair device with pairing code. 'status' "
                "says if the phone is reachable; 'setup' explains the one-time setup. Background apps are closed "
                "the safe way (nothing force-stopped, messages still arrive). This is NOT lock_pc (that locks the "
                "PC)."),
            parameters={"type": "object", "properties": {
                "action": {"type": "string", "enum": ["clear_and_lock", "clear", "lock", "pair", "status", "setup"]},
                "address": {"type": "string", "description": "For pair: the IP:port shown under the pairing code."},
                "code": {"type": "string", "description": "For pair: the 6-digit Wi-Fi pairing code."}},
                "required": []},
            category="system",
        )

    def execute(self, **params: Any) -> ToolResult:
        action = str(params.get("action") or "clear_and_lock").lower()
        if action == "setup":
            return _ok(SETUP)
        if action == "pair":
            addr = re.sub(r"\s+", "", str(params.get("address") or ""))
            code = re.sub(r"\D", "", str(params.get("code") or ""))
            if not re.fullmatch(r"\d+\.\d+\.\d+\.\d+:\d+", addr) or len(code) != 6:
                return _ok("I need the pairing address (like 192.168.1.5:41234) and the 6-digit code, both shown "
                           "on the phone under Wireless debugging > Pair device with pairing code.", False)
            rc, out = _adb("pair", addr, code, timeout=25)
            if rc != 0 or "Successfully paired" not in out:
                return _ok("Pairing didn't work (" + out[:160] + "). The code changes each time the pairing "
                           "screen opens - read the current one and try again.", False)
            _save(paired=True, wifi_ip=addr.split(":")[0])
            time.sleep(2)
            serial = _connect()
            return _ok("Paired with the phone" + (" and connected. I can now clear its background apps and lock "
                                                 "it." if serial else ". It will connect the first time it's "
                                                 "needed (Wireless debugging must be on)."))
        if action == "status":
            serial = _connect()
            if not serial:
                return _ok("The phone isn't reachable right now. " + ("Turn on Wireless debugging on the phone."
                                                                      if _state().get("paired") else SETUP), False)
            _, model = _adb("-s", serial, "shell", "getprop", "ro.product.model")
            return _ok(f"Connected to the phone ({model or 'Android'}), ready to clear apps and lock it.")
        ok, text = clear_and_lock(clear=action in ("clear_and_lock", "clear"), lock=action in ("clear_and_lock",
                                                                                                "lock"))
        return _ok(text, ok)
