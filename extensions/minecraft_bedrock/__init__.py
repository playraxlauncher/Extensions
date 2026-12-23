"""Minecraft: Bedrock Edition for Playrax.

The Windows build of Minecraft Bedrock, running on Linux through
[BedrockOnLinux](https://github.com/Wyze3306/BedrockOnLinux)'s engine — and
appearing nowhere but Playrax. There is no second launcher window, no
AppImage unpacking itself into your temp directory, and nothing installed
outside Playrax's own folder for this game.

Everything BedrockOnLinux's own window offers is a Playrax page instead: the
Microsoft account, the build to install, the builds already downloaded, the
Wine prefix and the system check. What it does *not* change is how any of it
works — the engine, the Xbox Live shims, the Store download and the prefix
fixups are BedrockOnLinux's, kept current automatically, because that project
follows Minecraft's releases and this one should not try to.

Minecraft itself is downloaded from the Microsoft Store with your own account.
Neither BedrockOnLinux nor Playrax ships any Minecraft files.
"""

from __future__ import annotations

from pathlib import Path

from playrax.api import Extension, tr
from playrax.api.game import Ask, GameController
from playrax.api.run import GameSpec, Step

from . import runtime
from .page import BedrockPage, T

HERE = Path(__file__).resolve().parent


class MinecraftBedrock(GameController):
    ext_id = "minecraft_bedrock"
    folder = HERE
    homepage = runtime.PROJECT_PAGE
    platform = "windows"
    legacy_names = ("Minecraft: Bedrock",)
    install_size = "3 GB"
    # Its own page has Gamescope and the environment variables already, kept
    # where BedrockOnLinux reads them.
    launch_options = False
    # "Install" is wrong for a first step that fetches an engine and then
    # wants a Microsoft account: nothing of Minecraft is installed by it.
    install_label = "Set up"
    install_note = (
        "Playrax fetches BedrockOnLinux's engine and keeps it current. Minecraft itself comes "
        "from the Microsoft Store with your own account, which has to own the game — you sign "
        "in on Microsoft's own page, from this game's Properties.")
    spec = GameSpec(
        key="minecraft_bedrock", name="Minecraft: Bedrock",
        # the Microsoft Store listing by Mojang
        description=('Explore randomly generated worlds and build amazing things from the simplest '
                     'of homes to the grandest of castles.'),
        genres=("Sandbox", "Survival", "Multiplayer"),
        developers=("Mojang Studios",), publishers=("Microsoft",),
        game_modes=("Single player", "Multiplayer", "Co-operative"),
        themes=("Open world", "Building"), perspectives=("First person", "Third person"),
        release_year=2011)

    # ── where it stands ──
    def installed(self) -> bool:
        """Installed means the engine is here; a build is a separate question.

        Playing needs both, and the page says which is missing – but the game
        is "installed" once Playrax can offer that page at all.
        """
        return runtime.installed()

    def version(self) -> str:
        return str(runtime.status().get("mc_version") or "")

    def runner_label(self) -> str:
        """BedrockOnLinux brings its own engine; this is which one."""
        return runtime.engine_label()

    def status_text(self) -> str:
        if not self.installed():
            return tr("gameext_not_installed")
        state = runtime.status()
        # The graphics block comes first: it is the one that stops a launch
        # outright, and the only one the player did not cause.
        if state.get("gpu_blocked"):
            return (T("bedrock_gpu_blocked", "Graphics session blocked – see Properties")
                    if state.get("gpu_can_acknowledge")
                    else T("bedrock_gpu_reboot", "Graphics session interrupted – reboot"))
        if state.get("pending"):
            if not state.get("signed_in") and not state.get("playable"):
                return T("bedrock_needs_both", "Sign in and pick a build in Properties")
            if not state.get("playable"):
                return T("bedrock_needs_build", "No Minecraft build installed yet")
            return T("bedrock_needs_signin", "Sign in to Microsoft in Properties")
        if runtime.game_update_waiting():
            return T("bedrock_game_update", "Minecraft {version} is available",
                     version=runtime.newer_build())
        return super().status_text()

    def gate(self):
        """Nothing can be played until there is an account and a build.

        Playrax puts this where Play would be, so the game cannot be started
        into a failure – the button opens the page that fixes it.
        """
        if not self.installed():
            return None
        state = runtime.status()
        if state.get("gpu_blocked"):
            # Not "Set up": nothing is missing. Something has to be looked at,
            # and the page is where it is explained.
            return (T("bedrock_gpu_gate", "Why Minecraft will not start"),
                    lambda game: self.open_properties())
        if state.get("pending"):
            return (T("bedrock_setup", "Set up Minecraft"), lambda game: self.open_properties())
        return None

    # ── installing ──
    def install_steps(self, ask: Ask) -> list[Step]:
        return [Step(T("bedrock_getting_engine", "Getting BedrockOnLinux"),
                     lambda p: runtime.fetch(p))]

    def install_build(self, edition: str, build: str) -> bool:
        """Download one Minecraft build and prepare everything it needs."""
        return self.start(
            T("bedrock_installing_build", "Installing Minecraft {version}", version=build),
            [Step(T("bedrock_getting_engine", "Getting BedrockOnLinux"),
                  lambda p: runtime.fetch(p)),
             Step(T("bedrock_downloading", "Downloading Minecraft {version}", version=build),
                  lambda p: runtime.install_build(p, edition, build))],
            self.settled)

    def update_engine(self) -> bool:
        return self.start(T("bedrock_updating_engine", "Updating BedrockOnLinux"),
                          [Step(T("bedrock_updating_engine", "Updating BedrockOnLinux"),
                                lambda p: runtime.fetch(p, force=True))],
                          self.settled)

    def repair(self) -> bool:
        return self.start(T("bedrock_repairing", "Repairing the Windows environment"),
                          self.repair_steps(Ask(self.window)), self.settled)

    def repair_steps(self, ask: Ask) -> list[Step]:
        return [Step(T("bedrock_getting_engine", "Getting BedrockOnLinux"),
                     lambda p: runtime.fetch(p, force=True)),
                Step(T("bedrock_repairing", "Repairing the Windows environment"),
                     lambda p: runtime.run(["repair"], p, text="Rebuilding the Wine prefix"))]

    def update_waiting(self) -> bool:
        """A newer Minecraft, or a newer BedrockOnLinux – both are updates.

        Playrax asks this off the interface thread and remembers the answer,
        so this is where the looking is done. Neither looks more often than
        every few hours.
        """
        if not self.installed():
            return False
        runtime.check_engine_update()
        runtime.check_game_update()
        return runtime.game_update_waiting() or runtime.engine_update_waiting()

    def update_steps(self) -> list[Step]:
        """Whatever is actually out of date: the engine, the game, or both."""
        steps = [Step(T("bedrock_updating_engine", "Updating BedrockOnLinux"),
                      lambda p: runtime.fetch(p))]
        newer = runtime.newer_build()
        if runtime.game_update_waiting() and newer:
            edition = str(runtime.status().get("edition") or "")
            steps.append(Step(
                T("bedrock_updating_game", "Downloading Minecraft {version}", version=newer),
                lambda p: runtime.install_build(p, edition, newer)))
        else:
            # Nothing new is known about – but the catalogue answer may simply
            # be stale, so look before saying the game is current.
            steps.append(Step(
                T("bedrock_checking_game", "Checking for a new Minecraft build"),
                lambda p: self._check_game(p)))
        return steps

    def _check_game(self, progress) -> None:
        newest = runtime.check_game_update(force=True)
        current = str(runtime.status().get("mc_version") or "")
        if runtime.game_update_waiting():
            progress.line(f"Minecraft {newest} is out – press Update again to fetch it.")
        elif newest:
            progress.line(f"Minecraft {current or newest} is the newest build.")

    # ── playing ──
    def launch_spec(self):
        return runtime.play_command()

    # ── its page ──
    def properties_pages(self):
        return [(T("bedrock_page", "Minecraft"), lambda game, parent: BedrockPage(self, parent))]

    def open_properties(self) -> None:
        window = self.window
        game = self.game()
        if window is not None and game is not None:
            window.open_properties(game)

    def settled(self) -> None:
        """A job finished: whatever was remembered about the state is stale."""
        runtime.forget_confirmation()
        self.check_for_update_now()
        self.refresh()

    def log_line(self, text: str) -> None:
        if self.api is not None:
            self.api.log.info("%s", text.rstrip())

    def extra_actions(self):
        return [(T("bedrock_open_folder", "Open folder"),
                 lambda: self.api.ui.open_path(runtime.BASE))]

    def uninstall(self) -> None:
        runtime.uninstall_everything()


class MinecraftBedrockExtension(Extension):
    """Minecraft Bedrock – one game, and the Playrax pieces that carry it."""

    current: "MinecraftBedrockExtension | None" = None

    def activate(self) -> None:
        self.game = MinecraftBedrock(folder=self.dir)
        self.game.setup(self.api)
        type(self).current = self
        # Everything the library asks about this game is answered from files,
        # which is what makes selecting it as quick as any other game. The
        # probe is still asked, once, off the interface thread – if it disagrees
        # the library is redrawn with its answer.
        if runtime.installed():
            self.api.jobs.run_async(runtime.confirm,
                                    on_done=lambda _: self.game.refresh(),
                                    on_error=lambda exc: self.api.log.debug(
                                        "BedrockOnLinux did not confirm its state: %s", exc))

    def deactivate(self) -> None:
        type(self).current = None


def controller() -> MinecraftBedrock | None:
    """The running controller – for a test, or for another extension."""
    return (MinecraftBedrockExtension.current.game
            if MinecraftBedrockExtension.current is not None else None)
