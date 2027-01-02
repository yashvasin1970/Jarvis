"""Plain Python stand-ins for the compiled ``openjarvis_rust`` extension (local, 2027-01-02).

Windows' Smart App Control can start blocking that unsigned file from one day to the next. Jarvis' long-term memory, the
scan for secrets, the permissions and the rate limit then stopped working. These classes have the same methods and give the
same answers; ``_rust_bridge.backend()`` picks the compiled one whenever it loads. The memory uses the same database file,
so nothing is lost when it changes from one to the other.
"""

from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
import uuid
from contextlib import closing, contextmanager
from pathlib import Path

_TABLES = """
CREATE TABLE IF NOT EXISTS documents (
    id TEXT PRIMARY KEY, content TEXT NOT NULL, source TEXT DEFAULT '', metadata TEXT DEFAULT '{}',
    created_at REAL DEFAULT (julianday('now'))
);
CREATE VIRTUAL TABLE IF NOT EXISTS documents_fts USING fts5(content, source, tokenize='porter unicode61');
"""


class SQLiteMemory:
    def __init__(self, db_path: str) -> None:
        self._path = str(db_path)
        self._lock = threading.RLock()
        self._kept = None
        if self._path == ":memory:":
            self._kept = sqlite3.connect(self._path, check_same_thread=False)
        else:
            self._path = str(Path(self._path).expanduser())
            Path(self._path).parent.mkdir(parents=True, exist_ok=True)
        with self._open() as con:
            try:
                con.execute("PRAGMA journal_mode=WAL").fetchone()
            except sqlite3.Error:
                pass  # some places can't; it works without, too
            con.executescript(_TABLES)

    @contextmanager
    def _open(self):
        """One connection per piece of work (nothing stays open); all of it is saved, or none of it."""
        with self._lock:
            if self._kept is not None:
                with self._kept:
                    yield self._kept
                return
            with closing(sqlite3.connect(self._path, timeout=10)) as con, con:
                yield con

    @staticmethod
    def _add(con, content: str, source: str, metadata: str | None) -> str:
        doc_id = str(uuid.uuid4())
        row = con.execute("INSERT INTO documents (id, content, source, metadata) VALUES (?,?,?,?)",
                          (doc_id, content, source, metadata or "{}")).lastrowid
        con.execute("INSERT INTO documents_fts (rowid, content, source) VALUES (?,?,?)", (row, content, source))
        return doc_id

    def store(self, content: str, source: str = "", metadata: str | None = None) -> str:
        with self._open() as con:
            return self._add(con, content, source, metadata)

    def replace_source(self, source: str, documents: list) -> list[str]:
        with self._open() as con:
            con.execute("DELETE FROM documents_fts WHERE rowid IN (SELECT rowid FROM documents WHERE source = ?)", (source,))
            con.execute("DELETE FROM documents WHERE source = ?", (source,))
            return [self._add(con, content, source, metadata) for content, metadata in documents]

    def retrieve(self, query: str, top_k: int = 5) -> str:
        words = re.findall(r"[^\W_]+", query)
        if not words:
            return "[]"
        with self._open() as con:
            rows = con.execute(
                "SELECT d.content, d.source, d.metadata, bm25(documents_fts, 1.0, 0.5) * -1 FROM documents_fts f "
                "JOIN documents d ON d.rowid = f.rowid WHERE documents_fts MATCH ? "
                "ORDER BY bm25(documents_fts, 1.0, 0.5) LIMIT ?",
                (" OR ".join(f'"{w}"' for w in words), max(0, int(top_k)))).fetchall()
        return json.dumps([{"content": c, "source": s or "", "metadata": m or "{}", "score": n} for c, s, m, n in rows])

    def delete(self, doc_id: str) -> bool:
        with self._open() as con:
            con.execute("DELETE FROM documents_fts WHERE rowid = (SELECT rowid FROM documents WHERE id = ?)", (doc_id,))
            return con.execute("DELETE FROM documents WHERE id = ?", (doc_id,)).rowcount > 0

    def clear(self) -> None:
        with self._open() as con:
            con.execute("DELETE FROM documents_fts")
            con.execute("DELETE FROM documents")

    def count(self) -> int:
        with self._open() as con:
            return con.execute("SELECT COUNT(*) FROM documents").fetchone()[0]


def _real_ipv4(text: str, start: int, end: int) -> bool:
    """Four numbers up to 255, and not a piece of a longer dotted number such as a version."""
    if any(not p.isascii() or int(p) > 255 for p in text[start:end].split(".")):
        return False
    return not (re.search(r"[0-9]\.$", text[:start][-2:]) or re.match(r"\.[0-9]", text[end:end + 2]))


class _Scanner:
    def __init__(self) -> None:
        from openjarvis.security import scanner

        owner = scanner.SecretScanner if isinstance(self, SecretScanner) else scanner.PIIScanner
        self._patterns = []
        for name, (regex, level, what) in owner.PATTERNS.items():
            check = None
            if name == "ipv4_public":  # the compiled scanner's own rule and name
                name, regex, what, check = "ipv4_address", r"\b\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}\b", "IPv4 address", _real_ipv4
            self._patterns.append((name, re.compile(regex), level.value, what, check))

    def scan(self, text: str) -> str:
        return json.dumps({"findings": [
            {"pattern_name": name, "matched_text": m.group(), "threat_level": level, "start": m.start(), "end": m.end(), "description": what}
            for name, regex, level, what, check in self._patterns for m in regex.finditer(text)
            if check is None or check(text, m.start(), m.end())]})

    def redact(self, text: str) -> str:
        for name, regex, _level, _what, check in self._patterns:
            text = regex.sub(lambda m, mark=f"[REDACTED:{name}]", ok=check: mark if ok is None or ok(m.string, m.start(), m.end()) else m.group(), text)
        return text


class SecretScanner(_Scanner):
    pass


class PIIScanner(_Scanner):
    pass


def _fits(pattern: str, text: str) -> bool:
    return re.fullmatch(".*".join(map(re.escape, pattern.split("*"))), text, re.S) is not None


class CapabilityPolicy:
    def __init__(self, default_deny: bool = True) -> None:
        self._default = not default_deny
        self._agents: dict[str, tuple[list, list]] = {}

    def grant(self, agent_id: str, capability: str, pattern: str) -> None:
        self._agents.setdefault(agent_id, ([], []))[0].append((capability, pattern))

    def deny(self, agent_id: str, capability: str) -> None:
        self._agents.setdefault(agent_id, ([], []))[1].append(capability)

    def check(self, agent_id: str, capability: str, resource: str) -> bool:
        grants, denied = self._agents.get(agent_id, ([], []))
        if any(_fits(d, capability) for d in denied):
            return False
        if any(_fits(c, capability) and (not resource or _fits(p, resource)) for c, p in grants):
            return True
        return self._default

    def list_agents(self) -> list[str]:
        return list(self._agents)


class RateLimiter:
    def __init__(self, requests_per_minute: int = 60, burst_size: int = 10) -> None:
        self._rate, self._most = requests_per_minute / 60, float(burst_size)
        self._lock = threading.Lock()
        self._left: dict[str, tuple[float, float]] = {}

    def check(self, key: str) -> tuple[bool, float]:
        with self._lock:
            now = time.monotonic()
            left, at = self._left.get(key, (self._most, now))
            left = min(self._most, left + (now - at) * self._rate)
            ok = left >= 1
            self._left[key] = (left - 1 if ok else left, now)
            return (True, 0.0) if ok else (False, (1 - left) / self._rate if self._rate else float("inf"))

    def reset(self, key: str | None = None) -> None:
        with self._lock:
            self._left.clear() if key is None else self._left.pop(key, None)
