"""The recompiled games and ports Playrax knows, and what each one needs.

Every entry is somebody else's project on GitHub. Playrax downloads what that
project releases and nothing else: no game files, ever. The file of the game
is the one the person has, and the checksums here are the ones the projects
themselves name, so that a wrong one is said before anything is downloaded.
"""

from __future__ import annotations

from dataclasses import dataclass, field

N64, GAMECUBE = "N64", "GameCube"

#: How the game gets its file:
STORE = "store"         # a copy where the recompiled game keeps the one it has checked
COPY = "copy"           # a copy beside the program, where it looks or its file dialog opens
ARGUMENT = "argument"   # named on the command line until the game has made its own files from it
INGAME = "ingame"       # the game asks for it itself


@dataclass(frozen=True)
class Port:
    key: str
    name: str
    project: str                              # what the port calls itself
    repo: str                                 # owner/name on GitHub
    asset: str                                # which file of a release is the one for Linux
    year: int = 0
    genres: tuple[str, ...] = ()
    console: str = N64
    wanted: str = ""                          # which version of the game it takes, in words
    sums: dict[str, str] = field(default_factory=dict)      # checksum (MD5 or SHA-1) -> what that is
    header: tuple[str, str] | None = None     # (name in the ROM, country letter), where no checksum is published
    give: str = INGAME
    place: str = ""                           # where its copy goes, for STORE (a whole path) and COPY/ARGUMENT (a name)
    made: tuple[str, ...] = ()                # files that say the game has already made its own from the ROM
    saves: tuple[str, ...] = ()               # where it saves, outside the folder it is installed in
    keeps: tuple[str, ...] = ()               # what in its own folder is the person's, and stays through updates and uninstalling
    art: tuple[str, str] | None = None        # (console, name) of its box picture at thumbnails.libretro.com
    program: str = ""                         # what the program is called, where that is not the project's name


def _recompiled(key: str, name: str, project: str, repo: str, asset: str, game_id: str, **more) -> Port:
    """A game made with N64: Recompiled. Its checked copy of the ROM and its saves are in ``~/.config/<project>``."""
    home = f"~/.config/{project.replace(' ', '')}"
    return Port(key, name, project, repo, asset, give=STORE, place=f"{home}/{game_id}.z64", saves=(f"{home}/saves",), **more)


_NINTENDO = "Nintendo - Nintendo 64"
_SM64_US = "9bef1128717f958171a4afac3ed78ee2bb4e86ce"
_MK64 = "579c48e211ae952530ffc8738709f078d5dd215e"

_OOT = ("328a1f1beba30ce5e178f031662019eb32c5f3b5 cfbb98d392e4a9d39da8285d10cbef3974c2f012 0227d7c0074f2d0ac935631990da8ec5914597b4 "
        "f46239439f59a2a594ef83cf68ef65043b1bffe2 cee6bc3c2a634b41728f2af8da54d9bf8cc14099 079b855b943d6ad8bd1eb026c0ed169ecbdac7da "
        "50bebedad9e0f10746a52b07239e47fa6c284d03 cfecfdc58d650e71a200c81f033de4e6d617a9f6 ad69c91157f6705e8ab06c79fe08aad47bb57ba7 "
        "d3ecb253776cd847a5aa63d859d8c89a2f37b364 41b3bdc48d98c48529219919015a1af22f5057c2 c892bbda3993e66bd0d56a10ecd30b1ee612210f "
        "dbfc81f655187dc6fefd93fa6798face770d579d fa5f5942b27480d60243c2d52c0e93e26b9e6b86 b82710ba2bd3b4c6ee8aa1a7e9acf787dfc72e9b "
        "8b5d13aac69bfbf989861cfdc50b1d840945fc1d 0769c84615422d60f16925cd859593cdfa597f84 2ce2d1a9f0534c9cd9fa04ea5317b80da21e5e73 "
        "dd14e143c4275861fe93ea79d0c02e36ae8c6c2f").split()

PORTS: tuple[Port, ...] = (
    _recompiled("zelda_mm", "The Legend of Zelda: Majora's Mask", "Zelda64Recompiled", "Zelda64Recomp/Zelda64Recomp",
                r"-Linux-X64\.zip$", "mm.n64.us.1.0", year=2000, genres=("Adventure",), wanted="North American (US 1.0)",
                sums={"d6133ace5afaa0882cf214cf88daba39e266c078": "US 1.0"},
                art=(_NINTENDO, "Legend of Zelda, The - Majora's Mask (USA)")),
    _recompiled("banjo_kazooie", "Banjo-Kazooie", "BanjoRecompiled", "BanjoRecomp/BanjoRecomp", r"-Linux-X64\.tar\.gz$",
                "bk.n64.us.1.0", year=1998, genres=("Platform",), wanted="North American 1.0",
                sums={"1fe1632098865f639e22c11b9a81ee8f29c75d7a": "US 1.0"}, art=(_NINTENDO, "Banjo-Kazooie (USA) (Rev 1)")),
    _recompiled("starfox64", "Star Fox 64", "StarfoxRecompiled", "sonicdcer/Starfox64Recomp", r"-Linux-X64-Release\.zip$",
                "sf64.n64.us.1.1", year=1997, genres=("Shooter",), wanted="North American 1.1 (Rev A)",
                sums={"09f0d105f476b00efa5303a3ebc42e60a7753b7a": "US 1.1"}, art=(_NINTENDO, "Star Fox 64 (USA)")),
    _recompiled("mariokart64", "Mario Kart 64", "MarioKart64Recompiled", "sonicdcer/MarioKart64Recomp", r"-Linux-X64-Release\.zip$",
                "mk64.us", year=1997, genres=("Racing",), wanted="North American", sums={_MK64: "US"}, art=(_NINTENDO, "Mario Kart 64 (USA)")),
    _recompiled("goemon", "Mystical Ninja Starring Goemon", "Goemon64Recompiled", "klorfmorf/Goemon64Recomp", r"-Linux-X64-Release\.zip$",
                "mnsg.us", year=1998, genres=("Adventure", "Platform"), wanted="North American",
                header=("MYSTICAL NINJA", "E"), art=(_NINTENDO, "Mystical Ninja Starring Goemon (USA)")),
    Port("zelda_oot", "The Legend of Zelda: Ocarina of Time", "Ship of Harkinian", "HarbourMasters/Shipwright", r"\.appimage$",
         year=1998, genres=("Adventure",), wanted="a supported version (most retail ones, also Master Quest)",
         sums={s: "supported" for s in _OOT}, give=ARGUMENT, place="oot.z64",
         made=("oot.o2r", "oot-mq.o2r", "~/.local/share/soh/oot.o2r", "~/.local/share/soh/oot-mq.o2r"),
         saves=("~/.local/share/soh/Save",), keeps=("oot.o2r", "oot-mq.o2r", "Save", "shipofharkinian.json", "mods"),
         art=(_NINTENDO, "Legend of Zelda, The - Ocarina of Time (USA)")),
    Port("zelda_mm_2ship", "The Legend of Zelda: Majora's Mask (2 Ship)", "2 Ship 2 Harkinian", "2ship2harkinian/2ship2harkinian",
         r"-Linux\.zip$", year=2000, genres=("Adventure",), wanted="North American (cartridge 1.0 or GameCube)",
         sums={"d6133ace5afaa0882cf214cf88daba39e266c078": "US 1.0", "9743aa026e9269b339eb0e3044cd5830a440c1fd": "US GameCube"},
         give=ARGUMENT, place="mm.z64", made=("mm.o2r", "~/.local/share/2s2h/mm.o2r"), saves=("~/.local/share/2s2h/Save",),
         keeps=("mm.o2r", "Save", "2ship2harkinian.json", "mods"), art=(_NINTENDO, "Legend of Zelda, The - Majora's Mask (USA)")),
    Port("starship", "Star Fox 64 (Starship)", "Starship", "HarbourMasters/Starship", r"-Linux\.zip$", year=1997, genres=("Shooter",),
         wanted="North American 1.0 or 1.1", sums={"d8b1088520f7c5f81433292a9258c1184afa1457": "US 1.0",
                                                    "09f0d105f476b00efa5303a3ebc42e60a7753b7a": "US 1.1"},
         give=COPY, place="baserom.us.z64", keeps=("sf64*.o2r", "*.sav", "*.cfg.json", "Save", "mods"),
         art=(_NINTENDO, "Star Fox 64 (USA)")),
    Port("spaghettikart", "Mario Kart 64 (SpaghettiKart)", "SpaghettiKart", "HarbourMasters/SpaghettiKart", r"linux.*\.zip$",
         year=1997, genres=("Racing",), wanted="North American", sums={_MK64: "US"}, give=COPY, place="baserom.us.z64",
         keeps=("mk64.o2r", "*.sav", "*.cfg.json", "Save", "mods"), art=(_NINTENDO, "Mario Kart 64 (USA)")),
    Port("ghostship", "Super Mario 64 (Ghostship)", "Ghostship", "HarbourMasters/Ghostship", r"-Linux\.zip$", year=1996,
         genres=("Platform",), wanted="North American or Japanese", sums={_SM64_US: "US", "8a20a5c83d6ceb0f0506cfc9fa20d8f438cafe51": "JP"},
         give=COPY, place="baserom.us.z64", keeps=("sm64.o2r", "*.sav", "*.cfg.json", "Save", "mods"),
         art=(_NINTENDO, "Super Mario 64 (Europe) (En,Fr,De)")),
    Port("sm64coopdx", "Super Mario 64 (sm64coopdx, online)", "sm64coopdx", "coop-deluxe/sm64coopdx", r"sm64coopdx_Linux\.zip$",
         year=1996, genres=("Platform",), wanted="North American", sums={"20b854b239203baf6c961b850a4a51a2": "US"}, give=COPY,
         place="baserom.us.z64", saves=("~/.local/share/sm64coopdx",), art=(_NINTENDO, "Super Mario 64 (Europe) (En,Fr,De)")),
    Port("perfect_dark", "Perfect Dark", "Perfect Dark port", "perfect-dark-pc-port/perfect_dark", r"x86_64-linux\.tar\.gz$",
         year=2000, genres=("Shooter",), wanted="North American 1.1 (ntsc-final)", sums={"e03b088b6ac9e0080440efed07c1e40f": "US 1.1"},
         give=COPY, program="pd.x86_64", place="data/pd.ntsc-final.z64", saves=("~/.local/share/perfectdark",), keeps=("eeprom.bin", "pd.ini", "saves"),
         art=(_NINTENDO, "Perfect Dark (USA)")),
    Port("dusklight", "The Legend of Zelda: Twilight Princess", "Dusklight", "TwilitRealm/dusklight", r"linux-x86_64\.AppImage$",
         year=2006, genres=("Adventure",), console=GAMECUBE, wanted="your own GameCube or Wii disc image (not the Korean one)",
         art=("Nintendo - GameCube", "Legend of Zelda, The - Twilight Princess (USA)")),
)

BY_KEY = {port.key: port for port in PORTS}
