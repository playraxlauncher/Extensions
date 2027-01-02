"""The whole Steam account, through Aurelia.

https://github.com/Drackrath/Aurelia talks to Steam itself, without Steam's
own program. Playrax already lists the Steam games that are installed; this
adds the ones that are not, puts them into the Steam library, and offers the
same for an installed game – files, moving, starting – without Steam open.

A game it adds stands for the one Steam has once it is installed: to whoever
plays it, it is the same game before and after.

Aurelia keeps its sign-in in a folder of its own here. It is a background
program of its own as well, which is told to end when Playrax does.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

from playrax.api import require
from playrax.api.run import Progress, StepError, apply_wrappers, resolve, split_command
from playrax.api.ui import ToggleRow, alert, confirm

from .signin import SteamSignIn

stores = require("storefronts")

AURELIA = stores.Tool("aurelia", "0.7.1", {
    "x86_64": ("https://github.com/Drackrath/Aurelia/releases/download/v0.7.1/aurelia_linux_x86_64",
               "0cce5223a95d369c704ecfde297c8812b73ea8d280fdab811c8aff69ee29d714"),
    "arm64": ("https://github.com/Drackrath/Aurelia/releases/download/v0.7.1/aurelia_linux_arm64",
              "8356ae936a8b40d30909cab850a7b5194d9853dbed1aaae786f4c7f13cb6b5eb")})

#: What Steam's list has in it besides games.
NOT_GAMES = {"tool", "config", "music", "video", "series", "episode", "dlc", "advertising", "demo", "hardware", "media", "mod"}
LANGUAGES = {"en": "english", "es": "spanish", "de": "german", "fr": "french", "it": "italian", "pt": "portuguese", "nl": "dutch",
             "pl": "polish", "ru": "russian", "ja": "japanese", "ko": "koreana", "zh": "schinese", "tr": "turkish", "sv": "swedish"}


#: Steam's shop is made for browsers beside Steam itself. Asked to start or to install something it wants to know whether
#: Steam is there, and after paying it shows a page about where to get it. Here the link is followed, for Playrax to
#: catch, and the page after paying gives way to the game's own. The one for payments that take days is left alone: it
#: says how to pay.
SHOP_SCRIPT = """
(() => {
  if (!/(^|\\.)steampowered\\.com$/.test(location.hostname)) return;
  const quiet = document.createElement('style');
  quiet.textContent = '.header_installsteam_btn { display: none !important; }';
  const change = () => {
    if (document.head && !quiet.isConnected) document.head.append(quiet);
    if (typeof window.ShowGotSteamModal === 'function' && !window.ShowGotSteamModal.playrax) {
      window.ShowGotSteamModal = address => { location.href = address; };
      window.ShowGotSteamModal.playrax = true;
    }
    const receipt = window.DisplayReceiptPage;
    if (typeof receipt === 'function' && !receipt.playrax) {
      window.DisplayReceiptPage = function () {
        try { receipt.apply(this, arguments); } finally { setTimeout(() => { location.href = 'playrax:bought'; }, 1200); }
      };
      window.DisplayReceiptPage.playrax = true;
    }
  };
  document.addEventListener('DOMContentLoaded', change);
  window.addEventListener('load', change);
})();
"""


class Refused(StepError):
    """Aurelia said no, and which kind of no."""

    def __init__(self, text: str, kind: str = ""):
        super().__init__(text)
        self.kind = kind


def answers(text: str) -> list:
    """Every JSON value in what Aurelia printed: one to a line, or one spread over many."""
    found = []
    for line in text.splitlines():
        if line.startswith(("{", "[")):
            try:
                found.append(json.loads(line))
            except ValueError:
                break
    if not found:
        try:
            found.append(json.loads(text))
        except ValueError:
            pass
    return found


class SteamLibrary(stores.Store):
    store_name = "Steam"
    gamesdb_store = "steam"
    tools = (AURELIA,)
    home = "https://store.steampowered.com/"
    shop_search = "https://store.steampowered.com/search/?term={}"
    shop_schemes = ("steam",)
    shop_signs_in = False                            # the library is Aurelia's, and the shop is a website
    shop_bought = r"steampowered\.com/(?:cart|checkout|account|freelicense)|checkout\.steampowered\.com"
    web_signs = ("steamLoginSecure",)
    web_login = "https://store.steampowered.com/login/"
    web_apart = True
    shop_claims = r"^POST https://(?:store|checkout)\.steampowered\.com/(?:(?:freelicense|checkout)/addfreelicense|checkout/finalizetransaction)"
    shop_client = r"^https://store\.steampowered\.com/about(?:/|\?|$)|/client/installer/|/SteamSetup\.exe|/steam_latest\.deb"
    shop_script, script_inside = SHOP_SCRIPT, True
    can_import = False                               # what is in a Steam library is in Playrax already

    def activate(self) -> None:
        self._closing_steam: dict[str, str] = {}           # {appid: title} of what Steam is going to be closed for
        super().activate()
        self.on("pre_launch", self._before_launch)
        self.on("game_stopping", self._stopping)
        self.on("app_quit", self._end_daemon)
        self.api.ui.game_page(self.tr("steamlib_page"), self._game_page, predicate=self._is_ours)

    def deactivate(self) -> None:
        self._end_daemon()

    # ── Aurelia ──────────────────────────────────────────────────────────
    def variables(self) -> dict:
        return {"AURELIA_CONFIG_DIR": str(self.api.storage.path("aurelia", "x").parent)}

    def environment(self) -> dict:
        return {**os.environ, **self.variables()}

    def command(self, *args) -> list[str]:
        return self.box.command(AURELIA, *args)

    def ask(self, *args, timeout: float = 180.0):
        """Ask Aurelia something. Raises :class:`Refused` with its reason."""
        answer = stores.ask(self.command(*args, "--json"), self.variables(), timeout)
        found = answers(answer.out)
        last = found[-1] if found else None
        if isinstance(last, dict) and last.get("error"):
            raise Refused(self._in_words(last), str(last.get("type") or ""))
        if answer.code != 0 or last is None:
            raise Refused(answer.error or self.tr("steamlib_offline"))
        return last

    def _in_words(self, found: dict) -> str:
        kind = found.get("type")
        if kind in ("offline", "network_timeout"):
            return self.tr("steamlib_offline")
        text = str(found.get("error") or "").replace("`aurelia login`", self.tr("store_signin"))
        return text[:1].upper() + text[1:]

    def _end_daemon(self) -> None:
        if self.box.ready(AURELIA):
            try:
                subprocess.Popen(self.command("daemon", "stop"), env=self.environment(), stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
            except OSError:
                pass

    # ── the account ──────────────────────────────────────────────────────
    # Steam keeps the library and its website apart, and neither can sign the other in. So each is asked for where it is wanted, and
    # never one after the other: whoever wanted one of them took the second for the first having failed.
    @property
    def web_answers(self) -> tuple:
        return self.answers("web")

    def answers(self, where: str) -> tuple:
        """What Steam's app on the phone asks, with what is right for the library ("client") or for the website ("web")."""
        return ((self.tr("steamlib_q_where"), self.tr(f"steamlib_a_{where}")), (self.tr("steamlib_q_place"), self.tr("steamlib_a_place")), (self.tr("steamlib_q_what"), self.tr("steamlib_a_what")))

    def ask_account(self) -> str:
        if not self.config.get("understood"):
            if not confirm(self.api.window, self.tr("steamlib_warning_title"), self.tr("steamlib_warning"),
                           ok_text=self.tr("steamlib_understood")):
                return ""
            self.config.set("understood", True)
        dialog = SteamSignIn(self, self.api.window)
        return dialog.account if dialog.exec() else ""

    def signed_in(self) -> bool:
        return bool(self.ask("login", "--health", timeout=30).get("logged_in"))

    def account_name(self) -> str:
        try:
            found = self.ask("account", timeout=60)
            return str(found.get("persona_name") or found.get("account_name") or "Steam")
        except StepError:
            return str(self.ask("login", "--health", timeout=30).get("account") or "Steam")

    def forget_account(self) -> None:
        self.ask("logout", timeout=60)

    # ── its shop ─────────────────────────────────────────────────────────
    def catalogue(self):
        from .shop import SteamShop
        return SteamShop(self)

    def shop_game(self, address: str):
        found = re.search(r"steampowered\.com/(?:agecheck/)?app/(\d+)", address)
        if found is None:
            return None
        known, there = self.games_known().get(found[1]), self.api.library.get(f"steam:{found[1]}")
        return known or (stores.StoreGame(id=found[1], title=there.name) if there is not None else None)

    def shop_guide(self) -> list:
        return [(self.tr("guide_two"), self.tr("steamlib_guide_two")), (self.tr("guide_buy"), self.tr("guide_buy_text", store=self.store_name)),
                (self.tr("guide_free"), self.tr("steamlib_guide_free")), (self.tr("guide_install"), self.tr("guide_install_text", store=self.store_name))]

    def is_game_page(self, address: str) -> bool:
        return bool(re.match(r"https://store\.steampowered\.com/(?:agecheck/)?app/\d+", address))

    def claimed(self, page: str) -> None:
        """Steam's list leaves out free games nobody has played yet, so those are remembered and looked for by themselves."""
        found = re.search(r"/app/(\d+)", page)
        some = [str(a) for a in self.config.get("claimed") or []]
        if found and found[1] not in some:
            self.config.set("claimed", [*some, found[1]][-200:])

    def shop_also(self, address: str) -> list:
        if not self.api.steam.available:
            return []
        return [(self.tr("steamlib_open_in_steam"), lambda: self.api.ui.open_url(f"steam://openurl/{address}"))]

    def app_link(self, address: str) -> bool:
        """What is about a game in the library shows that. Steam itself is only opened when somebody asks for it: no page does."""
        found = re.match(r"steam://(?:install|run|rungameid|launch)/(\d+)", address)
        if found and self.shop_game(f"https://store.steampowered.com/app/{found[1]}") is not None:
            self.show_in_library(found[1])
            return True
        if not address.startswith("steam://") or not self.api.steam.available:
            return super().app_link(address)
        if stores.shops() is not None:
            stores.shops().say(self, self.tr("steamlib_not_yours" if found else "steamlib_for_steam"),
                               (self.tr("steamlib_open_in_steam"), lambda: self.api.ui.open_url(address)))
        return True

    def show_in_library(self, key: str) -> None:
        """One that is installed in Steam is in the library as Steam's, and not as one of these."""
        if self.api.games.find(key) is None and self.api.library.get(f"steam:{key}") is not None:
            self.api.ui.select_game(f"steam:{key}")
        super().show_in_library(key)

    # ── the library ──────────────────────────────────────────────────────
    def fetch_games(self, progress: Progress) -> list:
        try:
            listed = self.ask("list", timeout=600)
        except Refused as exc:
            if exc.kind == "auth_required":
                self.set_account("")
            raise
        listed = listed if isinstance(listed, list) else []
        return self.read_games([*listed, *self._never_played(listed)])

    def _never_played(self, listed: list) -> list:
        """The free games that were added in the shop and that Steam leaves out of its list until they have been played."""
        there = {str(entry.get("app_id")) for entry in listed}
        missing = {str(a) for a in self.config.get("claimed") or []} - there
        if not missing:
            return []
        try:
            found = self.ask("list", "--license", timeout=600)
        except StepError as exc:                           # the others are worth having by themselves
            self.log.warning("the free games could not be looked up: %s", exc)
            return []
        return [entry for entry in found if str(entry.get("app_id")) in missing] if isinstance(found, list) else []

    def read_games(self, listed: list) -> list:
        games = []
        for entry in listed:
            kind = str(entry.get("type") or "").lower()
            if not entry.get("app_id") or not entry.get("name") or kind in NOT_GAMES:
                continue
            art = entry.get("assets") or {}
            key = str(entry["app_id"])
            native = entry.get("platform") == "linux"
            games.append(stores.StoreGame(
                id=key, title=str(entry["name"]), platforms=["linux", "windows"] if native else ["windows"],
                art={k: v for k, v in {"cover": art.get("capsule"), "hero": art.get("hero"), "logo": art.get("logo")}.items() if v},
                url=entry.get("store_url") or f"https://store.steampowered.com/app/{key}",
                data={"family": bool(entry.get("is_family_shared")), "update": bool(entry.get("update_available")),
                      "minutes": int(entry.get("playtime_forever_minutes") or 0)}))
        return games

    def fetch_updates(self, installed: dict) -> set[str]:
        """For games that only this knows of. Steam looks after its own."""
        try:
            listed = self.ask("list", "--installed", "--check-updates", timeout=600)
        except StepError:
            return set()
        return {str(e["app_id"]) for e in listed if e.get("update_available") and str(e.get("app_id")) in installed}

    def changed(self) -> None:
        """A game that has arrived in Steam's library is a Steam game from then on, and nothing is kept of it here."""
        here = [key for key in self.records.peek() if self.api.steam.app(key) is not None]
        if here:
            with self.records.edit() as data:
                for key in here:
                    data.pop(key, None)
        super().changed()

    def _games(self) -> list[dict]:
        """Without what is installed in Steam: Playrax has those in the library as Steam games."""
        in_steam = {str(app.appid) for app in self.api.steam.installed(include_tools=True)}
        return [spec for spec in super()._games() if spec["key"] not in in_steam]

    def _spec(self, game, record, update):
        spec = super()._spec(game, record, update)
        spec["stands_for"] = f"steam:{game.id}"
        spec["metadata"] = {**spec["metadata"], "steam_appid": game.id}
        if game.data.get("family") and not hasattr(self.api.library, "family"):       # Playrax itself says it since 2.17, and from whom
            spec["metadata"]["game_modes"] = [*spec["metadata"].get("game_modes", []), self.tr("steamlib_family")]
        return spec

    # ── installing ───────────────────────────────────────────────────────
    def account_rows(self, card) -> None:
        row = ToggleRow(self.tr("steamlib_by_steam"), self.tr("steamlib_by_steam_hint"), bool(self.config.get("by_steam")))
        row.toggled.connect(lambda on: self.config.set("by_steam", bool(on)))
        row.setEnabled(self.api.steam.available)
        card.add(row)

    def ask_install(self, key: str) -> bool:
        if self.config.get("by_steam") and self.api.steam.available:
            self.api.ui.open_url(f"steam://install/{key}")
            return True
        return super().ask_install(key)

    def places(self) -> list:
        """Steam's own library folders, or – where there is no Steam – one of Playrax's."""
        found = [Path(folder) for folder in self.api.steam.libraries()]
        if not found:
            found = [self.games_folder()]
        return [(str(folder), str(folder)) for folder in found]

    def fetch_details(self, game, platform: str):
        found = self.ask("install", game.id, "--dry-run", "--platform", platform, timeout=180)
        base = found.get("base") or found
        dlcs = [(str(d["app_id"]), d.get("name") or str(d["app_id"]), int(d.get("disk_size") or 0),
                 int(d.get("download_size") or 0))
                for d in found.get("dlcs") or [] if d.get("owned") is not False]
        languages = [str(name) for name in found.get("languages") or []]
        mine = found.get("installed_language") or LANGUAGES.get(self.api.i18n.language[:2]) or ""
        first = [n for n in (mine, found.get("default_language"), "english") if n in languages]
        languages.sort(key=lambda name: (name != (first[0] if first else ""), name))
        return stores.Details(download=int(base.get("download_size") or 0), disk=int(base.get("disk_size") or 0),
                              languages=[(name, name.capitalize()) for name in languages], dlcs=dlcs)

    def may_change_steam(self) -> list[str] | None:
        """What to say so that Steam does not undo a change, or ``None`` when somebody would rather not."""
        if not self.api.steam.is_running():
            return []
        playing = next((g for g in self.api.library.all() if g.is_steam and self.api.process.is_running(g)), None)
        if playing is not None:
            alert(self.api.window, self.tr("steamlib_playing_title", name=playing.name), self.tr("steamlib_playing", name=playing.name), kind="warning")
            return None
        if not self.config.get("may_close_steam"):         # said once, and not before every game
            if not confirm(self.api.window, self.tr("steamlib_close_steam_title"), self.tr("steamlib_close_steam"),
                           ok_text=self.tr("steamlib_close_steam_ok")):
                return None
            self.config.set("may_close_steam", True)
        return ["--restart-steam"]

    def install(self, key: str, choice) -> bool:
        more = self.may_change_steam()
        if more is None:
            return False
        choice.data = {**choice.data, "steam": more}
        return super().install(key, choice)

    def fetch(self, game, choice, record, progress: Progress) -> dict:
        if record is not None:
            self.change_steam(progress, game.id, game.title, "update", game.id, *(choice.data.get("steam") or []))
            return {}
        if not self.api.steam.libraries():               # no Steam here: a library of Playrax's own, in the same shape
            (Path(choice.folder) / "steamapps").mkdir(parents=True, exist_ok=True)
        cmd = ["install", game.id, "--platform", choice.platform, "--library", choice.folder]
        if choice.language:
            cmd += ["--language", choice.language]
        cmd += ["--dlcs", ",".join(choice.dlcs)] if choice.dlcs else ["--skip-dlcs"]
        self.change_steam(progress, game.id, game.title, *cmd, *(choice.data.get("steam") or []))
        there = self._where(game.id)
        if there is None:
            raise StepError(self.tr("store_install_no_answer"))
        return {"path": there, "platform": choice.platform, "version": ""}

    def _where(self, key: str) -> str | None:
        app = self.api.steam.app(key)
        if app is not None:
            folder = self.api.steam.install_path(key)
            return str(folder) if folder else None
        for entry in self.ask("list", "--installed", timeout=300):
            if str(entry.get("app_id")) == key and entry.get("install_path"):
                return str(entry["install_path"])
        return None

    def change_steam(self, progress: Progress, appid: str, title: str, *args) -> None:
        """:meth:`work`, and with a Steam that is closed for it, until it is back and has looked at the game.

        Not before that is the game ready to be played: asked for it while it
        starts, updates itself or checks the files, Steam answers with windows.
        """
        closes = "--restart-steam" in args
        if closes:
            self._closing_steam[appid] = title
        try:
            self.work(progress, title, *args)
            if closes:
                progress.text(self.tr("steamlib_step_steam"))
                self.api.steam.settle(appid, progress)
        finally:
            self._closing_steam.pop(appid, None)

    def work(self, progress: Progress, title: str, *args) -> None:
        """Run one of Aurelia's long jobs, with how far it is from what it says as it goes."""
        last: dict = {}

        def heard(line: str) -> bool:
            try:
                found = json.loads(line)
            except ValueError:
                return False
            if not isinstance(found, dict):
                return False
            if found.get("event") == "progress":
                speed, left = float(found.get("speed_bps") or 0), found.get("eta_seconds")
                done, total = int(found.get("bytes_downloaded") or 0), int(found.get("total_bytes") or 0)
                if total and done >= total:                 # all of it is here, and Aurelia still writes and checks it
                    progress.stage("disk")
                    progress.text(stores.writing(title))
                else:
                    progress.stage("download")
                    progress.pace(down=speed, left=float(left) if left else None)
                    progress.text(title, done, total)
                return True
            last.update(found)
            return "event" in found

        try:
            stores.work(self.command(*args, "--json"), progress, env=self.variables(), on_line=heard, text=title)
        except StepError as exc:
            raise Refused(self._in_words(last), str(last.get("type") or "")) if last.get("error") else exc from None
        if last.get("error"):
            raise Refused(self._in_words(last), str(last.get("type") or ""))

    def do_set_up(self, game, progress: Progress) -> None:
        """Nothing: Aurelia makes the prefix when a game first starts, and so does Steam."""
        if self.record(game.id) is not None:
            self.remember(game.id, {"set_up": True})

    def verify(self, game, record: dict, progress: Progress) -> dict:
        self.work(progress, game.title, "verify", game.id)
        return {}

    def compat_dir(self, game) -> Path:
        """Where Steam has the prefix of a game: beside the games of the library it is in."""
        record = self.record(game.id) or {}
        steamapps = Path(record["path"]).parents[1] if record.get("path") else self.games_folder() / "steamapps"
        return steamapps / "compatdata" / game.id

    def own_prefix(self, game) -> Path | None:
        folder = self.compat_dir(game)
        return folder if folder.is_dir() else None

    def uninstall(self, key: str, *, files: bool = True, prefix: bool = False) -> bool:
        """By Aurelia, which knows what belongs to a game besides its folder."""
        def work(game, _record, progress):
            self.work(progress, game.title, "uninstall", game.id, *(["--delete-prefix"] if prefix else []))
            with self.records.edit() as data:
                data.pop(key, None)
        return self._work_on(key, self.tr("gameext_uninstalling", name=self._title(key)), work)

    # ── starting ─────────────────────────────────────────────────────────
    def plan(self, key: str, progress: Progress):
        """A game only this knows of. It is started by Aurelia, which goes when the game does."""
        from playrax.api.run import LaunchPlan
        game, record = self.game(key), self.record(key)
        if game is None or record is None:
            raise StepError(self.tr("gameext_not_installed"))
        entry = self.launch_entry(key)
        self._tell_options(key, self._options_line(entry))
        cmd = ["play", key]
        if record.get("platform") == "windows":
            runner = resolve(str(entry.get("proton_version") or ""))
            if runner is not None and runner.is_proton:
                cmd += ["--proton", str(runner.path)]
        env = {**(self.api.settings.get("default_env") or {}), **(entry.get("env") or {}), **self.variables()}
        return LaunchPlan(self.command(*cmd), {str(k): str(v) for k, v in env.items()}, record["path"],
                          wineprefix=self.compat_dir(game) / "pfx" if record.get("platform") == "windows" else None)

    @staticmethod
    def _options_line(entry: dict) -> str:
        """What was chosen for starting it, as Steam writes such things: ``mangohud %command% -windowed``."""
        import shlex
        around = apply_wrappers(["%command%"], entry)
        line = " ".join(a if a == "%command%" else shlex.quote(a) for a in [*around, *split_command(str(entry.get("args") or ""))])
        return "" if line == "%command%" else line

    def _tell_options(self, key: str, line: str) -> None:
        self.ask("config", "game", key, *(["--launch-options", line] if line else ["--no-launch-options"]), timeout=60)

    # ── a Steam game, without Steam ──────────────────────────────────────
    def _is_ours(self, game) -> bool:
        return bool(getattr(game, "is_steam", False) and self.account)

    def without_steam(self, appid: str) -> bool:
        return str(appid) in (self.config.get("without_steam") or [])

    def set_without_steam(self, appid: str, on: bool) -> None:
        chosen = [a for a in self.config.get("without_steam") or [] if a != str(appid)]
        self.config.set("without_steam", [*chosen, str(appid)] if on else chosen)

    def _before_launch(self, game):
        """Playrax is about to hand a game to Steam. Not one that was chosen to go without, nor into a Steam that is about to close."""
        busy = next(iter(self._closing_steam.values()), "")
        if busy and getattr(game, "is_steam", False) and not self.without_steam(game.appid) and not confirm(
                self.api.window, self.tr("steamlib_soon_title"), self.tr("steamlib_soon", busy=busy, name=game.name), ok_text=self.tr("steamlib_soon_ok")):
            return False
        if not self._is_ours(game) or not self.without_steam(game.appid):
            return None
        self.api.process.preparing(game, self.tr("store_starting"))

        def ready(_nothing) -> None:
            compat = self.api.steam.compat_data(str(game.appid))
            self.api.process.launch(game, self.command("play", str(game.appid)), self.variables(),
                                    str(self.api.steam.install_path(str(game.appid)) or Path.home()), wineprefix=compat)

        def work():
            self.ensure_tools()
            self._tell_options(str(game.appid), self.api.steam.launch_options(str(game.appid)))

        self.api.jobs.run_async(work, on_done=ready, on_error=lambda exc: self.api.process.failed(game, str(exc)))
        return False

    def _stopping(self, game):
        """Its background program holds on to the game as well, and has to be told."""
        appid = str(getattr(game, "appid", "") or "") if getattr(game, "is_steam", False) else \
            game.entry.get("key", "") if self.owns(game) else ""
        if appid and (self.owns(game) or self.without_steam(appid)):
            self.api.jobs.run_async(lambda: self.ask("stop", appid, timeout=60), on_error=lambda _exc: None)
        return None

    def _game_page(self, game, parent):
        from .page import WithoutSteamPage
        return WithoutSteamPage(self, game, parent)

    def on_steam_game(self, game, verb: str) -> bool:
        """Work on the files of an installed Steam game: ``update``, ``verify``, ``move`` or ``uninstall``."""
        appid, more = str(game.appid), []
        if verb == "move":
            places = [folder for folder, _name in self.places()]
            now = self.api.steam.app(appid)
            here = str(now.library) if now else ""
            others = [p for p in places if p != here]
            if not others:
                return False
            chosen = others[0] if len(others) == 1 else self.api.ui.ask_choice(
                game.name, self.tr("store_move_where", name=game.name), others)
            if not chosen:
                return False
            more = [chosen]
        if verb == "uninstall" and not confirm(
                self.api.window, self.tr("gameext_uninstall_title", name=game.name),
                self.tr("store_uninstall_text", path=str(self.api.steam.install_path(appid) or "")),
                ok_text=self.tr("gameext_uninstall_ok"), danger=True):
            return False
        flags: list | None = []
        if verb in ("move", "update"):
            flags = self.may_change_steam()
            if flags is None:
                return False
        elif verb == "uninstall" and self.api.steam.is_running():
            self.api.ui.toast(self.tr("steamlib_close_steam_title"), "warning")
            return False
        title = {"verify": "gameext_repairing", "update": "gameext_updating", "move": "store_moving",
                 "uninstall": "gameext_uninstalling"}[verb]
        from playrax.api.run import Step

        def work(progress: Progress) -> None:
            self.ensure_tools(progress)
            self.change_steam(progress, appid, game.name, verb, appid, *more, *flags)
        return self.api.jobs.start(game, self.tr(title, name=game.name), [Step(self.tr(title, name=game.name), work)],
                                   on_success=self.api.library.refresh, queue="downloads",
                                   pausable=False)                      # Steam does the work, and takes no word to hold it
