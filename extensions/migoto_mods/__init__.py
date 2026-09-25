"""3dmigoto mods, as a library other extensions build on.

3dmigoto is the mod loader behind GIMI, SRMI, ZZMI, HIMI and EFMI – one *model
importer* per game. Every game that uses it needs the same three things: the
packages installed and kept current, the loader put where that game can load it
with a ``d3dx.ini`` that suits it, and a Mods tab to manage what is installed.
That is all here, so a game's own extension is left with nothing but its own
game.

This is a library extension: it has no ``setup``, adds no games and no UI of
its own. A game that wants it names it in its manifest::

    "requires": ["migoto_mods"]

and reaches it the way any extension reaches a requirement::

    from playrax.api import require

    migoto = require("migoto_mods")

    loader = migoto.ModLoader("GIMI", MIGOTO_DIR, GAME_DIR)
    tabs = [(tr("mods_tab"), lambda game, parent: migoto.ModsPage(controller, parent))]

A game whose anti-cheat audits its own folder passes ``outside=True`` instead,
which keeps the whole loader in Playrax's folder and starts the game from it::

    loader = migoto.ModLoader("EFMI", MIGOTO_DIR, GAME_DIR, outside=True)
    work_dir = loader.stage(GAME_EXE, prefix=PREFIX)      # run the game from here

See :mod:`migoto` for what the loader does and why it does it that way.
"""

from __future__ import annotations

from .migoto import (IMPORTERS, LIB_FILES, ModLoader, Options, Package, Release, screen_size,
                     verify, windows_path)
from .page import ModsPage

__all__ = ["IMPORTERS", "LIB_FILES", "ModLoader", "ModsPage", "Options", "Package", "Release",
           "screen_size", "verify", "windows_path"]
