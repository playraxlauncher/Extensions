"""What was written, kept on this computer: for as long, as much and as large as somebody says.

One SQLite file that only they can read. Nothing waits for the disk: what a
power cut takes is a few lines of chat, and a window that stands still while
the disk is busy would be worse.
"""

from __future__ import annotations

import json
import os
import sqlite3
import time
from pathlib import Path

DAY = 86_400_000


class History:
    """Every message is kept under its network and its channel or person. Times are in milliseconds, as messages have them."""

    def __init__(self, file: Path):
        file.parent.mkdir(parents=True, exist_ok=True)
        os.close(os.open(file, os.O_CREAT | os.O_WRONLY, 0o600))       # private conversations are in it
        file.chmod(0o600)
        self.file = file
        self._waiting: dict[tuple[str, str, str], tuple[float, str]] = {}
        self._db = sqlite3.connect(file)
        self._db.execute("PRAGMA auto_vacuum=FULL")                    # before there is a table: what is deleted gives its room back
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA synchronous=OFF")
        self._db.execute("CREATE TABLE IF NOT EXISTS said (net TEXT, place TEXT, id TEXT, time REAL, body TEXT, PRIMARY KEY (net, place, id))")
        self._db.execute("CREATE INDEX IF NOT EXISTS by_time ON said (net, place, time)")
        self._db.commit()

    # ── writing ──
    def add(self, net: str, place: str, message: dict) -> None:
        """One message, new or changed. It is written down with the next :meth:`flush`."""
        self._waiting[(net, place, message["id"])] = (message["time"], json.dumps(message, ensure_ascii=False))

    @property
    def waits(self) -> bool:
        return bool(self._waiting)

    def flush(self) -> None:
        if not self._waiting:
            return
        some, self._waiting = self._waiting, {}
        with self._db:
            self._db.executemany("INSERT OR REPLACE INTO said VALUES (?, ?, ?, ?, ?)", [(*key, *value) for key, value in some.items()])

    # ── reading, the oldest first ──
    def last(self, net: str, place: str, most: int, before: float | None = None) -> list[dict]:
        self.flush()
        rows = self._db.execute("SELECT body FROM said WHERE net = ? AND place = ? AND time <= ? ORDER BY time DESC LIMIT ?", (net, place, 1e18 if before is None else before, most)).fetchall()
        return [json.loads(r[0]) for r in reversed(rows)]

    def since(self, net: str, place: str, id: str, most: int = 3000) -> list[dict]:
        """From one message on, for somebody who goes to it."""
        self.flush()
        at = self._db.execute("SELECT time FROM said WHERE net = ? AND place = ? AND id = ?", (net, place, id)).fetchone()
        if at is None:
            return []
        rows = self._db.execute("SELECT body FROM said WHERE net = ? AND place = ? AND time >= ? ORDER BY time LIMIT ?", (net, place, at[0], most)).fetchall()
        return [json.loads(r[0]) for r in rows]

    def older(self, net: str, place: str, than: float) -> bool:
        return self._db.execute("SELECT 1 FROM said WHERE net = ? AND place = ? AND time < ? LIMIT 1", (net, place, than)).fetchone() is not None

    def search(self, net: str, place: str, words: str, most: int = 60) -> list[dict]:
        """What has these words in it, the newest first."""
        self.flush()
        wanted, out = words.casefold(), []
        for (body,) in self._db.execute("SELECT body FROM said WHERE net = ? AND place = ? ORDER BY time DESC", (net, place)):
            message = json.loads(body)
            if wanted in (message.get("text") or "").casefold():
                out.append(message)
                if len(out) >= most:
                    break
        return out

    # ── how much there is ──
    def count(self) -> int:
        return self._db.execute("SELECT COUNT(*) FROM said").fetchone()[0]

    def used(self) -> int:
        """Bytes the file takes."""
        return self._db.execute("PRAGMA page_count").fetchone()[0] * self._db.execute("PRAGMA page_size").fetchone()[0]

    def trim(self, days: int = 0, each: int = 0, size: int = 0) -> None:
        """Forget what is older than ``days``, more than ``each`` in one place, and then the oldest until it all fits in ``size`` bytes. 0 is no limit."""
        self.flush()
        with self._db:
            if days:
                self._db.execute("DELETE FROM said WHERE time < ?", (time.time() * 1000 - days * DAY,))
            if each:
                self._db.execute("DELETE FROM said WHERE rowid IN (SELECT rowid FROM (SELECT rowid, ROW_NUMBER() OVER (PARTITION BY net, place ORDER BY time DESC) AS n FROM said) WHERE n > ?)", (each,))
        while size and self.used() > size and (some := self.count()):
            with self._db:
                self._db.execute("DELETE FROM said WHERE rowid IN (SELECT rowid FROM said ORDER BY time LIMIT ?)", (max(50, some // 10),))

    def forget(self, net: str | None = None) -> None:
        """All of it, or all of one network."""
        self._waiting = {k: v for k, v in self._waiting.items() if net is not None and k[0] != net}
        with self._db:
            if net is None:
                self._db.execute("DELETE FROM said")
            else:
                self._db.execute("DELETE FROM said WHERE net = ?", (net,))

    def close(self) -> None:
        self.flush()
        self._db.close()


__all__ = ["History"]
