"""GOG, through gogdl.

https://github.com/Heroic-Games-Launcher/heroic-gogdl signs in and downloads.
What is in the account and what the games are is asked of GOG here, and the
setting up of a game – the registry keys and runtimes GOG's own installer
would have put in – is done the way its manifest says.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import requests
from PySide6.QtCore import QLocale

from playrax.api import read_json, require
from playrax.api.run import Progress, StepError

stores = require("storefronts")

GOGDL = stores.Tool("gogdl", "1.4.1", {
    "x86_64": ("https://github.com/Heroic-Games-Launcher/heroic-gogdl/releases/download/v1.4.1/gogdl_linux_x86_64",
               "685d550ee0ccc509e368da375822a44226206ffe39c5ed1bb8967014aab3dd2c"),
    "arm64": ("https://github.com/Heroic-Games-Launcher/heroic-gogdl/releases/download/v1.4.1/gogdl_linux_arm64",
              "3c7cb0ebda58b1cd13797f422cfe5dcc058df72f5a0d5160ed6c9f9862758428")}, python=True)

SIGN_IN = ("https://auth.gog.com/auth?client_id=46899977096215655&redirect_uri=https%3A%2F%2Fembed.gog.com"
           "%2Fon_login_success%3Forigin%3Dclient&response_type=code&layout=galaxy")
LIBRARY = "https://galaxy-library.gog.com/users/{user}/releases"
BUILDS = "https://content-system.gog.com/products/{id}/os/{platform}/builds?generation=2&_version=2"
PRODUCT = "https://api.gog.com/products/{id}?expand=downloads"
USER = "https://users.gog.com/users/{user}"
PLATFORMS = {"windows": "windows", "linux": "linux"}
#: Where the saves of a game are, by the number it has as a program of GOG's.
ABOUT_SAVES = "https://remote-config.gog.com/components/galaxy_client/clients/{client}?component_version=2.0.45"
_ROOT = re.compile(r"^<\?(\w+)\?>[\\/]*(.*)$")


def language_name(code: str) -> str:
    """``de-DE`` as its own speakers write it. GOG has a few codes of its own."""
    locale = QLocale(code.replace("-", "_"))
    name = locale.nativeLanguageName() or QLocale.languageToString(locale.language())
    return (name[:1].upper() + name[1:]) if name and locale.language() != QLocale.Language.C else code


class Gog(stores.Store):
    store_name = "GOG"
    umu_store = "gog"
    gamesdb_store = "gog"
    tools = (GOGDL,)
    home = "https://www.gog.com/"
    shop_search = "https://www.gog.com/en/games?query={}"          # without the language it forgets what was looked for
    shop_schemes = ("goggalaxy",)
    shop_page = r"gog\.com/(?:\w\w/)?game/([^/?#]+)"
    shop_bought = r"gog\.com/(?:\w\w/)?(?:checkout|order|cart|redeem|account)|/giveaway/claim"
    web_signs = ("gog-al",)
    shop_claims = r"^(?:GET|POST) https://www\.gog\.com/giveaway/claim"
    shop_client = r"gog\.com/(?:\w\w/)?galaxy(?:/|\?|$)|GOG_Galaxy"
    quiet_sign_in = True                             # its sign-in page sends whoever is signed in straight on

    def catalogue(self):
        from .shop import GogShop
        return GogShop(self)

    # ── gogdl ────────────────────────────────────────────────────────────
    @property
    def tokens(self) -> Path:
        return self.api.storage.path("auth.json")

    @property
    def redist(self) -> Path:
        return self.api.storage.path("redist", "x").parent

    def support(self, key: str) -> Path:
        """What GOG's installer would have run and thrown away, kept apart from the game."""
        return self.api.storage.path("support", key, "x").parent

    def manifest(self, key: str) -> Path:
        return self.api.storage.path("gogdl", "heroic_gogdl", "manifests", key)

    def _env(self) -> dict:
        return {"GOGDL_CONFIG_PATH": self.api.storage.path("gogdl", "x").parent, "XDG_CACHE_HOME": self.api.storage.cache_dir}

    def _command(self, *args) -> list[str]:
        return self.box.command(GOGDL, "--auth-config-path", str(self.tokens), *args)

    def _json(self, *args, timeout: float = 180.0) -> dict:
        answer = stores.ask(self._command(*args), self._env(), timeout)
        try:
            found = json.loads(answer.out.strip().splitlines()[-1])
        except (ValueError, IndexError):
            raise StepError(answer.error or self.tr("gog_nothing")) from None
        return found if isinstance(found, dict) else {}

    # ── the account ──────────────────────────────────────────────────────
    def sign_in_page(self):
        return stores.SignInPage(store=self.store_name, address=SIGN_IN, caught=self.code_from, finish=self.use_code,
                                 paste=self.tr("gog_paste"))

    @staticmethod
    def code_from(address: str) -> str:
        parts = urlsplit(address)
        if parts.hostname == "embed.gog.com" and parts.path.startswith("/on_login_success"):
            return (parse_qs(parts.query).get("code") or [""])[0]
        return ""

    def use_code(self, code: str) -> str:
        self.ensure_tools()
        found = self._json("auth", "--code", code)
        if found.get("error") or not found.get("access_token"):
            raise StepError(self.tr("gog_no_login"))
        self.tokens.chmod(0o600)
        try:
            about = self._get(USER.format(user=found["user_id"]), found)
        except requests.RequestException:
            about = {}
        return str(about.get("username") or self.store_name)

    def credentials(self) -> dict:
        """The session, made new by gogdl when it has run out."""
        found = self._json("auth")
        if not found.get("access_token"):
            raise StepError(self.tr("gog_signed_out"))
        return found

    def forget_account(self) -> None:
        self.tokens.unlink(missing_ok=True)

    @staticmethod
    def _get(address: str, who: dict | None = None, params: dict | None = None):
        headers = {"User-Agent": "Playrax", **({"Authorization": f"Bearer {who['access_token']}"} if who else {})}
        answer = requests.get(address, headers=headers, params=params, timeout=30)
        answer.raise_for_status()
        return answer.json()

    # ── the library ──────────────────────────────────────────────────────
    def fetch_games(self, progress: Progress) -> list:
        who = self.credentials()
        owned, page = {}, None
        while True:
            found = self._get(LIBRARY.format(user=who["user_id"]), who, {"page_token": page} if page else None)
            for item in found.get("items") or []:
                if item.get("platform_id") == "gog":
                    owned[str(item["external_id"])] = item
            page = found.get("next_page_token")
            if not page:
                break
        with ThreadPoolExecutor(8) as pool:
            games = list(pool.map(self._about, owned))
        return [game for game in games if game is not None]

    def _about(self, key: str):
        """What a thing in the account is. DLC and packs are in there as well, and are not games."""
        known = self.known.peek().get(key)
        if not known or "platforms" not in known:
            found = stores.fetch_from_gamesdb("gog", key)
            if found is None:
                return self.game(key)                       # not reached: as it was the last time
            if not found:
                found = self._from_shop(key)
            if not found:
                return None
            known = found
            with self.known.edit() as data:
                data[key] = {**found, "at": time.time()}
        if known.get("type") not in ("game", "", None):
            return None
        platforms = [p for p in ("linux", "windows") if p in known["platforms"]] or ["windows"]
        return stores.StoreGame(id=key, title=known["title"] or key, platforms=platforms,
                                url=f"https://www.gog.com/en/games?query={requests.utils.quote(known['title'])}")

    def _from_shop(self, key: str) -> dict:
        """For the few the database has never heard of."""
        try:
            product = self._get(f"https://api.gog.com/products/{key}")
        except (requests.RequestException, ValueError):
            return {}
        works = product.get("content_system_compatibility") or {}
        return {"type": product.get("game_type") or "game", "title": product.get("title") or key, "metadata": {}, "art": {},
                "platforms": [p for p in ("windows", "linux") if works.get(p)], "steam_appid": ""}

    def fetch_updates(self, installed: dict) -> set[str]:
        with ThreadPoolExecutor(6) as pool:
            return {key for key, newer in zip(installed, pool.map(self._is_old, installed, installed.values()), strict=True) if newer}

    def _is_old(self, key: str, record: dict) -> bool:
        try:
            if record.get("platform") == "linux":
                newest = self._linux_version(key)
                return bool(newest and record.get("version") and newest != record["version"])
            builds = self._get(BUILDS.format(id=key, platform="windows")).get("items") or []
            newest = next((b for b in builds if not b.get("branch")), None)
            return bool(newest and record.get("build") and str(newest["build_id"]) != str(record["build"]))
        except (requests.RequestException, ValueError, KeyError):
            return False

    def _linux_version(self, key: str) -> str:
        installers = (self._get(PRODUCT.format(id=key)).get("downloads") or {}).get("installers") or []
        return next((str(i.get("version") or "") for i in installers if i.get("os") == "linux"), "")

    def fetch_details(self, game, platform: str):
        found = self._json("info", game.id, "--platform", platform, "--with-dlcs", timeout=300)
        languages = [str(code) for code in found.get("languages") or [] if code]
        wanted = self._language(languages)
        dlcs = []
        for dlc in found.get("dlcs") or []:
            get, disk = self._size(dlc.get("size") or {}, wanted)
            dlcs.append((str(dlc["id"]), dlc.get("title") or str(dlc["id"]), disk, get))
        if "size" in found:
            get, disk = self._size(found["size"], wanted)
        else:
            get, disk = int(found.get("download_size") or 0), int(found.get("disk_size") or 0)
        return stores.Details(download=get, disk=disk, languages=[(c, language_name(c)) for c in languages], dlcs=dlcs,
                              folder=found.get("folder_name") or "",
                              data={"folder": found.get("folder_name") or "", "build": found.get("buildId") or "",
                                    "version": found.get("versionName") or "", "size": get})

    def _language(self, languages: list[str]) -> str:
        mine = str(self.config.get("language") or self.api.i18n.language)
        return next((c for c in languages if c.lower().split("-")[0] == mine.lower().split("-")[0]),
                    next((c for c in languages if c.startswith("en")), languages[0] if languages else ""))

    @staticmethod
    def _size(sizes: dict, language: str) -> tuple[int, int]:
        """The part everybody gets and the part of one language, as ``(to download, on the disk)``."""
        parts = [sizes.get("*") or {}, sizes.get(language) or {}]
        return sum(int(p.get("download_size") or 0) for p in parts), sum(int(p.get("disk_size") or 0) for p in parts)

    # ── the files ────────────────────────────────────────────────────────
    def fetch(self, game, choice, record, progress: Progress) -> dict:
        # Asked again: what is newest now is what is fetched, and an update
        # was chosen for a day ago.
        now = self.fetch_details(game, choice.platform)
        folder = Path(record["path"]) if record else Path(choice.folder) / (now.folder or stores.folder_name(game.title))
        verb = "update" if record else "download"
        self._gogdl(verb, game, choice, folder if record else Path(choice.folder), now.download, progress)
        return self._check(game, folder, choice, now)

    def _gogdl(self, verb: str, game, choice, folder: Path, size: int, progress: Progress) -> None:
        cmd = [verb, game.id, "--platform", choice.platform, "--path", str(folder), "--support", str(self.support(game.id))]
        cmd += ["--with-dlcs", "--dlcs", ",".join(map(str, choice.dlcs))] if choice.dlcs else ["--skip-dlcs"]
        if choice.language:
            cmd += ["--lang", choice.language]
        if verb == "repair" and choice.platform == "windows" and not self.manifest(game.id).is_file():
            cmd[0] = "update"                        # nothing to compare with: everything is looked at and fetched if need be
        stores.work(self._command(*cmd), progress, env=self._env(), text=game.title,
                    on_line=stores.DownloadLog(progress, size, game.title))

    def _check(self, game, folder: Path, choice, now) -> dict:
        there = (folder / "start.sh").is_file() if choice.platform == "linux" else self._info(folder, game.id) is not None
        if not there:
            raise StepError(self.tr("gog_not_finished", name=game.title))
        return {"path": str(folder), "platform": choice.platform, "version": now.data.get("version") or "",
                "build": now.data.get("build") or ""}

    def verify(self, game, record: dict, progress: Progress) -> dict:
        choice = self.choice_of(record)
        self._gogdl("repair", game, choice, Path(record["path"]), 0, progress)
        return {}

    def left(self, game, record: dict) -> None:
        self.manifest(game.id).unlink(missing_ok=True)      # or the next install is taken for an update of this one
        shutil.rmtree(self.support(game.id), ignore_errors=True)

    def adopt(self, game, folder: Path, progress: Progress) -> dict:
        found: dict = {}
        for place in (folder, folder / stores.folder_name(game.title)):
            if place.is_dir():
                try:
                    found = self._json("import", str(place))
                except StepError:
                    continue
                if found.get("appName") or (place / "start.sh").is_file():
                    folder = place
                    break
        key = str(found.get("appName") or "")
        if key and key != game.id:
            raise StepError(self.tr("gog_wrong_game", found=found.get("title") or key, name=game.title))
        if not found:
            raise StepError(self.tr("store_import_not_it", name=game.title))
        return {"path": str(folder), "platform": found.get("platform") or "windows", "version": found.get("versionName") or "",
                "build": found.get("buildId") or "", "language": found.get("installedLanguage") or "",
                "dlcs": [str(d) for d in found.get("dlcs") or []]}

    def elsewhere(self) -> dict:
        out = {}
        config = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
        for file in (config / "heroic/gog_store/installed.json",
                     Path.home() / ".var/app/com.heroicgameslauncher.hgl/config/heroic/gog_store/installed.json"):
            for entry in (read_json(file, {}) or {}).get("installed") or []:
                if entry.get("install_path") and str(entry.get("platform")).lower() in PLATFORMS:
                    out.setdefault(str(entry["appName"]), {"path": entry["install_path"], "platform": entry["platform"].lower(), "by": "Heroic"})
        return out

    # ── getting it ready ─────────────────────────────────────────────────
    def set_up(self, game, record: dict, box) -> None:
        """What the manifest asks for: GOG's script for the registry, or its own little installers, and the runtimes."""
        manifest = read_json(self.manifest(game.id), None)
        if not isinstance(manifest, dict):
            box.progress.line("There is no manifest for this game, so nothing is set up.")
            return
        old = int(manifest.get("version") or 2) == 1
        product = manifest.get("product") or {}
        wanted = [d["redist"] for d in product.get("depots") or [] if d.get("redist")] if old else list(manifest.get("dependencies") or [])
        scripted = bool(manifest.get("scriptInterpreter")) and not old
        runtimes = self._runtimes(list(dict.fromkeys([*wanted, *(["ISI"] if scripted else [])])), box.progress)
        folder, support = Path(record["path"]), self.support(game.id)
        language = str(record.get("language") or "en-US")
        english = QLocale.languageToString(QLocale(language.replace("-", "_")).language()) or "English"
        common = ["/VERYSILENT", f"/DIR={box.path(folder)}"]
        about = [f"/buildId={record.get('build') or product.get('timestamp') or ''}",
                 f"/versionName={record.get('version') or ''}", "/nodesktopshorctut", "/nodesktopshortcut"]      # GOG's own spelling
        installed = {game.id, *map(str, record.get("dlcs") or [])}
        if old:
            for step in product.get("support_commands") or []:
                if {language, english, "Neutral"} & set(step.get("languages") or []):
                    program = self._support_program(support, str(step.get("gameID")), step.get("executable") or "")
                    if program is not None:
                        box.run(str(program), *common, f"/Language={english.lower()}", f"/LANG={english.lower()}",
                                f"/ProductId={step.get('gameID')}", "/galaxyclient", *about, cwd=folder)
        else:
            for part in manifest.get("products") or []:
                key = str(part.get("productId"))
                if key not in installed:
                    continue
                more = [f"/Language={english}", f"/LANG={english}", f"/ProductId={key}", "/galaxyclient", *about,
                        f"/lang-code={language}"]
                if scripted:
                    script = self.redist / "__redist" / "ISI" / "scriptinterpreter.exe"
                    if script.is_file():
                        box.run(str(script), *common, *more, f"/supportDir={box.path(support)}", cwd=folder)
                elif part.get("temp_executable"):
                    program = self._support_program(support, key, part["temp_executable"])
                    if program is not None:
                        box.run(str(program), *common, *more, cwd=folder)
        for runtime in runtimes:
            about = runtime.get("executable") or {}
            program = stores.real_path(self.redist, about["path"]) if about.get("path") else None
            if program is None or runtime.get("dependencyId") == "ISI":
                continue
            args = shlex.split(about.get("arguments") or "")
            name = runtime.get("readableName") or program.name
            if runtime.get("dependencyId") == "PHYSXLEGACY":
                box.run("msiexec", "/i", box.path(program), *args, "/qb", text=name, cwd=self.redist)
            else:
                box.run(str(program), *args, text=name, cwd=self.redist)

    @staticmethod
    def _support_program(support: Path, key: str, name: str) -> Path | None:
        """One of GOG's own installers. Most are in a folder with the product's number, and some are not."""
        name = name.replace("\\", "/").lstrip("/")
        found = stores.real_path(support, f"{key}/{name}") or stores.real_path(support, name)
        if found is None:
            wanted = Path(name).name.lower()
            found = next((p for p in sorted(support.rglob("*")) if p.name.lower() == wanted and p.is_file()), None)
        return found if found is not None and found.is_file() else None

    def _runtimes(self, wanted: list[str], progress: Progress) -> list[dict]:
        """The runtimes a game asks for, out of the copy all games share. Fetched as they are first needed."""
        if not wanted:
            return []
        listing = self.redist / ".gogdl-redist-manifest"
        have = read_json(listing, {}) or {}
        got = set(have.get("HGLInstalled") or [])
        if not set(wanted) <= got:
            # All of them are named, those that are here too: what is left out is taken away.
            stores.work(self._command("redist", "--ids", ",".join(sorted(got | set(wanted))), "--path", str(self.redist)),
                        progress, env=self._env(), text="Runtimes", on_line=stores.DownloadLog(progress, 0, "Runtimes"))
            have = read_json(listing, {}) or {}
        by_id = {d.get("dependencyId"): d for d in have.get("depots") or []}
        return [by_id[name] for name in wanted if name in by_id]

    # ── saves ────────────────────────────────────────────────────────────
    has_saves = True

    def has_cloud(self, game, record: dict) -> bool | None:
        if record.get("platform") == "linux":
            return False                                 # GOG only has them for the Windows version of a game
        client = str((self._info(Path(record["path"]), game.id) or {}).get("clientId") or "") if record.get("path") else ""
        said = self.api.storage.store("cloud.json").peek().get(client) if client else {"enabled": False}
        return bool(said.get("enabled")) if said else None

    def save_places(self, game, record: dict) -> list:
        """GOG only has them for the Windows version of a game."""
        info = self._info(Path(record["path"]), game.id) or {} if record.get("path") and record.get("platform") != "linux" else {}
        client = str(info.get("clientId") or "")
        there = stores.windows_folders(self.compat_dir(game) / "pfx")
        if not client.isdigit() or not there["user"].is_dir():
            return []
        about = self.api.storage.store("cloud.json")
        said = (about.peek().get(client) or {})
        if time.time() - float(said.get("at") or 0) > 14 * 86400:
            try:
                storage = (((self._get(ABOUT_SAVES.format(client=client)).get("content") or {}).get("Windows") or {}).get("cloudStorage") or {})
            except (requests.RequestException, ValueError, AttributeError):
                if not said:
                    raise StepError(self.tr("saves_no_answer", store=self.store_name)) from None
                storage = None
            if storage is not None:
                said = {"at": time.time(), "enabled": bool(storage.get("enabled")), "locations": [[str(p.get("name")), str(p.get("location"))] for p in storage.get("locations") or []]}
                with about.edit() as data:
                    data[client] = said
        if not said.get("enabled"):
            return []
        roots = {"INSTALL": Path(record["path"]), "APPLICATION_DATA_LOCAL": there["local"], "APPLICATION_DATA_LOCAL_LOW": there["low"], "APPLICATION_DATA_ROAMING": there["roaming"],
                 "SAVED_GAMES": there["saved"], "DOCUMENTS": there["documents"]}
        out = []
        for name, where in said.get("locations") or [["__default", f"<?APPLICATION_DATA_LOCAL?>/GOG.com/Galaxy/Applications/{client}/Storage/Shared/Files"]]:
            found = _ROOT.match(where)
            root = roots.get(found[1]) if found else None
            folder = stores.inside(root, found[2]) if root is not None else None
            if folder is None or folder in roots.values() or "<?" in found[2]:
                self.log.info("%s saves somewhere that is not known here: %s", game.title, where)
                continue
            out.append(stores.Place(folder, name))
        return out

    def _saves(self, game, place, folder: Path, *how) -> None:
        # The time is that of nothing at all: what is newer is decided by Playrax, and this only does as it is told.
        answer = stores.ask(self._command("save-sync", str(folder), game.id, "--name", place.name, "--platform", "windows", "--ts", "0", *how), self._env(), 300)
        if answer.code != 0 or answer.error:             # a file that did not come is an error it only mentions
            raise StepError(answer.error or self.tr("saves_no_answer", store=self.store_name))

    def save_pull(self, game, place, into: Path) -> None:
        self.ensure_tools()
        self._saves(game, place, into, "--skip-upload")

    def save_push(self, game, place, out_of: Path) -> None:
        self._saves(game, place, out_of, "--force-upload")

    # ── running it ───────────────────────────────────────────────────────
    @staticmethod
    def _info(folder: Path, key: str) -> dict | None:
        for place in (folder, folder / "game"):
            try:
                return json.loads((place / f"goggame-{key}.info").read_text(encoding="utf-8-sig"))
            except (OSError, ValueError):
                continue
        return None

    def _tasks(self, game, record: dict) -> list[dict]:
        """The ways to start it that are programs, the usual one first."""
        tasks = [t for t in (self._info(Path(record["path"]), game.id) or {}).get("playTasks") or []
                 if t.get("path") and t.get("type", "FileTask") == "FileTask"]
        return sorted(tasks, key=lambda t: not t.get("isPrimary"))

    def start_options(self, game, record: dict) -> list:
        if record.get("platform") == "linux":
            return []
        return [(t["path"] + "|" + str(t.get("arguments") or ""), t.get("name") or Path(t["path"].replace("\\", "/")).stem)
                for t in self._tasks(game, record) if not t.get("isHidden")]

    def start_of(self, game, record: dict):
        folder = Path(record["path"])
        if record.get("platform") == "linux":
            return stores.Start(str(folder / "start.sh"), cwd=str(folder), platform="linux")
        tasks = self._tasks(game, record)
        if not tasks:
            raise StepError(self.tr("store_files_gone", path=str(folder)))
        chosen = self.launch_entry(game.id).get("start_option")
        task = next((t for t in tasks if t["path"] + "|" + str(t.get("arguments") or "") == chosen), tasks[0])
        program = stores.real_path(folder, task["path"])
        if program is None:
            raise StepError(self.tr("store_files_gone", path=str(folder / task["path"])))
        cwd = stores.real_path(folder, task["workingDir"]) if task.get("workingDir") else None
        args = task.get("arguments") or []
        if isinstance(args, str):
            args = [a.replace('"', "") for a in shlex.split(args, posix=False)]
        # Beside its program when GOG says nothing, which is where Windows starts one.
        return stores.Start(str(program), list(args), cwd=str(cwd or program.parent))
