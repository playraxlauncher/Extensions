"""Who is in the call, over a game. Run by a process of Playrax's that only paints, so nothing of the extension's can be used in here."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QFontMetricsF, QPen, QPixmap, QTransform

from playrax.api.layer import Layer

LINE, FACE, GAP = 40, 30, 10
SPEAKS = QColor("#3ba55d")


class InCall(Layer):
    def __init__(self, layer: bool = False, scope: str = ""):
        super().__init__(layer, scope)
        self._faces: dict[str, QPixmap] = {}

    def people(self) -> list[dict]:
        return list(self.said.get("people") or [])[:12]

    def wanted(self) -> tuple[int, int]:
        metrics = QFontMetricsF(self.lettering(15, bold=True))
        widest = max((metrics.horizontalAdvance(p["name"][:24]) for p in self.people()), default=60)
        return round(widest) + FACE + 44, max(1, len(self.people())) * LINE + GAP

    def told(self, before: dict) -> None:
        was = {p["name"]: p["speaking"] for p in before.get("people") or []}
        for p in self.people():
            if p["speaking"] != was.get(p["name"], False):
                self.move_to(f"speaks {p['name']}", 1.0 if p["speaking"] else 0.0, 0.15)

    def paint(self, p) -> None:
        wide, _tall = self.wanted()
        right = "right" in str(self.said.get("at"))
        p.setFont(self.lettering(15, bold=True))
        for i, one in enumerate(self.people()):
            near, y = self.at(f"speaks {one['name']}", 1.0 if one["speaking"] else 0.0), GAP / 2 + i * LINE
            name = one["name"][:24]
            long = QFontMetricsF(p.font()).horizontalAdvance(name) + FACE + 32
            box = QRectF(wide - long if right else 0, y, long, LINE - 6)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(self.colour("elevated", 0.55 + 0.35 * near))
            p.drawRoundedRect(box, box.height() / 2, box.height() / 2)
            middle = QPointF(box.left() + 4 + FACE / 2, box.center().y())
            face = self._face(one.get("picture") or "")
            if face is not None:
                brush = QBrush(face)
                share = FACE / max(1, face.width())
                brush.setTransform(QTransform.fromTranslate(middle.x() - FACE / 2, middle.y() - FACE / 2).scale(share, share))
                p.setBrush(brush)
                p.drawEllipse(middle, FACE / 2, FACE / 2)
            else:
                p.setBrush(QColor(one.get("colour") or "#6d6fd8"))
                p.drawEllipse(middle, FACE / 2, FACE / 2)
                p.setPen(QColor("#ffffff"))
                p.drawText(QRectF(middle.x() - FACE / 2, middle.y() - FACE / 2, FACE, FACE), Qt.AlignmentFlag.AlignCenter, one.get("letters") or name[:1].upper())
            if near > 0.01:
                ring = QColor(SPEAKS)
                ring.setAlphaF(near)
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(QPen(ring, 3))
                p.drawEllipse(middle, FACE / 2, FACE / 2)
            p.setPen(self.colour("text", 0.72 + 0.28 * near))
            p.drawText(QRectF(middle.x() + FACE / 2 + 10, box.top(), long, box.height()), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, name)

    def _face(self, file: str) -> QPixmap | None:
        if file and file not in self._faces:
            self._faces[file] = QPixmap(file)
        found = self._faces.get(file)
        return found if found is not None and not found.isNull() else None
