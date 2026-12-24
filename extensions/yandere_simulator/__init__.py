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
                    "Proton-GE build to run it with. There is no store and no account. The "
                    "site can be up to 24 hours behind the official launcher.")
    spec = GameSpec(
        key="yandere_simulator", name="Yandere Simulator",
        description=(
            "A stealth game about a lovesick schoolgirl, in long-running open development. "
            "Eliminate your rivals without being caught.\n\n"
            "A new version can take up to 24 hours to show up here. Playrax downloads the game from the "
            "developer's website, which he says runs a day behind. His own launcher can have it sooner.\n\n"
            "About the developer: in September 2023 YandereDev wrote on his blog (yanderedev.wordpress.com, "
            "\"I'm sorry\") that he had kept up private chats and calls with a fan who had told him she was 16, "
            "that he made crude jokes and did not always shut down flirting, and that it should never have "
            "happened. Several voice actors and volunteers left the project.\n\n"
            "There is nothing wrong with enjoying the game. If you are able to, please think about giving to "
            "Darkness to Light (d2l.org), a charity that teaches adults to prevent, recognise and respond to "
            "child sexual abuse."),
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
