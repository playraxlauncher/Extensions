"""Recompiled games: reading a ROM, choosing the right file of a release, and putting it all where it belongs.

Nothing here is a real game or a real download: the ROMs are made-up bytes and
GitHub is a stand-in.
"""

from __future__ import annotations

import hashlib
import importlib
import shutil
import zipfile
from dataclasses import replace
from pathlib import Path

import pytest


@pytest.fixture(scope="session")
def ext(manager):
    record = manager.extensions["recomp"]
    assert not record.error, record.error
    return record.instance


@pytest.fixture(scope="session")
def part(ext):
    return lambda name: importlib.import_module(f"{type(ext).__module__}.{name}")


def rom(name: str = "A TEST GAME", country: bytes = b"E") -> bytes:
    data = bytearray(2 * 1024 * 1024)
    data[:4] = b"\x80\x37\x12\x40"
    data[0x20:0x34] = name.encode().ljust(20)
    data[0x3E:0x3F] = country
    data[0x1000:0x1008] = bytes(range(8))
    return bytes(data)


def swapped(data: bytes, step: int) -> bytes:
    out = bytearray(len(data))
    for offset in range(step):
        out[offset::step] = data[step - 1 - offset::step]
    return bytes(out)


def test_a_rom_is_read_in_every_order_and_out_of_a_zip(part, tmp_path):
    roms = part("roms")
    good = rom()
    for name, data in (("a.z64", good), ("b.v64", swapped(good, 2)), ("c.n64", swapped(good, 4))):
        (tmp_path / name).write_bytes(data)
        assert roms.read(tmp_path / name) == good, name
    with zipfile.ZipFile(tmp_path / "d.zip", "w") as packed:
        packed.writestr("Game (USA).z64", good)
    assert roms.read(tmp_path / "d.zip") == good
    (tmp_path / "e.z64").write_bytes(b"not a rom" * 200_000)
    assert roms.read(tmp_path / "e.z64") is None


def test_a_rom_is_known_by_its_checksum_or_its_name(part):
    roms, catalog = part("roms"), part("catalog")
    data = rom()
    port = replace(catalog.BY_KEY["starship"], sums={hashlib.sha1(data).hexdigest(): "made up"})
    assert roms.check(port, data) == "made up"
    assert roms.check(catalog.BY_KEY["starship"], data) == ""
    goemon = catalog.BY_KEY["goemon"]
    assert roms.check(goemon, rom("MYSTICAL NINJA")) == "E"
    assert roms.check(goemon, rom("MYSTICAL NINJA", b"J")) == ""


def test_every_port_can_be_told_apart_and_set_up(part):
    catalog = part("catalog")
    assert len(catalog.BY_KEY) == len(catalog.PORTS)
    for port in catalog.PORTS:
        assert port.repo.count("/") == 1 and port.wanted
        if port.give != catalog.INGAME:
            assert port.sums or port.header, port.key
            assert port.place, port.key
        assert all(len(digest) in (32, 40) and digest == digest.lower() for digest in port.sums), port.key


#: The files the newest releases had when the list was written.
RELEASES = {
    "zelda_mm": ["Zelda64Recompiled-v1.2.2-Linux-ARM64.zip", "Zelda64Recompiled-v1.2.2-Linux-Flatpak-X64.zip",
                 "Zelda64Recompiled-v1.2.2-Linux-X64.zip"],
    "banjo_kazooie": ["BanjoRecompiled-v1.0.2-Linux-ARM64.tar.gz", "BanjoRecompiled-v1.0.2-Linux-Flatpak-X64.zip",
                      "BanjoRecompiled-v1.0.2-Linux-X64.tar.gz"],
    "starfox64": ["Starfox64Recompiled-v1.0.3-Linux-ARM64-Release.zip", "Starfox64Recompiled-v1.0.3-Linux-X64-Release.zip"],
    "mariokart64": ["MarioKart64Recompiled-Linux-ARM64-Release.zip", "MarioKart64Recompiled-Linux-X64-Release.zip"],
    "goemon": ["Goemon64Recompiled-AppImage-X64-Release.zip", "Goemon64Recompiled-Linux-ARM64-Release.zip",
               "Goemon64Recompiled-Linux-X64-Release.zip"],
    "zelda_oot": ["SoH-Dewey-Delta-Mac.zip", "SoH-Dewey-Delta.appimage"],
    "zelda_mm_2ship": ["2Ship-Battler-Bravo-Mac.zip", "2Ship-Battler-Bravo-Linux.zip", "2Ship-Battler-Bravo-Win64.zip"],
    "starship": ["Starship-Barnard-Alfa-Linux.zip"],
    "spaghettikart": ["spaghetti-linux.zip"],
    "ghostship": ["Nautilus-Alfa-Linux.zip"],
    "sm64coopdx": ["sm64coopdx_Linux.zip"],
    "perfect_dark": ["pd-i686-linux.tar.gz", "pd-x86_64-linux.tar.gz", "pd-x86_64-windows.zip",
                     "io.github.perfect_dark_pc_port.perfect_dark.flatpak"],
    "dusklight": ["Dusklight-v2.0.4-linux-arm64.AppImage", "Dusklight-v2.0.4-linux-x86_64.AppImage"],
}
EXPECTED = {
    "zelda_mm": "Zelda64Recompiled-v1.2.2-Linux-X64.zip", "banjo_kazooie": "BanjoRecompiled-v1.0.2-Linux-X64.tar.gz",
    "starfox64": "Starfox64Recompiled-v1.0.3-Linux-X64-Release.zip", "mariokart64": "MarioKart64Recompiled-Linux-X64-Release.zip",
    "goemon": "Goemon64Recompiled-Linux-X64-Release.zip", "zelda_oot": "SoH-Dewey-Delta.appimage",
    "zelda_mm_2ship": "2Ship-Battler-Bravo-Linux.zip", "starship": "Starship-Barnard-Alfa-Linux.zip",
    "spaghettikart": "spaghetti-linux.zip", "ghostship": "Nautilus-Alfa-Linux.zip", "sm64coopdx": "sm64coopdx_Linux.zip",
    "perfect_dark": "pd-x86_64-linux.tar.gz", "dusklight": "Dusklight-v2.0.4-linux-x86_64.AppImage",
}


def release(names, tag: str = "v1"):
    return {"tag_name": tag, "assets": [{"name": n, "browser_download_url": f"https://example.invalid/{n}", "digest": "",
                                         "id": 1, "updated_at": tag} for n in names]}


def test_the_linux_file_of_each_release_is_the_one_taken(part):
    releases, catalog = part("releases"), part("catalog")
    assert set(RELEASES) == set(catalog.BY_KEY)
    for key, names in RELEASES.items():
        assert releases.pick(release(names), catalog.BY_KEY[key].asset)["name"] == EXPECTED[key], key
    # A port somebody adds themselves has no pattern, and one whose files are renamed still gets the right one.
    assert releases.pick(release(RELEASES["dusklight"]))["name"] == EXPECTED["dusklight"]
    with pytest.raises(releases.StepError):
        releases.pick(release(["game-windows.zip", "game-macos.zip"]))


def test_the_right_program_is_started(part, tmp_path):
    releases = part("releases")
    for name, size in (("pd.x86_64", 100), ("pd.pal.x86_64", 300), ("pd.jpn.x86_64", 300), ("libSDL2.so.0", 900)):
        (tmp_path / name).write_bytes(b"\x7fELF" + b"\0" * size)
    assert releases.find_program(tmp_path, "pd.x86_64").name == "pd.x86_64"
    (tmp_path / "game.appimage").write_bytes(b"\x7fELF")
    assert releases.find_program(tmp_path, "pd.x86_64").name == "game.appimage"


def test_an_address_is_read_as_owner_and_name(ext):
    repo_of = importlib.import_module(type(ext).__module__).repo_of
    for typed in ("Owner/Game", "github.com/Owner/Game", "https://github.com/Owner/Game.git", "https://github.com/Owner/Game/releases"):
        assert repo_of(typed) == "Owner/Game", typed
    for typed in ("just words", "https://example.com/a/b/c", "owner/..", ""):
        assert repo_of(typed) == "", typed


def test_a_folder_of_roms_is_searched(part, tmp_path, monkeypatch):
    roms, catalog = part("roms"), part("catalog")
    data = rom("MYSTICAL NINJA")
    (tmp_path / "n64").mkdir()
    (tmp_path / "n64" / "goemon.v64").write_bytes(swapped(data, 2))
    (tmp_path / "n64" / "other.z64").write_bytes(rom("SOMETHING ELSE"))
    assert roms.search(tmp_path) == {"goemon": tmp_path / "n64" / "goemon.v64"}


class Ask:
    def __init__(self, path=None, yes=True):
        self.path, self.yes, self.said = path, yes, []

    def file(self, *_args):
        return self.path

    def confirm(self, *_args, **_kwargs):
        return self.yes

    def tell(self, *args):
        self.said.append(args)


@pytest.fixture
def github(part, monkeypatch, tmp_path):
    """GitHub, with one release of a game that is a folder with a program and a settings file in it."""
    releases = part("releases")
    now = {"tag": "v1"}

    def newest(repo, fresh=False):
        return release(["Starship-Barnard-Alfa-Linux.zip"], now["tag"])

    def download(url, dest, progress=None, text="", **_kwargs):
        with zipfile.ZipFile(dest, "w") as packed:
            packed.writestr(f"Starship-{now['tag']}/Starship", b"\x7fELF" + now["tag"].encode() + b"\0" * 64)
            packed.writestr(f"Starship-{now['tag']}/default.sav", b"the release's")
            packed.writestr(f"Starship-{now['tag']}/starship.o2r", now["tag"])
        return dest

    monkeypatch.setattr(releases, "newest", newest)
    monkeypatch.setattr(releases, "download", download)
    return now


def test_install_update_and_removal_keep_what_is_the_persons(ext, part, github, tmp_path, monkeypatch):
    catalog = part("catalog")
    controller = ext.controllers["starship"]
    data = rom("STARFOX64")
    monkeypatch.setattr(controller, "port", replace(catalog.BY_KEY["starship"], sums={hashlib.sha1(data).hexdigest(): "US"}))
    mine = tmp_path / "My Star Fox.v64"
    mine.write_bytes(swapped(data, 2))
    shutil.rmtree(controller.game_folder.root, ignore_errors=True)
    shutil.rmtree(ext.kept("starship"), ignore_errors=True)

    def run(steps):
        for step in steps:
            step.run(part("releases").Progress())

    assert controller.install_steps(Ask()) == []                    # no file chosen, so nothing happens
    assert controller._games() == []                                # and it is not in the library
    run(controller.install_steps(Ask(mine)))
    assert controller.installed() and controller.version() == "v1"
    folder = controller.program().parent
    assert folder == controller.files                               # the folder named after the version is gone
    assert (folder / "baserom.us.z64").read_bytes() == data         # a copy, in the order the game reads
    assert mine.read_bytes() == swapped(data, 2)                    # theirs is untouched
    assert [g["key"] for g in controller._games()] == ["starship"]
    cmd, _env, cwd = controller.launch_spec()
    assert cmd == [str(controller.program())] and cwd == str(folder)
    assert controller.program().stat().st_mode & 0o111

    (folder / "default.sav").write_bytes(b"hours of playing")
    assert not controller.update_waiting()
    github["tag"] = "v2"
    assert controller.update_waiting()
    run(controller.update_steps())
    assert controller.version() == "v2"
    assert (folder / "starship.o2r").read_text() == "v2"            # the port's own files are the new ones
    assert (folder / "default.sav").read_bytes() == b"hours of playing"

    controller.uninstall()
    assert not controller.game_folder.root.exists() and mine.is_file()
    assert (ext.kept("starship") / "default.sav").read_bytes() == b"hours of playing"
    run(controller.install_steps(Ask(mine)))
    assert (controller.files / "default.sav").read_bytes() == b"hours of playing"
    controller.uninstall()
    shutil.rmtree(ext.kept("starship"), ignore_errors=True)


def test_a_wrong_version_is_said_and_a_recompiled_game_refuses_it(ext, tmp_path):
    other = tmp_path / "other.z64"
    other.write_bytes(rom("SOMETHING ELSE"))
    recompiled, ported = ext.controllers["zelda_mm"], ext.controllers["starship"]
    ask = Ask(other)
    assert recompiled.ask_rom(ask) is None and ask.said           # it would delete the file it was handed
    assert ported.ask_rom(Ask(other, yes=False)) is None
    assert ported.ask_rom(Ask(other, yes=True)) == other          # somebody else's project may know more versions


def test_the_page_lists_them_all(ext, part, qapp, monkeypatch):
    monkeypatch.setattr(part("page"), "picture", lambda *_args: None)      # no test fetches a picture
    page = ext._page()
    page.resize(900, 700)
    page.grab()
    assert len(page.rows) == len(ext.controllers)
    page.search.setText("harkinian")
    assert sum(not card.isHidden() for _words, card in page.rows) == 2
    page.deleteLater()
    ext.page = None
