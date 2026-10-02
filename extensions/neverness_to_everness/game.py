"""Neverness to Everness: dwProton, the launcher from its own manifest, then the game.

NTE has no Linux build, and the ~90 GiB of game resources are never published
as an archive – they only ever arrive through the launcher's own patcher. What
*is* published is the launcher, and for a long time the only way to get it was
to run a Windows installer inside a prefix and click through its window. That
is what used to fail here, and it is gone.

The installer turns out to be an NSIS wrapper around a single 7-Zip file, and
the launcher it unpacks keeps itself current from a manifest on the publisher's
CDN:

    Config.ini → VersionInfoFileURL → Version.ini → AllFiles.xml

``AllFiles.xml`` is the whole launcher, file by file, each with an MD5 and a
size, and a base URL to fetch them from; every file is served on its own as
``<base>/<product version><path>.zip``. So Playrax reads that manifest and
assembles the launcher directly – no Wine while installing, no window to
click, and the version that lands is whatever is current rather than whatever
the installer we happened to hardcode was built from. The installer is kept
only as a way back in: if a region's manifest branch is ever renamed, the
installer's own ``Config.ini`` is where the new URL is written down.

The game itself still comes down through the launcher, exactly as on Windows.
That part is deliberately not reimplemented: the patcher's file list is
encrypted, and the launcher is what the account and the anti-cheat expect to
be talking to.
"""

from __future__ import annotations

import configparser
import hashlib
import io
import os
import shutil
import tarfile
import threading
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit
from xml.etree import ElementTree

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from playrax.api import paths, read_json
from playrax.api import run as gamekit
from playrax.api.run import Cancelled, Progress, StepError, format_size

BASE = paths.INSTALLED_GAMES_DIR / "neverness_to_everness"
# The launcher's own folder. Its patcher puts the game in ``Client`` beside
# itself – ``PatcherPath.json`` resolves the resource root to the launcher
# directory – so the 90 GiB lands inside this tree and uninstalling is still
# one ``rmtree``.
GAME_DIR = BASE / "game"
PROTON_DIR = BASE / "proton"
STAGE_DIR = BASE / "_staging"
PREFIX = paths.PREFIXES_DIR / "Neverness to Everness"

DWPROTON_URL = "https://dawn.wine/api/v1/repos/dawn-winery/dwproton/releases"

# Asking what the current version is should be instant. If it is not, the
# network is the problem and saying so beats sitting on a spinner.
API_TIMEOUT = 30
# A transfer may take as long as it takes, but it may not go this long without
# the server sending anything at all.
STALL_TIMEOUT = 30
# Per file, and every attempt starts over: the launcher's largest single file
# is about 18 MB compressed, so there is nothing worth resuming.
MAX_ATTEMPTS = 5
RETRY_PAUSE = 1.5
WORKERS = 8


@dataclass(frozen=True)
class Edition:
    """One region's launcher: where its manifest is, and what it is called.

    ``version_url`` and ``backup_url`` are the two hosts the launcher itself
    is configured with, read out of the ``Config.ini`` in each region's
    installer. ``installer_url`` is only the way back in when a branch moves.
    """

    name: str
    version_url: str
    backup_url: str
    launcher: str
    game_id: str
    installer_url: str
    installer_headers: dict = field(default_factory=dict)

    @property
    def host(self) -> str:
        return urlsplit(self.version_url).netloc

    @property
    def backup_host(self) -> str:
        return urlsplit(self.backup_url).netloc


# biligame's CDN serves the installer only to a request that looks like it came
# from the game's own page, and rate-limits hard once it has served one.
_BILI_HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"),
    "Referer": "https://nte.biligame.com/",
}

EDITIONS: dict[str, Edition] = {
    "Global": Edition(
        name="Global",
        version_url="https://ntecdn1.perfectworld.com/hd/publish_PC/launcher/Version.ini",
        backup_url="https://ntecdn2.perfectworld.com/hd/publish_PC/launcher/Version.ini",
        launcher="NTEGlobalLauncher.exe",
        game_id="3000001",
        installer_url="https://ntecdn2.perfectworld.com/clientRes/installer-Global/"
                      "YH_Singapore_common_setup_1.0.6.0423_20260424.exe"),
    "China": Edition(
        name="China",
        version_url="https://yhcdn1.wmupd.com/hd/publish_ob/launcher/Version.ini",
        backup_url="https://yhcdn2.wmupd.com/hd/publish_ob/launcher/Version.ini",
        launcher="NTELauncher.exe",
        game_id="1289",
        installer_url="https://yhcdn1.wmupd.com/clientRes/OBInstaller/"
                      "YH_common_setup_1.0.4.0415_20260416.exe"),
    "Bilibili": Edition(
        name="Bilibili",
        version_url="https://yhcdn1.wmupd.com/hd/publish_ob_B/launcher/Version.ini",
        backup_url="https://yhcdn2.wmupd.com/hd/publish_ob_B/launcher/Version.ini",
        launcher="NTELauncher.exe",
        game_id="1289",
        installer_url="https://pkg.biligame.com/games/NevernessToEverness_setup_bilibili/"
                      "664512/NevernessToEverness_setup_bilibili.exe",
        installer_headers=_BILI_HEADERS),
}


# ── what we know ─────────────────────────────────────────────────────────────
def _store() -> gamekit.InstalledGame:
    return gamekit.InstalledGame("neverness_to_everness", BASE)


def state() -> dict:
    return _store().state()


def save(**values) -> None:
    _store().save(**values)


def edition_name() -> str:
    name = str(state().get("edition") or "Global")
    return name if name in EDITIONS else "Global"


def edition() -> Edition:
    return EDITIONS[edition_name()]


def launcher_exe(name: str | None = None) -> Path:
    return GAME_DIR / EDITIONS[name or edition_name()].launcher


def is_installed() -> bool:
    return any((GAME_DIR / ed.launcher).exists() for ed in EDITIONS.values())


def installed_version() -> str:
    return str(state().get("launcher_version") or "")


# ── talking to the CDN ───────────────────────────────────────────────────────
def _session() -> requests.Session:
    s = requests.Session()
    # Retries are for a server that says no. One that says nothing is handled
    # by the stall timeout, and one that drops the connection by fetching the
    # file again – they are small enough that starting over costs nothing.
    retry = Retry(total=3, backoff_factor=0.5, status_forcelist=[500, 502, 503, 504],
                  allowed_methods=frozenset({"GET"}))
    adapter = HTTPAdapter(max_retries=retry, pool_connections=WORKERS * 2,
                          pool_maxsize=WORKERS * 2)
    s.mount("https://", adapter)
    s.mount("http://", adapter)
    # Perfect World's CDNs are happy with Playrax's own name; only biligame's
    # installer host insists on looking like a browser, and that asks for its
    # own headers where it is fetched.
    s.headers.update(gamekit.UA)
    return s


http = _session()

_BROKEN = (
    requests.exceptions.ChunkedEncodingError,
    requests.exceptions.ConnectionError,
    requests.exceptions.ContentDecodingError,
    requests.exceptions.ReadTimeout,
    requests.exceptions.Timeout,
    ConnectionError,
    OSError,
)


def _swap_host(url: str, host: str) -> str:
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, host, parts.path, parts.query, parts.fragment))


def _text(url: str) -> str:
    r = http.get(url, timeout=API_TIMEOUT)
    r.raise_for_status()
    return r.text


def _ini(text: str) -> configparser.RawConfigParser:
    """Read one of the launcher's ini files.

    Raw, because these are full of ``%s`` and ``%1`` – ``Domain`` and
    ``DriverMinVersion`` both – and configparser's interpolation would read
    those as substitutions it cannot make and refuse the whole file.
    """
    parser = configparser.RawConfigParser(strict=False)
    parser.optionxform = str                 # keep the keys as they are written
    parser.read_string(text)
    return parser


# ── the manifest ─────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class Release:
    """What ``Version.ini`` says is current."""
    version: str
    build: str
    file_list_url: str


@dataclass(frozen=True)
class Item:
    """One file in ``AllFiles.xml``: where it goes, and what it should be."""
    path: str                                # "/Config/Config.ini", always leading-slash
    size: int
    md5: str
    zip_size: int
    zip_md5: str

    @property
    def relative(self) -> Path:
        return Path(self.path.lstrip("/"))

    @property
    def checksum_is_possible(self) -> bool:
        """Whether this entry's own two fields can both be true at once.

        A manifest entry is a size and an MD5, and for one length there is one
        possible MD5 of nothing: an entry that says ``Size="0"`` and gives a
        checksum that is not the MD5 of an empty file has contradicted itself,
        so its checksum cannot be used to judge anything.
        ``qml/QtQuick/Controls/Styles/Flat/plugins.qmltypes`` is published that
        way, and refusing it would be refusing to install the launcher over
        somebody else's typo. Every other entry is still held to its checksum.
        """
        return not (self.size == 0 and self.md5 and self.md5 != _EMPTY_MD5)


_EMPTY_MD5 = hashlib.md5(b"").hexdigest()


def _release_from(text: str) -> Release:
    cfg = _ini(text)
    if not cfg.has_section("VERSION"):
        raise StepError("That is not a launcher Version.ini – it has no [VERSION] in it.")
    section = cfg["VERSION"]
    url = section.get("FileListURL", "")
    if not url:
        raise StepError("The launcher's Version.ini named no file list to download.")
    return Release(section.get("Version", ""), section.get("Build", ""), url)


def _version_urls(ed: Edition) -> list[str]:
    """Where to ask, in order: anything learned from the installer, then the two
    addresses the launcher ships with."""
    urls = []
    learned = state().get("version_url")
    if learned and state().get("version_url_edition") == ed.name:
        urls.append(str(learned))
    urls += [ed.version_url, ed.backup_url]
    return list(dict.fromkeys(urls))


def current_release(ed: Edition | None = None, progress: Progress | None = None,
                    *, allow_installer: bool = False) -> Release:
    """What the publisher is serving right now.

    Both of the launcher's own hosts are tried. ``allow_installer`` is the last
    resort for a branch that has been renamed: the official installer still
    says where the current one is, and what it says is kept so the next run
    asks there first.
    """
    ed = ed or edition()
    problems: list[str] = []
    for url in _version_urls(ed):
        try:
            return _release_from(_text(url))
        except Cancelled:
            raise
        except (StepError, requests.RequestException, configparser.Error) as exc:
            problems.append(f"{urlsplit(url).netloc}: {exc}")
            if progress is not None:
                progress.line(f"{urlsplit(url).netloc} did not answer – trying elsewhere.")
    if allow_installer and progress is not None:
        progress.line(f"No {ed.name} update server answered – reading the current address "
                      "out of the official installer.")
        url = manifest_url_from_installer(progress, ed)
        release = _release_from(_text(url))
        save(version_url=url, version_url_edition=ed.name)
        return release
    raise StepError(
        f"Neither of the {ed.name} launcher's update servers could be read "
        f"({'; '.join(problems)}). If this keeps happening the region's branch may have "
        "been renamed – a Repair reads the new address out of the official installer.")


def file_list(url: str) -> tuple[str, str, list[Item]]:
    """Parse ``AllFiles.xml`` into ``(base url, product version, files)``."""
    try:
        root = ElementTree.fromstring(_text(url))
    except ElementTree.ParseError as exc:
        raise StepError(f"The launcher's file list could not be read: {exc}") from exc
    node = root.find("Url")
    base = (node.get("BaseUrl") or "").rstrip("/") if node is not None else ""
    node = root.find("ProductVersion")
    product = (node.get("Version") or "") if node is not None else ""
    if not base or not product:
        raise StepError("The launcher's file list has no base URL or product version in it.")
    items: list[Item] = []
    for element in root.findall("File"):
        path = element.get("Path") or ""
        if not path:
            continue
        # A manifest is not a reason to write outside the game folder.
        if ".." in path.replace("\\", "/").split("/") or ":" in path:
            raise StepError(f"The launcher's file list points outside the game folder: {path}")
        items.append(Item(path=path if path.startswith("/") else "/" + path,
                          size=int(element.get("Size") or 0),
                          md5=(element.get("Checksum") or "").lower(),
                          zip_size=int(element.get("ZipSize") or 0),
                          zip_md5=(element.get("ZipChecksum") or "").lower()))
    if not items:
        raise StepError("The launcher's file list is empty.")
    return base, product, items


# ── progress across many small files ─────────────────────────────────────────
class Tally:
    """Bytes done out of bytes wanted, shared by every download thread."""

    def __init__(self, progress: Progress, total: int, label: str):
        self.progress = progress
        self.total = total
        self.label = label
        self.done = 0
        self._lock = threading.Lock()
        self._last = 0.0
        self._started = time.monotonic()

    def drop(self, count: int) -> None:
        """Give back bytes that turned out not to count – a file being fetched
        again has already been added once."""
        with self._lock:
            self.done = max(0, self.done - count)

    def add(self, count: int, what: str = "") -> None:
        with self._lock:
            self.done += count
            now = time.monotonic()
            if now - self._last < 0.15:
                return
            self._last = now
            done, total = self.done, self.total
        elapsed = max(0.001, time.monotonic() - self._started)
        speed = done / elapsed
        text = f"{self.label}{f' · {what}' if what else ''}"
        if speed > 0 and total > done:
            text += (f" · {speed / (1024 ** 2):.1f} MB/s · "
                     f"{_remaining((total - done) / speed)} left")
        self.progress.text(text, done, total)


def _remaining(seconds: float) -> str:
    seconds = int(seconds)
    if seconds < 90:
        return f"{seconds}s"
    if seconds < 5400:
        return f"{seconds // 60}m"
    return f"{seconds // 3600}h {(seconds % 3600) // 60}m"


def _md5_file(path: Path, progress: Progress, tally: Tally | None = None,
              what: str = "") -> str:
    digest = hashlib.md5()
    with open(path, "rb") as f:
        while True:
            progress.check()
            chunk = f.read(1 << 20)
            if not chunk:
                break
            digest.update(chunk)
            if tally is not None:
                tally.add(len(chunk), what)
    return digest.hexdigest()


def _pause(progress: Progress, seconds: float) -> None:
    """Wait, but notice a cancel while waiting."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        progress.check()
        time.sleep(0.05)


# ── building the launcher from the manifest ──────────────────────────────────
def _fetch_item(item: Item, urls: list[str], progress: Progress, tally: Tally) -> None:
    """Fetch one file, check it twice, and put it in place.

    Twice because the manifest publishes both checksums and they catch
    different things: the zip's covers the transfer, the file's covers the
    unpacking. A file that fails either is not written where the launcher
    would find it.
    """
    # The full path, not the basename: nineteen different files in here are
    # called plugins.qmltypes, and a log line naming one of them says nothing.
    name = item.path.lstrip("/")
    target = GAME_DIR / item.relative
    staged = STAGE_DIR / item.relative
    staged.parent.mkdir(parents=True, exist_ok=True)
    last: Exception | None = None
    for attempt in range(1, MAX_ATTEMPTS + 1):
        progress.check()
        url = urls[(attempt - 1) % len(urls)]
        try:
            blob = _download_zip(f"{url}{item.path}.zip", item, progress, tally, name)
            try:
                data = _unzip_one(blob, item, name, progress)
                target.parent.mkdir(parents=True, exist_ok=True)
                staged.write_bytes(data)
                os.replace(staged, target)
            except BaseException:
                tally.drop(item.zip_size)      # counted on the way down; being redone
                raise
            return
        except Cancelled:
            raise
        except (_BROKEN + (StepError, zipfile.BadZipFile,
                           requests.RequestException)) as exc:  # noqa: B014
            last = exc
            if attempt >= MAX_ATTEMPTS:
                break
            progress.line(f"{name}: {exc} – trying again "
                          f"(attempt {attempt + 1} of {MAX_ATTEMPTS}).")
            _pause(progress, RETRY_PAUSE)
    staged.unlink(missing_ok=True)
    raise StepError(f"{name} could not be downloaded after {MAX_ATTEMPTS} attempts: {last}. "
                    "Everything already fetched is kept, so starting this again carries on "
                    "from here.")


def _download_zip(url: str, item: Item, progress: Progress, tally: Tally, name: str) -> bytes:
    """The compressed file, in memory, checked against the manifest's MD5.

    In memory because the launcher is 683 files whose median is a few tens of
    kilobytes; the largest is 18 MB. Writing each one out only to read it back
    would be the slowest part of the install.
    """
    digest = hashlib.md5()
    chunks: list[bytes] = []
    counted = 0
    last = time.monotonic()
    try:
        with http.get(url, stream=True, timeout=(15, STALL_TIMEOUT)) as r:
            r.raise_for_status()
            for chunk in r.iter_content(1 << 18):
                progress.check()
                if not chunk:
                    if time.monotonic() - last > STALL_TIMEOUT:
                        raise StepError(f"stopped sending data for {STALL_TIMEOUT} seconds")
                    continue
                chunks.append(chunk)
                digest.update(chunk)
                # The tally is sized from the manifest, so a server that sends
                # more than it promised must not push the bar past the end.
                room = max(0, item.zip_size - counted)
                if room:
                    step = min(len(chunk), room)
                    counted += step
                    tally.add(step, name)
                last = time.monotonic()
        blob = b"".join(chunks)
        if item.zip_md5 and digest.hexdigest() != item.zip_md5:
            raise StepError("the download did not match its published checksum")
        if item.zip_size and len(blob) != item.zip_size:
            raise StepError(
                f"the download is {len(blob)} bytes, not the {item.zip_size} published")
    except BaseException:
        # This file is about to be fetched again, so the bytes it got through
        # are not progress; leaving them in would walk the bar past 100%.
        tally.drop(counted)
        raise
    tally.add(max(0, item.zip_size - counted), name)
    return blob


def _unzip_one(blob: bytes, item: Item, name: str, progress: Progress) -> bytes:
    """The one member inside, checked against the manifest."""
    with zipfile.ZipFile(io.BytesIO(blob)) as zf:
        members = [m for m in zf.infolist() if not m.is_dir()]
        if len(members) != 1:
            raise StepError(f"holds {len(members)} files, not one")
        data = zf.read(members[0])
    if len(data) != item.size:
        raise StepError(f"unpacks to {len(data)} bytes, not the {item.size} published")
    if not item.checksum_is_possible:
        progress.line(f"{name} is published with a checksum that cannot belong to a file of "
                      "its size; it arrived at the published length, so it is kept.")
        return data
    if item.md5 and hashlib.md5(data).hexdigest() != item.md5:
        raise StepError("did not survive unpacking (checksum mismatch)")
    return data


def _same_size(item: Item) -> bool:
    try:
        return (GAME_DIR / item.relative).stat().st_size == item.size
    except OSError:
        return False


def _already_right(item: Item, progress: Progress, tally: Tally) -> bool:
    """Whether what is on disk is already this file.

    The size is checked first because it is free, and it rules out almost
    everything that has changed; only the ones that could still be right are
    read through.
    """
    target = GAME_DIR / item.relative
    if not _same_size(item):
        return False
    if not item.md5 or not item.checksum_is_possible:
        return True
    return _md5_file(target, progress, tally, item.path.lstrip("/")) == item.md5


def free_space(path: Path) -> int:
    probe = path
    while not probe.exists() and probe.parent != probe:
        probe = probe.parent
    return shutil.disk_usage(probe).free


def sync_launcher(progress: Progress, *, repair: bool = False) -> str:
    """Bring the launcher on disk up to what the manifest says it should be.

    This is the install, the update and the repair: the only difference is how
    much of it turns out to be work. Nothing in the game folder is ever
    deleted for not being in the manifest – by the time this runs a second
    time the launcher has put the game next to itself, and the manifest has
    never heard of ninety gibibytes of it.
    """
    ed = edition()
    progress.text(f"Asking which {ed.name} launcher is current")
    release = current_release(ed, progress, allow_installer=True)
    if not repair and release.version and release.version == installed_version() \
            and is_installed():
        progress.line(f"The {ed.name} launcher {release.version} is already up to date.")
        return release.version

    base, product, items = file_list(release.file_list_url)
    hosts = [base]
    alternate = _swap_host(base, ed.backup_host)
    if alternate != base:
        hosts.append(alternate)
    urls = [f"{host}/{product}" for host in hosts]

    _tidy_old_route(progress)
    GAME_DIR.mkdir(parents=True, exist_ok=True)
    # Only the files whose size already matches get read through, so only
    # those are what the checking bar has to get through.
    present = sum(item.size for item in items if _same_size(item))
    if present:
        progress.text("Checking the files already here")
    check = Tally(progress, present, "Checking what is already here")
    todo = [item for item in items if repair or not _already_right(item, progress, check)]

    if not todo:
        progress.line(f"All {len(items)} launcher files check out.")
        save(installed=True, edition=ed.name, launcher_version=release.version,
             launcher_build=release.build)
        _UPDATE_CACHE.update({"checked": time.time(), "version": release.version})
        return release.version

    wanted = sum(item.zip_size for item in todo)
    progress.line(f"{ed.name} launcher {release.version}: {len(todo)} of {len(items)} files to "
                  f"fetch, {format_size(wanted)}.")
    room = free_space(BASE)
    needed = sum(item.size for item in todo) + wanted
    if room < needed:
        raise StepError(f"There is not enough room for the launcher: about "
                        f"{format_size(needed)} is needed in {BASE}, and {format_size(room)} "
                        "is free.")

    STAGE_DIR.mkdir(parents=True, exist_ok=True)
    tally = Tally(progress, wanted, f"{ed.name} launcher {release.version}")
    workers = max(1, min(WORKERS, len(todo)))
    try:
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="nte-dl") as pool:
            futures = [pool.submit(_fetch_item, item, urls, progress, tally) for item in todo]
            try:
                for future in as_completed(futures):
                    future.result()
            except BaseException:
                for future in futures:
                    future.cancel()
                progress.cancel.set()        # stop the threads already running
                raise
    finally:
        # A thread stopped part-way through writing leaves its half here, and
        # nothing reads this folder again: it is rebuilt next time.
        shutil.rmtree(STAGE_DIR, ignore_errors=True)

    if not launcher_exe(ed.name).exists():
        raise StepError(f"{ed.launcher} is not in {GAME_DIR} after the download. "
                        "Try Repair.")
    save(installed=True, edition=ed.name, launcher_version=release.version,
         launcher_build=release.build)
    _UPDATE_CACHE.update({"checked": time.time(), "version": release.version})
    progress.line(f"The {ed.name} launcher {release.version} is ready.")
    _say_what_comes_next(progress)
    return release.version


def _tidy_old_route(progress: Progress) -> None:
    """Clear what the installer route left in this folder.

    An installation from before this change has a umu it will never use again
    and, if the installer got as far as downloading and no further, the
    installer itself – fifty-odd megabytes of it. Only those are removed, by
    the names this extension itself used to give them; anything else in here
    is either the launcher's or the game's.
    """
    leftovers = [BASE / "umu"]
    leftovers += [BASE / Path(ed.installer_url).name for ed in EDITIONS.values()]
    freed = 0
    for path in leftovers:
        if not path.exists():
            continue
        freed += path.stat().st_size if path.is_file() else 0
        if path.is_dir():
            shutil.rmtree(path, ignore_errors=True)
        else:
            path.unlink(missing_ok=True)
    if freed:
        progress.line(f"Removed the old installer – {format_size(freed)} back.")


def _say_what_comes_next(progress: Progress) -> None:
    """How big the game is, now that the launcher is here to be asked.

    The launcher downloads the game itself, and the first anybody hears about
    ninety gibibytes should not be the disk filling up. Best-effort: not
    knowing the size is no reason to fail an install that worked.
    """
    try:
        info = game_resources()
    except Exception:                                      # noqa: BLE001
        info = {}
    size = int(info.get("size") or 0)
    if not size:
        progress.line("Press Play to open the launcher; it downloads the game itself.")
        return
    version = info.get("version") or ""
    progress.line(f"Press Play to open the launcher. It will download the game itself – "
                  f"{'version ' + version + ', ' if version else ''}{format_size(size)}.")
    room = free_space(BASE)
    if room < size:
        progress.line(f"Only {format_size(room)} is free in {BASE}, so make room before "
                      "letting the launcher start: it will stop part-way otherwise.")


# ── the way back in, if a branch is ever renamed ─────────────────────────────
def manifest_url_from_installer(progress: Progress, ed: Edition | None = None) -> str:
    """The region's current manifest URL, read out of its official installer.

    The installer is an NSIS wrapper around one 7-Zip file, and both layers
    unpack with 7-Zip on Linux – no Wine, no window. Inside is the launcher's
    ``Config.ini``, and in it the address the launcher asks for updates. So if
    a branch is renamed and the URL we ship stops answering, this is where the
    new one is written down.
    """
    ed = ed or edition()
    sz = gamekit.seven_zip()
    if sz is None:
        raise StepError("7-Zip is needed to read the official installer "
                        "(package “7zip” or “p7zip”).")
    work = STAGE_DIR / "installer"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True, exist_ok=True)
    try:
        setup = work / "setup.exe"
        progress.text(f"Fetching the {ed.name} installer to read its settings")
        with http.get(ed.installer_url, stream=True, headers=ed.installer_headers,
                      timeout=(15, STALL_TIMEOUT)) as r:
            r.raise_for_status()
            total = int(r.headers.get("Content-Length") or 0)
            done = 0
            with open(setup, "wb") as f:
                for chunk in r.iter_content(1 << 18):
                    progress.check()
                    f.write(chunk)
                    done += len(chunk)
                    progress.text(f"Reading the {ed.name} installer", done, total)
        progress.text("Unpacking the installer")
        gamekit.run([sz, "x", "-y", f"-o{work}", str(setup)], progress)
        inner = next(work.rglob("*.7z"), None)
        if inner is not None:
            gamekit.run([sz, "x", "-y", f"-o{work}", str(inner)], progress)
        config = next((p for p in work.rglob("Config.ini")), None)
        if config is None:
            raise StepError("The installer had no launcher Config.ini in it.")
        cfg = _ini(config.read_text(errors="replace"))
        url = ""
        if cfg.has_section("VERSION"):
            url = cfg["VERSION"].get("VersionInfoFileURL", "")
        if not url and cfg.has_section("UPDATE_CONFIG"):
            url = cfg["UPDATE_CONFIG"].get("BackupVersionURL", "")
        if not url:
            raise StepError("The installer's Config.ini named no update server.")
        progress.line(f"The {ed.name} installer points at {url}.")
        return url
    finally:
        shutil.rmtree(work, ignore_errors=True)


# ── what the launcher will go on to download ─────────────────────────────────
_RES_CACHE: dict = {"checked": 0.0, "info": {}}
_RES_AGE = 6 * 3600


def game_resources() -> dict:
    """Version and size of the game the launcher will fetch, if it can be read.

    The launcher's own patcher config comes down with it, and it names the
    resource CDN and branch; that branch has one small XML saying how big the
    game currently is. Worth reading so the size can be said out loud before
    ninety gibibytes start arriving.

    Asked while a page is being drawn, so the answer is kept – a line under a
    game's name may not go to the network every time it is painted – and
    best-effort throughout, because nothing here stops the launcher working.
    """
    if time.time() - _RES_CACHE["checked"] < _RES_AGE:
        return dict(_RES_CACHE["info"])
    _RES_CACHE["checked"] = time.time()
    info = _read_game_resources()
    _RES_CACHE["info"] = info
    return dict(info)


def _read_game_resources() -> dict:
    config = (GAME_DIR / "ResFilesM" / edition().game_id / "PatcherConfig" /
              "PatcherConfig.json")
    patcher = read_json(config, {}) or {}
    branch = str(patcher.get("branchName") or "")
    hosts = [str(u).rstrip("/") for u in (patcher.get("gameResUrl") or []) if u]
    if not branch or not hosts:
        return {}
    for host in hosts:
        try:
            root = ElementTree.fromstring(_text(f"{host}/{branch}/Version/Windows/config.xml"))
        except Exception:                                  # noqa: BLE001
            continue
        version = (root.findtext("ResVersion") or "").strip()
        try:
            size = int((root.findtext("ResSize") or "0").strip())
        except ValueError:
            size = 0
        return {"version": version, "size": size, "branch": branch}
    return {}


# ── is there an update ───────────────────────────────────────────────────────
_UPDATE_CACHE: dict = {"checked": 0.0, "version": ""}
_UPDATE_AGE = 3 * 3600


def launcher_update_waiting(*, force: bool = False) -> bool:
    """Whether the publisher is serving a newer launcher than the one here.

    Asked while a page is being drawn, so it answers from a kept result rather
    than going to the network every time; refreshed every few hours, or on
    demand.
    """
    installed = installed_version()
    if not installed or not is_installed():
        return False
    if not force and time.time() - _UPDATE_CACHE["checked"] < _UPDATE_AGE:
        return bool(_UPDATE_CACHE["version"]) and _UPDATE_CACHE["version"] != installed
    try:
        newest = current_release().version
    except Exception:                        # noqa: BLE001 – offline is not an update
        _UPDATE_CACHE["checked"] = time.time()
        return False
    _UPDATE_CACHE.update({"checked": time.time(), "version": newest})
    return bool(newest) and newest != installed


# ── proton ───────────────────────────────────────────────────────────────────
# dwProton is not a preference. Stock Proton does not run this game – it quits
# the moment you press Play, because its anti-cheat is what dawn.wine patches
# Wine for – so the build is part of the install rather than something picked
# from Playrax's runner list. Which build matters too: 11.0-14 carries
# GE-Proton's multi-process-launcher X11 fallback, and NTE's launcher is a
# multi-process one, Chromium embedded in Qt.
def installed_proton() -> Path | None:
    if not PROTON_DIR.is_dir():
        return None
    builds = [p for p in PROTON_DIR.iterdir() if p.is_dir() and (p / "proton").exists()]
    if not builds:
        return None
    # By version, not by name. Sorted as text, "dwproton-11.0-9" comes after
    # "dwproton-11.0-14", so the newest build would have been ignored in favour
    # of an older one for every release past the ninth.
    return max(builds, key=lambda p: gamekit.version_key(p.name))


def installed_proton_tag() -> str:
    """The build on disk, named as dawn.wine names its releases."""
    build = installed_proton()
    return build.name.removesuffix("-x86_64") if build is not None else ""


def latest_proton() -> tuple[str, str]:
    """``(tag, url)`` of the newest dwProton build dawn.wine is offering."""
    try:
        release = http.get(f"{DWPROTON_URL}/latest", timeout=API_TIMEOUT).json()
    except requests.Timeout as exc:
        raise StepError(f"dawn.wine did not answer within {API_TIMEOUT} seconds. "
                        "Check the connection and try again.") from exc
    except requests.RequestException as exc:
        raise StepError(f"dawn.wine could not be reached: {exc}") from exc
    except ValueError as exc:
        raise StepError("dawn.wine answered with something that is not JSON.") from exc
    asset = next((a for a in release.get("assets", [])
                  if "x86_64" in a["name"] and a["name"].endswith(".tar.xz")), None)
    if asset is None:
        raise StepError("No suitable dwProton build was offered by dawn.wine.")
    return str(release.get("tag_name") or ""), asset["browser_download_url"]


_PROTON_CACHE: dict = {"checked": 0.0, "tag": ""}


def proton_update_waiting(*, force: bool = False) -> bool:
    """Whether dawn.wine has a newer dwProton than the one installed.

    Worth asking, because the build is this game's whole compatibility story
    and the fixes that matter arrive in it rather than in anything here.
    """
    installed = installed_proton_tag()
    if not installed:
        return False
    if not force and time.time() - _PROTON_CACHE["checked"] < _UPDATE_AGE:
        return bool(_PROTON_CACHE["tag"]) and _PROTON_CACHE["tag"] != installed
    try:
        newest = latest_proton()[0]
    except Exception:                        # noqa: BLE001 – offline is not an update
        _PROTON_CACHE["checked"] = time.time()
        return False
    _PROTON_CACHE.update({"checked": time.time(), "tag": newest})
    return bool(newest) and newest != installed


def install_proton(progress: Progress, *, update: bool = False) -> Path:
    """The dwProton build, fetched if it is not here or if a newer one is.

    ``update`` is what makes this different from how it started: a build was
    downloaded once and then kept for good, so an installation stayed on
    whatever dwProton was current the day it was made while the fixes this
    game needs went on landing in later ones.
    """
    existing = installed_proton()
    if existing is not None and not update:
        progress.line(f"Using {existing.name}.")
        return existing
    progress.text("Asking dawn.wine for the current dwProton")
    tag, url = latest_proton()
    if existing is not None and tag == installed_proton_tag():
        progress.line(f"{existing.name} is the current dwProton.")
        return existing
    archive = PROTON_DIR / f"{tag}-x86_64.tar.xz"
    gamekit.download(url, archive, progress, f"Downloading {tag or 'dwProton'}")
    progress.text("Unpacking dwProton")
    with tarfile.open(archive, "r:xz") as tf:
        tf.extractall(PROTON_DIR, filter="data")
    archive.unlink(missing_ok=True)
    build = installed_proton()
    if build is None:
        raise StepError("The dwProton archive had no proton binary in it.")
    _remove_older_protons(build, progress)
    _PROTON_CACHE.update({"checked": time.time(), "tag": tag})
    if existing is not None and build != existing:
        progress.line(f"dwProton is now {build.name}.")
    return build


def _in_use(build: Path) -> bool:
    """Whether anything running is loaded out of this build.

    Asked because deleting one that is in use takes Wine's own libraries away
    from a launcher mid-session. The game can be open while an update runs –
    the launcher is how people start the update in the first place.
    """
    needle = str(build).encode()
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            if needle in (entry / "cmdline").read_bytes():
                return True
        except OSError:
            continue                      # it exited, or it is not ours to read
    return False


def _remove_older_protons(keep: Path, progress: Progress) -> None:
    """Builds are well over a gigabyte unpacked; keeping every one of them adds up."""
    for path in sorted(PROTON_DIR.iterdir()):
        if not path.is_dir() or path == keep or not (path / "proton").exists():
            continue
        if _in_use(path):
            progress.line(f"{path.name} is still running something – leaving it for now.")
            continue
        shutil.rmtree(path, ignore_errors=True)
        progress.line(f"Removed the old {path.name}.")


# ── the prefix ───────────────────────────────────────────────────────────────
def environment(proton: Path | None = None) -> dict:
    """What dwProton needs, and what the launcher is happier with.

    ``STEAM_COMPAT_DATA_PATH`` is the prefix: dwProton keeps the Wine prefix
    itself in ``pfx`` inside it. This is the same shape the other games here
    use, and it is a plain unix path all the way through – which is the whole
    reason the old umu route failed, since umu insists on mapping the
    executable onto a drive letter before it will run it.

    Nothing asks for Proton's native Wayland driver. As a Wayland client the
    launcher is a window the compositor is entitled to size, and a tiling one
    does: it came up 950x1008, half a screen tall and narrow, with its own
    layout squeezed into that. Through XWayland it is the 1280x720 it means to
    be. The game is a different question from the launcher and can be given
    Wayland on its own if it ever wants it.
    """
    proton = proton or installed_proton()
    steam_root = Path.home() / ".steam" / "steam"
    env = dict(os.environ)
    env.pop("PYTHONHOME", None)
    env.pop("PYTHONPATH", None)
    env.update({
        "STEAM_COMPAT_CLIENT_INSTALL_PATH": str(steam_root if steam_root.exists()
                                                else PROTON_DIR),
        "STEAM_COMPAT_DATA_PATH": str(PREFIX),
        # Not optional, however little sense a Steam id makes here: dwProton's
        # protonfixes wants one, and with nothing to read it scrapes the digits
        # out of the prefix path instead. "Neverness to Everness" has none, so
        # it comes apart on an IndexError before Wine is ever reached.
        "SteamGameId": "0",
        "SteamAppId": "0",
        "WINEDEBUG": "-all",
        "DXVK_LOG_LEVEL": "none",
    })
    if Path("/dev/ntsync").exists():
        env["PROTON_ENABLE_NTSYNC"] = "1"
    return env


def _stale_umu_prefix() -> bool:
    """Whether this prefix is one the old umu route left behind.

    umu built the Wine prefix at the top of the folder; dwProton puts it in
    ``pfx``. A folder with the old shape only ever held an install that did
    not finish, because the installer this replaces is what failed – so it is
    cleared rather than left to confuse the one being built now.
    """
    return (PREFIX / "system.reg").exists() and not (PREFIX / "pfx" / "system.reg").exists()


def create_prefix(proton: Path, progress: Progress) -> None:
    if (PREFIX / "pfx" / "system.reg").exists():
        progress.line("The Windows environment is already here.")
    else:
        if _stale_umu_prefix():
            progress.line("Clearing the half-built environment the old installer left behind.")
            shutil.rmtree(PREFIX, ignore_errors=True)
        PREFIX.mkdir(parents=True, exist_ok=True)
        gamekit.run([str(proton / "proton"), "run", "wineboot.exe", "-u"], progress,
                    env=environment(proton), text="Creating the Windows environment")
        if not (PREFIX / "pfx" / "system.reg").exists():
            raise StepError("The Windows environment was not created – see the log above.")
    settle_prefix(proton, progress)


#: Wine hands focus back to the window manager and waits to be given it again
#: the way Windows would. Compositors do not all play that game, and a Wine
#: window that never gets focus the way Wine expects stops taking keyboard
#: input – you can click a field and type into nothing. It is why the login
#: form would not accept a verification code. ``N`` makes Wine take focus
#: itself instead, and WineHQ has an open bug (57585) to make that the default
#: on Linux for exactly this reason.
FOCUS_FIX = (r"HKCU\Software\Wine\X11 Driver", "UseTakeFocus", "N")


def focus_fix_applied() -> bool:
    """Read off the prefix's own registry file, so asking costs nothing."""
    try:
        text = (PREFIX / "pfx" / "user.reg").read_text(errors="replace")
    except OSError:
        return False
    return f'"{FOCUS_FIX[1]}"="{FOCUS_FIX[2]}"' in text


def settle_prefix(proton: Path, progress: Progress) -> None:
    """The settings this launcher needs that a fresh prefix does not have.

    Applied here rather than at launch: it runs Wine, which takes a few
    seconds, and it only has to be true once per prefix. Done on every install,
    update and repair, so a prefix built before this existed gets it too.
    """
    if focus_fix_applied():
        return
    key, name, value = FOCUS_FIX
    progress.text("Letting the launcher keep keyboard focus")
    gamekit.run([str(proton / "proton"), "run", "reg.exe", "add", key,
                 "/v", name, "/t", "REG_SZ", "/d", value, "/f"], progress,
                env=environment(proton), text="Letting the launcher keep keyboard focus")
    if not focus_fix_applied():
        # Not fatal: the launcher runs either way, it is typing into it that
        # may not, and saying so beats failing an install that otherwise worked.
        progress.line(f"{name} could not be set – if the login form will not take "
                      "typing, that is the first thing to look at.")
    else:
        progress.line("The launcher will keep keyboard focus now (close it and "
                      "reopen it for this to take effect).")


# ── launching ────────────────────────────────────────────────────────────────
def launch_command() -> tuple[list[str], dict, str]:
    """What Playrax runs: the launcher, which fetches and starts the game.

    ``waitforexitandrun``, not ``run``. ``NTEGlobalLauncher.exe`` is a half-
    megabyte bootstrap: it runs the updater, starts the real launcher and
    exits within seconds. Under ``run`` that exit is the only thing Playrax
    sees, so the game was marked stopped while it was still starting up – no
    playtime, no Stop button, and a second Play on top of the first. This verb
    holds the process open until the prefix's wineserver goes, which is when
    the launcher and the game are both actually gone.
    """
    proton = installed_proton()
    exe = launcher_exe()
    if proton is None or not exe.exists():
        raise StepError("Neverness to Everness is not fully installed yet.")
    PREFIX.mkdir(parents=True, exist_ok=True)
    return ([str(proton / "proton"), "waitforexitandrun", str(exe)],
            environment(proton), str(GAME_DIR))
