"""Mindustry for Playrax: the game, the Java it runs on, and its mods."""

from __future__ import annotations

import re
import shutil
import subprocess
import zipfile
from pathlib import Path

from playrax.api import Extension
from playrax.api.browser import Shelf
from playrax.api.game import Ask, GameController
from playrax.api.run import GameSpec, Progress, Step, StepError, download, get_json, untar

from .mods import ModCatalogue, mods_folder

HERE = Path(__file__).resolve().parent
RELEASE = "https://api.github.com/repos/Anuken/Mindustry/releases/latest"
JAVA = ("https://api.adoptium.net/v3/assets/latest/21/hotspot"
        "?architecture=x64&image_type=jre&os=linux&vendor=eclipse")
#: The oldest Java the game runs on.
NEEDS = 17


def newest() -> dict:
    release = get_json(RELEASE)
    asset = next((a for a in release.get("assets") or [] if a.get("name") == "Mindustry.jar"), None)
    if asset is None:
        raise StepError("The newest Mindustry release has no desktop build in it.")
    return {"version": str(release["tag_name"]).removeprefix("v"), "url": asset["browser_download_url"],
            "sha256": str(asset.get("digest") or "").removeprefix("sha256:")}


def java_version(java: str) -> int:
    """The major version of a ``java`` command, 0 for none."""
    try:
        said = subprocess.run([java, "-version"], capture_output=True, text=True, timeout=20).stderr
    except (OSError, subprocess.TimeoutExpired):
        return 0
    found = re.search(r'version "(?:1\.)?(\d+)', said)
    return int(found[1]) if found else 0


class Mindustry(GameController):
    ext_id = "mindustry"
    folder = HERE
    homepage = "https://mindustrygame.github.io/"
    install_note = ("The free desktop version, from Anuken's own releases on GitHub. If your system has no Java 17 or "
                    "newer, a copy of Eclipse Temurin is put beside the game. Saves, maps and mods are kept in "
                    "~/.local/share/Mindustry and stay when the game is uninstalled.")
    spec = GameSpec(
        key="mindustry", name="Mindustry",
        description=("A factory-building game with tower defence and real-time strategy. Lay out supply chains of "
                     "conveyor belts to feed ammunition to your turrets, build units, and hold two planets against "
                     "waves of enemies – alone, together or against each other."),
        genres=("Strategy", "Simulation", "Real Time Strategy (RTS)", "Tower defence"), developers=("Anuken",),
        publishers=("Anuken",), game_modes=("Single player", "Multiplayer", "Co-operative"),
        themes=("Science fiction", "Sandbox"), perspectives=("Bird view",), release_year=2019)

    @property
    def jar(self) -> Path:
        return self.game_folder.root / "Mindustry.jar"

    def installed(self) -> bool:
        return self.jar.is_file()

    def version(self) -> str:
        return str(self.game_folder.state().get("version") or "")

    def java(self) -> str:
        """The Java to run it with: the one put beside the game, else the system's."""
        own = self.game_folder.root / "java" / "bin" / "java"
        if own.is_file():
            return str(own)
        system = shutil.which("java")
        return system if system and java_version(system) >= NEEDS else ""

    def _get_java(self, progress: Progress) -> None:
        about = (get_json(JAVA) or [{}])[0]
        package = (about.get("binary") or {}).get("package") or {}
        if not package.get("link"):
            raise StepError("Eclipse Temurin offers no Java for this system. Install Java 17 or newer and try again.")
        root = self.game_folder.root
        archive = download(package["link"], root / "java.tar.gz", progress, "Downloading Java",
                           checksum=package.get("checksum") or "")
        fresh = root / "java.new"
        shutil.rmtree(fresh, ignore_errors=True)
        untar(archive, fresh, progress)
        shutil.rmtree(root / "java", ignore_errors=True)
        next(fresh.iterdir()).rename(root / "java")      # it all sits in one folder named after the version
        shutil.rmtree(fresh, ignore_errors=True)
        archive.unlink(missing_ok=True)

    def _fetch(self, progress: Progress) -> None:
        found = newest()
        download(found["url"], self.jar, progress, f"Downloading Mindustry {found['version']}",
                 checksum=found["sha256"])
        self.game_folder.save(version=found["version"])

    def install_steps(self, ask: Ask) -> list[Step]:
        return [Step("Getting Java", self._get_java, skip_if=lambda: bool(self.java())),
                Step("Getting Mindustry", self._fetch)]

    def update_waiting(self) -> bool:
        return self.installed() and newest()["version"] != self.version()

    def update_steps(self) -> list[Step]:
        return [Step("Updating Mindustry", self._fetch)]

    def launch_spec(self):
        java = self.java()
        if not java:
            raise StepError("Mindustry needs Java 17 or newer. Repair the game to have one put beside it.")
        return [java, "-jar", str(self.jar)], {}, str(self.game_folder.root)

    def build_number(self) -> int:
        """``160`` of version 160.9 – what a mod says it needs at least. Read from the game itself."""
        try:
            with zipfile.ZipFile(self.jar) as zf:
                found = re.search(rb"^build=(\d+)", zf.read("version.properties"), re.M)
                return int(found[1]) if found else 0
        except (OSError, KeyError, zipfile.BadZipFile):
            return 0

    def data_folders(self):
        return [Path.home() / ".local" / "share" / "Mindustry"]      # saves, maps and mods

    def tabs(self):
        return [("Mods", lambda game, parent: Shelf("Mods", lambda: ModCatalogue(self), mods_folder, parent,
                                                    subtitle="Restart Mindustry to load what you install"))]


class MindustryExtension(Extension):
    def activate(self) -> None:
        self.game = Mindustry(folder=self.dir)
        self.game.setup(self.api)
        if hasattr(self.api.library, "saves"):           # Playrax 2.44 backs them up
            from .mods import data_folder
            self.api.library.saves(lambda game: {"saves": data_folder() / "saves"} if game.extension_id == self.id else {})
