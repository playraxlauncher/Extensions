"""Marquee's window: the whole of Playrax, rebuilt.

Playrax's layout is a library panel down the left and a game page on the
right, split by a draggable handle. This has none of that. It is:

* a **thin top bar** — the name, a search box, and the buttons for everything
  Playrax's sidebar had;
* a **full-bleed hero** filling everything between, with the game's logo and
  its facts over it and one large Play button;
* the **cover rail** along the bottom, which is the library.

No panel, no splitter, no tabs. Which is the point: this file is here to show
that a layout can be replaced outright and still be a working launcher,
because everything that makes it work is reached through ``api`` rather than
by being drawn.

This is a *theme's* layout, not an extension's. It is loaded only when the
Marquee theme is the one in use, from ``layout.py`` beside ``theme.json``, and
it is handed the live window — everything else it needs it asks the window
for, through ``api.ui.shell_host``.

It is also a reasonable example of being a good host. It is not enough to
draw a pretty window; a layout that loses the other extensions breaks them.
This one:

* puts every extension's **sidebar screens** in the top bar, and shows them
  in the same stack Playrax uses, so they appear exactly as their authors
  intended;
* fills Playrax's named **region slots**, so a region written for the stock
  window turns up here too;
* leaves the **library panel** parked rather than destroyed, so the search
  box can drive Playrax's real filtering and switching back to Playrax's
  layout is instant;
* asks ``host.action_for`` what the Play button should say, instead of
  guessing — so "Install", "Update" and a download in progress all still work
  for a game an extension provides.
"""

from __future__ import annotations

from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPixmap
from PySide6.QtWidgets import (QHBoxLayout, QStackedWidget, QVBoxLayout, QWidget)

from playrax.api.run import format_playtime
from playrax.api.ui import IconButton, SearchField, font, label, shell_host, theme

from playrax.core import artwork

# A theme folder is loaded as a package, so its other modules are siblings.
from . import rail as rail_mod

TOP_BAR = 54
#: Tall enough for a cover and the lift a selected one gets.
RAIL_HEIGHT = 226


class Artwork:
    """A game's pictures, decoded once and kept.

    Decoding 4K key art takes long enough to be seen if it happens every time
    the selection moves, and walking the rail with the arrow keys moves it a
    lot.
    """

    def __init__(self):
        self._cache: dict[tuple[str, str], QPixmap] = {}

    def get(self, game, kind: str) -> QPixmap:
        key = (getattr(game, "id", ""), kind)
        if key not in self._cache:
            path = artwork.effective_path(game, kind) or ""
            self._cache[key] = QPixmap(path) if path else QPixmap()
        return self._cache[key]

    def cover(self, game) -> QPixmap:
        """A cover for the rail, falling back to the hero when there is none.

        A row of covers with gaps in it looks broken; a hero cropped to a
        portrait shape looks deliberate.
        """
        cover = self.get(game, "cover")
        return cover if not cover.isNull() else self.get(game, "hero")

    def clear(self) -> None:
        self._cache.clear()


class Hero(QWidget):
    """The selected game, as big as the window will allow.

    Painted rather than built out of widgets: it is one picture with a
    gradient and some text on it, and a painter says that in forty lines
    where a layout would take two hundred.
    """

    def __init__(self, host, parent=None):
        super().__init__(parent)
        self.host = host
        self.game = None
        self._hero = QPixmap()
        self._logo = QPixmap()
        self._facts: list[str] = []

    def show_game(self, game, hero: QPixmap, logo: QPixmap, facts: list[str]) -> None:
        self.game, self._hero, self._logo, self._facts = game, hero, logo, facts
        self.update()

    def paintEvent(self, _):
        t = theme()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        area = self.rect()
        painter.fillRect(area, t.c("base"))

        if not self._hero.isNull():
            scaled = self._hero.scaled(area.size(), Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                                       Qt.TransformationMode.SmoothTransformation)
            painter.drawPixmap((area.width() - scaled.width()) // 2,
                               (area.height() - scaled.height()) // 2, scaled)
            # Darkened from the bottom, because that is where the text is and
            # key art is bright exactly where it is inconvenient.
            fade = QLinearGradient(0, area.height() * 0.25, 0, area.height())
            fade.setColorAt(0.0, QColor(0, 0, 0, 20))
            fade.setColorAt(0.55, QColor(0, 0, 0, 150))
            fade.setColorAt(1.0, QColor(0, 0, 0, 235))
            painter.fillRect(area, fade)
        elif self.game is None:
            painter.setPen(t.c("text_faint"))
            painter.setFont(font(13))
            painter.drawText(area, Qt.AlignmentFlag.AlignCenter,
                             "Pick something from the row below")
            return

        left, bottom = 46, area.height() - 40
        if not self._logo.isNull():
            width = min(460, area.width() // 2)
            logo = self._logo.scaledToWidth(width, Qt.TransformationMode.SmoothTransformation)
            if logo.height() > 190:
                logo = self._logo.scaledToHeight(190, Qt.TransformationMode.SmoothTransformation)
            painter.drawPixmap(left, bottom - logo.height() - 46, logo)
        elif self.game is not None:
            painter.setPen(QColor("#ffffff"))
            painter.setFont(font(30, weight=font().Weight.Bold))
            painter.drawText(left, bottom - 60, self.game.name)

        if self._facts:
            painter.setPen(QColor(255, 255, 255, 190))
            painter.setFont(font(9.5))
            painter.drawText(left, bottom - 16, "     ".join(self._facts))


class MarqueeShell(QWidget):
    """The replacement layout."""

    def __init__(self, window, parent=None):
        super().__init__(parent)
        self.window = window
        self.host = shell_host(window)
        self.art = Artwork()

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        root.addWidget(self._top_bar())
        # A region written for the stock window's top strip belongs here too.
        root.addWidget(self.host.fill_slot("window.top", _slot()))

        # The hero and the other extensions' screens share one stack: an
        # extension's page gets the whole area, exactly as it does in
        # Playrax's own layout.
        self.stack = QStackedWidget()
        self.hero = Hero(self.host)
        self.stack.addWidget(self.hero)
        self.stack.addWidget(self.host.stack)
        root.addWidget(self.stack, 1)

        root.addWidget(self._action_bar())
        root.addWidget(self.host.fill_slot("window.bottom", _slot()))

        # The library: the cover rail, taken out of Playrax's panel rather
        # than built again here. It is the live widget — the one Playrax hands
        # the games to on every search, filter and refresh — so building a
        # second copy would get a rail that is never fed anything.
        #
        # The panel around it is parked rather than thrown away: the search
        # box above drives its real filtering, and going back to Playrax's
        # layout is instant. Playrax takes the rail back when that happens.
        # The library: the theme's own row of covers. It is fed from
        # host.visible(), which is the list after the search box and every
        # filter — so both keep working without this knowing they exist.
        self.rail = rail_mod.build(self.art, self)
        self.rail.setFixedHeight(RAIL_HEIGHT)
        self.rail.game_selected.connect(lambda game: self.host.select(game))
        self.rail.game_activated.connect(lambda game: self.host.play(game))
        self.rail.context_requested.connect(
            lambda game, pos: self.host.game_menu(game, pos))
        root.addWidget(self.rail, 0)

        # Playrax's own panel is parked, not destroyed: the search box above
        # drives its real filtering, and going back to Playrax's layout is
        # instant rather than a rebuild.
        self.host.park(self.host.library_panel)

        self.host.on("game_selected", self._selected, until=self)
        self.host.on("page_changed", self._page_changed, until=self)
        self.host.on("library_loaded", lambda *_: self._reload_games(), until=self)
        self.host.on("game_started", lambda *_: self._refresh_action(), until=self)
        self.host.on("game_stopped", lambda *_: self._refresh_action(), until=self)
        QTimer.singleShot(0, self._reload_games)

    def _reload_games(self) -> None:
        """Hand the rail the games the search and filters have left."""
        self.rail.set_games(self.host.visible())
        self._selected(self.host.selected())

    # ── the bars ──
    def _top_bar(self) -> QWidget:
        bar = _Bar(TOP_BAR)
        row = QHBoxLayout(bar)
        row.setContentsMargins(18, 0, 14, 0)
        row.setSpacing(8)
        row.addWidget(label("MARQUEE", "faint", size=9, bold=True))

        self.search = SearchField("Search")
        self.search.setFixedWidth(240)
        # Straight through to Playrax's own search box, so one line of code
        # here gets the whole of its filtering, sorting and favourites logic.
        self.search.textChanged.connect(self._search)
        row.addWidget(self.search)
        row.addWidget(self.host.fill_slot("library.header", _slot()))
        row.addStretch()

        # Every other extension's screen, so none of them is lost in here.
        self._page_buttons = {}
        for item in self.host.sidebar_items():
            key = self.host.page_key(item)
            icon = item.icon if isinstance(item.icon, str) else "puzzle"
            button = IconButton(icon, item.title, 32)
            button.clicked.connect(lambda _=False, k=key: self.host.show_page(k))
            row.addWidget(button)
            self._page_buttons[key] = button

        for spec in self.host.toolbar_buttons():
            icon = spec.icon if isinstance(spec.icon, str) else "puzzle"
            button = IconButton(icon, spec.tooltip, 32)
            button.clicked.connect(lambda _=False, s=spec: s.callback())
            row.addWidget(button)

        for icon, tip, what in (("plus", "Add a game", "add_game"),
                                ("puzzle", "Extensions", "store"),
                                ("gear", "Settings", "settings")):
            button = IconButton(icon, tip, 32)
            button.clicked.connect(lambda _=False, w=what: self.host.open(w))
            row.addWidget(button)
        return bar

    def _action_bar(self) -> QWidget:
        bar = _Bar(66)
        row = QHBoxLayout(bar)
        row.setContentsMargins(46, 10, 24, 10)
        row.setSpacing(10)
        from playrax.api.ui import button as make_button
        self.play = make_button("Play", "primary", icon_name="play", on_click=self._play)
        self.play.setMinimumWidth(170)
        self.play.setMinimumHeight(40)
        row.addWidget(self.play)
        for icon, tip, what in (("gear", "Properties", "properties"),
                                ("pencil", "Edit metadata", "description"),
                                ("image", "Artwork", "artwork")):
            button = IconButton(icon, tip, 34)
            button.clicked.connect(lambda _=False, w=what: self._for_game(w))
            row.addWidget(button)
        # Where another extension's game.actions regions land, so a button an
        # extension adds for a game is on this bar as it would be on Playrax's.
        self._actions_slot = _slot()
        row.addWidget(self._actions_slot)
        row.addStretch()
        self.state = label("", "faint", size=8)
        row.addWidget(self.state)
        return bar

    def facts(self, game) -> list[str]:
        """The line under the logo: what Playrax knows that is worth a word."""
        out = []
        played = 0.0
        app = self.host.app
        if app is not None and hasattr(app, "library"):
            try:
                played = app.library.playtime(game)
            except Exception:
                played = 0.0
        out.append(format_playtime(played / 60.0) if played else "Never played")
        if self.host.window is not None and game is not None:
            try:
                if app.processes.is_running(game.id):
                    out.append("Running")
            except Exception:
                pass
        return out

    # ── keeping up ──
    def _search(self, text: str) -> None:
        """Straight through to Playrax's own search box.

        One line here gets the whole of its filtering, sorting and
        favourites-first logic, and the rail is refilled from the result.
        """
        panel = self.host.library_panel
        if panel is not None:
            panel.search.setText(text)
        self.rail.set_games(self.host.visible())

    def _selected(self, game) -> None:
        if game is None:
            self.hero.show_game(None, QPixmap(), QPixmap(), [])
            self._refresh_action()
            return
        self.hero.show_game(game, self.art.get(game, "hero"), self.art.get(game, "logo"),
                            self.facts(game))
        if hasattr(self.rail, "show_selected"):
            self.rail.show_selected(game)
        self.host.fill_slot("game.actions", self._actions_slot, game=game)
        self._refresh_action()

    def _page_changed(self, key: str) -> None:
        """An extension's screen was opened, or closed: show the right half."""
        self.stack.setCurrentWidget(self.host.stack if key else self.hero)

    def _refresh_action(self) -> None:
        game = self.host.selected()
        mode, _extra = self.host.action_for(game)
        words = {"play": "Play", "stop": "Stop", "install": "Install", "update": "Update",
                 "progress": "Working…", "busy": "Please wait", "disabled": "Play"}
        self.play.setText(words.get(mode, mode.title()))
        self.play.setEnabled(mode not in ("disabled", "progress", "busy"))
        # The hero already carries the facts; this says only what the button
        # cannot, which is why it is disabled when it is.
        self.state.setText({"progress": "Something is already running for this game",
                            "busy": "Getting it ready",
                            "disabled": "Nothing selected"}.get(mode, ""))

    def _play(self) -> None:
        self.host.play()

    def _for_game(self, what: str) -> None:
        game = self.host.selected()
        if game is not None:
            self.host.open(what, game)


class _Bar(QWidget):
    """A flat strip with a hairline under it. No rounding anywhere in this look."""

    def __init__(self, height: int, parent=None):
        super().__init__(parent)
        self.setFixedHeight(height)

    def paintEvent(self, _):
        t = theme()
        painter = QPainter(self)
        painter.fillRect(self.rect(), t.c("surface"))
        painter.setPen(t.c("border"))
        painter.drawLine(0, self.height() - 1, self.width(), self.height() - 1)


def _slot() -> QWidget:
    """An empty container for another extension's regions to be drawn into."""
    box = QWidget()
    row = QHBoxLayout(box)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(6)
    box.hide()
    return box


def build(window, parent):
    """What Playrax calls to put this theme's window up.

    The signature a theme's layout has to have: the live main window, and the
    widget to parent to. Return the widget that becomes everything inside it.
    """
    return MarqueeShell(window, parent)
