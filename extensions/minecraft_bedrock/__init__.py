"""Minecraft: Bedrock Edition for Playrax, through BedrockOnLinux."""

from __future__ import annotations

from pathlib import Path

from playrax.api import Extension
from playrax.api.run import GameSpec, Step
from playrax.api.game import Ask, GameController
from playrax.api.ui import run_task

from . import bol

HERE = Path(__file__).resolve().parent


class MinecraftBedrock(GameController):
    ext_id = "minecraft_bedrock"
    folder = HERE
    homepage = bol.PROJECT_PAGE
    legacy_names = ("Minecraft: Bedrock",)
    install_note = ("Playrax downloads BedrockOnLinux and keeps it up to date. Minecraft itself "
                    "comes from the Microsoft Store under your own account, so you need one that "
                    "owns the game – you sign in twice the first time: once for the Store, once "
                    "to play online.")
    spec = GameSpec(
        key="minecraft_bedrock", name="Minecraft: Bedrock",
        # the Microsoft Store listing by Mojang
        description=('Explore randomly generated worlds and build amazing things from the simplest of homes to the '
                     'grandest of castles.'),
        genres=("Sandbox", "Survival", "Multiplayer"),
        developers=("Mojang Studios",), publishers=("Microsoft",),
        game_modes=("Single player", "Multiplayer", "Co-operative"),
        themes=("Open world", "Building"), perspectives=("First person", "Third person"),
        release_year=2011)

    def installed(self) -> bool:
        return bol.installed()

    def status_text(self) -> str:
        from playrax.api import tr
        if not self.installed():
            return tr("gameext_not_installed")
        return "" if bol.game_ready() else tr("bedrock_sign_in_first")

    def install_steps(self, ask: Ask) -> list[Step]:
        return [Step("Getting BedrockOnLinux", lambda p: bol.fetch(p))]

    def repair_steps(self, ask: Ask) -> list[Step]:
        def repair(progress):
            bol.fetch(progress, force=True)
            progress.text("Rebuilding the Windows environment (your worlds are kept)")
            cmd, env, cwd = bol.command(["repair"])
            from playrax.api import run as gamekit
            gamekit.run(cmd, progress, cwd=Path(cwd), env=env, text="BedrockOnLinux repair")
        return [Step("Repairing", repair)]

    def update_waiting(self) -> bool:
        return self.installed() and bol.update_due()

    def update_steps(self) -> list[Step]:
        return [Step("Getting the newest BedrockOnLinux", lambda p: bol.fetch(p))]

    def launch_spec(self):
        return bol.play_command()

    def extra_actions(self):
        return [("Open BedrockOnLinux", self._open_gui), ("Check this system", self._doctor)]

    def _open_gui(self) -> None:
        import subprocess
        cmd, env, cwd = bol.command()
        subprocess.Popen(cmd, env=env, cwd=cwd, start_new_session=True)

    def _doctor(self) -> None:
        from playrax.api import run as gamekit

        def check(progress):
            cmd, env, cwd = bol.command(["doctor"])
            gamekit.run(cmd, progress, cwd=Path(cwd), env=env, text="Checking this system")
        run_task(self.window, "BedrockOnLinux check", [Step("Checking this system", check)])

    def uninstall(self) -> None:
        import shutil
        shutil.rmtree(bol.BASE, ignore_errors=True)


class MinecraftBedrockExtension(Extension):
    """Minecraft Bedrock – one game, and the Playrax pieces that carry it."""

    current: "MinecraftBedrockExtension | None" = None

    def activate(self) -> None:
        self.game = MinecraftBedrock(folder=self.dir)
        self.game.setup(self.api)
        type(self).current = self

    def deactivate(self) -> None:
        type(self).current = None


def controller() -> MinecraftBedrock | None:
    """The running controller – for a test, or for another extension."""
    return MinecraftBedrockExtension.current.game if MinecraftBedrockExtension.current is not None else None
