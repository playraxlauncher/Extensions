"""Yandere Simulator for Playrax."""

from __future__ import annotations

from pathlib import Path

from playrax.api import Extension
from playrax.api.game import Ask, GameController
from playrax.api.run import GameSpec, Step

from . import game as G

HERE = Path(__file__).resolve().parent

# Where what is said about the developer comes from.
BLOG = "https://yanderedev.wordpress.com/2023/09/25/im-sorry/"
RECORDINGS = "https://www.thegamer.com/yandere-simulator-grooming-allegations-16-year-old-voice-actors-quit/"
ANSWER = "https://www.thegamer.com/yandere-dev-simulator-allegations-grooming-denied-alex-mahan/"
WIKIPEDIA = "https://en.wikipedia.org/wiki/Yandere_Simulator#Development"
CHARITY = "https://www.d2l.org/"


class YandereSimulator(GameController):
    ext_id = "yandere_simulator"
    folder = HERE
    platform = "windows"
    prefix_folder = G.PREFIX
    homepage = "https://yanderesimulator.com/"
    install_note = ("Playrax downloads the current build from the author's own site and a "
                    "Proton-GE build to run it with. There is no store and no account. The "
                    "site can be up to 24 hours behind the official launcher.")
    spec = GameSpec(
        key="yandere_simulator", name="Yandere Simulator",
        description=(
            "A stealth game about a schoolgirl who gets rid of her rivals without being caught. It has been in open "
            "development since 2014.\n\n"
            "## About the developer\n"
            "In September 2023 recordings came out of YandereDev, whose name is Alex Mahan, talking with a 16-year-old fan "
            "in private. He was 35. She had told him her age in their first call, and he wrote later that he had not seen it as "
            f"a problem ([his own post]({BLOG})).\n\n"
            "In the recordings he keeps calling her cute, talks with her about breast and penis sizes, tells her that her body "
            f"is \"kind of hot\", and defends adults being attracted to minors ([TheGamer, September 2023]({RECORDINGS})). In his "
            "post he admits to vulgar jokes and to letting her flirt with him.\n\n"
            "In January 2024 he admitted to inappropriate conversations with her. He denied that he had tried to groom her, and "
            f"said he had not wanted a romantic or sexual relationship ([TheGamer, January 2024]({ANSWER})).\n\n"
            "## Who left\n"
            "Michaela Laws, the voice of the main character and the game's voice director, left the project. So did other voice "
            f"actors and developers ([Wikipedia]({WIKIPEDIA})). He wrote that several volunteers wanted their work taken out of "
            "the game.\n\n"
            "## If you play it\n"
            "The game is free, so you can play it without giving him anything. If you have something to give, "
            f"[Darkness to Light]({CHARITY}) teaches adults how to prevent and recognise the sexual abuse of children, and what "
            "to do about it.\n\n"
            "## New versions\n"
            "They can take up to 24 hours to show up here. Playrax downloads the game from the developer's website, which runs a "
            "day behind his own launcher."),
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
