"""Genshin Impact for Playrax.

What is this game's own is here: its name, its executable, its mod loader and
the Rust in ``launcher/``. Everything it shares with the other three is in the
``anime_games`` library.
"""

from __future__ import annotations

from pathlib import Path

from playrax.api import require, tr
from playrax.api.run import GameSpec

anime = require("anime_games")

HERE = Path(__file__).resolve().parent


class Game(anime.AnimeGame):
    ext_id = "genshin_impact"
    folder = HERE
    legacy_names = ("Genshin Impact",)
    homepage = "https://genshin.hoyoverse.com/"
    launcher = anime.Launcher(name="Genshin Impact", short="GI", exe="GenshinImpact.exe",
                              binary="playrax-genshin", config_dir="anime-game-launcher",
                              importer="GIMI", source=HERE / "launcher",
                              community="an-anime-game-launcher", sdk="1.36.13")
    logo_anchor = (0.5, 0.42, 0.40)
    spec = GameSpec(
        key="genshin_impact", name="Genshin Impact",
        description=(tr("genshin_about")),
        genres=('Action RPG', 'Open World', 'Gacha'),
        developers=("HoYoverse",), publishers=("HoYoverse",),
        game_modes=('Single player', 'Co-operative'),
        themes=('Fantasy', 'Anime'),
        perspectives=("Third person",),
        release_year=2020)


class GenshinImpact(anime.AnimeGameExtension):
    """Genshin Impact – one game, and the Playrax pieces that carry it."""

    game_class = Game
