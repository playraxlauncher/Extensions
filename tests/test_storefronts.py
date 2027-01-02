"""What the stores share, and what each of them makes of its tool's answers.

The tools themselves are not run here. What they print was taken down from the
real ones, and is what these read.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

import pytest

from playrax.api import require
from playrax.api.run import Progress, StepError


@pytest.fixture(scope="session")
def stores(manager):
    return require("storefronts")


def until(qapp, asked, seconds: float = 8.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        qapp.processEvents()
        if asked():
            return True
        time.sleep(0.01)
    return bool(asked())


# ── what the tools say ───────────────────────────────────────────────────────
LEGENDARY = """[DLManager] INFO: = Progress: 0.00% (0/12), Running for 00:00:00, ETA: 00:00:00
[DLManager] INFO:  - Downloaded: 0.00 MiB, Written: 0.00 MiB
[DLManager] INFO:  - Cache usage: 11.00 MiB, active tasks: 11
[DLManager] INFO:  + Download\t- 0.00 MiB/s (raw) / 0.00 MiB/s (decompressed)
[DLManager] INFO:  + Disk\t- 0.00 MiB/s (write) / 0.00 MiB/s (read)
[DLManager] INFO: = Progress: 50.00% (6/12), Running for 00:00:01, ETA: 01:05:00
[DLManager] INFO:  + Download\t- 9.01 MiB/s (raw) / 11.00 MiB/s (decompressed)"""
GOGDL = "[PROGRESS] INFO: = Progress: 25.50 1000/4000, Running for: 00:00:01, ETA: 00:00:09"


def test_the_progress_of_a_download_is_read(stores):
    said = []
    told = Progress(report=lambda *a: said.append(a))
    read = stores.DownloadLog(told, 1000, "Willow")
    assert all(read(line) for line in LEGENDARY.splitlines())
    assert said[0] == ("Willow", 0, 1000)
    assert said[-1] == ("Willow", 500, 1000) and told.doing == "download"
    assert round(told.down / 1048576, 1) == 9.0 and told.left == 3900
    assert not read("[cli] INFO: Preparing download")
    told = Progress(report=lambda *a: said.append(a))
    read = stores.DownloadLog(told, 0, "Meadow")
    assert read(GOGDL) and said[-1] == ("Meadow", 25, 100) and told.left == 9


def _gogdl(written: float, got: float, down: float, disk: float) -> list[str]:
    """What it says each second of a game of 1000 MiB, 600 of them to be fetched."""
    return [f"[PROGRESS] INFO: = Progress: {written / 10:.02f} {int(written * 1048576)}/{1000 * 1048576}, Running for: 00:00:10, ETA: 00:00:00",
            f"[PROGRESS] INFO: = Downloaded: {got:.02f} MiB, Written: {written:.02f} MiB", f"[PROGRESS] INFO:  + Download\t- {down:.02f} MiB/s (raw) / {down:.02f} MiB/s (decompressed)",
            f"[PROGRESS] INFO:  + Disk\t- {disk:.02f} MiB/s (write) / 0.00 MiB/s (read)"]


def test_a_game_gog_writes_twice_is_not_done_half_way_through(stores):
    """Packed and then unpacked, and counted against one of the two: it stood at 100 % for the other half."""
    said = []
    told = Progress(report=lambda *a: said.append(a))
    read = stores.DownloadLog(told, 1, "Willow")
    assert read(f"(0.59, 'GB') {600 * 1048576}") and read(f"(1.18, 'GB') {1200 * 1048576}"), "how much there is, and not for the log"
    for line in _gogdl(1010, 380, 40, 90):
        assert read(line)
    assert said[-1] == ("Willow", 380 * 1048576, 600 * 1048576) and told.doing == "download"
    assert round(told.down / 1048576) == 40 and round(told.disk / 1048576) == 90 and round(told.left) == 6
    for line in _gogdl(1500, 600, 0, 120):
        read(line)
    assert said[-1] == ("Putting Willow on the disk", 0, 0), "it still works, and nobody can say how far it is"
    assert told.doing == "disk" and told.down is None and round(told.disk / 1048576) == 120


def test_a_download_that_is_all_here_says_what_still_goes_on(stores):
    said = []
    told = Progress(report=lambda *a: said.append(a))
    read = stores.DownloadLog(told, 1000, "Willow")
    read("[DLManager] INFO: = Progress: 100.00% (12/12), Running for 00:01:00, ETA: 00:00:00")
    assert said[-1] == ("Putting Willow on the disk", 0, 0)
    read("Verification progress: 30/120 (25.0%) [210.0 MiB/s]")
    assert said[-1] == ("Checking the files of Willow", 25, 100) and round(told.disk / 1048576) == 210


@pytest.mark.parametrize("text, wanted", [
    ("[Core] INFO: fine\n[cli] ERROR: Login failed!", "Login failed!"),
    ("Traceback…\n  File x\nValueError: No saved credentials\n", "ValueError: No saved credentials"),
    ("requests.exceptions.HTTPError: 404 Client Error", "requests.exceptions.HTTPError: 404 Client Error"),
    ("all is well", ""),
])
def test_what_went_wrong_is_found_in_the_output(stores, text, wanted):
    assert stores.last_error(text) == wanted


def test_a_tool_is_fetched_once_and_checked(stores, tmp_path, monkeypatch):
    import hashlib
    body, asked = b"#!/bin/sh\necho hi\n", []

    def fake(address, dest, progress=None, text="", checksum="", **_k):
        asked.append(address)
        if hashlib.sha256(body).hexdigest() != checksum:
            raise StepError("does not match")
        Path(dest).write_bytes(body)
        return Path(dest)

    monkeypatch.setitem(stores.ToolBox.ensure.__globals__, "download", fake)
    good = stores.Tool("hi", "2", {stores.machine(): ("http://x", hashlib.sha256(body).hexdigest())})
    box = stores.ToolBox(tmp_path)
    (tmp_path / "hi-1").mkdir()
    assert os.access(box.ensure(good), os.X_OK) and box.ensure(good) == box.where(good) and len(asked) == 1
    assert not (tmp_path / "hi-1").exists()                         # the one before it goes
    assert stores.ask(box.command(good)).out == "hi\n"
    bad = stores.Tool("no", "1", {stores.machine(): ("http://x", "0" * 64)})
    with pytest.raises(StepError):
        box.ensure(bad)
    assert not box.ready(bad)


# ── on the disk ──────────────────────────────────────────────────────────────
def put(path: Path, data: bytes = b"x", size: int = 0) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data + b"\0" * size)
    return path


def test_capitals_do_not_matter_and_nothing_leads_out(stores, tmp_path):
    game = put(tmp_path / "Game/Binaries/Win64/Game.exe")
    assert stores.real_path(tmp_path / "Game", "binaries\\win64\\GAME.EXE") == game
    assert stores.real_path(tmp_path / "Game", "nope.exe") is None
    assert stores.real_path(tmp_path / "Game", "../other") is None


def test_the_game_is_told_from_what_came_with_it(stores, tmp_path):
    root = tmp_path / "w"
    game = put(root / "Hollow Meadow.exe", b"MZ", 2 << 20)
    put(root / "UnityCrashHandler64.exe", b"MZ", 9 << 20)
    put(root / "unins000.exe", b"MZ", 3 << 20)
    put(root / "_CommonRedist/vcredist_x64.exe", b"MZ", 30 << 20)
    assert stores.find_windows_program(root, "Hollow Meadow") == game
    deep = put(tmp_path / "u/HM/Binaries/Win64/HM-Win64-Shipping.exe", b"MZ", 50 << 20)
    top = put(tmp_path / "u/HM.exe", b"MZ", 1000)
    assert stores.find_windows_program(tmp_path / "u", "Hollow Meadow") == top != deep
    assert stores.find_windows_program(tmp_path / "empty", "x") is None


def test_and_on_linux(stores, tmp_path):
    elf = b"\x7fELF\x02\x01\x01" + b"\0" * 9 + b"\x03\x00"
    game = put(tmp_path / "a/meadow.x86_64", elf, 4 << 20)
    put(tmp_path / "a/meadow.x86", elf, 4 << 20)
    put(tmp_path / "a/lib/libsteam_api.so", elf, 1 << 20)
    put(tmp_path / "a/UnityPlayer.so", elf, 40 << 20)
    assert stores.find_linux_program(tmp_path / "a", "Meadow") == game
    start = put(tmp_path / "b/start.sh", b"#!/bin/sh\nexec ./x\n")
    put(tmp_path / "b/data/meadow", elf, 1 << 20)
    assert stores.find_linux_program(tmp_path / "b", "Other Name") == start


def test_only_a_games_own_folder_is_deleted(stores, tmp_path):
    games = tmp_path / "Games/Store"
    one, two = games / "One", games / "Two"
    for folder in (one, two / "inside"):
        folder.mkdir(parents=True)
    assert stores.may_delete(one, [two], [games])
    assert not stores.may_delete(games, [], [games])
    assert not stores.may_delete(two, [two / "inside"], [])          # another game lives in it
    assert not stores.may_delete(Path.home(), [], []) and not stores.may_delete(Path("/"), [], [])
    (tmp_path / "link").symlink_to(one)
    assert not stores.may_delete(tmp_path / "link", [], [])


def test_a_game_is_moved_whole(stores, tmp_path, monkeypatch):
    here = tmp_path / "a/Game"
    put(here / "bin/run", b"#!").chmod(0o755)
    (here / "empty").mkdir()
    (here / "link").symlink_to("bin/run")
    monkeypatch.setattr(Path, "rename", lambda *_a: (_ for _ in ()).throw(OSError("another disk")))
    stores.move_folder(here, tmp_path / "b/Game", Progress())
    there = tmp_path / "b/Game"
    assert os.access(there / "bin/run", os.X_OK) and (there / "empty").is_dir() and os.readlink(there / "link") == "bin/run"
    assert not here.exists()
    put(tmp_path / "c/Game/x")
    with pytest.raises(StepError):
        stores.move_folder(there, tmp_path / "c/Game", Progress())
    assert there.is_dir()


# ── signing in ───────────────────────────────────────────────────────────────
def test_what_is_pasted_is_understood(stores, manager, qapp):
    epic = manager.extensions["epic_games"].instance
    window = stores.SignIn(epic.api, epic.sign_in_page())
    try:
        assert window.code_in(" https://localhost/launcher/authorized?code=abc123 ") == "abc123"
        code = "0123456789abcdef0123456789abcdef"
        assert window.code_in('{"redirectUrl":"https://localhost/launcher/authorized?code=%s","authorizationCode":"%s","sid":null}' % (code, code)) == code
        assert window.code_in(f'redirectUrl\t"https://localhost/x"\nauthorizationCode\t"{code}"\nsid\tnull') == code       # as Firefox lays it out
        assert window.code_in('{"redirectUrl":"https://localhost/launcher/authorized","authorizationCode":null}') == ""
        # Epic wants to know which program is asking, or shows an error where the code should be.
        from urllib.parse import parse_qs, urlsplit
        way_on = parse_qs(urlsplit(epic.sign_in_page().address).query)["redirectUrl"][0]
        assert parse_qs(urlsplit(way_on).query) == {"clientId": ["34a02cf8f4414e29b15921876da36f9a"], "responseType": ["code"]}
        assert window.code_in("0123456789abcdef") == "0123456789abcdef"
        assert window.code_in("https://www.epicgames.com/id/login") == "" and window.code_in("two words") == ""
    finally:
        window.close()
    gog = manager.extensions["gog"].instance
    assert gog.code_from("https://embed.gog.com/on_login_success?origin=client&code=q1") == "q1"
    assert gog.code_from("https://auth.gog.com/auth?code=q1") == ""


# ── Epic ─────────────────────────────────────────────────────────────────────
def epic_entry(**about) -> dict:
    return {"app_name": "Willow", "app_title": "Willow", "asset_infos": {"Windows": {"build_version": "1.0"}},
            "metadata": {"description": "Willow", "longDescription": "A game.", "developer": "Nobody",
                         "categories": [{"path": "games"}], "keyImages": [{"type": "DieselGameBoxTall", "url": "http://t"}], **about},
            "dlcs": [{"app_name": "D", "app_title": "More", "asset_infos": {"Windows": {"build_version": "1"}}}, {"app_name": "E", "app_title": "In it", "asset_infos": {}}]}


def test_epics_list(manager):
    epic = manager.extensions["epic_games"].instance
    game = epic.read_game(epic_entry())
    assert (game.id, game.installable, game.art, game.metadata["description"]) == ("Willow", True, {"cover": "http://t"}, "A game.")
    assert game.data["dlcs"] == [["D", "More"]]
    assert epic.read_game(epic_entry(categories=[{"path": "plugins"}])) is None
    assert not epic.read_game(epic_entry(customAttributes={"ThirdPartyManagedApp": {"value": "Origin"}})).installable
    assert not epic.read_game({**epic_entry(), "asset_infos": {}}).installable


def test_epics_command(manager, stores, tmp_path, monkeypatch):
    epic = manager.extensions["epic_games"].instance
    put(tmp_path / "Binaries/Willow.exe")
    said = {"game_parameters": ["-windowed", '"-title=Two Words"'], "game_executable": "Binaries/willow.exe",
            "game_directory": str(tmp_path), "egl_parameters": ["-AUTH_PASSWORD=t"], "user_parameters": [],
            "working_directory": str(tmp_path / "binaries"), "environment": {"A": "1", "WINEPREFIX": "/x"}}
    asked = []

    def answer(*args, **_k):
        asked.append(args)
        if "--offline" not in args:
            raise StepError("no network")
        return said
    monkeypatch.setattr(epic, "_json", answer)
    start = epic.start_of(epic.read_game(epic_entry()), {"path": str(tmp_path)})
    assert start.exe == str(tmp_path / "Binaries/Willow.exe") and start.cwd == str(tmp_path / "Binaries")
    assert start.args == ["-windowed", "-title=Two Words", "-AUTH_PASSWORD=t"] and start.env == {"A": "1"}
    assert len(asked) == 2                                           # with Epic first, and then without


@pytest.fixture
def heroic(manager, tmp_path, monkeypatch):
    """Heroic with one game of Epic's in it, an older one than there is, and Playrax with the same account."""
    epic = manager.extensions["epic_games"].instance
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    folder = tmp_path / "config/heroic/legendaryConfig/legendary"
    game = put(tmp_path / "games/willow/Willow.exe").parent
    put(folder / "manifests/Willow_Windows_1.0+a.manifest", b"the files of 1.0")
    put(folder / "installed.json", json.dumps({
        "Willow": {"install_path": str(game), "platform": "Windows", "version": "1.0+a", "needs_verification": False, "install_tags": ["", "chunk0"]},
        "D": {"install_path": str(game), "platform": "Windows", "version": "1", "is_dlc": True}}).encode())
    before = {name: json.loads(json.dumps(getattr(epic, name).peek())) for name in ("library", "records")}
    with epic.library.edit() as data:
        data.update({"account": "somebody", "games": {"Willow": {"id": "Willow", "title": "Willow™"}}, "updates": []})
    yield epic, game
    for name, was in before.items():
        with getattr(epic, name).edit() as data:
            data.clear()
            data.update(was)
    epic._adding.clear()
    for name in ("installed.json", "config.ini", "metadata/Willow.json"):
        (epic.home_dir / name).unlink(missing_ok=True)


def test_a_copy_from_heroic_keeps_the_version_it_has(heroic):
    """Legendary takes any copy for the newest. The game was then never updated, and refused when it went online."""
    epic, game = heroic
    put(epic.home_dir / "installed.json", json.dumps({"Willow": {"install_path": str(game), "version": "2.0", "needs_verification": True, "base_urls": ["x"]}}).encode())
    put(epic.home_dir / "metadata/Willow.json", json.dumps({"asset_infos": {"Windows": {"build_version": "2.0"}}}).encode())
    epic.remember("Willow", {"path": str(game), "version": "2.0", "imported": True})
    assert epic.fetch_updates({"Willow": epic.record("Willow")}) == {"Willow"}
    entry = epic.on_disk()["Willow"]
    assert (entry["version"], entry["needs_verification"], entry["base_urls"]) == ("1.0+a", False, ["x"])
    assert (epic.home_dir / "manifests/Willow_Windows_1.0+a.manifest").read_bytes() == b"the files of 1.0"
    assert "install_tags = ,chunk0" in (epic.home_dir / "config.ini").read_text()
    assert epic.record("Willow")["version"] == "1.0+a"


def test_a_copy_nobody_knows_the_version_of_is_looked_through(heroic, tmp_path):
    epic, _game = heroic
    put(epic.home_dir / "installed.json", json.dumps({"Willow": {"install_path": str(tmp_path / "elsewhere"), "version": "2.0", "needs_verification": True}}).encode())
    assert epic.fetch_updates({"Willow": {}}) == {"Willow"} and epic.on_disk()["Willow"]["version"] == "2.0"
    assert epic.fetch_updates({}) == set()


def test_the_games_of_another_launcher_are_named(heroic, manager, qapp, monkeypatch):
    from PySide6.QtWidgets import QLabel, QPushButton
    epic, game = heroic
    assert epic.found_elsewhere() == {"Willow": {"path": str(game), "platform": "windows", "by": "Heroic", "title": "Willow™"}}
    page = epic._account_page(None)
    words = [w.text() for w in page.others.findChildren(QLabel)]
    assert "Willow™" in words and any(w.startswith("Heroic") and str(game) in w for w in words)
    started = []
    monkeypatch.setattr(epic.api.jobs, "start", lambda there, title, steps, **more: started.append((there, more)) or True)
    add = next(b for b in page.others.findChildren(QPushButton) if b.text() == "Add")
    add.click()
    qapp.processEvents()
    assert len(started) == 1 and epic.adding("Willow")
    assert any(b.text() == "Adding…" and not b.isEnabled() for b in page.others.findChildren(QPushButton))
    monkeypatch.setitem(type(epic).take_over.__globals__, "alert", lambda *a, **k: None)
    started[0][1]["on_error"]("it went wrong")
    assert not epic.adding("Willow")
    page.deleteLater()
    epic._page = None


def test_a_game_of_another_launcher_keeps_its_saves_and_can_be_moved(heroic, manager, tmp_path, monkeypatch):
    epic, game = heroic
    (tmp_path / "pre/pfx/drive_c").mkdir(parents=True)
    monkeypatch.setitem(type(epic).found_elsewhere.__globals__, "heroic_game", lambda key: {"prefix": str(tmp_path / "pre"), "seconds": 60, "last": 5.0})
    one, = epic.to_import()
    assert (one["key"], one["by"], one["prefix"], one["seconds"]) == ("Willow", "Heroic", str(tmp_path / "pre"), 60)
    assert any(i.value.take == epic.take_over for i in manager.registry.get("importers"))
    jobs, moved = [], []
    monkeypatch.setattr(epic.api.jobs, "start", lambda _there, _title, steps, **more: jobs.append((steps, more)) or True)
    monkeypatch.setattr(epic, "move", lambda key, folder: moved.append((key, folder)) or True)
    for name, what in (("ensure_tools", None), ("do_set_up", None), ("adopt", {"path": str(game), "version": "1"}), ("fetch_updates", set())):
        monkeypatch.setattr(epic, name, lambda *_a, what=what: what)
    assert epic.take_over("Willow", game, into=tmp_path / "Drive", prefix=one["prefix"]) and epic.to_import() == []
    jobs[0][0][0].run(Progress())
    jobs[0][1]["on_success"]()
    assert epic.compat_dir(epic.game("Willow")) == tmp_path / "pre" and moved == [("Willow", tmp_path / "Drive")]
    with epic.chosen.edit() as data:
        data.clear()


def test_no_anti_cheat_is_installed_in_a_prefix(stores, tmp_path, monkeypatch):
    """Its window is black, and may never go away. Everything else a game asks for still is."""
    ran, said = [], []
    known = stores.Box.run.__globals__
    monkeypatch.setitem(known, "prefix_command", lambda runner, folder, exe, args: ([exe, *args], {}))
    monkeypatch.setitem(known, "run", lambda cmd, *a, **k: ran.append(cmd))
    monkeypatch.setitem(known, "wait_prefix", lambda *a, **k: None)
    box = stores.Box(None, tmp_path, Progress(log_line=said.append))
    assert box.run("/g/Binaries/EasyAntiCheat/EasyAntiCheat_EOS_Setup.exe", "install", "1") and box.run("Install_BattlEye.bat")
    assert not ran and "EasyAntiCheat_EOS_Setup.exe" in said[0]
    assert box.run("/g/redist/vc_redist.x64.exe", "/q") and ran == [["/g/redist/vc_redist.x64.exe", "/q"]]


def test_a_protected_game_is_started_through_its_protection(stores, tmp_path):
    put(tmp_path / "Tower.exe", size=1 << 20)
    put(tmp_path / "start_protected_game.exe")
    put(tmp_path / "EasyAntiCheat/EasyAntiCheat_EOS_Setup.exe")
    assert stores.find_windows_program(tmp_path, "Tower").name == "start_protected_game.exe"


def test_what_an_anti_cheat_means_is_said_before_the_download(stores, monkeypatch):
    about = stores.InstallDialog.ask.__globals__["about_anticheat"]
    core = about.__globals__["anticheat"]
    known = {"Rocket League": core.Standing("Rocket League", "Supported", ("Easy Anti-Cheat",)), "Tower": core.Standing("Tower", "Denied", ("BattlEye",)),
             "Hill": core.Standing("Hill", "Broken", ("Vanguard",)), "Plain": core.Standing("Plain", "Broken")}
    monkeypatch.setattr(core, "standing", lambda name, _id="": known.get(name))
    monkeypatch.setattr(core, "wants_v2", lambda name: name == "Fortnite")
    monkeypatch.setattr(core, "checks", lambda: {"tpm": False})
    assert about("Rocket League") == about("Plain") == about("Unknown") == ""
    assert "BattlEye" in about("Tower") and "Vanguard" in about("Hill") and about("Tower") != about("Hill")
    assert "EasyAntiCheat for Linux v2" in about("Fortnite")
    monkeypatch.setattr(core, "checks", lambda: {"tpm": True})
    assert about("Fortnite") == ""


# ── GOG ──────────────────────────────────────────────────────────────────────
TASKS = {"gameId": "1", "playTasks": [
    {"name": "Settings", "path": "tools\\Config.exe", "type": "FileTask"},
    {"name": "Meadow", "isPrimary": True, "path": "BIN\\Meadow.exe", "workingDir": "data", "arguments": '-fast "-name=A B"', "type": "FileTask"},
    {"name": "Manual", "type": "URLTask", "link": "http://x"}]}


def test_gogs_ways_to_start(manager, stores, tmp_path):
    gog = manager.extensions["gog"].instance
    put(tmp_path / "bin/meadow.exe")
    put(tmp_path / "tools/config.exe")
    (tmp_path / "data").mkdir()
    (tmp_path / "goggame-1.info").write_text(json.dumps(TASKS), encoding="utf-8-sig")
    game, record = stores.StoreGame("1", "Meadow"), {"path": str(tmp_path), "platform": "windows"}
    assert [name for _key, name in gog.start_options(game, record)] == ["Meadow", "Settings"]
    start = gog.start_of(game, record)
    assert start.exe == str(tmp_path / "bin/meadow.exe") and start.args == ["-fast", "-name=A B"] and start.cwd == str(tmp_path / "data")
    gog.save_launch_entry("1", {"start_option": gog.start_options(game, record)[1][0]})
    assert gog.start_of(game, record).exe == str(tmp_path / "tools/config.exe")
    gog.save_launch_entry("1", {"start_option": None})


def test_gogs_own_installers_are_found(manager, tmp_path):
    find = manager.extensions["gog"].instance._support_program
    inside, beside = put(tmp_path / "1/app/setup.exe"), put(tmp_path / "2/Other.exe")
    assert find(tmp_path, "1", "app\\Setup.exe") == inside and find(tmp_path, "1", "setup.exe") == inside
    assert find(tmp_path, "9", "/other.exe") == beside and find(tmp_path, "1", "none.exe") is None


# ── Amazon ───────────────────────────────────────────────────────────────────
FUEL = """// how to start it
{ SchemaVersion: "2", /* one */
  "PostInstall": [ { "Command": "Setup\\\\Prep.exe", "Args": ["/silent", 'two "words"',], }, ],
  Main: { "Command": "BIN\\\\Orchard.exe", "Args": ["-url=http://x//y", "a: b"], "WorkingSubdirOverride": "Data", }, }"""


def test_amazons_instructions(manager, stores, tmp_path, monkeypatch):
    amazon = manager.extensions["amazon_games"].instance
    put(tmp_path / "bin/orchard.exe")
    (tmp_path / "data").mkdir()
    (tmp_path / "fuel.json").write_text(FUEL)
    monkeypatch.setattr(amazon, "nile", lambda *_a, **_k: stores.Answer(0, '{"env": {"FUEL_DIR": "/f"}}\n', ""))
    game, record = stores.StoreGame("o", "Orchard"), {"path": str(tmp_path)}
    start = amazon.start_of(game, record)
    assert start.exe == str(tmp_path / "bin/orchard.exe") and start.args == ["-url=http://x//y", "a: b"]
    assert start.cwd == str(tmp_path / "data") and start.env == {"FUEL_DIR": "/f"}
    (tmp_path / "fuel.json").write_text("not at all")
    with pytest.raises(StepError):
        amazon.start_of(game, record)


def test_only_amazon_is_believed(manager):
    find = manager.extensions["amazon_games"].instance.code_from
    assert find("https://www.amazon.com/?openid.oa2.authorization_code=AB") == "AB"
    assert find("https://notamazon.com/?openid.oa2.authorization_code=AB") == ""


def test_nile_is_always_told_the_folder(manager, stores, tmp_path, monkeypatch):
    """Left to itself it updates a game into a folder of its own choosing."""
    amazon, ran = manager.extensions["amazon_games"].instance, []
    monkeypatch.setitem(type(amazon)._work.__globals__, "stores", stores)
    monkeypatch.setattr(stores, "work", lambda cmd, *_a, **_k: ran.append(cmd))
    monkeypatch.setattr(amazon, "on_disk", lambda: {"o": {"path": str(tmp_path), "size": 0}})
    game = stores.StoreGame("o", "Orchard")
    amazon.fetch(game, stores.Choice(folder="/elsewhere"), {"path": str(tmp_path)}, Progress())
    amazon.verify(game, {"path": str(tmp_path)}, Progress())
    assert [cmd[-4:] for cmd in ran] == [[verb, "--path", str(tmp_path), "o"] for verb in ("update", "verify")]


# ── a store in the library ───────────────────────────────────────────────────
def test_a_games_entry_and_what_was_chosen_for_it(manager, stores):
    gog = manager.extensions["gog"].instance
    game = stores.StoreGame("77", "Meadow: Two", platforms=["linux", "windows"], metadata={"genres": ["Puzzle"]})
    from dataclasses import asdict
    gog.library.set({"account": "me", "fetched_at": 1, "games": {"77": asdict(game)}, "updates": ["77"]})
    try:
        [spec] = gog._games()
        assert spec["platform"] == "linux" and spec["state"](None) == "missing" and spec["time_name"] == "gog:77"
        gog.remember("77", {"path": "/nowhere/Meadow", "platform": "windows", "version": "1"})
        [spec] = gog._games()
        assert spec["state"](None) == "update" and spec["platform"] == "windows" and spec["prefix"].endswith("Meadow: Two (GOG)")
        gog.no_update("77")
        assert gog._games()[0]["state"](None) == "ready"
        gog.set_account("")                                          # signed out: what is installed stays
        assert [s["key"] for s in gog._games()] == ["77"]
        gog.records.set({})
        assert gog._games() == []
        gog.save_launch_entry("77", {"args": "-x", "env": {}, "proton_version": None})
        assert gog.launch_entry("77") == {"args": "-x"}
    finally:
        for kept in (gog.library, gog.records, gog.chosen):
            kept.set({})


def test_the_window_for_installing(manager, stores, qapp, monkeypatch):
    gog = manager.extensions["gog"].instance
    game = stores.StoreGame("5", "Meadow", platforms=["linux", "windows"])
    found = stores.Details(download=100 << 20, disk=200 << 20, languages=[("de-DE", "Deutsch"), ("en-US", "English")],
                           dlcs=[("6", "Hat", 50 << 20)], data={"build": "9"})
    monkeypatch.setattr(gog, "ensure_tools", lambda *_a: None)
    monkeypatch.setattr(gog, "fetch_details", lambda _g, platform: found)
    window = stores.InstallDialog(gog, game)
    assert not window.go.isEnabled()
    assert until(qapp, lambda: window.details is not None)
    assert "150.0 MB" in window.sizes.text() and window.go.isEnabled()
    window.dlcs["6"].setChecked(False)
    assert "100.0 MB" in window.sizes.text()
    choice = window.choice()
    assert (choice.platform, choice.language, choice.dlcs, choice.data) == ("linux", "en-US", [], {"build": "9"})
    window.close()


# ── Steam ────────────────────────────────────────────────────────────────────
def test_steams_code_can_be_scanned(manager):
    """Against what another program makes of the same address, with the mask this one chose."""
    qr = sys.modules[type(manager.extensions["steam_library"].instance).__module__ + ".qr"]
    code = qr.encode("https://s.team/q/1/816834915803168490")
    assert len(code) == 29 and all(len(row) == 29 for row in code)
    cv2 = pytest.importorskip("cv2")
    numpy = pytest.importorskip("numpy")
    for text in ("https://s.team/q/1/816834915803168490", "x" * 60, "https://example.com/" + "b" * 100):
        plain = numpy.pad(numpy.where(numpy.array(qr.encode(text)), 0, 255).astype("uint8"), 4, constant_values=255)
        assert cv2.QRCodeDetector().detectAndDecode(numpy.kron(plain, numpy.ones((8, 8), "uint8")))[0] == text
    with pytest.raises(ValueError):
        qr.encode("x" * 400)


def test_aurelias_answers(manager, stores, monkeypatch):
    steam = manager.extensions["steam_library"].instance
    module = sys.modules[type(steam).__module__]
    assert module.answers('{"a": 1}\n{"b": 2}\n') == [{"a": 1}, {"b": 2}]
    assert module.answers('[\n  {"a": 1}\n]') == [[{"a": 1}]] and module.answers("nothing") == []
    monkeypatch.setattr(steam, "command", lambda *_a: ["sh", "-c", 'echo "{\\"error\\": \\"not logged in — run \\`aurelia login\\` first\\", \\"type\\": \\"auth_required\\"}"; exit 77'])
    with pytest.raises(StepError) as caught:
        steam.ask("list")
    assert caught.value.kind == "auth_required" and "aurelia" not in str(caught.value)


def test_a_steam_game_goes_without_steam_only_when_chosen(manager, monkeypatch):
    from types import SimpleNamespace
    steam = manager.extensions["steam_library"].instance
    game = SimpleNamespace(is_steam=True, appid="100", id="steam:100", name="Cave Diver", extension_id="", entry={})
    asked = []
    monkeypatch.setattr(steam.api.jobs, "run_async", lambda *a, **_k: asked.append(a))
    try:
        assert steam._before_launch(game) is None                       # nobody is signed in
        steam.set_account("me")
        assert steam._before_launch(game) is None
        steam.set_without_steam("100", True)
        assert steam._before_launch(game) is False and len(asked) == 1
        steam.set_without_steam("100", False)
        assert steam._before_launch(game) is None
    finally:
        steam.library.set({})


def test_how_a_game_is_started_is_told_in_steams_way(manager):
    line = manager.extensions["steam_library"].instance._options_line
    assert line({}) == ""
    assert line({"args": "-windowed", "command_prefix": "env A=1"}) == "env A=1 %command% -windowed"


# ── itch.io ──────────────────────────────────────────────────────────────────
def test_itch_only_takes_the_answer_to_its_own_question(manager):
    itch = manager.extensions["itchio"].instance
    page = itch.sign_in_page()
    assert f"state={itch._state}" in page.address and "code_challenge_method=S256" in page.address
    assert page.caught(f"itch://oauth-callback?code=abc&state={itch._state}") == "oauth:abc"
    assert page.caught("https://itch.io/user/oauth?code=abc") == "" and page.caught("itch://oauth-callback?code=abc&state=x") == ""


def test_itchs_downloads_are_put_in_order(manager, stores, monkeypatch):
    itch = manager.extensions["itchio"].instance
    uploads = [{"id": 1, "size": 5, "platforms": {"linux": "all"}, "demo": True, "type": "default"}, {"id": 2, "size": 9, "platforms": {"linux": "all"}, "type": "default"},
               {"id": 3, "size": 99, "platforms": {"windows": "all"}, "type": "default"}, {"id": 4, "size": 50, "platforms": {}, "type": "soundtrack"}]
    from types import SimpleNamespace
    monkeypatch.setattr(itch, "butler", lambda: SimpleNamespace(call=lambda *_a, **_k: {"uploads": uploads}))
    game = stores.StoreGame("3", "Kite")
    assert [u["id"] for u in itch.uploads(game, "linux")] == [2, 1] and [u["id"] for u in itch.uploads(game, "windows")] == [3]
    uploads[:] = [{"id": 5, "size": 1, "platforms": {}, "type": "html"}]
    assert [u["id"] for u in itch.uploads(game, "windows")] == [5]


def test_what_starts_an_itch_game(manager, stores, tmp_path):
    itch, game = manager.extensions["itchio"].instance, stores.StoreGame("3", "Kite Season")
    for name in ("Kite.exe", "Editor.exe"):
        put(tmp_path / name, b"MZ")
    (tmp_path / ".itch.toml").write_text('[[actions]]\nname = "manual"\npath = "https://x"\n[[actions]]\nname = "play"\npath = "Kite.exe"\nargs = ["-a"]\n'
                                         '[[actions]]\nname = "editor"\npath = "Editor.exe"\n')
    record = {"path": str(tmp_path), "platform": "windows"}
    assert [key for key, _name in itch.start_options(game, record)] == ["play", "editor"]
    start = itch.start_of(game, record)
    assert start.exe.endswith("Kite.exe") and start.args == ["-a"] and start.platform == "windows"
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(StepError):
        itch.start_of(game, {"path": str(empty), "platform": "linux"})


def test_a_line_to_butler(manager, tmp_path):
    """With a stand-in that answers, asks something back, and then goes away."""
    module = sys.modules[type(manager.extensions["itchio"].instance).__module__ + ".butler"]
    fake = put(tmp_path / "butler.py", b'''
import json, socket, sys
s = socket.create_server(("127.0.0.1", 0))
print("noise"); print(json.dumps({"type": "butlerd/listen-notification", "secret": "S", "tcp": {"address": "127.0.0.1:%d" % s.getsockname()[1]}}), flush=True)
c, _ = s.accept(); f = c.makefile("rw")
def say(m): f.write(json.dumps(m) + "\\n"); f.flush()
for line in f:
    m = json.loads(line)
    if m.get("method") == "Meta.Authenticate": say({"id": m["id"], "result": {"ok": m["params"]["secret"] == "S"}})
    elif m.get("method") == "Work":
        say({"method": "Progress", "params": {"progress": 0.5}}); say({"id": 77, "method": "Pick", "params": {"n": 2}})
        back = json.loads(f.readline()); say({"id": m["id"], "result": back["result"]})
    elif m.get("method") == "List": say({"id": m["id"], "result": {"items": [1], "nextCursor": "c"} if "cursor" not in m["params"] else {"items": [2]}})
    elif m.get("method") == "No": say({"id": m["id"], "error": {"code": 1, "message": "not today"}})
    else: break
''')
    butler = module.Butler([sys.executable, str(fake)], tmp_path / "b.db", None)
    heard = []
    butler.listen("Progress", heard.append)
    butler.answers["Pick"] = lambda about: {"picked": about["n"]}
    assert butler.call("Work") == {"picked": 2} and heard == [{"progress": 0.5}]
    assert butler.pages("List") == [1, 2]
    with pytest.raises(StepError, match="Not today"):
        butler.call("No")
    with pytest.raises(StepError, match="stopped"):
        butler.call("Bye")
    butler.stop()
    assert not butler.alive


# ── Humble ───────────────────────────────────────────────────────────────────
def humble_part(manager, name: str):
    return sys.modules[type(manager.extensions["humble_bundle"].instance).__module__ + name]


def test_humbles_pages_are_read(manager):
    site = humble_part(manager, ".site")
    text = '7:["$",{"userLibraryItem":{"id":"i","note":"a } in \\"quotes\\"","entitlements":{}},"more":1}]'
    html = "".join(f"<script>self.__next_f.push([1,{json.dumps(text[i:i + 20])}])</script>" for i in range(0, len(text), 20))
    assert site.flight(html) == text
    assert site.json_after(site.flight(html), '"userLibraryItem":') == {"id": "i", "note": 'a } in "quotes"', "entitlements": {}}
    assert site.json_after("nothing", "x") is None
    script = 'a=(0,r.createServerReference)("60fdee",r.callServer,void 0,r.findSourceMapURL,"filterUserLibrary")'
    assert site.action_in(script, "filterUserLibrary") == "60fdee" and site.action_in(script, "other") == ""
    assert site.scripts_in('src="/_next/static/chunks/0_hbky8li-ij-.js" "/_next/static/chunks/a~1.js"')[0].endswith("/0_hbky8li-ij-.js")
    assert site.answer_of('0:{"a":"$@1"}\n1:{"ok":true}\n') == {"ok": True} and site.answer_of("0:{}") is None


def test_only_humbles_cookies_are_kept(manager, tmp_path):
    kept = humble_part(manager, ".site").Site(tmp_path, None)
    kept.keep_cookie("a", "1", ".humblebundle.com", "/")
    kept.keep_cookie("b", "2", ".example.com", "/")
    kept.keep_cookie("c", "3", "nothumblebundle.org", "/")
    assert [c.name for c in kept.session.cookies] == ["a"] and (tmp_path / "session.json").stat().st_mode & 0o77 == 0
    kept.forget()
    assert not list(kept.session.cookies)


def test_humbles_things_that_are_games(manager):
    humble = manager.extensions["humble_bundle"].instance
    files = [{"key": "k", "platform": "linux", "downloadStruct": [{"url": {"web": "g_i386.tar.gz"}}, {"url": {"web": "g.deb"}}, {"url": {"web": "g_x86_64.tar.gz"}, "fileSize": 5}]},
             {"key": "w", "platform": "windows", "downloadStruct": [{"url": {"web": "g.exe"}}, {"url": {"web": "g.zip"}}]}]
    game = humble.read_item("c", {"id": "i", "title": "G"}, files)
    assert game.platforms == ["linux", "windows"] and [f["file"] for f in game.data["files"]["windows"]] == ["g.zip", "g.exe"]
    if os.uname().machine == "x86_64":
        assert [f["file"] for f in game.data["files"]["linux"]] == ["g_x86_64.tar.gz", "g.deb", "g_i386.tar.gz"]
    assert humble.read_item("c", {"id": "i", "title": "B"}, [{"key": "e", "platform": "ebook", "downloadStruct": [{"url": {"web": "b.epub"}}]}]) is None


def test_every_kind_of_download_is_unpacked(manager, tmp_path):
    import io
    import tarfile
    import zipfile
    unpacking = humble_part(manager, ".unpacking")

    def tarred(names: dict, mode: str) -> bytes:
        out = io.BytesIO()
        with tarfile.open(fileobj=out, mode=mode) as archive:
            for name, data in names.items():
                info = tarfile.TarInfo(name)
                info.size, info.mode = len(data), 0o755
                archive.addfile(info, io.BytesIO(data))
        return out.getvalue()

    def zipped(names: dict) -> bytes:
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as archive:
            for name, data in names.items():
                archive.writestr(name, data)
        return out.getvalue()

    def packed(*parts) -> bytes:
        out = b"!<arch>\n"
        for name, data in parts:
            out += f"{name:<16}{0:<12}{0:<6}{0:<6}{'100644':<8}{len(data):<10}`\n".encode() + data + (b"\n" if len(data) % 2 else b"")
        return out

    downloads = {
        "tar": (tarred({"game-1.0/run": b"#!/bin/sh"}, "w:gz"), "run"),
        "zip": (zipped({"Game/run": b"x", "__MACOSX/x": b"x"}), "run"),
        "deb": (packed(("debian-binary", b"2.0\n"), ("control.tar.gz", b"odd"), ("data.tar.xz", tarred({"./opt/game/run": b"x", "./usr/share/doc/a": b"x"}, "w:xz"))), "run"),
        "mojo": (b"\x7fELF\x02\x01\x01" + b"\0" * 9 + b"\x02\x00" + b"s" * 99 + zipped({"data/noarch/run": b"x", "data/x86/old": b"x", "data/x86_64/new": b"x", "meta/m": b"x"}), "run"),
        "elf": (b"\x7fELF\x02\x01\x01" + b"\0" * 9 + b"\x02\x00" + b"s" * 99, "file"),
    }
    for what, (data, wanted) in downloads.items():
        file, folder = put(tmp_path / what / "file", data), tmp_path / what / "out"
        folder.mkdir()
        assert unpacking.kind(file) == what
        assert unpacking.unpack_linux(file, folder, Progress())
        assert (folder / wanted).is_file(), what
        assert not (folder / "meta").exists() and not (folder / "__MACOSX").exists() and not (folder / "usr").exists()
    if os.uname().machine == "x86_64":
        assert (tmp_path / "mojo/out/new").is_file() and not (tmp_path / "mojo/out/old").exists()
    unknown = put(tmp_path / "u/file", b"what is this")
    assert unpacking.kind(unknown) == "" and not unpacking.unpack_linux(unknown, tmp_path / "u", Progress())
    assert unpacking.installer_kind(put(tmp_path / "s.exe", b"MZ..Inno Setup..")) == "inno"
    assert unpacking.installer_kind(put(tmp_path / "n.exe", b"MZ..NullsoftInst..")) == "nsis"


def test_an_update_leaves_the_saves(manager, tmp_path):
    put(tmp_path / "old/save.dat", b"mine")
    put(tmp_path / "old/data/a", b"1")
    put(tmp_path / "new/data/a", b"2")
    put(tmp_path / "new/data/b", b"2")
    manager.extensions["humble_bundle"].instance._put_over(tmp_path / "new", tmp_path / "old")
    assert (tmp_path / "old/save.dat").read_bytes() == b"mine" and (tmp_path / "old/data/a").read_bytes() == b"2" and (tmp_path / "old/data/b").is_file()


# ── how a store is part of the library ───────────────────────────────────────
def test_a_store_is_a_source_and_steams_games_are_steams(manager):
    sources = manager.game_sources()
    assert sources["epic_games"][0] == "Epic Games" and sources["itchio"][0] == "itch.io"
    steam = manager.extensions["steam_library"].instance
    stores = sys.modules[type(steam).__mro__[1].__module__]
    game = stores.StoreGame(id="620", title="Portal 2")
    there = manager._as_game("steam_library", steam._spec(game, None, False))
    assert (there.id, there.steam_number, there.is_steam) == ("steam:620", "620", False)


def test_steam_is_closed_only_when_nothing_is_played_in_it(manager, monkeypatch):
    from types import SimpleNamespace
    steam = manager.extensions["steam_library"].instance
    module, said = sys.modules[type(steam).__module__], []
    playing = [SimpleNamespace(is_steam=True, name="Portal 2")]
    monkeypatch.setattr(steam.api.steam, "is_running", lambda: True, raising=False)
    monkeypatch.setattr(steam.api.library, "all", lambda: playing, raising=False)
    monkeypatch.setattr(steam.api.process, "is_running", lambda _g: True, raising=False)
    monkeypatch.setattr(module, "alert", lambda _w, title, *_a, **_k: said.append(title))
    monkeypatch.setattr(module, "confirm", lambda _w, title, *_a, **_k: said.append(title) or True)
    try:
        assert steam.may_change_steam() is None and "Portal 2" in said[0]
        playing.clear()
        assert steam.may_change_steam() == ["--restart-steam"] == steam.may_change_steam() and len(said) == 2      # asked about once
    finally:
        steam.config.set("may_close_steam", False)


def test_what_went_wrong_with_steam_is_said_plainly(manager):
    steam = manager.extensions["steam_library"].instance
    words = sys.modules[type(steam).__module__].SteamSignIn.in_words
    assert "does not know" in words({"error": "login failed: InvalidPassword", "type": "unknown"})
    assert "wait" in words({"error": "login failed: RateLimitExceeded", "type": "unknown"})
    assert "declined" in words({"error": "x", "type": "login_denied"})
    assert words({"error": "something new", "type": "unknown"}) == "something new"


# ── pictures ─────────────────────────────────────────────────────────────────
def test_a_stores_own_pictures_come_last(manager, monkeypatch):
    providers = {e.owner: e.value for e in manager.registry.get("artwork")}
    assert all(providers[store].last for store in ("epic_games", "gog", "itchio", "steam_library"))
    epic = manager.extensions["epic_games"].instance
    stores = sys.modules[type(epic).__mro__[1].__module__]
    game = stores.StoreGame(id="Fern", title="Fern", art={"cover": "https://epic/banner.jpg", "hero": "https://epic/wide.jpg"})
    looked = []

    def look_up(one):
        looked.append(one.id)
        with epic.known.edit() as data:
            data[one.id] = {"art": {"cover": "https://gog/cover.jpg"}, "at": 1, "metadata": {"genres": ["Puzzle"]}}
        return True
    monkeypatch.setattr(epic, "game", lambda _key: game)
    monkeypatch.setattr(epic, "_look_up", look_up)
    there = type("G", (), {"entry": {"key": "Fern"}})()
    try:
        assert epic._art(there, "cover") == "https://gog/cover.jpg" and looked == ["Fern"]      # in the shape a cover has
        assert epic._art(there, "hero") == "https://epic/wide.jpg"                                # better than none
    finally:
        epic.known.set({})


def test_epics_banners_are_thrown_away_once(manager, monkeypatch):
    epic, forgotten = manager.extensions["epic_games"].instance, []
    monkeypatch.setattr(type(epic.api.artwork), "forget", lambda _self, games: forgotten.append(len(list(games))) or 3)
    epic.config.set("art_of", None)
    epic.config.set("said_hello", True)
    epic._started()
    epic._started()
    assert len(forgotten) == 1 and epic.config.get("art_of") == 2
    other = manager.extensions["gog"].instance
    other.config.set("said_hello", True)
    other._started()
    assert len(forgotten) == 1


def test_epic_knows_a_games_program_without_asking_legendary(manager, monkeypatch, tmp_path):
    """Properties and Play waited for legendary to start twice and go online, a second or two each time, with the window standing still."""
    epic = manager.extensions["epic_games"].instance
    (tmp_path / "Game.exe").write_bytes(b"MZ")
    monkeypatch.setattr(epic, "legendary", lambda *_a, **_k: pytest.fail("the window waits for this"))
    monkeypatch.setattr(type(epic), "on_disk", lambda _s: {"one": {"executable": "game.exe"}})
    monkeypatch.setattr(epic, "game", lambda _k: type("G", (), {"id": "one", "data": {}, "title": "One"})())
    monkeypatch.setattr(epic, "record", lambda _k: {"path": str(tmp_path)})
    assert epic.program_of("one") == str(tmp_path / "Game.exe"), "in the letters it has on the disk"
    monkeypatch.setattr(type(epic), "on_disk", lambda _s: {})
    assert epic.program_of("one") is None
