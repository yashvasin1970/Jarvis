# This project's own code

Made automatically from the source in the installer, so upstream OpenJarvis and this project's work can be told apart.

- **Upstream:** [OpenJarvis at 324c9c3ac6](https://github.com/open-jarvis/OpenJarvis/tree/324c9c3ac61bff07a0d99b715a7511dcd78600c4)
- **New files:** 91, in [`new/`](new)
- **Changed upstream files:** 82, in [`changes-to-openjarvis.patch`](changes-to-openjarvis.patch)
- **Separate programs** (voice bar, buddy, PC, picture and Google tools) are in [`installer/app/`](../Jarvis%20for%20GitHub/installer/app)

These are copies for reading. The installer uses `installer/source/jarvis-source.zip`.

## New files

### `frontend/src/components`

| File | What it does |
|---|---|
| [`JarvisMark.tsx`](new/frontend/src/components/JarvisMark.tsx) | The Jarvis logo |
| [`WorkingOrb.tsx`](new/frontend/src/components/WorkingOrb.tsx) | The small orb shown while Jarvis works |

### `frontend/src/components/Chat`

| File | What it does |
|---|---|
| [`AnswerTimer.test.tsx`](new/frontend/src/components/Chat/AnswerTimer.test.tsx) |  |
| [`AnswerTimer.tsx`](new/frontend/src/components/Chat/AnswerTimer.tsx) |  |
| [`AskCard.test.tsx`](new/frontend/src/components/Chat/AskCard.test.tsx) |  |
| [`AskCard.tsx`](new/frontend/src/components/Chat/AskCard.tsx) |  |
| [`ChatHeader.tsx`](new/frontend/src/components/Chat/ChatHeader.tsx) | Top bar of the chat |
| [`CommandStrip.tsx`](new/frontend/src/components/Chat/CommandStrip.tsx) | Command center strip on the home screen |
| [`HomeHud.tsx`](new/frontend/src/components/Chat/HomeHud.tsx) | Home screen in the command-center look |
| [`LiveSteps.test.tsx`](new/frontend/src/components/Chat/LiveSteps.test.tsx) |  |
| [`LiveSteps.tsx`](new/frontend/src/components/Chat/LiveSteps.tsx) |  |
| [`QuickButtons.tsx`](new/frontend/src/components/Chat/QuickButtons.tsx) | The quick buttons, which Jarvis can change on request |
| [`SpeakingOrb.tsx`](new/frontend/src/components/Chat/SpeakingOrb.tsx) | The orb that moves while Jarvis speaks |
| [`VisionIcons.tsx`](new/frontend/src/components/Chat/VisionIcons.tsx) | Icons for the screen and picture buttons |

### `frontend/src/components/Command`

| File | What it does |
|---|---|
| [`CommandTile.tsx`](new/frontend/src/components/Command/CommandTile.tsx) | One tile of the Command center |

### `frontend/src/components/Sidebar`

| File | What it does |
|---|---|
| [`Rail.test.tsx`](new/frontend/src/components/Sidebar/Rail.test.tsx) |  |
| [`Rail.tsx`](new/frontend/src/components/Sidebar/Rail.tsx) | the places you can go have their own slim bar on the left edge that is always there |

### `frontend/src/lib`

| File | What it does |
|---|---|
| [`askCard.test.ts`](new/frontend/src/lib/askCard.test.ts) |  |
| [`askCard.ts`](new/frontend/src/lib/askCard.ts) | a question with options A, B, C at the end of an answer. |
| [`chatControls.ts`](new/frontend/src/lib/chatControls.ts) | Edit a message and answer again |
| [`chatSync.ts`](new/frontend/src/lib/chatSync.ts) | Continue a chat on the phone |
| [`command.ts`](new/frontend/src/lib/command.ts) | Data for the Command center |
| [`model-name.ts`](new/frontend/src/lib/model-name.ts) | Readable names for AI models |
| [`nextMessage.test.ts`](new/frontend/src/lib/nextMessage.test.ts) |  |
| [`nextMessage.ts`](new/frontend/src/lib/nextMessage.ts) | The grey suggestion in the message box |
| [`screenAnswer.ts`](new/frontend/src/lib/screenAnswer.ts) | Answers about the screen |
| [`toolLabels.ts`](new/frontend/src/lib/toolLabels.ts) | Readable names for tools |
| [`voiceMode.ts`](new/frontend/src/lib/voiceMode.ts) | Voice conversation inside the app |

### `frontend/src/pages`

| File | What it does |
|---|---|
| [`CommandCenterPage.tsx`](new/frontend/src/pages/CommandCenterPage.tsx) | The Command center page |
| [`ScreenAnswerPage.tsx`](new/frontend/src/pages/ScreenAnswerPage.tsx) | The answer window for screen questions |

### `frontend/src/styles`

| File | What it does |
|---|---|
| [`calm.css`](new/frontend/src/styles/calm.css) | the "Calm" look. |

### `src/openjarvis`

| File | What it does |
|---|---|
| [`_python_backends.py`](new/src/openjarvis/_python_backends.py) | Plain Python stand-ins for the compiled ``openjarvis_rust`` extension (local, 2027-01-02). |

### `src/openjarvis/server`

| File | What it does |
|---|---|
| [`answer_check.py`](new/src/openjarvis/server/answer_check.py) | Double-check hard answers with a second, different AI model. |
| [`answer_plan.py`](new/src/openjarvis/server/answer_plan.py) | The live list of steps under an answer while Jarvis works on it. |
| [`apps_page.html`](new/src/openjarvis/server/apps_page.html) | The page with mini apps Jarvis made |
| [`ask_card.py`](new/src/openjarvis/server/ask_card.py) | Question cards |
| [`attachments_router.py`](new/src/openjarvis/server/attachments_router.py) | Files added to a chat |
| [`chat_context.py`](new/src/openjarvis/server/chat_context.py) | Two kinds of context for each chat message. |
| [`chat_sync_router.py`](new/src/openjarvis/server/chat_sync_router.py) | Chats shared between the PC and the phone. |
| [`cloud_copy.py`](new/src/openjarvis/server/cloud_copy.py) | A copy of the user's memory, notes and recent email for the phone app, so Jarvis knows them with the PC off. |
| [`command_router.py`](new/src/openjarvis/server/command_router.py) | Data for the Command center |
| [`corrections.py`](new/src/openjarvis/server/corrections.py) | Learn permanently from the user's corrections. |
| [`deep_trainer.py`](new/src/openjarvis/server/deep_trainer.py) | Jarvis's own neural network, trained on this PC from what worked. |
| [`fair_share.py`](new/src/openjarvis/server/fair_share.py) | A normal share of the PC for Jarvis. |
| [`lite_router.py`](new/src/openjarvis/server/lite_router.py) | Jarvis Lite (the phone app) controlling this PC and swapping files with it. |
| [`memory_map.py`](new/src/openjarvis/server/memory_map.py) | Memory map. |
| [`memory_map_page.html`](new/src/openjarvis/server/memory_map_page.html) | The memory map page |
| [`model_router.py`](new/src/openjarvis/server/model_router.py) | Automatic model choice for each chat message, learned from the user. |
| [`next_message.py`](new/src/openjarvis/server/next_message.py) | The grey suggestion in the message box |
| [`screen_window_router.py`](new/src/openjarvis/server/screen_window_router.py) | The answer window for screen questions |
| [`self_care.py`](new/src/openjarvis/server/self_care.py) | Jarvis looking after himself. |
| [`skills_page.html`](new/src/openjarvis/server/skills_page.html) | The skills page |
| [`startup_watchdog.py`](new/src/openjarvis/server/startup_watchdog.py) | a start-up watchdog for Jarvis's server. |
| [`win_accept_fix.py`](new/src/openjarvis/server/win_accept_fix.py) | keep Jarvis's web server listening on Windows. |

### `src/openjarvis/speech`

| File | What it does |
|---|---|
| [`word_roles.py`](new/src/openjarvis/speech/word_roles.py) | Splits a sentence into words and says what each word does in it, for Jarvis's voice. |

### `src/openjarvis/tools`

| File | What it does |
|---|---|
| [`_zip_read.py`](new/src/openjarvis/tools/_zip_read.py) | Reads Office files, which are zip files inside |
| [`jarvis_apps.py`](new/src/openjarvis/tools/jarvis_apps.py) | Connect apps the easy way |
| [`jarvis_automations.py`](new/src/openjarvis/tools/jarvis_automations.py) | "When X happens, do Y" rules |
| [`jarvis_browser.py`](new/src/openjarvis/tools/jarvis_browser.py) | web_task |
| [`jarvis_browser_page.py`](new/src/openjarvis/tools/jarvis_browser_page.py) | Jarvis's own web browser |
| [`jarvis_buddy.py`](new/src/openjarvis/tools/jarvis_buddy.py) | Floating buddy tools. |
| [`jarvis_calls.py`](new/src/openjarvis/tools/jarvis_calls.py) | Rings the phone with news and reports missed calls |
| [`jarvis_capable.py`](new/src/openjarvis/tools/jarvis_capable.py) | Six abilities that bring Jarvis closer to the top AI models, on the free NVIDIA models. |
| [`jarvis_coach.py`](new/src/openjarvis/tools/jarvis_coach.py) | Study coach with spaced repetition |
| [`jarvis_council.py`](new/src/openjarvis/tools/jarvis_council.py) | Asks three AI models and combines their answers |
| [`jarvis_create.py`](new/src/openjarvis/tools/jarvis_create.py) | Research reports, podcasts and mini apps |
| [`jarvis_deep.py`](new/src/openjarvis/tools/jarvis_deep.py) | Trains his own small neural network |
| [`jarvis_dev.py`](new/src/openjarvis/tools/jarvis_dev.py) | Developer mode |
| [`jarvis_extra.py`](new/src/openjarvis/tools/jarvis_extra.py) | File converter + summaries. |
| [`jarvis_extras.py`](new/src/openjarvis/tools/jarvis_extras.py) | C programs, YouTube notes, self-check and weekly report |
| [`jarvis_helpers.py`](new/src/openjarvis/tools/jarvis_helpers.py) | Jarvis's own helpers |
| [`jarvis_learn.py`](new/src/openjarvis/tools/jarvis_learn.py) | Daily learning |
| [`jarvis_memory.py`](new/src/openjarvis/tools/jarvis_memory.py) | Looks things up in the memory map and adds to it |
| [`jarvis_more.py`](new/src/openjarvis/tools/jarvis_more.py) | Notes search, study plans, file tidying, backups and deadlines |
| [`jarvis_phone.py`](new/src/openjarvis/tools/jarvis_phone.py) | Controls an Android phone |
| [`jarvis_self_air_quality.py`](new/src/openjarvis/tools/jarvis_self_air_quality.py) | Native, key-less air quality tool backed by Open-Meteo's Air Quality API. |
| [`jarvis_self_coin_flip.py`](new/src/openjarvis/tools/jarvis_self_coin_flip.py) | Flips a coin |
| [`jarvis_self_days_until.py`](new/src/openjarvis/tools/jarvis_self_days_until.py) | Counts the days until a date |
| [`jarvis_self_follow_topic.py`](new/src/openjarvis/tools/jarvis_self_follow_topic.py) | follow_topic |
| [`jarvis_self_installed_apps.py`](new/src/openjarvis/tools/jarvis_self_installed_apps.py) |  |
| [`jarvis_self_network_status.py`](new/src/openjarvis/tools/jarvis_self_network_status.py) |  |
| [`jarvis_self_pick_random.py`](new/src/openjarvis/tools/jarvis_self_pick_random.py) | Picks one of several options |
| [`jarvis_self_qr.py`](new/src/openjarvis/tools/jarvis_self_qr.py) | jarvis_self_qr |
| [`jarvis_self_reflect.py`](new/src/openjarvis/tools/jarvis_self_reflect.py) | Looks back at how recent work went |
| [`jarvis_self_roll_dice.py`](new/src/openjarvis/tools/jarvis_self_roll_dice.py) | Rolls dice |
| [`jarvis_self_system.py`](new/src/openjarvis/tools/jarvis_self_system.py) | Shows processor, memory and disk use |
| [`jarvis_skills.py`](new/src/openjarvis/tools/jarvis_skills.py) | Skills, like Claude's |
| [`jarvis_study.py`](new/src/openjarvis/tools/jarvis_study.py) | Study helper. |
| [`jarvis_terminal.py`](new/src/openjarvis/tools/jarvis_terminal.py) | Jarvis's own terminal. |
| [`jarvis_upgrade.py`](new/src/openjarvis/tools/jarvis_upgrade.py) | Lets Jarvis write new tools for himself, with a backup and a test |
| [`jarvis_website.py`](new/src/openjarvis/tools/jarvis_website.py) | make_website |

## Changed upstream files

- `frontend/index.html`
- `frontend/public/apple-touch-icon.png`
- `frontend/public/favicon.ico`
- `frontend/public/pwa-192x192.png`
- `frontend/public/pwa-512x512.png`
- `frontend/src/App.tsx`
- `frontend/src/components/ApprovalBell.tsx`
- `frontend/src/components/Chat/ChatArea.tsx`
- `frontend/src/components/Chat/InputArea.tsx`
- `frontend/src/components/Chat/MessageBubble.tsx`
- `frontend/src/components/Chat/StreamingDots.tsx`
- `frontend/src/components/Chat/SystemPanel.tsx`
- `frontend/src/components/Chat/ToolCallCard.tsx`
- `frontend/src/components/CommandPalette.tsx`
- `frontend/src/components/Desktop/lib/api.ts`
- `frontend/src/components/InferenceSourceSetup.tsx`
- `frontend/src/components/Layout.tsx`
- `frontend/src/components/SetupScreen.tsx`
- `frontend/src/components/Sidebar/ConversationList.tsx`
- `frontend/src/components/Sidebar/Sidebar.tsx`
- `frontend/src/components/SystemPulse.tsx`
- `frontend/src/components/setup/SourceConnectFlow.tsx`
- `frontend/src/index.css`
- `frontend/src/lib/api.ts`
- `frontend/src/lib/message-text.ts`
- `frontend/src/lib/sse.ts`
- `frontend/src/lib/store.ts`
- `frontend/src/lib/tts.ts`
- `frontend/src/main.tsx`
- `frontend/src/pages/AgentsPage.tsx`
- `frontend/src/pages/ChatPage.tsx`
- `frontend/src/pages/DataSourcesPage.tsx`
- `frontend/src/pages/GetStartedPage.tsx`
- `frontend/src/pages/SettingsPage.tsx`
- `frontend/src/types/connectors.ts`
- `frontend/src/types/index.ts`
- `frontend/tsconfig.tsbuildinfo`
- `frontend/vite.config.ts`
- `pyproject.toml`
- `src/openjarvis/__init__.py`
- `src/openjarvis/_rust_bridge.py`
- `src/openjarvis/agents/executor.py`
- `src/openjarvis/agents/hybrid/_openai_retry.py`
- `src/openjarvis/agents/monitor_operative.py`
- `src/openjarvis/agents/orchestrator.py`
- `src/openjarvis/agents/tool_resolver.py`
- `src/openjarvis/cli/__main__.py`
- `src/openjarvis/cli/daemon_cmd.py`
- `src/openjarvis/cli/serve.py`
- `src/openjarvis/core/config.py`
- `src/openjarvis/core/credentials.py`
- `src/openjarvis/engine/cloud.py`
- `src/openjarvis/engine/multi.py`
- `src/openjarvis/engine/nim.py`
- `src/openjarvis/learning/training/lora.py`
- `src/openjarvis/mcp/client.py`
- `src/openjarvis/mcp/loader.py`
- `src/openjarvis/mcp/transport.py`
- `src/openjarvis/prompt/builder.py`
- `src/openjarvis/scheduler/scheduler.py`
- `src/openjarvis/scheduler/tools.py`
- `src/openjarvis/security/capabilities.py`
- `src/openjarvis/security/file_policy.py`
- `src/openjarvis/security/rate_limiter.py`
- `src/openjarvis/security/scanner.py`
- `src/openjarvis/server/agent_manager_routes.py`
- `src/openjarvis/server/api_routes.py`
- `src/openjarvis/server/app.py`
- `src/openjarvis/server/connectors_router.py`
- `src/openjarvis/server/daemon.py`
- `src/openjarvis/server/models.py`
- `src/openjarvis/server/routes.py`
- `src/openjarvis/speech/faster_whisper.py`
- `src/openjarvis/speech/kokoro_tts.py`
- `src/openjarvis/tools/__init__.py`
- `src/openjarvis/tools/file_read.py`
- `src/openjarvis/tools/mcp_adapter.py`
- `src/openjarvis/tools/pdf_tool.py`
- `src/openjarvis/tools/shell_exec.py`
- `src/openjarvis/tools/storage/__init__.py`
- `src/openjarvis/tools/storage/sqlite.py`
- `src/openjarvis/tools/web_search.py`
