"""Amazon Games, through nile.

https://github.com/imLinguin/nile signs this computer in with Amazon the way
Amazon's own launcher does, lists what the account has and downloads it. How
a game is set up and started is in its ``fuel.json``, which is read here.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from playrax.api import read_json, require, write_json
from playrax.api.run import Progress, StepError, dir_size

stores = require("storefronts")

NILE = stores.Tool("nile", "1.2.0", {
    "x86_64": ("https://github.com/imLinguin/nile/releases/download/v1.2.0/nile_linux_x86_64",
               "d73519514df9d52c50c6feec629373cc3a0d9504e087b6c7372a8ca8a95e7bfe"),
    "arm64": ("https://github.com/imLinguin/nile/releases/download/v1.2.0/nile_linux_arm64",
              "197859c629c47e4e4d7ed1d2a290b7bef1e778f891ff8ca42ba65dbb020ba751")})

_JSON5 = re.compile(r"""//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|[A-Za-z_$][\w$]*(?=\s*:)|,(?=\s*(?://[^\n]*\s*|/\*.*?\*/\s*)*[\]}])""",
                    re.S)


def read_fuel(folder: Path) -> dict:
    """A game's ``fuel.json``. It is JSON with comments, bare names and commas at the end in it, as people write them."""
    def plain(match: re.Match) -> str:
        found = match.group(0)
        if found.startswith(("//", "/*", ",")):
            return ""
        if found.startswith("'"):
            return json.dumps(found[1:-1].replace("\\'", "'"))
        return found if found.startswith('"') else json.dumps(found)

    try:
        text = (folder / "fuel.json").read_text(encoding="utf-8-sig")
        found = json.loads(_JSON5.sub(plain, text))
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


class Amazon(stores.Store):
    store_name = "Amazon Games"
    umu_store = "amazon"
    tools = (NILE,)
    home = "https://luna.amazon.com/claims/home"
    # What is claimed there may be for another store, and the address says so: "-epic", "-gog". These are Amazon's own.
    shop_schemes = ("amazon-games",)
    shop_page = r"/claims/([^/?#]+?)-aga/dp/"
    shop_bought = r"amazon\.com/claims/[^?#]*/dp/"
    web_signs = ("at-main", "sess-at-main")

    @property
    def home_dir(self) -> Path:
        return self.api.storage.path("nile", "x").parent

    def _env(self) -> dict:
        return {"NILE_CONFIG_PATH": self.home_dir.parent}

    def nile(self, *args, timeout: float = 180.0):
        return stores.ask(self.box.command(NILE, *args), self._env(), timeout)

    # ── the account ──────────────────────────────────────────────────────
    def sign_in_page(self):
        self._asking: dict = {}
        return stores.SignInPage(store=self.store_name, address=self._sign_in_address, caught=self.code_from,
                                 finish=self.use_code, paste=self.tr("amazon_paste"))

    def _sign_in_address(self) -> str:
        """nile makes the address up, with a number for this computer that is needed again afterwards."""
        self.ensure_tools()
        answer = self.nile("auth", "--login", "--non-interactive")
        if not answer.out.strip():                          # it will not while somebody is signed in, though nobody is here
            self.forget_account()
            answer = self.nile("auth", "--login", "--non-interactive")
        try:
            self._asking = json.loads(answer.out.strip().splitlines()[-1])
            return self._asking["url"]
        except (ValueError, IndexError, KeyError):
            raise StepError(answer.error or self.tr("store_signin_failed")) from None

    @staticmethod
    def code_from(address: str) -> str:
        parts = urlsplit(address)
        host = parts.hostname or ""
        if host == "amazon.com" or host.endswith(".amazon.com"):
            return (parse_qs(parts.query).get("openid.oa2.authorization_code") or [""])[0]
        return ""

    def use_code(self, code: str) -> str:
        asked = self._asking
        # Its answer has the account's keys in it, so nothing of it is ever written down.
        self.nile("register", "--code", code, "--code-verifier", asked["code_verifier"], "--serial", asked["serial"],
                  "--client-id", asked["client_id"], timeout=300)
        name = str((read_json(self.home_dir / "current_user.json", {}) or {}).get("name") or "")
        if not name:
            raise StepError(self.tr("amazon_no_login"))
        for file in self.home_dir.iterdir():
            if file.is_file():
                file.chmod(0o600)
        return name

    def forget_account(self) -> None:
        self.nile("auth", "--logout")
        for name in ("current_user.json", "library.json", "syncpoint.raw"):
            (self.home_dir / name).unlink(missing_ok=True)

    # ── the library ──────────────────────────────────────────────────────
    def fetch_games(self, progress: Progress) -> list:
        answer = self.nile("library", "sync", timeout=600)
        if answer.code != 0 or "Successfully synced" not in answer.err + answer.out:
            raise StepError(answer.error or self.tr("store_install_no_answer"))
        games = {}
        for entry in read_json(self.home_dir / "library.json", []) or []:
            product = entry.get("product") or {}
            about = (product.get("productDetail") or {})
            details = about.get("details") or {}
            if not product.get("id"):
                continue
            facts = {"description": details.get("shortDescription") or "", "genres": list(details.get("genres") or []),
                     "developers": [details["developer"]] if details.get("developer") else [],
                     "publishers": [details["publisher"]] if details.get("publisher") else []}
            year = str(details.get("releaseDate") or "")[:4]
            if year.isdigit():
                facts["release_year"] = int(year)
            art = {"hero": details.get("backgroundUrl1") or details.get("backgroundUrl2"), "logo": details.get("logoUrl"),
                   "icon": about.get("iconUrl")}
            games[product["id"]] = stores.StoreGame(id=product["id"], title=str(product.get("title") or "").strip() or product["id"],
                                                    metadata=facts, art={k: v for k, v in art.items() if v})
        return list(games.values())

    def fetch_updates(self, installed: dict) -> set[str]:
        answer = self.nile("list-updates", "--json")
        try:
            return {str(key) for key in json.loads(answer.out.strip().splitlines()[-1])} & set(installed)
        except (ValueError, IndexError):
            return set()

    def on_disk(self) -> dict:
        return {entry["id"]: entry for entry in read_json(self.home_dir / "installed.json", []) or [] if entry.get("id")}

    def fetch_details(self, game, platform: str):
        answer = self.nile("install", "--info", "--json", game.id)
        try:
            size = int(json.loads(answer.out.strip().splitlines()[-1])["download_size"])
        except (ValueError, IndexError, KeyError):
            raise StepError(answer.error or self.tr("store_install_no_answer")) from None
        return stores.Details(download=size, disk=size, data={"size": size})

    # ── the files ────────────────────────────────────────────────────────
    def fetch(self, game, choice, record, progress: Progress) -> dict:
        folder = Path(record["path"]) if record else Path(choice.folder) / stores.folder_name(game.title)
        self._work("update" if record else "install", game, folder, choice.data.get("size") or 0, progress)
        entry = self.on_disk().get(game.id)
        # It calls itself done whatever became of the single files, so they are
        # counted, and what is missing is fetched with a look at all of them.
        if entry and dir_size(entry["path"]) < int(entry.get("size") or 0):
            progress.line("Not everything arrived; fetching the rest.")
            self._work("verify", game, folder, 0, progress)
        entry = self.on_disk().get(game.id)
        if not entry or dir_size(entry["path"]) < int(entry.get("size") or 0):
            raise StepError(self.tr("amazon_not_finished", name=game.title))
        return self._as_record(entry)

    def _work(self, verb: str, game, folder: Path, size: int, progress: Progress) -> None:
        # The folder is always said: left to itself nile looks it up by the
        # wrong number, and puts the game a second time in a folder of its own.
        stores.work(self.box.command(NILE, verb, "--path", str(folder), game.id), progress, env=self._env(), text=game.title,
                    on_line=stores.DownloadLog(progress, size, game.title))

    @staticmethod
    def _as_record(entry: dict) -> dict:
        return {"path": entry["path"], "platform": "windows", "version": ""}

    def verify(self, game, record: dict, progress: Progress) -> dict:
        self._work("verify", game, Path(record["path"]), 0, progress)
        return {}

    def left(self, game, record: dict) -> None:
        file = self.home_dir / "installed.json"
        write_json(file, [entry for entry in read_json(file, []) or [] if entry.get("id") != game.id])
        (self.home_dir / "manifests" / f"{game.id}.raw").unlink(missing_ok=True)

    def moved(self, game, record: dict) -> None:
        file = self.home_dir / "installed.json"
        write_json(file, [{**entry, "path": record["path"]} if entry.get("id") == game.id else entry
                          for entry in read_json(file, []) or []])

    def adopt(self, game, folder: Path, progress: Progress) -> dict:
        error = ""
        for place in (folder, folder / stores.folder_name(game.title)):
            if not (place / "fuel.json").is_file():
                continue
            answer = self.nile("import", "--path", str(place), game.id, timeout=3600)
            entry = self.on_disk().get(game.id)
            if entry:
                return self._as_record(entry)
            error = answer.error
        raise StepError(error or self.tr("store_import_not_it", name=game.title))

    def elsewhere(self) -> dict:
        config = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
        out = {}
        for by, file in (("Heroic", config / "heroic/nile_config/nile/installed.json"), ("nile", config / "nile/installed.json"),
                         ("Heroic", Path.home() / ".var/app/com.heroicgameslauncher.hgl/config/heroic/nile_config/nile/installed.json")):
            for entry in read_json(file, []) or []:
                out.setdefault(entry["id"], {"path": entry["path"], "platform": "windows", "by": by})
        return out

    # ── running it ───────────────────────────────────────────────────────
    def set_up(self, game, record: dict, box) -> None:
        folder = Path(record["path"])
        for step in read_fuel(folder).get("PostInstall") or []:
            program = stores.real_path(folder, step.get("Command") or "")
            if program is not None and program.is_file():
                box.run(str(program), *map(str, step.get("Args") or []), text=program.name, cwd=folder)

    def find_program(self, game, record: dict) -> str | None:
        folder = Path(record["path"])
        said = (read_fuel(folder).get("Main") or {}).get("Command")
        program = stores.real_path(folder, said) if said else None
        return str(program) if program is not None else None

    def start_of(self, game, record: dict):
        folder = Path(record["path"])
        main = read_fuel(folder).get("Main") or {}
        program = stores.real_path(folder, main["Command"]) if main.get("Command") else None
        if program is None:
            raise StepError(self.tr("amazon_no_start"))
        below = main.get("WorkingSubdirOverride")
        cwd = stores.real_path(folder, below) if below else None
        env = {}
        answer = self.nile("launch", "--json", "--no-wine", game.id, timeout=60)
        try:
            env = json.loads(answer.out.strip().splitlines()[-1]).get("env") or {}
        except (ValueError, IndexError):
            self.log.info("%s is started without Amazon's variables: %s", game.title, answer.error)
        return stores.Start(str(program), [str(a) for a in main.get("Args") or []], {k: str(v) for k, v in env.items()},
                            str(cwd or folder))
