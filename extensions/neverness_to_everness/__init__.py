"""Neverness to Everness for Playrax."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from playrax.api import Extension, tr
from playrax.api.run import GameSpec, Step
from playrax.api.game import Ask, GameController

from . import game as G

HERE = Path(__file__).resolve().parent


class Game(GameController):
    ext_id = "neverness_to_everness"
    platform = "windows"
    prefix_folder = G.PREFIX
    folder = HERE
    legacy_names = ("Neverness to Everness",)
    homepage = "https://nte.perfectworld.com/"
    install_note = (tr("nte_note"))
    spec = GameSpec(
        key="neverness_to_everness", name="Neverness to Everness",
        # https://nte.perfectworld.com/en/index.html
        description=(tr("nte_about")),
        genres=("Open World", "RPG", "Exploration"),
        developers=("Hotta Studio",), publishers=("Perfect World Games",),
        game_modes=("Single player", "Multiplayer"), themes=("Urban fantasy", "Anime"),
        perspectives=("Third person",), release_year=2026)

    def installed(self) -> bool:
        return G.is_installed()

    def version(self) -> str:
        """The launcher's version – the part Playrax installs and keeps current.

        The game's own version is the launcher's business, and saying both
        would be two numbers where the page has room for one.
        """
        return G.installed_version()

    def runner_label(self) -> str:
        proton = G.installed_proton()
        return proton.name if proton is not None else ""

    # ── installing ──
    def install_steps(self, ask: Ask) -> list[Step]:
        if not G.is_installed():
            chosen = ask.choice(tr("nte_which"), tr("nte_which_text"), list(G.EDITIONS), 0)
            if chosen is None:
                return []
        else:
            chosen = G.edition_name()
        return self._steps(chosen)

    def repair_steps(self, ask: Ask) -> list[Step]:
        """Fetch every launcher file again, whatever is on disk.

        A repair is for a launcher that will not start, so checking the files
        against the manifest is not enough – that is what an update already
        does. This replaces them.
        """
        return self._steps(G.edition_name(), repair=True)

    def _steps(self, chosen: str, *, repair: bool = False) -> list[Step]:
        state: dict = {}

        def proton(progress):
            # A repair is the one place to insist on the current build: it is
            # dwProton that carries this game's compatibility, so "reinstall
            # and see" should not leave a stale one in place.
            state["proton"] = G.install_proton(progress, update=repair)

        def prefix(progress):
            G.create_prefix(state["proton"], progress)

        def launcher(progress):
            G.save(edition=chosen)              # before the sync: it reads this
            G.sync_launcher(progress, repair=repair)

        return [Step(tr("nte_getting_proton"), proton),
                Step(tr("nte_preparing"), prefix),
                Step(tr("nte_reinstalling" if repair else "nte_installing", edition=chosen), launcher)]

    # ── keeping it current ──
    def update_waiting(self) -> bool:
        return G.launcher_update_waiting() or G.proton_update_waiting()

    def update_steps(self) -> list[Step]:
        state: dict = {}

        def proton(progress):
            state["proton"] = G.install_proton(progress, update=True)

        def prefix(progress):
            G.settle_prefix(state["proton"], progress)

        def launcher(progress):
            G.sync_launcher(progress)

        return [Step(tr("nte_updating_proton"), proton),
                Step(tr("nte_windows"), prefix),
                Step(tr("nte_updating"), launcher)]

    def extra_actions(self) -> list[tuple[str, Callable[[], None]]]:
        if not G.is_installed():
            return []
        return [(tr("nte_check"), self._check_now)]

    def _check_now(self) -> None:
        """Two servers to ask, so not from here: the window waited for both."""
        def look() -> bool:
            launcher = G.launcher_update_waiting(force=True)
            return G.proton_update_waiting(force=True) or launcher

        def answer(waiting: bool) -> None:
            if waiting:
                self.update_now()
                return
            self.api.ui.toast(tr("nte_current", edition_name=G.edition_name(), installed_version=G.installed_version(), installed_proton_tag=G.installed_proton_tag()), "success")

        self.api.ui.toast(tr("nte_checking"))                  # two servers can take a while
        self.api.jobs.run_async(look, on_done=answer,
                                on_error=lambda exc: self.api.ui.toast(tr("nte_check_failed", exc=exc), "error"))

    # ── playing, and stopping ──
    def launch_spec(self):
        return G.launch_command()

    def uninstall(self) -> None:
        import shutil
        shutil.rmtree(G.PREFIX, ignore_errors=True)
        shutil.rmtree(G.BASE, ignore_errors=True)

    def open_folder(self) -> None:
        self.api.ui.open_path(G.GAME_DIR)


class NevernessToEverness(Extension):
    """Neverness To Everness – one game, and the Playrax pieces that carry it."""

    current: "NevernessToEverness | None" = None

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
    return NevernessToEverness.current.game if NevernessToEverness.current is not None else None
