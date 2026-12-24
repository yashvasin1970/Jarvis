# Jarvis — a personal AI assistant for Windows

Jarvis is a voice and chat assistant that lives on your Windows PC. Say **"Hey Jarvis"** (or hold
the **Right Ctrl** key and talk), or type in its chat window, and it answers out loud. It can
search the web, make pictures, set reminders, work with files on your Desktop, look at your
screen, control your PC and more.

It is a ready-to-use setup of the open-source
[OpenJarvis](https://github.com/open-jarvis/OpenJarvis) assistant. A one-click installer adds a
voice bar, extra tools and a glowing red-and-gold "speaking orb". Jarvis's brain is NVIDIA's free AI
models, so all you need is a free NVIDIA account.

> **Windows 10/11 only.** Not affiliated with NVIDIA or the OpenJarvis authors.

---

## What Jarvis can do

| Area | Examples |
|---|---|
| **Talk** | "Hey Jarvis, what's the weather?" — or hold **Right Ctrl**, speak, let go |
| **Web** | "What's the latest news about space?" · "Summarise this article: https://…" · "What's this YouTube video about? <link>" |
| **Pictures** | "Make a picture of a sunset over the sea, oil-painting style" (made with NVIDIA's free FLUX image model) |
| **Photo editing** | "Remove the background from me.jpg on my Desktop" · "Turn my photo into a pencil sketch" |
| **Your screen** | "What's on my screen?" · "Explain this error" — or click the screen-with-an-eye button in the chat: Jarvis minimizes and the answer opens in a small window in the corner, where you can ask follow-ups |
| **Lens** | Like Google Lens: click the Lens button (or say "Hey Jarvis, lens"), drag a box around anything on your screen — Jarvis says what it is, reads and translates text, solves problems and looks it up on the web |
| **Camera** | "Look through the camera — what am I holding?" · "Read this label" (one webcam picture, nothing kept; it never says who someone is from their face) |
| **Show me where** | "Show me where the button to create a new reel is" — an animated arrow points at it on your screen while Jarvis tells you what it is |
| **Do it for me** | "Take over my screen and set up a new ads campaign called …" — Jarvis clicks and types for you, saying each step out loud. Press **Esc**, move the mouse or say "stop" to take back control. He always stops before anything that sends, posts, pays, buys or deletes, and never types passwords |
| **Music & maps** | "Play Believer by Imagine Dragons" (opens it on YouTube, or Spotify if you say so) · "Directions to the airport" · "How do I walk to the beach?" (opens the route in Google Maps) |
| **Attach files** | Click **+** → *Attach pictures or files*, drag files onto the chat, or paste a picture — then "What's in this photo?" · "Summarise this PDF" · "What does this spreadsheet say about March?" (pictures, PDF, Word, Excel, PowerPoint, text) |
| **Files** | "What's on my Desktop?" · "Summarise the PDF called notes" · "Make a folder called Trips" |
| **Reminders & timers** | "Remind me at 5:30 pm to call Mom" · "Set a timer for 10 minutes" |
| **Daily tasks** | "Every day at 8 AM, summarise the top 3 tech news stories" |
| **Helpers (his own little AIs)** | "Make a helper that every weekday at 7am saves the weather and top news to a note" · "Make a helper that tidies my Desktop into folders when I ask" · "Run my Desktop tidier" — Jarvis writes the helper's job, gives it only the tools it needs (never screen control, the camera or sending email), tries it once, then runs it on its timetable; reports go to a *Helper results* folder |
| **Study helper** | "Make flashcards from Matrices.pdf" · "Quiz me on my notes" · "Summarise my lecture recording and make a quiz from it" — flip-card and quiz pages (plus an Anki CSV), or a quiz right in the chat; recordings are transcribed on your PC |
| **WhatsApp** | "Send Mom 'running late' on WhatsApp" — through WhatsApp on your PC; a window shows the contact and exact message, and nothing is sent until you click Send |
| **PC controls** | "Volume to 30" · "Pause the music" · "Brightness to 50" · "Lock my PC" · "Open Spotify" |
| **PC check-up** | "Check my PC" · "Run system diagnostics" · "Why is my laptop slow?" (read-only: CPU, memory, drives, battery wear, GPU heat, Wi-Fi, antivirus, updates, crashes) |
| **Code & charts** | "Sum of the first 1000 primes?" · "Chart the marks in marks.xlsx" · "Test my Python code" — Jarvis writes and runs Python in a locked Windows sandbox (no internet, no programs, only copies of the files you name) and shows charts in the chat |
| **Developer mode** | "Create a project: a to-do list in Python" · "Explain this GitHub repository: …" · "Find the errors in my project" · "Run the tests" · "Commit my changes" · "In marks.csv, who has the highest marks?" · "Check my website for errors" |
| **Self-check** | "Check yourself" · "Fix yourself" · "Restart yourself" — Jarvis checks his own parts and repairs what he can |
| **Command center** | On the home screen and full screen from the sidebar: today's top 3 actions (ranked, with Done / Drop and reminders about ignored advice), plus weather, calendar, email, reminders, tasks, PC and Jarvis health and news — gathered read-only every morning, never guessed Click an action and Jarvis looks into it and tells you, out loud, what it's about |
| **Copied text** | "Translate what I copied into Hindi" · "Fix the grammar and copy it back" |
| **Weather & briefing** | "Will it rain tomorrow?" · "Morning briefing" (weather, calendar, important email, reminders and top news in one go) |
| **Gmail & Calendar** *(optional)* | "Any important emails today?" · "What's on my calendar tomorrow?" · "Draft an email about the meeting" (saved in Gmail **Drafts** — Jarvis never sends) · "Add a meeting tomorrow at 6:30 pm" (Google Calendar opens filled in; you click Save) |
| **Word & Excel** | "Save a summary of this as a Word document" · "Make an Excel sheet of these prices" (real .docx/.xlsx files in a *Jarvis documents* folder on your Desktop) |
| **New on YouTube** | "What's the latest video from MrBeast?" → "Play it" |
| **Several steps at once** | "Find out what example.com offers, save a summary as a Word document and draft an email about it" |
| **Memory** | "Remember that my exam is on the 20th" — Jarvis remembers it in every chat |

**Also included:**
- **"Hey Jarvis" voice bar** at the bottom of the screen. Drag it anywhere; double-click to put it back.
- **Hold-to-talk** with Right Ctrl, which works even next to a noisy fan or AC.
- **Forgiving listening:** if Jarvis isn't sure he heard a request, he still checks it with the
  speech recogniser, and if he really heard nothing he says so instead of just closing. While
  your PC plays videos or music, he skips extra background listening work (say "Hey Jarvis" then).
- **A glowing blue orb** that moves with Jarvis's voice while he speaks through the voice
  pop-up. It opens with an intro (a point of light ignites, streaks of light rush in and the orb
  unfolds) and finishes with a collapse-and-burst outro (a flash and a burst of sparks). In the chat
  window the chat stays visible while he reads a reply aloud, with just a small Stop button.
- **A chat window** that opens like a normal app, in a "Black and blue" look: near-black with electric-blue highlights (white with blue highlights in light mode). It's laid out like ChatGPT and Gemini: chats grouped by day in the sidebar, the model picker at the top, quick buttons on the home screen ("Check my PC", "Brief me", "Weather"), and Jarvis's blue arc-reactor emblem beside each answer (his animated blue orb takes its place while he works). The voice bar, its speaking orb, Lens and the on-screen frame and arrow match it.
- **Live progress:** while Jarvis works you see what he's doing ("Checking the weather…",
  "Searching the web…"), and his answer appears as it is written.
- **A butler's manners and a light sense of humour.** He can call you "sir" (just ask). Say "be serious" to switch the humour off.
- **Heals himself:** restarted automatically if he stops answering or gets stuck while starting; a tool helper that stops starts again when next needed, and the voice bar comes back within a minute. Every repair is noted in `logs\self-heal.log`.
- **A proper Windows app:** a Start-menu entry, an entry in *Settings › Apps › Installed apps* (with Uninstall), and an icon next to the clock (click to open; right-click for Command center, Restart, Stop). It starts by itself when you sign in to Windows. Its logo is Jarvis's own glowing core in blue HUD rings.
- **A floating buddy** that hovers over every app: click it to talk or type (the voice bar opens next to it), drag it anywhere, and right-click for its size (normal, small, or tiny and following the mouse), its character (Jarvis orb, Little robot, Pip the sprite, Halo ring, each with its own voice), **quiet mode** (answers in a speech bubble, nothing spoken) and hide. It steps aside for full-screen apps and screenshots.
- **Visual explanations:** "visually explain how a black hole works" or "visually explain this page" pops up a card beside the buddy with a picture or flow diagram and 3-5 short steps while Jarvis explains it aloud (the screen is only looked at, never saved).
- **Same chats on every device:** chats are kept by Jarvis on your PC, so any browser that opens Jarvis (another PC, or your phone through a private network such as Tailscale) sees the same history, and new messages, renames and deletes show up everywhere within seconds.
- **Faster voice on NVIDIA graphics cards:** if you have one, listening and speaking run on it automatically,
  and listening uses Whisper *large-v3-turbo* (far fewer mistakes with Indian-English accents than the
  smaller model used without a graphics card). Put names you often say in `VOICE_WORDS` in
  `JARVIS-SETTINGS.txt` so he spells them right.

---

## What you need

- Windows 10 or 11 (64-bit)
- About **12 GB** of free disk space
- An internet connection (the install downloads about 3 GB; Jarvis needs the internet to think)
- A free **NVIDIA account** for Jarvis's brain — the installer shows you how to get the key
- Optional: an NVIDIA graphics card (makes the voice faster; not required)

---

## Install

1. **Download:** click the green **Code** button on this page, then **Download ZIP**
   (or download the latest file from **Releases**, if there is one).
2. **Unzip:** right-click the downloaded file → **Extract All** → **Extract**.
3. **Run:** open the extracted folder and double-click **`Install Jarvis`**.
   - If Windows says *"Windows protected your PC"*: click **More info**, then **Run anyway**.
   - If it asks *"Do you want to run this file?"*: click **Run**.
4. **Wait:** a window shows the progress (about 15–40 minutes, mostly downloading).
   Type your city when asked (used for the weather).
5. **Add your free NVIDIA key:** near the end, a web page and Notepad open.
   - Sign in to [build.nvidia.com](https://build.nvidia.com) (free) and click **Generate API Key**.
   - Copy the key (it starts with `nvapi-`) and paste it into Notepad.
   - Press **Ctrl+S** to save, close Notepad, and press **Enter** in the setup window.
6. **Done!** Jarvis opens. A **JARVIS** folder on your Desktop has the shortcuts and a full
   guide, **"How to use Jarvis"**.

If the setup stops with a message, fix what it says (usually the internet connection) and
double-click **Install Jarvis** again — it carries on where it stopped.

---

## Using Jarvis

- **Chat window:** double-click the **Jarvis** icon on your Desktop. To have replies read
  aloud, click the sound-wave button next to the microphone in the message box.
- **Ctrl+Shift:** tap Ctrl and Shift together (press both, let go) from any app and the voice
  pop-up opens, just as if you'd said "Hey Jarvis": talk, or type in its box. Tap again to close
  it. Ctrl+Shift+*key* shortcuts still work as usual (`POPUP_HOTKEY=off` turns it off).
- **Attach files:** click **+** → **Attach pictures or files**, drag files onto the message box, or
  paste a picture with **Ctrl+V**, then ask about them. They are saved in a **"Jarvis uploads"**
  folder on your Desktop (program files are refused).
- **Lens:** click the Lens button (the dashed box with an arrow, on the left next to the **+**) or say
  **"Hey Jarvis, lens"**. The screen freezes; drag a box around anything and let go. Type a
  question first if you like ("where can I buy this?"). **Esc** or a right-click closes it.
  Only the part you boxed is kept and sent to the AI.
- **Voice bar:** say **"Hey Jarvis"**, or **hold Right Ctrl**, say your request and let go.
  Jarvis answers out loud; afterwards the screen stays clear, but for a few seconds you can
  just keep talking and the bar opens again as soon as you start.
- **Lessons on screen:** "explain ..." or "teach me ..." puts a small lesson board on the screen; the robot walks over and teaches it step by step.
- **Flash cards from your screen:** say "make flash cards" with your notes open; the buddy reads the screen and writes them.
- **Floating buddy:** click it to talk (a compact voice bar opens just above it, and the buddy itself speaks), drag it to move it, right-click for size, character
  (each has its own voice), quiet mode and hide. Or ask: "hide the buddy", "show my buddy",
  "make the buddy a robot", "turn on quiet mode". The tray icon's menu can show/hide it too.
  Settings are kept in `data\buddy.json`.
- **Stop him talking:** click the orb (voice pop-up) or the Stop button (chat), or press **Esc**.
- **Hands on the screen:** say **"Hey Jarvis, show me where …"** for an arrow, or **"take over my
  screen and …"** with every detail (names, amounts, text). While he's in control a soft frame
  surrounds the screen and a caption above the taskbar shows each step (he says it too).
  **Esc**, moving the mouse, any key, or saying **"stop"** gives you control back at once.
  He stops right before the final Send / Post / Publish / Pay / Buy / Delete button and tells
  you to press it; he never types passwords, PINs or card numbers, and won't work in command
  windows, the registry, Task Manager or security apps.
- **Shortcuts** in the Desktop **JARVIS** folder: *Jarvis*, *Restart Jarvis*, *Stop Jarvis*,
  *Save Google setting*, *Uninstall Jarvis*.

### Optional: Gmail and Google Calendar (reads, saves drafts, never sends)
1. Create a Google **app password** at <https://myaccount.google.com/apppasswords>
   (needs 2-Step Verification).
2. Copy your calendar's **"Secret address in iCal format"** (Google Calendar → Settings →
   your calendar → *Integrate calendar*).
3. Copy each of these, one at a time, and double-click the **"Save Google setting (copy it
   first)"** shortcut after each copy:
   - the secret calendar address
   - the 16-letter app password
   - your Gmail address

Jarvis can read your email and calendar and save email **drafts**, but it can't send, delete or
change anything. New calendar events open in Google Calendar for you to save.

### Settings
Edit `JARVIS-SETTINGS.txt` in the Jarvis folder (your city, whether to use the graphics
card for voice, `VOICE_POLISH=on/off` for the voice's subtle "AI" finish, and
`VOICE_VOLUME=normal/loud/louder` for how loud he speaks), save, then
double-click **Restart Jarvis**.

---

## Privacy and safety

- Jarvis runs on **your** PC. Your chats, memories and settings stay on your PC.
- What you ask is sent to **NVIDIA's AI** to be answered. A screenshot or an email is only
  sent when you ask about it.
- The "Hey Jarvis" wake word is detected **on your PC**. Nothing is sent until you say it or
  hold Right Ctrl.
- **Files:** Jarvis's file tools can only see and change files in your **Desktop** folder.
- **Commands:** terminal commands run only after you click **Run** in a window that shows the exact command
  (a few harmless look-only ones, like showing a version, run at once), and code goes to GitHub only after you click
  **Push**. To test programs, Jarvis does run them: small Python ones in a locked box without internet, C ones on a public
  compiler website, and a project's own tests as normal programs - so only use projects you trust.
- **Taking over the screen** only happens when you ask for it, with a visible frame and spoken
  steps; touching the mouse or keyboard ends it. Screenshots go to NVIDIA's AI while he works.
- **The chat window** is only reachable from your own PC.
- **Keep private:** never share or upload your `NVIDIA-API-KEY.txt` or `GOOGLE-ACCOUNT.txt` files.

---

## Updating, and going back

Download the newer setup kit and double-click **Install Jarvis** again. Your key, chats and memories stay. Jarvis keeps the
version you had: if the update doesn't work, it comes back by itself. To go back later, double-click **Undo last Jarvis
update** in the Desktop **JARVIS** folder.

---

## Uninstall

Double-click **Uninstall Jarvis** in the Desktop **JARVIS** folder. It asks before deleting
your chats and memories. Your pictures, screenshots and Desktop files are never touched.

---

## Troubleshooting

- **Jarvis doesn't open or answer:** double-click **Restart Jarvis**. If it can't start, a
  message says why (for example, a missing NVIDIA key).
- **"Hey Jarvis" doesn't react:** check that desktop apps may use the microphone (Windows
  Settings → Privacy & security → Microphone). In a noisy room, use **hold Right Ctrl**, or
  earphones with a microphone.
- **The first spoken reply is slow:** the voice downloads once (about 1 GB) the first time.
  After that, to save memory, the speaking voice loads the first time Jarvis speaks after each
  start (about half a minute). Set `VOICE_PRELOAD=on` in `JARVIS-SETTINGS.txt` to load it at
  start instead (uses about 2 GB more memory).
- **Windows Smart App Control:** supported. The installer uses Python's standard launchers
  and python.org's signed SQLite files (Smart App Control can block the unsigned ones that
  come with uv's Python), which Windows trusts, and Jarvis checks them again on every start.
- **No internet:** Jarvis retries short drops by himself; if the connection is really down he
  says he can't reach the internet. (He needs it to think.)
- **Logs:** the `logs` folder inside the Jarvis folder (`%USERPROFILE%\OpenJarvis\logs`).

---

## How it works (for the curious)

| Part | What it is |
|---|---|
| Brain | [OpenJarvis](https://github.com/open-jarvis/OpenJarvis) server using NVIDIA NIM models (`nemotron-3.5-bolt` by default: about 1–4 s per answer; `nemotron-3.5-super` and others in the model menu), with answers streamed live and progress shown as tools run |
| Tools | Small local add-ons for PC control, reminders, weather (Open-Meteo), briefing headlines (Google News feed), pictures (NVIDIA FLUX), photo editing (Pillow, rembg), screen reading with a small answer window, Lens (pick part of the screen), pointing at things and taking over the mouse and keyboard (NVIDIA's Nemotron vision models plan each step and find each button), attached pictures and documents (Word, Excel, PowerPoint, PDF, text), webcam questions (OpenCV), music on YouTube/Spotify, Google Maps directions, web pages and YouTube, and read-only Gmail/Calendar |
| Desktop files | The official MCP filesystem server, limited to the Desktop |
| Voice | Listening with faster-whisper; speaking with Kokoro (a Jarvis-style blend of two British male voices with a subtle "AI" polish); wake word with openWakeWord — all on your PC |
| Chat window | The OpenJarvis web app, opened in its own Microsoft Edge app window |
| Installer | PowerShell script; downloads exact, tested versions of Python, uv, Node.js and all packages |

**This repository:**

```
Install Jarvis.cmd        double-click to install
READ ME FIRST.txt         short install steps
installer/
  install.ps1             the installer
  uninstall.ps1           copied into the Jarvis folder as "Uninstall Jarvis"
  config-template.toml    Jarvis's settings, filled in for each PC
  guide-template.txt      the "How to use Jarvis" guide
  requirements/           exact package versions for the add-ons
  source/                 OpenJarvis source (with the local changes) and its built web app
  wheels/                 ready-built part of OpenJarvis (so no compiler is needed)
  app/                    start/stop scripts, icons, voice bar and tool add-ons
  home/SOUL.md            Jarvis's personality
```

---

## Credits and licences

- **[OpenJarvis](https://github.com/open-jarvis/OpenJarvis)** — the assistant this is built on
  (Apache License 2.0; the full licence is inside `installer/source`).
- **[openWakeWord](https://github.com/dscripka/openWakeWord)** — the "Hey Jarvis" wake word.
  Its pre-trained models are licensed **CC BY-NC-SA 4.0: personal, non-commercial use only**.
- **[Kokoro](https://huggingface.co/hexgrad/Kokoro-82M)** (voice),
  **[faster-whisper](https://github.com/SYSTRAN/faster-whisper)** (listening),
  **[rembg](https://github.com/danielgatis/rembg)** (background removal),
  **[Open-Meteo](https://open-meteo.com)** (weather), **[uv](https://github.com/astral-sh/uv)**,
  **[Node.js](https://nodejs.org)** and the
  **[MCP filesystem server](https://github.com/modelcontextprotocol/servers)**. They are
  downloaded during installation, each under its own licence.
- AI models are provided by **NVIDIA** through [build.nvidia.com](https://build.nvidia.com),
  under NVIDIA's terms of use.

*Not affiliated with NVIDIA, the OpenJarvis authors, or any of the projects above.*
