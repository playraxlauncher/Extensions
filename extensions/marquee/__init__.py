"""Marquee: a theme that replaces the whole of Playrax, to show that it can.

Most themes change colours. This one changes the window. Turning it on in
**Settings → Appearance** gives you a different launcher: a thin bar across
the top, the selected game filling everything below it as one large picture,
and the library as a single row of covers along the bottom that you scroll
with the wheel or walk with the arrow keys. No side panel, no splitter, no
tabs.

It exists as a demonstration, and it is a real one — there is nothing in here
that Playrax does not offer any other extension:

``ThemeDef``       the colours, and the ``metrics`` that square off every
                   corner in the app and enlarge the body text. A theme that
                   wants different proportions sets numbers; it does not fight
                   the stylesheet.
``Shell``          the layout, in ``shell.py``.
``LibraryView``    the cover rail, in ``rail.py``. Playrax hands it the games
                   already searched, filtered and sorted, and the shell takes
                   that same live widget rather than building a second one.
``Overlay``        the clock in the corner, which is three lines and sits over
                   everything.

The thing worth copying is not the look, it is that the shell re-uses Playrax
instead of reimplementing it. The Play button asks ``host.action_for`` what it
should say, so Install, Update and a download in progress all work. The
context menu is Playrax's, with every extension's entries in it. Other
extensions' screens are in the top bar and open in Playrax's own stack.
Playrax's region slots are filled, so a region written for the stock window
appears in here too. That is the difference between a shell and a fork, and
it is most of ``shell.py``.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap

from playrax.api import Extension, ThemeDef

from . import rail as rail_mod
from . import shell as shell_mod

#: Square corners, a slightly larger body size, and hairlines you can see.
#: Everything Playrax generates its stylesheet from, in one place.
METRICS = {
    "radius": 2,
    "radius_small": 2,
    "radius_large": 3,
    "border_width": 1,
    "padding_x": 16,
    "padding_y": 9,
    "control_height": 22,
    "font_size": 10.5,
    "font_size_small": 8.5,
    "font_size_title": 17,
    "letter_spacing": 2.0,
    "scrollbar": 8,
}

COLOURS = {
    "base": "#08080b",
    "surface": "#0d0d12",
    "raised": "#13131a",
    "elevated": "#1b1b24",
    "input": "#0f0f15",
    "accent": "#ffb627",
    "text": "#f4f1ea",
    "text_muted": "#9d9888",
    "text_faint": "#5f5b50",
    "border": "rgba(255,255,255,0.09)",
}

#: Appended to Playrax's generated stylesheet. Only the few things a metric
#: cannot say: capitalised headings, and a search box that is a line rather
#: than a box.
QSS = """
QLabel[role="section"] { text-transform: uppercase; }
QLineEdit[role="search"] {
    background: transparent;
    border: none;
    border-bottom: 1px solid rgba(255,255,255,0.14);
    border-radius: 0;
    padding-left: 26px;
}
QLineEdit[role="search"]:focus { border-bottom-color: #ffb627; }
QPushButton[variant="primary"] { text-transform: uppercase; letter-spacing: 1.4px; }
"""


class Marquee(Extension):
    """The theme, the layout, the library view and the overlay."""

    def activate(self) -> None:
        self.rail = None
        self._art: dict[tuple[str, str], QPixmap] = {}

        # The theme names the shell it belongs with, so choosing this look in
        # Settings → Appearance changes the layout too. Picking Playrax's own
        # layout back is one dropdown in the same place.
        self.api.themes.add(ThemeDef(
            key="marquee", name="Marquee", dark=True,
            colors=COLOURS, metrics=METRICS, qss=QSS,
            assets=str(self.dir / "assets"), shell="marquee"))

        self.api.ui.shell(self.build_shell, id="marquee", name="Marquee",
                          description="One row of covers, and the game filling the rest.")
        self.api.ui.library_view(self.build_rail, id="marquee", name="Marquee (one row)")
        self.api.ui.overlay(self.build_clock, id="marquee_clock")

    def deactivate(self) -> None:
        self._art.clear()

    # ── the pieces ──
    def build_shell(self, window, parent):
        return shell_mod.build(self, window, parent)

    def build_rail(self, parent):
        return rail_mod.build(self, parent)

    def build_clock(self, parent):
        """A clock in the top right. Three lines, over everything.

        Here to show what an overlay is for more than because anybody needs
        the time: it is drawn above the shell, it does not take part in any
        layout, and it lets clicks through.
        """
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QHBoxLayout, QWidget
        from playrax.api.ui import label

        holder = QWidget(parent)
        holder.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        # Laid out rather than positioned by hand: Playrax gives an overlay
        # the whole window, so top-right is a margin and a stretch.
        row = QHBoxLayout(holder)
        # Clear of the top bar: an overlay is given the whole window, and the
        # top right of that is where this shell keeps its buttons.
        row.setContentsMargins(0, shell_mod.TOP_BAR + 14, 20, 0)
        row.addStretch()
        clock = label("", "faint", size=8)
        row.addWidget(clock, 0, Qt.AlignmentFlag.AlignTop)

        def tick():
            import time
            clock.setText(time.strftime("%H:%M"))

        timer = QTimer(holder)
        timer.timeout.connect(tick)
        timer.setInterval(10_000)
        timer.start()
        tick()
        return holder

    # ── what the shell needs to draw a game ──
    def art(self, game, kind: str) -> QPixmap:
        """A game's picture, decoded once and kept.

        Decoding 4K key art takes long enough to be seen if it happens every
        time the selection moves, and walking the rail with the arrow keys
        moves it a lot.
        """
        key = (getattr(game, "id", ""), kind)
        if key in self._art:
            return self._art[key]
        path = self.api.artwork.path(game, kind) or ""
        pixmap = QPixmap(path) if path else QPixmap()
        self._art[key] = pixmap
        return pixmap

    def cover_for(self, game) -> QPixmap:
        """A cover for the rail, falling back to the hero when there is none.

        A row of covers with gaps in it looks broken; a hero cropped to a
        portrait shape looks deliberate.
        """
        cover = self.art(game, "cover")
        return cover if not cover.isNull() else self.art(game, "hero")

    def facts(self, game) -> list[str]:
        """The line under the logo: what Playrax knows that is worth a word."""
        from playrax.api.run import format_playtime
        out = []
        meta = self.api.metadata.of(game) or {}
        if meta.get("release_year"):
            out.append(str(meta["release_year"]))
        genres = meta.get("genres") or []
        if genres:
            out.append(", ".join(list(genres)[:2]))
        played = self.api.library.playtime(game)
        out.append(format_playtime(played) if played else "Never played")
        if self.api.process.is_running(game):
            out.append("Running")
        return out
