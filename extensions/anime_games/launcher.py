"""The helper: building it, asking it things, and what it needs around it.

Playrax builds a small program from the an-anime-team launcher SDK – the same
SDK the community launchers use – and drives it. It downloads, updates, repairs
and starts the game; the mods are 3dmigoto's, put beside the game and loaded by
the game itself. Nothing ever draws a window of its own.

Everything here is plain work with progress and no Qt, so all of it can run in
a background job – and all of it should.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import stat
import subprocess
from pathlib import Path

from playrax.api import paths, read_json, require, write_json
from playrax.api import run as gamekit
from playrax.api.run import Progress, Runner, StepError

from . import states

migoto = require("migoto_mods")

log = logging.getLogger(__name__)

SDK_REPO = "https://github.com/an-anime-team/anime-launcher-sdk.git"
SDK_BRANCH = "main"
COMPONENTS_SERVER = "https://github.com/an-anime-team/components"

_STAGES = {"downloading": "Downloading", "unpacking": "Unpacking", "patching": "Applying patches",
           "cleaning": "Removing old files", "checking": "Checking files", "repairing": "Repairing"}


class Launcher:
    """One game's helper, and the folders it works in."""

    def __init__(self, *, name: str, short: str, exe: str, binary: str, config_dir: str,
                 importer: str, source: Path):
        self.name = name
        self.exe = exe
        self.binary_name = binary
        #: The XXMI model importer for this game – "GIMI", "SRMI" and so on.
        self.importer = importer
        #: The game's own ``Cargo.toml.in`` and ``main.rs``.
        self.source = Path(source)

        self.root = paths.INSTALLED_GAMES_DIR / short
        self.game_dir = self.root / "game"
        self.prefix = paths.PREFIXES_DIR / short
        self.migoto_dir = self.root / "migoto"
        self.sdk_dir = self.root / "sdk" / "anime-launcher-sdk"
        self.project_dir = self.root / "sdk" / f"launcher_{short.lower()}"
        self.temp_dir = self.root / "sdk" / "temp"
        self.binary = self.root / "sdk" / "bin" / binary
        #: The SDK keeps its config, its Wine builds and its DXVK builds under
        #: ``XDG_DATA_HOME``. It is handed this instead of the real one, so
        #: that gigabytes of this game's things are in this game's own folder
        #: and go with it when it is uninstalled.
        self.sdk_home = self.root / "sdk" / "home"
        self.config_file = self.sdk_home / config_dir / "config.json"
        self.wine_builds = self.config_file.parent / "runners"

    # ── what is here ─────────────────────────────────────────────────────
    def built(self) -> bool:
        return self.binary.exists()

    def installed(self) -> bool:
        return (self.game_dir / self.exe).exists()

    def game_version(self) -> str:
        """The build that is installed, out of the game's own ``config.ini``.

        Its own file, written by its own installer, so it is the version the
        game would tell you itself.
        """
        try:
            with open(self.game_dir / "config.ini", encoding="utf-8", errors="replace") as handle:
                for line in handle:
                    key, _, value = line.partition("=")
                    if key.strip().lower() == "game_version" and value.strip():
                        return value.strip()
        except OSError:
            pass
        return ""

    # ── building it ──────────────────────────────────────────────────────
    def build_all(self, progress: Progress) -> None:
        self.ensure_sdk(progress)
        self.write_project()
        self.write_config()
        self.build(progress)

    def refresh_helper(self, progress: Progress) -> None:
        """Build the helper again if the SDK it was built from has moved on.

        HoYoverse changes how its games are downloaded, the SDK follows, and a
        helper built last spring goes on asking the old way. Nothing used to
        notice, so updates simply failed until somebody thought of pressing
        "Rebuild". A build that does not work out is not the end of anything:
        the helper that is here is kept, and very likely still does the job.
        """
        if not self.built():
            self.build_all(progress)
            return
        newest = self._published_commit()
        if not newest or newest == self._built_from():
            progress.line("Playrax's helper is current.")
            return
        if any(shutil.which(tool) is None for tool in ("git", "cargo")):
            progress.line("The launcher SDK has a newer version, but building it needs git and cargo.")
            return
        progress.line("The launcher SDK has a newer version; building the helper again.")
        try:
            self.build_all(progress)
        except StepError as exc:
            progress.line(f"It could not be built ({exc}). Carrying on with the one that is here.")

    def _published_commit(self) -> str:
        """The SDK's newest commit, asked without fetching anything."""
        try:
            told = subprocess.run(["git", "ls-remote", SDK_REPO, f"refs/heads/{SDK_BRANCH}"],
                                  capture_output=True, text=True, timeout=20,
                                  env={**os.environ, "GIT_TERMINAL_PROMPT": "0"}).stdout
        except (OSError, subprocess.SubprocessError):
            return ""
        return told.split()[0] if told.split() else ""

    def _built_from(self) -> str:
        """The commit the helper that is here was built from."""
        try:
            return (self.binary.parent / "built-from").read_text(encoding="utf-8").strip()
        except OSError:
            return self._git("rev-parse", "HEAD")      # built before this was written down

    def _git(self, *args: str) -> str:
        try:
            return subprocess.run(["git", *args], cwd=self.sdk_dir, capture_output=True, text=True,
                                  timeout=30).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            return ""

    def ensure_sdk(self, progress: Progress) -> None:
        """Clone the launcher SDK, or bring the copy that is here up to date."""
        self.sdk_dir.parent.mkdir(parents=True, exist_ok=True)
        if not (self.sdk_dir / ".git").is_dir():
            # Whatever is there without a repository in it is half a clone.
            shutil.rmtree(self.sdk_dir, ignore_errors=True)
            gamekit.run(["git", "clone", "--depth=1", "--branch", SDK_BRANCH, SDK_REPO, str(self.sdk_dir)],
                        progress, text="Getting the launcher SDK")
            return
        gamekit.run(["git", "fetch", "--depth=1", "origin", SDK_BRANCH], progress, cwd=self.sdk_dir,
                    text="Checking the launcher SDK for updates")
        gamekit.run(["git", "reset", "--hard", "FETCH_HEAD"], progress, cwd=self.sdk_dir,
                    text="Updating the launcher SDK")

    def core_dependency(self) -> str:
        """The anime-game-core version the SDK expects, as a Cargo line.

        The SDK pins an exact tag; building against anything else does not link.
        """
        toml = self.sdk_dir / "Cargo.toml"
        if not toml.exists():
            raise StepError("The launcher SDK is missing its Cargo.toml – it has to be downloaded again.")
        text = toml.read_text(encoding="utf-8")
        table = re.search(r"^\[dependencies\.anime-game-core\]\s*\n(.*?)(?=\n\[|\Z)", text, re.S | re.M)
        inline = re.search(r"^anime-game-core\s*=\s*\{([^}]*)\}", text, re.M)
        said = table.group(1) if table else inline.group(1) if inline else ""
        git = re.search(r'\bgit\s*=\s*"([^"]+)"', said)
        tag = re.search(r'\btag\s*=\s*"([^"]+)"', said)
        if not (git and tag):
            raise StepError("Could not tell which anime-game-core the SDK wants.")
        return (f'anime-game-core = {{ git = "{git.group(1)}", tag = "{tag.group(1)}", '
                f'features = ["all", "patch-mfc140", "sophon"] }}')

    def write_project(self) -> None:
        (self.project_dir / "src").mkdir(parents=True, exist_ok=True)
        cargo = (self.source / "Cargo.toml.in").read_text(encoding="utf-8")
        (self.project_dir / "Cargo.toml").write_text(cargo.replace("__CORE_DEP__", self.core_dependency()),
                                                     encoding="utf-8")
        shutil.copy2(self.source / "main.rs", self.project_dir / "src" / "main.rs")

    def build(self, progress: Progress) -> None:
        env = {**os.environ, "CARGO_TERM_COLOR": "never"}
        gamekit.run(["cargo", "build", "--release"], progress, cwd=self.project_dir, env=env,
                    text="Building Playrax's helper (the first time takes a few minutes)")
        made = self.project_dir / "target" / "release" / self.binary_name
        if not made.exists():
            raise StepError("The helper was not built – see the output above.")
        self.binary.parent.mkdir(parents=True, exist_ok=True)
        # Put in place in one step: a program that is running cannot be written
        # over, and half of one cannot be run.
        fresh = self.binary.with_name(f"{self.binary_name}.new")
        shutil.copy2(made, fresh)
        fresh.chmod(fresh.stat().st_mode | stat.S_IXUSR)
        os.replace(fresh, self.binary)
        (self.binary.parent / "built-from").write_text(self._git("rev-parse", "HEAD"), encoding="utf-8")
        # Rust leaves half a gigabyte of build files behind; the helper is all
        # that is needed, and it is only built again when the SDK changes.
        shutil.rmtree(self.project_dir / "target", ignore_errors=True)
        progress.line(f"Helper ready: {self.binary}")

    # ── the SDK's own config ─────────────────────────────────────────────
    def default_config(self) -> dict:
        near = self.config_file.parent
        return {
            "launcher": {"language": "en-us", "edition": 0, "style": "Modern", "video_background": True,
                         "background_index": 0, "temp": str(self.temp_dir), "sophon": {"threads": 4},
                         "repairer": {"threads": 4, "fast": False}, "environment": "PC",
                         "behavior": "Hide"},
            "game": {
                "path": {"global": str(self.game_dir), "china": str(self.game_dir)},
                "wine": {"prefix": str(self.prefix), "builds": str(self.wine_builds), "selected": None,
                         "sync": "FSync", "language": "System", "borderless": False,
                         "drives": {"drive_c": True, "game_folder": "G", "map_folders": {}},
                         "virtual_desktop": {"enabled": False, "width": 1920, "height": 1080},
                         "shared_libraries": {"wine": True, "gstreamer": True},
                         "timeout_fix": True, "winewayland": False},
                "dxvk": {"builds": str(near / "dxvks")},
                "enhancements": {
                    "fsr": {"strength": 2, "quality": "Balanced", "enabled": False},
                    "gamemode": False, "hud": "None",
                    "fps_unlocker": {"path": str(near / "fps-unlocker"), "enabled": False,
                                     "config": {"fps": 120, "interval": 5000}},
                    "gamescope": {"enabled": False, "window_mode": "Default"}},
                "environment": {}, "command": None},
            "components": {"path": str(near / "components"), "servers": [COMPONENTS_SERVER]}}

    def write_config(self) -> dict:
        """Keep the SDK's config.json pointing at Playrax's folders.

        Set, not defaulted: these are Playrax's own folders, so the value here
        is the truth and whatever the file says is stale. A stale one is not
        harmless either – when the folders moved, the SDK went on looking for
        its Wine builds where they used to be and reported none.
        """
        near = self.config_file.parent
        config = read_json(self.config_file, None)
        if not isinstance(config, dict):
            config = self.default_config()
        game = config.setdefault("game", {})
        game.setdefault("path", {}).update({"global": str(self.game_dir), "china": str(self.game_dir)})
        game.setdefault("wine", {}).update({"prefix": str(self.prefix), "builds": str(self.wine_builds)})
        game.setdefault("dxvk", {})["builds"] = str(near / "dxvks")
        config.setdefault("launcher", {})["temp"] = str(self.temp_dir)
        config.setdefault("patch", {})["path"] = str(near / "patch")
        components = config.setdefault("components", {})
        components["path"] = str(near / "components")
        components.setdefault("servers", [COMPONENTS_SERVER])
        # Left behind by older versions of this: permanent Wine debug logging,
        # and a second launcher that used to put the mod loader in place.
        environment = game.get("environment") or {}
        for key in ("WINEDEBUG", "WINEDLLPATH", "WINEDLLOVERRIDES"):
            environment.pop(key, None)
        game["environment"] = environment
        game["command"] = None
        for folder in (self.game_dir, self.temp_dir, self.prefix, self.wine_builds, near / "components",
                       near / "dxvks", near / "patch"):
            folder.mkdir(parents=True, exist_ok=True)
        write_json(self.config_file, config)
        return config

    def config(self) -> dict:
        found = read_json(self.config_file, {})
        return found if isinstance(found, dict) else {}

    # ── talking to it ────────────────────────────────────────────────────
    def environment(self) -> dict:
        return {"XDG_DATA_HOME": str(self.sdk_home)}

    def cli(self, args: list[str], progress: Progress | None = None) -> list[dict]:
        """Run the helper, show what it says as progress, return its answers.

        It prints ``@progress``, ``@step``, ``@json`` and ``@log`` lines. The
        reading and the stopping are Playrax's own: this used to read the
        output itself, and a Stop pressed while the helper was downloading left
        it downloading, with nobody left who could stop it.
        """
        if not self.built():
            raise StepError(f"Playrax's helper for {self.name} has not been built yet.")
        self.write_config()
        progress = gamekit.as_progress(progress)
        answers: list[dict] = []

        def heard(line: str) -> bool:
            kind, _, rest = line.partition(" ")
            if kind == "@progress":
                try:
                    stage, done, total = rest.split(" ", 2)
                    progress.text(_STAGES.get(stage, stage.title()), int(done), int(total))
                except ValueError:
                    pass
            elif kind == "@json":
                try:
                    answers.append(json.loads(rest))
                except ValueError:
                    pass
            elif kind == "@step":
                progress.text(rest)
                progress.line(rest)
            elif kind == "@log":
                progress.line(rest)
            else:
                return False
            return True

        gamekit.run([str(self.binary), *args], progress, cwd=self.root,
                    env={**os.environ, **self.environment()}, text=f"Asking about {self.name}",
                    on_line=heard)
        return answers

    def status(self, progress: Progress | None = None) -> dict:
        """What the SDK thinks the game needs right now."""
        if not self.built():
            return {"state": "not-built", "installed": self.installed()}
        try:
            answers = self.cli(["status"], progress)
        except StepError as exc:
            log.info("%s: %s", self.name, exc)
            answers = []
        return answers[0] if answers else {"state": "unknown", "installed": self.installed()}

    def check_moved(self, before: str, progress: Progress | None = None) -> dict:
        """Look again after doing the work, and refuse to call a no-op a success.

        An update that leaves the state exactly as it found it is a job that
        goes green while the badge stays, and Update can be pressed again to do
        the same nothing. Saying so turns that into one message that names what
        could not be cleared.
        """
        now = self.status(progress)
        state = str(now.get("state") or "")
        if state in states.UPDATE_STATES and state == before:
            raise StepError(
                f"{self.name} is still reporting “{states.STATE_TEXT.get(state, state)}” after "
                f"that finished, so nothing changed. This is the helper's own state, not "
                f"Playrax's – try Repair, which checks every file.")
        return now

    # ── Wine ─────────────────────────────────────────────────────────────
    def wine_label(self) -> str:
        """The Wine build the game is run with, as its authors name it."""
        return str(self.config().get("game", {}).get("wine", {}).get("selected") or "")

    def runner(self) -> Runner | None:
        """That build, as something Playrax can end a prefix with."""
        chosen = self.wine_label()
        for place in ("bin/wine", "files/bin/wine", "bin/wine64", "files/bin/wine64"):
            wine = self.wine_builds / chosen / place
            if chosen and wine.is_file():
                return Runner(chosen, chosen, "wine", wine, "aagl")
        return None

    def use_best_wine(self, progress: Progress | None = None) -> None:
        """Put the newest build the an-anime-team components list offers in place.

        Nothing to choose and nothing to ask: the build the community launchers
        treat as the current one is the build the game gets.
        """
        progress = gamekit.as_progress(progress)
        answers = self.cli(["wine-list"], progress)
        data = answers[0] if answers else {}
        best = next((v for v in data.get("versions", []) if v.get("suggested")), None)
        if best is None:
            progress.line("The components list suggested no Wine build.")
            return
        if data.get("selected") == best["name"] and best.get("downloaded"):
            progress.line(f"Already using {best.get('title') or best['name']}.")
            return
        self.cli(["wine-install", best["name"]], progress)

    # ── mods ─────────────────────────────────────────────────────────────
    def loader(self):
        """3dmigoto for this game, from the ``migoto_mods`` library."""
        return migoto.ModLoader(self.importer, self.migoto_dir, self.game_dir)

    def mods_enabled(self) -> bool:
        """Off until it has been installed and switched on from the Mods tab: a
        mod loader is something somebody chooses, not part of having the game."""
        mods = self.loader()
        return mods.ready() and bool(mods.state().get("enabled", False))

    def set_mods_enabled(self, enabled: bool) -> None:
        mods = self.loader()
        mods.save_state(enabled=bool(enabled))
        if not enabled:
            mods.remove_from_game()

    def install_mods(self, progress: Progress) -> None:
        if not self.installed():
            raise StepError(f"Download {self.name} first – the mod loader goes into its folder.")
        mods = self.loader()
        mods.install(progress)
        mods.save_state(enabled=True)

    def mods_update_waiting(self) -> bool:
        mods = self.loader()
        return mods.ready() and mods.update_available()

    # ── playing ──────────────────────────────────────────────────────────
    def launch_command(self) -> tuple[list[str], dict, str]:
        if not self.built():
            raise StepError(f"Playrax's helper for {self.name} has not been built yet.")
        if not self.installed():
            raise StepError(f"{self.name} has not been downloaded yet.")
        self.write_config()
        mods = self.loader()
        if self.mods_enabled():
            mods.deploy(self.exe, prefix=self.prefix)
        else:
            mods.remove_from_game()
        return [str(self.binary), "launch"], self.environment(), str(self.game_dir)

    def uninstall(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)
        shutil.rmtree(self.prefix, ignore_errors=True)
