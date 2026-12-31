"""RecompLauncher's own releases: the program, and the screens that belong to it.

Both come from the project's page on GitHub, each checked against the sum
GitHub gives for it. The program is the AppImage they publish, unpacked once
and run from the folder: started as the one file, a helper such as
AppImageLauncher wraps itself around it and stopping it leaves it running.
The screens are the ``ui`` folder of the source of the very same version,
which is what Playrax shows, so the two can never drift apart.
"""

from __future__ import annotations

import hashlib
import os
import platform
import re
import shutil
import subprocess
import zipfile
from pathlib import Path

REPO = "elripalda/RecompLauncher"
RELEASES = f"https://api.github.com/repos/{REPO}/releases?per_page=10"
BY_TAG = f"https://api.github.com/repos/{REPO}/releases/tags/{{tag}}"
HOMEPAGE = "https://recomplauncher.com/"

#: What the machine is called in the name of a build.
ARCH = {"x86_64": "amd64", "amd64": "amd64", "aarch64": "aarch64", "arm64": "aarch64"}


class UpstreamError(Exception):
    pass


def pick(releases: list, arch: str) -> dict:
    """The newest release with a build for this machine: ``{version, tag, app, source}``.

    Every release of theirs is marked as a pre-release so far, so GitHub's
    "latest release" answers with nothing: the list is what there is.
    """
    for release in releases or []:
        if release.get("draft"):
            continue
        assets = {a.get("name", ""): a for a in release.get("assets") or []}
        app = next((a for n, a in assets.items() if n.startswith("RecompLauncher") and n.endswith(f"_{arch}.AppImage")), None)
        source = next((a for n, a in assets.items() if n.endswith("-source.zip")), None)
        if app and source:
            tag = str(release.get("tag_name") or "")
            return {"version": tag.removeprefix("v"), "tag": tag, "app": app, "source": source}
    return {}


def check_sum(path: Path, asset: dict) -> None:
    """Refuse a file that is not the one GitHub says it has."""
    kind, _, said = str(asset.get("digest") or "").partition(":")
    if kind != "sha256" or not said:
        raise UpstreamError(f"GitHub gives no sum for {asset.get('name')}, so it cannot be checked")
    found = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            found.update(block)
    if found.hexdigest() != said.lower():
        path.unlink(missing_ok=True)
        raise UpstreamError(f"{asset.get('name')} arrived damaged or changed, and was thrown away")


def unpack_program(program: Path, dest: Path) -> None:
    """What is inside the AppImage, into ``dest``. The AppImage does it itself."""
    new = dest.with_name(dest.name + ".new")
    shutil.rmtree(new, ignore_errors=True)
    new.mkdir(parents=True)
    try:
        subprocess.run([str(program), "--appimage-extract"], cwd=new, env={**os.environ, "APPIMAGELAUNCHER_DISABLE": "1"},
                       check=True, capture_output=True, timeout=600)
    except (OSError, subprocess.SubprocessError) as exc:
        raise UpstreamError(f"the AppImage could not be unpacked: {exc}") from exc
    if not (new / "squashfs-root" / "AppRun").exists():
        raise UpstreamError("the AppImage did not unpack into anything that can be run")
    shutil.rmtree(dest, ignore_errors=True)
    (new / "squashfs-root").rename(dest)
    shutil.rmtree(new, ignore_errors=True)


def unpack_screens(archive: Path, dest: Path) -> None:
    """Out of their source: the ``ui`` folder, and the two texts that plugin pages are served with."""
    new = dest.with_name(dest.name + ".new")
    shutil.rmtree(new, ignore_errors=True)
    new.mkdir(parents=True)
    with zipfile.ZipFile(archive) as zipped:
        plugins = ""
        for info in zipped.infolist():
            parts = Path(info.filename).parts
            if info.is_dir() or ".." in parts:
                continue
            if parts[-3:] == ("src-tauri", "src", "plugins.rs"):
                plugins = zipped.read(info).decode("utf-8", "replace")
                continue
            if "ui" not in parts:
                continue
            at = parts.index("ui")
            if at > 1 or at == len(parts) - 1:          # the folder at the top of the source, nothing else named ui
                continue
            target = new.joinpath(*parts[at + 1:])
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(zipped.read(info))
    if not (new / "index.html").is_file() or not (new / "app.js").is_file():
        shutil.rmtree(new, ignore_errors=True)
        raise UpstreamError("their source does not have the screens where they were; this extension needs an update")
    sdk = re.search(r'pub const SDK: &str = r#"(.*?)"#;', plugins, re.S)
    policy = re.search(r'pub const PAGE_POLICY: &str = "(.*?)";', plugins)
    (new / "_plugin_sdk.js").write_text(sdk[1] if sdk else "", encoding="utf-8")
    (new / "_plugin_policy.txt").write_text(policy[1] if policy else "default-src 'none'", encoding="utf-8")
    shutil.rmtree(dest, ignore_errors=True)
    new.rename(dest)


class Upstream:
    """What of theirs is on this computer, in one folder of the extension's own."""

    def __init__(self, folder: Path, get_json, download):
        self.folder = Path(folder)
        self.get_json, self.download = get_json, download
        self.program = self.folder / "RecompLauncher.AppImage"
        self.screens = self.folder / "ui"
        self.app = self.folder / "app"
        self.run = self.app / "AppRun"

    def settings(self) -> dict:
        """What has to be set for their program run out of its unpacked folder: where the AppImage and the folder are."""
        return {"APPIMAGE": str(self.program), "APPDIR": str(self.app), "APPIMAGELAUNCHER_DISABLE": "1"}

    def environment(self) -> dict:
        return {**os.environ, **self.settings()}

    def _stamp(self) -> str:
        try:
            return str(self.program.stat().st_mtime_ns)
        except OSError:
            return ""

    def unpacked(self) -> bool:
        return self.run.exists() and self._said("app-stamp") == self._stamp() != ""

    def unpack(self) -> None:
        """Again where the AppImage is not the one that was unpacked: it can update itself."""
        if not self.unpacked():
            unpack_program(self.program, self.app)
            self._say("app-stamp", self._stamp())

    def _said(self, name: str) -> str:
        try:
            return (self.folder / name).read_text(encoding="utf-8").strip()
        except OSError:
            return ""

    def _say(self, name: str, text: str) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        (self.folder / name).write_text(text, encoding="utf-8")

    @property
    def version(self) -> str:
        return self._said("version") if self.program.is_file() else ""

    @property
    def screens_version(self) -> str:
        return self._said("ui-version") if (self.screens / "index.html").is_file() else ""

    def have(self) -> bool:
        """Whether everything is here, so that nothing has to be downloaded."""
        return bool(self.version) and self.version == self.screens_version

    def newest(self) -> dict:
        found = pick(self.get_json(RELEASES), ARCH.get(platform.machine().lower(), ""))
        if not found:
            raise UpstreamError("RecompLauncher has no build for this computer")
        return found

    def _fetch(self, asset: dict, to: Path, text: str, progress) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        to.unlink(missing_ok=True)
        self.download(asset["browser_download_url"], to, progress, text=text)
        check_sum(to, asset)

    def _take_screens(self, release: dict, progress, text: str) -> None:
        archive = self.folder / "source.zip"
        self._fetch(release["source"], archive, text, progress)
        unpack_screens(archive, self.screens)
        archive.unlink(missing_ok=True)
        self._say("ui-version", release["version"])

    def install(self, release: dict, progress=None, text: str = "") -> None:
        """Get that release, program and screens. The old ones stay until the new ones have arrived whole."""
        new = self.folder / "download.AppImage"
        self._fetch(release["app"], new, text, progress)
        self._take_screens(release, progress, text)
        new.chmod(0o755)
        os.replace(new, self.program)
        self._say("version", release["version"])
        self.unpack()

    def follow(self, running: str, progress=None, text: str = "") -> bool:
        """The program says it is ``running`` that version (it can update itself): get the screens to match."""
        if not running or running == self.screens_version:
            return False
        found = pick([self.get_json(BY_TAG.format(tag=f"v{running}"))], ARCH.get(platform.machine().lower(), ""))
        if not found:
            return False
        self._take_screens(found, progress, text)
        self._say("version", running)
        return True
