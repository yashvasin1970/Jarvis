# Jarvis

[![Tests](https://github.com/yashvasin1970/Jarvis/actions/workflows/tests.yml/badge.svg)](https://github.com/yashvasin1970/Jarvis/actions/workflows/tests.yml)
[![Security](https://github.com/yashvasin1970/Jarvis/actions/workflows/security.yml/badge.svg)](https://github.com/yashvasin1970/Jarvis/actions/workflows/security.yml)

A personal AI assistant for Windows. Say **"Hey Jarvis"**, hold **Right Ctrl** and talk, or type in the chat window. He
answers out loud, searches the web, works with your files, helps you study and code, and controls your PC.

![The Jarvis chat window (demo)](docs/images/home.png)

Jarvis is built on the open-source [OpenJarvis](https://github.com/open-jarvis/OpenJarvis) assistant and thinks with NVIDIA's
free AI models. This project adds the voice bar, a floating desktop buddy, the memory map, developer mode, many more tools
and a one-click installer.

## Install

You need Windows 10 or 11 (64-bit), about 12 GB of free space, internet, and a free NVIDIA account.

1. Download the **Jarvis-Setup-Kit** zip from the [latest release](https://github.com/yashvasin1970/Jarvis/releases/latest).
2. Right-click it, choose **Extract All**, and open the extracted folder.
3. Double-click **Install Jarvis**. If Windows warns you, choose **More info**, then **Run anyway**.
4. Follow the window. It takes about 15-40 minutes and shows you how to get your free NVIDIA key.

**Updating:** do the same with the newer zip. Your key, chats and memories stay. The version you had is kept, and it comes
back by itself if the update doesn't work. To go back later, use **Undo last Jarvis update** in the Desktop *JARVIS* folder.

The [full guide](Jarvis%20for%20GitHub/README.md) covers everyday use, Gmail and calendar, privacy and troubleshooting.

## What he can do

| Area | Examples |
|---|---|
| Talk | "Hey Jarvis, what's the weather?" |
| Your documents | "Search my notes for Dijkstra" · "Summarise this PDF" |
| Study | "Make flash cards from Matrices.pdf" · "Quiz me" |
| Research | "Research electric scooters and write a report" |
| Work on websites | "Find a 65 W charger under ₹2,000 on Amazon and put it in the cart" (in his own browser window) |
| Developer mode | "Create a to-do app in Python" · "Explain this GitHub repository" · "Run the tests" |
| Your screen | "What am I looking at?" · "Show me where the export button is" · "Take over my screen and fill in this form" |
| His own terminal | "Open your terminal and run the tests in my quiz project" (you see every command) |
| Daily life | Weather, calendar, reminders, timers, morning briefing |
| PC controls | "Volume to 30" · "Open Spotify" · "Check my PC" |

## Where things are

| Folder or page | What it is |
|---|---|
| [`Jarvis for GitHub/`](Jarvis%20for%20GitHub) | The setup kit: installer, tools and the full source |
| [`custom/`](custom) | Everything this project adds to or changes in OpenJarvis, kept apart so it can be read |
| [`tests/`](tests) | Automatic tests, run on every change |
| [Architecture](docs/ARCHITECTURE.md) | How the parts fit together |
| [Roadmap](docs/ROADMAP.md) | What is finished and what is next |
| [Changelog](CHANGELOG.md) | What changed in each version |

## Safety

- Your key, chats and memories stay on your PC. What you ask is sent to NVIDIA's AI to be answered.
- In his own browser he asks before anything final, such as ordering, sending or signing up. He never types passwords, card
  numbers or one-time codes, and bank and payment sites are off limits.
- Email is only ever saved as a draft. Sending code to GitHub waits for a click.
- In his own terminal, looking is free; the first other command of a job waits for your click, and so does each one that deletes,
  installs, downloads or leaves the folder.
- On your screen, Esc or the mouse stops him at once. Sending waits for your click on Yes; paying, buying, deleting and installing
  are left to you.
- When Jarvis writes a program for you, he runs it to test it. Small Python programs run in a locked box without internet.
  Tests of whole projects run as normal programs, so only use projects you trust.

## Licences

OpenJarvis is under the [Apache License 2.0](Jarvis%20for%20GitHub/installer/source/LICENSE-OpenJarvis.txt). The "Hey Jarvis"
wake-word model is for **personal, non-commercial use only** (CC BY-NC-SA 4.0). More credits are in the
[full guide](Jarvis%20for%20GitHub/README.md#credits-and-licences). Not affiliated with NVIDIA or the OpenJarvis authors.
