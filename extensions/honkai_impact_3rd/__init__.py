"""Honkai Impact 3rd for Playrax.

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
    ext_id = "honkai_impact_3rd"
    folder = HERE
    legacy_names = ("Honkai Impact 3rd",)
    homepage = "https://honkaiimpact3.hoyoverse.com/"
    launcher = anime.Launcher(name="Honkai Impact 3rd", short="HI3", exe="BH3.exe",
                              binary="playrax-honkai", config_dir="honkers-launcher",
                              importer="HIMI", source=HERE / "launcher",
                              community="honkers-launcher", sdk="1.36.11")
    logo_anchor = (0.5, 0.42, 0.40)
    spec = GameSpec(
        key="honkai_impact_3rd", name="Honkai Impact 3rd",
        description=("In this Honkai-corrupted world, the Valkyries, brave girls with Honkai resistance, have "
                     "been fighting for all that is beautiful in the world."),
        genres=('Action', 'Hack and slash', 'Gacha'),
        developers=("HoYoverse",), publishers=("HoYoverse",),
        game_modes=('Single player', 'Multiplayer'),
        themes=('Sci-fi', 'Anime'),
        perspectives=("Third person",),
        release_year=2016)


class HonkaiImpact3rd(anime.AnimeGameExtension):
    """Honkai Impact 3rd – one game, and the Playrax pieces that carry it."""

    game_class = Game
