"""Neverness to Everness – building the launcher from the publisher's manifest.

The install used to be a Windows installer run inside a prefix, which is what
failed: umu would not launch an executable given as a unix path. It is a
manifest walk now – ``Version.ini`` to ``AllFiles.xml`` to 683 individually
zipped files, each with an MD5 – so what is worth covering is that walk: that
it only fetches what is missing, that it refuses a file that arrived wrong,
that it keeps the one file the publisher's own manifest describes
contradictorily, and that it never deletes the ninety gibibytes of game the
launcher puts next to itself.

All of it runs against a local server, so none of it needs the internet.
"""

from __future__ import annotations

import hashlib
import http.server
import io
import threading
import zipfile
from pathlib import Path

import pytest

from conftest import load_extension


@pytest.fixture(scope="module")
def nte():
    return load_extension("neverness_to_everness").game


# ── a stand-in for the publisher's CDN ───────────────────────────────────────
def _zipped(name: str, data: bytes) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(name, data)
    return buffer.getvalue()


class Cdn:
    """The three things the launcher's updater asks for, and the files."""

    def __init__(self):
        self.files: dict[str, bytes] = {}       # "/path" -> uncompressed content
        self.version = "1.2.3.0404"
        self.served: list[str] = []
        self.corrupt: set[str] = set()          # paths to send back damaged
        self.bad_checksum: dict[str, str] = {}  # path -> a Checksum that is a lie

    def entries(self) -> str:
        rows = []
        for path, data in sorted(self.files.items()):
            blob = _zipped(Path(path).name, data)
            checksum = self.bad_checksum.get(path, hashlib.md5(data).hexdigest())
            rows.append(f'  <File Checksum="{checksum}" Path="{path}" Size="{len(data)}" '
                        f'ZipChecksum="{hashlib.md5(blob).hexdigest()}" '
                        f'ZipSize="{len(blob)}" />')
        return "\n".join(rows)

    def body(self, path: str, base: str) -> tuple[int, bytes]:
        self.served.append(path)
        if path.endswith("/Version.ini"):
            return 200, (f"[VERSION]\nVersion={self.version}\nBuild=abc123\n"
                         f"FileListURL={base}/{self.version}/AllFiles.xml\n"
                         "\n[UPDATEINFO]\n").encode()
        if path.endswith("/AllFiles.xml"):
            return 200, (f"<?xml version='1.0' encoding='UTF-8'?>\n<All_Files>\n"
                         f'  <ProductVersion Version="{self.version}" />\n'
                         f'  <Url BaseUrl="{base}" />\n{self.entries()}\n'
                         "</All_Files>\n").encode()
        wanted = path.split(f"/{self.version}", 1)[-1]
        if wanted.endswith(".zip"):
            inner = wanted[:-4]
            if inner in self.files:
                if inner in self.corrupt:
                    return 200, b"this is not a zip at all"
                return 200, _zipped(Path(inner).name, self.files[inner])
        return 404, b"no"


@pytest.fixture
def cdn(nte, monkeypatch, tmp_path):
    served = Cdn()

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            base = f"http://{self.headers['Host']}"
            code, payload = served.body(self.path.split("?")[0], base)
            self.send_response(code)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    httpd = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    root = f"http://127.0.0.1:{httpd.server_port}"

    # Point the Global edition at the stand-in, and the game folder at a fresh
    # one, so nothing here touches a real install.
    edition = nte.EDITIONS["Global"]
    monkeypatch.setitem(nte.EDITIONS, "Global",
                        type(edition)(name="Global",
                                      version_url=f"{root}/launcher/Version.ini",
                                      backup_url=f"{root}/launcher/Version.ini",
                                      launcher="NTEGlobalLauncher.exe",
                                      game_id="3000001",
                                      installer_url=f"{root}/setup.exe"))
    monkeypatch.setattr(nte, "GAME_DIR", tmp_path / "game")
    monkeypatch.setattr(nte, "STAGE_DIR", tmp_path / "stage")
    monkeypatch.setattr(nte, "BASE", tmp_path)
    monkeypatch.setattr(nte, "_UPDATE_CACHE", {"checked": 0.0, "version": ""})
    monkeypatch.setattr(nte, "_RES_CACHE", {"checked": 0.0, "info": {}})
    # No network for the "what will the launcher download" aside, and the
    # state kept in memory so no test can see another's.
    monkeypatch.setattr(nte, "game_resources", lambda: {})
    store: dict = {"edition": "Global"}
    monkeypatch.setattr(nte, "state", lambda: dict(store))
    monkeypatch.setattr(nte, "save", lambda **v: store.update(v))
    served.store = store

    served.files["/NTEGlobalLauncher.exe"] = b"launcher" * 100
    served.files["/Config/Config.ini"] = b"[General]\nLauncher=NTEGlobalLauncher.exe\n"
    served.files["/qml/QtQml/plugins.qmltypes"] = b"qml types"
    yield served
    httpd.shutdown()


def _progress():
    from playrax.api.run import Progress
    lines: list[str] = []
    return Progress(lambda *a: None, lines.append), lines


# ── the walk ─────────────────────────────────────────────────────────────────
def test_builds_the_launcher_from_the_manifest(nte, cdn):
    progress, _ = _progress()
    assert nte.sync_launcher(progress) == cdn.version
    for path, data in cdn.files.items():
        assert (nte.GAME_DIR / path.lstrip("/")).read_bytes() == data
    assert cdn.store["launcher_version"] == cdn.version
    assert cdn.store["installed"] is True


def test_a_second_run_fetches_nothing(nte, cdn):
    progress, _ = _progress()
    nte.sync_launcher(progress)
    # The version is what is on disk now, so this must not even ask for the
    # file list – that is the difference between starting the game and waiting
    # for a 275 MB check every time.
    assert cdn.store["launcher_version"] == cdn.version
    cdn.served.clear()
    progress, lines = _progress()
    nte.sync_launcher(progress)
    assert not any("AllFiles" in path for path in cdn.served)
    assert any("already up to date" in line for line in lines)


def test_only_the_changed_file_is_fetched(nte, cdn):
    progress, _ = _progress()
    nte.sync_launcher(progress)
    cdn.files["/Config/Config.ini"] = b"[General]\nLauncher=NTEGlobalLauncher.exe\nnew=1\n"
    cdn.version = "1.2.4.0505"
    cdn.served.clear()
    progress, lines = _progress()
    nte.sync_launcher(progress)
    fetched = [p for p in cdn.served if p.endswith(".zip")]
    assert fetched == [f"/{cdn.version}/Config/Config.ini.zip"]
    assert (nte.GAME_DIR / "Config/Config.ini").read_bytes() == cdn.files["/Config/Config.ini"]
    assert any("1 of 3 files to fetch" in line for line in lines)


def test_a_file_that_arrives_wrong_is_not_installed(nte, cdn):
    cdn.corrupt.add("/Config/Config.ini")
    progress, _ = _progress()
    with pytest.raises(nte.StepError) as caught:
        nte.sync_launcher(progress)
    assert "Config/Config.ini" in str(caught.value)
    assert not (nte.GAME_DIR / "Config/Config.ini").exists()
    # Nothing half-written is left where the launcher would load it.
    assert not list((nte.GAME_DIR).rglob("*.part"))


def test_a_lying_checksum_is_refused(nte, cdn):
    """A checksum that *could* be right and is not means a damaged file."""
    cdn.bad_checksum["/qml/QtQml/plugins.qmltypes"] = "0" * 32
    progress, _ = _progress()
    with pytest.raises(nte.StepError):
        nte.sync_launcher(progress)
    assert not (nte.GAME_DIR / "qml/QtQml/plugins.qmltypes").exists()


def test_an_impossible_checksum_is_kept(nte, cdn):
    """The publisher ships one empty file with a non-empty file's checksum.

    ``qml/QtQuick/Controls/Styles/Flat/plugins.qmltypes`` is published with
    ``Size="0"`` and a Checksum that no empty file can have. The two fields
    contradict each other rather than the download, and refusing the whole
    launcher over it would mean the game cannot be installed at all.
    """
    cdn.files["/qml/Flat/plugins.qmltypes"] = b""
    cdn.bad_checksum["/qml/Flat/plugins.qmltypes"] = "85f70fb2b5d1f801e29d07be949e6d5c"
    progress, lines = _progress()
    assert nte.sync_launcher(progress) == cdn.version
    assert (nte.GAME_DIR / "qml/Flat/plugins.qmltypes").read_bytes() == b""
    assert any("cannot belong to a file of its size" in line for line in lines)


def test_the_game_beside_the_launcher_is_left_alone(nte, cdn):
    """The launcher puts ninety gibibytes in ``Client`` and its own settings
    next to itself; none of that is in the manifest, and a sync must not touch
    it."""
    progress, _ = _progress()
    nte.sync_launcher(progress)
    pak = nte.GAME_DIR / "Client" / "WindowsNoEditor" / "HT" / "Content" / "Paks" / "a.pak"
    pak.parent.mkdir(parents=True, exist_ok=True)
    pak.write_bytes(b"game data")
    settings = nte.GAME_DIR / "UserData" / "game.ini"
    settings.parent.mkdir(parents=True, exist_ok=True)
    settings.write_bytes(b"[GENERAL]\nGameInstallPath=...\n")

    cdn.version = "1.3.0.0606"
    progress, _ = _progress()
    nte.sync_launcher(progress, repair=True)
    assert pak.read_bytes() == b"game data"
    assert settings.read_bytes() == b"[GENERAL]\nGameInstallPath=...\n"


def test_a_repair_replaces_every_file(nte, cdn):
    progress, _ = _progress()
    nte.sync_launcher(progress)
    (nte.GAME_DIR / "NTEGlobalLauncher.exe").write_bytes(b"damaged")
    cdn.served.clear()
    progress, _ = _progress()
    nte.sync_launcher(progress, repair=True)
    assert len([p for p in cdn.served if p.endswith(".zip")]) == len(cdn.files)
    assert (nte.GAME_DIR / "NTEGlobalLauncher.exe").read_bytes() == \
        cdn.files["/NTEGlobalLauncher.exe"]


def test_a_manifest_cannot_write_outside_the_game_folder(nte, cdn):
    cdn.files["/../../escaped"] = b"nope"
    progress, _ = _progress()
    with pytest.raises(nte.StepError) as caught:
        nte.sync_launcher(progress)
    assert "outside the game folder" in str(caught.value)


# ── reading the launcher's own ini files ─────────────────────────────────────
def test_config_ini_survives_its_percent_signs(nte):
    """``Domain`` and ``DriverMinVersion`` are full of ``%s`` and ``%1``.

    Read with interpolation on, configparser treats those as substitutions it
    cannot make and refuses the file – which would take the installer fallback
    with it.
    """
    cfg = nte._ini("[General]\nDomain=https://%s.pwsdk.com\n"
                   "[VERSION]\nVersionInfoFileURL=https://example.invalid/Version.ini\n")
    assert cfg["General"]["Domain"] == "https://%s.pwsdk.com"
    assert cfg["VERSION"]["VersionInfoFileURL"] == "https://example.invalid/Version.ini"


def test_every_edition_has_two_hosts_to_ask(nte):
    for name, edition in nte.EDITIONS.items():
        assert edition.version_url.endswith("/Version.ini"), name
        assert edition.backup_url.endswith("/Version.ini"), name
        assert edition.host != edition.backup_host, name
        assert edition.launcher.endswith(".exe"), name


def test_a_prefix_from_the_old_umu_route_is_recognised(nte, tmp_path, monkeypatch):
    """umu built the prefix at the top of the folder; dwProton uses ``pfx``."""
    prefix = tmp_path / "prefix"
    monkeypatch.setattr(nte, "PREFIX", prefix)
    (prefix / "drive_c").mkdir(parents=True)
    (prefix / "system.reg").write_text("WINE REGISTRY")
    assert nte._stale_umu_prefix()
    (prefix / "pfx").mkdir()
    (prefix / "pfx" / "system.reg").write_text("WINE REGISTRY")
    assert not nte._stale_umu_prefix()


@pytest.fixture
def ready_to_launch(nte, monkeypatch, tmp_path):
    proton = tmp_path / "proton" / "build"
    proton.mkdir(parents=True)
    (proton / "proton").write_text("#!/bin/sh\n")
    monkeypatch.setattr(nte, "installed_proton", lambda: proton)
    monkeypatch.setattr(nte, "GAME_DIR", tmp_path / "game")
    monkeypatch.setattr(nte, "PREFIX", tmp_path / "prefix")
    monkeypatch.setattr(nte, "PROTON_DIR", tmp_path / "proton")
    monkeypatch.setattr(nte, "state", lambda: {"edition": "Global"})
    exe = nte.GAME_DIR / "NTEGlobalLauncher.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"exe")
    return proton, exe


def test_nothing_is_launched_through_a_drive_letter(nte, ready_to_launch, tmp_path):
    """The whole reason the installer failed: umu insisted on mapping the
    executable onto ``Z:`` before running it, and refused a unix path."""
    proton, exe = ready_to_launch
    cmd, env, cwd = nte.launch_command()
    assert cmd[0] == str(proton / "proton")
    assert cmd[-1] == str(exe)
    assert not any("Z:" in part or "\\" in part for part in cmd)
    assert cwd == str(nte.GAME_DIR)
    assert env["STEAM_COMPAT_DATA_PATH"] == str(tmp_path / "prefix")


def test_the_launcher_is_waited_for_not_just_started(nte, ready_to_launch):
    """``NTEGlobalLauncher.exe`` starts the real launcher and exits in seconds.

    Under ``run`` that exit is all Playrax sees, so the game reads as stopped
    while it is still starting. ``waitforexitandrun`` holds on until the
    prefix's wineserver goes.
    """
    cmd, _, _ = nte.launch_command()
    assert "waitforexitandrun" in cmd
    assert "run" not in cmd


def test_the_launcher_is_not_handed_to_a_wayland_compositor(nte, ready_to_launch,
                                                            monkeypatch):
    """As a Wayland client the launcher gets tiled into a tall, narrow strip –
    950x1008 of half-screen with its layout squeezed into it. Through XWayland
    it is the 1280x720 it is designed around."""
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-1")
    _, env, _ = nte.launch_command()
    assert "PROTON_ENABLE_WAYLAND" not in env


def test_protonfixes_is_given_a_game_id(nte, ready_to_launch):
    """It scrapes one out of STEAM_COMPAT_DATA_PATH when nothing sets it, and
    this prefix's name has no digits in it to scrape – so dwProton dies on an
    IndexError before Wine is reached."""
    _, env, _ = nte.launch_command()
    assert env["SteamGameId"] == "0"
    assert env["SteamAppId"] == "0"


def test_this_games_prefix_is_the_case_that_breaks_protonfixes(nte):
    """Why the id above is not optional. No fixture here: this is the real
    prefix, and a digit anywhere in its name would have hidden the bug."""
    assert not any(ch.isdigit() for ch in nte.PREFIX.name)


# ── dwProton, which is this game's whole compatibility story ─────────────────
def test_the_newest_build_wins_not_the_last_one_alphabetically(nte, monkeypatch, tmp_path):
    """Sorted as text, "dwproton-11.0-9" comes after "dwproton-11.0-14", so
    every release past the ninth would have been passed over for an older
    build."""
    monkeypatch.setattr(nte, "PROTON_DIR", tmp_path / "proton")
    for name in ("dwproton-11.0-9-x86_64", "dwproton-11.0-13-x86_64",
                 "dwproton-11.0-14-x86_64"):
        build = nte.PROTON_DIR / name
        build.mkdir(parents=True)
        (build / "proton").write_text("#!/bin/sh\n")
    assert nte.installed_proton().name == "dwproton-11.0-14-x86_64"
    assert nte.installed_proton_tag() == "dwproton-11.0-14"


def test_a_newer_build_is_offered_as_an_update(nte, monkeypatch, tmp_path):
    monkeypatch.setattr(nte, "PROTON_DIR", tmp_path / "proton")
    monkeypatch.setattr(nte, "_PROTON_CACHE", {"checked": 0.0, "tag": ""})
    build = nte.PROTON_DIR / "dwproton-11.0-13-x86_64"
    build.mkdir(parents=True)
    (build / "proton").write_text("#!/bin/sh\n")

    monkeypatch.setattr(nte, "latest_proton", lambda: ("dwproton-11.0-14", "http://x/y.tar.xz"))
    assert nte.proton_update_waiting(force=True)
    monkeypatch.setattr(nte, "latest_proton", lambda: ("dwproton-11.0-13", "http://x/y.tar.xz"))
    assert not nte.proton_update_waiting(force=True)


def test_nothing_is_downloaded_when_the_build_is_already_current(nte, monkeypatch, tmp_path):
    """An update that is not one must not pull down 300 MB to find that out."""
    monkeypatch.setattr(nte, "PROTON_DIR", tmp_path / "proton")
    build = nte.PROTON_DIR / "dwproton-11.0-14-x86_64"
    build.mkdir(parents=True)
    (build / "proton").write_text("#!/bin/sh\n")
    monkeypatch.setattr(nte, "latest_proton", lambda: ("dwproton-11.0-14", "http://x/y.tar.xz"))

    def no(*a, **k):
        raise AssertionError("downloaded when it did not need to")

    monkeypatch.setattr(nte.gamekit, "download", no)
    progress, lines = _progress()
    assert nte.install_proton(progress, update=True) == build
    assert any("current dwProton" in line for line in lines)


def test_a_build_still_running_something_is_not_deleted(nte, monkeypatch, tmp_path):
    """Updating while the launcher is open is the normal case – it is how the
    update gets started – and taking Wine's libraries out from under it is
    not a tidy-up."""
    monkeypatch.setattr(nte, "PROTON_DIR", tmp_path / "proton")
    old = nte.PROTON_DIR / "dwproton-11.0-13-x86_64"
    new = nte.PROTON_DIR / "dwproton-11.0-14-x86_64"
    for build in (old, new):
        build.mkdir(parents=True)
        (build / "proton").write_text("#!/bin/sh\n")

    monkeypatch.setattr(nte, "_in_use", lambda b: b == old)
    progress, lines = _progress()
    nte._remove_older_protons(new, progress)
    assert old.exists()
    assert any("still running something" in line for line in lines)

    monkeypatch.setattr(nte, "_in_use", lambda b: False)
    progress, _ = _progress()
    nte._remove_older_protons(new, progress)
    assert not old.exists()
    assert new.exists()


def test_offline_is_not_an_update(nte, monkeypatch, tmp_path):
    monkeypatch.setattr(nte, "PROTON_DIR", tmp_path / "proton")
    monkeypatch.setattr(nte, "_PROTON_CACHE", {"checked": 0.0, "tag": ""})
    build = nte.PROTON_DIR / "dwproton-11.0-13-x86_64"
    build.mkdir(parents=True)
    (build / "proton").write_text("#!/bin/sh\n")

    def down(*a, **k):
        raise nte.requests.ConnectionError("no network")

    monkeypatch.setattr(nte, "latest_proton", down)
    assert not nte.proton_update_waiting(force=True)


# ── the prefix setting that lets the login form take typing ──────────────────
def test_the_focus_fix_is_recognised_once_it_is_there(nte, monkeypatch, tmp_path):
    monkeypatch.setattr(nte, "PREFIX", tmp_path / "prefix")
    reg = nte.PREFIX / "pfx" / "user.reg"
    reg.parent.mkdir(parents=True)
    reg.write_text("WINE REGISTRY Version 2\n\n[Software\\\\Wine\\\\Explorer] 1\n")
    assert not nte.focus_fix_applied()
    reg.write_text('WINE REGISTRY Version 2\n\n[Software\\\\Wine\\\\X11 Driver] 1\n'
                   '"UseTakeFocus"="N"\n')
    assert nte.focus_fix_applied()


def test_a_prefix_that_already_has_it_is_not_booted_again(nte, monkeypatch, tmp_path):
    """Running Wine takes seconds, and this only has to be true once."""
    monkeypatch.setattr(nte, "PREFIX", tmp_path / "prefix")
    reg = nte.PREFIX / "pfx" / "user.reg"
    reg.parent.mkdir(parents=True)
    reg.write_text('[Software\\\\Wine\\\\X11 Driver] 1\n"UseTakeFocus"="N"\n')

    def no(*a, **k):
        raise AssertionError("ran Wine when the setting was already there")

    monkeypatch.setattr(nte.gamekit, "run", no)
    progress, _ = _progress()
    nte.settle_prefix(tmp_path / "proton", progress)


def test_an_existing_prefix_still_gets_the_focus_fix(nte, monkeypatch, tmp_path):
    """The prefix people already have was built before this existed, and
    create_prefix returns early for it – so the fix has to be applied on the
    way past, not only when a prefix is made."""
    monkeypatch.setattr(nte, "PREFIX", tmp_path / "prefix")
    (nte.PREFIX / "pfx").mkdir(parents=True)
    (nte.PREFIX / "pfx" / "system.reg").write_text("WINE REGISTRY Version 2\n")
    ran: list[list[str]] = []
    monkeypatch.setattr(nte.gamekit, "run", lambda cmd, *a, **k: ran.append(cmd))
    progress, _ = _progress()
    nte.create_prefix(tmp_path / "proton", progress)
    assert any("reg.exe" in part for cmd in ran for part in cmd)
    assert any("UseTakeFocus" in part for cmd in ran for part in cmd)
