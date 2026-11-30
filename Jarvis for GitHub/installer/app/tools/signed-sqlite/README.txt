Signed SQLite files for Jarvis's Python (added 2026-11-13)

sqlite3.dll and _sqlite3.pyd here come from python.org's official Python 3.12.10 for Windows
(the "embeddable package" zip) and are digitally signed by the Python Software Foundation.

Why: Jarvis's Python (python-build-standalone, installed by uv) ships these two files unsigned.
Windows 11 Smart App Control decided on 2026-11-12 not to trust the unsigned sqlite3.dll any
more and blocked it, so Jarvis's server could not start. The signed copies are trusted.

ensure-packages.ps1 (run before every start) checks the Python's DLLs folder and, if the
files there are not signed, renames them to *.blocked-bak and copies these in. They work with
any Python 3.12.x (same SQLite module interface).
