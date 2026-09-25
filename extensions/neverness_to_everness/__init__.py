"""Neverness to Everness for Playrax."""

from __future__ import annotations

from pathlib import Path

from playrax.api import Extension
from playrax.api.run import GameSpec, Step
from playrax.api.game import Ask, GameController

from . import game as G

HERE = Path(__file__).resolve().parent


class Game(GameController):
    ext_id = "neverness_to_everness"
    platform = "windows"
    folder = HERE
    legacy_names = ("Neverness to Everness",)
    homepage = "https://nte.perfectworld.com/"
    install_note = ("Playrax downloads umu and a dwProton build, then runs the game's own "
                    "installer inside that environment – its window does the rest. The download "
                    "is large, so give it time.")
    spec = GameSpec(
        key="neverness_to_everness", name="Neverness to Everness",
        # https://nte.perfectworld.com/en/index.html
        description=('NTE is an supernatural urban open-world RPG developed by Hotta Studio, a subsidiary of Perfect World '
                     "Games. In this Anomaly-filled city, you'll make a dazzling entrance, using your extraordinary Esper "
                     'abilities to navigate freely and handle unexpected events. Beyond that, you can choose your own '
                     'lifestyle, manage businesses, and experience a vibrant urban life.'),
        genres=("Open World", "RPG", "Exploration"),
        developers=("Hotta Studio",), publishers=("Perfect World Games",),
        game_modes=("Single player", "Multiplayer"), themes=("Urban fantasy", "Anime"),
        perspectives=("Third person",), release_year=2026)

    def installed(self) -> bool:
        return G.is_installed()

    def runner_label(self) -> str:
        proton = G.installed_proton() if hasattr(G, "installed_proton") else None
        return proton.name if proton is not None else ""

    def install_steps(self, ask: Ask) -> list[Step]:
        if not G.is_installed():
            chosen = ask.choice("Which edition?", "Pick the edition of Neverness to Everness to install:",
                                list(G.EDITIONS), 0)
            if chosen is None:
                return []
        else:
            chosen = G.edition()
        state: dict = {}

        def umu(progress):
            G.install_umu(progress)

        def proton(progress):
            state["proton"] = G.install_proton(progress)

        def prefix(progress):
            G.create_prefix(state["proton"], progress)

        def install(progress):
            G.run_installer(chosen, state["proton"], progress)
            G.save(installed=True, edition=chosen)

        return [Step("Getting umu", umu),
                Step("Getting dwProton", proton),
                Step("Preparing the Windows environment", prefix),
                Step(f"Installing the {chosen} edition", install)]

    def launch_spec(self):
        return G.launch_command()

    def uninstall(self) -> None:
        import shutil
        shutil.rmtree(G.PREFIX, ignore_errors=True)
        shutil.rmtree(G.BASE, ignore_errors=True)


class NevernessToEverness(Extension):
    """Neverness To Everness – one game, and the Playrax pieces that carry it."""

    current: "NevernessToEverness | None" = None

    def activate(self) -> None:
        self.game = Game(folder=self.dir)
        self.game.setup(self.api)
        type(self).current = self

    def deactivate(self) -> None:
        type(self).current = None


def controller() -> Game | None:
    """The running controller – for a test, or for another extension."""
    return NevernessToEverness.current.game if NevernessToEverness.current is not None else None
