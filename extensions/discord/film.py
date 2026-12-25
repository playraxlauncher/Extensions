"""A stream somebody watches, inside Playrax: what Discord's app shows of it, large. The sound comes from the app itself."""

from __future__ import annotations

from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QSizePolicy, QWidget

from playrax.api import tr


def part_of(size: tuple[int, int], about: dict) -> QRectF:
    """Where in the picture of the whole page the stream is. All of it, where there is none."""
    wide, tall = size
    film, across, down = about.get("film"), float(about.get("deviceWidth") or 0), float(about.get("deviceHeight") or 0)
    if not film or across <= 0 or down <= 0:
        return QRectF(0, 0, wide, tall)
    x, y, w, h = film
    top = float(about.get("offsetTop") or 0)
    return QRectF(x * wide / across, (y + top) * tall / down, w * wide / across, h * tall / down).intersected(QRectF(0, 0, wide, tall))


class Film(QWidget):
    def __init__(self, app, parent=None):
        super().__init__(parent)
        self.app, self.image, self.part = app, QImage(), QRectF()
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumSize(320, 180)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)
        app.film.connect(self._came)

    @property
    def there(self) -> bool:
        return bool((self.app.state.get("call") or {}).get("film"))

    def _came(self, data: bytes, about) -> None:
        if not self.isVisible():
            return
        image = QImage.fromData(data)
        if not image.isNull():
            self.image, self.part = image, part_of((image.width(), image.height()), about)
            self.update()

    def showEvent(self, e):                              # noqa: N802 – Qt
        super().showEvent(e)
        self.app.see(f"film {id(self)}", True)

    def hideEvent(self, e):                              # noqa: N802 – Qt
        super().hideEvent(e)
        who = f"film {id(self)}"
        QTimer.singleShot(0, lambda app=self.app: app.see(who, False))

    def paintEvent(self, _):                             # noqa: N802 – Qt
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#000000"))
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        if self.image.isNull() or not self.there:
            p.setPen(QColor(255, 255, 255, 170))
            p.drawText(self.rect().adjusted(30, 30, -30, -30), Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, tr("discord_no_film"))
            return
        share = min(self.width() / self.part.width(), self.height() / self.part.height())
        wide, tall = self.part.width() * share, self.part.height() * share
        p.drawImage(QRectF((self.width() - wide) / 2, (self.height() - tall) / 2, wide, tall), self.image, self.part)


__all__ = ["Film", "part_of"]
