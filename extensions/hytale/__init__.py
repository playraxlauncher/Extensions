"""Hytale for Playrax, through Hypixel Studios' own launcher."""

from __future__ import annotations

import ctypes.util
import os
from pathlib import Path

from playrax.api import Extension, tr
from playrax.api.game import Ask, GameController
from playrax.api.run import GameSpec, Progress, Step, StepError, download, get_json, unpack

HERE = Path(__file__).resolve().parent
LAUNCHER = "https://launcher.hytale.com/version/release/launcher.json"


def newest() -> dict:
    """``{version, url, sha256}`` of the Linux launcher, from the address it asks itself."""
    about = get_json(LAUNCHER)
    build = ((about.get("download_url") or {}).get("linux") or {}).get("amd64") or {}
    if not build.get("url"):
        raise StepError(tr("hytale_none"))
    return {"version": str(about.get("version") or ""), "url": build["url"], "sha256": str(build.get("sha256") or "")}


def user_data() -> Path:
    """Where the game keeps its worlds, mods and settings."""
    base = os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share"
    return Path(base) / "Hytale" / "UserData"


class Hytale(GameController):
    ext_id = "hytale"
    folder = HERE
    homepage = "https://hytale.com/"
    install_note = (tr("hytale_note"))
    spec = GameSpec(
        key="hytale", name="Hytale",
        description=(tr("hytale_about")),
        genres=("Adventure", "Sandbox", "Role-playing (RPG)"), developers=("Hypixel Studios",),
        publishers=("Hypixel Studios",), game_modes=("Single player", "Multiplayer", "Co-operative"),
        themes=("Fantasy", "Open world"), perspectives=("First person", "Third person"), release_year=2026)

    @property
    def launcher(self) -> Path:
        return self.game_folder.root / "launcher" / "hytale-launcher"

    def installed(self) -> bool:
        return self.launcher.is_file()

    def missing_tools(self) -> list[str]:
        """The launcher is a web page in a window, and brings no browser engine of its own."""
        return [] if ctypes.util.find_library("webkit2gtk-4.1") else ["WebKitGTK 4.1 (webkit2gtk-4.1)"]

    def _fetch(self, progress: Progress) -> None:
        found = newest()
        archive = download(found["url"], self.game_folder.root / "launcher.zip", progress,
                           tr("hytale_downloading"), checksum=found["sha256"])
        unpack(archive, self.launcher.parent, progress)
        archive.unlink(missing_ok=True)
        if not self.launcher.is_file():
            raise StepError(tr("hytale_empty"))
        self.launcher.chmod(0o755)

    def install_steps(self, ask: Ask) -> list[Step]:
        return [Step(tr("hytale_getting"), self._fetch)]

    def launch_spec(self):
        return [str(self.launcher)], {}, str(self.launcher.parent)

    def data_folders(self):
        return [user_data().parent]                                  # where its own launcher puts the game, and the worlds

    def extra_actions(self):
        mods = user_data() / tr("hytale_mods")
        return [(tr("hytale_mods_folder"), lambda: self.api.ui.open_path(mods))] if mods.is_dir() else []


class HytaleExtension(Extension):
    def activate(self) -> None:
        self.game = Hytale(folder=self.dir)
        self.game.setup(self.api)
        if hasattr(self.api.library, "saves"):           # Playrax 2.44 backs them up
            self.api.library.saves(lambda game: {"UserData": user_data() / "Saves"} if game.extension_id == self.id else {})
