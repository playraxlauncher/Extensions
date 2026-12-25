"""Every widget an extension offers gets built *and painted*.

A page that is never painted is a page whose ``paintEvent`` has never run, and
a custom-painted widget is exactly where an extension reaches for the theme.
That is how ``theme.current()`` came to be called on something that had no
``current`` and every instance list in the launcher came up blank: the code
imported fine, the page built fine, and it only fell over when asked to draw.

So: build them, draw them, and fail on anything Qt logs while doing it.
"""

from __future__ import annotations

import pytest


@pytest.fixture(scope="module")
def drawn(qapp, manager):
    """Everything paintable, painted once, with whatever Qt complained about."""
    from PySide6.QtCore import QtMsgType, qInstallMessageHandler
    from PySide6.QtGui import QPixmap
    from playrax.core import paths                       # noqa: F401  (data dirs are set up)

    complaints: list[str] = []

    def collect(mode, context, message):
        if "propagateSizeHints" in message:                      # the screen that is not one, about a window: nothing was drawn wrongly
            return
        if mode in (QtMsgType.QtWarningMsg, QtMsgType.QtCriticalMsg, QtMsgType.QtFatalMsg) \
                or "Error calling Python override" in message:
            complaints.append(message)

    painted: list[str] = []

    def paint(widget, label):
        widget.resize(900, 620)
        widget.render(QPixmap(900, 620))
        painted.append(label)

    previous = qInstallMessageHandler(collect)
    try:
        for entry in manager.registry.get("games"):
            for spec in entry.value.games() or []:
                for title, factory in list(spec.get("tabs") or []):
                    paint(factory(_FakeGame(spec), None), f"{spec['name']} tab {title!r}")
                for title, factory in list(spec.get("properties") or []):
                    paint(factory(_FakeGame(spec), None), f"{spec['name']} page {title!r}")
        for page in manager.settings_pages():
            widget = page.factory(None)
            if widget is not None:
                paint(widget, f"settings {page.title!r}")
        for item in manager.sidebar_items():
            widget = item.factory(None)
            if widget is not None:
                paint(widget, f"screen {item.title!r}")
    finally:
        qInstallMessageHandler(previous)
    return painted, complaints


class _FakeGame:
    """Just enough of a game for a tab to draw itself."""

    def __init__(self, spec):
        self.entry = dict(spec)
        self.name = spec["name"]
        self.id = f"ext:test:{spec.get('key', spec['name'])}"
        self.extension_id = "test"
        self.platform = spec.get("platform", "linux")
        self.source = "extension"
        self.is_extension = True
        self.is_steam = self.is_playrax = False
        self.appid = None
        self.exe = ""

    def get(self, key, default=None):
        return self.entry.get(key, default)


def test_something_was_actually_painted(drawn):
    painted, _ = drawn
    assert painted, "no extension widgets were painted – the fixture is not finding them"


def test_nothing_fell_over_while_drawing(drawn):
    painted, complaints = drawn
    assert not complaints, (
        f"painted {len(painted)} widgets and Qt complained {len(complaints)} time(s):\n"
        + "\n".join(complaints[:5]))


def test_no_extension_asks_the_sdk_for_something_it_does_not_have(manager):
    """Catch ``theme.current`` and its kind without waiting for a repaint.

    Every ``<module>.<name>`` an extension writes against a ``playrax.api``
    module has to exist. An import that resolves to the wrong module is silent
    until the line runs, which can be days later.
    """
    import re
    from pathlib import Path
    import playrax.api as api
    import playrax.api.icons as api_icons
    import playrax.api.run as api_run
    import playrax.api.theme as api_theme
    import playrax.api.ui as api_ui

    modules = {"theme": api_theme, "icons": api_icons, "ui": api_ui, "run": api_run,
               "paths": api.paths}
    root = Path(__file__).resolve().parents[1] / "extensions"
    missing = []
    for path in sorted(root.rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        aliases = {}
        for match in re.finditer(r"^from playrax\.api import (\w+)(?: as (\w+))?$", text, re.M):
            name, alias = match.group(1), match.group(2) or match.group(1)
            if name in modules:
                aliases[alias] = modules[name]
        for alias, module in aliases.items():
            # (?<![.\w]) so `self.icons.get` is not mistaken for the module
            for attr in sorted(set(re.findall(rf"(?<![.\w]){alias}\.([A-Za-z_]\w*)", text))):
                if not hasattr(module, attr):
                    missing.append(f"{path.relative_to(root.parent)}: {alias}.{attr}")
    assert not missing, "\n".join(missing)
