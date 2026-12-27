# Architecture

Jarvis keeps the OpenJarvis foundation and builds separate modules around it.

```mermaid
flowchart TD
    UI["Jarvis interface<br/>chat window, voice bar, floating buddy"] --> Core["Core AI engine<br/>OpenJarvis server"]
    Core --> Router["Model router"]
    Core --> Memory["Memory manager"]
    Core --> Agents["Agent manager"]
    Core --> Ask["Permission windows"]
    Router --> NVIDIA["NVIDIA models"]
    Router --> Cloud["Gemini / OpenAI<br/>only with your own key"]
    Agents --> Research["Research"]
    Agents --> Coding["Coding"]
    Agents --> Vision["Vision"]
    Agents --> Automation["Automation"]
    Research & Coding & Vision & Automation --> Tools["Tool layer"]
    Ask --> Tools
    Tools --> PC["PC controls"]
    Tools --> Files["Files"]
    Tools --> Web["Web"]
    Tools -.planned.-> IoT["ESP32 / Arduino"]
```

## Where each part lives

Paths are inside `installer/source/jarvis-source.zip` unless they start with `app/` (that is `installer/app/`).
The project's own files can be read directly in [`custom/`](../custom).

| Part | Files |
|---|---|
| Chat window | `frontend/` |
| Voice bar and buddy | `app/voice-popup/` |
| Core engine | `src/openjarvis/server/`, `src/openjarvis/engine/` |
| Model router | `server/model_router.py`; stand-ins when a model fails: `engine/multi.py` |
| Memory manager | `server/memory_map.py`, `server/corrections.py`, `server/chat_context.py` |
| Agent manager | `tools/jarvis_helpers.py`, `tools/jarvis_council.py`, `tools/jarvis_automations.py` |
| Permission windows | `app/pc-tools/*_confirm.py` |
| Research | `tools/jarvis_create.py` |
| His own browser | `tools/jarvis_browser.py` (the job and its safety rules), `tools/jarvis_browser_page.py` (the window) |
| Question cards | `server/ask_card.py`, `frontend/src/components/Chat/AskCard.tsx` |
| Suggested next message | `server/next_message.py`, `frontend/src/lib/nextMessage.ts` |
| Coding | `tools/jarvis_dev.py`, `tools/jarvis_capable.py` |
| Vision and screen | `app/image-tools/` |
| PC controls | `app/pc-tools/pc_tools_server.py` |
| Answer checks, learning | `server/answer_check.py`, `server/deep_trainer.py` |
| Watching for freezes | `server/startup_watchdog.py`, `server/fair_share.py` (a normal share of the PC), `app/start-jarvis.ps1` |
| Voice without spaCy | `speech/word_roles.py` |
| Install, update, undo | `installer/install.ps1`, `app/restore-previous.ps1` |

## Rules for new parts

1. A new ability is its own file in `tools/` (named `jarvis_*.py`) or its own tool program in `app/`.
2. Change OpenJarvis's own files only where a new part has to be connected.
3. Anything that sends, deletes or runs something the user didn't write asks first.
4. Every new tool gets a test in `tests/`.
