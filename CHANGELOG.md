# Changelog

What changed in Jarvis, newest first. Versions are dates.

## [2027.1.2] - 2027-01-02

### Added
- Quizzes are remembered. Each topic in the memory map shows your last result, and the next quiz starts with the questions you got
  wrong. The PC and the phone share the results (`data/memory-quiz.json`, on your PC).

### Fixed
- "Memory: HTTP 503": Windows' Smart App Control can start blocking the compiled `openjarvis_rust` file. The long-term memory, the scan
  for secrets, the permissions and the rate limit now go on in plain Python, with the same database and the same answers.

## [2027.1.1.3] - 2027-01-01

### Removed
- "Get started" in the More menu of the PC app. The page itself is still at `/get-started`.

## [2027.1.1.2] - 2027-01-01

### Added
- "Ask Jarvis" in the 3D memory map: about the topic in view, the whole planet or one memory. A new chat opens and he answers from
  those memories.
- "Quiz me" on the topics in Studies and Facts: five questions, one at a time, on cards you can click, with a running score and what
  to revise. The app mixes the options and hides any hint, and typing a letter picks the option shown there.

## [2027.1.1] - 2027-01-01

### Added
- Topics in the 3D memory map: inside a planet, memories about the same thing stand together under a sign. Click a sign, or a name
  in the list, to turn to it. The topics are worked out in the browser; nothing is sent anywhere.
- "New this week" in the 3D map, previous and next on an open memory, and a dot for every other planet to jump straight to it.
- Arrow keys look around; + and - zoom. On a slow computer the planets get a little softer so that the map stays smooth.

## [2026.12.31.4] - 2026-12-31

### Added
- Go inside a planet of the 3D memory map: click it and you stand in the middle with its memories all around you. Drag to look in
  every direction, scroll to zoom, click a memory to open it. "Go outside", Esc or zooming out brings you back.

## [2026.12.31.3] - 2026-12-31

### Added
- The memory map in 3D. You are in the middle, each kind of memory is a planet with its memories on the ground, and arcs join the
  memories that belong together. Drag to turn, scroll to zoom, click a planet and then a memory. The flat map is one click away.
- Searching the memory map now shows a list of matches to pick from.

## [2026.12.31.2] - 2026-12-31

### Changed
- A new layout, with one place for each thing. A slim bar on the left edge is always there: Chat, Today, Memory, Apps, Skills, More
  and Settings. The chats have their own column, which can be hidden.
- The home screen has only Jarvis, the message box, one row of suggestions and one line about today. The cards (weather, calendar,
  email, news, PC) are on Today, which was the command center. More > Home screen brings back the home with all cards or the
  classic one.

### Fixed
- The cards beside the message box no longer lie over each other on smaller windows.

## [2026.12.31.1] - 2026-12-31

### Fixed
- Your screen, mouse and keyboard are only used when you ask for it there and then. An automation such as "when Notepad opens, say
  hello" could type the words into the open window; automations and the steps of a big job can no longer use the screen at all, and
  "say" is spoken.
- Text that is already on a page stays: Jarvis writes below it. Before, he could replace a short note.

## [2026.12.31] - 2026-12-31

### Added
- Jarvis can really use your screen: "take over my screen and fill in this form". He now reads the window in front the way a screen
  reader does, with the name, state and exact place of every button and box, so he clicks what he means to click and no picture has
  to leave the PC. He fills in boxes, picks from dropdowns, opens programs and pages, checks each step, and has the result checked
  before he says it is done.
- Before he sends, posts or submits something a window asks you, and only your own click on Yes counts. Paying, buying, deleting,
  installing and signing up are left to you. Esc, the mouse or "stop" ends it at once; without a working stop he doesn't start.
- His own terminal: a window that shows every command he runs and what it prints. It stays in its folder, a server can go on running
  while he does more, and Stop ends everything. "Allow this whole job" saves you a click for every command in one folder.

### Fixed
- Looking at the screen works while NVIDIA's picture model is down: he then reads the words and buttons in the window.

## [2026.12.30.1] - 2026-12-30

### Added
- Websites: "make me a website for my bakery" now gives a finished page with its own painted pictures. Jarvis opens it hidden at PC
  and phone size and repairs what he measures: text that cannot be read, overlaps, sideways scrolling, dead links, missing or
  stretched pictures. Prices, phone numbers, addresses and years that nobody gave him become marked placeholders. "Make the header
  blue" changes the last one and keeps the old version. The pages are saved in Desktop\Jarvis websites; nothing is put online.
- For people with their own private phone app: pictures can be painted by its cloud, which checks lettering and counts, says honestly
  when something is still wrong, and can change the last picture.

### Fixed
- Pictures: when one painter refuses or is switched off, the next one is tried. Two models that NVIDIA switched off are gone.
- Jarvis starts again after a reboot when Windows has given his old process number to one of its own services. Before, he said
  "Another server is already registered" and stayed down.
- The grey suggestion in the message box never contains a phone number or address that nobody has said.

## [2026.12.29.1] - 2026-12-29

### Fixed
- Jarvis keeps his own voice when Windows Smart App Control blocks a file while the English voice is opened. His own word reader
  takes over at once, where he used to speak with the plain Windows voice for 10 minutes or more.

## [2026.12.29] - 2026-12-29

### Added
- For people with their own private phone app: `CLOUD_COPY=on` in JARVIS-SETTINGS.txt keeps a copy of what Jarvis remembers, your
  notes and the last 30 days of your inbox in your own cloud, so he knows them with the PC off. It is off by default. Passwords,
  keys, card and ID numbers, and the text of emails with codes are left out.
- Installed programs: Jarvis gave himself an ability that lists the programs on the PC, with size and date (read-only).

### Fixed
- Email works again when GOOGLE-ACCOUNT.txt lost its Gmail lines but Gmail is connected under Data sources.

## [2026.12.28.1] - 2026-12-28

### Fixed
- Questions about the last, latest or current one ("who won the last chess championship?") are searched with your own words and
  this month's date. Before, the AI sometimes added a year it remembered and then found only that old answer.
- The news search looks for the topic only, and the newest news has the last word: a schedule saved last week no longer makes
  yesterday's match "upcoming".

### Added
- Air quality: Jarvis gave himself an ability that looks up fine dust, ozone and pollen for a place (Open-Meteo, no key).

## [2026.12.28] - 2026-12-28

### Fixed
- "Who won the last match?" and other questions about the latest news: the search now puts the news of the last two weeks
  first, newest on top. Before, a match of last week could be given as the last one.
- An offer such as "would you like more details on any of these?" no longer turns into a question card.

## [2026.12.27.1] - 2026-12-27

### Fixed
- His own browser: after a yes he presses a button once and writes down what the page said. If he wants to press the same button
  again, he is sent back first, and the question then says that it was already pressed.
- His own browser: a small price in a question or an answer has to be a price on the page, links in curly brackets work, and an
  AI reply that only lacks its last bracket is understood.

## [2026.12.27] - 2026-12-27

### Added
- **His own browser:** Jarvis can do a whole job on a website by himself: search, compare, fill in a form, put something in
  the cart. He works in a separate Edge window with its own profile and gives the answer with links. Before anything final
  (order, send, book, sign up, delete) he stops and asks. He never types passwords, card numbers or one-time codes, and bank
  sites, payment sites and the home network are off limits. A yes counts only for the one button he asked about: if the page,
  the product or the price changes, or you say "yes, but ...", he asks again.
- **Question cards:** when Jarvis needs your choice, he shows the question with options A, B, C, what each one means and his
  own pick, plus a field for something else. Apps that can't draw a card get the same question in sentences. Off switch:
  create `data/ask-cards-off.txt`.
- **Suggested next message:** after an answer, the message box shows in grey what you will probably ask next. Tab takes it,
  Esc or typing makes it go away, and it is never sent by itself. Switch: Settings > "Suggest my next message".
- **QR codes:** "make a QR code for my Wi-Fi" saves a picture you can scan.
- **YouTube:** more than one own channel, and "did today's videos go public?" with the time of each one.
- If Jarvis freezes, what he was doing at that moment is written to `logs/freeze.txt`.

### Changed
- "Think hard" uses Qwen 4, with more room for long answers. The model it used before is no longer offered.

### Fixed
- Long instructions were cut in the middle before they reached the AI, so Jarvis missed some of his own rules (memory map,
  sources, asking before deleting). They now arrive complete.
- After a freeze, Jarvis could stay off because an old helper program still held his log file. He now starts again.
- Jarvis stood still for minutes while a video was rendering: Windows gives programs started by a scheduled task the lowest
  share of processor, disk and memory. He now takes a normal share.
- His own voice keeps working when Windows' app control blocks one of the voice files.
- The council of AI models is only called for big decisions, no longer for "tea or coffee".
- Morning and evening are no longer mixed up when he says the time.
- A finished scheduled task tells you so, with a quiet notification. Before, it only wrote a file.
- Following a topic really saves what it finds.
- "Shall we move on to something else?" no longer appears as a question card.
- An upgrade that was cut off halfway is checked at the next start.
- Web search has a spare that works when the free limit is used up and Windows blocks DuckDuckGo's helper file: Yahoo,
  Google News and Wikipedia together.
- "Did today's videos go public?" also works while YouTube's feed is down.

## [2026.12.24.4] - 2026-12-24

### Added
- **The checklist on the phone too.** The PC sends its steps to the phone app while it works (`/v1/lite/chat` with
  `steps: true`), and an answer that is being double-checked is shown right away. Older phone apps keep working.

### Fixed
- A longer greeting ("hello, how are you today my friend?") no longer gets a list of steps.

## [2026.12.24.3]

### Added
- **Live steps:** while Jarvis works on a problem, a checklist under his answer shows what he is doing now, what is done
  and what comes next. The ticks follow what really happens, and the list goes away when the answer is ready. Small talk
  and quick actions get no list. Off switch: create `data/live-steps-off.txt`.
- Plain-language names for every tool ("Making the study plan" instead of "Using make study plan").

## [2026.12.24.2]

### Changed
- **A fresh look for the chat window:** calm black and blue where only Jarvis's orb glows, the page as one rounded panel,
  a modern font, soft surfaces instead of neon outlines, and full chat names in the sidebar. Light mode and phones too.
- Code in answers is easier to read, and `<=` and `++` are shown exactly as typed.

### Added
- **Answer timer:** while Jarvis answers, the seconds count beside his icon, next to what he is doing.

## [2026.12.24.1]

### Security
- **Packages updated:** 15 packages had known security problems. 13 of them are fixed, among them the ones that load web
  pages, open pictures and lock files. A few packages they depend on were updated too.
- Two problems remain, in features Jarvis doesn't use: pillow's *ImageMath* (no fixed version exists yet) and
  *transformers serve* (the fix doesn't fit with another package yet). The weekly check skips exactly these two.

## [2026.12.24]

### Added
- **Developer mode:** create complete projects, explain folders and GitHub repositories, find errors, run tests, write a
  README, git save points and branches, a terminal that asks first, questions about databases and CSV files, website preview.
- **Undo for updates:** the installed version is kept, and comes back by itself if an update doesn't work. There is also an
  *Undo last Jarvis update* shortcut.
- Long chats are summarised so Jarvis doesn't lose the thread; "What am I looking at?" knows the window in front.
- More everyday study, maths and code answers are double-checked.
- This repository: a proper README, this changelog, architecture and roadmap pages, automatic tests, weekly package checks,
  a key scanner, versioned releases, and the project's own code shown separately in `custom/`.

### Known issue
- The first package check found 15 of 244 packages with known security problems. Updated in 2026.12.24.1.

### Fixed
- **PC tools could not start on new installs** (since 9 December): three files were missing from the installer. Volume,
  weather, reminders and similar tools work again.
- When an AI model goes silent, another one takes over within seconds instead of minutes.
- PDF reading works when Windows blocks the fast security part.
- The guide said Jarvis can't run commands. It now says what he can run and when he asks.

## [2026.12.23]

- Jarvis learns with his own small neural network which tool fits a question.
- He can ring your phone with news and report missed calls (needs the phone app, which isn't in the installer yet).
- You choose which decisions he makes himself; without a choice he asks first.
- The tools that failed most were fixed: file paths, web pages, helper reports.

## [2026.12.21]

- If NVIDIA's everyday model hangs, another model answers.
- Faster, more reliable web search and daily learning.
- A built-in Windows voice speaks if Jarvis's own voice is blocked.

## [2026.12.18]

- Picks a fast or a big model for each question; a second model double-checks hard answers.
- Council of three models, "when X happens, do Y" rules, study coach with spaced repetition.
- Big jobs, self-tested code, careful solving, reading whole books, project edits, close looks at pictures.
- C programs, YouTube notes, nightly self-check, weekly report.
- API keys can be entered in Settings.
- The memory map keeps small details too.

## [2026.12.17]

- Floating desktop buddy in the installer.
- Memory map learns from the screen (off by default) and suggests one improvement a day.
- Restarting stops only Jarvis's own programs.

## [2026.12.14]

- Backup AI models, real links from web search, research reports, podcasts and mini apps.

## [2026.12.13]

- Clear and lock an Android phone; the buddy hides in full screen.

## [2026.12.09]

- File converter, summaries of whole videos and articles, study helpers, notes search, self-doctor, memory map, file tidying
  and backups, faster start.

## [2026.11.30]

- Helpers (his own small AIs), sandboxed Python with charts, Start menu entry and tray icon, Command center, Lens, screen
  operator, self-healing.

## [2026.11.08]

- First version on GitHub.
