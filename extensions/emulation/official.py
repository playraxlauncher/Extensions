"""Files from a console that somebody may simply have: its maker gives them away, or there is a free one that does the same.

Everything here comes from whoever is entitled to give it, and is checked. A
file that is not in here is not to be had this way, and Playrax says so.
"""

from __future__ import annotations

import re
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path

import requests

from playrax.api.run import UA, Progress, StepError, download, unpack

PS3_PAGE = "https://www.playstation.com/en-us/support/hardware/ps3/system-software/"
#: The file itself, on Sony's own server. The long number is its MD5, and the page is read over https.
PS3_FILE = re.compile(r"https?://[a-z0-9]+\.ps3\.update\.playstation\.net/update/ps3/image/[a-z]{2}/\d{4}_\d{4}_([0-9a-f]{32})/PS3UPDAT\.PUP")
VITA_PAGE = "https://www.playstation.com/en-us/support/hardware/psvita/system-software/"
VITA_FILE = re.compile(r"https?://[a-z0-9]+\.psv\.update\.playstation\.net/update/psv/image/\d{4}_\d{4}/rel_[0-9a-f]{32}/PSVUPDAT\.PUP")
#: OpenBIOS as the Libreboot project builds and signs it. The same file everywhere.
OPENBIOS = tuple(f"{place}/26.01rev1/roms/playstation/openbios.bin" for place in (
    "https://mirrors.mit.edu/libreboot/stable", "https://www.mirrorservice.org/sites/libreboot.org/release/stable", "https://rsync.libreboot.org/stable"))
OPENBIOS_SHA = "58ae49f1f81a2cc754926cd557e6b2f8de7298432349bf0a4fdd39d47c3498ba"
X68_FILE = "http://retropc.net/x68000/software/sharp/x68bios/X68BIOSE.LZH"
X68_SHA = "286564f316e1615c46a23b25536ebd403ab60979f6c4eee21d2287f005a3b309"


@dataclass(frozen=True)
class Source:
    """Where a file is to be had. ``text`` is what is said of it: ``emu_free_…``."""

    id: str
    who: str                               # who gives or sells it
    page: str                              # their own page about it
    fetched: bool = True                   # whether Playrax can get it; otherwise the page is all there is


SOURCES = {s.id: s for s in (
    Source("ps3", "Sony", PS3_PAGE),
    Source("psvita", "Sony", VITA_PAGE),
    Source("openbios", "OpenBIOS", "https://github.com/pcsx-redux/nugget/tree/main/openbios"),
    Source("sharp", "Sharp", "http://retropc.net/x68000/software/sharp/x68bios/"),
    Source("amiga", "Amiga Forever", "https://www.amigaforever.com/", fetched=False),
)}


def ps3_software(folder: Path, progress: Progress) -> Path:
    """The console's own software, from Sony. It is still to be installed in the emulator."""
    try:
        page = requests.get(PS3_PAGE, headers={**UA, "Accept": "text/html"}, timeout=30)
        page.raise_for_status()
    except requests.RequestException as exc:
        raise StepError(f"Sony's page could not be reached: {type(exc).__name__}") from None
    found = PS3_FILE.search(page.text)
    if found is None:
        raise StepError("The file was not found on Sony's page. Open the page yourself and look for “PS3 system software update”.")
    return download(found.group(0), Path(folder) / "PS3UPDAT.PUP", progress, "Getting the PS3's software from Sony", checksum=found.group(1))


def vita_software(folder: Path, progress: Progress) -> Path:
    """The PS Vita's own software, from Sony's page about it."""
    try:
        page = requests.get(VITA_PAGE, headers={**UA, "Accept": "text/html"}, timeout=30)
        page.raise_for_status()
    except requests.RequestException as exc:
        raise StepError(f"Sony's page could not be reached: {type(exc).__name__}") from None
    found = VITA_FILE.search(page.text)
    if found is None:
        raise StepError("The file was not found on Sony's page. Open the page yourself and look for the system software update.")
    file = download(found.group(0), Path(folder) / "PSVUPDAT.PUP", progress, "Getting the PS Vita's software from Sony")
    with open(file, "rb") as f:
        if f.read(5) != b"SCEUF":
            raise StepError("What arrived is not the PS Vita's software.")
    return file


def open_bios(folder: Path, progress: Progress) -> Path:
    trouble = None
    for address in OPENBIOS:
        try:
            return download(address, Path(folder) / "openbios.bin", progress, "Getting OpenBIOS", checksum=OPENBIOS_SHA)
        except StepError as exc:
            trouble = exc
    raise trouble or StepError("OpenBIOS could not be downloaded.")


def x68_rom(folder: Path, progress: Progress) -> Path:
    """What Sharp gave to everybody in the year 2000, out of the archive it is in."""
    folder = Path(folder) / "keropi"
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".new-", dir=folder) as fresh:
        archive = download(X68_FILE, Path(fresh) / "X68BIOSE.LZH", progress, "Getting the X68000's software", checksum=X68_SHA)
        unpack(archive, Path(fresh) / "in", progress)
        made = next((p for p in (Path(fresh) / "in").rglob("*") if p.name.lower() == "iplrom.dat"), None)
        if made is None:
            raise StepError("The file was not in what was downloaded.")
        shutil.move(made, folder / "iplrom.dat")
    return folder / "iplrom.dat"


__all__ = ["SOURCES", "Source", "open_bios", "ps3_software", "vita_software", "x68_rom"]
