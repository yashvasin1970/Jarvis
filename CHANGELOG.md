# Changelog

What changed in Jarvis, newest first. Versions are dates.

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
