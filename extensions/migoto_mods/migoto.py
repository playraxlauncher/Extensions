"""3dmigoto for the HoYoverse games, installed and set up by Playrax itself.

No launcher, no injector, no second Windows process. 3dmigoto is a wrapper
around ``d3d11.dll``: put it in the game's own folder, tell Wine to prefer a
native ``d3d11`` there, and the game loads it the way it loads any other
library. 3dmigoto then chain-loads the real ``d3d11`` – DXVK's, out of
``system32`` – and everything above it sees a normal Direct3D 11.

The only things taken from XXMI are the two releases it publishes, because
that is where the builds come from: ``XXMI-Libs-Package`` has 3dmigoto's own
DLLs, and one *model importer* per game (GIMI for Genshin Impact, SRMI for
Star Rail, and so on) carries that game's ``d3dx.ini``, ``Core`` and shader
fixes. Playrax downloads those two, checks them against the signatures their
authors publish, and does the rest.

There are two places the loader can be put, and which one a game uses is the
difference between mods that work and mods that get the game killed.

**Beside the game** is the simple one: ``d3d11.dll`` goes in the game's own
folder and the game loads it as an ordinary import. It is what a game without
an anti-cheat wants, and it is what the HoYoverse games use, where the game is
started by a launcher of its own and Playrax does not control how.

**Outside it** is what XXMI does, and it is the only thing that survives an
anti-cheat that audits the game's folder. The whole 3dmigoto tree – the DLLs,
``d3dx.ini``, ``Core``, ``ShaderFixes`` and ``Mods`` – lives in Playrax's own
folder, and the game's folder is left exactly as its installer left it. On
Windows XXMI gets the DLL into the process by injecting it after the process
starts; on Wine there is a better way, and it is Wine's documented search
order: ``ntdll``'s ``get_dll_load_path`` puts the working directory *before*
``system32`` when ``SafeDllSearchMode`` is off, so starting the game with this
folder as its working directory is enough for the loader to be found there and
nowhere else. The game's own folder – which is what the anti-cheat scans,
because that is where its executable is – never contains a thing.

3dmigoto supports this itself and always has. ``verify_intended_target`` in
``DLLMainHook.cpp`` explicitly handles being loaded from outside the game's
directory: it reads the ``d3dx.ini`` *next to itself*, takes ``[Loader]
target`` from it and compares that against the executable it landed in. Every
other path it uses – the ini, the log, ``Core``, ``ShaderFixes``, the shader
cache – is likewise resolved from its own module, not from the exe.

Either way, three things have to be true or the loader is there and does
nothing:

* ``d3dx.ini`` has to name the game as its ``[Loader] target``, or 3dmigoto
  decides it is in the wrong process and turns itself off. ``require_admin`` is
  for XXMI's injector on Windows and is commented out.
* Wine has to prefer a native ``d3d11`` and ``d3dcompiler_47``, which is a
  pair of DLL overrides in the prefix.
* Outside mode also needs ``SafeDllSearchMode`` off in that prefix, which is
  what puts the working directory ahead of ``system32`` in the search.

Nothing here touches Qt, so every call can run inside a background job.
"""

from __future__ import annotations

import base64
import logging
import re
import shutil
import subprocess
import tempfile
import time
import zipfile
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path

import requests

from playrax.api.run import Progress, StepError, unpack
from playrax.api import read_json, write_json

from . import winereg

log = logging.getLogger(__name__)

UA = {"User-Agent": "Playrax", "Accept": "application/vnd.github+json"}
API = "https://api.github.com/repos/%s/releases/latest"
VERSION_PATTERN = re.compile(r"\d+\.\d+\.\d+")
SIGNATURE_PATTERN = re.compile(
    r"^## Signature[\r\n]+- ((?:[A-Za-z0-9+/]{4})*(?:[A-Za-z0-9+/]{4}|[A-Za-z0-9+/]{3}=|"
    r"[A-Za-z0-9+/]{2}={2})$)", re.MULTILINE)

# 3dmigoto's own libraries. ``d3d11.dll`` is the wrapper the game loads;
# ``d3dcompiler_47.dll`` is Microsoft's shader compiler, which it needs to
# build what a mod brings with it and which Wine's stand-in cannot do.
LOADER_DLL = "d3d11.dll"
LIB_FILES = (LOADER_DLL, "d3dcompiler_47.dll", "3dmloader.dll")
# The importer's folders, copied in beside the game.
PACKAGE_DIRS = ("Core", "ShaderFixes")
# Everything Playrax puts in the game's folder, or 3dmigoto writes there.
GAME_FILES = (*LIB_FILES, "d3dx.ini", "d3dx_user.ini", "d3d11_log.txt", "nvapi64.dll")
GAME_DIRS = (*PACKAGE_DIRS, "ShaderCache", "ShaderFromGame")

# What Wine has to prefer for the game to load 3dmigoto at all. DXVK already
# sets ``d3d11`` to native – that is how DXVK works – but saying so makes the
# loader independent of how the prefix was put together.
WINE_OVERRIDES = {"d3d11": "native,builtin", "d3dcompiler_47": "native,builtin"}
# Wine's own switch for where the working directory sits in the DLL search
# order (ntdll's ``get_dll_load_path``). On, which is the default, the search
# is: the exe's folder, system32, the working directory, PATH – and system32
# holds DXVK's ``d3d11.dll``, so a loader kept anywhere else is never reached.
# Off, the working directory comes second, straight after the exe's folder.
# This is set only for a prefix that runs the loader from outside the game's
# folder, and such a prefix holds one game and nothing else.
SESSION_MANAGER = "System\\CurrentControlSet\\Control\\Session Manager"
SAFE_DLL_SEARCH = "SafeDllSearchMode"
# Long enough that compiling a shader cannot look like a hung GPU.
TDR_DELAY_SECONDS = 60
# ``Control\`` is not optional: without it this writes a key of its own next to
# the real one, and the real one is the only one Wine reads.
GRAPHICS_DRIVERS = "System\\CurrentControlSet\\Control\\GraphicsDrivers"
# The anti-cheat's kernel drivers. They cannot load under Wine anyway; marking
# them disabled saves the game the attempt and the error it logs about it.
ANTICHEAT_SERVICES = ("HoYoKProtect", "mhyprot2")
SERVICE_DISABLED = 4

_CHECK_INTERVAL = 6 * 3600
_SPECTRUM_KEY = (
    "MHYwEAYHKoZIzj0CAQYFK4EEACIDYgAEYac352uRGKZh6LOwK0fVDW/TpyECEfnRtUp+bP2PJPP63SWOkJ3a/d9pAnPf"
    "YezRVJ1hWjZtpRTT8HEAN/b4mWpJvqO43SAEV/1Q6vz9Rk/VvRV3jZ6B/tmqVnIeHKEb")


@dataclass(frozen=True)
class Package:
    """One published release, described the way its authors describe it."""

    name: str
    repo: str
    asset: str                   # e.g. "GIMI-PACKAGE-v%s.zip"
    public_key: str = ""


LIBS = Package("XXMI", "SpectrumQT/XXMI-Libs-Package", "XXMI-PACKAGE-v%s.zip", _SPECTRUM_KEY)

# One per game. ``exe`` is what has to end up as ``[Loader] target``, and
# ``rendering`` is the ``[Rendering]`` settings a mod for that game assumes –
# both straight out of the importer's own published configuration.
@dataclass(frozen=True)
class Importer:
    package: Package
    exe: str
    rendering: dict


IMPORTERS: dict[str, Importer] = {
    "GIMI": Importer(
        Package("GIMI", "SilentNightSound/GIMI-Package", "GIMI-PACKAGE-v%s.zip",
                "MHYwEAYHKoZIzj0CAQYFK4EEACIDYgAET5SWORxEdlJ3RXWIFiuwMX6oyZedz+DgaxtsbpWyxNQJDgIDj4uKLLJl"
                "vhRNpnkFEuQntgJKzJs0SpASBEguPOTE7VSnmp+x5uyDmsQsWzsRSAZip++a02jqR/K2j18H"),
        "GenshinImpact.exe",
        {"texture_hash": 0, "track_texture_updates": 0, "track_region_hashes": 0,
         "allow_buffer_resize": 1}),
    "SRMI": Importer(
        Package("SRMI", "SpectrumQT/SRMI-Package", "SRMI-TEST-PACKAGE-v%s.zip", _SPECTRUM_KEY),
        "StarRail.exe",
        {"texture_hash": 0, "track_texture_updates": 0, "track_region_hashes": 0,
         "track_implicit_index_buffers": 1, "allow_buffer_resize": 1}),
    "ZZMI": Importer(
        Package("ZZMI", "leotorrez/ZZMI-Package", "ZZMI-PACKAGE-v%s.zip",
                "MHYwEAYHKoZIzj0CAQYFK4EEACIDYgAEb11GjbKQS6SmRe8TcIc5VMu5Ob3moo5v2YeD+s53xEe4bVPGcToUNLu3"
                "Jgqo0OwWZ4RsNy1nR0HId6pR09HedyEMifxebsyPT3T5PH82QozEXHQlTDySklWUfGItoOdf"),
        "ZenlessZoneZero.exe",
        {"texture_hash": 0, "track_texture_updates": 0, "track_region_hashes": 0,
         "allow_buffer_resize": 1}),
    "HIMI": Importer(
        Package("HIMI", "leotorrez/HIMI-Package", "HIMI-PACKAGE-v%s.zip",
                "MHYwEAYHKoZIzj0CAQYFK4EEACIDYgAEeigvK7REsX3f/vb+RRuFkZt/6VRbykI2oQcEU3IiI3N9s6jWqKkxAE2c"
                "TC9wKXDlkeSzlHjPxgzrTrKdqwkFzROMjw5T2LixFB5BYaT633aU/cCiHDbArIJ46+GrqemG"),
        "BH3.exe",
        {"texture_hash": 0, "track_texture_updates": 0, "track_region_hashes": 0,
         "allow_buffer_resize": 1}),
    "EFMI": Importer(
        Package("EFMI", "SpectrumQT/EFMI-Package", "EFMI-PACKAGE-v%s.zip", _SPECTRUM_KEY),
        "Endfield.exe",
        {"texture_hash": 0, "track_texture_updates": 0, "track_region_hashes": 1,
         "track_implicit_index_buffers": 1, "allow_buffer_resize": 0}),
}

# The on/off settings, in the sections and with the values the importers use.
SWITCHES = {
    "calls_logging": ("Logging", "calls", 1, 0),
    "debug_logging": ("Logging", "debug", 1, 0),
    "mute_warnings": ("Logging", "show_warnings", 0, 1),
    "enable_hunting": ("Hunting", "hunting", 2, 0),
    "dump_shaders": ("Hunting", "marking_actions", "clipboard hlsl asm regex", "clipboard"),
}


# ── releases ─────────────────────────────────────────────────────────────────
@dataclass
class Release:
    version: str
    url: str
    asset: str
    signature: str = ""
    manifest_url: str = ""      # a Manifest.json published beside the package


def latest_release(pkg: Package, *, timeout: float = 30.0) -> Release:
    """The newest published build of ``pkg``."""
    try:
        data = requests.get(API % pkg.repo, headers=UA, timeout=timeout).json()
    except requests.RequestException as exc:
        raise StepError(f"{pkg.name}: its releases could not be reached ({exc}).") from exc
    if not isinstance(data, dict) or "tag_name" not in data:
        raise StepError(f"{pkg.name}: GitHub did not return a release.")
    found = VERSION_PATTERN.search(str(data.get("tag_name") or ""))
    if not found:
        raise StepError(f"{pkg.name}: no version could be read from the tag {data.get('tag_name')!r}.")
    version = found.group(0)
    wanted = pkg.asset % version
    url = manifest_url = ""
    for asset in data.get("assets") or []:
        if asset.get("name") == wanted:
            url = asset.get("browser_download_url") or ""
        elif asset.get("name") == "Manifest.json":
            manifest_url = asset.get("browser_download_url") or ""
    if not url:
        raise StepError(f"{pkg.name} {version} has no {wanted} to download.")
    match = SIGNATURE_PATTERN.search(str(data.get("body") or ""))
    return Release(version, url, wanted, match.group(1) if match else "", manifest_url)


def verify(pkg: Package, data: bytes, signature: str) -> bool:
    """Check a download against the key its authors sign their packages with.

    ``cryptography`` is not one of Playrax's requirements; without it the
    install goes ahead unchecked rather than not at all, which is the same
    position anyone installing these loaders by hand is in.
    """
    if not (signature and pkg.public_key):
        return True
    try:
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ec
    except ImportError:
        log.info("python-cryptography is not installed – %s was not signature-checked", pkg.name)
        return True
    try:
        key = serialization.load_der_public_key(base64.b64decode(pkg.public_key))
        key.verify(base64.b64decode(signature), bytearray(data), ec.ECDSA(hashes.SHA256()))
    except Exception:                                   # noqa: BLE001 – any failure is a failure
        return False
    return True


# ── loader settings ──────────────────────────────────────────────────────────
@dataclass
class Options:
    """The 3dmigoto settings worth offering, with the importers' own defaults."""

    enforce_rendering: bool = True
    mute_warnings: bool = True
    enable_hunting: bool = False
    dump_shaders: bool = False
    calls_logging: bool = False
    debug_logging: bool = False

    @classmethod
    def load(cls, data: dict | None) -> "Options":
        data = data or {}
        return cls(**{f: bool(data.get(f, getattr(cls, f))) for f in cls.__dataclass_fields__})

    def as_dict(self) -> dict:
        return {f: getattr(self, f) for f in self.__dataclass_fields__}


def windows_path(path: Path) -> str:
    """A Linux path as Wine sees it, on the Z: drive."""
    return "Z:" + str(path).replace("/", "\\")


# ── keeping the loader out of the anti-cheat's reach ─────────────────────────
def is_immutable(path: Path) -> bool:
    """Whether the file already carries the flag, so nothing has to be asked."""
    try:
        done = subprocess.run(["lsattr", "-d", str(path)], capture_output=True, text=True,
                              timeout=10)
    except (OSError, subprocess.SubprocessError):
        return False
    if done.returncode != 0:
        return False
    attributes = done.stdout.split()
    return bool(attributes) and "i" in attributes[0]


def set_immutable(path: Path, immutable: bool) -> bool:
    """Ask, once, for the one thing that keeps the anti-cheat off the loader.

    An immutable file cannot be unlinked by the user that owns it, only by
    root, which is exactly the property wanted here: the game may look all it
    likes and cannot take the loader away mid-session. Clearing the flag needs
    the same permission, so it has to come back off before an update.
    """
    if is_immutable(path) == immutable:
        return True
    if not shutil.which("chattr"):
        return False
    flag = "+i" if immutable else "-i"
    for runner in (["chattr", flag, str(path)], ["pkexec", "chattr", flag, str(path)]):
        if runner[0] == "pkexec" and not shutil.which("pkexec"):
            continue
        try:
            done = subprocess.run(runner, capture_output=True, text=True, timeout=180)
        except (OSError, subprocess.SubprocessError) as exc:
            log.debug("%s failed: %s", runner[0], exc)
            continue
        if done.returncode == 0:
            return True
        log.debug("%s %s %s: %s", runner[0], flag, path.name, done.stderr.strip())
    return False


# ── d3dx.ini ─────────────────────────────────────────────────────────────────
_SECTION = re.compile(r"^\[([^\]]+)\]\s*$")
_OPTION = re.compile(r"^([A-Za-z0-9_.$][A-Za-z0-9_.$ ]*?)\s*=(?!=)(.*)$")


class IniText:
    """``d3dx.ini``, edited one line at a time.

    The importers ship two thousand lines of documented defaults and Playrax
    changes a handful. Rewriting only those lines keeps the comments, the
    order and the line endings their authors shipped – which matters, because
    that file is also how a mod maker reads what every setting does.
    """

    def __init__(self, text: str):
        self.lines: list[str] = text.splitlines(keepends=True)
        self._eol = "\r\n" if text.count("\r\n") > text.count("\n") // 2 else "\n"

    def set(self, section: str, option: str, value) -> None:
        """Give ``option`` in ``section`` this value, adding either if missing."""
        value, wanted, name = str(value), section.lower(), option.lower()
        current, end = None, None
        for index, raw in enumerate(self.lines):
            line = raw.rstrip("\r\n")
            stripped = line.strip()
            found = _SECTION.match(stripped)
            if found:
                current = found.group(1).strip().lower()
                end = index + 1 if current == wanted else end
                continue
            if current != wanted:
                continue
            end = index + 1
            if not stripped or stripped[0] in ";#":
                continue
            found = _OPTION.match(stripped)
            if found and found.group(1).strip().lower() == name:
                indent = line[:len(line) - len(line.lstrip())]
                self.lines[index] = f"{indent}{option} = {value}{raw[len(line):] or self._eol}"
                return
        if end is None:                                 # no such section at all
            if self.lines and not self.lines[-1].endswith(("\n", "\r")):
                self.lines[-1] += self._eol
            self.lines.append(f"{self._eol}[{section}]{self._eol}")
            end = len(self.lines)
        while end > 0 and not self.lines[end - 1].strip():
            end -= 1                                    # before the blank run, not after it
        self.lines.insert(end, f"{option} = {value}{self._eol}")

    def comment_out(self, section: str, option: str) -> None:
        """Leave the line where it is, with a ``;`` in front of it."""
        wanted, name, current = section.lower(), option.lower(), None
        for index, raw in enumerate(self.lines):
            line = raw.rstrip("\r\n")
            found = _SECTION.match(line.strip())
            if found:
                current = found.group(1).strip().lower()
                continue
            if current != wanted or not line.strip() or line.lstrip()[0] in ";#":
                continue
            found = _OPTION.match(line.strip())
            if found and found.group(1).strip().lower() == name:
                self.lines[index] = f";{line}{raw[len(line):] or self._eol}"

    def text(self) -> str:
        return "".join(self.lines)


def screen_size() -> tuple[int, int] | None:
    """The primary monitor. 3dmigoto lays its overlay out against this.

    Nothing breaks without it, so every way of asking is allowed to fail and
    the last word is "leave the file's own value alone".
    """
    try:
        done = subprocess.run(["xrandr", "--current"], capture_output=True, text=True, timeout=5)
        outputs = re.findall(r"^\S+ connected( primary)? (\d+)x(\d+)\+", done.stdout, re.MULTILINE)
        outputs.sort(key=lambda found: not found[0])    # the primary one first
        if outputs:
            return int(outputs[0][1]), int(outputs[0][2])
    except (OSError, subprocess.SubprocessError, ValueError):
        pass
    try:
        for status in sorted(Path("/sys/class/drm").glob("card*/status")):
            if status.read_text().strip() != "connected":
                continue
            width, height = (status.parent / "modes").read_text().split("\n")[0].split("x", 1)
            return int(width), int(height)
    except (OSError, ValueError):
        pass
    return None


# ── one game's loader ────────────────────────────────────────────────────────
class ModLoader:
    """3dmigoto set up for one game, out of the packages its authors publish."""

    def __init__(self, importer: str, root: Path, game_dir: Path, *, outside: bool = False):
        if importer not in IMPORTERS:
            raise KeyError(f"no model importer called {importer!r}")
        self.key = importer
        self.model = IMPORTERS[importer]
        self.importer = self.model.package
        self.root = Path(root)
        self.game_dir = Path(game_dir)
        #: Keep the loader out of the game's folder entirely, the way XXMI
        #: does. For a game whose anti-cheat audits that folder this is the
        #: difference between mods working and the game being killed; it needs
        #: Playrax to control the game's working directory, so it is for games
        #: Playrax starts itself rather than through a launcher of their own.
        self.outside = bool(outside)
        self.state_file = self.root / "playrax-migoto.json"

    # ── where things are ─────────────────────────────────────────────────
    @property
    def libs_dir(self) -> Path:
        """3dmigoto's libraries, kept out of the game's folder.

        The anti-cheat deletes what it finds beside the game, so the copy that
        gets deployed is never the only one: this one is what it is restored
        from, without going back to GitHub for it.
        """
        return self.package_dir(LIBS)

    @property
    def importer_dir(self) -> Path:
        """The importer package as published: ``d3dx.ini``, ``Core``, shader fixes."""
        return self.root / self.key

    def package_dir(self, pkg: Package) -> Path:
        return self.root / "packages" / pkg.name

    def template_ini(self) -> Path:
        """The importer's own ``d3dx.ini`` – read, never written."""
        return self.importer_dir / "d3dx.ini"

    @property
    def loader_dir(self) -> Path:
        """The folder the game actually loads 3dmigoto out of.

        In outside mode this is Playrax's own – ``d3d11.dll``, the ``d3dx.ini``
        Playrax writes, ``Core``, ``ShaderFixes`` and ``Mods`` – and the game's
        folder holds none of it. Otherwise it *is* the game's folder, which is
        where the loader has always gone.
        """
        return (self.root / "loader") if self.outside else self.game_dir

    def mods_dir(self) -> Path:
        """Where mods go. 3dmigoto reads it relative to its own ``d3dx.ini``."""
        return self.loader_dir / "Mods"

    def log_file(self) -> Path:
        """3dmigoto's log, which it writes beside itself once it initialises."""
        return self.loader_dir / "d3d11_log.txt"

    def packages(self) -> tuple[Package, ...]:
        return (LIBS, self.importer)

    # ── what is here ─────────────────────────────────────────────────────
    def installed_version(self, pkg: Package) -> str:
        data = read_json(self.package_dir(pkg) / "Manifest.json", {}) or {}
        return str(data.get("version") or "")

    def version(self) -> str:
        """The model importer's version – what a mod page means by "GIMI 8.9.0"."""
        return self.installed_version(self.importer)

    def ready(self) -> bool:
        return self.template_ini().exists() and all((self.libs_dir / n).exists() for n in LIB_FILES)

    def state(self) -> dict:
        return read_json(self.state_file, {}) or {}

    def save_state(self, **values) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        write_json(self.state_file, {**self.state(), **values})

    def options(self) -> Options:
        return Options.load(self.state().get("options"))

    def set_options(self, options: Options) -> None:
        self.save_state(options=options.as_dict())

    # ── installing and updating ──────────────────────────────────────────
    def install(self, progress: Progress) -> None:
        """Fetch whatever is missing or out of date, then put it in place.

        An update is the same work – only what actually changed is downloaded.
        """
        for pkg in self.packages():
            self._install_package(pkg, progress)
        self.save_state(checked_at=time.time(), update_waiting=False)
        if (self.game_dir / self.model.exe).is_file():
            if self.outside:
                self.stage(self.model.exe, progress=progress)
            else:
                self.deploy(self.model.exe, progress=progress)
        progress.line(f"{self.key} {self.version()} is ready. Mods go in {self.mods_dir()}.")

    def _install_package(self, pkg: Package, progress: Progress) -> None:
        release = latest_release(pkg)
        if self.installed_version(pkg) == release.version and self._complete(pkg):
            progress.line(f"{pkg.name} {release.version} is already here.")
            return
        data = self._download(release.url, progress, f"Downloading {pkg.name} {release.version}")
        if not verify(pkg, data, release.signature):
            raise StepError(f"{pkg.name} {release.version} does not match the signature its authors "
                            f"published – it was not installed.")
        progress.text(f"Installing {pkg.name} {release.version}")
        target = self.libs_dir if pkg is LIBS else self.importer_dir
        _unpack_into(data, target)
        self._write_manifest(pkg, release, target)

    def _write_manifest(self, pkg: Package, release: Release, target: Path) -> None:
        """Record the version, and the per-file signatures published beside it."""
        record = self.package_dir(pkg)
        record.mkdir(parents=True, exist_ok=True)
        manifest: dict = {}
        if release.manifest_url:
            try:
                published = requests.get(release.manifest_url, headers=UA, timeout=30).json()
                if isinstance(published, dict):
                    manifest = published
            except (requests.RequestException, ValueError) as exc:
                log.warning("%s %s: its Manifest.json could not be fetched (%s)",
                            pkg.name, release.version, exc)
        shipped = target / "Manifest.json"
        if not manifest and shipped.exists():
            manifest = read_json(shipped, {}) or {}
        if record != target:
            shipped.unlink(missing_ok=True)
        manifest["version"] = release.version
        manifest.setdefault("signatures", {}).setdefault(release.asset, release.signature)
        write_json(record / "Manifest.json", manifest)

    def _complete(self, pkg: Package) -> bool:
        """Whether what is on disk is usable, not merely the right version."""
        if pkg is LIBS:
            return all((self.libs_dir / name).exists() for name in LIB_FILES)
        return self.template_ini().exists()

    @staticmethod
    def _download(url: str, progress: Progress, text: str) -> bytes:
        while True:
            progress.check()                       # waits here while paused
            buf = BytesIO()
            with requests.get(url, headers={"User-Agent": "Playrax"}, stream=True, timeout=(15, 180)) as r:
                r.raise_for_status()
                total = int(r.headers.get("Content-Length") or 0)
                done = 0
                progress.stage("download")
                for chunk in r.iter_content(1 << 18):
                    if progress.paused:
                        break                      # a server drops a line held open: it is asked for again
                    progress.check()
                    if not chunk:
                        continue
                    buf.write(chunk)
                    done += len(chunk)
                    progress.text(text, done, total)
                else:
                    return buf.getvalue()

    def update_available(self, *, max_age: float = _CHECK_INTERVAL) -> bool:
        """Whether anything has a newer build; the answer is kept between checks."""
        state = self.state()
        if time.time() - float(state.get("checked_at") or 0) < max_age:
            return bool(state.get("update_waiting"))
        waiting = False
        try:
            for pkg in self.packages():
                if latest_release(pkg).version != self.installed_version(pkg):
                    waiting = True
        except (StepError, requests.RequestException) as exc:
            log.debug("the mod loader update check did not get through: %s", exc)
            return bool(state.get("update_waiting"))
        self.save_state(checked_at=time.time(), update_waiting=waiting)
        return waiting

    def forget_update_check(self) -> None:
        self.save_state(checked_at=0, update_waiting=False)

    def remove(self) -> None:
        """Take the loader away and leave the mods, which are the player's.

        They are only at risk where the loader keeps to its own folder: there
        ``Mods`` is inside everything else this deletes.
        """
        self.remove_from_game()
        mods = self.mods_dir()
        if not (self.outside and mods.is_dir() and any(mods.iterdir())):
            shutil.rmtree(self.root, ignore_errors=True)
            return
        for folder, keep in ((self.loader_dir, mods), (self.root, self.loader_dir)):
            for path in folder.iterdir():
                if path == keep:
                    continue
                if path.is_dir() and not path.is_symlink():
                    shutil.rmtree(path, ignore_errors=True)
                else:
                    path.unlink(missing_ok=True)

    # ── getting it in place ──────────────────────────────────────────────
    def preflight(self, game_exe: str) -> None:
        """Everything that has to be true before 3dmigoto can do its job."""
        missing = [name for name in LIB_FILES if not (self.libs_dir / name).exists()]
        if missing:
            raise StepError(f"3dmigoto is incomplete ({', '.join(missing)} is missing). Install "
                            f"the mod loader again from the Mods tab.")
        if not self.template_ini().exists():
            raise StepError(f"The {self.key} package is incomplete – it has no d3dx.ini. Install "
                            f"the mod loader again from the Mods tab.")
        if not (self.game_dir / game_exe).is_file():
            raise StepError(f"{game_exe} was not found in {self.game_dir}, so there is nothing for "
                            f"the mod loader to load into.")

    def stage(self, game_exe: str, *, prefix: Path | None = None,
              progress: Progress | None = None) -> Path:
        """Put 3dmigoto in Playrax's own folder and return it, to be run from.

        The XXMI placement. Nothing goes in the game's folder, so an anti-cheat
        that audits it finds the installation its own installer left. What the
        caller does with the folder returned is start the game with it as the
        working directory, which is what puts it ahead of ``system32`` in
        Wine's DLL search and so is how the game finds this ``d3d11.dll``
        rather than DXVK's.

        Called before every start, so the game always gets the build that is
        installed now and the settings as they are set now.
        """
        self.preflight(game_exe)
        folder = self.loader_dir
        folder.mkdir(parents=True, exist_ok=True)
        self.adopt_mods()
        # An older Playrax put all of this beside the game, where the
        # anti-cheat could see it – and did, deleting the loader part-way
        # through a session. Clearing it is part of every start, not a
        # migration that runs once, because a repair or a game update can put
        # a stale copy back. Before the links, so none of them can dangle.
        self.remove_from_game()
        self.link_game_folder()
        self.mods_dir().mkdir(parents=True, exist_ok=True)
        for name in LIB_FILES:
            _copy_if_different(self.libs_dir / name, folder / name)
        for name in PACKAGE_DIRS:
            _mirror(self.importer_dir / name, folder / name)
        self._write_ini(game_exe, folder)
        if prefix is not None:
            self.prepare_prefix(Path(prefix), progress)
        if progress is not None:
            progress.line(f"3dmigoto runs from {folder}; {self.game_dir} is untouched.")
        return folder

    def link_game_folder(self) -> None:
        """Point this folder at everything in the game's, so it stands in for it.

        The game runs with this as its working directory, and a working
        directory is not only where Wine looks for a DLL – it is also what any
        relative path the game or its anti-cheat opens is resolved against. A
        link per entry makes those resolve exactly as they did when the game
        ran from its own folder, so moving the working directory changes what
        the *loader* search finds and nothing else.

        Links, not copies: the game is tens of gigabytes, they cost nothing,
        and a write through one lands in the game's own folder where the game
        expects it. Rebuilt on every start, because a game update adds and
        removes files.
        """
        folder, game = self.loader_dir, self.game_dir
        if not self.outside or not game.is_dir():
            return
        ours = set(LIB_FILES) | set(GAME_FILES) | set(GAME_DIRS) | {"Mods"}
        wanted = {p.name for p in game.iterdir()} - ours
        for link in folder.iterdir():
            # Only links are ours to remove; the loader's own files are not.
            if link.is_symlink() and link.name not in wanted:
                link.unlink(missing_ok=True)
        for name in sorted(wanted):
            target = folder / name
            if target.is_symlink():
                if target.readlink() == game / name:
                    continue
                target.unlink(missing_ok=True)
            elif target.exists():
                continue                        # something of ours by that name wins
            try:
                target.symlink_to(game / name)
            except OSError as exc:
                log.debug("%s could not be linked into the loader folder: %s", name, exc)

    def adopt_mods(self) -> None:
        """Take over mods an older Playrax left in the game's folder.

        They are the player's, they are the reason any of this is installed,
        and a new folder that silently does not have them would read as the
        mods having been deleted.
        """
        if not self.outside:
            return
        old, new = self.game_dir / "Mods", self.mods_dir()
        if not old.is_dir() or old.is_symlink() or old == new:
            return
        contents = [p for p in old.iterdir() if not p.name.startswith(".")]
        if not contents:
            return
        new.mkdir(parents=True, exist_ok=True)
        for item in contents:
            target = new / item.name
            if target.exists():
                continue                        # already moved; leave the newer one
            try:
                shutil.move(str(item), str(target))
            except OSError as exc:
                log.warning("%s could not be moved out of the game folder: %s", item.name, exc)
        log.info("%s: moved %d mod(s) out of the game folder into %s",
                 self.key, len(contents), new)

    def deploy(self, game_exe: str, *, prefix: Path | None = None,
               progress: Progress | None = None) -> None:
        """Put 3dmigoto beside the game and make the prefix load it.

        Called before every start, so the game always gets the build that is
        installed now, the settings as they are set now, and a replacement for
        anything its anti-cheat took away last time.
        """
        self.preflight(game_exe)
        self.mods_dir().mkdir(parents=True, exist_ok=True)
        self._deploy_libraries(progress)
        for name in PACKAGE_DIRS:
            _mirror(self.importer_dir / name, self.game_dir / name)
        self._write_ini(game_exe, self.game_dir)
        # 3dmigoto's own is deprecated and it removes it on sight.
        (self.game_dir / "nvapi64.dll").unlink(missing_ok=True)
        if prefix is not None:
            self.prepare_prefix(Path(prefix), progress)

    def _deploy_libraries(self, progress: Progress | None = None) -> None:
        """Copy the libraries in, past the immutable flag holding the old ones."""
        for name in LIB_FILES:
            source, target = self.libs_dir / name, self.game_dir / name
            wanted = source.read_bytes()
            if target.exists() and target.read_bytes() == wanted:
                continue
            if target.exists():
                set_immutable(target, False)
                target.unlink(missing_ok=True)
            try:
                shutil.copyfile(source, target)
            except OSError as exc:
                raise StepError(
                    f"{name} could not be put in place ({exc}). Either the game is still running, "
                    f"or the old copy is locked and clearing it was refused.") from exc
        self._protect_loader(progress)

    def _protect_loader(self, progress: Progress | None = None) -> None:
        """Make the loader immutable, for a game that keeps it in its own folder.

        Only the *beside* placement needs this, and it is a poor second best:
        it asks for root, and all it buys is a file the anti-cheat cannot
        unlink – it can still see it and object to it. Outside mode is the
        real answer and never comes here, because there is nothing of ours in
        the game's folder to protect.
        """
        target = self.game_dir / LOADER_DLL
        if not target.exists() or is_immutable(target):
            return
        if set_immutable(target, True):
            if progress is not None:
                progress.line(f"{LOADER_DLL} is protected – the game cannot delete it.")
            return
        message = (f"{LOADER_DLL} could not be made immutable, so the game's anti-cheat may "
                   f"delete it part-way through a session and take the mods with it. Install the "
                   f"mod loader again to put it back, or run: "
                   f"sudo chattr +i '{target}'")
        log.warning(message)
        if progress is not None:
            progress.line(message)

    def _write_ini(self, game_exe: str, folder: Path) -> None:
        """Write ``d3dx.ini`` into ``folder``: the importer's defaults, ours on top."""
        with open(self.template_ini(), encoding="utf-8", errors="replace", newline="") as f:
            ini = IniText(f.read())
        options = self.options()
        # Without this 3dmigoto decides it is in the wrong process and turns
        # itself off – and in outside mode it is the *only* thing that lets it
        # decide it is in the right one, because the folder it was loaded from
        # is not the folder the executable is in. It matches the tail of the
        # executable's path, so the bare name is enough.
        ini.set("Loader", "target", game_exe)
        # ``loader`` names the Windows program XXMI injects from, and
        # ``require_admin`` raises a UAC prompt for it. Neither applies here:
        # there is no injector, and Wine has no UAC to ask.
        ini.comment_out("Loader", "loader")
        ini.comment_out("Loader", "require_admin")
        size = screen_size()
        if size is not None:
            ini.set("System", "screen_width", size[0])
            ini.set("System", "screen_height", size[1])
        if options.enforce_rendering:
            for option, value in self.model.rendering.items():
                ini.set("Rendering", option, value)
        for name, (section, option, on, off) in SWITCHES.items():
            ini.set(section, option, on if getattr(options, name) else off)
        # A crash in the loader should leave something to read.
        ini.set("Logging", "crash", 1)
        ini.set("Logging", "unbuffered", 0)
        with open(folder / "d3dx.ini", "w", encoding="utf-8", newline="") as f:
            f.write(ini.text())

    def prepare_prefix(self, prefix: Path, progress: Progress | None = None) -> None:
        """What the prefix itself has to say for any of this to work."""
        changed = winereg.set_dll_overrides(prefix, WINE_OVERRIDES)
        if changed and progress is not None:
            progress.line(f"Wine will now load a native {', '.join(sorted(changed))}.")
        if self.outside:
            # Wine's own DLL search order. Off, the working directory comes
            # straight after the exe's own folder and so ahead of system32 –
            # which is the whole mechanism by which the game finds the loader
            # where Playrax keeps it instead of DXVK's d3d11 in system32.
            winereg.set_dword(prefix, SESSION_MANAGER, SAFE_DLL_SEARCH, 0)
        # Compiling a mod's shaders can hold the GPU long enough to look hung.
        winereg.set_dword(prefix, GRAPHICS_DRIVERS, "TdrDelay", TDR_DELAY_SECONDS)
        # These cannot load under Wine at all; saying so saves the attempt.
        for service in ANTICHEAT_SERVICES:
            winereg.set_dword(prefix, f"System\\CurrentControlSet\\Services\\{service}",
                              "Start", SERVICE_DISABLED)

    # ── taking it back out ───────────────────────────────────────────────
    def remove_from_game(self) -> None:
        """Leave the game's folder as the game's own installer left it.

        Two jobs. For a game that keeps the loader beside it, this is "mods
        off": everything Playrax put there goes. For a game that runs it from
        outside, this is what clears out an older Playrax's deployment – and
        it runs before every start, because a repair or a game update can put
        a stale copy back where the anti-cheat will find it.

        ``Mods`` is the player's, so it only goes if there is nothing left in
        it – in outside mode :meth:`adopt_mods` has already moved the contents
        out, so what remains is an empty folder.
        """
        for name in GAME_FILES:
            path = self.game_dir / name
            if not (path.is_symlink() or path.is_file()):
                continue
            if name in LIB_FILES and not self._is_ours(path, name):
                # A library of that name the game brought itself. Taking it
                # away would be worse than leaving mods off.
                log.info("%s: %s in the game folder is not 3dmigoto's – left alone",
                         self.key, name)
                continue
            # Only the loader was ever given the flag, and asking about the
            # rest means a subprocess per file on every single start.
            if name == LOADER_DLL and is_immutable(path):
                set_immutable(path, False)
            path.unlink(missing_ok=True)
        for name in GAME_DIRS:
            path = self.game_dir / name
            if path.is_symlink():
                path.unlink()
            elif path.is_dir():
                shutil.rmtree(path, ignore_errors=True)
        # The game's own ``Mods``, which is not necessarily this loader's: in
        # outside mode ``mods_dir`` is Playrax's, and emptying *that* here
        # would delete the folder every mod is about to be put into.
        mods = self.game_dir / "Mods"
        if mods.is_dir() and not any(mods.iterdir()):
            mods.rmdir()

    def _is_ours(self, path: Path, name: str) -> bool:
        """Whether that file beside the game is the copy Playrax put there.

        Compared against the build in :attr:`libs_dir`, which is the only
        place a deployed library is ever copied from. With nothing to compare
        against – the packages have been removed – anything by those names is
        taken to be ours, because by then nothing else is going to clear it.
        """
        source = self.libs_dir / name
        if not source.is_file():
            return True
        try:
            return path.stat().st_size == source.stat().st_size \
                and path.read_bytes() == source.read_bytes()
        except OSError:
            return True

    def in_game_folder(self) -> bool:
        return (self.game_dir / LOADER_DLL).exists()

    def injector_command(self, game_exe: str, settle: int = 0) -> str:
        """Kept for the extensions that have not been regenerated yet.

        There is no injector: the game loads 3dmigoto itself, so this puts
        everything in place and hands the game's own launch line straight back.
        """
        self.deploy(game_exe)
        return "%command%"

    # ── the mods themselves ──────────────────────────────────────────────
    def mods(self) -> list[dict]:
        """Every folder under ``Mods/`` – ``DISABLED`` in front means it is off.

        That is 3dmigoto's own rule and it does not mind what follows the
        word, so ``DISABLED_Skin``, ``DISABLED Skin`` and ``DISABLEDSkin`` –
        other mod managers write all three – are each "Skin", switched off.
        """
        folder = self.mods_dir()
        if not folder.is_dir():
            return []
        out = []
        for path in folder.iterdir():
            if not path.is_dir() or path.name.startswith("."):
                continue
            off = _DISABLED.match(path.name)
            out.append({"name": path.name[off.end():] if off else path.name,
                        "path": path, "enabled": not off})
        return sorted(out, key=lambda mod: mod["name"].lower())

    @staticmethod
    def set_enabled(mod: dict, enabled: bool) -> Path:
        path: Path = mod["path"]
        if enabled == mod["enabled"]:
            return path
        target = path.with_name(mod["name"] if enabled else f"DISABLED_{mod['name']}")
        if target.exists():
            raise FileExistsError(f"There is already a folder called {target.name}.")
        path.rename(target)
        return target

    def add(self, source: Path, progress: Progress | None = None) -> str:
        """Take in a mod: a folder, or a zip, 7z, rar or tar of one.

        A mod that is here already is updated where it is, and stays switched
        off if it was. Unpacked to one side first, so an archive that turns
        out to be broken leaves nothing half-made behind.
        """
        source, folder = Path(source), self.mods_dir()
        folder.mkdir(parents=True, exist_ok=True)
        name = source.name if source.is_dir() else _ARCHIVE_ENDING.sub("", source.name)
        target = next((m["path"] for m in self.mods() if m["name"].lower() == name.lower()),
                      folder / name)
        if source.is_dir():
            shutil.copytree(source, target, dirs_exist_ok=True)
            return name
        with tempfile.TemporaryDirectory(dir=folder, prefix=".adding-") as tmp:
            unpack(source, Path(tmp), progress)
            shutil.rmtree(Path(tmp) / "__MACOSX", ignore_errors=True)
            inside = list(Path(tmp).iterdir())
            if not inside:
                raise StepError("There is nothing in it.")
            # Most are packed inside one folder named after the mod.
            root = inside[0] if len(inside) == 1 and inside[0].is_dir() else Path(tmp)
            shutil.copytree(root, target, dirs_exist_ok=True)
        return name

    @staticmethod
    def remove_mod(mod: dict) -> None:
        shutil.rmtree(mod["path"], ignore_errors=True)


_DISABLED = re.compile(r"disabled[ _]*(?=[^ _])", re.IGNORECASE)
_ARCHIVE_ENDING = re.compile(r"(\.tar)?\.[^.]+$", re.IGNORECASE)


# ── files ────────────────────────────────────────────────────────────────────
def _copy_if_different(source: Path, target: Path) -> None:
    """Replace ``target`` only when it is not already what ``source`` holds.

    Every start puts the loader in place again, so that the game always gets
    the build that is installed now. Comparing first means an unchanged build
    is not rewritten forty megabytes at a time, and – more to the point – that
    the file is not replaced under a game that may still be running.
    """
    if not source.is_file():
        raise StepError(f"{source.name} is missing from the mod loader. Install it again "
                        f"from the Mods tab.")
    wanted = source.read_bytes()
    if target.is_file() and target.stat().st_size == len(wanted) \
            and target.read_bytes() == wanted:
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        if is_immutable(target):                # an older Playrax may have locked it
            set_immutable(target, False)
        target.unlink(missing_ok=True)
    try:
        shutil.copyfile(source, target)
    except OSError as exc:
        raise StepError(f"{target.name} could not be put in place ({exc}). The game may "
                        f"still be running.") from exc


def _mirror(source: Path, target: Path) -> None:
    """Copy ``source`` over ``target``, leaving anything extra in place.

    That is how a shader somebody dumped into ``ShaderFixes`` themselves
    survives the importer being updated.
    """
    if not source.is_dir():
        return
    for path in source.rglob("*"):
        relative = path.relative_to(source)
        if path.is_dir():
            (target / relative).mkdir(parents=True, exist_ok=True)
            continue
        destination = target / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        if destination.exists() and destination.stat().st_size == path.stat().st_size \
                and destination.read_bytes() == path.read_bytes():
            continue
        shutil.copyfile(path, destination)


def _unpack_into(data: bytes, dest: Path) -> None:
    """Unpack over ``dest``: what is in the archive is replaced, the rest stays."""
    dest.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(BytesIO(data)) as zf:
        for member in zf.namelist():
            rel = Path(member)
            if member.endswith("/") or rel.is_absolute() or ".." in rel.parts or not rel.parts:
                continue
            target = dest / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(zf.read(member))
