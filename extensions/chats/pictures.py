"""Faces and pictures at the size they are wanted at, cut round or with corners, made off the interface thread."""

from __future__ import annotations

from pathlib import Path

import shiboken6
from PySide6.QtCore import QObject, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QImage, QImageReader, QPainter, QPainterPath, QPixmap

from playrax.api import icons, theme

#: What a face is painted on where there is no picture, one of them for each name.
COLOURS = ("#c2577a", "#a25fc4", "#6d6fd8", "#3d86d1", "#2b9a9a", "#3f9b5b", "#8f8a2e", "#c47a2c", "#c4593f")


def colour_of(name: str) -> QColor:
    return QColor(COLOURS[sum(map(ord, name)) % len(COLOURS)])


def letters(name: str) -> str:
    """One or two, for somebody without a picture."""
    words = [w for w in name.replace("#", " ").replace("@", " ").replace("_", " ").split() if w[0].isalnum()]
    return "".join(w[0] for w in words[:2]).upper() if words else (name.strip("#@! ")[:1] or "?").upper()


class Pictures(QObject):
    """``None`` while one is still being read."""

    came = Signal()

    def __init__(self, api, parent=None):
        super().__init__(parent)
        self.api = api
        self._made: dict[tuple, QPixmap | None] = {}
        self._soon = QTimer(self)
        self._soon.setSingleShot(True)
        self._soon.setInterval(40)
        self._soon.timeout.connect(self.came)

    def get(self, file: str, size: QSize, dpr: float = 1.0, *, whole: bool = False) -> QPixmap | None:
        """``whole`` has all of it in there, and otherwise it fills the size."""
        if not file or size.isEmpty():
            return None
        key = (file, size.width(), size.height(), dpr, whole)
        if key not in self._made:
            while len(self._made) >= 500:
                self._made.pop(next(iter(self._made)))
            self._made[key] = None
            self.api.jobs.run_async(self._cut, file, size * dpr, whole, on_done=lambda img: self._read(key, img, dpr))
        return self._made[key]

    def _read(self, key: tuple, img: QImage, dpr: float) -> None:
        if not img.isNull() and shiboken6.isValid(self):
            pix = QPixmap.fromImage(img)
            pix.setDevicePixelRatio(dpr)
            self._made[key] = pix
            self._soon.start()

    @staticmethod
    def _cut(file: str, size: QSize, whole: bool) -> QImage:
        reader = QImageReader(file)
        reader.setAutoTransform(True)
        reader.setDecideFormatFromContent(True)
        QImageReader.setAllocationLimit(512)
        img = reader.read()
        if img.isNull():
            return img
        img = img.scaled(size, Qt.AspectRatioMode.KeepAspectRatio if whole else Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
        return img if whole else img.copy((img.width() - size.width()) // 2, (img.height() - size.height()) // 2, size.width(), size.height())


def face(p: QPainter, box: QRectF, pictures: Pictures, file: str, name: str, *, state: str = "", icon: str = "", behind: QColor | None = None, square: bool = False) -> None:
    """Somebody's picture, or the first letters of their name. ``state`` puts a dot at its edge."""
    path = QPainterPath()
    path.addRoundedRect(box, box.width() * 0.28, box.width() * 0.28) if square else path.addEllipse(box)
    pix = pictures.get(file, box.size().toSize(), p.device().devicePixelRatioF()) if file else None
    if pix is not None:
        p.save()
        p.setClipPath(path, Qt.ClipOperation.IntersectClip)
        p.drawPixmap(box, pix, QRectF(pix.rect()))
        p.restore()
    else:
        p.fillPath(path, colour_of(name))
        if icon:
            sign = icons.pixmap(icon, round(box.width() * 0.5), QColor("#ffffff"))
            side = sign.deviceIndependentSize()
            p.drawPixmap(QPointF(box.center().x() - side.width() / 2, box.center().y() - side.height() / 2), sign)
        else:
            font = theme.font(9, QFont.Weight.DemiBold)
            font.setPixelSize(max(7, round(box.width() * 0.4)))
            p.setFont(font)
            p.setPen(QColor("#ffffff"))
            p.drawText(box, Qt.AlignmentFlag.AlignCenter, letters(name))
    if state in ("online", "unavailable"):
        side = max(8.0, box.width() * 0.3)
        dot = QRectF(box.right() - side + 1, box.bottom() - side + 1, side, side)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(behind or theme.current().c("base"))
        p.drawEllipse(dot)
        p.setBrush(theme.current().c("success") if state == "online" else theme.current().c("warning"))
        p.drawEllipse(dot.adjusted(2, 2, -2, -2))


def glyph(p: QPainter, box: QRectF, sign: str) -> None:
    """For a service that has no pictures: a quiet tile with ``#`` for a room and ``@`` for a person, and no made-up face."""
    t = theme.current()
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(t.c("text", 0.07))
    p.drawRoundedRect(box, box.width() * 0.28, box.width() * 0.28)
    font = theme.font(9, QFont.Weight.DemiBold)
    font.setPixelSize(max(8, round(box.width() * 0.46)))
    p.setFont(font)
    p.setPen(t.c("text_muted"))
    p.drawText(box, Qt.AlignmentFlag.AlignCenter, sign)


def badge(p: QPainter, box: QRectF, pictures: Pictures, chat, *, state: str = "") -> None:
    """The picture of a chat, as its service has it: a face or a room's picture, or a sign where there are none."""
    account = chat.account
    if not account.faces:
        glyph(p, box, "@" if chat.kind == "person" else "#")
        return
    face(p, box, pictures, account.picture(chat.picture) if chat.picture else "", chat.name, state=state or (chat.state if chat.kind == "person" else ""), square=chat.kind != "person")


def lettered(folder: Path, name: str) -> str:
    """The letters of somebody without a picture as a file, for the pages Playrax paints itself."""
    said, colour = letters(name), colour_of(name)
    file = folder / f"{colour.name()[1:]}-{'-'.join(f'{ord(c):x}' for c in said)}.png"
    if not file.is_file():
        folder.mkdir(parents=True, exist_ok=True)
        img = QImage(160, 160, QImage.Format.Format_RGB32)
        img.fill(colour)
        p = QPainter(img)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        font = theme.font(9, QFont.Weight.DemiBold)
        font.setPixelSize(66)
        p.setFont(font)
        p.setPen(QColor("#ffffff"))
        p.drawText(img.rect(), Qt.AlignmentFlag.AlignCenter, said)
        p.end()
        img.save(str(file))
    return str(file)


__all__ = ["Pictures", "badge", "colour_of", "face", "glyph", "lettered", "letters"]
