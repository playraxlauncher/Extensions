"""Luanti for Playrax: the engine from Flathub, and everything on ContentDB."""

from __future__ import annotations

from pathlib import Path

from playrax.api import Extension, tr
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
    install_note = (tr("luanti_note"))
    spec = GameSpec(
        key="luanti", name="Luanti",
        description=(tr("luanti_about")),
        genres=("Sandbox", "Survival", "Adventure"), developers=("Luanti Team",), publishers=("Luanti Team",),
        game_modes=("Single player", "Multiplayer", "Co-operative"), themes=("Open world", "Sandbox"),
        perspectives=("First person", "Third person"), release_year=2010)

    def tabs(self):
        return [(tr("luanti_content"), lambda game, parent: Shelf(tr("luanti_content_hint"), ContentCatalogue, user_folder,
                                                       parent, subtitle=tr("luanti_from")))]


class LuantiExtension(Extension):
    def activate(self) -> None:
        self.game = Luanti(folder=self.dir)
        self.game.setup(self.api)
        if hasattr(self.api.library, "saves"):           # Playrax 2.44 backs them up
            from .content import user_folder
            self.api.library.saves(lambda game: {"worlds": user_folder() / "worlds"} if game.extension_id == self.id else {})
