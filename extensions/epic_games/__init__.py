"""The Epic Games Store, through legendary.

https://github.com/legendary-gl/legendary does the talking to Epic: signing
in, the list of games, the downloads, and the ticket a game is started with.
It keeps its files in a folder of Playrax's own, apart from any other copy.
"""

from __future__ import annotations

import configparser
import json
import os
import re
import shlex
import shutil
from pathlib import Path
from urllib.parse import parse_qs, quote, urlencode, urlsplit

from playrax.api import read_json, require, write_json
from playrax.api.run import Progress, StepError, download

stores = require("storefronts")

LEGENDARY = stores.Tool("legendary", "0.21.1", {
    "x86_64": ("https://github.com/legendary-gl/legendary/releases/download/0.21.1/legendary_linux_x64",
               "dbed33bbe96031e65858233e4badf0a1d401bb6cb0cc995d1237cf3a0c826a45"),
    "arm64": ("https://github.com/legendary-gl/legendary/releases/download/0.21.1/legendary_linux_arm64",
              "e901cb52ada10d5cef6ffb2a0985099958124457bfb455a571023d1e042143d9")}, python=True)

#: Signing in, and on to the page that shows the code. Epic wants to be told which program that is for: the number is
#: that of its own launcher, as legendary has it. Without it there is an error where the code should be.
CLIENT = "34a02cf8f4414e29b15921876da36f9a"
SIGN_IN = "https://www.epicgames.com/id/login?redirectUrl=" + quote(
    f"https://www.epicgames.com/id/api/redirect?clientId={CLIENT}&responseType=code", safe="")
PASS = "https://www.epicgames.com/id/exchange?"
#: The code as that page has it, also when another browser has laid it out as a table.
CODE = re.compile(r"authorizationCode\W+([0-9A-Za-z]{16,})")
#: The pictures Epic has for a game, by what Playrax calls them. The first there is, is taken.
PICTURES = {"cover": ("DieselGameBoxTall", "OfferImageTall", "DieselStoreFrontTall", "Thumbnail"),
            "hero": ("DieselGameBox", "OfferImageWide", "DieselStoreFrontWide", "Featured"),
            "logo": ("DieselGameBoxLogo", "ProductLogo")}
UBISOFT = "https://static3.cdn.ubi.com/orbit/launcher_installer/UbisoftConnectInstaller.exe"
#: What some games look for to see that Epic's launcher is there.
LAUNCHER_KEY = "HKEY_CLASSES_ROOT\\com.epicgames.launcher"


#: After an order Epic asks for its launcher to be installed, in a window over the game's page that goes by this name. It is
#: closed with its own cross as soon as it is there. Whatever else a page opens is left alone.
SHOP_SCRIPT = """
(() => {
  if (location.hostname !== 'store.epicgames.com') return;
  const closed = new WeakSet();
  const look = () => {
    const box = document.querySelector('[aria-labelledby^="launcher-onboard-install"]');
    if (!box || closed.has(box)) return;
    const cross = box.querySelector('button');
    if (!cross) return;
    closed.add(box);
    cross.click();
    location.href = 'playrax:bought';
  };
  const begin = () => { new MutationObserver(look).observe(document.documentElement, { childList: true, subtree: true, attributes: true, attributeFilter: ['aria-labelledby'] }); look(); };
  document.documentElement ? begin() : document.addEventListener('DOMContentLoaded', begin);
})();
"""


def same_folder(one, other) -> bool:
    try:
        return bool(one and other) and Path(one).resolve() == Path(other).resolve()
    except OSError:
        return False


def attribute(metadata: dict, name: str) -> str:
    return str(((metadata.get("customAttributes") or {}).get(name) or {}).get("value") or "")


class Epic(stores.Store):
    store_name = "Epic Games"
    umu_store = "egs"
    gamesdb_store = "epic"
    tools = (LEGENDARY,)
    home = "https://store.epicgames.com/"
    shop_search = "https://store.epicgames.com/browse?q={}&sortBy=relevancy"
    shop_schemes = ("com.epicgames.launcher",)
    shop_page = r"store\.epicgames\.com/(?:[\w-]+/)?p/([^/?#]+?)(?:-[0-9a-f]{6})?(?:[/?#]|$)"
    shop_bought = r"epicgames\.com/(?:[\w-]+/)?(?:purchase|cart|order|download|account|redeem)|payment-website"
    shop_claims = r"^POST https://[\w.-]+\.epicgames\.com/purchase/confirm-order"
    shop_client = r"epicgames\.com/(?:[\w-]+/)?download(?:/|\?|$)|/launcher/api/installer/|EpicGamesLauncher|EpicInstaller"
    shop_script = SHOP_SCRIPT
    shop_art = True
    art_of = 2                                       # 1.0 took Epic's shop banners, in shapes that fit nothing here

    def catalogue(self):
        from .shop import EpicShop
        return EpicShop(self)

    def shop_guide(self) -> list:
        return [(self.tr("guide_buy"), self.tr("guide_buy_text", store=self.store_name)), (self.tr("guide_free"), self.tr("epic_guide_free")),
                (self.tr("guide_install"), self.tr("guide_install_text", store=self.store_name))]

    # ── legendary ────────────────────────────────────────────────────────
    @property
    def home_dir(self) -> Path:
        return self.api.storage.path("legendary", "x").parent

    def _env(self) -> dict:
        return {"LEGENDARY_CONFIG_PATH": self.home_dir, "XDG_CACHE_HOME": self.api.storage.cache_dir}

    def legendary(self, *args, timeout: float = 180.0):
        """Ask legendary something. Raises with what it says went wrong."""
        answer = stores.ask(self.box.command(LEGENDARY, *args), self._env(), timeout)
        if answer.code != 0:
            raise StepError(answer.error or "legendary gave up without saying why.")
        return answer

    def _json(self, *args, timeout: float = 180.0):
        answer = self.legendary(*args, timeout=timeout)
        try:
            return json.loads(answer.out)
        except ValueError:
            raise StepError(answer.error or "legendary's answer could not be read.") from None

    # ── the account ──────────────────────────────────────────────────────
    def sign_in_page(self):
        # Its page looks for robots, and takes everybody for one who is not in a browser they use every day.
        return stores.SignInPage(store=self.store_name, address=SIGN_IN, caught=self.code_from, read=self.code_on_page,
                                 finish=self.use_code, paste=self.tr("epic_paste"), outside=True, note=self.tr("epic_note"))

    # ── the library and the website are one sign-in ──────────────────────
    web_signs = ("EPIC_SSO", "EPIC_SSO_RM", "EPIC_BEARER_TOKEN", "EPIC_EG1", "REFRESH_EPIC_EG1")
    web_lives = ("EPIC_SSO", "EPIC_BEARER_TOKEN")
    web_asks = r"^https://(?:www\.)?epicgames\.com/id/(?:login|register)(?:[/?#]|$)"
    can_pass = quiet_sign_in = True

    def web_pass(self, address: str) -> str:
        """The page Epic's own launcher opens its shop through, with a code that is good once and for five minutes."""
        self.ensure_tools()
        code = str(self._json("get-token", "--json", timeout=60).get("code") or "")
        if not re.fullmatch(r"[0-9A-Za-z]{16,128}", code):
            raise StepError("legendary had no code to give.")
        host = urlsplit(address).hostname or ""
        there = address if host == "epicgames.com" or host.endswith(".epicgames.com") else self.shop_home
        return PASS + urlencode({"exchangeCode": code, "redirectUrl": there})

    def is_pass(self, address: str) -> bool:
        return address.startswith(PASS)

    def after_sign_in(self, address: str) -> str:
        there = (parse_qs(urlsplit(address).query).get("redirectUrl") or parse_qs(urlsplit(address).query).get("redirect_uri") or [""])[0]
        parts = urlsplit(there)
        return there if parts.scheme == "https" and (parts.hostname or "").endswith(".epicgames.com") and "/id/" not in parts.path else ""

    @staticmethod
    def code_from(address: str) -> str:
        """The code in an address on this computer, which is where Epic sends its own launcher."""
        parts = urlsplit(address)
        if parts.hostname in ("localhost", "127.0.0.1"):
            return (parse_qs(parts.query).get("code") or [""])[0]
        return ""

    @staticmethod
    def code_on_page(_address: str, text: str) -> str:
        """The page after signing in: nothing but ``{"redirectUrl": …, "authorizationCode": …}``."""
        found = CODE.search(text)
        return "" if found is None or found[1] == "null" else found[1]

    def use_code(self, code: str) -> str:
        self.ensure_tools()
        answer = stores.ask(self.box.command(LEGENDARY, "auth", "--code", code), self._env())
        name = str(self.user().get("displayName") or "")
        if answer.code != 0 or not name:
            self.log.warning("signing in: %s", answer.error)
            raise StepError(self.tr("epic_no_login"))
        return name

    def user(self) -> dict:
        return read_json(self.home_dir / "user.json", {}) or {}

    def forget_account(self) -> None:
        stores.ask(self.box.command(LEGENDARY, "auth", "--delete"), self._env())
        (self.home_dir / "user.json").unlink(missing_ok=True)

    # ── the library ──────────────────────────────────────────────────────
    def fetch_games(self, progress: Progress) -> list:
        games = []
        for entry in self._json("list", "--json", "--third-party", timeout=900):
            game = self.read_game(entry)
            if game is not None:
                games.append(game)
        return games

    def read_game(self, entry: dict):
        """One entry of legendary's list, or ``None`` for something that is not a game."""
        about = entry.get("metadata") or {}
        kinds = {c.get("path") for c in about.get("categories") or []}
        if kinds and not kinds & {"games", "games/edition", "games/edition/base", "applications", "games/experiences"} \
                and kinds & {"digitalextras", "plugins", "plugins/engine", "addons", "editors", "engines", "projects", "assets"}:
            return None
        managed = attribute(about, "ThirdPartyManagedApp") or attribute(about, "ThirdPartyManagedProvider")
        ubisoft = "ubisoft" in managed.lower() or attribute(about, "partnerLinkType") == "ubisoft"
        version = ((entry.get("asset_infos") or {}).get("Windows") or {}).get("build_version") or ""
        images = {i.get("type"): i.get("url") for i in about.get("keyImages") or [] if i.get("url")}
        art = {kind: next((images[name] for name in names if images.get(name)), "") for kind, names in PICTURES.items()}
        facts = {"description": about.get("longDescription") or about.get("description") or "",
                 "developers": [about["developer"]] if about.get("developer") else []}
        if facts["description"].strip().lower() == str(entry.get("app_title")).strip().lower():
            facts["description"] = ""                  # Epic's own list often has the title there again
        why = "" if version and not managed else self.tr("epic_managed", app=managed) if managed else self.tr("epic_nothing")
        return stores.StoreGame(
            id=entry["app_name"], title=str(entry.get("app_title") or entry["app_name"]).strip(), platforms=["windows"],
            metadata=facts, art={k: v for k, v in art.items() if v}, installable=not why, why_not=why,
            url="https://store.epicgames.com/browse?q=" + (entry.get("app_title") or "").replace(" ", "+"),
            data={"version": version, "ubisoft": ubisoft, "offline": attribute(about, "CanRunOffline") != "false",
                  "dlcs": [[d.get("app_name"), d.get("app_title")] for d in entry.get("dlcs") or []
                           if (d.get("asset_infos") or {}).get("Windows")]})

    def fetch_updates(self, installed: dict) -> set[str]:
        """Legendary has just asked Epic for every version, so nothing more has to be asked here.

        A copy that was found on the disk and never compared with Epic's list
        counts as old: legendary writes down the newest version for it,
        whatever it is.
        """
        out = set()
        for key, entry in self.on_disk().items():
            if key in installed and entry.get("needs_verification"):
                entry = self.know_better(key) or entry
                if entry.get("needs_verification"):
                    out.add(key)
            meta = read_json(self.home_dir / "metadata" / f"{key}.json", {}) or {}
            newest = ((meta.get("asset_infos") or {}).get(entry.get("platform") or "Windows") or {}).get("build_version")
            if key in installed and newest and newest != entry.get("version"):
                out.add(key)
        return out

    def on_disk(self) -> dict:
        """What legendary itself has written down as installed."""
        return read_json(self.home_dir / "installed.json", {}) or {}

    def fetch_details(self, game, platform: str):
        found = self._json("info", game.id, "--platform", "Windows", "--json")
        manifest, about = found.get("manifest") or {}, found.get("game") or {}
        if not manifest:
            raise StepError(self.tr("epic_nothing"))
        have = dict(map(tuple, game.data.get("dlcs") or []))
        for dlc in about.get("owned_dlc") or []:
            if dlc.get("installable", True):
                have.setdefault(dlc.get("app_name"), dlc.get("title"))
        return stores.Details(download=int(manifest.get("download_size") or 0), disk=int(manifest.get("disk_size") or 0),
                              dlcs=[(key, title, 0) for key, title in have.items()],
                              note=self.tr("epic_ubisoft") if game.data.get("ubisoft") else "")

    # ── the files ────────────────────────────────────────────────────────
    def fetch(self, game, choice, record, progress: Progress) -> dict:
        self._download(game.id, game.title, choice.folder, progress, new=record is None)
        for dlc in choice.dlcs:
            title = dict(map(tuple, game.data.get("dlcs") or [])).get(dlc, dlc)
            self._download(dlc, title, choice.folder, progress, new=dlc not in self.on_disk())
        return self._as_record(game.id)

    def _download(self, app: str, title: str, folder: str, progress: Progress, *, new: bool, verb: str = "install",
                  extra: tuple = ()) -> None:
        before = (self.on_disk().get(app) or {}).get("version")
        size = 0
        try:
            size = int((self._json("info", app, "--platform", "Windows", "--json").get("manifest") or {}).get("download_size") or 0)
        except StepError as exc:
            progress.line(str(exc))
        cmd = [verb, app, "--skip-sdl", "--skip-dlcs", *extra]
        if new:
            cmd += ["--base-path", folder, "--platform", "Windows"]
        problems: list[str] = []
        said = stores.DownloadLog(progress, size, title)

        def heard(line: str):
            for mark in ("! Failure:", "Installation failed after", "The following exception occurred"):
                if mark in line:
                    problems.append(line.split("! Failure:")[-1].strip())
            return said(line)

        stores.work(self.box.command(LEGENDARY, "-y", *cmd), progress, env=self._env(), on_line=heard, text=title)
        # It ends well as far as the system is told, also after a download
        # that fell over; whether the game is there is what counts.
        now = self.on_disk().get(app) or {}
        if not now.get("version") or problems:
            raise StepError(problems[0] if problems else self.tr("epic_not_finished", name=title))
        if before and verb == "install" and not new and now.get("version") == before:
            progress.line(f"{title}: nothing to download")

    def _as_record(self, app: str) -> dict:
        entry = self.on_disk().get(app)
        if not entry:
            raise StepError(self.tr("epic_not_finished", name=app))
        return {"path": entry["install_path"], "version": entry.get("version") or "", "platform": "windows",
                "exe": entry.get("executable") or ""}

    def verify(self, game, record: dict, progress: Progress) -> dict:
        self._download(game.id, game.title, "", progress, new=False, verb="repair")
        return self._as_record(game.id)

    def left(self, game, record: dict) -> None:
        for dlc, _title in game.data.get("dlcs") or []:
            if dlc in self.on_disk():
                self.legendary("-y", "uninstall", dlc, "--keep-files", "--skip-uninstaller")
        if game.id in self.on_disk():
            self.legendary("-y", "uninstall", game.id, "--keep-files", "--skip-uninstaller")

    def moved(self, game, record: dict) -> None:
        self.legendary("-y", "move", game.id, str(Path(record["path"]).parent), "--skip-move")

    def adopt(self, game, folder: Path, progress: Progress) -> dict:
        """Legendary compares what is there with Epic's list, and fetches what is different the next time."""
        wanted = [folder, folder / stores.folder_name(game.title)]
        errors = ""
        for place in dict.fromkeys(wanted):
            if not place.is_dir():
                continue
            answer = stores.ask(self.box.command(LEGENDARY, "-y", "import", game.id, str(place), "--with-dlcs",
                                                 "--platform", "Windows"), self._env(), timeout=1800)
            if game.id in self.on_disk():
                self.know_better(game.id)
                return self._as_record(game.id)
            errors = answer.error or errors
        raise StepError(errors or self.tr("store_import_not_it", name=game.title))

    @staticmethod
    def other_copies() -> list[tuple[str, Path]]:
        """Where other launchers' legendary keeps its files, as ``[(whose, folder)]``."""
        config = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
        return [("Heroic", config / "heroic/legendaryConfig/legendary"), ("legendary", config / "legendary"),
                ("Heroic", Path.home() / ".var/app/com.heroicgameslauncher.hgl/config/heroic/legendaryConfig/legendary")]

    def elsewhere(self) -> dict:
        out = {}
        for by, folder in self.other_copies():
            for key, entry in (read_json(folder / "installed.json", {}) or {}).items():
                if not entry.get("is_dlc") and str(entry.get("platform") or "Windows").startswith("Win"):
                    out.setdefault(key, {"path": entry["install_path"], "platform": "windows", "by": by})
        return out

    def know_better(self, key: str) -> dict | None:
        """Take over what the launcher that installed a game knows of it: the version, and the list of files that goes with it.

        Legendary takes any copy it finds for the newest version. A game that
        is really an older one then never gets its update, and is refused when
        it goes online.
        """
        mine = self.on_disk()
        entry = mine.get(key)
        for _by, folder in self.other_copies() if entry else ():
            theirs = (read_json(folder / "installed.json", {}) or {}).get(key) or {}
            if theirs.get("needs_verification") or not theirs.get("version") or not same_folder(theirs.get("install_path"), entry["install_path"]):
                continue
            name = re.sub(r'[<>:"/\\|?*]', "", f"{key}_{theirs.get('platform') or 'Windows'}_{theirs['version']}") + ".manifest"
            if not (folder / "manifests" / name).is_file():
                continue
            (self.home_dir / "manifests").mkdir(parents=True, exist_ok=True)
            shutil.copyfile(folder / "manifests" / name, self.home_dir / "manifests" / name)
            known = {k: theirs[k] for k in ("version", "executable", "launch_parameters", "prereq_info", "install_size", "install_tags", "egl_guid",
                                            "can_run_offline", "requires_ot") if k in theirs}
            mine[key] = {**entry, **known, "needs_verification": False}
            write_json(self.home_dir / "installed.json", mine)
            if theirs.get("install_tags"):
                self._keep_tags(key, theirs["install_tags"])
            if self.record(key):
                self.remember(key, {"version": theirs["version"]})
            return mine[key]
        return None

    def _keep_tags(self, key: str, tags: list) -> None:
        """Which parts of a large game are wanted. Legendary fetches the usual ones and deletes the others unless it is told."""
        file = self.home_dir / "config.ini"
        config = configparser.RawConfigParser(strict=False, comment_prefixes=(";", "#"))
        config.optionxform = str
        config.read(file, encoding="utf-8")
        if not config.has_section(key):
            config.add_section(key)
        config.set(key, "install_tags", ",".join(map(str, tags)))
        with open(file, "w", encoding="utf-8") as f:
            config.write(f)

    # ── saves ────────────────────────────────────────────────────────────
    has_saves = True

    def has_cloud(self, game, record: dict) -> bool | None:
        about = (read_json(self.home_dir / "metadata" / f"{game.id}.json", {}) or {}).get("metadata")
        return bool(attribute(about, "CloudSaveFolder")) if isinstance(about, dict) else None

    def save_places(self, game, record: dict) -> list:
        about = (read_json(self.home_dir / "metadata" / f"{game.id}.json", {}) or {}).get("metadata") or {}
        said, account = attribute(about, "CloudSaveFolder").replace("\\", "/"), str(self.user().get("account_id") or "")
        if not said or not account or not record.get("path"):
            return []
        there = stores.windows_folders(self.compat_dir(game) / "pfx")
        if not there["user"].is_dir():
            return []                                    # it was never started, and there is nowhere to put anything yet
        roots = {"{installdir}": Path(record["path"]), "{appdata}": there["local"], "{userdir}": there["documents"], "{userprofile}": there["user"], "{usersavedgames}": there["saved"]}
        first, _, rest = said.partition("/")
        root = roots.get(first.lower())
        rest = re.sub(r"\{epicid\}", account, rest, flags=re.I)
        if root is None or "{" in rest or "%" in rest:
            self.log.info("%s saves somewhere that is not known here: %s", game.title, said)
            return []
        listed = lambda name: [p.strip().replace("\\", "/") for p in attribute(about, name).split(",") if p.strip()]       # noqa: E731
        folder, only = stores.inside(root, rest), listed("CloudIncludeList")
        if folder in roots.values() and not only:
            return []                                    # all of the game, or all of somebody's documents, is no save
        return [stores.Place(folder, "epic", only, listed("CloudExcludeList"))]

    def _saves(self, game, folder: Path, *how) -> stores.Answer:
        answer = stores.ask(self.box.command(LEGENDARY, "-y", "sync-saves", game.id, "--save-path", str(folder), "--accept-path", *how), self._env(), 300)
        # It ends well also when a part of it did not come, and only says so.
        if answer.code != 0 or answer.error or "may be incomplete" in answer.err:
            raise StepError(answer.error or self.tr("saves_no_answer", store=self.store_name))
        return answer

    def save_pull(self, game, place, into: Path) -> None:
        self.ensure_tools()
        self._saves(game, into, "--skip-upload")

    def save_push(self, game, place, out_of: Path) -> None:
        self._saves(game, out_of, "--skip-download", "--force-upload")

    # ── running it ───────────────────────────────────────────────────────
    def set_up(self, game, record: dict, box) -> None:
        box.run("reg", "add", LAUNCHER_KEY, "/f", text=self.tr("store_step_setup"))
        needs = (self.on_disk().get(game.id) or {}).get("prereq_info") or {}
        program = stores.real_path(Path(record["path"]), needs["path"]) if needs.get("path") else None
        if program is not None:
            box.run(str(program), *shlex.split(needs.get("args") or ""), text=needs.get("name") or program.name)
        if game.data.get("ubisoft") and not list(box.drive_c.glob("Program Files*/Ubisoft/Ubisoft Game Launcher/upc.exe")):
            installer = self.api.storage.path("redist", "UbisoftConnectInstaller.exe")
            if not installer.is_file():
                download(UBISOFT, installer, box.progress, "Getting Ubisoft Connect")
            box.run(str(installer), "/S", text="Installing Ubisoft Connect")

    def find_program(self, game, record: dict) -> str | None:
        """Legendary has it written down. Asking it what it would run takes it a second or two each time."""
        said = self.on_disk().get(game.id) or {}
        program = stores.real_path(Path(record["path"]), str(said["executable"])) if said.get("executable") else None
        return str(program) if program is not None else None

    def start_of(self, game, record: dict):
        """What legendary would run. It asks Epic for the ticket a game shows when it starts."""
        ask = ["launch", game.id, "--json", "--no-wine", "--skip-version-check"]
        language = str(self.config.get("language") or "")
        if language:
            ask += ["--language", language]
        try:
            found = self._json(*ask, timeout=60)
        except StepError as exc:
            if not game.data.get("offline", True):
                raise
            self.log.info("%s is started without Epic: %s", game.title, exc)
            found = self._json(*ask, "--offline", timeout=60)
        folder = Path(found["game_directory"])
        program = stores.real_path(folder, found["game_executable"])
        if program is None:
            raise StepError(self.tr("store_files_gone", path=str(folder / found["game_executable"])))
        # Its working directory is the program's folder, in the capitals Epic
        # writes it with – which are not always those on the disk.
        cwd = Path(found.get("working_directory") or program.parent)
        env = {k: v for k, v in (found.get("environment") or {}).items() if k not in ("WINEPREFIX", "STEAM_COMPAT_DATA_PATH")}
        # The quotes are Windows' own, around what has a space in it. Here every argument is by itself already.
        args = [a.replace('"', "") for a in found.get("game_parameters") or []]
        args += [a for name in ("user_parameters", "egl_parameters") for a in found.get(name) or []]
        return stores.Start(str(program), args, env, str(cwd if cwd.is_dir() else program.parent))

    # ── the overlay ──────────────────────────────────────────────────────
    def more_actions(self, game, record):
        if not record:
            return []
        return [(self.tr("epic_overlay"), lambda _g: self.add_overlay(game.id))]

    def add_overlay(self, key: str) -> bool:
        """Epic's overlay, which some games need to play with others. One copy, and switched on for this game."""
        def work(game, _record, progress):
            place = self.api.storage.path("overlay", "x").parent
            info = read_json(self.home_dir / "overlay_install.json", {}) or {}
            if not info.get("install_path") or not Path(info["install_path"]).is_dir():
                shutil.rmtree(place, ignore_errors=True)
                stores.work(self.box.command(LEGENDARY, "-y", "eos-overlay", "install", "--path", str(place)), progress,
                            env=self._env(), on_line=stores.DownloadLog(progress, 0, self.tr("epic_overlay")))
            self.do_set_up(game, progress)
            stores.work(self.box.command(LEGENDARY, "-y", "eos-overlay", "enable", "--prefix",
                                         str(self.compat_dir(game) / "pfx")), progress, env=self._env())
        return self._work_on(key, self.tr("epic_overlay"), work)
