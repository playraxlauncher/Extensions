"""Boom Beach for Playrax – installs and runs the official Windows launcher."""

from __future__ import annotations

from pathlib import Path

from playrax.api import Extension
from playrax.api import run as gamekit
from playrax.api.run import GameSpec, Step
from playrax.api.game import Ask, GameController

from . import game as G

HERE = Path(__file__).resolve().parent


class BoomBeach(GameController):
    ext_id = "boom_beach"
    platform = "windows"
    folder = HERE
    requires = ("7z",)
    homepage = G.OFFICIAL_PAGE
    logo_anchor = (0.5, 0.27, 0.25)             # in the sky, and not over anybody's face
    install_note = ("Playrax sets the official launcher up under Proton. You need the installer "
                    "from supercell.com – about 110 MB – and the launcher then downloads the game "
                    "itself (about 450 MB) the first time you play.")
    spec = GameSpec(
        key="boom_beach", name="Boom Beach",
        # https://supercell.com/en/games/boombeach/
        description=('Fight the evil Blackguard with brains and brawn in this epic combat strategy game. Attack enemy '
                     'bases to free enslaved islanders and unlock the secrets of this tropical paradise.'),
        genres=("Strategy", "Base Building", "Multiplayer"),
        developers=("Supercell",), publishers=("Supercell",),
        game_modes=("Single player", "Multiplayer"), themes=("Warfare", "Tropical"),
        perspectives=("Bird view / Isometric",), release_year=2014)

    def installed(self) -> bool:
        return G.is_installed()

    def runner_label(self) -> str:
        try:
            return G.runner().name
        except Exception:                               # noqa: BLE001 – a name, not a launch
            return ""

    # ── the game itself does not start on Linux ──
    def status_text(self) -> str:
        return "Installed · blocked on Linux" if self.installed() else super().status_text()

    def gate(self):
        """Say so once, where Play is. After that Play is Play: it may have been changed since."""
        if not self.installed() or self.game_folder.state().get("told_blocked"):
            return None
        return "Why it won't start", self._explain

    def _explain(self, game) -> None:
        if Ask(self.window).confirm("Boom Beach does not start on Linux", G.BLOCKED, ok_text="Try it anyway"):
            self.game_folder.save(told_blocked=True)
            self.refresh()
            self.play(game)

    def install_steps(self, ask: Ask) -> list[Step]:
        if not self.installed() and not ask.confirm("Boom Beach does not start on Linux", G.BLOCKED,
                                                    ok_text="Install anyway"):
            return []
        setup = G.find_setup()
        if setup is None and not G.is_installed():
            setup = self._ask_for_setup(ask)
            if setup is None:
                return []
        state: dict = {"setup": setup}

        def choose_runner(progress):
            progress.text("Choosing Proton")
            state["runner"] = G.runner()
            progress.line(f"Using {state['runner'].label()}")

        def prefix(progress):
            state["pfx"] = gamekit.init_prefix(state["runner"], G.compat_dir(), progress)

        def launcher(progress):
            if G.is_installed() and state["setup"] is None:
                progress.line("The launcher is already installed – keeping it (it updates itself).")
                state["exe"] = G.launcher_path()
                return
            state["exe"] = G.unpack_launcher(state["setup"], state["pfx"], progress)

        def fixes(progress):
            progress.text("Fixing the launcher's disk-space check")
            G.install_wmic_fix(state["pfx"], progress)
            G.fix_path(state["pfx"])
            progress.line("PowerShell taken off PATH, plain-text wmic in C:\\Playrax\\bin")

        def finish(progress):
            progress.text("Finishing up")
            G.remember(state["exe"], state["runner"])

        return [Step("Choosing Proton", choose_runner),
                Step("Preparing the Windows environment", prefix),
                Step("Unpacking the launcher", launcher),
                Step("Applying the Linux fixes", fixes),
                Step("Finishing up", finish)]

    def _ask_for_setup(self, ask: Ask) -> Path | None:
        if not ask.confirm(
                "The Boom Beach installer is needed",
                "Playrax could not find the official installer in your Downloads folder.\n\n"
                "Download “setup.exe” (about 110 MB) from supercell.com, then pick it here. "
                "Open the download page now?",
                ok_text="Open the page"):
            chosen = ask.file("Pick the Boom Beach installer", "Boom Beach installer (*.exe)")
            return chosen if chosen and G.is_launcher_setup(chosen) else None
        ask.open_url(G.OFFICIAL_PAGE)
        chosen = ask.file("Pick the Boom Beach installer once it has downloaded",
                          "Boom Beach installer (*.exe)")
        if chosen is None:
            return None
        if not G.is_launcher_setup(chosen):
            ask.tell("That is not the right file",
                     "That .exe does not contain the Boom Beach launcher (no app-64.7z inside).",
                     kind="warning")
            return None
        return chosen

    def launch_spec(self):
        return G.launch_command()

    def uninstall(self) -> None:
        import shutil
        shutil.rmtree(G.compat_dir(), ignore_errors=True)
        super().uninstall()

    def extra_actions(self):
        return [("Supercell's support page", lambda: Ask(self.window).open_url(G.SUPPORT_PAGE))]


class BoomBeachExtension(Extension):
    """Boom Beach – one game, and the Playrax pieces that carry it."""

    current: "BoomBeachExtension | None" = None

    def activate(self) -> None:
        self.game = BoomBeach(folder=self.dir)
        self.game.setup(self.api)
        type(self).current = self

    def deactivate(self) -> None:
        type(self).current = None


def controller() -> BoomBeach | None:
    """The running controller – for a test, or for another extension."""
    return BoomBeachExtension.current.game if BoomBeachExtension.current is not None else None
