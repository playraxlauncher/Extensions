"""Arknights: Endfield for Playrax."""

from __future__ import annotations

from pathlib import Path

from playrax.api import Extension
from playrax.api import require
from playrax.api.run import GameSpec, Step
from playrax.api import tr
from playrax.api.game import Ask, GameController

from . import game as G

# The Mods tab, from the 3dmigoto library this extension requires.
ModsPage = require("migoto_mods").ModsPage

HERE = Path(__file__).resolve().parent


class Game(GameController):
    ext_id = "arknights_endfield"
    folder = HERE
    requires = ("7z",)
    platform = "windows"
    prefix_folder = G.PREFIX
    legacy_names = ("Arknights: Endfield",)
    homepage = "https://endfield.gryphline.com/"
    install_note = ("Playrax downloads the game from Gryphline's own servers and a dwProton build "
                    "to run it with. It is a large download. Mods are not part of it – XXMI is "
                    "installed from the Mods tab, if you want it.")
    spec = GameSpec(
        key="arknights_endfield", name="Arknights: Endfield",
        # https://endfield.gryphline.com/en-us
        description=('Arknights: Endfield is a real-time 3D RPG with strategic elements published by GRYPHLINE.'),
        genres=("Action RPG", "Strategy", "Gacha"),
        developers=("Hypergryph",), publishers=("Gryphline",),
        game_modes=("Single player",), themes=("Sci-fi", "Anime"),
        perspectives=("Third person",), release_year=2026)

    def installed(self) -> bool:
        return G.is_installed()

    # ── what the page says about it ──
    def version(self) -> str:
        return str(G.settings().get("installed_version") or "")

    def runner_label(self) -> str:
        proton = G.installed_proton()
        return proton.name if proton is not None else ""

    def install_steps(self, ask: Ask) -> list[Step]:
        # Mods are not part of installing the game. They are a thing somebody
        # chooses, from the Mods tab, once the game is there.
        return [Step("Getting dwProton", lambda p: G.install_proton(p)),
                Step("Downloading the game", lambda p: G.download_game(p))]

    def update_waiting(self) -> bool:
        """Only what is actually in use. A mod loader nobody installed is not
        an update waiting on the game."""
        if not self.installed():
            return False
        if G.game_update_waiting() or G.proton_update_waiting():
            return True
        return self.mods_enabled() and G.xxmi_update_waiting()

    def update_steps(self) -> list[Step]:
        """Whatever is actually out of date – the game, the mods, or both.

        Update used to only ever fetch the mods, so a new Endfield build could
        never arrive through the button offering to fetch one.
        """
        steps = []
        if G.game_update_waiting():
            steps.append(Step("Updating Endfield", lambda p: G.download_game(p)))
        if G.proton_update_waiting():
            # The fixes this game needs arrive in dwProton, not in anything here.
            steps.append(Step("Updating dwProton", lambda p: G.install_proton(p, update=True)))
        if self.mods_enabled() and G.xxmi_update_waiting():
            steps.append(Step("Updating XXMI (mods)", lambda p: G.install_xxmi(p)))
        return steps or [Step("Checking for updates", lambda p: G.download_game(p))]

    def repair_steps(self, ask: Ask) -> list[Step]:
        return [Step("Getting dwProton", lambda p: G.install_proton(p, update=True)),
                Step("Checking and repairing the game files", lambda p: G.download_game(p, repair=True))]

    def launch_spec(self):
        return G.launch_command()

    # ── mods (3dmigoto, through the migoto_mods extension) ──
    def mod_loader(self):
        return G.loader()

    def mods_enabled(self) -> bool:
        return G.xxmi_ready() and bool(G.settings().get("use_xxmi", False))

    def set_mods_enabled(self, on: bool) -> None:
        cfg = G.settings()
        cfg["use_xxmi"] = bool(on)
        G.save_settings(cfg)

    def install_mods(self) -> bool:
        if not self.installed():
            return False                    # the loader is what starts the game
        return self.start("Setting up XXMI", [Step("Installing XXMI", lambda p: G.install_xxmi(p))])

    def tabs(self):
        return [(tr("mods_tab"), lambda game, parent: ModsPage(self, parent))]

    def uninstall(self) -> None:
        import shutil
        shutil.rmtree(G.PREFIX, ignore_errors=True)
        shutil.rmtree(G.BASE, ignore_errors=True)

    def open_folder(self) -> None:
        self.api.ui.open_path(G.GAME_DIR)


class ArknightsEndfield(Extension):
    """Arknights Endfield – one game, and the Playrax pieces that carry it."""

    current: "ArknightsEndfield | None" = None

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
    return ArknightsEndfield.current.game if ArknightsEndfield.current is not None else None
