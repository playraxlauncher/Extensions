"""Luanti for Playrax: the engine from Flathub, and everything on ContentDB."""

from __future__ import annotations

from pathlib import Path

from playrax.api import Extension
from playrax.api.browser import Shelf
from playrax.api.game import FlatpakGameController
from playrax.api.run import GameSpec

from .content import ContentCatalogue, user_folder

HERE = Path(__file__).resolve().parent


class Luanti(FlatpakGameController):
    ext_id = "luanti"
    folder = HERE
    app_id = "org.luanti.luanti"
    homepage = "https://www.luanti.org/"
    install_note = ("Luanti – Minetest until 2024 – is an engine for voxel games, and comes without one. After "
                    "installing it, pick a game in the Content tab: VoxeLibre and Mineclonia are the two most like "
                    "Minecraft. It is installed from Flathub by the Luanti team.")
    spec = GameSpec(
        key="luanti", name="Luanti",
        description=("An open source voxel game engine, formerly called Minetest, with thousands of games, mods and "
                     "texture packs made by its players. Survive, build or automate in worlds 62,000 blocks across, "
                     "alone or on a server, and change anything with a few lines of Lua."),
        genres=("Sandbox", "Survival", "Adventure"), developers=("Luanti Team",), publishers=("Luanti Team",),
        game_modes=("Single player", "Multiplayer", "Co-operative"), themes=("Open world", "Sandbox"),
        perspectives=("First person", "Third person"), release_year=2010)

    def tabs(self):
        return [("Content", lambda game, parent: Shelf("Games, mods and texture packs", ContentCatalogue, user_folder,
                                                       parent, subtitle="From ContentDB"))]


class LuantiExtension(Extension):
    def activate(self) -> None:
        self.game = Luanti(folder=self.dir)
        self.game.setup(self.api)
        if hasattr(self.api.library, "saves"):           # Playrax 2.44 backs them up
            from .content import user_folder
            self.api.library.saves(lambda game: {"worlds": user_folder() / "worlds"} if game.extension_id == self.id else {})
