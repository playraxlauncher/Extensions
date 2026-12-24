"""The consoles, handhelds and computers: what their games look like as files, and what can play them.

``folders`` are the names people – and other programs: RetroPie, Batocera,
EmulationStation DE – give the folder for a system. ``endings`` count inside
such a folder; ``alone`` are those that can be no other system's and are
recognised anywhere. ``play`` is what can run it, best first: an emulator by
its name in ``emulators.py``, or ``ra:`` and the name of a RetroArch core.
``art`` is what the libretro project calls the system, which is where names,
pictures and facts are looked up.
"""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Bios:
    """A file from the machine itself that a game does not start without – or that is only better to have."""

    names: tuple[str, ...]                 # any one of these, in the folder the emulator has for them
    needed: bool = True
    where: str = "ra"                      # who wants it: "ra" for RetroArch, or an emulator's name
    called: str = ""                       # what to say is missing, where a file name says nothing
    inside: bool = False                   # it is not put in a folder, but given to the emulator in its own window
    free: str = ""                         # where it is to be had without a console: one of ``official.SOURCES``
    guide: str = ""                        # a page of the emulator's own makers on getting it from the console
    but: tuple[str, ...] = ()              # ways to play that do without


@dataclass(frozen=True)
class System:
    id: str
    name: str
    maker: str
    folders: tuple[str, ...]
    endings: tuple[str, ...]
    play: tuple[str, ...]
    art: str = ""
    alone: tuple[str, ...] = ()
    bios: tuple[Bios, ...] = ()
    zipped: bool = True                    # whether a .zip or .7z here is a game
    discs: bool = False
    layout: str = "files"                  # "files", or how a game is a folder: "ps3", "ps4", "wiiu", "scummvm", "dos"


ZIPS = (".zip", ".7z")
CD = (".cue", ".chd", ".m3u", ".iso", ".ccd", ".mds", ".toc")

SYSTEMS: tuple[System, ...] = (
    # ── Nintendo ──
    System("nes", "NES", "Nintendo", ("nes", "famicom", "fc", "nintendo entertainment system"), (".nes", ".unf", ".unif"),
           ("ra:mesen", "ra:nestopia", "ra:fceumm"), "Nintendo - Nintendo Entertainment System", (".nes", ".unf", ".unif")),
    System("fds", "Famicom Disk System", "Nintendo", ("fds", "famicom disk system"), (".fds", ".qd"), ("ra:mesen", "ra:nestopia"),
           "Nintendo - Family Computer Disk System", (".fds",), (Bios(("disksys.rom",)),)),
    System("snes", "Super Nintendo", "Nintendo", ("snes", "sfc", "snesna", "super nintendo", "super famicom", "super nintendo entertainment system"),
           (".sfc", ".smc", ".swc", ".fig"), ("ra:snes9x", "ra:bsnes", "ra:mesen-s"), "Nintendo - Super Nintendo Entertainment System",
           (".sfc", ".smc")),
    System("n64", "Nintendo 64", "Nintendo", ("n64", "nintendo 64"), (".z64", ".n64", ".v64"), ("ra:mupen64plus_next", "rmg", "ra:parallel_n64"),
           "Nintendo - Nintendo 64", (".z64", ".n64", ".v64")),
    System("gc", "GameCube", "Nintendo", ("gc", "gamecube", "ngc", "nintendo gamecube"), (".rvz", ".iso", ".gcm", ".gcz", ".ciso", ".m3u", ".dol"),
           ("dolphin", "ra:dolphin"), "Nintendo - GameCube", (".gcm", ".gcz"), zipped=False, discs=True),
    System("wii", "Wii", "Nintendo", ("wii", "nintendo wii"), (".rvz", ".wbfs", ".iso", ".wia", ".wad", ".ciso", ".gcz", ".m3u"), ("dolphin", "ra:dolphin"),
           "Nintendo - Wii", (".wbfs", ".wia"), zipped=False, discs=True),
    System("wiiu", "Wii U", "Nintendo", ("wiiu", "wii u", "nintendo wii u"), (".wua", ".wud", ".wux", ".rpx"), ("cemu",), "Nintendo - Wii U",
           (".wua", ".wud", ".wux"), zipped=False, layout="wiiu"),
    System("switch", "Switch", "Nintendo", ("switch", "nintendo switch", "nsw"), (".nsp", ".xci", ".nca", ".nro", ".nso"), ("ryujinx", "eden"), "",
           (".nsp", ".xci"), (Bios(("prod.keys",), where="ryujinx"), Bios(("prod.keys",), where="eden")), zipped=False),
    System("gb", "Game Boy", "Nintendo", ("gb", "gameboy", "game boy"), (".gb", ".dmg"), ("ra:gambatte", "mgba", "ra:sameboy", "ra:mgba"),
           "Nintendo - Game Boy", (".gb",)),
    System("gbc", "Game Boy Color", "Nintendo", ("gbc", "gameboy color", "game boy color", "gameboycolor"), (".gbc", ".cgb", ".gb"),
           ("ra:gambatte", "mgba", "ra:sameboy", "ra:mgba"), "Nintendo - Game Boy Color", (".gbc", ".cgb")),
    System("gba", "Game Boy Advance", "Nintendo", ("gba", "gameboy advance", "game boy advance", "gameboyadvance"), (".gba", ".agb"),
           ("mgba", "ra:mgba", "ra:vbam"), "Nintendo - Game Boy Advance", (".gba", ".agb")),
    System("nds", "Nintendo DS", "Nintendo", ("nds", "ds", "nintendo ds", "dsi"), (".nds", ".dsi", ".ids", ".srl"), ("melonds", "ra:melondsds", "ra:desmume"),
           "Nintendo - Nintendo DS", (".nds", ".dsi")),
    System("3ds", "Nintendo 3DS", "Nintendo", ("3ds", "n3ds", "nintendo 3ds"), (".3ds", ".cci", ".cxi", ".zcci", ".zcxi", ".3dsx", ".cia"), ("azahar", "ra:azahar"),
           "Nintendo - Nintendo 3DS", (".3ds", ".cci", ".cxi", ".3dsx", ".zcci"), zipped=False),
    System("virtualboy", "Virtual Boy", "Nintendo", ("virtualboy", "vb", "virtual boy"), (".vb", ".vboy"), ("ra:mednafen_vb",), "Nintendo - Virtual Boy", (".vb", ".vboy")),
    System("pokemini", "Pokémon Mini", "Nintendo", ("pokemini", "pokemon mini"), (".min",), ("ra:pokemini",), "Nintendo - Pokemon Mini", (".min",)),
    # ── Sega ──
    System("sg1000", "SG-1000", "Sega", ("sg-1000", "sg1000"), (".sg", ".bin"), ("ra:genesis_plus_gx", "ra:gearsystem"), "Sega - SG-1000", (".sg",)),
    System("mastersystem", "Master System", "Sega", ("mastersystem", "sms", "master system", "sega master system"), (".sms", ".bin"),
           ("ra:genesis_plus_gx", "ra:gearsystem", "ra:picodrive"), "Sega - Master System - Mark III", (".sms",)),
    System("megadrive", "Mega Drive / Genesis", "Sega", ("megadrive", "genesis", "md", "gen", "mega drive", "sega genesis", "sega mega drive"),
           (".md", ".gen", ".smd", ".bin", ".68k"), ("ra:genesis_plus_gx", "ra:blastem", "ra:picodrive"), "Sega - Mega Drive - Genesis", (".gen", ".smd", ".68k")),
    System("segacd", "Mega-CD / Sega CD", "Sega", ("segacd", "megacd", "sega cd", "mega cd", "mega-cd"), CD, ("ra:genesis_plus_gx", "ra:picodrive"),
           "Sega - Mega-CD - Sega CD", bios=(Bios(("bios_CD_U.bin", "bios_CD_E.bin", "bios_CD_J.bin")),), discs=True),
    System("sega32x", "32X", "Sega", ("sega32x", "32x", "sega 32x"), (".32x", ".bin", ".md", ".smd"), ("ra:picodrive",), "Sega - 32X", (".32x",)),
    System("saturn", "Saturn", "Sega", ("saturn", "ss", "sega saturn"), CD, ("ra:mednafen_saturn", "ra:ymir", "ra:kronos", "ra:yabasanshiro"), "Sega - Saturn",
           bios=(Bios(("sega_101.bin", "mpr-17933.bin"), but=("ra:kronos", "ra:yabasanshiro")),), discs=True),
    System("dreamcast", "Dreamcast", "Sega", ("dreamcast", "dc", "sega dreamcast"), (".gdi", ".cdi", ".chd", ".cue", ".m3u"), ("flycast", "ra:flycast"),
           "Sega - Dreamcast", (".gdi", ".cdi"), (Bios(("dc_boot.bin", "dc/dc_boot.bin"), False),), discs=True),
    System("naomi", "Naomi", "Sega", ("naomi", "naomi2", "atomiswave"), (".lst", ".dat", ".bin"), ("flycast", "ra:flycast"), "Sega - Naomi",
           bios=(Bios(("naomi.zip", "dc/naomi.zip"), True),)),
    System("gamegear", "Game Gear", "Sega", ("gamegear", "gg", "game gear"), (".gg",), ("ra:genesis_plus_gx", "ra:gearsystem"), "Sega - Game Gear", (".gg",)),
    # ── Sony ──
    System("psx", "PlayStation", "Sony", ("psx", "ps1", "playstation", "playstation 1", "sony playstation"), (*CD, ".pbp", ".img", ".ecm"),
           ("duckstation", "ra:swanstation", "ra:mednafen_psx_hw", "ra:pcsx_rearmed"), "Sony - PlayStation", (".pbp",),
           (Bios(("scph5501.bin", "scph5500.bin", "scph5502.bin", "scph1001.bin", "scph7001.bin", "scph101.bin", "ps1_rom.bin", "psxonpsp660.bin", "openbios.bin"),
                 free="openbios", but=("ra:pcsx_rearmed", "ra:mednafen_psx_hw")),
            Bios(("*.bin", "*.rom"), where="duckstation", called="scph5501.bin", free="openbios")), discs=True),
    System("ps2", "PlayStation 2", "Sony", ("ps2", "playstation 2", "playstation2", "sony playstation 2"), (".iso", ".chd", ".cso", ".zso", ".gz", ".bin", ".cue", ".mdf"),
           ("pcsx2",), "Sony - PlayStation 2", bios=(Bios(("*.bin", "*.rom0"), where="pcsx2", called="ps2-0200a-20040614.bin", guide="https://pcsx2.net/docs/setup/bios/"),), zipped=False, discs=True),
    System("ps3", "PlayStation 3", "Sony", ("ps3", "playstation 3", "playstation3"), (".iso",), ("rpcs3",), "Sony - PlayStation 3",
           bios=(Bios(("dev_flash/vsh/module/vsh.self",), where="rpcs3", called="PS3UPDAT.PUP", inside=True, free="ps3"),), zipped=False, layout="ps3"),
    System("ps4", "PlayStation 4", "Sony", ("ps4", "playstation 4", "playstation4"), (), ("shadps4",), "Sony - PlayStation 4", zipped=False, layout="ps4"),
    System("psp", "PSP", "Sony", ("psp", "playstation portable"), (".iso", ".cso", ".chd", ".pbp", ".prx"), ("ppsspp", "ra:ppsspp"), "Sony - PlayStation Portable",
           (".cso",), zipped=False, discs=True),
    # ── Microsoft ──
    System("xbox", "Xbox", "Microsoft", ("xbox", "microsoft xbox"), (".iso", ".xiso"), ("xemu",), "Microsoft - Xbox", (".xiso",),
           (Bios(("xemu.toml",), where="xemu", called="mcpx_1.0.bin, Complex_4627.bin", inside=True, guide="https://xemu.app/docs/required-files/"),), zipped=False, discs=True),
    # ── arcade ──
    System("arcade", "Arcade", "Arcade", ("arcade", "mame", "fbneo", "fba", "cps1", "cps2", "cps3", "finalburn neo"), (".chd",),
           ("ra:fbneo", "mame", "ra:mame", "ra:mame2003_plus"), "FBNeo - Arcade Games"),
    System("neogeo", "Neo Geo", "SNK", ("neogeo", "neo geo", "mvs", "aes"), (".neo",), ("ra:fbneo", "ra:geolith", "mame"), "SNK - Neo Geo", (".neo",),
           (Bios(("neogeo.zip", "fbneo/neogeo.zip")),)),
    System("model3", "Model 3", "Sega", ("model3", "model 3"), (), ("supermodel",), "MAME"),
    # ── the others ──
    System("neogeocd", "Neo Geo CD", "SNK", ("neogeocd", "neo geo cd"), CD, ("ra:neocd",), "SNK - Neo Geo CD", bios=(Bios(("neocd/neocd_z.rom", "neocd/neocd_t.rom", "neocd_z.rom")),),
           discs=True),
    System("ngp", "Neo Geo Pocket", "SNK", ("ngp", "ngpc", "neo geo pocket", "neo geo pocket color"), (".ngp", ".ngc", ".ngpc"), ("ra:mednafen_ngp", "ra:race"),
           "SNK - Neo Geo Pocket Color", (".ngp", ".ngc", ".ngpc")),
    System("pcengine", "PC Engine / TurboGrafx-16", "NEC", ("pcengine", "tg16", "turbografx-16", "turbografx16", "pc engine", "pce", "supergrafx"), (".pce", ".sgx"),
           ("ra:mednafen_pce", "ra:geargrafx"), "NEC - PC Engine - TurboGrafx 16", (".pce", ".sgx")),
    System("pcenginecd", "PC Engine CD", "NEC", ("pcenginecd", "tg-cd", "turbografx-cd", "turbografxcd", "pc engine cd"), CD, ("ra:mednafen_pce", "ra:geargrafx"),
           "NEC - PC Engine CD - TurboGrafx-CD", bios=(Bios(("syscard3.pce",)),), discs=True),
    System("pcfx", "PC-FX", "NEC", ("pcfx", "pc-fx"), CD, ("ra:mednafen_pcfx",), "NEC - PC-FX", bios=(Bios(("pcfx.rom",)),), discs=True),
    System("3do", "3DO", "3DO", ("3do",), CD, ("ra:opera",), "The 3DO Company - 3DO", bios=(Bios(("panafz1.bin", "panafz10.bin", "goldstar.bin")),), discs=True),
    System("atari2600", "Atari 2600", "Atari", ("atari2600", "atari 2600", "a26"), (".a26", ".bin"), ("ra:stella", "ra:stella2023"), "Atari - 2600", (".a26",)),
    System("atari5200", "Atari 5200", "Atari", ("atari5200", "atari 5200"), (".a52", ".bin"), ("ra:a5200",), "Atari - 5200", (".a52",)),
    System("atari7800", "Atari 7800", "Atari", ("atari7800", "atari 7800"), (".a78", ".bin"), ("ra:prosystem",), "Atari - 7800", (".a78",)),
    System("atarilynx", "Atari Lynx", "Atari", ("atarilynx", "lynx", "atari lynx"), (".lnx",), ("ra:handy", "ra:mednafen_lynx"), "Atari - Lynx", (".lnx",),
           (Bios(("lynxboot.img",)),)),
    System("atarijaguar", "Atari Jaguar", "Atari", ("atarijaguar", "jaguar", "atari jaguar"), (".j64", ".jag"), ("ra:virtualjaguar",), "Atari - Jaguar", (".j64", ".jag")),
    System("atarist", "Atari ST", "Atari", ("atarist", "atari st"), (".st", ".stx", ".msa", ".m3u"), ("ra:hatarib", "ra:hatari"), "Atari - ST", (".stx", ".msa"),
           (Bios(("tos.img",), but=("ra:hatarib",)),)),        # which brings EmuTOS, a free one
    System("wonderswan", "WonderSwan", "Bandai", ("wonderswan", "wonderswancolor", "ws", "wsc"), (".ws", ".wsc"), ("ra:mednafen_wswan",), "Bandai - WonderSwan Color",
           (".ws", ".wsc")),
    System("colecovision", "ColecoVision", "Coleco", ("colecovision", "coleco"), (".col", ".rom"), ("ra:gearcoleco", "ra:bluemsx"), "Coleco - ColecoVision", (".col",),
           (Bios(("colecovision.rom",)),)),
    System("intellivision", "Intellivision", "Mattel", ("intellivision", "intv"), (".int", ".rom", ".bin"), ("ra:freeintv",), "Mattel - Intellivision", (".int",),
           (Bios(("exec.bin",)), Bios(("grom.bin",)))),
    System("vectrex", "Vectrex", "GCE", ("vectrex",), (".vec", ".bin", ".gam"), ("ra:vecx",), "GCE - Vectrex", (".vec",)),
    System("odyssey2", "Odyssey² / Videopac", "Magnavox", ("odyssey2", "videopac", "o2em"), (".bin",), ("ra:o2em",), "Magnavox - Odyssey2", bios=(Bios(("o2rom.bin",)),)),
    System("c64", "Commodore 64", "Commodore", ("c64", "commodore 64"), (".d64", ".t64", ".prg", ".crt", ".tap", ".g64", ".m3u", ".d81"),
           ("ra:vice_x64sc", "ra:vice_x64"), "Commodore - 64", (".d64", ".t64", ".g64")),
    System("amiga", "Amiga", "Commodore", ("amiga", "amiga500", "amiga1200", "commodore amiga"), (".adf", ".adz", ".ipf", ".lha", ".hdf", ".m3u", ".dms"),
           ("ra:puae",), "Commodore - Amiga", (".adf", ".adz", ".ipf"), (Bios(("kick34005.A500", "kick40068.A1200"), False, free="amiga"),)),
    System("amigacd32", "Amiga CD32", "Commodore", ("amigacd32", "cd32"), CD, ("ra:puae",), "Commodore - CD32", bios=(Bios(("kick40060.CD32", "amiga-os-310-cd32.rom"), free="amiga"),), discs=True),
    System("msx", "MSX", "Microsoft", ("msx", "msx2", "msx1"), (".mx1", ".mx2", ".rom", ".dsk", ".cas"), ("ra:bluemsx", "ra:fmsx"), "Microsoft - MSX", (".mx1", ".mx2")),
    System("zxspectrum", "ZX Spectrum", "Sinclair", ("zxspectrum", "spectrum", "zx spectrum"), (".tzx", ".tap", ".z80", ".sna", ".szx", ".trd", ".scl"), ("ra:fuse",),
           "Sinclair - ZX Spectrum", (".tzx", ".z80", ".szx")),
    System("amstradcpc", "Amstrad CPC", "Amstrad", ("amstradcpc", "cpc", "amstrad cpc"), (".dsk", ".cdt", ".cpr", ".sna", ".m3u"), ("ra:cap32", "ra:crocods"), "Amstrad - CPC",
           (".cdt", ".cpr")),
    System("x68000", "X68000", "Sharp", ("x68000",), (".dim", ".xdf", ".hdf", ".2hd", ".m3u"), ("ra:px68k",), "Sharp - X68000", (".xdf",),
           (Bios(("keropi/iplrom.dat",), free="sharp"), Bios(("keropi/cgrom.dat",)))),
    System("dos", "DOS", "PC", ("dos", "msdos", "ms-dos", "pc dos"), (".dosz", ".conf"), ("ra:dosbox_pure", "dosbox"), "DOS", (".dosz",), layout="dos"),
    System("scummvm", "ScummVM", "PC", ("scummvm",), (".scummvm",), ("scummvm", "ra:scummvm"), "ScummVM", (".scummvm",), zipped=False, layout="scummvm"),
    System("pico8", "PICO-8", "Lexaloffle", ("pico8", "pico-8"), (".p8",), ("ra:retro8",), "", (".p8",)),
    System("tic80", "TIC-80", "TIC-80", ("tic80", "tic-80"), (".tic",), ("ra:tic80",), "TIC-80", (".tic",)),
    System("wasm4", "WASM-4", "WASM-4", ("wasm4", "wasm-4"), (".wasm",), ("ra:wasm4",), "WASM-4", (".wasm",)),
)

BY_ID = {system.id: system for system in SYSTEMS}


def _plain(name: str) -> str:
    """``Sega - Mega Drive - Genesis (No-Intro)`` and ``megadrive`` say the same thing with different signs."""
    return re.sub(r"[^a-z0-9²]", "", re.sub(r"[(\[].*?[)\]]", "", name.lower()))


_FOLDERS = {_plain(name): system.id for system in SYSTEMS for name in (*system.folders, system.name, system.art) if name}
_ALONE: dict[str, str] = {}
for _system in SYSTEMS:
    for _ending in _system.alone:
        _ALONE.setdefault(_ending, _system.id)


def of_folder(name: str) -> System | None:
    """The system a folder is named after."""
    found = _FOLDERS.get(_plain(name))
    return BY_ID[found] if found else None


def of_ending(ending: str) -> System | None:
    """The system a file can only be for, going by how its name ends."""
    found = _ALONE.get(ending.lower())
    return BY_ID[found] if found else None
