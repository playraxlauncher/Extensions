"""Honkai: Star Rail for Playrax.

What is this game's own is here: its name, its executable, its mod loader and
the Rust in ``launcher/``. Everything it shares with the other three is in the
``anime_games`` library.
"""

from __future__ import annotations

from pathlib import Path

from playrax.api import require
from playrax.api.run import GameSpec

anime = require("anime_games")

HERE = Path(__file__).resolve().parent


class Game(anime.AnimeGame):
    ext_id = "honkai_star_rail"
    folder = HERE
    legacy_names = ("Honkai: Star Rail",)
    homepage = "https://hsr.hoyoverse.com/"
    launcher = anime.Launcher(name="Honkai: Star Rail", short="HSR", exe="StarRail.exe",
                              binary="playrax-starrail", config_dir="honkers-railway-launcher",
                              importer="SRMI", source=HERE / "launcher",
                              community="the-honkers-railway-launcher", sdk="1.36.11")
    logo_anchor = (0.5, 0.42, 0.40)
    spec = GameSpec(
        key="honkai_star_rail", name="Honkai: Star Rail",
        description=("Honkai: Star Rail is an all-new strategy-RPG title in the Honkai series that takes "
                     "players on a cosmic adventure across the stars. Hop aboard the Astral Express and "
                     "experience the galaxy's infinite wonders on this journey filled with adventure and "
                     "thrill."),
        genres=('Turn-Based RPG', 'Sci-Fi', 'Gacha'),
        developers=("HoYoverse",), publishers=("HoYoverse",),
        game_modes=('Single player',),
        themes=('Sci-fi', 'Anime', 'Space'),
        perspectives=("Third person",),
        release_year=2023)


class HonkaiStarRail(anime.AnimeGameExtension):
    """Honkai: Star Rail – one game, and the Playrax pieces that carry it."""

    game_class = Game
