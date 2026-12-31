"""Finds Spotify and Spicetify on this computer, and has the one load what the other needs for Playrax.

Spicetify (https://spicetify.app) is a program of its own that changes
Spotify's to load add-ons. What it is asked for here is one more add-on;
whatever themes and add-ons somebody has already stay as they are.
"""

from __future__ import annotations

import configparser
import os
import platform
import re
import secrets
import shutil
import signal
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from playrax.api import tr
from playrax.api.run import Progress, StepError, download, get_json, unpack

from .bridge import PORTS

SCRIPT = "playrax.js"
RELEASES = "https://api.github.com/repos/spicetify/cli/releases/latest"
FLATPAK = "com.spotify.Client"


@dataclass(frozen=True)
class Program:
    """One way Spotify is installed: how it is started, and where its files are."""

    cmd: tuple[str, ...]
    folder: Path | None


def _flatpak_folder() -> Path | None:
    for base in (Path.home() / ".local/share/flatpak", Path("/var/lib/flatpak")):
        folder = base / f"app/{FLATPAK}/current/active/files/extra/share/spotify"
        if folder.is_dir():
            return folder
    return None


def find_spotify() -> Program | None:
    own = Path.home() / ".local/share/spotify-launcher/install/usr/share/spotify"
    if shutil.which("spotify-launcher"):
        return Program(("spotify-launcher",), own if own.is_dir() else None)
    found = shutil.which("spotify")
    if found:
        beside = Path(os.path.realpath(found)).parent
        return Program((found,), next((f for f in (beside, Path("/opt/spotify"), Path("/usr/share/spotify"), Path("/usr/lib/spotify")) if (f / "Apps").is_dir()), None))
    folder = _flatpak_folder()
    return Program(("flatpak", "run", FLATPAK), folder) if folder is not None and shutil.which("flatpak") else None


def running() -> dict[int, str]:
    """Spotify's main process, and when it began. Ending one of its helpers does nothing: it starts another."""
    out = {}
    for place in Path("/proc").iterdir():
        if not place.name.isdigit():
            continue
        try:
            if (place / "comm").read_text().strip() != "spotify" or place.stat().st_uid != os.getuid():
                continue
            said = (place / "cmdline").read_bytes()          # nothing for one that has ended and is only not cleared away
            if said and b"--type=" not in said and b"crashpad" not in said:
                out[int(place.name)] = (place / "stat").read_text().rsplit(")", 1)[1].split()[19]
        except (OSError, IndexError):                       # it is gone again
            continue
    return out


def launching() -> bool:
    """Whether what starts Spotify is still at it. It fetches a new version first where there is one."""
    for place in Path("/proc").iterdir():
        try:
            if place.name.isdigit() and (place / "comm").read_text().strip() == "spotify-launche" and place.stat().st_uid == os.getuid():
                return True
        except OSError:
            continue
    return False


def end(pids, patience: float = 3.0) -> None:
    """Close Spotify, and make sure of it. Without asking anybody on the way: this has to work while Playrax is closing."""
    left = set(pids)
    for number, until in ((signal.SIGTERM, time.monotonic() + patience), (signal.SIGKILL, time.monotonic() + patience + 1)):
        for pid in left:
            try:
                os.kill(pid, number)
            except OSError:
                pass
        while left and time.monotonic() < until:
            left &= set(running())
            time.sleep(0.05 if left else 0)
        if not left:
            return


class Setup:
    def __init__(self, api):
        self.api = api
        kept = api.storage.load("connection.json", {}) or {}
        if not kept.get("mine") or not kept.get("theirs"):
            kept = {"mine": secrets.token_urlsafe(24), "theirs": secrets.token_urlsafe(24)}
            api.storage.save("connection.json", kept)
            os.chmod(api.storage.path("connection.json"), 0o600) if api.storage.path("connection.json").exists() else None
        self.mine, self.theirs = kept["mine"], kept["theirs"]

    # ── what there is ──
    @property
    def own(self) -> Path:
        """The Spicetify that was fetched here, if one was."""
        return self.api.storage.path("spicetify", "spicetify")

    def spicetify(self) -> str:
        places = [shutil.which("spicetify"), Path.home() / ".spicetify/spicetify", Path.home() / ".local/bin/spicetify", "/opt/spicetify-cli/spicetify", self.own]
        return next((str(p) for p in places if p and os.access(p, os.X_OK) and Path(p).is_file()), "")

    @staticmethod
    def config_folder() -> Path:
        told = os.environ.get("SPICETIFY_CONFIG")
        return Path(told) if told else Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "spicetify"

    def _config(self) -> configparser.ConfigParser:
        config = configparser.ConfigParser(interpolation=None, strict=False, comment_prefixes=(";", "#"))
        try:
            config.read(self.config_folder() / "config-xpui.ini", encoding="utf-8")
        except (OSError, configparser.Error) as exc:
            self.api.log.info("Spicetify's settings could not be read: %s", exc)
        return config

    def folder(self) -> Path | None:
        """Where Spotify's files are: as Spicetify was told, or as they were found."""
        told = os.path.expandvars(os.path.expanduser(self._config().get("Setting", "spotify_path", fallback="").strip()))
        if told and (Path(told) / "Apps").is_dir():
            return Path(told)
        program = find_spotify()
        return program.folder if program is not None else None

    def script(self) -> str:
        words = (Path(__file__).parent / SCRIPT).read_text(encoding="utf-8")
        for mark, value in (("CORE", (Path(__file__).parent / "core.js").read_text(encoding="utf-8")), ("PORTS", ", ".join(map(str, PORTS))), ("MINE", self.mine), ("THEIRS", self.theirs), ("VERSION", self.api.version)):
            words = words.replace(f"/*{mark}*/", value)
        return words

    def loaded(self) -> bool:
        """Whether Spotify as it is installed now has the add-on, and this very one."""
        folder = self.folder()
        if folder is None:
            return False
        try:
            page = (folder / "Apps/xpui/index.html").read_text(encoding="utf-8", errors="replace")
            return SCRIPT in page and (folder / "Apps/xpui/extensions" / SCRIPT).read_text(encoding="utf-8") == self.script()
        except OSError:
            return False

    # ── having it done ──
    def fetch(self, progress: Progress) -> None:
        """Get Spicetify from its own releases, for somebody who has none. Only for here: nothing else on the computer sees it."""
        progress.text(tr("spotify_step_fetch"))
        kind = {"x86_64": "amd64", "aarch64": "arm64"}.get(platform.machine())
        if kind is None:
            raise StepError(tr("spotify_no_build", machine=platform.machine()))
        asset = next((a for a in get_json(RELEASES).get("assets", []) if re.fullmatch(rf"spicetify-[\d.]+-linux-{kind}\.tar\.gz", str(a.get("name")))), None)
        digest = str((asset or {}).get("digest") or "")
        if asset is None or not digest.startswith("sha256:"):
            raise StepError(tr("spotify_no_build", machine=platform.machine()))
        archive = self.api.storage.path("spicetify.tar.gz")
        download(asset["browser_download_url"], archive, progress, text=tr("spotify_step_fetch"), sha256=digest.removeprefix("sha256:"))
        unpack(archive, self.own.parent, progress)
        archive.unlink(missing_ok=True)
        self.own.chmod(0o755)

    def _run(self, progress: Progress, *args: str) -> tuple[bool, str]:
        try:
            done = subprocess.run([self.spicetify(), *args], capture_output=True, text=True, timeout=240, stdin=subprocess.DEVNULL)
        except (OSError, subprocess.SubprocessError) as exc:
            return False, str(exc)
        said = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", (done.stdout + done.stderr).replace("\r", "\n"))
        lines = [line.strip() for line in said.splitlines() if line.strip()]
        for line in lines:
            if not re.match(r"^[-\\|/] ", line):             # the little wheel that turns while it works
                progress.line(line)
        return done.returncode == 0 and not any(re.match(r"(error|fatal)\b", line, re.I) for line in lines), "\n".join(lines[-4:])

    def put_in(self, progress: Progress) -> None:
        """Have Spicetify load the add-on into Spotify. Spotify is not started by this, nor is it stopped."""
        progress.text(tr("spotify_step_put"))
        folder = self.folder()
        if folder is None:
            raise StepError(tr("spotify_once_first"))
        if not os.access(folder / "Apps", os.W_OK):
            raise StepError(tr("spotify_not_writable", command=f"sudo chmod a+wr '{folder}' && sudo chmod a+wr '{folder}/Apps' -R"))
        config = self._config()
        if not config.has_section("Setting"):
            self._run(progress, "config")                    # its settings are written the first time it is asked for them
            config = self._config()
        if not config.get("Setting", "spotify_path", fallback="").strip():
            self._run(progress, "config", "spotify_path", str(folder))
        if not config.get("Setting", "prefs_path", fallback="").strip():
            prefs = next((p for p in (Path.home() / ".config/spotify/prefs", Path.home() / f".var/app/{FLATPAK}/config/spotify/prefs") if p.is_file()), None)
            if prefs is None:
                raise StepError(tr("spotify_once_first"))
            self._run(progress, "config", "prefs_path", str(prefs))
        place = self.config_folder() / "Extensions" / SCRIPT
        place.parent.mkdir(parents=True, exist_ok=True)
        place.write_text(self.script(), encoding="utf-8")
        place.chmod(0o600)
        if SCRIPT not in [e.strip() for e in config.get("AdditionalOptions", "extensions", fallback="").split("|")]:
            self._run(progress, "config", "extensions", SCRIPT)
        # What Spicetify keeps to go back to is of one version of Spotify. After an update it has to be made anew.
        fresh = (folder / "Apps/xpui.spa").is_file()
        good, said = self._run(progress, *(("backup", "apply") if fresh else ("apply",)), "-n")
        if not self.loaded():
            good, said = self._run(progress, "restore", "backup", "apply", "-n")
        if not self.loaded():
            raise StepError(tr("spotify_not_put", said=said) if said or not good else tr("spotify_not_put", said=""))
        self.api.storage.save("connection.json", {"mine": self.mine, "theirs": self.theirs, "put": True})

    @property
    def was_put(self) -> bool:
        return bool((self.api.storage.load("connection.json", {}) or {}).get("put"))

    def take_out(self, progress: Progress) -> None:
        """The other way round: everything of Playrax's out of Spotify again, and nothing else."""
        progress.text(tr("spotify_step_out"))
        self._run(progress, "config", "extensions", f"{SCRIPT}-")
        (self.config_folder() / "Extensions" / SCRIPT).unlink(missing_ok=True)
        self._run(progress, "apply", "-n")
        folder = self.folder()
        if folder is not None:
            (folder / "Apps/xpui/extensions" / SCRIPT).unlink(missing_ok=True)
        self.api.storage.save("connection.json", {"mine": self.mine, "theirs": self.theirs})


__all__ = ["Program", "SCRIPT", "Setup", "end", "find_spotify", "launching", "running"]
