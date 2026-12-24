"""Floating buddy tools (2026-12-11; the buddy itself is voice-popup/jarvis_buddy.py, drawn by the voice bar).

visual_explain  - "visually explain how a black hole works", "explain this page": a card pops up beside the
                  floating buddy with a picture (topics) or a flow diagram, plus 3-5 short steps, while Jarvis
                  explains it out loud. For the screen it uses the existing look_at_screen code (image-tools);
                  the screenshot only goes to the vision model and is never saved.
buddy_settings  - show/hide the buddy, pick its character (each has its own voice), size, quiet mode.

The tool and the buddy talk through files: data/buddy-cards/<id>.json (the buddy reads each once and deletes
it) and data/buddy.json (settings)."""

from __future__ import annotations

import json
import logging
import re
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult
from openjarvis.tools._stubs import BaseTool, ToolSpec

log = logging.getLogger(__name__)

_ROOT = Path.home() / "OpenJarvis"
CARDS = _ROOT / "data" / "buddy-cards"
SETTINGS = _ROOT / "data" / "buddy.json"
HELPER = _ROOT / "image-tools" / "buddy_helper.py"
HELPER_PY = _ROOT / "image-tools" / ".venv" / "Scripts" / "python.exe"
NO_WINDOW = 0x08000000

CHARACTERS = {"orb": "Jarvis orb", "robot": "Little robot", "sprite": "Pip the sprite", "ring": "Halo ring"}
SIZES = {"normal": "normal", "small": "small", "cursor": "tiny, following the mouse"}

CARD_PROMPT = (
    "You make a small visual explainer card for a beginner. Reply with ONLY one JSON object, no markdown:\n"
    '{"title": "...", "flow": ["...", "..."], "steps": ["...", "..."], "picture": "...", "say": "..."}\n'
    "- title: 3 to 7 words.\n"
    "- flow: 3 to 5 labels of at most 3 words each, the main stages or parts in order (drawn as boxes "
    "with arrows).\n"
    "- steps: 3 to 5 short steps in plain simple English, each at most 16 words.\n"
    "- picture: {picture_rule}\n"
    "- say: one or two short natural spoken sentences PER STEP, in the steps' order, that teach it (no "
    "lists, no markdown).\n"
    "Be accurate. If the request is about the user's screen, only use what the screen description says.")
PICTURE_RULE = ("40-80 words describing ONE clear educational illustration of the subject for an image "
                "generator: dark background, glowing blue accents, clean and simple, NO text, letters, "
                "numbers or labels, no real people.")


def _ok(name: str, text: str, success: bool = True) -> ToolResult:
    return ToolResult(tool_name=name, content=text, success=success)


def _helper(*args: str, timeout: float) -> dict:
    if not HELPER_PY.exists() or not HELPER.exists():
        raise RuntimeError("the picture/screen part of Jarvis (image-tools) is missing")
    r = subprocess.run([str(HELPER_PY), "-I", str(HELPER), *args], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=timeout, creationflags=NO_WINDOW)
    try:
        return json.loads((r.stdout or "").strip().splitlines()[-1])
    except (ValueError, IndexError):
        raise RuntimeError("helper failed" + (f" ({r.stderr.strip()[-200:]})" if r.stderr else "")) from None


def _write_card(card: dict, name: str) -> None:
    CARDS.mkdir(parents=True, exist_ok=True)
    tmp = CARDS / f"{name}.tmp"
    tmp.write_text(json.dumps(card), encoding="utf-8")
    tmp.replace(CARDS / f"{name}.json")              # whole file at once: the buddy never reads half


def _parse(text: str) -> dict:
    text = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S)
    text = re.sub(r"^.*</think>", "", text, flags=re.S)
    m = re.search(r"\{.*\}", text, re.S)
    try:
        data = json.loads(m.group(0)) if m else {}
    except ValueError:
        data = {}
    clean = lambda v: re.sub(r"\s+", " ", str(v)).strip(" -*#")  # noqa: E731
    return {"title": clean(data.get("title") or "")[:80],
            "flow": [clean(x)[:28] for x in (data.get("flow") or []) if clean(x)][:5],
            "steps": [clean(x)[:160] for x in (data.get("steps") or []) if clean(x)][:5],
            "picture": clean(data.get("picture") or "")[:900],
            "say": clean(data.get("say") or "")[:1200]}


def _draw_picture(card: dict, prompt: str) -> None:
    """Background: make the picture, then send the card again with it (the buddy swaps it in)."""
    out = CARDS / f"{card['id']}.jpg"
    update = dict(card, pending_picture=False, update=True)
    try:
        res = _helper("picture", prompt, str(out), timeout=100)
        if res.get("ok") and out.exists():
            update["image"] = str(out)
        else:
            log.info("visual_explain: no picture (%s)", res.get("error"))
    except Exception as exc:  # noqa: BLE001
        log.info("visual_explain: picture failed (%s)", exc)
    _write_card(update, f"{card['id']}-update")


@ToolRegistry.register("visual_explain")
class VisualExplainTool(BaseTool):
    tool_id = "visual_explain"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="visual_explain",
            description=(
                "TEACH a topic on the user's PC screen: a small lesson board (a picture or flow diagram plus "
                "3-5 short steps) appears right on the screen and the floating robot buddy walks over to it and "
                "teaches it, pointing at each step as you say it. Use it whenever the user at the PC asks to "
                "explain or teach something: 'explain ...', 'teach me ...', 'how does ... work', 'what is ... "
                "(explain it)', 'visually explain ...', or 'explain this page/screen/window' (then "
                "about='screen': it looks at their screen itself, don't ask what is on it). Never make a web "
                "page or open a browser to explain something. After it returns, teach it out loud: go through "
                "the board's steps IN ORDER, one or two short sentences per step (the robot highlights each "
                "step as you reach it); don't read them word for word or describe the board's layout."),
            parameters={"type": "object", "properties": {
                "topic": {"type": "string", "description": "What to explain, e.g. 'how a black hole forms'. "
                                                           "For about='screen', the user's question (may be "
                                                           "empty)."},
                "about": {"type": "string", "enum": ["topic", "screen"],
                          "description": "'screen' to explain what is on the user's screen right now."},
                "picture": {"type": "boolean", "description": "Draw a picture for a topic (default true). "
                                                              "Screen cards use a diagram."}},
                "required": []},
            category="system",
        )

    def execute(self, **params: Any) -> ToolResult:
        from openjarvis.server import command_router as cr

        topic = str(params.get("topic") or "").strip()
        about = str(params.get("about") or "topic").lower()
        if about != "screen" and re.search(r"\b(this|my) (page|screen|window|tab|site|website)\b", topic, re.I):
            about = "screen"
        want_picture = params.get("picture", True) not in (False, "false", "no", 0) and about != "screen"
        if about != "screen" and not topic:
            return _ok("visual_explain", "Tell me what to explain, e.g. 'visually explain how rainbows form'.",
                       False)
        if about == "screen":
            q = ("Explain to a beginner what this screen/page is and how it works or what it is about: its main "
                 "parts and what the user can do here. Be concrete, 120-200 words."
                 + (f" The user's question: {topic}" if topic else ""))
            try:
                seen = _helper("look", q, timeout=150).get("text") or ""
            except Exception as exc:  # noqa: BLE001
                return _ok("visual_explain", f"I couldn't look at the screen right now ({exc}).", False)
            if not seen or seen.startswith("Couldn't look"):
                return _ok("visual_explain", seen or "I couldn't see the screen just now.", False)
            user = f"Make the card about the user's screen.\nWhat the screen shows:\n{seen}"
            if topic:
                user += f"\nThe user's question: {topic}"
            rule = 'leave it as "" (screen cards use the flow diagram).'
        else:
            user = f"Make the card about: {topic}"
            rule = PICTURE_RULE if want_picture else 'leave it as "".'
        try:
            data = {"steps": []}
            for _try in range(2):                      # (a thinking model can use up its room: more room, one retry)
                data = _parse(cr._ask_llm(CARD_PROMPT.replace("{picture_rule}", rule), user, max_tokens=3500))
                if data["steps"]:
                    break
        except Exception as exc:  # noqa: BLE001
            return _ok("visual_explain", f"I couldn't make the card right now ({exc.__class__.__name__}).", False)
        if not data["steps"]:
            return _ok("visual_explain", "I couldn't make the card right now; please try once more.", False)
        # The spoken lesson must cover every step on the board, in order (the highlight follows it); when the
        # model's script is thinner than the board, teach straight from the steps.
        n_said = len([x for x in re.split(r"(?<=[.!?])\s+", data["say"]) if len(x.split()) > 2])
        if n_said < len(data["steps"]):
            links = ["First", "Then", "Next", "After that", "Finally"]
            parts = []
            for i, st in enumerate(data["steps"]):
                link = links[i] if i < len(data["steps"]) - 1 else "Finally"
                st = st.rstrip(".!") + "."
                parts.append(f"{link}, {st[0].lower() + st[1:] if st[:2] != st[:2].upper() else st}")
            data["say"] = (f"Let's look at {data['title'].lower()}. " if data["title"] else "") + " ".join(parts)
        cid = time.strftime("card-%Y%m%d-%H%M%S") + f"-{int(time.time() * 1000) % 1000:03d}"
        card = {"id": cid, "title": data["title"] or (topic[:60] if topic else "What's on your screen"),
                "flow": data["flow"], "steps": data["steps"], "image": "",
                "pending_picture": bool(want_picture and data["picture"]), "say": data["say"]}
        _write_card(card, cid)
        if card["pending_picture"]:
            prompt = data["picture"] + " Clean educational illustration, dark navy background, glowing blue " \
                                       "highlights, no text."
            threading.Thread(target=_draw_picture, args=(card, prompt), daemon=True,
                             name="visual-explain-picture").start()
        steps = " ".join(f"{i}) {s}" for i, s in enumerate(card["steps"], 1))
        on = True
        try:
            on = bool(json.loads(SETTINGS.read_text(encoding="utf-8")).get("on", True))
        except (OSError, ValueError):
            pass
        return _ok("visual_explain",
                   f"The lesson board '{card['title']}' is now on the user's screen"
                   + (" and the buddy is walking over to teach it" if on else "")
                   + (" (its picture appears in a few seconds)" if card["pending_picture"] else "")
                   + f". Steps on it: {steps}. YOUR ANSWER must be this lesson, said out loud (keep every step, "
                   "in order, so the highlight on the board follows you; you may reword it lightly, no lists or "
                   f"markdown, nothing before it): {data['say'] or steps}")


@ToolRegistry.register("buddy_settings")
class BuddySettingsTool(BaseTool):
    tool_id = "buddy_settings"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="buddy_settings",
            description=(
                "Change the floating Jarvis buddy (the small character that floats over every app), or play a game with it (play_game: 'lets play tic-tac-toe', 'rock paper scissors with me'). "
                "show=true/false shows or hides it ('show my buddy', 'hide the buddy'). character: 'orb' "
                "(Jarvis orb, normal voice), 'robot' (Little robot), 'sprite' (Pip the sprite, a small "
                "creature), 'ring' (Halo ring) - each has its own voice. size: 'normal', 'small' or 'cursor' "
                "(tiny, follows the mouse). quiet=true: answers appear in a speech bubble and nothing is "
                "spoken aloud; quiet=false speaks again. popups=true/false turns all the buddy's little pop-ups on or off "
                "(reminders coming up, low battery, take-a-break, today-I-learned); popup_reminders / popup_battery / "
                "popup_breaks / popup_learned turn one kind on or off. wander=true/false lets him stroll around "
                "the screen and sit on windows now and then (or stay put). Files dragged onto the buddy get "
                "explained. seasonal=true/false turns his hats on or off (Santa hat in December, party hat at "
                "New Year and on the user's birthday, headband + good luck on exam days). birthday='MM-DD' sets "
                "the user's birthday for the party hat. highlight: 'chip' (when the user highlights text anywhere, an "
                "'Explain this' button appears; clicking it makes a lesson card the buddy teaches), 'auto' (explain "
                "every highlight right away) or 'off'. word_help, weather, app_react, sounds, dance, learn_screen, friends (a friend robot visits now and then), mood_colours (orange glow late at night, green when something is finished): true/false for the "
                "double-click word meanings, dressing for the weather (umbrella/shades/scarf), reacting "
                "to apps (VS Code cheer, YouTube popcorn, hiding during online exams), his little sounds and dancing when music plays. "
                "Double-clicking the buddy makes him do a tornado trick. With no arguments it says the current settings. (Right-clicking the "
                "buddy also has quick actions: explain my screen, flash cards, what's on today, explain what I "
                "copied.)"),
            parameters={"type": "object", "properties": {
                "show": {"type": "boolean"},
                "character": {"type": "string", "enum": list(CHARACTERS)},
                "size": {"type": "string", "enum": list(SIZES)},
                "quiet": {"type": "boolean"},
                "popups": {"type": "boolean"},
                "popup_reminders": {"type": "boolean"},
                "popup_battery": {"type": "boolean"},
                "popup_breaks": {"type": "boolean"},
                "popup_learned": {"type": "boolean"},
                "wander": {"type": "boolean"},
                "seasonal": {"type": "boolean"},
                "highlight": {"type": "string", "enum": ["chip", "auto", "off"]},
                "word_help": {"type": "boolean"},
                "weather": {"type": "boolean"},
                "app_react": {"type": "boolean"},
                "sounds": {"type": "boolean"},
                "dance": {"type": "boolean"},
                "learn_screen": {"type": "boolean"},
                "friends": {"type": "boolean"},
                "mood_colours": {"type": "boolean"},
                "play_game": {"type": "string", "enum": ["tictactoe", "rps"],
                              "description": "Start a game with the buddy on screen: tic-tac-toe or "
                                             "rock-paper-scissors (the user clicks to play)."},
                "birthday": {"type": "string", "description": "MM-DD, e.g. '03-21'"}},
                "required": []},
            category="system",
        )

    def execute(self, **params: Any) -> ToolResult:
        if params.get("play_game"):                    # "let's play tic-tac-toe" (2026-12-15)
            game = "rps" if params["play_game"] == "rps" else "ttt"
            (_ROOT / "data" / "buddy-game.json").write_text(json.dumps({"game": game, "t": time.time()}),
                                                            encoding="utf-8")
            return _ok("buddy_settings", ("Rock, paper, scissors" if game == "rps" else "Tic-tac-toe")
                       + " is open next to the buddy - the user clicks to play. Say something short and fun.")
        try:
            data = json.loads(SETTINGS.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        data.setdefault("on", True)
        data.setdefault("size", "normal")
        data.setdefault("character", "orb")
        data.setdefault("quiet", False)
        b = lambda v: v if isinstance(v, bool) else str(v).lower() in ("true", "1", "yes", "on")  # noqa: E731
        changed = []
        if params.get("show") is not None:
            data["on"] = b(params["show"])
            changed.append("shown" if data["on"] else "hidden")
        if params.get("character") in CHARACTERS:
            data["character"] = params["character"]
            changed.append(f"now {CHARACTERS[data['character']]}")
        if params.get("size") in SIZES:
            data["size"] = params["size"]
            changed.append(f"size {SIZES[data['size']]}")
            data["on"] = True
        if params.get("quiet") is not None:
            data["quiet"] = b(params["quiet"])
            changed.append("quiet mode " + ("on (answers in a bubble, no voice)" if data["quiet"] else "off"))
        nd = data.get("nudges") if isinstance(data.get("nudges"), dict) else {}
        nd = {k: bool(nd.get(k, True)) for k in ("reminders", "battery", "breaks", "learned")}
        if params.get("popups") is not None:
            nd = {k: b(params["popups"]) for k in nd}
            changed.append("pop-ups " + ("on" if b(params["popups"]) else "off"))
        for k in ("reminders", "battery", "breaks", "learned"):
            if params.get(f"popup_{k}") is not None:
                nd[k] = b(params[f"popup_{k}"])
                changed.append(f"{k} pop-ups " + ("on" if nd[k] else "off"))
        data["nudges"] = nd
        if params.get("wander") is not None:
            data["explore"] = b(params["wander"])
            changed.append("wandering " + ("on" if data["explore"] else "off"))
        if params.get("seasonal") is not None:
            data["seasonal"] = b(params["seasonal"])
            changed.append("seasonal hats " + ("on" if data["seasonal"] else "off"))
        if params.get("highlight") in ("chip", "auto", "off"):
            data["highlight"] = params["highlight"]
            changed.append({"chip": "highlights show an Explain button", "auto": "highlights are explained "
                            "right away", "off": "highlight explaining off"}[data["highlight"]])
        for key, label in (("word_help", "word meanings"), ("weather", "weather looks"),
                           ("app_react", "app reactions"), ("sounds", "sounds"),
                           ("dance", "dancing to music"), ("learn_screen", "learning about you from the screen"),
                           ("friends", "friend visits"), ("mood_colours", "mood colours")):
            if params.get(key) is not None:
                data[key] = b(params[key])
                changed.append(f"{label} " + ("on" if data[key] else "off"))
        bd = str(params.get("birthday") or "").strip()
        if bd:
            m = re.search(r"(\d{1,2})-(\d{1,2})$", bd)
            if not m or not (1 <= int(m.group(1)) <= 12 and 1 <= int(m.group(2)) <= 31):
                return _ok("buddy_settings", "Give the birthday as MM-DD, e.g. 03-21.", False)
            data["birthday"] = f"{int(m.group(1)):02d}-{int(m.group(2)):02d}"
            changed.append(f"birthday {data['birthday']} (party hat that day)")
        if changed:
            try:
                SETTINGS.parent.mkdir(parents=True, exist_ok=True)
                tmp = SETTINGS.with_suffix(".tmp")
                tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
                tmp.replace(SETTINGS)
            except OSError as exc:
                return _ok("buddy_settings", f"Couldn't change the buddy ({exc}).", False)
            return _ok("buddy_settings", "Buddy updated: " + ", ".join(changed) + ". It applies within a second.")
        return _ok("buddy_settings",
                   f"The buddy is {'shown' if data['on'] else 'hidden'}; character {CHARACTERS.get(data['character'])}"
                   f", size {SIZES.get(data['size'])}, quiet mode {'on' if data['quiet'] else 'off'}; pop-ups: "
                   + ", ".join(f"{k} {'on' if v else 'off'}" for k, v in nd.items())
                   + f"; wandering {'on' if data.get('explore', True) else 'off'}; highlights: "
                   + str(data.get("highlight", "chip")) + ".")


# ---------------------------------------------------------------------------------------------------------
# Flash cards from the screen (2026-12-11, the user: "when i ask to create a flash card make him look at the
# screen and create them"). The buddy shows it: the robot peers at the screen ("look"), then holds up a card
# he is writing ("cards"). The screenshot only goes to the vision model (look_at_screen code), never saved.
ACTIVITY = _ROOT / "data" / "buddy-activity"

READ_SCREEN_Q = (
    "The user wants to make study flash cards from what is on their screen. Write out ALL the study material "
    "visible on the screen in full detail: every heading, definition, fact, term, formula, date, name, number, "
    "list item and example, as close to word for word as you can. Ignore menus, toolbars, ads, tabs and other "
    "app chrome. If the screen shows no study material, say what it shows in one sentence.")
CARDS_PROMPT = (
    "You write study flash cards. Reply with ONLY one JSON object, no markdown:\n"
    '{"title": "...", "cards": [{"front": "...", "back": "..."}]}\n'
    "- title: 2 to 6 words naming the subject.\n"
    "- Each card tests ONE fact or idea: a short question or term on the front, a short accurate answer "
    "(at most about 25 words) on the back.\n"
    "- Use only the screen material when it has study content; cover EVERY important point (definitions, "
    "equations, stages, names, numbers), usually 8 to 20 cards. Fix obvious OCR slips (e.g. C02 -> CO2). Plain text only: no LaTeX or markdown (write arrows as ->).\n"
    "- If the user named a topic and the screen is not about it, write correct cards on that topic from your "
    "own knowledge instead, and set \"from_screen\": false.\n"
    "- If the screen has no study material and no topic was named, return {\"cards\": []}.")


def _set_activity(what: str | None) -> None:
    try:
        if what:
            ACTIVITY.parent.mkdir(parents=True, exist_ok=True)
            ACTIVITY.write_text(what, encoding="utf-8")
        else:
            ACTIVITY.unlink(missing_ok=True)
    except OSError:
        pass


def _parse_cards(text: str) -> tuple[str, list[dict], bool]:
    text = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S)
    m = re.search(r"\{.*\}", text, re.S)
    try:
        data = json.loads(m.group(0)) if m else {}
    except ValueError:
        data = {}
    clean = lambda v: re.sub(r"\s+", " ", str(v)).strip()  # noqa: E731
    cards = [{"front": clean(c.get("front", ""))[:300], "back": clean(c.get("back", ""))[:500]}
             for c in (data.get("cards") or []) if isinstance(c, dict)]
    cards = [c for c in cards if c["front"] and c["back"]]
    return clean(data.get("title") or "")[:60], cards, data.get("from_screen", True) is not False


@ToolRegistry.register("screen_flashcards")
class ScreenFlashcardsTool(BaseTool):
    tool_id = "screen_flashcards"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="screen_flashcards",
            description=(
                "Make study flash cards FROM WHAT IS ON THE USER'S SCREEN: the floating buddy looks at the screen, "
                "reads the notes/page/slides there and writes the cards, then the flip-card page opens (saved in "
                "JARVIS\\Study, also in the phone app). Use this whenever the user at the PC asks to create / make "
                "flash cards and did NOT paste or attach the material themselves (e.g. 'make flash cards', 'make "
                "flash cards from this', 'flash cards on this chapter'). Pass their topic if they named one; if "
                "the screen isn't about it, cards on that topic are written from knowledge instead."),
            parameters={"type": "object", "properties": {
                "topic": {"type": "string", "description": "Topic the user named, if any (may be empty)."},
                "count": {"type": "integer", "description": "How many cards (default: as many as the material "
                                                            "needs, usually 8-20)."}},
                "required": []},
            category="study",
        )

    def execute(self, **params: Any) -> ToolResult:
        from openjarvis.server import command_router as cr
        from openjarvis.tools.jarvis_study import MakeFlashcardsTool

        topic = str(params.get("topic") or "").strip()
        try:
            count = max(3, min(40, int(params.get("count") or 0))) if params.get("count") else 0
        except (TypeError, ValueError):
            count = 0
        try:
            _set_activity("look")
            time.sleep(1.2)                               # let the user see him turn to the screen
            try:
                seen = _helper("read", READ_SCREEN_Q, timeout=200).get("text") or ""
            except Exception as exc:  # noqa: BLE001
                seen = f"Couldn't look ({exc})"
            screen_ok = bool(seen) and not seen.startswith("Couldn't look")
            if not screen_ok and not topic:
                return _ok("screen_flashcards", "I couldn't read the screen just now (" + (seen or "no answer")
                           + "). Tell the user, and offer to make the cards from a topic they name or text they "
                             "copy (read_clipboard).", False)
            _set_activity("cards")
            user = (f"What the screen shows:\n{seen}\n" if screen_ok else "The screen could not be read.\n")
            if topic:
                user += f"\nThe user's topic: {topic}"
            if count:
                user += f"\nMake exactly {count} cards."
            try:
                title, cards, from_screen = _parse_cards(cr._ask_llm(CARDS_PROMPT, user, max_tokens=3000))
            except Exception as exc:  # noqa: BLE001
                return _ok("screen_flashcards", f"I couldn't write the cards right now ({exc.__class__.__name__}).",
                           False)
            if not cards:
                return _ok("screen_flashcards", "The screen doesn't show study material I can make cards from"
                           + (f" (it shows: {seen[:200]})" if screen_ok else "") + ". Ask the user to open their "
                           "notes or page, or name a topic.", False)
            res = MakeFlashcardsTool().execute(title=title or topic or "Screen notes", cards=cards, open=True)
            where = "from what's on the screen" if (screen_ok and from_screen) else \
                    f"on {topic} from my own knowledge (the screen wasn't about it)" if topic else "from the screen"
            res.content = f"Made {len(cards)} flash cards {where}. " + res.content
            return res
        finally:
            _set_activity(None)


# "Show me where" (2026-12-15): the buddy flies to a button / menu / tab in the app in front and points at it with a
# glowing arrow. The buddy finds it by its visible name with Windows UI Automation (what screen readers use) - no
# picture of the screen is taken. Talks to the buddy through data/buddy-point.json and buddy-point-result.json.
POINT_REQ = _ROOT / "data" / "buddy-point.json"
POINT_RES = _ROOT / "data" / "buddy-point-result.json"


@ToolRegistry.register("point_at_screen")
class PointAtScreenTool(BaseTool):
    tool_id = "point_at_screen"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="point_at_screen",
            description=(
                "Make the floating buddy POINT at something on the user's screen with a glowing arrow: a button, "
                "menu, tab, link, box or label in the app in front, found by the words shown on it. Use it when the "
                "user asks 'where is X', 'show me where', 'which button do I press', 'point at it', or while "
                "explaining steps in an app (point at the next thing to click). target = the words on the thing "
                "(e.g. 'Save', 'File', 'Insert', 'Sign in'). If it isn't found you get the names that ARE on "
                "screen - pick the closest one and call again."),
            parameters={"type": "object", "properties": {
                "target": {"type": "string", "description": "The words shown on the button/menu/tab/link."}},
                "required": ["target"]},
            category="system",
        )

    def execute(self, **params: Any) -> ToolResult:
        import uuid

        target = " ".join(str(params.get("target") or "").split())[:80]
        if not target:
            return _ok("point_at_screen", "Say what to point at (the words on it).", False)
        rid = uuid.uuid4().hex[:10]
        try:
            POINT_RES.unlink(missing_ok=True)
            POINT_REQ.write_text(json.dumps({"id": rid, "target": target, "t": time.time()}), encoding="utf-8")
        except OSError as exc:
            return _ok("point_at_screen", f"Couldn't reach the buddy: {exc}", False)
        end = time.time() + 8
        res = None
        while time.time() < end:
            time.sleep(0.2)
            try:
                r = json.loads(POINT_RES.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                continue
            if r.get("id") == rid:
                res = r
                break
        try:
            POINT_RES.unlink(missing_ok=True)
        except OSError:
            pass
        if res is None:
            return _ok("point_at_screen", "The buddy didn't answer (is the voice bar with the buddy running?).",
                       False)
        if res.get("found"):
            return _ok("point_at_screen",
                       f"The buddy is pointing at '{res['found']}' ({res.get('kind', 'item')}) in {res.get('app')}. "
                       "Tell the user briefly it's where the arrow points.")
        seen = ", ".join(f"'{n}'" for n in (res.get("names") or [])[:30])
        return _ok("point_at_screen",
                   f"Couldn't find '{target}' in {res.get('app') or 'the app in front'}. "
                   + (f"Things on screen there: {seen}." if seen else "Nothing readable was found there."), False)
