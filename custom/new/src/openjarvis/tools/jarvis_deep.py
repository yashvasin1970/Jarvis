"""Deep learning for Jarvis (2026-12-23): a small neural network that practises every day on what worked.

deep_trainer.py does the training in its own process; this file uses the result (a hint about which tool fits a
question), starts the daily practice and gives the user the `brain_training` tool. State: data/deep/.
"""

from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult
from openjarvis.tools._stubs import BaseTool, ToolSpec

log = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parents[4]
DIR = ROOT / "data" / "deep"
TRACES = Path.home() / ".openjarvis" / "traces.db"
_lock = threading.Lock()
_net: Any = None
_net_at = 0.0
_tools: set[str] = set()
_busy = threading.Event()


def _state() -> dict:
    try:
        return json.loads((DIR / "state.json").read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}


def _save(**kw: Any) -> None:
    with _lock:
        DIR.mkdir(parents=True, exist_ok=True)
        s = {**_state(), **kw}
        tmp = DIR / "state.tmp"
        tmp.write_text(json.dumps(s, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(DIR / "state.json")


def note_tools(agent: Any) -> None:
    """Remember which tools Jarvis has now (with their descriptions), for the trainer."""
    found = {}
    for t in getattr(agent, "_tools", None) or []:
        try:
            found[t.spec.name] = str(t.spec.description or "")[:500]
        except Exception:  # noqa: BLE001
            continue
    if len(found) < 5:
        return
    _tools.clear()
    _tools.update(found)
    DIR.mkdir(parents=True, exist_ok=True)
    (DIR / "tools.json").write_text(json.dumps(found, ensure_ascii=False, indent=1), encoding="utf-8")


def hint(text: str) -> str:
    """The tool the network is sure about for this question, or ''."""
    global _net, _net_at
    f = DIR / "net.npz"
    if not f.exists() or not _state().get("on", True):
        return ""
    from openjarvis.server.deep_trainer import NEVER, NONE, Net
    at = f.stat().st_mtime
    if _net is None or at != _net_at:
        _net, _net_at = Net(f), at
    if len(text) > 400:
        return ""
    tool, sure = _net.ask(text)
    if tool == NONE or sure < _net.sure or NEVER.search(tool) or (_tools and tool not in _tools):
        return ""
    return tool


def practise() -> dict:
    """Train now (about a minute, in its own process at low priority)."""
    if _busy.is_set():
        return {"error": "already practising"}
    _busy.set()
    try:
        if not (DIR / "tools.json").exists():
            return {"error": "Jarvis's tool list isn't ready yet; try again in a minute"}
        key = os.environ.get("NIM_API_KEY", "")
        if not key:
            try:
                key = re.search(r"nvapi-[\w-]+", (ROOT / "NVIDIA-API-KEY.txt").read_text(encoding="utf-8-sig")).group(0)
            except Exception:  # noqa: BLE001
                key = ""
        script = Path(__file__).resolve().parents[1] / "server" / "deep_trainer.py"
        r = subprocess.run([sys.executable, "-X", "utf8", str(script), str(ROOT), str(TRACES)], capture_output=True, text=True,
                           encoding="utf-8", timeout=900, env={**os.environ, "JARVIS_DEEP_KEY": key},
                           creationflags=(0x08000000 | 0x00004000) if os.name == "nt" else 0)
        line = next((x for x in r.stdout.splitlines() if x.startswith("RESULT ")), "")
        if not line:
            log.warning("Deep practice failed: %s", re.sub(r"nvapi-[\w-]+", "***", (r.stderr or "no output")[-400:]))
            return {"error": "the practice run failed; the old network stays in use"}
        out = json.loads(line[7:])
        s = _state()
        _save(best=out if out["kept"] else s.get("best"), last=out, runs=((s.get("runs") or []) + [out])[-60:])
        log.warning("Deep practice: %d real questions, score %.0f%%, %s", out["real"], out["score"] * 100,
                    "new network in use" if out["kept"] else "old network kept")
        return out
    except Exception as exc:  # noqa: BLE001
        log.warning("Deep practice failed (%s)", type(exc).__name__)
        return {"error": f"the practice run failed ({type(exc).__name__}); the old network stays in use"}
    finally:
        _busy.clear()


def daily(n: int, agent: Any = None) -> None:
    """Every minute from self_care: practise once a day, when nobody is using the PC (or by the evening anyway)."""
    if agent is not None and (n == 2 or not _tools):
        note_tools(agent)
    s = _state()
    if n < 6 or not s.get("on", True) or _busy.is_set() or time.time() - float(s.get("tried", 0)) < 20 * 3600:
        return
    from openjarvis.tools.jarvis_learn import _idle_seconds
    if _idle_seconds() < 600 and datetime.now().hour < 20:
        return
    _save(tried=time.time())
    threading.Thread(target=practise, name="deep-practice", daemon=True).start()


def _report(r: dict) -> str:
    return (f"Practised on {r['real']} of the user's real questions and {r['made']} example questions for {r['tools']} tools "
            f"in {r['seconds']:.0f} seconds. On real questions hidden from training it picked the right tool (or rightly no tool) "
            f"{r['score']:.0%} of the time. It speaks up only when sure: on {r['hint_share']:.0%} of questions, right "
            f"{r['hint_right']:.0%} of those times. " + ("This network is now in use." if r["kept"] else
                                                         "It scored lower than before, so the old network stays in use."))


@ToolRegistry.register("brain_training")
class BrainTrainingTool(BaseTool):
    tool_id = "brain_training"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="brain_training",
            description=(
                "Jarvis's own deep-learning network: it practises every day on which tool solved the user's past questions, "
                "so he picks the right tool sooner. Use for 'how is your training going', 'train your neural network / brain "
                "now', 'are you getting better', 'stop / start self training'. action: status (scores so far), train "
                "(practise now, about a minute), on, off. It does not retrain the big language model."),
            parameters={"type": "object", "properties": {
                "action": {"type": "string", "enum": ["status", "train", "on", "off"]}}, "required": []},
            category="system", timeout_seconds=930.0,
        )

    def execute(self, **p: Any) -> ToolResult:
        def ok(text: str, success: bool = True) -> ToolResult:
            return ToolResult(tool_name="brain_training", content=text, success=success)

        action = str(p.get("action") or "status").lower()
        if action in ("on", "off"):
            _save(on=action == "on")
            return ok(f"Daily deep-learning practice and its hints are now {action}.")
        if action == "train":
            r = practise()
            return ok(r["error"].capitalize() + ".", False) if r.get("error") else ok(_report(r))
        s = _state()
        if not s.get("best"):
            return ok("The network hasn't practised yet. It does so once a day when the PC is idle, or say 'train now'.")
        runs = s.get("runs") or []
        text = f"{'On' if s.get('on', True) else 'Off'}. Last practice {datetime.fromtimestamp(s['last']['at']):%d %b %H:%M}. " + _report(s["last"])
        if len(runs) > 1:
            text += " Score over time: " + ", ".join(f"{datetime.fromtimestamp(r['at']):%d %b} {r['score']:.0%}" for r in runs[-8:]) + "."
        return ok(text)
