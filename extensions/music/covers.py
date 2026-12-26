"""The pictures of what is played, as files: the console and the menu over a game are painted from those."""

from __future__ import annotations

import hashlib
import os
import threading
import time
from pathlib import Path

import requests
from PySide6.QtCore import QObject, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QImage, QLinearGradient, QPainter

from .model import Thing

#: The largest a cover is kept, in pixels, and how much room all of them may take.
SIDE = 640
ROOM = 300 * 1024 * 1024
#: How long one that could not be had is left alone, in seconds.
REST = 600.0
#: What a cover is drawn in for something that has none. Which two is always the same for the same name.
PAIRS = (("#5b4bd6", "#b04fc8"), ("#0e7c86", "#3fc1a1"), ("#c2410c", "#f0a03c"), ("#1d4ed8", "#38a3e8"), ("#9d174d", "#f0628a"), ("#166534", "#7fb83f"),
         ("#4338ca", "#4fb3d9"), ("#7c2d12", "#d9655b"), ("#334e8a", "#8a6fd1"), ("#0f5a6b", "#6ab7c9"), ("#6b2170", "#e0708c"), ("#53590f", "#d1a93a"))


def initials(words: str) -> str:
    """One or two letters for a name: of its first word and its last."""
    some = [w for w in "".join(c if c.isalnum() or c.isspace() else " " for c in words).split() if w]
    if not some:
        return "♪"
    first, last = some[0], some[-1]
    return (first[:3] if first.isdigit() and len(some) == 1 else first[0] + (last[0] if len(some) > 1 else "")).upper()


def drawn(title: str, side: int = 480) -> QImage:
    """A cover for something without one: two colours and the letters it begins with, so that a wall of them can be told apart."""
    n = int(hashlib.sha1(title.casefold().encode()).hexdigest()[:8], 16)
    one, two = PAIRS[n % len(PAIRS)]
    img = QImage(side, side, QImage.Format.Format_RGB32)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    g = QLinearGradient(0, 0, side, side)
    g.setColorAt(0.0, QColor(one))
    g.setColorAt(1.0, QColor(two))
    p.fillRect(img.rect(), g)
    p.setPen(Qt.PenStyle.NoPen)
    turn = n // 97 % 4
    corner = QPointF(side if turn & 1 else 0, side if turn & 2 else 0)
    for size, share in ((0.92, 0.07), (0.66, 0.08), (0.40, 0.10)):
        p.setBrush(QColor(255, 255, 255, round(255 * share)))
        p.drawEllipse(corner, side * size, side * size)
    font = QFont("Noto Sans")
    letters = initials(title)
    font.setPixelSize(round(side * (0.40 if len(letters) < 3 else 0.30)))
    font.setWeight(QFont.Weight.Bold)
    p.setFont(font)
    p.setPen(QColor(255, 255, 255, 235))
    p.drawText(QRectF(img.rect()), Qt.AlignmentFlag.AlignCenter, letters)
    p.end()
    return img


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
        self._failed: set[str] = set()
        self._lock = threading.Lock()
        self._soon = QTimer(self)                        # many come at once, and each would have everything painted anew
        self._soon.setSingleShot(True)
        self._soon.setInterval(120)
        self._soon.timeout.connect(self.came)
        self._web = requests.Session()
        self._web.headers["User-Agent"] = "Playrax"
        hub.api.jobs.run_async(self._tidy)
        hub.api.events.on("cache_cleared", self.emptied)

    def emptied(self) -> None:
        """Somebody has emptied the cache, and all of them are fetched again when they are next looked at."""
        self._files.clear()
        self._asked.clear()
        self._failed.clear()
        self.came.emit()

    def of(self, thing: Thing | None) -> str:
        """The picture of a thing, and one that is drawn where it has none or its own could not be had."""
        if thing is None or not thing.title:
            return ""
        return self.file(thing.cover) or ("" if self._on_its_way(thing.cover) else self.file(f"drawn:{thing.title[:80]}"))

    def _on_its_way(self, ref: str) -> bool:
        return bool(ref) and ref in self._asked and ref not in self._failed and time.monotonic() - self._asked[ref] < 12

    def file(self, ref: str) -> str:
        if not ref:
            return ""
        if ref in self._files:
            return self._files[ref]
        if ref.startswith("/"):
            self._files[ref] = ref if os.path.isfile(ref) else ""
            return self._files[ref]
        if time.monotonic() - self._asked.get(ref, -REST) < REST:
            return ""                                    # it is said when it has come, and the disk is not asked for it until then
        path = self.folder / f"{hashlib.sha1(ref.encode()).hexdigest()}.jpg"
        if path.is_file():
            self._files[ref] = str(path)
            return str(path)
        if time.monotonic() - self._asked.get(ref, -REST) >= REST:
            self._asked[ref] = time.monotonic()
            self._failed.discard(ref)

            def failed(exc) -> None:
                self.hub.api.log.debug("cover %s: %s", ref[:80], exc)
                self._came(ref, path, False)
            self.hub.api.jobs.run_async(self._fetch, ref, path, on_done=lambda ok: self._came(ref, path, ok), on_error=failed)
        return ""

    def _came(self, ref: str, path: Path, ok: bool) -> None:
        if ok:
            self._files[ref] = str(path)
        else:
            self._failed.add(ref)
        self._soon.start()

    def _fetch(self, ref: str, path: Path) -> bool:
        self.folder.mkdir(parents=True, exist_ok=True)
        if ref.startswith("drawn:"):
            part = path.with_suffix(f".{threading.get_ident()}.part")
            if not drawn(ref[6:]).save(str(part), "JPG", 92):
                return False
            os.replace(part, path)
            return True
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
        self.folder.mkdir(parents=True, exist_ok=True)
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


__all__ = ["Covers", "drawn", "initials"]
