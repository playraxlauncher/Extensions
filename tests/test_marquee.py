"""Marquee: the theme that replaces the whole window.

These build the real Playrax main window with Marquee selected, because the
claim being tested is that a layout can be replaced outright *and everything
else still works*. A test that only checked the widgets existed would prove
the easy half.

So: that the shell goes up, that other extensions' screens and regions are
still reachable inside it, that the Play button asks Playrax what it should
say rather than guessing, and that turning it off gives the stock layout back
with its parts intact.
"""

from __future__ import annotations

import json
import textwrap

import pytest
from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QLabel, QWidget


@pytest.fixture(scope="module")
def marquee(manager):
    return manager.require("marquee")


class _StubApp(QObject):
    """Enough application to build a window, with the real managers."""

    library_changed = Signal()

    def __init__(self, extensions):
        super().__init__()
        from playrax.core.games import Library
        from playrax.core.jobs import JobManager
        from playrax.core.notices import NoticeCenter
        from playrax.core.process import ProcessManager
        from playrax.core.tasks import LibraryRefresher

        self.library = Library()
        self.processes = ProcessManager(self.library, self)
        self.jobs = JobManager(self)
        self.extensions = extensions
        self.refresher = LibraryRefresher(self)
        self.notices = NoticeCenter(self)
        self.window = None
        self.asked = []

    def game_action(self, game):
        """Record that the shell asked, and answer something distinctive."""
        self.asked.append(game)
        return ("install", None)

    def refresh_library(self, *a, **k):
        pass

    def request_quit(self, *a, **k):
        pass


@pytest.fixture
def window(qapp, manager, marquee):
    """The real main window with Marquee's shell in it."""
    from playrax.core.settings import settings
    from playrax.ui.main_window import MainWindow

    settings.set("shell", "marquee")
    settings.set("library_view", "marquee")
    app = _StubApp(manager)
    manager.app = app
    win = MainWindow(app)
    app.window = win
    yield win, app
    settings.set("shell", "")
    settings.set("library_view", "")
    win.deleteLater()


# ── it goes up ───────────────────────────────────────────────────────────────
def test_the_shell_replaces_playraxs_layout(window):
    win, _ = window
    assert win._shell_id == "marquee"
    # The stock arrangement is not what is on screen any more.
    assert win.body.currentWidget() is not win._stock
    assert type(win.body.currentWidget()).__name__ == "MarqueeShell"


def test_playraxs_library_panel_is_parked_not_destroyed(window):
    """Parked, so the search box can drive it and switching back is instant."""
    win, _ = window
    import shiboken6
    panel = win.library_panel
    assert shiboken6.isValid(panel)
    assert not panel.isVisible()


def test_the_shell_shows_the_live_library_view_not_a_copy_of_it(window):
    """Playrax feeds one widget. A second copy would never be fed anything."""
    win, _ = window
    shell = win.body.currentWidget()
    assert win.library_panel._ext_view_id == "marquee"
    # The rail in the shell is the very widget Playrax hands the games to.
    assert shell.rail is win.library_panel._ext_view
    assert type(shell.rail).__name__ == "Rail"
    # Qt hides a widget taken out of a stacked widget; the shell has to undo
    # that. (isHidden rather than isVisible: the window is never shown here.)
    assert not shell.rail.isHidden()


def test_the_borrowed_rail_still_gets_the_games(window):
    """Borrowed, not detached: a filter still reaches it inside the shell."""
    win, app = window
    shell = win.body.currentWidget()
    _add_game(app, "Alpha")
    _add_game(app, "Beta")
    assert len(shell.rail.rail._covers) == 2

    win.library_panel.search.setText("Alph")
    win.library_panel.apply_filters()
    assert [c.game.name for c in shell.rail.rail._covers] == ["Alpha"]


def test_the_rail_goes_home_when_the_shell_does(window):
    """Otherwise Playrax's panel is left with an empty stack."""
    win, _ = window
    from playrax.core.settings import settings
    rail = win.body.currentWidget().rail

    settings.set("shell", "playrax")
    win.refresh_extension_shell()

    assert win.library_panel.view_stack.currentWidget() is rail


def test_the_clock_overlay_is_over_everything(window):
    win, _ = window
    assert win._overlay_host is not None
    assert win._overlay_host.findChildren(QWidget)


# ── it is a good host, which is the part that matters ────────────────────────
def test_the_play_button_asks_playrax_what_it_should_say(window):
    """Guessing from "is a process running" loses Install and Update."""
    win, app = window
    shell = win.body.currentWidget()
    game = _add_game(app, "Something")
    win.library_panel.select(game.id)
    shell._refresh_action()

    assert app.asked, "the shell never asked what the button should be"
    # Our stub says "install", so that is what the button has to read.
    assert shell.play.text() == "Install"


def test_the_search_box_drives_playraxs_real_filtering(window):
    """One line in the shell, and every filter and sort keeps working."""
    win, app = window
    shell = win.body.currentWidget()
    _add_game(app, "Alpha")
    _add_game(app, "Beta")

    shell.search.setText("Alph")
    assert win.library_panel.search.text() == "Alph"


def test_another_extensions_screen_is_reachable_from_the_top_bar(window):
    """A shell that loses the other extensions breaks them."""
    win, _ = window
    shell = win.body.currentWidget()
    # Every sidebar item any extension registered has a button.
    expected = {shell.host.page_key(item) for item in shell.host.sidebar_items()}
    assert set(shell._page_buttons) == expected


def test_opening_an_extensions_screen_shows_playraxs_own_stack(window):
    win, _ = window
    shell = win.body.currentWidget()
    shell._page_changed("something")
    assert shell.stack.currentWidget() is shell.host.stack
    shell._page_changed("")
    assert shell.stack.currentWidget() is shell.hero


def test_a_region_written_for_the_stock_window_turns_up_here_too(qapp, manager, marquee, tmp_path,
                                                                monkeypatch):
    """The slots are honoured, so a region does not have to know about shells."""
    from playrax.core import paths
    from playrax.core.settings import settings
    from playrax.ui.main_window import MainWindow

    folder = paths.EXTENSIONS_DIR / "marquee_region_probe"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "manifest.json").write_text(json.dumps(
        {"id": "marquee_region_probe", "name": "probe", "version": "1.0.0", "api": 3}))
    (folder / "__init__.py").write_text(textwrap.dedent("""
        from playrax.api import Extension

        class Probe(Extension):
            def activate(self):
                self.api.ui.region("window.top", self.strip, id="strip")

            def strip(self, parent):
                from PySide6.QtWidgets import QLabel
                w = QLabel("probe", parent)
                w.setObjectName("probe_strip")
                return w
    """))
    try:
        manager.discover()
        manager.set_enabled("marquee_region_probe", True)
        manager.load_all()

        settings.set("shell", "marquee")
        app = _StubApp(manager)
        manager.app = app
        win = MainWindow(app)
        app.window = win
        assert win.findChild(QLabel, "probe_strip") is not None
    finally:
        settings.set("shell", "")
        manager.unload("marquee_region_probe")
        for path in sorted(folder.rglob("*"), reverse=True):
            path.unlink() if path.is_file() else path.rmdir()
        folder.rmdir()


# ── and it gives the window back ─────────────────────────────────────────────
def test_switching_back_to_playrax_restores_every_part(window):
    win, _ = window
    from playrax.core.settings import settings

    settings.set("shell", "playrax")
    win.refresh_extension_shell()

    assert win._shell_id == ""
    assert win.body.currentWidget() is win._stock
    # The same library panel, back where it belongs.
    assert win.splitter.indexOf(win.library_panel) == 0
    assert win.splitter.indexOf(win.right) == 1


# ── the theme half ───────────────────────────────────────────────────────────
def test_the_theme_squares_every_corner_through_metrics(marquee, manager):
    """A theme changing proportions sets numbers, not forty stylesheet rules."""
    from playrax.ui import theme as theme_mod

    presets = theme_mod.all_presets()
    assert "marquee" in presets
    found = presets["marquee"]
    assert found.m("radius") == 2
    # And that number is what the generated stylesheet actually uses.
    qss = theme_mod.build_qss(found)
    assert "border-radius: 2px" in qss
    # Playrax's own 7px default is gone everywhere — buttons, inputs, cards,
    # menus and the slider handle all follow the theme instead.
    import re
    assert sorted(set(re.findall(r"border-radius: (\d+)px", qss))) == ["2", "3", "9"]
    # The 9px is the radio indicator, which stays round on purpose: round
    # means "pick one" and square means "pick any".
    assert "QRadioButton::indicator { border-radius: 9px" in qss


def test_the_theme_names_the_shell_it_belongs_with(marquee, manager):
    """Choosing the look in Settings should bring its layout."""
    from playrax.ui import theme as theme_mod
    assert theme_mod.theme_shell("marquee") == "marquee"


def test_the_theme_resolves_its_own_assets_in_its_stylesheet(marquee, manager):
    """So a theme can write url(paper.png) for a file it ships."""
    from playrax.ui import theme as theme_mod
    resolved = theme_mod._resolve_qss_urls("QWidget { background: url(bg.png); }",
                                           "/themes/marquee/assets")
    assert "url(/themes/marquee/assets/bg.png)" in resolved


def _add_game(app, name: str):
    """A plain game in front of the window, as a refresh would hand it over."""
    from playrax.core.games import Game
    game = Game(id=f"playrax_{name.lower()}", name=name, source="playrax",
                exe=f"/tmp/{name}.x86_64", platform="linux")
    app.library._games[game.id] = game
    app.window.set_games(list(app.library._games.values()))
    return game
