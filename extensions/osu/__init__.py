"""osu! for Playrax – the current version ("lazer"), from its own releases."""

from __future__ import annotations

import shutil
from pathlib import Path

from playrax.api import Extension, tr
from playrax.api.game import Ask, GameController
from playrax.api.run import GameSpec, Progress, Step, StepError, download, get_json, run

HERE = Path(__file__).resolve().parent
RELEASE = "https://api.github.com/repos/ppy/osu/releases/latest"


def newest() -> dict:
    """``{version, url, sha256}`` of the release osu!'s own updater would offer."""
    release = get_json(RELEASE)
    asset = next((a for a in release.get("assets") or [] if a.get("name") == "osu.AppImage"), None)
    if asset is None:
        raise StepError(tr("osu_none"))
    return {"version": str(release["tag_name"]).removesuffix("-lazer"), "url": asset["browser_download_url"],
            "sha256": str(asset.get("digest") or "").removeprefix("sha256:")}


class Osu(GameController):
    ext_id = "osu"
    folder = HERE
    homepage = "https://osu.ppy.sh/"
    install_note = (tr("osu_note"))
    spec = GameSpec(
        key="osu", name="osu!",
        description=(tr("osu_about")),
        genres=("Rhythm", "Music"), developers=("ppy", "osu! contributors"), publishers=("ppy",),
        game_modes=("Single player", "Multiplayer"), themes=("Music", "Anime"), release_year=2007)

    @property
    def build(self) -> Path:
        return self.game_folder.root / "osu"

    def installed(self) -> bool:
        return (self.build / "AppRun").exists()

    def version(self) -> str:
        return str(self.game_folder.state().get("version") or "")

    def _fetch(self, progress: Progress) -> None:
        """Get the newest build and put it in the place of this one, once it is whole.

        An AppImage mounts itself with FUSE, which not every system still has,
        or unpacks itself anew at every start. Unpacked once, it needs neither.
        """
        found = newest()
        root = self.game_folder.root
        image = download(found["url"], root / "osu.AppImage", progress, tr("osu_downloading", version=found['version']),
                         checksum=found["sha256"])
        image.chmod(0o755)
        fresh = root / "squashfs-root"
        shutil.rmtree(fresh, ignore_errors=True)
        run([str(image), "--appimage-extract"], progress, cwd=root, text=tr("osu_unpacking"))
        if not (fresh / "AppRun").exists():
            raise StepError(tr("osu_broken"))
        shutil.rmtree(self.build, ignore_errors=True)
        fresh.rename(self.build)
        image.unlink(missing_ok=True)
        self.game_folder.save(version=found["version"])

    def install_steps(self, ask: Ask) -> list[Step]:
        return [Step(tr("osu_getting"), self._fetch)]

    def update_waiting(self) -> bool:
        return self.installed() and newest()["version"] != self.version()

    def update_steps(self) -> list[Step]:
        return [Step(tr("osu_updating"), self._fetch)]

    def launch_spec(self):
        # Its own updater replaces the AppImage it was started from, and there
        # is none. This is how osu! is told that somebody else sees to that.
        return [str(self.build / "AppRun")], {"OSU_EXTERNAL_UPDATE_PROVIDER": "1"}, str(self.build)

    def data_folders(self):
        return [Path.home() / ".local" / "share" / "osu"]            # the beatmaps, which are most of it

    def extra_actions(self):
        data = Path.home() / ".local" / "share" / "osu"
        return [(tr("osu_open"), lambda: self.api.ui.open_path(data))] if data.is_dir() else []


class OsuExtension(Extension):
    def activate(self) -> None:
        self.game = Osu(folder=self.dir)
        self.game.setup(self.api)
