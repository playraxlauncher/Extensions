"""Roblox for Playrax, through its Flatpak launcher."""

from __future__ import annotations

from pathlib import Path

from playrax.api import Extension
from playrax.api.run import GameSpec
from playrax.api.game import FlatpakGameController

HERE = Path(__file__).resolve().parent


class Game(FlatpakGameController):
    ext_id = "roblox_sober"
    folder = HERE
    app_id = "org.vinegarhq.Sober"
    legacy_names = ('Roblox',)
    homepage = "https://flathub.org/apps/org.vinegarhq.Sober"
    install_note = ("Sober is made by the Vinegar team and runs the Android build of Roblox.")
    spec = GameSpec(
        key="roblox_sober", name='Roblox',
        # https://www.roblox.com/
        description=('Roblox is the ultimate virtual universe that lets you create, share experiences with friends, and be '
                     'anything you can imagine. Join millions of people and discover an infinite variety of immersive '
                     'experiences created by a global community!'),
        genres=('Platform', 'Sandbox', 'Multiplayer'),
        developers=('Roblox Corporation',), publishers=('Roblox Corporation',),
        game_modes=('Multiplayer', 'Single player'),
        themes=('Social', 'Creation'),
        perspectives=('Third person', 'First person'),
        release_year=2006)


class RobloxSober(Extension):
    """Roblox Sober – one game, and the Playrax pieces that carry it."""

    current: "RobloxSober | None" = None

    def activate(self) -> None:
        self.game = Game(folder=self.dir)
        self.game.setup(self.api)
        if hasattr(self.api.library, "saves"):
            self.api.library.saves(lambda game: "online" if game.extension_id == self.id else {})      # all of it is on their servers
        type(self).current = self

    def deactivate(self) -> None:
        type(self).current = None


def controller() -> Game | None:
    """The running controller – for a test, or for another extension."""
    return RobloxSober.current.game if RobloxSober.current is not None else None
