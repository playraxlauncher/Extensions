"""Zenless Zone Zero for Playrax.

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
    ext_id = "zenless_zone_zero"
    folder = HERE
    legacy_names = ("Zenless Zone Zero",)
    homepage = "https://zenless.hoyoverse.com/"
    launcher = anime.Launcher(name="Zenless Zone Zero", short="ZZZ", exe="ZenlessZoneZero.exe",
                              binary="playrax-zzz", config_dir="sleepy-launcher",
                              importer="ZZMI", source=HERE / "launcher",
                              community="sleepy-launcher", sdk="1.38.3")
    logo_anchor = (0.5, 0.42, 0.40)
    spec = GameSpec(
        key="zenless_zone_zero", name="Zenless Zone Zero",
        description=("Zenless Zone Zero is an all-new 3D action game from HoYoverse that takes place in a "
                     "near future, with the world plagued by a mysterious disaster known as “Hollows.”"),
        genres=('Action', 'Urban Fantasy', 'Gacha'),
        developers=("HoYoverse",), publishers=("HoYoverse",),
        game_modes=('Single player',),
        themes=('Urban fantasy', 'Anime'),
        perspectives=("Third person",),
        release_year=2024)


class ZenlessZoneZero(anime.AnimeGameExtension):
    """Zenless Zone Zero – one game, and the Playrax pieces that carry it."""

    game_class = Game
