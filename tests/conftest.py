"""Tests for the extensions in this repository.

They run against a real Playrax: the launcher is imported from a checkout
next to this one (or from ``PLAYRAX_SRC``), and the extensions are loaded
through the real extension manager, so what the tests exercise is exactly
what Playrax loads at start-up – not a convenient import that only works in a
test.

    pytest                                  # with Playrax checked out alongside
    PLAYRAX_SRC=/path/to/Playrax/src pytest

Every run gets its own empty Playrax data folder; real data is never touched.
"""

from __future__ import annotations

import atexit
import os
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]

_HOME = tempfile.mkdtemp(prefix="playrax-ext-tests-")
atexit.register(shutil.rmtree, _HOME, ignore_errors=True)
os.environ["PLAYRAX_HOME"] = _HOME
os.environ["XDG_CACHE_HOME"] = os.path.join(_HOME, ".cache")
os.environ["XDG_DATA_HOME"] = os.path.join(_HOME, ".data")   # or an extension reads what is really installed here
os.environ["PLAYRAX_STORAGE"] = "at-once"             # a test may look at a file right after it was changed
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
if os.environ["QT_QPA_PLATFORM"] == "offscreen":
    os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--disable-gpu --mute-audio")     # there is no screen for it to draw on
# No bus and no player, so that nothing a test does is heard or seen by whoever is at the machine.
os.environ["DBUS_SESSION_BUS_ADDRESS"] = "unix:path=" + os.path.join(_HOME, "no-bus")


def _playrax_src() -> Path:
    """Where Playrax is. Its own checkout beside this one, unless told otherwise."""
    told = os.environ.get("PLAYRAX_SRC")
    candidates = [Path(told)] if told else []
    candidates += [REPO.parent / "Playrax" / "src", REPO.parent / "playrax" / "src"]
    for path in candidates:
        if (path / "playrax" / "__init__.py").is_file():
            return path
    raise RuntimeError(
        "Playrax was not found. Check it out next to this repository, or set "
        "PLAYRAX_SRC to its src folder.")


sys.path.insert(0, str(_playrax_src()))


def pytest_configure(config):
    """Point Playrax's extensions folder at this repository's."""
    from playrax.api import paths
    paths.ensure_dirs()
    folder = paths.EXTENSIONS_DIR
    for source in sorted((REPO / "extensions").iterdir()):
        link = folder / source.name
        if source.is_dir() and not link.exists():
            link.symlink_to(source, target_is_directory=True)


@pytest.fixture(scope="session")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


_kept: list = []                                      # the application, which goes when nobody has it any more


@pytest.fixture(scope="session")
def manager():
    """One extension manager for the whole run, with everything switched on. After the application, as in Playrax: what listens or waits needs one."""
    from PySide6.QtWidgets import QApplication

    from playrax.ext import ExtensionManager
    _kept.append(QApplication.instance() or QApplication([]))
    mgr = ExtensionManager()
    mgr.discover()
    for ext_id in list(mgr.extensions):
        mgr.set_enabled(ext_id, True)
    mgr.load_all()
    # No test opens a website. Those that need the page of a service bring one along that only says what they have it say.
    __import__("playrax_ext_music.web", fromlist=["Web"]).Web._open = lambda _self: None
    __import__("playrax_ext_listen_moe").Gateway._open = lambda _self: None
    # And none compiles a program, which RecompLauncher does by itself where it finds none of its own.
    recomp = type(mgr.extensions["recomp"].instance)
    recomp.really_prepare = recomp.prepare_engine      # for the one test of it, which has a builder of its own
    recomp.prepare_engine = lambda _self, again=False: None
    yield mgr
    mgr.unload_all()                                  # as when Playrax closes: what still waits for an answer on another thread gives up, and the run can end


def load_extension(name: str):
    """One extension's module, loaded the way Playrax loads it."""
    from playrax.ext import manager as ext_manager
    mgr = ext_manager.current()
    if mgr is None:
        from playrax.ext import ExtensionManager
        mgr = ExtensionManager()
        mgr.discover()
    return mgr.require(name)


@pytest.fixture(scope="session")
def migoto_mods(manager):
    """The ``migoto_mods`` library, through the real manager.

    Going through the manager is what a game extension does, so this exercises
    requirement resolution as well as the library itself.
    """
    return manager.require("migoto_mods")
