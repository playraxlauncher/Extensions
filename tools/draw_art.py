#!/usr/bin/env python3
"""Draw the banners, and the missing icons, of the extensions that are not games.

A game extension wears its publisher's art (``tools/fetch_art.py``). A tool has
none, so its picture is drawn: flat shapes on the same near-black as Playrax's
own icons, one colour each, all by the same hand. Change a drawing here and run
it again – the pictures are made, never edited.

    python3 tools/draw_art.py                    # all of them
    python3 tools/draw_art.py game_roulette      # just that one
"""

from __future__ import annotations

import math
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPointF, QRectF, Qt                              # noqa: E402
from PySide6.QtGui import (QColor, QFont, QGuiApplication, QImage, QLinearGradient,  # noqa: E402
                           QPainter, QPainterPath, QPen, QPolygonF, QRadialGradient)

REPO = Path(__file__).resolve().parents[1]
W, H = 1200, 412                    # what a card in the store is shaped like
MID = QPointF(W / 2, 150)           # its lower half is under the name
DARK, TILE = QColor("#17171e"), QColor("#24242e")
AMBER, BLUE, GREEN, VIOLET, PINK, TEAL = (QColor(c) for c in (
    "#f0b43c", "#508cff", "#2ecc8f", "#a07cff", "#ff7aa8", "#46cfdc"))
SILVER, PLUM, ORANGE, STEEL, CORAL, RED = (QColor(c) for c in (
    "#d8dbe6", "#c06cf0", "#ff9d3c", "#6fb2e8", "#ff6a5e", "#e8505b"))


def mix(a: QColor, b: QColor, much: float) -> QColor:
    return QColor.fromRgbF(*(x + (y - x) * much for x, y in zip(a.getRgbF()[:3], b.getRgbF()[:3], strict=True)))


def faint(colour: QColor, alpha: float) -> QColor:
    out = QColor(colour)
    out.setAlphaF(alpha)
    return out


# ── the pieces ───────────────────────────────────────────────────────────────
def tile(p: QPainter, at: QPointF, size: float, colour: QColor, radius: float = 0.24) -> None:
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(colour)
    p.drawRoundedRect(QRectF(at.x() - size / 2, at.y() - size / 2, size, size), size * radius, size * radius)


def stroke(p: QPainter, colour: QColor, width: float) -> None:
    p.setPen(QPen(colour, width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    p.setBrush(Qt.BrushStyle.NoBrush)


def trophy(p: QPainter, at: QPointF, s: float, colour: QColor) -> None:
    x, y = at.x(), at.y()
    stroke(p, colour, s * 0.09)
    for side in (-1, 1):
        p.drawEllipse(QPointF(x + side * s * 0.29, y - s * 0.19), s * 0.14, s * 0.14)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(colour)
    cup = QPainterPath(QPointF(x - s * 0.29, y - s * 0.4))
    cup.lineTo(x + s * 0.29, y - s * 0.4)
    cup.lineTo(x + s * 0.25, y - s * 0.06)
    cup.quadTo(x + s * 0.2, y + s * 0.14, x, y + s * 0.14)
    cup.quadTo(x - s * 0.2, y + s * 0.14, x - s * 0.25, y - s * 0.06)
    cup.closeSubpath()
    p.drawPath(cup)
    p.drawRect(QRectF(x - s * 0.045, y + s * 0.1, s * 0.09, s * 0.2))
    p.drawRoundedRect(QRectF(x - s * 0.22, y + s * 0.28, s * 0.44, s * 0.11), s * 0.05, s * 0.05)


def padlock(p: QPainter, at: QPointF, s: float, colour: QColor, hole: QColor, is_open: bool) -> None:
    x, y = at.x(), at.y()
    stroke(p, colour, s * 0.1)
    bow = QPainterPath(QPointF(x - s * 0.18, y + s * 0.02))
    bow.lineTo(x - s * 0.18, y - s * 0.18)
    bow.arcTo(QRectF(x - s * 0.18, y - s * 0.4, s * 0.36, s * 0.4), 180, -150 if is_open else -180)
    if not is_open:
        bow.lineTo(x + s * 0.18, y + s * 0.02)
    p.drawPath(bow)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(colour)
    p.drawRoundedRect(QRectF(x - s * 0.32, y - s * 0.02, s * 0.64, s * 0.46), s * 0.09, s * 0.09)
    p.setBrush(hole)
    p.drawEllipse(QPointF(x, y + s * 0.16), s * 0.06, s * 0.06)
    p.drawRoundedRect(QRectF(x - s * 0.03, y + s * 0.16, s * 0.06, s * 0.16), s * 0.03, s * 0.03)


def die(p: QPainter, at: QPointF, s: float, pips: int, colour: QColor, dot: QColor, turn: float) -> None:
    p.save()
    p.translate(at)
    p.rotate(turn)
    tile(p, QPointF(0, 0), s, colour, 0.22)
    p.setBrush(dot)
    k = s * 0.27
    where = {1: [(0, 0)], 3: [(-k, -k), (0, 0), (k, k)], 5: [(-k, -k), (k, -k), (0, 0), (-k, k), (k, k)],
             6: [(-k, -k), (-k, 0), (-k, k), (k, -k), (k, 0), (k, k)]}[pips]
    for x, y in where:
        p.drawEllipse(QPointF(x, y), s * 0.085, s * 0.085)
    p.restore()


def cover(p: QPainter, at: QPointF, s: float, colour: QColor, turn: float, glyph=None) -> None:
    """A game's cover, which is three wide and four and a bit tall."""
    p.save()
    p.translate(at)
    p.rotate(turn)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(colour)
    p.drawRoundedRect(QRectF(-s * 0.36, -s * 0.5, s * 0.72, s), s * 0.07, s * 0.07)
    if glyph is not None:
        glyph(p)
    p.restore()


def sparkle(p: QPainter, at: QPointF, s: float, colour: QColor) -> None:
    path = QPainterPath(QPointF(at.x(), at.y() - s))
    for i in range(1, 5):
        a = math.radians(90 * i - 90)
        path.quadTo(at, QPointF(at.x() + math.cos(a) * s, at.y() + math.sin(a) * s))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(colour)
    p.drawPath(path)


def layers(p: QPainter, at: QPointF, s: float, colours: list[QColor]) -> None:
    for i, colour in enumerate(colours):
        y = at.y() + s * (0.2 - 0.2 * i)
        p.setPen(QPen(DARK, s * 0.04, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.setBrush(colour)
        p.drawPolygon(QPolygonF([QPointF(at.x(), y - s * 0.26), QPointF(at.x() + s * 0.5, y),
                                 QPointF(at.x(), y + s * 0.26), QPointF(at.x() - s * 0.5, y)]))


def tick(p: QPainter, at: QPointF, s: float, colour: QColor) -> None:
    tile(p, at, s, colour, 0.5)
    stroke(p, DARK, s * 0.13)
    p.drawPolyline(QPolygonF([QPointF(at.x() - s * 0.2, at.y() + s * 0.02), QPointF(at.x() - s * 0.05, at.y() + s * 0.17),
                              QPointF(at.x() + s * 0.22, at.y() - s * 0.15)]))


# ── the banners ──────────────────────────────────────────────────────────────
def along(n: int, gap: float):
    """``n`` places either side of the middle, nearest first, as ``(place, how far out)``."""
    for i in range(1, n + 1):
        for side in (-1, 1):
            yield QPointF(MID.x() + side * (gap * i + 40), MID.y()), i, side


def achievements(p, c):
    for at, i, side in along(4, 122):
        won = (i + (side > 0)) % 3 != 0
        tile(p, at, 92, mix(TILE, c, 0.34 if won else 0.05))
        trophy(p, at, 58, faint(c, 0.75) if won else faint(QColor("white"), 0.1))
    tile(p, MID, 176, mix(TILE, c, 0.22))
    trophy(p, MID, 128, c)
    tick(p, QPointF(MID.x() + 76, MID.y() + 72), 46, GREEN)


def howlongtobeat(p, c):
    for n, (radius, share) in enumerate(((132, 0.88), (100, 0.52), (68, 0.3))):
        box = QRectF(MID.x() - radius, MID.y() + 6 - radius, radius * 2, radius * 2)
        stroke(p, mix(TILE, c, 0.12), 20)
        p.drawEllipse(box)
        stroke(p, mix(c, QColor("white"), n * 0.24), 20)
        p.drawArc(box, 90 * 16, round(-360 * share * 16))
    stroke(p, c, 9)
    p.drawPolyline(QPolygonF([QPointF(MID.x(), MID.y() - 22), QPointF(MID.x(), MID.y() + 6), QPointF(MID.x() + 20, MID.y() + 18)]))
    for at, i, side in along(3, 128):
        for row, long in enumerate((70, 46, 28)):
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(mix(TILE, c, 0.42 - i * 0.1 - row * 0.03))
            start = at.x() + side * 50 - (0 if side > 0 else long)
            p.drawRoundedRect(QRectF(start, at.y() - 30 + row * 30, long, 13), 6.5, 6.5)


def medal(p: QPainter, at: QPointF, size: float, metal: QColor, ink: QColor) -> None:
    g = QLinearGradient(at.x() - size / 2, at.y() - size / 2, at.x() + size / 2, at.y() + size / 2)
    for where, colour in ((0, metal.lighter(130)), (0.55, metal), (1, metal.darker(130))):
        g.setColorAt(where, colour)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(g)
    p.drawEllipse(at, size / 2, size / 2)
    stroke(p, ink, size * 0.09)
    s = size * 0.2
    p.drawPolyline(QPolygonF([QPointF(at.x() - s * 1.15, at.y() + s * 0.05), QPointF(at.x() - s * 0.3, at.y() + s * 0.85), QPointF(at.x() + s * 1.2, at.y() - s * 0.8)]))


def protondb(p, c):
    for at, i, _side in along(3, 142):
        metal = mix(DARK, QColor(("#cfb53b", "#a6a6a6", "#cd7f32", "#8a4a3a")[min(i, 3)]), 0.8 - i * 0.18)
        medal(p, at, 104 - i * 14, metal, faint(DARK, 0.75))
    medal(p, MID, 188, c, faint(DARK, 0.8))


def gift(p: QPainter, at: QPointF, size: float, colour: QColor, ribbon: QColor) -> None:
    """A box with a bow."""
    s, x, y = size / 2, at.x(), at.y()
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(mix(colour, DARK, 0.18))
    p.drawRoundedRect(QRectF(x - s * 0.84, y - s * 0.2, s * 1.68, s * 1.16), s * 0.12, s * 0.12)
    p.setBrush(colour)
    p.drawRoundedRect(QRectF(x - s, y - s * 0.46, s * 2, s * 0.44), s * 0.1, s * 0.1)
    p.setBrush(ribbon)
    p.drawRect(QRectF(x - s * 0.15, y - s * 0.46, s * 0.3, s * 1.42))
    for side in (-1, 1):
        path = QPainterPath(QPointF(x, y - s * 0.46))
        path.cubicTo(x + side * s * 0.2, y - s * 1.2, x + side * s * 0.98, y - s * 1.14, x + side * s * 0.74, y - s * 0.68)
        path.cubicTo(x + side * s * 0.62, y - s * 0.46, x + side * s * 0.3, y - s * 0.44, x, y - s * 0.46)
        stroke(p, ribbon, s * 0.15)
        p.drawPath(path)


def free_games(p, c):
    for at, i, side in along(3, 148):
        gift(p, QPointF(at.x(), at.y() + 12), 112 - i * 15, mix(TILE, c, 0.44 - i * 0.12), mix(TILE, c, 0.8 - i * 0.2))
    gift(p, QPointF(MID.x(), MID.y() + 16), 190, c, mix(c, QColor("white"), 0.78))


def heart(p: QPainter, at: QPointF, s: float, colour: QColor) -> None:
    x, y = at.x(), at.y()
    path = QPainterPath(QPointF(x, y + s * 0.44))
    path.cubicTo(x - s * 0.72, y - s * 0.02, x - s * 0.5, y - s * 0.56, x, y - s * 0.2)
    path.cubicTo(x + s * 0.5, y - s * 0.56, x + s * 0.72, y - s * 0.02, x, y + s * 0.44)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(colour)
    p.drawPath(path)


def wishlist(p, c):
    for at, i, side in along(3, 148):
        cover(p, QPointF(at.x(), at.y() + i * 5), 150 - i * 14, mix(TILE, c, 0.36 - i * 0.09), side * (3 + i * 4), lambda q, i=i: heart(q, QPointF(0, 0), 46 - i * 5, mix(TILE, c, 0.75 - i * 0.18)))
    heart(p, MID, 220, c)


def game_roulette(p, c):
    for at, i, side in along(4, 118):
        cover(p, QPointF(at.x() + side * 28, at.y() + i * i * 3), 142, mix(TILE, c, 0.4 - i * 0.08), side * (4 + i * 5))
    die(p, QPointF(MID.x() - 56, MID.y() + 14), 122, 5, c, DARK, -14)
    die(p, QPointF(MID.x() + 66, MID.y() - 14), 104, 3, mix(c, QColor("white"), 0.72), DARK, 17)


def demonstration_extension(p, c):
    def window(x: float, w: float, h: float, strength: float) -> None:
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(mix(TILE, c, 0.1))
        p.drawRoundedRect(QRectF(x - w / 2, MID.y() - h / 2, w, h), 16, 16)
        for i in range(3):
            tile(p, QPointF(x - w / 2 + 22 + i * 17, MID.y() - h / 2 + 20), 9, faint(c, strength), 0.5)
    for side in (-1, 1):
        window(MID.x() + side * 270, 210, 150, 0.4)
        for row in range(3):
            p.setBrush(faint(c, 0.32 - row * 0.07))
            p.drawRoundedRect(QRectF(MID.x() + side * 270 - 84, MID.y() - 32 + row * 32, 150 - row * 34, 14), 7, 7)
    window(MID.x(), 280, 210, 0.9)
    stroke(p, c, 17)
    for side in (-1, 1):
        p.drawPolyline(QPolygonF([QPointF(MID.x() + side * 52, MID.y() - 32), QPointF(MID.x() + side * 90, MID.y() + 14),
                                  QPointF(MID.x() + side * 52, MID.y() + 60)]))
    p.drawLine(QPointF(MID.x() + 16, MID.y() - 38), QPointF(MID.x() - 16, MID.y() + 66))


def migoto_mods(p, c):
    for at, i, side in along(3, 150):
        layers(p, QPointF(at.x() + side * 30, at.y() + 8), 120, [mix(TILE, c, 0.36 - i * 0.08 + n * 0.05) for n in range(2)])
    layers(p, QPointF(MID.x(), MID.y() + 12), 230, [mix(DARK, c, 0.42), mix(DARK, c, 0.7), c])


def anime_games(p, c):
    for at, i, side in along(3, 126):
        cover(p, QPointF(at.x() + side * 18, at.y() + 6), 130, mix(TILE, c, 0.34 - i * 0.07), 0)
    for turn, x, much in ((-15, -78, 0.35), (-5, -27, 0.55), (5, 27, 0.75), (15, 78, 1.0)):
        cover(p, QPointF(MID.x() + x, MID.y() + abs(turn) * 0.9 - 4), 204, mix(DARK, c, much), turn,
              (lambda q: sparkle(q, QPointF(0, 0), 44, faint(QColor("white"), 0.9))) if turn == 15 else None)


def shop(p: QPainter, at: QPointF, s: float, colour: QColor, letter: str = "") -> None:
    """A shop with its awning out, and a letter in the window."""
    x, y = at.x() - s / 2, at.y() - s / 2
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(mix(DARK, colour, 0.34))
    p.drawRoundedRect(QRectF(x + s * 0.09, y + s * 0.3, s * 0.82, s * 0.66), s * 0.06, s * 0.06)
    wide = s / 5
    for n in range(5):
        path = QPainterPath(QPointF(x + n * wide + (s * 0.06 if n == 0 else 0), y + s * 0.06))
        path.lineTo(x + (n + 1) * wide - (s * 0.06 if n == 4 else 0), y + s * 0.06)
        path.lineTo(x + (n + 1) * wide, y + s * 0.34)
        path.arcTo(QRectF(x + n * wide, y + s * 0.24, wide, s * 0.2), 0, -180)
        path.closeSubpath()
        p.setBrush(colour if n % 2 == 0 else mix(colour, QColor("white"), 0.62))
        p.drawPath(path)
    if letter:
        font = QFont("DejaVu Sans")
        font.setPixelSize(int(s * 0.42))
        font.setWeight(QFont.Weight.Black)
        p.setFont(font)
        p.setPen(mix(colour, QColor("white"), 0.45))
        p.drawText(QRectF(x, y + s * 0.42, s, s * 0.52), Qt.AlignmentFlag.AlignCenter, letter)


def pad(p: QPainter, at: QPointF, s: float, colour: QColor) -> None:
    """An old controller: a slab, a cross and two round buttons."""
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(colour)
    p.drawRoundedRect(QRectF(at.x() - s / 2, at.y() - s * 0.24, s, s * 0.48), s * 0.1, s * 0.1)
    p.setBrush(DARK)
    p.drawRoundedRect(QRectF(at.x() - s * 0.37, at.y() - s * 0.045, s * 0.24, s * 0.09), s * 0.015, s * 0.015)
    p.drawRoundedRect(QRectF(at.x() - s * 0.295, at.y() - s * 0.12, s * 0.09, s * 0.24), s * 0.015, s * 0.015)
    for dx, dy in ((0.17, 0.05), (0.31, -0.04)):
        p.drawEllipse(QPointF(at.x() + s * dx, at.y() + s * dy), s * 0.062, s * 0.062)


def store_banner(name: str, letter: str):
    def paint(p, c):
        for at, i, side in along(3, 138):
            cover(p, QPointF(at.x() + side * 62, at.y() + 6), 150 - i * 12, mix(TILE, c, 0.34 - i * 0.08), side * 4)
        shop(p, QPointF(MID.x(), MID.y() + 4), 216, c, letter)
    paint.__name__ = name
    return paint


def storefronts(p, c):
    for at, i, _side in along(3, 190):
        shop(p, QPointF(at.x(), at.y() + 14 + i * 4), 136 - i * 22, mix(TILE, c, 0.5 - i * 0.12))
    shop(p, QPointF(MID.x(), MID.y() + 4), 200, c)


def emulation(p, c):
    for at, i, side in along(3, 150):
        cover(p, QPointF(at.x() + side * 96, at.y() + 6), 146 - i * 14, mix(TILE, c, 0.36 - i * 0.08), 0)
    pad(p, QPointF(MID.x(), MID.y() + 4), 330, c)


STORES = {"epic_games": ("E", SILVER), "gog": ("G", PLUM), "amazon_games": ("A", ORANGE), "steam_library": ("S", STEEL),
          "itchio": ("i", CORAL), "humble_bundle": ("H", RED)}


def bubble(p: QPainter, at: QPointF, wide: float, tall: float, colour: QColor, left: bool = True) -> None:
    """What somebody says, with its tail to one side."""
    box = QRectF(at.x() - wide / 2, at.y() - tall / 2, wide, tall)
    path = QPainterPath()
    path.addRoundedRect(box, tall * 0.3, tall * 0.3)
    x, way = (box.left() + wide * 0.2, 1) if left else (box.right() - wide * 0.2, -1)
    tail = QPainterPath(QPointF(x, box.bottom() - 2))
    tail.lineTo(x - way * wide * 0.04, box.bottom() + tall * 0.26)
    tail.lineTo(x + way * wide * 0.2, box.bottom() - 2)
    tail.closeSubpath()
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(colour)
    p.drawPath(path.united(tail))


def words(p: QPainter, at: QPointF, wide: float, colour: QColor, lines=(1.0, 0.62), gap: float = 26, thick: float = 11) -> None:
    stroke(p, colour, thick)
    for i, share in enumerate(lines):
        y = (i - (len(lines) - 1) / 2) * gap
        p.drawLine(QPointF(at.x() - wide / 2, at.y() + y), QPointF(at.x() - wide / 2 + wide * share, at.y() + y))


def sign(p: QPainter, at: QPointF, size: float, colour: QColor, letters: str) -> None:
    font = QFont("Noto Sans")
    font.setPixelSize(round(size))
    font.setWeight(QFont.Weight.Bold)
    p.setFont(font)
    p.setPen(colour)
    p.drawText(QRectF(at.x() - 200, at.y() - 200, 400, 400), Qt.AlignmentFlag.AlignCenter, letters)


#: What is in the bubble of each service: a padlock, or a sign.
TALK = {"matrix": ("lock", "#22c995"), "xmpp": ("X", "#ff9a4d"), "irc": ("#", "#7f9bf0")}


def inside(p: QPainter, at: QPointF, s: float, what: str) -> None:
    padlock(p, at, s * 0.62, DARK, QColor("#ffffff"), False) if what == "lock" else sign(p, at, s * 0.8, DARK, what)


def talk_banner(name: str, what: str):
    def drawn(p, c):
        for x, y, w, left in ((-330, -46, 170, True), (-250, 60, 130, True), (320, -30, 190, False), (250, 72, 120, False)):
            bubble(p, QPointF(MID.x() + x, MID.y() + y), w, 66, faint(c, 0.26 if abs(x) > 300 else 0.16), left)
        bubble(p, QPointF(MID.x(), MID.y() - 8), 236, 176, c)
        inside(p, QPointF(MID.x(), MID.y() - 8), 150, what)
    drawn.__name__ = name
    return drawn


def chats(p, c):
    for x, y, w, left, colour in ((-330, 20, 180, True, TEAL), (-168, -52, 170, True, ORANGE), (186, 60, 170, False, PINK), (338, -34, 190, False, GREEN)):
        bubble(p, QPointF(MID.x() + x, MID.y() + y), w, 84, faint(colour, 0.5), left)
    bubble(p, QPointF(MID.x(), MID.y() - 6), 250, 160, c)
    words(p, QPointF(MID.x(), MID.y() - 6), 146, DARK, (1.0, 1.0, 0.55), 34, 13)


def talk_icon(p, c, what: str) -> None:
    bubble(p, QPointF(128, 116), 196, 150, c)
    inside(p, QPointF(128, 116), 128, what)


def headset(p: QPainter, at: QPointF, s: float, colour: QColor) -> None:
    """Somebody with a headset on, who is on Discord as likely as not."""
    stroke(p, colour, s * 0.085)
    p.setBrush(Qt.BrushStyle.NoBrush)
    band = QRectF(at.x() - s * 0.36, at.y() - s * 0.42, s * 0.72, s * 0.76)
    p.drawArc(band, 0, 180 * 16)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(colour)
    p.drawRoundedRect(QRectF(at.x() - s * 0.31, at.y() - s * 0.09, s * 0.62, s * 0.42), s * 0.15, s * 0.15)
    for side in (-1, 1):
        p.drawRoundedRect(QRectF(at.x() + side * s * 0.4 - s * 0.06, at.y() - s * 0.06, s * 0.12, s * 0.27), s * 0.06, s * 0.06)
    p.setBrush(DARK)
    for side in (-1, 1):
        p.drawEllipse(QPointF(at.x() + side * s * 0.135, at.y() + s * 0.1), s * 0.055, s * 0.07)


def discord(p, c):
    for x, y, w, left in ((-330, -46, 170, True), (-250, 60, 130, True), (320, -30, 190, False), (250, 72, 120, False)):
        bubble(p, QPointF(MID.x() + x, MID.y() + y), w, 66, faint(c, 0.26 if abs(x) > 300 else 0.16), left)
    headset(p, QPointF(MID.x(), MID.y() + 6), 250, c)


def icon_chats(p, c):
    bubble(p, QPointF(152, 92), 150, 104, faint(c, 0.45), False)
    bubble(p, QPointF(112, 142), 170, 112, c)
    words(p, QPointF(112, 142), 100, DARK, (1.0, 0.6), 32, 13)


#: Where music comes from: the letters on the record, and its colour.
MUSIC = {"spotify": ("S", "#1ed760"), "navidrome": ("N", "#4da3ff"), "jellyfin": ("J", "#b06be0"), "youtube_music": ("YT", "#ff4e45"), "soundcloud": ("SC", "#ff7a2f"), "deezer": ("D", "#a86bff"),
         "tidal": ("T", "#7fd1de"), "listen_moe": ("LM", "#ff5d8a"), "apple_music": ("A", "#ff5c7c"), "amazon_music": ("AM", "#2fc4e6")}


def record(p: QPainter, at: QPointF, s: float, colour: QColor, letters: str) -> None:
    """A record, with whose it is on the label."""
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#121217"))
    p.drawEllipse(at, s / 2, s / 2)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(QPen(faint(QColor("white"), 0.13), s * 0.008))
    for ring in (0.445, 0.4, 0.355, 0.31, 0.27):
        p.drawEllipse(at, s * ring, s * ring)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(colour)
    p.drawEllipse(at, s * 0.25, s * 0.25)
    font = QFont("Noto Sans")
    font.setWeight(QFont.Weight.Black)
    font.setPixelSize(round(s * (0.3 if len(letters) == 1 else 0.215)))
    p.setFont(font)
    p.setPen(QColor("#121217"))
    p.drawText(QRectF(at.x() - s / 4, at.y() - s / 4, s / 2, s / 2), Qt.AlignmentFlag.AlignCenter, letters)


def music_banner(name: str, letters: str):
    def note(at: QPointF, s: float, colour: QColor) -> None:
        stroke(p_, colour, s * 0.09)
        p_.drawLine(QPointF(at.x() - s * 0.16, at.y() + s * 0.22), QPointF(at.x() - s * 0.16, at.y() - s * 0.2))
        p_.drawLine(QPointF(at.x() + s * 0.22, at.y() + s * 0.14), QPointF(at.x() + s * 0.22, at.y() - s * 0.28))
        p_.drawLine(QPointF(at.x() - s * 0.16, at.y() - s * 0.2), QPointF(at.x() + s * 0.22, at.y() - s * 0.28))
        p_.setPen(Qt.PenStyle.NoPen)
        p_.setBrush(colour)
        for x, y in ((-0.25, 0.24), (0.13, 0.16)):
            p_.drawEllipse(QPointF(at.x() + s * x, at.y() + s * y), s * 0.12, s * 0.1)
    p_ = None

    def paint(p, c):
        nonlocal p_
        p_ = p
        for at, i, side in along(3, 152):
            at = QPointF(at.x() + side * 54, at.y())
            size = 116 - i * 13
            cover(p, at, size, mix(TILE, c, 0.42 - i * 0.12), side * 3)
            note(at, size * 0.5, mix(TILE, c, 0.8 - i * 0.2))
        record(p, MID, 192, c, letters)
    paint.__name__ = name
    return paint


BANNERS = {**{talk_banner(name, what): QColor(colour) for name, (what, colour) in TALK.items()}, chats: VIOLET, discord: QColor("#8590ff"), **{music_banner(name, letters): QColor(colour) for name, (letters, colour) in MUSIC.items()}, achievements: AMBER, howlongtobeat: BLUE, protondb: QColor("#b4c7dc"), free_games: GREEN, wishlist: QColor("#ff8fa8"), game_roulette: VIOLET,
           demonstration_extension: GREEN, migoto_mods: PINK, anime_games: TEAL,
           storefronts: BLUE, emulation: GREEN,
           **{store_banner(name, letter): colour for name, (letter, colour) in STORES.items()}}


# ── the icons the others already had ─────────────────────────────────────────
def icon_roulette(p, c):
    die(p, QPointF(108, 146), 124, 5, c, DARK, -12)
    die(p, QPointF(172, 92), 88, 3, mix(c, QColor("white"), 0.72), DARK, 16)


def icon_demonstration(p, c):
    stroke(p, c, 18)
    for side in (-1, 1):
        p.drawPolyline(QPolygonF([QPointF(128 + side * 38, 84), QPointF(128 + side * 82, 128), QPointF(128 + side * 38, 172)]))
    p.drawLine(QPointF(142, 74), QPointF(114, 182))


def music_icon(p, c, letters: str) -> None:
    g = QLinearGradient(0, 0, 256, 256)
    g.setColorAt(0, mix(DARK, c, 0.36))
    g.setColorAt(1, mix(DARK, c, 0.12))
    path = QPainterPath()
    path.addRoundedRect(QRectF(0, 0, 256, 256), 64, 64)
    p.fillPath(path, g)
    record(p, QPointF(128, 128), 204, c, letters)


ICONS = {**{name: (lambda p, c, what=what: talk_icon(p, c, what)) for name, (what, _c) in TALK.items()}, "chats": icon_chats, "discord": lambda p, c: headset(p, QPointF(128, 132), 214, c), **{name: (lambda p, c, letters=letters: music_icon(p, c, letters)) for name, (letters, _c) in MUSIC.items()}, "storefronts": lambda p, c: shop(p, QPointF(128, 130), 172, c), "emulation": lambda p, c: pad(p, QPointF(128, 128), 206, c),
         **{name: (lambda p, c, letter=letter: shop(p, QPointF(128, 130), 172, c, letter)) for name, (letter, _c) in STORES.items()},
         "protondb": lambda p, c: medal(p, QPointF(128, 128), 212, c, faint(DARK, 0.8)), "free_games": lambda p, c: gift(p, QPointF(128, 146), 196, c, mix(c, QColor("white"), 0.78)),
         "wishlist": lambda p, c: heart(p, QPointF(128, 134), 212, c), "game_roulette": icon_roulette, "demonstration_extension": icon_demonstration,
         "migoto_mods": lambda p, c: layers(p, QPointF(128, 134), 184, [mix(DARK, c, 0.42), mix(DARK, c, 0.7), c]),
         "anime_games": lambda p, c: (sparkle(p, QPointF(112, 142), 86, c), sparkle(p, QPointF(190, 72), 38, faint(c, 0.7)))}


def canvas(w: int, h: int) -> tuple[QImage, QPainter]:
    image = QImage(w, h, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    p = QPainter(image)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    return image, p


def draw(ext_id: str) -> None:
    home = next(REPO / part / ext_id for part in ("extensions", "examples") if (REPO / part / ext_id).is_dir())
    folder = home / "assets"
    folder.mkdir(exist_ok=True)
    paint, colour = next((f, c) for f, c in BANNERS.items() if f.__name__ == ext_id)
    image, p = canvas(W, H)
    wash = QLinearGradient(0, 0, W, H)
    wash.setColorAt(0, mix(DARK, colour, 0.2))
    wash.setColorAt(1, mix(DARK, colour, 0.05))
    p.fillRect(0, 0, W, H, wash)
    glow = QRadialGradient(MID, 420)
    glow.setColorAt(0, faint(colour, 0.2))
    glow.setColorAt(1, faint(colour, 0.0))
    p.fillRect(0, 0, W, H, glow)
    paint(p, colour)
    p.end()
    image.convertToFormat(QImage.Format.Format_RGB32).save(str(folder / "banner.png"))
    if ext_id in ICONS:
        image, p = canvas(256, 256)
        tile(p, QPointF(128, 128), 256, DARK, 0.25)
        ICONS[ext_id](p, colour)
        p.end()
        image.save(str(folder / "icon.png"))
    print(f"  {ext_id}")


def main() -> int:
    known = [f.__name__ for f in BANNERS]
    wanted = sys.argv[1:] or known
    for name in wanted:
        if name not in known:
            print(f"there is no drawing for {name}; there is: {', '.join(known)}")
            return 1
    _app = QGuiApplication.instance() or QGuiApplication([])
    for name in wanted:
        draw(name)
    return 0


if __name__ == "__main__":
    sys.exit(main())
