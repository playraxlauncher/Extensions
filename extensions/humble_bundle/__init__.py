"""The DRM-free games of a Humble library.

Humble has no program for this and no public interface. Its own website is
asked instead, with the session of whoever signed in to it in Playrax's window
– see ``site.py``. Keys for Steam and the like are not handled here: they are
redeemed in the store they are for.
"""

from __future__ import annotations

import os
import shutil
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PySide6.QtCore import QTimer, QUrl
from PySide6.QtNetwork import QNetworkCookie
from PySide6.QtWidgets import QComboBox

from playrax.api import require
from playrax.api.run import Progress, StepError, download
from playrax.api.ui import Card, FormRow, field

from . import unpacking
from .site import LIBRARY, Changed, SignedOut, Site

stores = require("storefronts")

SIGN_IN = "https://auth.humblebundle.com/self-service/login/browser?return_to=https%3A%2F%2Fwww.humblebundle.com%2Fhome%2Flibrary"
PLATFORMS = {"linux": ("linux",), "windows": ("windows",)}
#: What to take when there are several files for one platform, best first.
BEST = {"windows": (".zip", ".exe", ".msi", ".7z"),
        "linux": (".tar.gz", ".tar.xz", ".tar.bz2", ".tgz", ".tar", ".zip", ".appimage", ".sh", ".run", ".bin", ".deb", ".rpm")}
#: How long what an item has to download is believed before its page is read again.
ITEM_AGE = 7 * 86400


class Humble(stores.Store):
    store_name = "Humble Bundle"
    umu_store = "humble"
    home = "https://www.humblebundle.com/home/library"
    shop = "https://www.humblebundle.com/store"
    shop_search = "https://www.humblebundle.com/search?query={}"
    shop_page = r"humblebundle\.com/store/([^/?#]+)"
    shop_bought = r"humblebundle\.com/(?:home|checkout|cart|receipt|downloads|membership|order|games/|software/|books/)"
    can_import = False

    def activate(self) -> None:
        self.site = Site(self.api.storage.path("session", "x").parent, self.log)
        self._newer: dict = {}                               # cookies the shop has changed, not written down yet
        self._writing = QTimer()
        self._writing.setSingleShot(True)
        self._writing.setInterval(2000)
        self._writing.timeout.connect(self._write_down)
        super().activate()

    # ── the account ──────────────────────────────────────────────────────
    def sign_in_page(self):
        return stores.SignInPage(store=self.store_name, address=SIGN_IN, caught=self._back_again, finish=self._signed_in,
                                 can_paste=False, cookie=self._cookie)

    @staticmethod
    def _back_again(address: str) -> str:
        """Humble's sign-in sends the browser back to the library when it is done."""
        return "in" if address.startswith(LIBRARY) else ""

    def _cookie(self, cookie) -> None:
        self.site.keep_cookie(bytes(cookie.name()).decode("latin-1"), bytes(cookie.value()).decode("latin-1"),
                              cookie.domain(), cookie.path() or "/")

    def web_cookies(self) -> list:
        """What the shop begins with: the session the library has already, so that nobody signs in for it again."""
        out = []
        for kept in self.site.cookies():
            cookie = QNetworkCookie(kept["name"].encode("latin-1"), kept["value"].encode("latin-1"))
            cookie.setPath(kept["path"])
            cookie.setSecure(True)
            if kept["domain"].startswith("."):
                cookie.setDomain(kept["domain"])
            out.append((cookie, QUrl("https://" + kept["domain"].lstrip("."))))
        return out

    def web_cookie(self, cookie) -> None:
        """Humble renews its session now and then, in the shop as well, and the library goes by the same one."""
        name, domain = bytes(cookie.name()).decode("latin-1"), cookie.domain()
        value, path = bytes(cookie.value()).decode("latin-1"), cookie.path() or "/"
        if self.account and self.site.is_newer(name, value, domain, path):
            self._newer[name, domain, path] = value
            self._writing.start()

    def _write_down(self) -> None:
        newer, self._newer = self._newer, {}
        self.api.jobs.run_async(lambda: [self.site.keep_cookie(name, value, domain, path) for (name, domain, path), value in newer.items()])

    def _signed_in(self, _code: str) -> str:
        for _again in range(8):                             # the last of the cookies may be a moment behind the page
            name = self.site.who()
            if name:
                return name
            time.sleep(0.5)
        self.site.forget()
        raise StepError(self.tr("humble_no_login"))

    def forget_account(self) -> None:
        self.site.sign_out()

    # ── the library ──────────────────────────────────────────────────────
    def _ask(self, what, *args):
        """Ask the site, and say what it means when it will not."""
        try:
            return what(*args)
        except SignedOut:
            raise StepError(self.tr("humble_signed_out")) from None
        except Changed as exc:
            self.log.warning("Humble's website: %s", exc)
            raise StepError(self.tr("humble_changed")) from None

    def fetch_games(self, progress: Progress) -> list:
        items = self._ask(self.site.library)
        before = self.games_known()

        def look(item: dict):
            key = str(item.get("contentId") or item["id"])
            old = before.get(key)
            if old is not None and time.time() - float(old.data.get("at") or 0) < ITEM_AGE and key not in self.records.peek():
                return old
            try:
                files = self.site.downloads(item["id"])
            except SignedOut:
                raise
            except StepError as exc:
                self.log.info("%s: %s", item.get("title"), exc)
                return old
            return self.read_item(key, item, files)

        with ThreadPoolExecutor(4) as pool:
            games = self._ask(lambda: list(pool.map(look, items)))
        if items and not any(games) and not before:
            raise StepError(self.tr("humble_changed"))
        return [game for game in games if game is not None]

    def read_item(self, key: str, item: dict, files: list[dict]):
        """One thing out of the library, or ``None`` if it is a book, a soundtrack, or for other computers."""
        found: dict[str, list] = {}
        for one in files:
            name = str(one.get("platform") or "").lower()
            platform = next((p for p, names in PLATFORMS.items() if name in names), "")
            for file in one.get("downloadStruct") or []:
                address = (file.get("url") or {}).get("web")
                if platform and address:
                    found.setdefault(platform, []).append({"key": one.get("key"), "file": address, "name": file.get("name") or "",
                                                           "size": int(file.get("fileSize") or 0), "md5": file.get("md5") or ""})
        for platform, ones in found.items():
            ones.sort(key=lambda f, p=platform: self._rank(f["file"], p))
        if not found:
            return None
        return stores.StoreGame(id=key, title=str(item["title"]).strip(), platforms=[p for p in ("linux", "windows") if p in found],
                                url=f"{LIBRARY}/content/{item['id']}", data={"item": item["id"], "files": found, "at": time.time()})

    @staticmethod
    def _rank(name: str, platform: str) -> int:
        low = name.split("?")[0].lower()
        order = BEST[platform]
        rank = next((n for n, ending in enumerate(order) if low.endswith(ending)), len(order))
        other = os.uname().machine == "x86_64" and any(mark in low for mark in ("i386", "i686", "x86.", "32bit", "32-bit", "_32", "-32"))
        return rank + (50 if other else 0)                  # the 32-bit one only when there is no other

    def fetch_updates(self, installed: dict) -> set[str]:
        """A file with another checksum has been put in its place."""
        out = set()
        for key, record in installed.items():
            game = self.game(key)
            if game is None or not record.get("md5"):
                continue
            try:
                fresh = self.read_item(key, {"id": game.data["item"], "title": game.title}, self.site.downloads(game.data["item"]))
            except StepError:
                continue
            files = (fresh.data["files"] if fresh else {}).get(record.get("platform") or "windows") or []
            now = next((f for f in files if f["file"].rsplit("/", 1)[-1] == record.get("file")), files[0] if files else None)
            if now and now["md5"] and now["md5"] != record["md5"]:
                out.add(key)
        return out

    def fetch_details(self, game, platform: str):
        files = (game.data.get("files") or {}).get(platform) or []
        if not files:
            raise StepError(self.tr("humble_nothing", platform=platform.capitalize()))
        return stores.Details(download=files[0]["size"], disk=files[0]["size"], data={"files": files, "file": files[0]["file"]})

    def install_rows(self, dialog):
        self._choose = QComboBox()
        row = field(self.tr("humble_file"), self._choose)
        row.hide()
        return row

    def details_told(self, dialog, details) -> None:
        self._choose.clear()
        for file in details.data.get("files") or []:
            name = file["file"].rsplit("/", 1)[-1]
            self._choose.addItem(f"{file['name']}  ·  {name}" if file["name"] else name, file["file"])
        dialog.extra.setVisible(self._choose.count() > 1)

    def install_choice(self, dialog) -> dict:
        return {"file": self._choose.currentData(), "files": None}

    # ── the files ────────────────────────────────────────────────────────
    def fetch(self, game, choice, record, progress: Progress) -> dict:
        platform = choice.platform
        # Asked for now, whatever is remembered: a file that was replaced since
        # has another checksum, and what arrives would be taken for damaged.
        fresh = self.read_item(game.id, {"id": game.data["item"], "title": game.title}, self._ask(self.site.downloads, game.data["item"]))
        files = (fresh.data["files"] if fresh else {}).get(platform) or []
        name = record.get("file") if record else str(choice.data.get("file") or "").rsplit("/", 1)[-1]
        wanted = next((f for f in files if f["file"].rsplit("/", 1)[-1] == name), None)
        file = wanted or (files[0] if files else None)
        if file is None:
            raise StepError(self.tr("humble_nothing", platform=platform.capitalize()))
        folder = Path(record["path"]) if record else Path(choice.folder) / stores.folder_name(game.title)
        address = self._ask(self.site.address, game.data["item"], file["key"], file["file"])
        name = file["file"].rsplit("/", 1)[-1]
        got = download(address, folder.parent / f".{folder.name}.download" / name, progress, game.title, checksum=file["md5"])
        fresh = folder.with_name(f".{folder.name}.new")
        shutil.rmtree(fresh, ignore_errors=True)
        fresh.mkdir(parents=True)
        try:
            self._put(game, got, fresh, platform, progress)
            if record and folder.is_dir():
                self._put_over(fresh, folder)
            else:
                if folder.is_dir() and not any(folder.iterdir()):
                    folder.rmdir()
                if folder.exists():
                    raise StepError(self.tr("humble_occupied", path=str(folder)))
                fresh.rename(folder)
        finally:
            shutil.rmtree(fresh, ignore_errors=True)
        shutil.rmtree(got.parent, ignore_errors=True)
        return {"path": str(folder), "platform": platform, "version": "", "md5": file["md5"], "file": name}

    @staticmethod
    def _put_over(fresh: Path, folder: Path) -> None:
        """An update goes over what is there. Old games keep their saves beside themselves, and those stay."""
        for place, dirs, files in os.walk(fresh):
            here = folder / Path(place).relative_to(fresh)
            here.mkdir(parents=True, exist_ok=True)
            for name in [*files, *(d for d in dirs if (Path(place) / d).is_symlink())]:
                target = here / name
                if target.is_dir() and not target.is_symlink():
                    shutil.rmtree(target)
                os.replace(Path(place) / name, target)

    def _put(self, game, got: Path, folder: Path, platform: str, progress: Progress) -> None:
        """Out of the download and into ``folder``."""
        what = unpacking.kind(got)
        if platform == "windows" and what in ("exe", "msi"):
            self._run_installer(game, got, folder, what, progress)
        elif not unpacking.unpack_linux(got, folder, progress):
            raise StepError(self.tr("humble_unknown", name=got.name, path=str(got.parent)))
        # A zip with nothing in it but the installer.
        inside = [p for p in folder.iterdir()] if platform == "windows" and what not in ("exe", "msi") else []
        if len(inside) == 1 and inside[0].is_file() and unpacking.kind(inside[0]) in ("exe", "msi") \
                and (unpacking.installer_kind(inside[0]) or unpacking.kind(inside[0]) == "msi"):
            only = inside[0].rename(got.parent / inside[0].name)
            self._run_installer(game, only, folder, unpacking.kind(only), progress)

    def _run_installer(self, game, file: Path, folder: Path, what: str, progress: Progress) -> None:
        runner = stores.need_runner(str(self.launch_entry(game.id).get("proton_version") or ""), progress)
        box = stores.Box(runner, self.compat_dir(game), progress)
        box.make()
        made_by = unpacking.installer_kind(file) if what == "exe" else ""
        before = self._programs_in(box)
        if what == "msi":
            box.run("msiexec", "/i", box.path(file), "/qn", "/norestart", f"TARGETDIR={box.path(folder)}", f"INSTALLDIR={box.path(folder)}",
                    text=game.title)
        elif made_by == "inno":
            box.run(str(file), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/NOICONS", f"/DIR={box.path(folder)}", text=game.title)
        elif made_by == "nsis":
            box.run(str(file), "/S", f"/D={box.path(folder)}", text=game.title)      # it has to be the last, and without quotes
        else:
            box.run(str(file), text=self.tr("humble_installer"))
        if any(folder.iterdir()):
            return
        new = [p for p in self._programs_in(box) if p not in before]
        if new:                                             # it went where it wanted to; from there it comes here
            source = max(new, key=lambda p: sum(f.stat().st_size for f in p.rglob("*") if f.is_file()))
            for entry in list(source.iterdir()):
                shutil.move(str(entry), folder / entry.name)
        elif what == "exe" and not made_by:                 # no installer at all: this is the game
            shutil.copy2(file, folder / file.name)
        else:
            raise StepError(self.tr("humble_nowhere"))

    @staticmethod
    def _programs_in(box) -> list[Path]:
        found = []
        for top in ("Program Files", "Program Files (x86)", "Games", "GOG Games", "."):
            place = box.drive_c / top
            if place.is_dir():
                found += [p for p in place.iterdir() if p.is_dir() and not (top == "." and p.name.lower() in (
                    "windows", "users", "programdata", "program files", "program files (x86)", "games", "gog games", "proton_shortcuts"))]
        return found

    def verify(self, game, record: dict, progress: Progress) -> dict:
        return self.fetch(game, self.choice_of(record), record, progress)

    # ── running it ───────────────────────────────────────────────────────
    def _candidates(self, folder: Path, platform: str) -> list[str]:
        """The programs in a game's folder, as paths inside it."""
        out = []
        for path in sorted(folder.rglob("*")):
            if len(out) >= 60:
                break
            if path.is_file() and stores.kind_of(path) in (("exe",) if platform == "windows" else ("elf", "script")) \
                    and (platform == "linux" or path.suffix.lower() == ".exe"):
                out.append(str(path.relative_to(folder)))
        return out

    def game_card(self, game, record: dict):
        folder, platform = Path(record["path"]), record.get("platform") or "windows"
        names = self._candidates(folder, platform)
        if len(names) < 2:
            return None
        card, choose = Card(), QComboBox()
        choose.addItem("—", "")
        for name in names:
            choose.addItem(name, name)
        choose.setCurrentIndex(max(0, choose.findData(self.launch_entry(game.id).get("program") or "")))
        choose.currentIndexChanged.connect(lambda _i: self.save_launch_entry(game.id, {"program": choose.currentData()}))
        card.add(FormRow(self.tr("humble_program"), choose, self.tr("humble_program_hint"), control_stretch=2))
        return card

    def start_of(self, game, record: dict):
        folder, platform = Path(record["path"]), record.get("platform") or "windows"
        chosen = self.launch_entry(game.id).get("program")
        program = folder / chosen if chosen and (folder / chosen).is_file() else None
        if program is None:
            find = stores.find_linux_program if platform == "linux" else stores.find_windows_program
            program = find(folder, game.title)
        if program is None:
            raise StepError(self.tr("humble_no_program"))
        return stores.Start(str(program), cwd=str(program.parent), platform=platform)
