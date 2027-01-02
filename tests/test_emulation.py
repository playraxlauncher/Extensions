"""Games for older systems: which files are games, what they are called, and what starts them.

Nothing here is a real game, and no emulator is run. The lists are pieces of
the real ones.
"""

from __future__ import annotations

import importlib
import json
import logging
import struct
import time
import zipfile
import zlib
from pathlib import Path

import pytest

from playrax.api.run import Progress, StepError


@pytest.fixture(scope="session")
def ext(manager):
    record = manager.extensions["emulation"]
    assert not record.error, record.error
    return record.instance


@pytest.fixture(scope="session")
def part(ext):
    """One of its modules by name, as it was loaded."""
    return lambda name: importlib.import_module(f"{type(ext).__module__}.{name}")


@pytest.fixture
def put(tmp_path):
    def make(name: str, data: bytes | str = b"x") -> Path:
        file = tmp_path / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(data.encode() if isinstance(data, str) else data)
        return file
    return make


def param_sfo(**values: str) -> bytes:
    names, data, index = b"", b"", b""
    for key, value in values.items():
        raw = value.encode() + b"\0"
        index += struct.pack("<HHIII", len(names), 0x204, len(raw), len(raw), len(data))
        names, data = names + key.encode() + b"\0", data + raw
    start = 20 + len(index)
    return b"\0PSF" + struct.pack("<IIII", 0x101, start, start + len(names), len(values)) + index + names + data


# ── the systems ──────────────────────────────────────────────────────────────
def test_every_way_to_play_is_known(part):
    systems, emulators, cores = part("systems"), part("emulators"), part("cores")
    for system in systems.SYSTEMS:
        assert system.play and all(way[5:] in cores.NAMES if way.startswith("core:") else way in emulators.BY_ID for way in system.play), system.id
        assert set(system.alone) <= set(system.endings), system.id
        assert all(b.where == "core" or b.where in system.play for b in system.bios), system.id
    assert len({s.id for s in systems.SYSTEMS}) == len(systems.SYSTEMS)


def test_no_folder_name_and_no_lone_ending_means_two_systems(part):
    systems = part("systems")
    seen: dict[str, str] = {}
    for system in systems.SYSTEMS:
        for name in {systems._plain(n) for n in (*system.folders, system.name, system.art) if n}:
            # The two that are played as one another have one list of names.
            assert seen.setdefault(name, system.id) == system.id or name == systems._plain("MAME"), name
    endings = [e for s in systems.SYSTEMS for e in s.alone]
    assert len(endings) == len(set(endings))


@pytest.mark.parametrize("name, system", [
    ("snes", "snes"), ("SNES", "snes"), ("Super Nintendo", "snes"), ("Nintendo - Game Boy Advance (No-Intro)", "gba"),
    ("megadrive", "megadrive"), ("Genesis", "megadrive"), ("ps2", "ps2"), ("tg16", "pcengine"), ("PlayStation", "psx"),
    ("Sega - Mega-CD - Sega CD", "segacd"), ("Holiday pictures", None), ("", None),
])
def test_a_folder_is_known_by_what_people_call_it(part, name, system):
    found = part("systems").of_folder(name)
    assert (found.id if found else None) == system


# ── names ────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("stem, name", [
    ("Legend of Zelda, The - Link's Awakening (USA, Europe) (Rev 2)", "The Legend of Zelda: Link's Awakening"),
    ("Super Mario Bros. (World)", "Super Mario Bros."), ("Dr. Mario (World) [!]", "Dr. Mario"),
    ("Pokemon - Red Version (USA, Europe) (SGB Enhanced)", "Pokemon: Red Version"),
    ("sonic_the_hedgehog_2", "Sonic the Hedgehog 2"), ("007 - GoldenEye", "007: GoldenEye"), ("(unnamed)", "(unnamed)"),
    ("Mega Man 2.5D", "Mega Man 2.5D"), ("Demon's Souls™", "Demon's Souls"),
])
def test_names_are_made_fit_to_read(part, stem, name):
    assert part("roms").tidy(stem) == name


# ── the search ───────────────────────────────────────────────────────────────
def found(part, root, system="") -> dict:
    return {r.name: r for r in part("roms").find_all([{"path": str(root), "system": system}])}


def test_a_folder_for_each_system(part, put, tmp_path):
    put("snes/Chrono Trigger (USA).sfc")
    put("snes/readme.txt")
    put("snes/media/Chrono Trigger (USA).sfc")
    put("snes/saves/Other.sfc")
    put("megadrive/Sonic (World).bin")
    put("gbc/Zipped (USA).zip")
    put("ps2/Ico (USA).iso")
    games = found(part, tmp_path)
    assert {n: r.system for n, r in games.items()} == {"Chrono Trigger": "snes", "Sonic": "megadrive", "Zipped": "gbc", "Ico": "ps2"}


def test_loose_files_are_only_taken_when_there_is_no_doubt(part, put, tmp_path):
    put("stuff/A.gba")
    put("stuff/B.bin")
    put("stuff/C.iso")
    with zipfile.ZipFile(put("stuff/D.zip"), "w") as z:
        z.writestr("D.nes", b"x")
    with zipfile.ZipFile(put("stuff/Taxes.zip"), "w") as z:
        z.writestr("taxes.pdf", b"x")
    put("stuff/Broken.zip", b"no zip at all")
    assert {n: r.system for n, r in found(part, tmp_path / "stuff").items()} == {"A": "gba", "D": "nes"}


def test_a_folder_can_be_said_to_be_for_a_system(part, put, tmp_path):
    put("mine/Pitfall.bin")
    assert found(part, tmp_path / "mine") == {}
    assert found(part, tmp_path / "mine", "atari2600")["Pitfall"].system == "atari2600"


def test_the_pieces_of_a_disc_are_one_game(part, put, tmp_path):
    put("psx/Ape Escape (USA).cue", 'FILE "Ape Escape (USA) (Track 1).bin" BINARY\nFILE "Ape Escape (USA) (Track 2).bin" BINARY\n')
    put("psx/Ape Escape (USA) (Track 1).bin", b"x" * 1000)
    put("psx/Ape Escape (USA) (Track 2).bin", b"x" * 500)
    put("dreamcast/Crazy Taxi/disc.gdi", '2\n1 0 4 2352 track01.bin 0\n2 600 0 2352 "track 02.raw" 0\n')
    put("dreamcast/Crazy Taxi/track01.bin")
    put("dreamcast/Crazy Taxi/track 02.raw")
    games = found(part, tmp_path)
    assert set(games) == {"Ape Escape", "Crazy Taxi"}
    assert 1500 < games["Ape Escape"].size < 1700


def test_the_discs_of_a_game_are_one_game(part, put, tmp_path):
    for n in (2, 1, 3):
        put(f"psx/Final Fantasy VII (USA) (Disc {n}).chd", b"x" * 10)
    put("psx/Riven (USA) (Disc 1).chd")
    put("psx/Riven (USA) (Disc 2).chd")
    put("psx/Riven (USA).m3u", "Riven (USA) (Disc 1).chd\nRiven (USA) (Disc 2).chd\n")
    games = found(part, tmp_path)
    assert set(games) == {"Final Fantasy VII", "Riven"}
    assert [Path(d).stem[-2] for d in games["Final Fantasy VII"].discs] == ["1", "2", "3"]
    assert games["Final Fantasy VII"].size == 30
    assert games["Riven"].path.endswith(".m3u") and not games["Riven"].discs


def test_games_that_are_folders(part, put, tmp_path):
    put("ps3/BLUS30443/PS3_GAME/PARAM.SFO", param_sfo(TITLE="Demon's Souls", TITLE_ID="BLUS30443"))
    put("ps3/BLUS30443/PS3_GAME/USRDIR/EBOOT.BIN")
    put("ps3/BLUS30443/PS3_GAME/USRDIR/movie.iso")
    put("ps4/CUSA00001/eboot.bin")
    put("ps4/CUSA00001/sce_sys/param.sfo", param_sfo(TITLE="A Fourth", TITLE_ID="CUSA00001"))
    put("wiiu/A Game/code/a.rpx")
    put("dos/Commander Keen/KEEN1.EXE", b"MZ")
    put("dos/Commander Keen/SETUP.EXE", b"MZ" * 50)
    put("scummvm/Beneath a Steel Sky/sky.dnr")
    games = found(part, tmp_path)
    assert {n: (r.system, Path(r.path).name) for n, r in games.items()} == {
        "Demon's Souls": ("ps3", "EBOOT.BIN"), "A Fourth": ("ps4", "eboot.bin"), "A Game": ("wiiu", "a.rpx"),
        "Commander Keen": ("dos", "KEEN1.EXE"), "Beneath a Steel Sky": ("scummvm", "Beneath a Steel Sky")}
    assert part("roms").number_of(games["Demon's Souls"]) == "BLUS30443"
    assert all(r.whole for r in games.values())


def test_a_game_keeps_its_key_when_it_is_moved(part, put, tmp_path):
    put("one/gba/Metroid.gba")
    put("two/deeper/gba/Metroid.gba")
    a, b = found(part, tmp_path / "one")["Metroid"], found(part, tmp_path / "two")["Metroid"]
    assert a.key == b.key
    both = part("roms").find_all([{"path": str(tmp_path / "one")}, {"path": str(tmp_path / "two")}, {"path": str(tmp_path)}])
    assert len(both) == 2 and len({r.key for r in both}) == 2


# ── lists of names, facts and pictures ───────────────────────────────────────
NAMES = '''clrmamepro (
\tname "Nintendo - Game Boy"
)

game (
\tname "Tetris (World) (Rev 1)"
\trom ( name "Tetris (World) (Rev 1).gb" size 32768 crc %s md5 982ED5D2B12A0377EB14BCDC4123744E )
)
'''
DISCS = '''game (
\tname "Metroid Prime (Korea)"
\tserial "DL-DOL-GM8E-KOR"
)
game (
\tname "Metroid Prime (USA)"
\tserial "DL-DOL-GM8E-USA"
)
'''
GENRES = '''game (
\tcomment "Tetris (World) (Rev 1)"
\tgenre "Puzzle"
\trom ( crc 46DF91AD )
)
'''
MAKERS = GENRES.replace("genre", "developer").replace('"Puzzle"', '"Nintendo ??? / Bullet-Proof"')
ARCADE = '''game (
\tname "Street Fighter II: The World Warrior (World 910522)"
\treleaseyear "1991"
\tpublisher "Capcom"
\trom ( name sf2.zip size 3553061 crc 12345678 )
)
'''


class Answer:
    def __init__(self, text="", status=200, data=None):
        self.text, self.status_code, self.ok, self._data = text, status, status < 400, data
        self.content, self.encoding = text.encode(), "utf-8"

    def json(self):
        return self._data


@pytest.fixture
def facts(part, tmp_path):
    """The lists, from a stand-in for the server that writes down what it is asked."""
    made = part("facts").Facts(tmp_path / "facts", logging.getLogger("test"))
    made.asked, made.pages = [], {}

    def get(address):
        made.asked.append(address)
        return made.pages.get(next((k for k in made.pages if k in address), ""), Answer(status=404))
    made._get = get
    return made


def tree(*names, links=()):
    return Answer(data={"tree": [{"path": n, "mode": "120000" if n in links else "100644"} for n in names], "truncated": False})


def test_a_picture_is_found_by_the_name_of_the_file(facts):
    facts.pages["trees"] = tree("Named_Boxarts/Tetris (World) (Rev 1).png", "Named_Boxarts/Sonic _ Tails (Japan).png",
                                "Named_Boxarts/Zelda (USA).png", "Named_Boxarts/Zelda (Japan).png", "Named_Boxarts/Zelda (USA) (Beta).png",
                                "Named_Snaps/Tetris (World) (Rev 1).png")
    art = "Nintendo - Game Boy"
    assert facts.picture(art, "cover", "Tetris (World) (Rev 1)").endswith("/Nintendo_-_Game_Boy/master/Named_Boxarts/Tetris%20%28World%29%20%28Rev%201%29.png")
    assert "Sonic%20_%20Tails" in facts.picture(art, "cover", "Sonic & Tails (Japan)")
    assert "Named_Snaps" in facts.picture(art, "hero", "Tetris (World) (Rev 1)")
    assert "Zelda%20%28Japan%29" in facts.picture(art, "cover", "Zelda (Japan) (Rev 1)")          # its own country first
    assert "Zelda%20%28USA%29.png" in facts.picture(art, "cover", "Zelda (Europe)")               # else a finished one
    assert facts.picture(art, "cover", "Unheard of") == "" and facts.picture(art, "logo", "Tetris (World) (Rev 1)") == ""
    assert len(facts.asked) == 1                                                                  # one list for all of them


def test_a_picture_that_points_at_another(facts):
    facts.pages["trees"] = tree("Named_Boxarts/Tetris (Japan).png", links=("Named_Boxarts/Tetris (Japan).png",))
    facts.pages["raw"] = Answer("Tetris (World) (Rev 1).png")
    assert facts.picture("Nintendo - Game Boy", "cover", "Tetris (Japan)").endswith("Tetris%20%28World%29%20%28Rev%201%29.png")


def test_a_list_that_cannot_be_had_is_not_asked_for_with_every_game(facts):
    facts._get = lambda address: facts.asked.append(address)
    guesses = [facts.picture("Nintendo - Game Boy", "cover", f"{n} (USA)") for n in range(5)]
    assert guesses[0].endswith("/Named_Boxarts/0%20%28USA%29.png") and len(set(guesses)) == 5      # and the likely address is tried
    assert len(facts.asked) == 1


def test_an_old_list_is_better_than_none(facts, part):
    facts.pages["trees"] = tree("Named_Boxarts/A.png")
    assert facts.picture("Nintendo - Game Boy", "cover", "A")
    file = facts.folder / "pictures-Nintendo_-_Game_Boy.json"
    kept = json.loads(file.read_text())
    kept["at"] = time.time() - 90 * 86400
    file.write_text(json.dumps(kept))
    facts.forget()
    facts._get = lambda address: facts.asked.append(address)
    assert facts.picture("Nintendo - Game Boy", "cover", "A") and len(facts.asked) == 2


def test_facts_are_read(facts):
    facts.pages.update({"/genre/": Answer(GENRES), "/developer/": Answer(MAKERS), "/releaseyear/": Answer(GENRES.replace('genre "Puzzle"', 'releaseyear "1989"'))})
    assert facts.about("Nintendo - Game Boy", "Tetris (World) (Rev 1)") == {"genres": ["Puzzle"], "developers": ["Nintendo", "Bullet-Proof"], "release_year": 1989}
    assert facts.about("Nintendo - Game Boy", "Other") == {}


def test_arcade_files_have_short_names(facts):
    facts.pages["fbneo-split"] = Answer(ARCADE)
    facts.pages["/mame/"] = Answer('game (\n\tname "Pong"\n\tyear "1972"\n\tdeveloper "Atari"\n\trom ( name pong.zip size 1 crc 1 )\n)\n')
    assert facts.arcade("sf2") == ("Street Fighter II: The World Warrior (World 910522)", {"release_year": 1991, "publishers": ["Capcom"]}, "FBNeo - Arcade Games")
    assert facts.arcade("pong") == ("Pong", {"release_year": 1972, "publishers": ["Atari"]}, "MAME")
    assert facts.arcade("nothing") is None


def test_a_cartridge_is_told_by_its_checksum(facts, put, part):
    data = b"\x80\x37\x12\x40" + bytes(range(256)) * 16
    data = data[:len(data) & ~1]
    facts.pages["no-intro"] = Answer(NAMES % f"{zlib.crc32(data):08X}")
    art = "Nintendo - Game Boy"
    assert facts.identify(art, put("whatever.gb", data)) == "Tetris (World) (Rev 1)"
    assert facts.identify(art, put("headed.nes", b"NES\x1a" + b"\0" * 12 + data)) == "Tetris (World) (Rev 1)"
    assert facts.identify(art, put("turned.v64", part("facts")._turned(data))) == "Tetris (World) (Rev 1)"
    assert facts.identify(art, _zip(put, data)) == "Tetris (World) (Rev 1)"
    assert facts.identify(art, put("other.gb", b"something else")) == ""


def _zip(put, data) -> Path:
    file = put("packed.zip")
    with zipfile.ZipFile(file, "w") as z:
        z.writestr("readme.txt", "x")
        z.writestr("a.gb", data)
    return file


@pytest.mark.parametrize("name, data, art, number", [
    ("a.iso", b"\0" * 5000 + b"BOOT2 = cdrom0:\\SLUS_203.12;1", "Sony - PlayStation 2", "SLUS20312"),
    ("a.pbp", b"\0PBP" + b"\0" * 99 + b"SCUS_941.63", "Sony - PlayStation", "SCUS94163"),
    ("a.iso", b"\0" * 5000 + b"ULUS-10041|0000", "Sony - PlayStation Portable", "ULUS10041"),
    ("a.iso", b"GM8E01" + b"\0" * 999, "Nintendo - GameCube", "GM8E"),
    ("a.rvz", b"RVZ\x01" + b"\0" * 0x54 + b"GM8E01" + b"\0" * 99, "Nintendo - GameCube", "GM8E"),
    ("a.wbfs", b"WBFS" + b"\0" * 0x1FC + b"SB4E01" + b"\0" * 99, "Nintendo - Wii", "SB4E"),
    ("a.iso", b"\0" * 5000, "Sony - PlayStation", ""), ("a.iso", b"\0" * 5000, "Nintendo - Wii", ""),
])
def test_a_disc_is_told_by_its_number(part, put, name, data, art, number):
    assert part("facts").disc_number(put(name, data), art) == number


def test_the_name_from_the_right_country(facts, put):
    facts.pages["redump"] = Answer(DISCS)
    assert facts.identify("Nintendo - GameCube", put("x.iso", b"GM8E01" + b"\0" * 99)) == "Metroid Prime (USA)"
    assert facts.identify("Nintendo - GameCube", Path("/nowhere"), "GM8E") == "Metroid Prime (USA)"


# ── the emulators ────────────────────────────────────────────────────────────
@pytest.mark.parametrize("name, full, window", [
    ("xenia", ["--fullscreen=true", "--discord=false", "/g/a b.gb"], ["--discord=false", "/g/a b.gb"]),
    ("dolphin", ["-b", "-C", "Dolphin.Display.Fullscreen=True", "-e", "/g/a b.gb"], ["-b", "-e", "/g/a b.gb"]),
    ("pcsx2", ["-batch", "-fullscreen", "--", "/g/a b.gb"], ["-batch", "--", "/g/a b.gb"]),
    ("shadps4", ["-d", "-g", "/g/a b.gb", "--", "--fullscreen", "true"], ["-d", "-g", "/g/a b.gb"]),
    ("mame", ["-rompath", "/g", "-skip_gameinfo", "a b"], ["-rompath", "/g", "-skip_gameinfo", "-window", "a b"]),
])
def test_how_each_is_told_to_start_a_game(part, name, full, window):
    emulator = part("emulators").BY_ID[name]
    assert emulator.start(Path("/g/a b.gb"), True) == full and emulator.start(Path("/g/a b.gb"), False) == window


def where(part, name, *, sandboxed, monkeypatch):
    emulators = part("emulators")
    monkeypatch.setattr(emulators.shutil, "which", lambda c: None if sandboxed else f"/usr/bin/{c}")
    monkeypatch.setattr(emulators, "flatpak_installed", lambda app: sandboxed)
    monkeypatch.setattr(emulators, "flatpak", lambda: "/usr/bin/flatpak")
    return emulators.Where(emulators.BY_ID[name])


def test_a_flatpak_is_let_into_the_folder_of_the_game(part, monkeypatch):
    here = where(part, "ppsspp", sandboxed=True, monkeypatch=monkeypatch)
    assert here.start(["/g/a.iso"], see=[Path("/g"), Path("/g")], env={"A": "1"}) == \
        ["/usr/bin/flatpak", "run", "--filesystem=/g", "--env=A=1", "org.ppsspp.PPSSPP", "/g/a.iso"]
    here = where(part, "ppsspp", sandboxed=False, monkeypatch=monkeypatch)
    assert here.start(["/g/a.iso"], see=[Path("/g")], env={"A": "1"}) == ["/usr/bin/PPSSPPSDL", "/g/a.iso"]


def test_one_that_was_renamed_is_still_found(part, monkeypatch):
    emulators = part("emulators")
    monkeypatch.setattr(emulators.shutil, "which", lambda c: None)
    monkeypatch.setattr(emulators, "flatpak_installed", lambda app: app == "io.github.ryubing.Ryujinx")
    here = emulators.Where(emulators.BY_ID["ryujinx"])
    assert here.start([], see=[])[-1] == "io.github.ryubing.Ryujinx" and "io.github.ryubing.Ryujinx" in str(here.bios_folder)


def test_a_folder_that_was_moved_in_its_settings(part, monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    here = where(part, "pcsx2", sandboxed=False, monkeypatch=monkeypatch)
    assert here.bios_folder == tmp_path / "PCSX2/bios"
    settings = tmp_path / "PCSX2/inis/PCSX2.ini"
    settings.parent.mkdir(parents=True)
    settings.write_text("[Folders]\nBios = /elsewhere/bios\nSnapshots = snaps\n")
    assert here.bios_folder == Path("/elsewhere/bios")
    settings.write_text("[Folders]\nBios = mine\n")
    assert here.bios_folder == tmp_path / "PCSX2/mine"


def test_a_core_is_checked_before_it_is_used(part, monkeypatch, tmp_path):
    cores, folder = part("cores"), tmp_path / "cores"
    monkeypatch.setattr(cores, "SYSTEM_CORES", ())
    body = b"\x7fELF core"

    def download(url, dest, progress=None, label="", **_):
        with zipfile.ZipFile(dest, "w") as z:
            z.writestr("gambatte_libretro.so", body)
        return Path(dest)
    monkeypatch.setattr(cores, "download", download)
    listing = ["2026-12-23 00000000 gambatte_libretro.so.zip\n2026-12-23 11111111 other_libretro.so.zip\n"]
    monkeypatch.setattr(cores.requests, "get", lambda *a, **k: type("R", (), {"text": listing[0], "raise_for_status": lambda self: None})())
    with pytest.raises(StepError):
        cores.fetch_core(folder, "gambatte", Progress())
    assert cores.find_core(folder, "gambatte") is None and not list(folder.iterdir())
    listing[0] = f"2026-12-23 {zlib.crc32(body):08x} gambatte_libretro.so.zip\n"
    assert cores.fetch_core(folder, "gambatte", Progress()).read_bytes() == body
    assert cores.find_core(folder, "gambatte") == folder / "gambatte_libretro.so"
    with pytest.raises(StepError):
        cores.fetch_core(folder, "nonsense", Progress())


def packed(data: bytes) -> bytes:
    """As RetroArch writes a state."""
    chunk = zlib.compress(data)
    return b"#RZIPv\x01#" + struct.pack("<IQ", 131072, len(data)) + struct.pack("<I", len(chunk)) + chunk


def test_what_retroarch_kept_is_taken_over_once(part, put, monkeypatch, tmp_path):
    cores = part("cores")
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "home/.config"))
    assert cores.retroarch_homes() == []
    put("home/.config/retroarch/saves/Zelda.srm", b"my save")
    put("home/.config/retroarch/states/Gambatte/Zelda.state", packed(b"where I was"))
    saves, states = tmp_path / "saves", tmp_path / "states"
    assert cores.take_over(["Zelda"], saves, states, "Zelda", "gambatte") == [".srm", ".state"]
    assert (saves / "Zelda.srm").read_bytes() == b"my save" and (states / "slot1.state").read_bytes() == b"where I was"
    (saves / "Zelda.srm").write_bytes(b"newer")
    assert cores.take_over(["Zelda"], saves, states, "Zelda", "gambatte") == []
    assert (saves / "Zelda.srm").read_bytes() == b"newer"
    assert (tmp_path / "home/.config/retroarch/saves/Zelda.srm").read_bytes() == b"my save"      # theirs stays theirs


def test_a_consoles_files_are_laid_out_where_a_core_looks(part, put, tmp_path):
    cores = part("cores")
    put("bios/SCPH5501.BIN", b"one")
    put("old/iplrom.dat", b"two")
    system = tmp_path / "system"
    cores.lay_out(system, tmp_path / "bios", ["scph5501.bin", "keropi/iplrom.dat", "nothing.bin"], [tmp_path / "old"])
    assert (system / "SCPH5501.BIN").read_bytes() == b"one" and (system / "keropi/iplrom.dat").read_bytes() == b"two"
    assert not (system / "nothing.bin").exists() and (tmp_path / "bios/SCPH5501.BIN").is_file()


# ── in the library ───────────────────────────────────────────────────────────
@pytest.fixture
def library(ext, part, monkeypatch, tmp_path, put):
    """The extension with two games in it, no emulator but DuckStation and no core yet."""
    emulators, cores = part("emulators"), part("cores")
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    monkeypatch.setattr(ext.api.settings, "get", lambda key, default=None: str(tmp_path / "Games") if key == "games_folder" else default, raising=False)
    monkeypatch.setattr(emulators.shutil, "which", lambda c: "/usr/bin/duckstation-qt" if c == "duckstation-qt" else None)
    monkeypatch.setattr(emulators, "flatpak_installed", lambda app: False)
    monkeypatch.setattr(cores, "SYSTEM_CORES", ())
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    ext._looked.clear()
    discs = [put(f"psx/Seven (USA) (Disc {n}).chd") for n in (1, 2)]
    single = put("snes/Four (USA).sfc", b"x" * 100)
    games = [{**r.as_dict(), "about": {}} for r in part("roms").find_all([{"path": str(tmp_path), "system": ""}])]
    with ext.found.edit() as data:
        data.update(at=time.time(), games=games)
    ext.discs, ext.single = discs, single
    yield ext
    for store in (ext.found, ext.chosen):
        with store.edit() as data:
            data.clear()
    for key in ("emulators", "bios_ignored", "own", "full_screen", "options", "swap_buttons", "told"):
        ext.config.set(key, None)
    ext._looked.clear()


def spec(library, name):
    return next(s for s in library._games() if s["name"] == name)


def test_what_playrax_plays_itself_is_ready_and_the_rest_offers_its_emulator(library, put, part, tmp_path):
    four = spec(library, "Four")
    assert four["state"](None) == "ready" and four["runner_label"] == "Playrax · Snes9x" and four["size"] == 100
    assert [words for words, _run in four["actions"]] == ["How to play"]
    put("ps2/Ico (USA).iso")
    with library.found.edit() as data:
        data["games"] = [{**r.as_dict(), "about": {}} for r in part("roms").find_all([{"path": str(tmp_path), "system": ""}])]
    ico = spec(library, "Ico")
    assert ico["state"](None) == "missing" and ico["install_label"].endswith("PCSX2")


def test_a_bios_is_asked_for_and_any_name_will_do(library):
    seven = spec(library, "Seven")
    assert seven["gate"](None) is not None
    folder = library.missing_bios("psx", "core:swanstation")[1]
    assert folder == library.home / "BIOS"
    folder.mkdir(parents=True)
    (folder / "SCPH1001.BIN").write_bytes(b"x")
    library._looked.clear()
    assert seven["gate"](None) is None


def test_somebody_can_say_that_they_need_no_bios(library, monkeypatch):
    opened = []
    monkeypatch.setattr(library, "open_console", opened.append)
    gate = spec(library, "Seven")["gate"](None)
    assert gate[0] == "Finish setting up"
    gate[1](None)
    assert opened == ["psx"]
    library.ignore_bios("psx")
    library._looked.clear()
    assert spec(library, "Seven")["gate"](None) is None


def test_the_discs_are_given_as_a_list_or_one_by_one(library):
    library.set_usual("psx", "duckstation")
    key = spec(library, "Seven")["key"]
    plan = library.plan(key, Progress())
    listing = Path(plan.cmd[-1])
    assert plan.cmd[:3] == ["/usr/bin/duckstation-qt", "-batch", "-fullscreen"]
    assert listing.suffix == ".m3u" and listing.read_text().split("\n")[:2] == [str(d) for d in library.discs]
    library.save_launch_entry(key, {"disc": 2, "args": "-nogui 'a b'", "env": {"X": "1"}})
    library.config.set("full_screen", False)
    plan = library.plan(key, Progress())
    assert plan.cmd == ["/usr/bin/duckstation-qt", "-batch", "--", str(library.discs[1]), "-nogui", "a b"] and plan.env["X"] == "1"
    library.save_launch_entry(key, {"disc": None, "args": "", "env": {}})
    assert library.launch_entry(key) == {}


def test_the_player_is_told_what_to_play_and_how(library, part, put, monkeypatch, qapp):
    cores = part("cores")
    core = put("cores/swanstation_libretro.so")
    fetched = []
    monkeypatch.setattr(cores, "fetch_core", lambda folder, name, progress: fetched.append(name) or core)
    monkeypatch.setattr(cores, "fetch_needs", lambda *_a: None)
    put("config/retroarch/saves/Seven (USA) (Disc 1).srm", b"from before")
    put("Games/Emulation/BIOS/scph5501.bin")
    library.config.set("options", {"swanstation": {"GPU.ResolutionScale": "3"}})
    library.config.set("swap_buttons", True)
    key = spec(library, "Seven")["key"]
    look = library._look()
    assert look["colours"]["accent"].startswith("#") and look["words"]["paused"] == "Paused"
    plan = library.plan(key, Progress(), {"words": {"paused": "Paused"}})
    assert fetched == ["swanstation"] and plan.cmd[1].endswith("player/main.py")
    job = json.loads(Path(plan.cmd[2]).read_text())
    assert job["core"] == str(core) and job["content"].endswith(".m3u") and job["words"] == {"paused": "Paused"}
    assert job["options"] == {"GPU.ResolutionScale": "3"} and job["buttons"]["a"] == "south" and job["pause_away"] and not job["resume"]
    assert not job["computer"] and not job["stick_is_cross"] and job["save_name"] == "Seven (USA)"
    assert (Path(job["saves"]) / "Seven (USA).srm").read_bytes() == b"from before"
    assert (Path(job["system"]) / "scph5501.bin").is_file()
    assert Path(job["states"]).name == "swanstation"                    # a state is only its own core's
    assert library._coming[key] == (job["socket"], "swanstation") and len(job["socket"]) < 100
    assert library._saves(library_game(key))["Saves"] == Path(job["saves"])


def library_game(key: str):
    from types import SimpleNamespace
    return SimpleNamespace(extension_id="emulation", id=f"ext:emulation:{key}", name="Seven", entry={"key": key})


def test_playraxs_menu_is_the_menu_of_the_player(library, part, monkeypatch, qapp):
    session = part("session")
    running = session.Running(library, "g", "/nowhere", "swanstation")
    said = []
    monkeypatch.setattr(running, "send", lambda cmd, **more: said.append((cmd, more)))
    monkeypatch.setattr(type(library.api.ui), "game_menu", lambda _self, card="", hands=False: said.append(("menu", card, hands)) or True)
    closed = []
    monkeypatch.setattr(type(library.api.ui), "close_game_menu", lambda _self: closed.append(True))
    library.menu_wanted(running, True)
    library.menu_wanted(running, False)
    assert said == [("menu", "player", False), ("menu_ok", {}), ("menu", "player", True), ("menu_ok", {})]
    said.clear()
    game = library_game("a")
    assert running.card(game) is None                                  # nothing is known of it yet
    running.state = {"slot": 0, "slot_count": 8, "slots": [{"n": 0, "time": time.time(), "picture": ""}], "disks": 2, "disk": 0, "filter": "sharp",
                     "integer": False, "fast": False, "failed": "", "core": "SwanStation",
                     "options": [{"key": "res", "name": "Resolution", "values": [["1", "1x"], ["2", "2x"]], "value": "1", "shown": True}]}
    card = running.card(game)
    assert card.note == "Slot 1  ·  just now"
    rows = {row.id: row for row in card.page().rows}
    assert {"save", "load", "slot", "slots", "fast", "shot", "discs", "filter", "whole", "swap", "options", "restart"} <= set(rows)
    rows["slot"].turn(1)
    rows = {row.id: row for row in card.page().rows}
    assert rows["load"].dim and rows["load"].run is None and said[-1] == ("slot", {"slot": 1})
    rows["save"].run()
    assert said[-1] == ("save", {"slot": 1})
    rows["options"].rows()[0].turn(1)
    assert said[-1] == ("option", {"key": "res", "value": "2"}) and library.config.get("options") == {"swanstation": {"res": "2"}}
    rows["filter"].turn(-1)
    assert said[-1] == ("video", {"filter": "lines"}) and library.config.get("video")["filter"] == "lines"
    rows["restart"].run()
    assert said[-1] == ("reset", {}) and closed
    library.running["g"] = running
    library._menu_over_game(True)
    assert said[-1] == ("pause", {"on": True})
    library.player_gone("g")
    assert not library.running
    library.config.set("video", None)


def test_what_was_chosen_in_retroarchs_days_is_kept(library, part, monkeypatch):
    library.config.set("player_since", None)
    library.config.set("emulators", {"snes": "ra:bsnes"})
    library.config.set("told", ["retroarch", "mgba"])
    with library.chosen.edit() as data:
        data["x"] = {"emulator": "ra:swanstation"}
    library._move_over()
    assert library.config.get("emulators") == {"snes": "core:bsnes", "psx": "duckstation"}      # DuckStation has their saves
    assert library.chosen.peek()["x"] == {"emulator": "core:swanstation"} and library.config.get("told") == ["mgba"]
    library.config.set("emulators", {})
    library._move_over()
    assert library.config.get("emulators") == {}                        # only once


def test_the_emulator_can_be_chosen_for_a_system_and_for_a_game(library):
    key = spec(library, "Four")["key"]
    assert library.way_of(key, "snes") == "core:snes9x"
    library.set_usual("snes", "core:bsnes")
    assert library.way_of(key, "snes") == "core:bsnes"
    library.save_launch_entry(key, {"emulator": "core:mesen-s"})
    assert library.way_of(key, "snes") == "core:mesen-s" and library.usual("snes") == "core:bsnes"
    library.save_launch_entry(key, {"emulator": "something that is gone"})
    assert library.way_of(key, "snes") == "core:bsnes"
    library.set_usual("snes", "")
    assert library.usual("snes") == "core:snes9x"


def test_an_emulator_of_their_own(library, put):
    mine = put("apps/Duck.AppImage")
    mine.chmod(0o755)
    library.config.set("own", {"duckstation": str(mine)})
    library.set_usual("psx", "duckstation")
    library._looked.clear()
    assert library.plan(spec(library, "Seven")["key"], Progress()).cmd[0] == str(mine)


def test_an_emulator_that_flathub_has_not_comes_from_its_makers(part, put, monkeypatch, tmp_path):
    emulators = part("emulators")
    monkeypatch.setattr(emulators.shutil, "which", lambda c: None)
    monkeypatch.setattr(emulators, "flatpak_installed", lambda app: False)
    kept = tmp_path / "programs"
    assert not emulators.Where(emulators.BY_ID["vita3k"], kept=kept).here
    name = f"Vita3K-{emulators.machine()}.AppImage"
    said = {"assets": [{"name": "Vita3K-windows.zip", "browser_download_url": "no"}, {"name": name, "browser_download_url": "https://github.com/x"}]}
    monkeypatch.setattr(emulators.requests, "get", lambda *a, **k: type("A", (), {"json": lambda _s: said, "raise_for_status": lambda _s: None})())
    monkeypatch.setattr(emulators, "download", lambda url, dest, *_a, **_k: Path(dest).write_bytes(b"app") and Path(dest))
    emulators.install(emulators.BY_ID["vita3k"], Progress(), kept)
    here = emulators.Where(emulators.BY_ID["vita3k"], kept=kept)
    assert here.command == [str(kept / "vita3k" / name)] and (kept / "vita3k" / name).stat().st_mode & 0o100


def test_the_consoles_software_is_put_in_by_the_emulator(part, monkeypatch, tmp_path):
    emulators, ran = part("emulators"), []
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setattr(emulators, "run", lambda cmd, *_a, **_k: ran.append(cmd))
    here = where(part, "vita3k", sandboxed=False, monkeypatch=monkeypatch)
    with pytest.raises(StepError, match="Vita3K did not take the file"):
        emulators.install_firmware(here, tmp_path / "PSVUPDAT.PUP", Progress())
    (tmp_path / "data/Vita3K/Vita3K/vs0").mkdir(parents=True)
    emulators.install_firmware(here, tmp_path / "PSVUPDAT.PUP", Progress())
    assert ran[-1] == ["/usr/bin/Vita3K", "--firmware", str(tmp_path / "PSVUPDAT.PUP")]


def test_a_vita_game_says_what_it_is(part, put, monkeypatch, tmp_path):
    emulators, roms = part("emulators"), part("roms")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    with zipfile.ZipFile(put("psvita/PCSA00017.vpk"), "w") as z:
        z.writestr("sce_sys/param.sfo", param_sfo(TITLE="Gravity Rush", TITLE_ID="PCSA00017"))
    found_ = roms.find_all([{"path": str(tmp_path / "psvita")}])
    assert [(r.system, r.name) for r in found_] == [("psvita", "Gravity Rush")]
    file = Path(found_[0].path)
    assert emulators.BY_ID["vita3k"].start(file, True) == ["-F", str(file)]                          # it installs it first
    (tmp_path / "data/Vita3K/Vita3K/ux0/app/PCSA00017").mkdir(parents=True)
    assert emulators.BY_ID["vita3k"].start(file, True) == ["-F", "--frontend", "sdl", "-r", "PCSA00017"]


def test_an_archive_is_unpacked_for_those_that_open_none(library, part):
    file = library.single.parent / "Packed (USA).zip"
    with zipfile.ZipFile(file, "w") as z:
        z.writestr("readme.txt", "x")
        z.writestr("Packed.bin", b"x" * 50)
        z.writestr("Packed.cue", 'FILE "Packed.bin" BINARY\n')
    rom = {"key": "psx-packed", "system": "psx", "path": str(file)}
    assert library._what_to_open(rom, {}, Progress(), zips=False, discs=True).name == "Packed.cue"
    assert library._what_to_open(rom, {}, Progress(), zips=True, discs=True) == file
    with zipfile.ZipFile(file, "w") as z:
        z.writestr("readme.txt", "x")
    import os
    os.utime(file, (time.time() + 60, time.time() + 60))
    with pytest.raises(StepError):
        library._what_to_open(rom, {}, Progress(), zips=False, discs=True)


def test_a_file_that_is_gone_is_said_to_be(library):
    key = spec(library, "Four")["key"]
    library.single.unlink()
    with pytest.raises(StepError, match="Four"):
        library.plan(key, Progress())


def test_parts_of_arcade_machines_are_no_games(ext, part, monkeypatch):
    roms = part("roms")
    monkeypatch.setattr(ext.facts, "arcade", lambda short: ("Street Fighter II (World)", {"release_year": 1991}, "MAME") if short == "sf2" else None)
    rom = lambda name: roms.Rom(name, "arcade", f"/a/{name}.zip", name, name)
    assert ext._describe(rom("neogeo")) is None
    known = ext._describe(rom("sf2"))
    assert (known["name"], known["about"], known["art"]) == ("Street Fighter II", {"release_year": 1991}, "MAME")
    assert ext._describe(rom("unheard"))["name"] == "unheard"


def test_a_badly_named_file_gets_its_name_once(ext, part, monkeypatch):
    roms, asked = part("roms"), []
    monkeypatch.setattr(ext.facts, "known", lambda art, stem: False)
    monkeypatch.setattr(ext.facts, "about", lambda art, stem: {})
    monkeypatch.setattr(ext.facts, "identify", lambda art, file, number="": asked.append(file) or "Tetris (World) (Rev 1)")
    rom = roms.Rom("gb-1", "gb", "/g/game0031.gb", "Game0031", "game0031", size=5)
    first = ext._describe(rom)
    assert first["name"] == "Tetris" and first["stem"] == "Tetris (World) (Rev 1)"
    again = ext._describe(rom, first)
    assert again["name"] == "Tetris" and len(asked) == 1
    rom.size = 6
    ext._describe(rom, first)
    assert len(asked) == 2


def test_two_copies_of_a_game_can_be_told_apart(manager, ext):
    apart = importlib.import_module(type(ext).__module__).tell_apart
    games = [{"system": s, "name": "Tetris", "stem": stem} for s, stem in
             (("gb", "Tetris (World) (Rev 1)"), ("gb", "Tetris (Japan)"), ("nes", "Tetris (USA)"))]
    apart(games)
    assert [g["name"] for g in games] == ["Tetris (World) (Rev 1)", "Tetris (Japan)", "Tetris"]


def test_its_pages_can_be_drawn(library, qapp):
    page = library._settings_page(None)
    assert page.sizeHint().height() > 100
    game = spec(library, "Seven")["properties"][0][1](None, None)
    assert game.sizeHint().height() > 100
    page.deleteLater()
    game.deleteLater()


# ── the way in ───────────────────────────────────────────────────────────────
@pytest.fixture
def fresh(ext, monkeypatch, tmp_path):
    """The extension as somebody has it who has never used it, with nothing installed."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "home/.config"))
    monkeypatch.setattr(ext.api.settings, "get", lambda key, default=None: str(tmp_path / "Games") if key == "games_folder" else default, raising=False)
    here: set[str] = set()
    monkeypatch.setattr(ext, "ready", lambda way: way in here)
    opened = []
    monkeypatch.setattr(type(ext.api.ui), "open_path", lambda _self, path: opened.append(Path(path)))
    monkeypatch.setattr(ext, "search", lambda: None)
    before = ext.config.get("folders")
    ext.config.set("folders", [])
    ext.found.set({})
    ext._looked.clear()
    ext.here, ext.opened = here, opened
    yield ext
    ext.config.set("folders", before or [])
    ext.config.set("told", [])
    ext.config.set("bios_ignored", [])
    ext.config.set("emulators", None)
    ext.found.set({})
    ext._looked.clear()


def test_every_console_is_explained(part, manager):
    guide, systems, emulators = part("guide"), part("systems"), part("emulators")
    for system in systems.SYSTEMS:
        said = guide.what_a_game_is(system)
        assert said and "emu_" not in said and "{" not in said, (system.id, said)
    assert "Leave the name" in guide.what_a_game_is(systems.BY_ID["arcade"]) and ".cue" in guide.what_a_game_is(systems.BY_ID["psx"])
    assert "take it out" in guide.what_a_game_is(systems.BY_ID["switch"])
    assert all(set(keys) <= {"leave", "menu", "save", "load"} for keys in emulators.KEYS.values())
    for emulator in emulators.EMULATORS:
        for text in (f"emu_pad_{emulator.pad}", "emu_pad_player", *([f"emu_first_{emulator.first}"] if emulator.first else [])):
            for language in ("en", "es"):
                assert text in json.loads((Path(guide.__file__).parent / f"locales/{language}.json").read_text()), text
    assert guide.keys_of("core:snes9x")[0] == ("Open the menu", "Esc") and guide.keys_of("pcsx2")[1] == ("Leave the game", "In the menu")
    assert guide.keys_of("cemu") == [] and guide.either(["a"]) == "a" and guide.either(["a", "b", "c"]) == "a, b or c"


def test_where_games_go(fresh, tmp_path):
    home = tmp_path / "Games/Emulation"
    assert fresh.folder_for("megadrive") == home / "Mega Drive - Genesis"
    fresh.open_games_folder("megadrive")
    assert fresh.opened == [home / "Mega Drive - Genesis"] and fresh.opened[0].is_dir()
    assert fresh.folders == [{"path": str(home), "system": ""}]              # the one with all of them, once
    fresh.open_games_folder("psx")
    assert fresh.folders == [{"path": str(home), "system": ""}] and (home / "PlayStation").is_dir()
    # Somebody's own folder of systems is used as they have it, short names and all.
    (tmp_path / "roms/snes").mkdir(parents=True)
    fresh.config.set("folders", [{"path": str(tmp_path / "roms"), "system": ""}])
    assert fresh.folder_for("snes") == tmp_path / "roms/snes" and fresh.folder_for("gba") == tmp_path / "roms/gba"
    (tmp_path / "discs").mkdir()
    fresh.config.set("folders", [{"path": str(tmp_path / "discs"), "system": "ps2"}])
    assert fresh.folder_for("ps2") == tmp_path / "discs"


def test_files_in_the_wrong_place_are_explained(part, put, tmp_path):
    roms, systems = part("roms"), part("systems")
    for name in ("snes/Good.sfc", "snes/Packed.rar", "snes/Other.gba", "snes/Strange.doc", "snes/notes.txt", "snes/Good.srm", "snes/.hidden"):
        put(name)
    assert roms.strangers(tmp_path / "snes", systems.BY_ID["snes"]) == [("Other.gba", "gba"), ("Packed.rar", "archive"), ("Strange.doc", "")]
    put("psx/A.cue", 'FILE "A.bin" BINARY\n')
    put("psx/A.bin")
    put("psx/B.zip")
    assert roms.strangers(tmp_path / "psx", systems.BY_ID["psx"]) == [] and roms.strangers(tmp_path / "none", systems.BY_ID["psx"]) == []
    put("ps2/C.zip")
    assert roms.strangers(tmp_path / "ps2", systems.BY_ID["ps2"]) == [("C.zip", "archive")]


def test_the_steps_mark_themselves(fresh, part, put, qapp, monkeypatch, tmp_path):
    guide = part("guide")
    bios = tmp_path / "bios"
    bios.mkdir()
    monkeypatch.setattr(part("emulators").Where, "bios_folder", property(lambda _self: bios))
    fresh.config.set("emulators", {"psx": "duckstation"})
    window = guide.ConsoleWindow(fresh, "psx")
    done = lambda: [not step.mark.pixmap().isNull() for step in (window.games, window.emulator, window.bios)]    # noqa: E731
    try:
        assert "Looking through" in window.games.text.text() and not window.games.turning.isHidden(), "nobody has looked yet, so it is not said that there is nothing"
        window._looked = True
        window.refresh()
        assert window.games.turning.isHidden()
        assert done() == [False] * 3 and "Games/Emulation/PlayStation" in window.games.text.text() and "Install" in window.emulator.buttons.children()[1].text()
        assert "Once DuckStation is installed" in window.bios.hint.text()
        fresh.here.add("duckstation")
        fresh.found.set({"games": [{"key": "a", "system": "psx", "name": "A", "path": "/a"}]})
        fresh._looked.clear()
        window.refresh()
        assert done() == [True, True, False] and "scph5501.bin" in window.bios.hint.text() and "Automatic Mapping" in window.emulator.hint.text()
        assert fresh.standing_of("psx")[0] == "bios"
        put("bios/scph5501.bin")
        fresh._looked.clear()
        window.refresh()
        assert done() == [True] * 3 and fresh.standing_of("psx") == ("", "ready to play, with DuckStation")
    finally:
        window.close()
        window.deleteLater()


def test_a_console_is_found_by_any_of_its_names(fresh, part, qapp):
    dialog = part("guide").ChooseConsole(fresh)
    try:
        shown = lambda: [s.id for _h, _b, chips in dialog._groups for s, one in chips if not one.isHidden()]    # noqa: E731
        assert len(shown()) > 62                                             # the well-known ones are there twice
        dialog.search.setText("genesis")
        assert shown() == ["megadrive"]
        dialog.search.setText("ps1")
        assert shown() == ["psx"]
        dialog.search.setText("toaster")
        assert shown() == [] and not dialog.nothing.isHidden()
        dialog._take("psx")
        assert dialog.system == "psx"
    finally:
        dialog.deleteLater()


def test_the_way_out_is_said_before_the_first_game(fresh, part, monkeypatch):
    guide, said, answer = part("guide"), [], [False]
    monkeypatch.setattr(guide, "HowTo", lambda name, way, _parent, **_k: said.append(name) or type("D", (), {"exec": lambda _self: 0, "not_now": not answer[0]})())
    monkeypatch.setattr(type(fresh.api), "window", property(lambda _self: object()))
    assert not fresh._tell_how("core:snes9x") and fresh.has_told("core:snes9x")              # called off, and read all the same
    answer[0] = True
    assert fresh._tell_how("core:snes9x") and fresh._tell_how("core:gambatte") and said == ["Playrax"]
    assert fresh._tell_how("mgba") and said[-1] == "mGBA"


def test_a_game_that_is_over_at_once_is_not_left_at_that(fresh, monkeypatch):
    from types import SimpleNamespace
    told = []
    monkeypatch.setattr(type(fresh.api.ui), "toast", lambda _self, text, *_a, action=None, **_k: told.append((text, action[0])))
    fresh.found.set({"games": [{"key": "a", "system": "psx", "name": "Alpha", "path": "/a"}]})
    game = SimpleNamespace(extension_id="emulation", id="ext:emulation:a", entry={"key": "a"})
    fresh._stopped(game, 0, 300)
    fresh._stopped(SimpleNamespace(extension_id="other", id="x", entry={}), 0, 1)
    fresh._stopping(game)
    fresh._stopped(game, -15, 1)                                                          # that was Stop
    assert told == []
    fresh._stopped(game, 1, 2)
    assert "Alpha was over at once. Playrax" in told[0][0] and told[0][1] == "What can I do?"


# ── files from the console ───────────────────────────────────────────────────
def test_every_source_is_known_and_says_something(part):
    from playrax.api import tr
    systems, official = part("systems"), part("official")
    used = {b.free for system in systems.SYSTEMS for b in system.bios if b.free}
    assert used == set(official.SOURCES)
    for source in used:
        for key in (f"emu_free_{source}", f"emu_free_{source}_how"):
            assert tr(key) != key
        assert official.SOURCES[source].page.startswith("http")
    assert all(b.guide.startswith("https://") for system in systems.SYSTEMS for b in system.bios if b.guide)


def test_sonys_page_leads_to_sonys_file_and_nowhere_else(part, tmp_path, monkeypatch):
    official, asked = part("official"), []
    number = "a2b60b6ac1d2e49e230144345616927c"
    good = f"http://dus01.ps3.update.playstation.net/update/ps3/image/us/2026_0318_{number}/PS3UPDAT.PUP"
    page = [f'<a href="http://example.com/update/ps3/image/us/2026_0318_{number}/PS3UPDAT.PUP">x</a> <a href="{good}">Download</a>']
    monkeypatch.setattr(official.requests, "get", lambda *_a, **_k: type("A", (), {"text": page[0], "raise_for_status": lambda _s: None})())
    monkeypatch.setattr(official, "download", lambda url, dest, *_a, checksum="", **_k: asked.append((url, checksum)) or dest)
    assert official.ps3_software(tmp_path, Progress()) == tmp_path / "PS3UPDAT.PUP" and asked == [(good, number)]
    page[0] = page[0].split(" <a")[0]
    with pytest.raises(StepError):
        official.ps3_software(tmp_path, Progress())


def test_open_bios_is_asked_for_elsewhere_when_one_place_is_away(part, tmp_path, monkeypatch):
    official, asked = part("official"), []

    def download(url, dest, *_a, checksum="", **_k):
        asked.append(checksum)
        if len(asked) < 3:
            raise StepError("away")
        return dest
    monkeypatch.setattr(official, "download", download)
    assert official.open_bios(tmp_path, Progress()) == tmp_path / "openbios.bin" and asked == [official.OPENBIOS_SHA] * 3


def test_what_can_be_had_is_offered_and_what_cannot_is_said(fresh, part, qapp, monkeypatch, tmp_path):
    guide = part("guide")
    monkeypatch.setattr(part("emulators").Where, "bios_folder", property(lambda _self: tmp_path / "bios"))
    fresh.here.update(("duckstation", "pcsx2", "rpcs3", "core:px68k", "core:puae"))
    fetched = []
    monkeypatch.setattr(fresh, "fetch_bios", lambda way, source: fetched.append((way, source)))

    def bios(system):
        window = guide.ConsoleWindow(fresh, system)
        window._timer.stop()
        try:
            words = [window.bios.flow.itemAt(i).widget() for i in range(window.bios.flow.count())]
            first = words[0].text()
            if first.startswith("Get "):
                words[0].click()
            return first, [w.text() for w in words], window.bios.text.text() + " " + window.bios.hint.text()
        finally:
            window.close()
            window.deleteLater()
    first, _all, said = bios("ps3")
    assert first == "Get it from Sony" and "unconventional" not in said
    first, _all, said = bios("psx")
    assert first == "Get OpenBIOS" and "scph5501.bin" in said
    assert fetched == [("rpcs3", "ps3"), ("duckstation", "openbios")]
    first, every, said = bios("ps2")
    assert first == "PCSX2's guide" and not [b for b in every if b.startswith("Get ")] and "Sony does not give it out" in said and "unconventional means" in said
    first, _all, said = bios("x68000")
    assert first == "Get it from Sharp" and "cgrom.dat is needed as well" in said
    first, _all, said = bios("amigacd32")
    assert first == "Amiga Forever's page" and "kick40060.CD32" in said


def test_the_playstations_own_is_taken_out_of_the_ps3s_software(fresh, part, put, monkeypatch, tmp_path):
    guide, where = part("guide"), part("emulators").Where
    monkeypatch.setattr(where, "bios_folder", property(lambda _self: tmp_path / "bios"))
    monkeypatch.setattr(where, "folder", lambda _self, *parts: (tmp_path / "rpcs3").joinpath(*parts))
    fresh.here.add("duckstation")
    window = guide.ConsoleWindow(fresh, "psx")
    window._timer.stop()
    try:
        assert "Set up the PlayStation 3 too" in window.bios.hint.text()
        put("rpcs3/dev_flash/ps1emu/ps1_rom.bin", b"the original")
        window.refresh()
        take = window.bios.flow.itemAt(0).widget()
        assert take.text() == "Take the original from the PS3's software" and "on this computer already" in window.bios.hint.text()
        take.click()
        assert (tmp_path / "bios/ps1_rom.bin").read_bytes() == b"the original" and window.bios.text.text() == "It is there."
    finally:
        window.close()
        window.deleteLater()


def test_an_atari_st_needs_nothing_from_the_console(part):
    system = part("systems").BY_ID["atarist"]
    assert system.play[0] == "core:hatarib" and all("core:hatarib" in b.but for b in system.bios)


def test_how_to_play_is_said_once_however_it_is_closed(manager, monkeypatch):
    """Closed with the cross it counted as a no: the game did not start, and it was said again before the next one."""
    import importlib
    from types import SimpleNamespace
    ext = manager.extensions["emulation"].instance
    guide = importlib.import_module("playrax_ext_emulation.guide")
    monkeypatch.setattr(type(ext.api), "window", property(lambda _s: SimpleNamespace()), raising=False)
    shown = []

    class Said:
        not_now = False

        def __init__(self, *_a, **_k):
            shown.append(self)

        def exec(self):
            return 0                                         # the cross, or Escape
    monkeypatch.setattr(guide, "HowTo", Said)
    before = ext.config.get("told")
    try:
        ext.config.set("told", [])
        assert ext._tell_how("core:fceumm") and ext._tell_how("core:snes9x") and len(shown) == 1
        ext.config.set("told", [])
        Said.not_now = True
        assert not ext._tell_how("core:fceumm") and ext._tell_how("core:fceumm") and len(shown) == 2, "not now is not now, and the next time it starts"
    finally:
        ext.config.set("told", before)


def test_a_folder_that_came_during_a_search_is_not_called_empty(manager, qapp, monkeypatch, tmp_path):
    import time
    ext = manager.extensions["emulation"].instance
    alerts, toasts = [], []
    monkeypatch.setattr(ext.api.ui, "alert", lambda *a, **_k: alerts.append(a))
    monkeypatch.setattr(ext.api.ui, "toast", lambda *a, **_k: toasts.append(a))
    (tmp_path / "nes").mkdir()
    (tmp_path / "nes" / "Lantern.nes").write_bytes(b"NES\x1a" + b"x" * 4000)
    before = ext.config.get("folders")

    def over():
        end = time.monotonic() + 8
        while (ext.searching or ext._again) and time.monotonic() < end:
            qapp.processEvents()
            time.sleep(0.01)
        qapp.processEvents()
    try:
        over()
        ext.config.set("folders", [])
        ext.search()
        assert ext.searching
        ext._told_nothing, ext._left_waiting = tmp_path / "nes", "nes"
        ext._look_in(tmp_path / "nes")
        ext.search()
        over()
        assert not alerts and ext.count().get("nes") == 1 and ext.so_far == {"nes": 1}
        assert len(toasts) == 1 and "1" in toasts[0][0], "its window was closed meanwhile, so it is said"
    finally:
        ext.config.set("folders", before or [])
        ext.search()
        over()
