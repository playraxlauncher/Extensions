"""The four HoYoverse games, as far as they are the same game.

Genshin Impact, Honkai Impact 3rd, Honkai: Star Rail and Zenless Zone Zero are
installed, updated, repaired and started by the same program: a small helper
built on the an-anime-team launcher SDK, which Playrax drives from its own
windows. They differ in a name, an executable, which mod loader they take and
one Rust file each.

That used to be four copies of a thousand lines, stamped out by a script whose
templates had been lost – so every mistake was made four times and had to be
found four times. Now it is here once, and a game's own extension says only
what is its own::

    from playrax.api import require
    from playrax.api.run import GameSpec

    anime = require("anime_games")

    class Game(anime.AnimeGame):
        ext_id = "genshin_impact"
        launcher = anime.Launcher(short="GI", exe="GenshinImpact.exe", ...)
        spec = GameSpec(...)

    class GenshinImpact(anime.AnimeGameExtension):
        game_class = Game

:mod:`states` is what the helper can report and what to do about each,
:mod:`launcher` talks to the helper, and :mod:`game` is the game as Playrax
sees it.
"""

from __future__ import annotations

from . import states
from .game import AnimeGame, AnimeGameExtension, SetupPage
from .launcher import Launcher

__all__ = ["AnimeGame", "AnimeGameExtension", "Launcher", "SetupPage", "states"]
