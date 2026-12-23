"""Yandere Simulator for Playrax."""

from __future__ import annotations

from pathlib import Path

from playrax.api import Extension
from playrax.api.game import Ask, GameController
from playrax.api.run import GameSpec, Step

from . import game as G

HERE = Path(__file__).resolve().parent


class YandereSimulator(GameController):
    ext_id = "yandere_simulator"
    folder = HERE
    platform = "windows"
    homepage = "https://yanderesimulator.com/"
    install_note = ("Playrax downloads the current build from the author's own site and a "
                    "Proton-GE build to run it with. There is no store and no account: the "
                    "author publishes one archive, and this fetches it.")
    spec = GameSpec(
        key="yandere_simulator", name="Yandere Simulator",
        description=("A stealth game about a lovesick schoolgirl, in long-running open "
                     "development. Eliminate your rivals without being caught."),
        genres=("Stealth", "Simulation", "Action"),
        developers=("YandereDev",), publishers=("YandereDev",),
        game_modes=("Single player",), themes=("School", "Anime"),
        perspectives=("Third person",), release_year=2014)

    # ── where it stands ──
    def installed(self) -> bool:
        return G.is_installed()

    def version(self) -> str:
        return G.installed_version()

    def runner_label(self) -> str:
        proton = G.installed_proton()
        return proton.name if proton is not None else ""

    # ── the work ──
    def install_steps(self, ask: Ask) -> list[Step]:
        return [Step("Getting Proton", G.install_proton),
                Step("Downloading Yandere Simulator", G.download_game)]

    def update_waiting(self) -> bool:
        return self.installed() and G.update_waiting()

    def update_steps(self) -> list[Step]:
        return [Step("Getting Proton", G.install_proton),
                Step("Updating Yandere Simulator", G.download_game)]

    def repair_steps(self, ask: Ask) -> list[Step]:
        return [Step("Getting Proton", G.install_proton),
                Step("Fetching the build again",
                     lambda p: G.download_game(p, force=True))]

    # ── playing ──
    def launch_spec(self):
        return G.launch_command()

    def uninstall(self) -> None:
        G.uninstall()

    def open_folder(self) -> None:
        self.api.ui.open_path(G.GAME_DIR)


class YandereSimulatorExtension(Extension):
    """Yandere Simulator – one game, and the Playrax pieces that carry it."""

    current: "YandereSimulatorExtension | None" = None

    def activate(self) -> None:
        self.game = YandereSimulator(folder=self.dir)
        self.game.setup(self.api)
        type(self).current = self
        # Whether a new build has been published costs a request, so it is
        # asked once, off the interface thread, and written down.
        if G.is_installed():
            self.api.jobs.run_async(
                G.check_for_update,
                on_done=lambda _: self.game.refresh(),
                on_error=lambda exc: self.api.log.debug(
                    "the Yandere Simulator version check did not get through: %s", exc))

    def deactivate(self) -> None:
        type(self).current = None


def controller() -> YandereSimulator | None:
    """The running controller – for a test, or for another extension."""
    return (YandereSimulatorExtension.current.game
            if YandereSimulatorExtension.current is not None else None)
