"""Marquee: a theme that replaces the whole window, from the themes folder.

A theme is not an extension. It is a folder you drop in
``~/.config/playrax/themes`` — colours, metrics, a stylesheet, assets, and
optionally a ``layout.py`` that replaces the window outright. No manifest, no
version, no place in the store.

These build the real Playrax main window with the theme installed, because the
claim being tested is that a layout can be replaced *and everything else still
works*. A test that only checked the widgets existed would prove the easy half.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from PySide6.QtCore import QObject, Signal

THEME = Path(__file__).resolve().parents[1] / "themes" / "marquee"


@pytest.fixture
def installed(tmp_path, monkeypatch):
    """The Marquee theme, in a themes folder of this test's own."""
    from playrax.core import paths
    from playrax.ui import theme as theme_mod

    folder = tmp_path / "themes"
    folder.mkdir()
    shutil.copytree(THEME, folder / "marquee")
    monkeypatch.setattr(paths, "THEMES_USER_DIR", folder)
    theme_mod.rescan()
    yield folder
    theme_mod.rescan()


class _StubApp(QObject):
    """Enough application to build a window, with the real managers."""

    library_changed = Signal()
    quitting = True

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
        self.asked.append(game)
        return ("install", None)

    def refresh_library(self, *a, **k):
        pass

    def request_quit(self, *a, **k):
        pass


@pytest.fixture
def window(qapp, manager, installed):
    """The real main window with Marquee's layout in it."""
    from playrax.core.settings import settings
    from playrax.ui import theme as theme_mod
    from playrax.ui.main_window import MainWindow

    settings.set("theme", "marquee")
    settings.set("shell", "")
    theme_mod.apply(qapp)
    app = _StubApp(manager)
    manager.app = app
    theme_mod.install_layout(manager)
    win = MainWindow(app)
    app.window = win
    yield win, app
    settings.set("theme", "obsidian")
    settings.set("shell", "")
    for owner in [o for o in manager.registry.owners() if o.startswith("theme:")]:
        manager.registry.drop(owner)
    win.deleteLater()


# ── it is a theme, not an extension ──────────────────────────────────────────
def test_the_theme_is_read_from_the_themes_folder(installed):
    from playrax.ui import theme as theme_mod

    packs = theme_mod.packs()
    assert "marquee" in packs
    pack = packs["marquee"]
    assert pack.name == "Marquee"
    # Everything a theme can carry, in one folder.
    assert pack.layout_file is not None and pack.layout_file.name == "layout.py"
    assert pack.qss and "text-transform" in pack.qss
    assert pack.metrics["radius"] == 2
    assert Path(pack.assets).is_dir()


def test_it_is_not_an_extension(manager):
    """It used to be one, which was the wrong shape for a theme."""
    assert "marquee" not in manager.extensions


def test_the_metrics_square_every_corner_in_the_application(installed):
    """A theme changing proportions sets numbers, not forty stylesheet rules."""
    import re
    from playrax.ui import theme as theme_mod

    found = theme_mod.all_presets()["marquee"]
    qss = theme_mod.build_qss(found)
    assert sorted(set(re.findall(r"border-radius: (\d+)px", qss))) == ["2", "3", "9"]
    # The 9px is the radio indicator, round on purpose: round means "pick one"
    # and square means "pick any".
    assert "QRadioButton::indicator { border-radius: 9px" in qss


def test_its_stylesheet_resolves_its_own_assets(installed):
    from playrax.ui import theme as theme_mod
    resolved = theme_mod._resolve_qss_urls("QWidget { background: url(bg.png); }",
                                           "/themes/marquee/assets")
    assert "url(/themes/marquee/assets/bg.png)" in resolved


# ── the layout it brings ─────────────────────────────────────────────────────
def test_the_theme_registers_its_layout_as_a_shell(window):
    win, _ = window
    assert win._shell_id == "theme:marquee"
    assert win.body.currentWidget() is not win._stock
    assert type(win.body.currentWidget()).__name__ == "MarqueeShell"


def test_the_layout_is_only_imported_for_the_theme_in_use(installed, manager, qapp):
    """A folder full of themes is not a folder full of code that runs.

    And it is forgotten on the way out, so editing a layout does not need a
    restart — which is the thing that made themes-as-extensions painful.
    """
    from playrax.core.settings import settings
    from playrax.ui import theme as theme_mod, themepack

    settings.set("theme", "obsidian")
    theme_mod.apply(qapp)
    theme_mod.install_layout(manager)
    assert themepack.layout_module("marquee") is None
    assert not [s for s in manager.shells() if s.id == "theme:marquee"]

    settings.set("theme", "marquee")
    theme_mod.apply(qapp)
    assert theme_mod.install_layout(manager) == "theme:marquee"
    assert themepack.layout_module("marquee") is not None

    settings.set("theme", "obsidian")
    theme_mod.apply(qapp)
    theme_mod.install_layout(manager)
    assert themepack.layout_module("marquee") is None


def test_a_theme_whose_layout_is_broken_leaves_playrax_usable(tmp_path, monkeypatch,
                                                              manager, qapp):
    from playrax.core import paths
    from playrax.core.settings import settings
    from playrax.ui import theme as theme_mod

    folder = tmp_path / "themes" / "broken"
    folder.mkdir(parents=True)
    (folder / "theme.json").write_text('{"key": "broken", "name": "Broken"}')
    (folder / "layout.py").write_text("raise RuntimeError('no')\n")
    monkeypatch.setattr(paths, "THEMES_USER_DIR", tmp_path / "themes")
    theme_mod.rescan()

    settings.set("theme", "broken")
    theme_mod.apply(qapp)
    # The colours still apply; only the window it wanted does not.
    assert theme_mod.install_layout(manager) == ""
    assert theme_mod.current().key == "broken"
    settings.set("theme", "obsidian")
    theme_mod.rescan()


# ── it is a good host, which is the part that matters ────────────────────────
def test_the_play_button_asks_playrax_what_it_should_say(window):
    """Guessing from "is a process running" loses Install and Update."""
    win, app = window
    shell = win.body.currentWidget()
    game = _add_game(app, "Something")
    win.library_panel.select(game.id)
    shell._refresh_action()

    assert app.asked, "the layout never asked what the button should be"
    assert shell.play.text() == "Install"


def test_the_button_never_shows_an_internal_word(window, monkeypatch):
    """"Ext_Update" and "Gate" are what Playrax calls them, not what they are called."""
    win, app = window
    shell = win.body.currentWidget()
    win.library_panel.select(_add_game(app, "Something").id)
    said = {}
    for mode, extra in (("gate", ("Sign in", None)), ("ext_update", ("x", "2.0")), ("stop", None),
                        ("busy", None), ("progress", None), ("play", None)):
        monkeypatch.setattr(app, "game_action", lambda game, m=mode, e=extra: (m, e))
        shell._refresh_action()
        said[mode] = (shell.play.text().strip(), shell.play.isEnabled())
    assert said["gate"] == ("Sign in", True) and said["stop"] == ("Stop", True)
    assert "_" not in said["ext_update"][0] and said["ext_update"][1]
    assert said["progress"][1], "a download can be stopped"
    assert not said["busy"][1]


def test_only_a_few_big_pictures_are_ever_kept(window, tmp_path, monkeypatch):
    """One for every game looked at, unpacked, is gigabytes."""
    from PySide6.QtGui import QImage
    win, app = window
    shell = win.body.currentWidget()
    picture = QImage(1920, 620, QImage.Format.Format_RGB32)
    for i in range(20):
        picture.save(str(tmp_path / f"{i}.png"))
    monkeypatch.setattr(shell.host, "picture_path", lambda game, kind: str(tmp_path / f"{game.name}.png"))
    monkeypatch.setattr("playrax.core.tasks.run_async",
                        lambda fn, on_done=None, **kw: on_done(fn()))
    shell.hero.resize(800, 400)
    for i in range(20):
        shell.hero.show_game(_add_game(app, str(i)), [])
    kept = shell.hero.art._kept
    assert len(kept) == shell_module(shell).KEEP
    assert max(p.width() for p in kept.values()) < 1920, "and none bigger than it is drawn"


def test_one_games_picture_becomes_the_nexts(window, tmp_path, monkeypatch):
    """It was taken away before there was another, and every game began with a dark flash."""
    from PySide6.QtGui import QColor, QImage
    win, app = window
    hero = win.body.currentWidget().hero
    for name, colour in (("Red", "#c00000"), ("Blue", "#0000c0")):
        picture = QImage(800, 400, QImage.Format.Format_RGB32)
        picture.fill(QColor(colour))
        picture.save(str(tmp_path / f"{name}.png"))
    monkeypatch.setattr(hero.host, "picture_path",
                        lambda game, kind: str(tmp_path / f"{game.name}.png") if kind == "hero" and game.name != "None"
                        else "")
    waiting = []
    monkeypatch.setattr("playrax.core.tasks.run_async", lambda fn, on_done=None, **kw: waiting.append((fn, on_done)))
    monkeypatch.setattr(type(hero.host), "animations", property(lambda self: True))

    def arrive():
        for fn, done in waiting:
            done(fn())
        waiting.clear()

    def seen():
        colour = hero.grab().toImage().pixelColor(400, 40)
        return colour.red(), colour.blue()
    hero.resize(800, 400)
    hero.show_game(_add_game(app, "Red"), [])
    arrive()
    hero._fade.stop()
    hero._faded()
    red = seen()
    hero.show_game(_add_game(app, "Blue"), [])
    assert red[0] > 100 and seen() == red, "until there is another"
    arrive()
    hero._fade.pause()
    hero._fade.setCurrentTime(130)
    assert hero._fade.state() == hero._fade.State.Paused
    hero._fade.resume()
    half = seen()
    assert 40 < half[0] < red[0] and half[1] > 40
    hero._fade.setCurrentTime(hero._fade.duration())
    assert seen()[0] == 0 and hero._before.isNull()
    hero.show_game(_add_game(app, "None"), [])
    arrive()
    hero._fade.setCurrentTime(hero._fade.duration())
    assert hero._before.isNull() and hero._hero.isNull(), "and not the last game's for good"


def test_a_theme_uses_only_the_public_api():
    for file in THEME.glob("*.py"):
        assert "playrax.core" not in file.read_text() and "playrax.ui" not in file.read_text(), file.name


def shell_module(shell):
    import sys
    return sys.modules[type(shell).__module__]


def test_the_search_box_drives_playraxs_real_filtering(window):
    win, app = window
    shell = win.body.currentWidget()
    _add_game(app, "Alpha")
    _add_game(app, "Beta")

    shell.search.setText("Alph")
    assert win.library_panel.search.text() == "Alph"
    assert [c.game.name for c in shell.rail.rail._covers] == ["Alpha"]


def test_the_rail_shows_the_games_the_filters_leave(window):
    win, app = window
    shell = win.body.currentWidget()
    _add_game(app, "Alpha")
    _add_game(app, "Beta")
    shell._reload_games()
    assert sorted(c.game.name for c in shell.rail.rail._covers) == ["Alpha", "Beta"]


def test_playraxs_library_panel_is_parked_not_destroyed(window):
    """Parked, so the search box can drive it and switching back is instant."""
    import shiboken6
    win, _ = window
    assert shiboken6.isValid(win.library_panel)
    assert not win.library_panel.isVisible()


def test_another_extensions_screen_is_reachable_from_the_top_bar(window):
    win, _ = window
    shell = win.body.currentWidget()
    expected = {shell.host.page_key(item) for item in shell.host.sidebar_items()}
    assert set(shell._page_buttons) == expected


def test_opening_an_extensions_screen_shows_playraxs_own_stack(window):
    win, _ = window
    shell = win.body.currentWidget()
    shell._page_changed("something")
    assert shell.stack.currentWidget() is shell.host.stack
    shell._page_changed("")
    assert shell.stack.currentWidget() is shell.hero


def test_switching_back_to_playrax_restores_every_part(window):
    win, _ = window
    from playrax.core.settings import settings

    settings.set("shell", "playrax")
    win.refresh_extension_shell()

    assert win._shell_id == ""
    assert win.body.currentWidget() is win._stock
    assert win.splitter.indexOf(win.library_panel) == 0
    assert win.splitter.indexOf(win.right) == 1


def _add_game(app, name: str):
    """A plain game in front of the window, as a refresh would hand it over."""
    from playrax.core.games import Game
    game = Game(id=f"playrax_{name.lower()}", name=name, source="playrax",
                exe=f"/tmp/{name}.x86_64", platform="linux")
    app.library._games[game.id] = game
    app.window.set_games(list(app.library._games.values()))
    return game
