"""itch.io, through butler, which is itch.io's own tool.

https://itch.io/docs/butler/ keeps the account, knows what is owned, and
downloads and updates games. A copy of its runs beside Playrax while it is
needed and ends with it.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import secrets
import shutil
import threading
import tomllib
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

from PySide6.QtWidgets import QComboBox

from playrax.api import require
from playrax.api.run import Cancelled, Progress, StepError
from playrax.api.ui import ToggleRow, field

from .butler import Butler

stores = require("storefronts")

BUTLER = stores.Tool("butler", "15.32.0", {
    "x86_64": ("https://broth.itch.zone/butler/linux-amd64/15.32.0/archive/default",
               "2335971394ef6596f95ded0833e85ee28755e13761716ef4c91d6b11f69162f5"),
    "arm64": ("https://broth.itch.zone/butler/linux-arm64/15.32.0/archive/default", "4f2da37785fd9cbc15052427490e4e4f5cd735a019f21554d6273fa9a3490152")}, archive=True)

#: The way itch.io's own application signs somebody in, and butler expects it.
CLIENT = "85252daf268d27fbefac93e1ac462bfd"
BACK = "itch://oauth-callback"
KEYS = "https://itch.io/user/settings/api-keys"
#: What is worth having out of everything a game page offers for download.
GAMES = {"default", "html", "flash", "java", "unity", ""}


class Itch(stores.Store):
    store_name = "itch.io"
    tools = (BUTLER,)
    home = "https://itch.io/"
    shop_search = "https://itch.io/search?q={}"
    shop_schemes = ("itch",)
    shop_bought = r"itch\.io/(?:[^?#]*/)?(?:purchase|download|checkout|claim|bundle|b|s)(?:[/?#]|$)|itch\.io/my-"
    web_signs = ("itchio",)
    web_login = "https://itch.io/login"
    #: Adding to a collection happens in a small window over the game's page, which goes nowhere.
    shop_claims = r"^POST https://(?:[\w-]+\.)?itch\.io/(?:[^?#]*/)?(?:add-to-collection|game/collections/\d+|claim|checkout|download_url)"

    def catalogue(self):
        from .shop import ItchShop
        return ItchShop(self)

    def activate(self) -> None:
        super().activate()
        self._butler: Butler | None = None
        self._starting = threading.Lock()
        self.on("app_quit", self._stop_butler)

    def deactivate(self) -> None:
        self._stop_butler()

    # ── butler ───────────────────────────────────────────────────────────
    def butler(self) -> Butler:
        """The running one, started if there is none. Not from the interface thread."""
        with self._starting:
            if self._butler is None or not self._butler.alive:
                self.ensure_tools()
                self._butler = Butler(self.box.command(BUTLER), self.api.storage.path("butler", "butler.db"), self.log)
            return self._butler

    def _stop_butler(self) -> None:
        butler, self._butler = self._butler, None
        if butler is not None:
            butler.stop()

    @property
    def profile(self) -> int:
        return int(self.config.get("profile") or 0)

    # ── the account ──────────────────────────────────────────────────────
    def sign_in_page(self):
        self._verifier = secrets.token_urlsafe(48)
        self._state = secrets.token_urlsafe(24)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(self._verifier.encode()).digest()).decode().rstrip("=")
        address = "https://itch.io/user/oauth?" + urlencode({
            "client_id": CLIENT, "scope": "itch", "redirect_uri": BACK, "response_type": "code", "state": self._state,
            "code_challenge": challenge, "code_challenge_method": "S256"})
        return stores.SignInPage(store=self.store_name, address=address, caught=self.code_from, finish=self.use_code,
                                 paste=self.tr("itch_paste"), paste_address=KEYS, scheme="itch")

    def code_from(self, address: str) -> str:
        """The code – but only out of the answer to the question that was asked."""
        if not address.startswith(BACK):
            return ""
        found = parse_qs(urlsplit(address).query)
        if (found.get("state") or [""])[0] != self._state:
            return ""
        code = (found.get("code") or [""])[0]
        return f"oauth:{code}" if code else ""

    def use_code(self, code: str) -> str:
        """A code from the page here, or a key that was pasted."""
        butler = self.butler()
        try:
            if code.startswith("oauth:"):
                found = butler.call("Profile.LoginWithOAuthCode", code=code[6:], codeVerifier=self._verifier, redirectUri=BACK,
                                    clientId=CLIENT)
            else:
                found = butler.call("Profile.LoginWithAPIKey", apiKey=code.strip())
        except StepError as exc:
            self.log.warning("signing in: %s", exc)
            raise StepError(self.tr("itch_no_login")) from None
        profile = found.get("profile") or {}
        self.config.set("profile", int(profile["id"]))
        user = profile.get("user") or {}
        return str(user.get("displayName") or user.get("username") or "itch.io")

    def forget_account(self) -> None:
        if self.profile:
            self.butler().call("Profile.Forget", profileId=self.profile)
        self.config.set("profile", 0)

    # ── its shop ─────────────────────────────────────────────────────────
    def shop_guide(self) -> list:
        return [(self.tr("itch_guide_free"), self.tr("itch_guide_free_text")), (self.tr("itch_guide_paid"), self.tr("itch_guide_paid_text")),
                (self.tr("itch_guide_download"), self.tr("itch_guide_download_text"))]

    def is_game_page(self, address: str) -> bool:
        parts = urlsplit(address)
        return bool(re.fullmatch(r"(?!www\.)[\w-]+\.itch\.io", parts.hostname or "")) and len([p for p in parts.path.split("/") if p]) == 1

    def shop_game(self, address: str):
        """Every game has an address of its own here, and paying and downloading are below it."""
        there = address.split("?")[0].split("#")[0].rstrip("/") + "/"
        return next((g for g in self.games_known().values() if g.url and there.startswith(g.url.rstrip("/") + "/")), None)

    # ── the library ──────────────────────────────────────────────────────
    def fetch_games(self, progress: Progress) -> list:
        butler, me = self.butler(), self.profile
        butler.call("Profile.UseSavedLogin", profileId=me)
        found: dict[str, dict] = {}
        for key in butler.pages("Fetch.ProfileOwnedKeys", profileId=me):
            if key.get("game"):
                found.setdefault(str(key["game"]["id"]), key["game"])
        for source in (self._in_bundles, self._in_collections):
            try:
                for game in source(butler, me):
                    found.setdefault(str(game["id"]), game)
            except StepError as exc:                        # what is owned outright is worth showing by itself
                self.log.warning("%s: %s", source.__name__, exc)
        return [self.read_game(game) for game in found.values() if game.get("classification", "game") in ("game", "tool", "")]

    def _in_bundles(self, butler: Butler, me: int) -> list:
        """Games out of a bundle have no key of their own until somebody claims them."""
        butler.call("Fetch.ProfileBundleOwnerships", profileId=me, fresh=True)
        games, seen = [], set()
        for owned in butler.pages("Fetch.ProfileOwnedBundles", profileId=me):
            bundle = owned.get("bundleId")
            if bundle and bundle not in seen:
                seen.add(bundle)
                games += [i["game"] for i in butler.pages("Fetch.BundleGames", profileId=me, bundleId=bundle) if i.get("game")]
        return games

    def _in_collections(self, butler: Butler, me: int) -> list:
        if not self.config.get("collections", True):
            return []
        games = []
        for collection in butler.pages("Fetch.ProfileCollections", profileId=me):
            games += [i["game"] for i in butler.pages("Fetch.Collection.Games", profileId=me, collectionId=collection["id"])
                      if i.get("game") and not int(i["game"].get("minPrice") or 0)]
        return games

    def read_game(self, game: dict):
        there = game.get("platforms") or {}
        platforms = [p for p in ("linux", "windows") if there.get(p)]
        cover = game.get("coverUrl") or game.get("stillCoverUrl") or ""
        user = game.get("user") or {}
        by = user.get("displayName") or user.get("username")
        facts = {"description": game.get("shortText") or "", "developers": [by] if by else []}
        year = str(game.get("publishedAt") or "")[:4]
        if year.isdigit():
            facts["release_year"] = int(year)
        return stores.StoreGame(id=str(game["id"]), title=str(game.get("title") or game["id"]), platforms=platforms or ["linux", "windows"],
                                metadata=facts, art={"cover": cover, "icon": cover} if cover else {}, url=game.get("url") or "",
                                data={"game": {k: v for k, v in game.items() if k != "embed"}})

    def fetch_updates(self, installed: dict) -> set[str]:
        caves = {record["cave"]: key for key, record in installed.items() if record.get("cave")}
        if not caves:
            return set()
        found = self.butler().call("CheckUpdate", caveIds=list(caves), timeout=300)
        newer = {caves[u["caveId"]]: u for u in found.get("updates") or [] if u.get("caveId") in caves}
        # butler overlooks a file that was put in the place of the old one, so
        # the one that is installed is compared with what is there now.
        for key, record in installed.items():
            if key in newer or not record.get("stamp"):
                continue
            try:
                now = self.butler().call("Fetch.GameUploads", gameId=int(key), profileId=self.profile, compatible=False, fresh=True)
            except StepError:
                continue
            upload = next((u for u in now.get("uploads") or [] if self._stamp(u).split("|")[0] == record["stamp"].split("|")[0]), None)
            if upload is not None and self._stamp(upload) != record["stamp"]:
                newer[key] = {"upload": upload, "build": upload.get("build")}
        self._newer = newer
        return set(newer)

    @staticmethod
    def _stamp(upload: dict) -> str:
        """What tells one state of a download from the next: which it is, which build, when it was put there, how big."""
        return "|".join(str(upload.get(k) or "") for k in ("id", "buildId", "updatedAt", "size"))

    # ── what can be downloaded ───────────────────────────────────────────
    def uploads(self, game, platform: str) -> list[dict]:
        """The downloads for a platform, the likeliest first: made for it, no demo, the biggest."""
        found = self.butler().call("Fetch.GameUploads", gameId=int(game.id), profileId=self.profile, compatible=False, fresh=True)
        fits = [u for u in found.get("uploads") or [] if str(u.get("type") or "") in GAMES]
        made = [u for u in fits if (u.get("platforms") or {}).get(platform)]
        if not made:                                         # many say nothing about what theirs runs on
            made = [u for u in fits if not any((u.get("platforms") or {}).values()) and platform == "linux"
                    or str(u.get("type")) == "html"]
        return sorted(made, key=lambda u: (bool(u.get("demo")), -int(u.get("size") or 0)))

    def fetch_details(self, game, platform: str):
        found = self.uploads(game, platform)
        if not found:
            raise StepError(self.tr("itch_nothing", platform={"linux": "Linux", "windows": "Windows"}.get(platform, platform)))
        size = int(found[0].get("size") or 0)
        return stores.Details(download=size, disk=size, data={"uploads": found, "upload": found[0]["id"]})

    def install_rows(self, dialog):
        """A page with more than one download for a platform – versions, a soundtrack edition – lets somebody choose."""
        self._choose = QComboBox()
        row = field(self.tr("itch_upload"), self._choose)
        row.hide()
        return row

    def details_told(self, dialog, details) -> None:
        self._choose.clear()
        for upload in details.data.get("uploads") or []:
            self._choose.addItem(str(upload.get("displayName") or upload.get("filename") or upload["id"]), upload["id"])
        dialog.extra.setVisible(self._choose.count() > 1)

    def install_choice(self, dialog) -> dict:
        return {"upload": self._choose.currentData(), "uploads": None}

    # ── the files ────────────────────────────────────────────────────────
    def fetch(self, game, choice, record, progress: Progress) -> dict:
        butler = self.butler()
        about = game.data.get("game") or butler.call("Fetch.Game", gameId=int(game.id)).get("game")
        if record and record.get("cave"):
            newer = getattr(self, "_newer", {}).get(game.id) or {}
            order = {"caveId": record["cave"], "game": about, "reason": "update",
                     **{k: newer[k] for k in ("upload", "build") if newer.get(k)}}
        else:
            uploads = self.uploads(game, choice.platform)
            upload = next((u for u in uploads if u["id"] == choice.data.get("upload")), uploads[0] if uploads else None)
            if upload is None:
                raise StepError(self.tr("itch_nothing", platform=choice.platform))
            order = {"game": about, "upload": upload, "reason": "install",
                     "installLocationId": self._location(butler, Path(choice.folder))}
        # The same download as one that closing Playrax cut off goes on in the folder that one was filling.
        mark = ":".join([order["reason"], str((order.get("upload") or {}).get("id") or ""), str((order.get("build") or {}).get("id") or "")])
        queued = self._cut_off(game.id).get(mark)
        resumed = bool(queued) and Path(str(queued.get("stagingFolder"))).is_dir()
        while True:
            if not resumed:
                queued = butler.call("Install.Queue", **order, timeout=300)
                self._note_cut_off(game.id, mark, queued)
            try:
                self._perform(butler, queued, game.title, int(((queued.get("upload") or {}).get("size")) or 0), progress)
                break
            except Cancelled:
                if not progress.leaving:
                    self._note_cut_off(game.id, mark, None)
                raise
            except StepError:
                self._note_cut_off(game.id, mark, None)
                if not resumed:
                    raise
                resumed = False                        # what was left could not be gone on with: from the start
        self._note_cut_off(game.id, mark, None)
        cave = butler.call("Fetch.Cave", caveId=queued["caveId"]).get("cave") or {}
        return self._as_record(cave, choice.platform)

    def _cut_off(self, game_id: str) -> dict:
        """The download of this game that has not finished: ``{which one: what butler was asked to do}``."""
        try:
            said = json.loads(self.api.storage.path("butler", "unfinished.json").read_text(encoding="utf-8"))
            return said.get(str(game_id)) or {}
        except (OSError, ValueError, AttributeError):
            return {}

    def _note_cut_off(self, game_id: str, mark: str, queued: dict | None) -> None:
        path = self.api.storage.path("butler", "unfinished.json")
        try:
            said = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            said = {}
        if queued:
            kept = {k: queued.get(k) for k in ("id", "stagingFolder", "caveId", "upload")}
            said[str(game_id)] = {mark: kept}
        elif said.pop(str(game_id), None) is None:
            return
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(said), encoding="utf-8")
        except OSError as exc:
            self.log.warning("the unfinished download could not be noted: %s", exc)

    def _perform(self, butler: Butler, queued: dict, title: str, size: int, progress: Progress) -> None:
        kind = ["download"]                                   # what butler is at: one game is several of its tasks

        def begun(found: dict) -> None:
            kind[0] = str(found.get("type") or "download")

        def heard(found: dict) -> None:
            if progress.paused:
                return                          # reporting waits while paused, and this is the thread butler is heard on
            share, left = float(found.get("progress") or 0), float(found.get("eta") or 0)
            total = size or 100
            try:
                if kind[0] == "download":
                    progress.stage("download")
                    progress.pace(down=float(found.get("bps") or 0), left=left or None)
                    progress.text(title, int(share * total), total)
                else:                                         # unpacked, put in its place, looked through
                    progress.stage("disk")
                    progress.pace(disk=float(found.get("bps") or 0), left=left or None)
                    progress.text(stores.writing(title), *((int(share * 100), 100) if 0 < share < 1 else (0, 0)))
            except Cancelled:
                pass                                          # whoever waits for the answer sees to that

        deaf = [butler.listen("Progress", heard), butler.listen("TaskStarted", begun),
                butler.listen("Log", lambda m: progress.line(str(m.get("message") or ""))
                              if m.get("level") != "debug" and not progress.cancel.is_set() and not progress.paused else None)]
        try:
            while True:
                held, over = threading.Event(), threading.Event()

                def watch() -> None:
                    # butler downloads by itself, whether this job waits or not: a pause has to tell it to stop.
                    while not over.wait(0.3):
                        if progress.paused and not progress.cancel.is_set():
                            held.set()
                            butler.call("Install.Cancel", id=queued["id"], timeout=30)
                            return

                watcher = threading.Thread(target=watch, name="itch-pause", daemon=True)
                watcher.start()
                try:
                    butler.call("Install.Perform", id=queued["id"], stagingFolder=queued["stagingFolder"], progress=progress)
                    return
                except Cancelled:
                    if progress.cancel.is_set() or not held.is_set():
                        raise
                finally:
                    over.set()
                    watcher.join(35)
                progress.check()                       # waits here while paused, then goes on from what it has
        except Cancelled:
            butler.call("Install.Cancel", id=queued["id"], timeout=30)
            raise
        finally:
            for stop in deaf:
                stop()

    @staticmethod
    def _location(butler: Butler, folder: Path) -> str:
        folder.mkdir(parents=True, exist_ok=True)
        for known in butler.call("Install.Locations.List").get("installLocations") or []:
            if known.get("path") == str(folder):
                return known["id"]
        return butler.call("Install.Locations.Add", path=str(folder))["installLocation"]["id"]

    @staticmethod
    def _as_record(cave: dict, platform: str) -> dict:
        info, build = cave.get("installInfo") or {}, cave.get("build") or {}
        return {"path": info["installFolder"], "cave": cave["id"], "platform": platform,
                "stamp": Itch._stamp(cave.get("upload") or {}),
                "version": str(build.get("userVersion") or build.get("version") or "")}

    def verify(self, game, record: dict, progress: Progress) -> dict:
        """Fetched again over what is there: butler has no lighter way for most downloads."""
        butler = self.butler()
        cave = butler.call("Fetch.Cave", caveId=record["cave"]).get("cave") or {}
        queued = butler.call("Install.Queue", caveId=record["cave"], game=cave.get("game"), upload=cave.get("upload"),
                             **({"build": cave["build"]} if cave.get("build") else {}), reason="reinstall", timeout=300)
        self._perform(butler, queued, game.title, int((cave.get("upload") or {}).get("size") or 0), progress)
        return {}

    def left(self, game, record: dict) -> None:
        """butler takes the files along when it forgets a game. So it is told only of one whose files have gone."""
        if record.get("cave") and not Path(record.get("path") or "/").exists():
            self.butler().call("Uninstall.Perform", caveId=record["cave"], hard=True, timeout=600)

    def moved(self, game, record: dict) -> None:
        """butler only knows its own places, so it is shown the new one and finds the game there."""
        butler = self.butler()
        butler.call("Uninstall.Perform", caveId=record["cave"], hard=True, timeout=600)       # the old place, which is empty
        self.remember(game.id, self._scan(butler, game, Path(record["path"]).parent, record.get("platform") or "windows"))

    def _scan(self, butler: Butler, game, folder: Path, platform: str) -> dict:
        self._location(butler, folder)
        butler.answers["Install.Locations.Scan.ConfirmImport"] = lambda _about: {"confirm": True}
        butler.call("Install.Locations.Scan", timeout=600)
        for cave in butler.call("Fetch.Caves", filters={"gameId": int(game.id)}).get("items") or []:
            place = Path((cave.get("installInfo") or {}).get("installFolder") or "/")
            if folder in (place, *place.parents):
                return self._as_record(cave, platform)
        raise StepError(self.tr("store_import_not_it", name=game.title))

    def adopt(self, game, folder: Path, progress: Progress) -> dict:
        place = folder.parent if (folder / ".itch").is_dir() else folder
        found = self._scan(self.butler(), game, place, "windows")
        root = Path(found["path"])
        found["platform"] = "linux" if stores.find_linux_program(root, game.title) else "windows"
        return found

    # ── running it ───────────────────────────────────────────────────────
    def start_options(self, game, record: dict) -> list:
        """What the developer wrote into ``.itch.toml``, where there is one."""
        return [(a["name"], a["name"].capitalize()) for a in self._actions_of(Path(record["path"]), record.get("platform") or "windows")]

    @staticmethod
    def _actions_of(folder: Path, platform: str) -> list[dict]:
        try:
            found = tomllib.loads((folder / ".itch.toml").read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            return []
        return [a for a in found.get("actions") or [] if a.get("name") and a.get("path") and "://" not in str(a["path"])
                and str(a.get("platform") or platform) == platform]

    def start_of(self, game, record: dict):
        folder, platform = Path(record["path"]), record.get("platform") or "windows"
        actions = self._actions_of(folder, platform)
        chosen = self.launch_entry(game.id).get("start_option")
        action = next((a for a in actions if a["name"] == chosen), next((a for a in actions if a["name"] == "play"), actions[0] if actions else None))
        if action:
            program = stores.real_path(folder, str(action["path"]).replace("{{EXT}}", ".exe" if platform == "windows" else ""))
            if program is not None and program.is_file():
                return self._how(program, [str(a) for a in action.get("args") or []], platform)
        find = stores.find_linux_program if platform == "linux" else stores.find_windows_program
        program = find(folder, game.title)
        if program is None:                                  # neither: something that runs on a program of its own
            for ending in ("*.jar", "*.love", "index.html"):
                program = next(iter(sorted(folder.rglob(ending), key=lambda p: len(p.parts))), None)
                if program is not None:
                    break
        if program is None:
            raise StepError(self.tr("itch_no_program", path=str(folder)))
        return self._how(program, [], platform)

    def _how(self, program: Path, args: list[str], platform: str):
        with_ = {".jar": ["java", "-jar"], ".love": ["love"], ".html": ["xdg-open"]}.get(program.suffix.lower())
        if with_ is None:
            return stores.Start(str(program), args, cwd=str(program.parent), platform=platform)
        found = shutil.which(with_[0])
        if found is None:
            raise StepError(self.tr("itch_needs", program=with_[0]))
        return stores.Start(found, [*with_[1:], str(program), *args], cwd=str(program.parent), platform="linux")

    def account_rows(self, card) -> None:
        row = ToggleRow(self.tr("itch_collections"), self.tr("itch_collections_hint"), bool(self.config.get("collections", True)))
        row.toggled.connect(lambda on: (self.config.set("collections", bool(on)), self.refresh()))
        card.add(row)
