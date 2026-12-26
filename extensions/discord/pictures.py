"""The faces and pictures on Discord's page, as files, for the pages Playrax paints itself. They are fetched once, from where the page has them."""

from __future__ import annotations

import hashlib
import time

from PySide6.QtCore import QObject, QTimer, Signal

#: Where Discord keeps pictures. What somebody has linked to from elsewhere is not fetched: its owner would see who looks at it.
FROM = ("https://cdn.discordapp.com/", "https://media.discordapp.net/", "https://images-ext-1.discordapp.net/", "https://images-ext-2.discordapp.net/")
KEPT = 14 * 24 * 3600


class Pictures(QObject):
    came = Signal()

    def __init__(self, api, parent=None):
        super().__init__(parent)
        self.api = api
        self.folder = api.storage.cache_dir / "pictures"
        self._on_the_way: set[str] = set()
        self._there: set[str] = set()
        self._soon = QTimer(self)
        self._soon.setSingleShot(True)
        self._soon.setInterval(120)
        self._soon.timeout.connect(self.came)
        api.jobs.run_async(self._tidy)
        api.events.on("cache_cleared", self._emptied)

    def _emptied(self) -> None:
        self._there.clear()
        self._on_the_way.clear()
        self.came.emit()

    def _tidy(self) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        for file in self.folder.iterdir():
            if time.time() - file.stat().st_mtime > KEPT:
                file.unlink(missing_ok=True)

    def of(self, address: str) -> str:
        """Its file, or ``""`` until there is one."""
        if not address.startswith(FROM):
            return ""
        file = self.folder / hashlib.sha1(address.encode()).hexdigest()
        if address in self._there or file.is_file():
            self._there.add(address)
            return str(file)
        if address not in self._on_the_way:
            self._on_the_way.add(address)
            self.api.jobs.run_async(self.api.net.download, address, file, on_done=lambda _f: self._came(address), on_error=lambda _exc: QTimer.singleShot(30_000, self, lambda: self._on_the_way.discard(address)))
        return ""

    def _came(self, address: str) -> None:
        self._there.add(address)
        self._on_the_way.discard(address)
        self._soon.start()


__all__ = ["Pictures"]
