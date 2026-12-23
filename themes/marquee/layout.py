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
* asks ``host.action_text`` what the Play button should say and
  ``host.watch`` when to ask again, instead of guessing — so "Install",
  "Update" and a download in progress all still work for a game an extension
  provides;
* gets its pictures through ``host.picture``, which loads them beside
  everything else and at the size they will be drawn. Key art is thirty
  megabytes unpacked: a layout that keeps one for every game looked at has
  soon filled the memory of the machine it is meant to start games on.
"""

from __future__ import annotations

from collections import OrderedDict

from PySide6.QtCore import QEasingCurve, Qt, QTimer, QVariantAnimation
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPixmap
from PySide6.QtWidgets import QHBoxLayout, QStackedWidget, QVBoxLayout, QWidget

from playrax.api.run import format_playtime
from playrax.api.ui import IconButton, SearchField, button, font, label, shell_host, theme

# A theme folder is loaded as a package, so its other modules are siblings.
from . import rail as rail_mod

TOP_BAR = 54
#: Tall enough for a cover and the lift a selected one gets.
RAIL_HEIGHT = 226
#: How many heroes and logos to keep for going back to.
KEEP = 12
LOGO = (460, 190)
#: How long one game's picture takes to become another's.
FADE_MS = 260


class Artwork:
    """The big pictures of the last few games, at the size they are drawn."""

    def __init__(self, host, widget: QWidget):
        self.host, self.widget = host, widget
        self._kept: OrderedDict[tuple, QPixmap] = OrderedDict()

    def get(self, game, kind: str, width: int, height: int, done) -> None:
        """``done(pixmap)``, at once when it is one of those kept."""
        scale = self.widget.devicePixelRatioF()
        size = (round(width * scale), round(height * scale))
        key = (self.host.picture_path(game, kind), *size)
        if key in self._kept:
            self._kept.move_to_end(key)
            done(self._kept[key])
            return

        def arrived(pixmap: QPixmap) -> None:
            pixmap.setDevicePixelRatio(scale)
            self._kept[key] = pixmap
            while len(self._kept) > KEEP:
                self._kept.popitem(last=False)
            done(pixmap)
        self.host.picture(game, kind, *size, arrived, until=self.widget)


class Hero(QWidget):
    """The selected game, as big as the window will allow.

    Painted rather than built out of widgets: it is one picture with a
    gradient and some text on it, and a painter says that in forty lines
    where a layout would take two hundred.
    """

    def __init__(self, host, parent=None):
        super().__init__(parent)
        self.host, self.art = host, Artwork(host, self)
        self.game = None
        self._hero = QPixmap()
        self._logo = QPixmap()
        self._facts: list[str] = []
        #: What was up before, for as long as it is on its way out.
        self._before = QPixmap()
        self._fade = QVariantAnimation(self)
        self._fade.setDuration(FADE_MS)
        self._fade.setStartValue(0.0)
        self._fade.setEndValue(1.0)
        self._fade.setEasingCurve(QEasingCurve.Type.InOutQuad)
        self._fade.valueChanged.connect(lambda _v: self.update())
        self._fade.finished.connect(self._faded)
        # Resizing a window is a hundred sizes on the way to one.
        self._settled = QTimer(self)
        self._settled.setSingleShot(True)
        self._settled.setInterval(150)
        self._settled.timeout.connect(self.load)

    def show_game(self, game, facts: list[str]) -> None:
        if game is None or self.game is None or game.id != self.game.id:
            # The picture stays until there is another to go in its place. It
            # was taken away first, and every game began with a dark flash.
            self._before = self._showing()
            self._fade.stop()
            self._hero = self._logo = QPixmap()
        self.game, self._facts = game, facts
        self.load()
        self.update()

    def _showing(self) -> QPixmap:
        """The picture as it is now, in the middle of a fade if there is one."""
        if self._hero.isNull():
            return self._before
        if self._before.isNull() or self._fade.state() != QVariantAnimation.State.Running:
            return self._hero
        scale = self.devicePixelRatioF()
        blend = QPixmap(round(self.width() * scale), round(self.height() * scale))
        blend.setDevicePixelRatio(scale)
        blend.fill(theme().c("base"))
        painter = QPainter(blend)
        self._paint_art(painter)
        painter.end()
        return blend

    def _faded(self) -> None:
        self._before = QPixmap()
        self.update()

    def load(self) -> None:
        """Ask for this game's pictures at the size there is for them."""
        game = self.game
        if game is None or self.width() < 50:
            return

        def put(name: str, pixmap: QPixmap) -> None:
            if self.game is game:               # and not one passed on the way
                first = name == "_hero" and self._hero.isNull()
                setattr(self, name, pixmap)
                if first and not self._before.isNull() and getattr(self.host, "animations", True):
                    self._fade.start()
                elif first:
                    self._before = QPixmap()
                self.update()
        self.art.get(game, "hero", self.width(), self.height(), lambda p: put("_hero", p))
        self.art.get(game, "logo", *LOGO, lambda p: put("_logo", p))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._settled.start()

    def paintEvent(self, _):
        t = theme()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        area = self.rect()
        painter.fillRect(area, t.c("base"))

        if self._paint_art(painter):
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
            size = self._logo.deviceIndependentSize().toSize().scaled(
                min(LOGO[0], area.width() // 2), LOGO[1], Qt.AspectRatioMode.KeepAspectRatio)
            painter.drawPixmap(left, bottom - size.height() - 46, size.width(), size.height(), self._logo)
        elif self.game is not None:
            painter.setPen(QColor("#ffffff"))
            painter.setFont(font(30, weight=font().Weight.Bold))
            painter.drawText(left, bottom - 60, self.game.name)

        if self._facts:
            painter.setPen(QColor(255, 255, 255, 190))
            painter.setFont(font(9.5))
            painter.drawText(left, bottom - 16, "     ".join(self._facts))


    def _paint_art(self, painter: QPainter) -> bool:
        """The picture, over the one it takes the place of. Whether there was any."""
        area, drawn = self.rect(), False
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        fading = self._fade.state() == QVariantAnimation.State.Running
        there = float(self._fade.currentValue()) if fading else 1.0
        # A game without a picture has nothing to cover the last one with, so that one has to go by itself.
        leaving = 1.0 - there if fading and self._hero.isNull() else 1.0
        for pixmap, strength in ((self._before, leaving), (self._hero, there)):
            if pixmap.isNull():
                continue
            # Already about this size; what is left to scale is what a window
            # being dragged needs until the right one has been loaded.
            size = pixmap.deviceIndependentSize().toSize().scaled(
                area.size(), Qt.AspectRatioMode.KeepAspectRatioByExpanding)
            painter.setOpacity(strength)
            painter.drawPixmap((area.width() - size.width()) // 2, (area.height() - size.height()) // 2,
                               size.width(), size.height(), pixmap)
            drawn = True
        painter.setOpacity(1.0)
        return drawn


class MarqueeShell(QWidget):
    """The replacement layout."""

    def __init__(self, window, parent=None):
        super().__init__(parent)
        self.window = window
        self.host = shell_host(window)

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

        # The library: the theme's own row of covers. It is fed from
        # host.visible(), which is the list after the search box and every
        # filter — so both keep working without this knowing they exist.
        self.rail = rail_mod.build(self.host, self)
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
        self.host.on("game_updated", self._updated, until=self)
        # Playrax tells the window an extension came or went while it is still
        # dealing with it, so the buttons are drawn again once it has.
        for event in ("extension_loaded", "extension_unloaded"):
            self.host.on(event, lambda *_: QTimer.singleShot(0, self, self._fill_buttons), until=self)
        self.host.watch(self._doing_changed, until=self)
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

        self._buttons = QHBoxLayout()
        self._buttons.setSpacing(8)
        row.addLayout(self._buttons)
        self._page_buttons = {}
        self._fill_buttons()

        for icon, tip, what in (("plus", "Add a game", "add_game"),
                                ("puzzle", "Extensions", "store"),
                                ("gear", "Settings", "settings")):
            item = IconButton(icon, tip, 32)
            item.clicked.connect(lambda _=False, w=what: self.host.open(w))
            row.addWidget(item)
        return bar

    def _fill_buttons(self) -> None:
        """Every other extension's screens and buttons, so none is lost in here."""
        while self._buttons.count():
            self._buttons.takeAt(0).widget().deleteLater()
        self._page_buttons = {}
        for item in self.host.sidebar_items():
            key = self.host.page_key(item)
            icon = item.icon if isinstance(item.icon, str) else "puzzle"
            page = IconButton(icon, item.title, 32)
            page.clicked.connect(lambda _=False, k=key: self.host.show_page(k))
            self._buttons.addWidget(page)
            self._page_buttons[key] = page

        for spec in self.host.toolbar_buttons():
            icon = spec.icon if isinstance(spec.icon, str) else "puzzle"
            tool = IconButton(icon, spec.tooltip, 32)
            tool.clicked.connect(lambda _=False, s=spec: s.callback())
            self._buttons.addWidget(tool)

    def _action_bar(self) -> QWidget:
        bar = _Bar(66)
        row = QHBoxLayout(bar)
        row.setContentsMargins(46, 10, 24, 10)
        row.setSpacing(10)
        self.play = button("Play", "primary", icon_name="play", on_click=self._play)
        self.play.setMinimumWidth(170)
        self.play.setMinimumHeight(40)
        row.addWidget(self.play)
        for icon, tip, what in (("gear", "Properties", "properties"),
                                ("pencil", "Edit metadata", "description"),
                                ("image", "Artwork", "artwork")):
            item = IconButton(icon, tip, 34)
            item.clicked.connect(lambda _=False, w=what: self._for_game(w))
            row.addWidget(item)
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
        played = self.host.playtime(game)
        out = [f"{format_playtime(played / 60.0)} played" if played else "Never played"]
        if self.host.is_running(game):
            out.append("Running")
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
            self.hero.show_game(None, [])
            self._refresh_action()
            return
        self.hero.show_game(game, self.facts(game))
        self.rail.show_selected(game)
        self.host.fill_slot("game.actions", self._actions_slot, game=game)
        self._refresh_action()

    def _page_changed(self, key: str) -> None:
        """An extension's screen was opened, or closed: show the right half."""
        self.stack.setCurrentWidget(self.host.stack if key else self.hero)

    def _updated(self, game, what: str) -> None:
        if what == "artwork":
            self.rail.redraw(game)
        selected = self.host.selected()
        if selected is not None and selected.id == game.id:
            self._selected(selected)

    def _doing_changed(self, game_id: str) -> None:
        selected = self.host.selected()
        if selected is not None and selected.id == game_id:
            self.hero.show_game(selected, self.facts(selected))
            self._refresh_action()

    def _refresh_action(self) -> None:
        game = self.host.selected()
        mode, _extra = self.host.action_for(game)
        self.play.setText(self.host.action_text(game))
        self.play.setEnabled(mode not in ("disabled", "busy", "stopping"))
        self.play.setToolTip("Press to stop it" if mode == "progress" else "")
        self.state.setText("Nothing selected" if game is None else self.host.status_text(game))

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
