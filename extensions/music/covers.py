"""The pictures of what is played, as files: the console and the menu over a game are painted from those."""

from __future__ import annotations

import hashlib
import os
import threading
import time
from pathlib import Path

import requests
from PySide6.QtCore import QObject, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QImage

#: The largest a cover is kept, in pixels, and how much room all of them may take.
SIDE = 640
ROOM = 300 * 1024 * 1024
#: How long one that could not be had is left alone, in seconds.
REST = 600.0


class Covers(QObject):
    """``file(ref)`` answers at once, with nothing where a picture is still on its way. ``came`` says when some have arrived.

    A ``ref`` is a file, an address, or ``own:<source>:<what>``, which that
    source reads for itself.
    """

    came = Signal()

    def __init__(self, hub):
        super().__init__()
        self.hub = hub
        self.folder = Path(hub.api.storage.cache_dir) / "covers"
        self.folder.mkdir(parents=True, exist_ok=True)
        self._files: dict[str, str] = {}
        self._asked: dict[str, float] = {}
        self._lock = threading.Lock()
        self._soon = QTimer(self)                        # many come at once, and each would have everything painted anew
        self._soon.setSingleShot(True)
        self._soon.setInterval(120)
        self._soon.timeout.connect(self.came)
        self._web = requests.Session()
        self._web.headers["User-Agent"] = "Playrax"
        hub.api.jobs.run_async(self._tidy)

    def file(self, ref: str) -> str:
        if not ref:
            return ""
        if ref in self._files:
            return self._files[ref]
        if ref.startswith("/"):
            self._files[ref] = ref if os.path.isfile(ref) else ""
            return self._files[ref]
        path = self.folder / f"{hashlib.sha1(ref.encode()).hexdigest()}.jpg"
        if path.is_file():
            self._files[ref] = str(path)
            return str(path)
        if time.monotonic() - self._asked.get(ref, -REST) >= REST:
            self._asked[ref] = time.monotonic()
            self.hub.api.jobs.run_async(self._fetch, ref, path, on_done=lambda ok: self._came(ref, path, ok), on_error=lambda exc: self.hub.api.log.debug("cover %s: %s", ref[:80], exc))
        return ""

    def _came(self, ref: str, path: Path, ok: bool) -> None:
        if ok:
            self._files[ref] = str(path)
            self._soon.start()

    def _fetch(self, ref: str, path: Path) -> bool:
        if ref.startswith("own:"):
            _own, source_id, what = ref.split(":", 2)
            source = self.hub.source(source_id)
            data = source.cover(what) if source is not None else None
        elif ref.startswith(("https://", "http://")):
            answer = self._web.get(ref, timeout=20)
            data = answer.content if answer.ok and len(answer.content) < 20_000_000 else None
        else:
            data = None
        img = QImage.fromData(data) if data else QImage()
        if img.isNull():
            return False
        if max(img.width(), img.height()) > SIDE:
            img = img.scaled(QSize(SIDE, SIDE), Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        if img.hasAlphaChannel():                        # a station's sign on nothing would be a sign on black
            plain = QImage(img.size(), QImage.Format.Format_RGB32)
            plain.fill(Qt.GlobalColor.white)
            from PySide6.QtGui import QPainter
            p = QPainter(plain)
            p.drawImage(0, 0, img)
            p.end()
            img = plain
        part = path.with_suffix(f".{threading.get_ident()}.part")
        with self._lock:
            if not img.save(str(part), "JPG", 90):
                return False
            os.replace(part, path)
        return True

    def _tidy(self) -> None:
        """Let go of the ones nobody has looked at for longest, once there are too many."""
        found = []
        for path in self.folder.iterdir():
            try:
                stat = path.stat()
            except OSError:
                continue
            found.append((max(stat.st_atime, stat.st_mtime), stat.st_size, path))
        size = sum(one[1] for one in found)
        for _when, much, path in sorted(found):
            if size <= ROOM:
                break
            path.unlink(missing_ok=True)
            size -= much


__all__ = ["Covers"]
