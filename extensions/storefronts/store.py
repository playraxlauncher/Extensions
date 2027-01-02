"""A store in Playrax: whose account it is, what is in it, and everything that can be done with a game from it.

:class:`Store` is what an extension derives from. It does what every store
needs – the library, installing through the shared queue, updates, moving,
repairing, starting under Proton – and leaves to the extension what only that
store knows: how to sign in, how to list what somebody owns, how to download a
game and what starts it.
"""

from __future__ import annotations

import os
import re
import shutil
import threading
import time
import unicodedata
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

from PySide6.QtCore import QTimer

from playrax.api import ArtworkProvider, Extension, GameProvider, Importer, on_gui, paths, tr
from playrax.api.run import (Progress, Step, StepError, adopt_prefix, apply_wrappers, build_windows_plan, format_last_played, format_size, heroic_game, resolve,
                             split_command, umu_available)
from playrax.api.ui import alert, confirm

from . import gamesdb, windows
from .saves import Saves
from .shop import shops
from .signin import Quiet, SignIn, SignInPage, web_available
from .tools import Tool, ToolBox
from .web import Session

#: How long the list of games is believed before the store is asked again.
LIBRARY_AGE = 3600
#: After something was bought the store is asked again and again, in seconds from one time to the next. It takes some of them a while.
SOON = (3, 9, 25, 80)
#: The queue every store's downloads share.
QUEUE = "downloads"


def plain(title: str) -> str:
    """A title with nothing left of it but letters and digits, as it can be compared with one out of an address."""
    text = unicodedata.normalize("NFKD", title.replace("™", " ").replace("®", " ").replace("’", "").replace("'", "")).encode("ascii", "ignore").decode()
    return "".join(word for word in re.findall(r"[a-z0-9]+", text.lower()) if word != "and")


@dataclass
class StoreGame:
    """One game somebody owns. Kept as it is between two looks at the store."""

    id: str
    title: str
    platforms: list[str] = field(default_factory=lambda: ["windows"])   # "windows", "linux"
    metadata: dict = field(default_factory=dict)
    art: dict = field(default_factory=dict)          # {"cover": address, …}
    size: int = 0                                    # what it takes installed, when the list already says
    installable: bool = True
    why_not: str = ""                                # shown when it is not
    url: str = ""                                    # its page in the store
    data: dict = field(default_factory=dict)         # whatever the store's extension needs


@dataclass
class Details:
    """What installing a game comes to – what the window for it asks the store."""

    download: int = 0                                # without the DLC, which say their own
    disk: int = 0
    languages: list = field(default_factory=list)    # [(code, name)]
    dlcs: list = field(default_factory=list)         # [(id, title, bytes on the disk, bytes to download)]; the last may be left out
    folder: str = ""                                 # what the store calls its folder
    note: str = ""
    data: dict = field(default_factory=dict)


@dataclass
class Choice:
    """What was chosen in that window."""

    folder: str = ""                                 # the folder games go in; the game gets one inside
    platform: str = "windows"
    language: str = ""
    dlcs: list = field(default_factory=list)
    data: dict = field(default_factory=dict)


@dataclass
class Start:
    """What starts a game."""

    exe: str
    args: list[str] = field(default_factory=list)
    env: dict = field(default_factory=dict)
    cwd: str = ""
    platform: str = "windows"


class Store(Extension):
    """Derive from this, and fill in what is marked *for the store*."""

    # ── for the store: what it is ──
    store_name = ""
    umu_store = ""                                   # what umu's database calls it
    gamesdb_store = ""                               # and GOG's
    icon = "bag"
    tools: tuple[Tool, ...] = ()
    needs_account = True
    can_import = True
    can_verify = True
    home = ""                                        # the store's own website
    shop = ""                                        # the front page of its shop, where that is not ``home``
    shop_search = ""                                 # its search, with {} where what is looked for goes
    shop_page = ""                                   # a game's page there: a pattern, with the game's name in the address as its group
    shop_bought = ""                                 # and one for the addresses at which something is bought or claimed
    shop_signs_in = True                             # whoever signs in for the library is signed in at the shop as well
    web_signs: tuple = ()                            # the names of the cookies only somebody who is signed in to the website has
    web_lives: tuple = ()                            # those of them that run out within hours, and that the website is to renew by itself
    web_asks = ""                                    # a pattern for the address at which the website wants somebody to sign in
    can_pass = False                                 # the library's sign-in can sign the website in: see ``web_pass``
    quiet_sign_in = False                            # and the website's the library, without asking anything
    shop_schemes: tuple = ()                         # what the addresses for the store's own launcher begin with, as in ``steam://``
    shop_claims = ""                                 # a pattern for the requests that put a game in somebody's library, as in ``POST https://…``
    shop_client = ""                                 # and one for the addresses that are about getting the store's own launcher
    shop_script = ""                                 # what is run in its pages, to keep them from asking for that launcher
    script_inside = False                            # it has to be among the page's own scripts, and not beside them
    web_login = ""                                   # where one signs in to the website alone
    web_apart = False                                # and the library's sign-in never signs the website in, nor the other way round
    web_answers: tuple = ()                          # what the store's app on a phone asks then, each with the answer
    shop_art = False                                 # its pictures are made for its shop: GOG's database is better
    art_of = 1                                       # raised when the pictures fetched so far are not worth keeping

    # ── for the store: the account ──
    def sign_in_page(self) -> SignInPage:
        raise NotImplementedError

    def forget_account(self) -> None:
        """Sign out: with the store, and of what is kept here."""

    # ── for the store: its shop ──
    def shop_game(self, address: str) -> StoreGame | None:
        """The game a page of the shop is about, if it is in the library."""
        found = re.search(self.shop_page, address) if self.shop_page else None
        name = plain(unquote(found[1])) if found else ""
        return next((g for g in self.games_known().values() if name and plain(g.title) == name), None)

    def shop_guide(self) -> list[tuple[str, str]]:
        """What somebody is told the first time they open the shop: ``(in a few words, in a sentence or two)``."""
        return [(tr("guide_buy"), tr("guide_buy_text", store=self.store_name)), (tr("guide_free"), tr("guide_free_text")),
                (tr("guide_install"), tr("guide_install_text", store=self.store_name))]

    def is_game_page(self, address: str) -> bool:
        """Whether an address is the page of a game, to come back to once it has been bought."""
        return bool(self.shop_page and re.search(self.shop_page, address))

    def claimed(self, page: str) -> None:
        """Something was put in the library on that page of the shop, this moment. It is asked for by itself."""

    def catalogue(self):
        """What console mode shows of the shop, a :class:`~.catalogue.Catalogue`. ``None`` for the shop itself, with a pointer."""
        return None

    def shop_also(self, address: str) -> list:
        """Where else a page of the shop can be opened, as ``[(what to call it, what does it)]``."""
        return []

    def app_link(self, address: str) -> bool:
        """A page wants the store's own launcher, to install a game or to start it. Playrax is that here, and shows the game.

        Nothing is started for a page: whoever made it may be anybody.
        """
        if address.startswith(("mailto:", "tel:")):
            self.api.ui.open_url(address)
            return True
        known = self.games_known()
        key = next((part for part in re.split(r"[/?&=:]+", unquote(address)) if part in known), "")
        if key:
            self.show_in_library(key)
        return bool(key)

    def web_pass(self, address: str) -> str:
        """An address that signs the website in with the library's account and goes on to ``address``. Off the interface thread.

        What is in it is as good as a password for as long as it lasts, so it goes to the store's own page and nowhere else.
        """
        raise NotImplementedError

    def is_pass(self, address: str) -> bool:
        """Whether an address is the one :meth:`web_pass` made, or on the way from it."""
        return False

    def after_sign_in(self, address: str) -> str:
        """Where the page that asks somebody to sign in would send them afterwards, if it says so."""
        return ""

    #: Told about every cookie of the shop's, for a store that is its website; and the ones its shop begins with.
    web_cookie = None
    web_cookies = None

    # ── for the store: the library ── (all of these off the interface thread)
    def fetch_games(self, progress: Progress) -> list[StoreGame]:
        raise NotImplementedError

    def fetch_updates(self, installed: dict) -> set[str]:
        """The installed games that there is a newer version of."""
        return set()

    def fetch_details(self, game: StoreGame, platform: str) -> Details:
        return Details(disk=game.size)

    # ── for the store: the files ──
    def fetch(self, game: StoreGame, choice: Choice, record: dict | None, progress: Progress) -> dict:
        """Download or update a game. ``record`` is what is known of it if it is installed.

        Returns that record: ``path`` and ``version``, and whatever else the
        store wants to remember.
        """
        raise NotImplementedError

    def verify(self, game: StoreGame, record: dict, progress: Progress) -> dict:
        """Check the files and put right what is wrong."""
        return self.fetch(game, self.choice_of(record), record, progress)

    def set_up(self, game: StoreGame, record: dict, box: windows.Box) -> None:
        """What a Windows game wants installed before it is started the first time."""

    def adopt(self, game: StoreGame, folder: Path, progress: Progress) -> dict:
        """The record for a copy that is on the disk already. Raises :class:`StepError` if this is not it."""
        raise StepError(tr("store_import_not_it", name=game.title))

    def left(self, game: StoreGame, record: dict) -> None:
        """The game was uninstalled and its files are gone."""

    def moved(self, game: StoreGame, record: dict) -> None:
        """The game is in ``record["path"]`` now."""

    def start_of(self, game: StoreGame, record: dict) -> Start:
        """What to run. May take its time; it is asked in the background."""
        raise NotImplementedError

    def places(self) -> list:
        """The only folders games can go in, as ``[(folder, what to call it)]``. Empty for a store that takes any."""
        return []

    def start_options(self, game: StoreGame, record: dict) -> list:
        """The ways to start a game that has more than one, as ``[(key, name)]``. The first is the usual one.

        What was chosen is ``self.launch_entry(game.id).get("start_option")``.
        """
        return []

    def elsewhere(self) -> dict:
        """Games another launcher has installed from this store: ``{id: {"path", "platform", "by"}}``.

        ``by`` is what that launcher is called.
        """
        return {}

    # ── for the store: more of its own ──
    def more_actions(self, game: StoreGame, record: dict | None) -> list:
        return []

    #: Whether the store keeps saves in a cloud. One that does fills in the three below, which are only called on a worker.
    has_saves = False

    def save_places(self, game: StoreGame, record: dict) -> list:
        """The folders an installed game saves in, as :class:`~.saves.Place`. None for a game that has nothing in the cloud."""
        return []

    def save_pull(self, game: StoreGame, place, into: Path) -> None:
        """Fetch what is in the cloud into ``into``, which is empty, and leave it empty when there is nothing. Raises when any of it did not come."""
        raise NotImplementedError

    def save_push(self, game: StoreGame, place, out_of: Path) -> None:
        """Put what is in ``out_of`` into the cloud, in place of what is there."""
        raise NotImplementedError

    def account_rows(self, card) -> None:
        """More on the store's page in Settings."""

    # ══ from here on it is the same for every store ══════════════════════
    def activate(self) -> None:
        self.library = self.api.storage.store("library.json")       # {"account", "fetched_at", "games", "updates"}
        self.records = self.api.storage.store("installed.json")     # {id: {"path", "platform", "version", …}}
        self.chosen = self.api.storage.store("games.json")          # {id: what was chosen for starting it}
        self.pending = self.api.storage.store("pending.json")       # {id: the choice of an install under way}
        self.known = self.api.storage.store("details.json")         # {id: what the games database says}
        self.box = ToolBox(self.api.storage.path("tools", "x").parent)
        self.saves = Saves(self)
        self.saves.heard.append(self._save_said)
        self._looking: set[str] = set()
        self._adding: set[str] = set()
        self._refreshing = False
        self._problem = ""
        self._runners: dict = {}
        self._cache: tuple = (None, {})
        self._lock = threading.Lock()
        self.web = Session(self.api, cookie=self.web_cookie, seed=self.web_cookies, download=self._download, schemes=(*self.shop_schemes, "playrax"),
                           signs=self.web_signs, told=self._website, host=lambda: urlsplit(self.shop_home).hostname or "", claims=self.shop_claims,
                           claimed=lambda _address, page: self.game_claimed(page))
        self._soon: list[float] = []                       # how long until the library is asked again for something that was just bought
        self._soon_timer = QTimer()
        self._soon_timer.setSingleShot(True)
        self._soon_timer.timeout.connect(self._look_for_new)
        self._signing = False                              # somebody is being asked to sign in at this moment
        self._quiet: Quiet | None = None
        self.api.games.provide(GameProvider(games=self._games, id=self.id, refresh=lambda: self.refresh(), source=self.store_name, icon=self.icon))
        if self.can_import:
            self.api.library.importer(Importer(self.store_name, self.to_import, self.take_over))
        # Last: SteamGridDB's are drawn for a library. A store's own are made for its shop window, with prices and
        # borders to go round them, and are what is left where nobody has drawn anything.
        self.api.artwork.provide(ArtworkProvider(name=self.id, fetch=self._art, handles=self.owns, last=True))
        self.api.ui.settings_page(self.store_name, self._account_page, icon=self.icon, id=self.id)
        if self.needs_account and hasattr(self.api.ui, "sign_in"):         # Playrax 2.69: its first start offers it
            self.api.ui.sign_in(self.id, self.store_name, lambda: self.account, self.sign_in, icon=self.icon,
                                website=self.sign_in_website if self.web_login else None, website_waits=lambda: self.website_waits)
        self.on("app_started", self._started)
        self.on("app_quit", self._closing)
        self.on("game_selected", self._selected)
        if self.has_saves:
            self.on("game_stopped", self._save_after)
        if shops() is not None:
            shops().add(self)

    def _save_after(self, there, *_about) -> None:
        if self.owns(there):
            self.api.jobs.run_async(self.saves.after, there.entry.get("key", ""))

    def _started(self) -> None:
        if self.has_saves:
            QTimer.singleShot(25_000, self._soon_timer, lambda: self.api.jobs.run_async(self.saves.catch_up))
        if int(self.config.get("art_of") or 1) < self.art_of:
            gone = self.api.artwork.forget(self.api.games.mine())
            self.config.set("art_of", self.art_of)
            self.log.info("%d pictures thrown away, to be fetched again from somewhere better", gone)
        if self.needs_account and not self.account:
            if not self.config.get("said_hello"):
                self.config.set("said_hello", True)
                self.api.ui.notice(f"{self.id}.sign_in", tr("store_hello_title", store=self.store_name),
                                   tr("store_hello_text", store=self.store_name), kind="info",
                                   action=(tr("store_signin"), self.sign_in))
        elif time.time() - float(self.library.peek().get("fetched_at") or 0) > LIBRARY_AGE or \
                any(isinstance(r, dict) and r.get("imported") and not r.get("set_up") for r in self.records.peek().values()):
            self.refresh(quiet=True)                       # also after a copy was added that never got ready: it may not be what it was taken for

    def _closing(self) -> None:
        """Playrax is closing. A download it cuts off goes on without its window the next time."""
        with self.pending.edit() as data:
            for key, choice in data.items():
                game = self.api.games.find(key)
                if game is not None and self.api.jobs.running(game):
                    choice["resume"] = True

    # ── the account ──────────────────────────────────────────────────────
    @property
    def account(self) -> str:
        return str(self.library.peek().get("account") or "")

    def set_account(self, name: str) -> None:
        with self.library.edit() as data:
            data["account"] = name

    def sign_in(self) -> bool:
        """Sign in, for the library and for the website. ``True`` once somebody has signed in to the library."""
        if self._signing:
            return False
        self._signing = True
        try:
            account = self.ask_account()
        finally:
            self._signing = False
        if account:
            self._signed_in(account)
        return bool(account)

    @property
    def website_waits(self) -> bool:
        """Whether the library is signed in and the shop is not. They are not always one and the same."""
        return bool(self.account and self.web.signs and not self.can_pass and not self.web.signed_in)

    @property
    def sign_in_missing(self) -> bool:
        return self.needs_account and (not self.account or self.website_waits)

    def sign_in_where_missing(self) -> bool:
        """From the shop: the shop first, where that is a sign-in of its own. Somebody who wants to buy something is not
        sent through the library's before they get to it."""
        if self.account or self.web_apart and not self.web.signed_in and web_available():
            return self.sign_in_website()
        return self.sign_in()

    def sign_in_website(self) -> bool:
        """For the shop alone, when the library is signed in already."""
        if not self.web_login:
            return self.sign_in()                          # it is one sign-in for both, and was made before there was a shop
        if self._signing:
            return False
        page = SignInPage(store=self.store_name, address=self.web_login, finish=str, can_paste=False, until_web=True,
                          note=tr("shop_website_too", store=self.store_name), answers=tuple(self.web_answers))
        self._signing = True
        try:
            done = bool(SignIn(self.api, page, self.api.window, self.web).exec())
        finally:
            self._signing = False
        if done and shops() is not None:
            shops().signed_in(self)
            if self.needs_account and not self.account:
                self._offer_library()
        return done

    def ask_account(self) -> str:
        """Open the store's sign-in page, and return who has signed in."""
        dialog = SignIn(self.api, self.sign_in_page(), self.api.window, self.web)
        return dialog.account if dialog.exec() else ""

    def _signed_in(self, account: str) -> None:
        self.set_account(account)
        self.api.ui.withdraw(f"{self.id}.sign_in")
        self.refresh()
        self._tell_page()
        if shops() is not None:
            shops().signed_in(self)

    def _website(self, signed_in: bool) -> None:
        """Somebody has signed in to the website, or out of it. Whoever is signed in there has a library as well."""
        if shops() is not None:
            shops().website_changed(self)
        if not signed_in or self.account or self._signing or not self.needs_account:
            return
        if not self.quiet_sign_in:
            self._offer_library()
        elif self._quiet is None:
            self._quiet = Quiet(self.api, self.sign_in_page(), self.web, self._quietly)

    def _quietly(self, account: str) -> None:
        self._quiet = None
        if account and not self.account:
            self._signed_in(account)
            if shops() is not None:
                shops().say(self, tr("shop_library_too", store=self.store_name))
        elif not self.account:
            self._offer_library()

    def _offer_library(self) -> None:
        if shops() is not None:
            shops().say(self, tr("shop_library_not_yet", store=self.store_name), (tr("store_signin"), self.sign_in))

    def sign_out(self) -> None:
        """Forget the account. What is installed stays, and stays in the library."""
        def work():
            try:
                self.forget_account()
            except Exception as exc:                       # noqa: BLE001 – the store being away is no reason to stay signed in
                self.log.warning("signing out: %s", exc)

        with self.library.edit() as data:
            data.update({"account": "", "fetched_at": 0})
        self.api.jobs.run_async(work)
        self.web.forget()
        if shops() is not None:
            shops().signed_out(self)
        self.changed()

    # ── something was bought ─────────────────────────────────────────────
    def game_claimed(self, page: str = "") -> None:
        """There is something new in the account. Until it is in the list as well the store is asked again, less and less often."""
        try:
            self.claimed(page)
        except Exception:                                  # noqa: BLE001 – the library is looked through all the same
            self.log.exception("what was claimed")
        if self.needs_account and not self.account:
            return
        self._soon = list(SOON)
        self._soon_timer.start(int(1000 * self._soon.pop(0)))
        if shops() is not None:
            shops().say(self, tr("shop_looking_for_new"))

    def _look_for_new(self) -> None:
        self.refresh(quiet=True)
        if self._soon:
            self._soon_timer.start(int(1000 * self._soon.pop(0)))

    def look_if_old(self, seconds: float) -> None:
        """Ask for the library again, if that was last done longer ago than this."""
        if (self.account or not self.needs_account) and not self._refreshing and time.time() - float(self.library.peek().get("fetched_at") or 0) > seconds \
                and not self.api.process.running() and time.monotonic() - self._tried > min(seconds, 300):
            self._tried = time.monotonic()                 # also when it could not be reached: not at every turn
            self.refresh(quiet=True)

    _tried = -1000.0

    # ── its shop ─────────────────────────────────────────────────────────
    @property
    def shop_home(self) -> str:
        return self.shop or self.home

    def open_shop(self, address: str = "") -> None:
        there = shops()
        if there is None:
            self.api.ui.open_url(address or self.shop_home)
        else:
            there.open(self.id, address)

    def show_in_library(self, key: str) -> None:
        """Bring Playrax to the front, with this game."""
        game = self.api.games.find(key)
        if game is not None:
            self.api.ui.select_game(game)

    def _download(self, wanted) -> None:
        if shops() is not None:
            shops().download(self, wanted)

    def ensure_tools(self, progress: Progress | None = None) -> None:
        for tool in self.tools:
            self.box.ensure(tool, progress)

    # ── the library ──────────────────────────────────────────────────────
    def owns(self, game) -> bool:
        return getattr(game, "extension_id", "") == self.id

    def games_known(self) -> dict[str, StoreGame]:
        """Every game in the account, by its id, as of the last look."""
        stored = self.library.peek().get("games") or {}
        with self._lock:
            if self._cache[0] is not stored:
                names = set(StoreGame.__dataclass_fields__)
                self._cache = (stored, {k: StoreGame(**{n: v for n, v in g.items() if n in names})
                                        for k, g in stored.items()})
            return self._cache[1]

    def game(self, key: str) -> StoreGame | None:
        return self.games_known().get(str(key))

    def record(self, key: str) -> dict | None:
        """What is known of an installed game, or ``None``."""
        found = self.records.peek().get(str(key))
        return dict(found) if isinstance(found, dict) and found.get("path") else None

    def refresh(self, *, quiet: bool = False) -> None:
        """Ask the store again, in the background."""
        if self._refreshing or (self.needs_account and not self.account):
            return
        self._refreshing = True
        self._problem = ""
        self._tell_page()

        def work():
            self.ensure_tools()
            games = self.fetch_games(Progress())
            installed = {k: r for k, r in self.records.peek().items() if isinstance(r, dict)}
            try:
                updates = self.fetch_updates(installed) if installed else set()
            except Exception as exc:                       # noqa: BLE001 – the list is still good
                self.log.warning("looking for updates: %s", exc)
                updates = None
            return games, updates

        def done(answer) -> None:
            self._refreshing = False
            games, updates = answer
            before = set(self.games_known()) if self.library.peek().get("fetched_at") else None
            if self._keep(games, updates):                 # it is asked for often, and mostly nothing has happened
                self.changed()
            self._tell_page()
            new = [g for g in games if before is not None and g.id not in before]
            if new:
                self._soon.clear()
                self._soon_timer.stop()
                if shops() is not None:
                    shops().arrived(self, new)

        def failed(exc) -> None:
            self._refreshing = False
            self._problem = str(exc) or type(exc).__name__
            self.log.warning("the library could not be fetched: %s", exc)
            if not quiet:
                self.api.ui.toast(tr("store_refresh_failed", store=self.store_name, why=self._problem), "error")
            self._tell_page()

        self.api.jobs.run_async(work, on_done=done, on_error=failed)

    def _keep(self, games: list[StoreGame], updates: set[str] | None) -> bool:
        """Write it down. Returns whether anything is different from the last time."""
        listed = {g.id: asdict(g) for g in games}
        with self.library.edit() as data:
            before = data.get("games") or {}
            # A game that is installed stays, also when the store no longer
            # lists it: its files are here and it can still be played.
            for key in self.records.peek():
                if key not in listed and key in before:
                    listed[key] = before[key]
            newer = data.get("updates") or [] if updates is None else sorted(updates)
            different = listed != before or newer != (data.get("updates") or []) or not data.get("fetched_at")
            data.update({"games": listed if different else before, "fetched_at": time.time(), "updates": newer})
        return different

    def changed(self) -> None:
        self.api.games.changed()

    @property
    def refreshing(self) -> bool:
        return self._refreshing

    @property
    def problem(self) -> str:
        return self._problem

    # ── what a game is, looked up when somebody looks at it ──────────────
    def _selected(self, game) -> None:
        if game is not None and self.owns(game):
            self.look_up(game.entry.get("key", ""))

    def look_up(self, key: str) -> None:
        """Fetch the description of a game, once."""
        game = self.game(key)
        if game is None or key in self._looking or not self._wants_looking_up(key):
            return
        self._looking.add(key)

        def done(found) -> None:
            self._looking.discard(key)
            if found:
                self.changed()

        self.api.jobs.run_async(self._look_up, game, on_done=done, on_error=lambda _exc: self._looking.discard(key))

    def _wants_looking_up(self, key: str) -> bool:
        known = self.known.peek().get(key)
        return not known or (not known.get("metadata") and time.time() - float(known.get("at") or 0) > 7 * 86400)

    def _look_up(self, game: StoreGame) -> bool:
        """What GOG's database says, by the store's own id or else by finding the title on Steam."""
        found = gamesdb.fetch(self.gamesdb_store, self.gamesdb_id(game)) if self.gamesdb_store else {}
        if found == {}:
            appid = self.api.metadata.search_steam(game.title)
            found = gamesdb.fetch("steam", appid) if appid else {}
            if found:
                found["steam_appid"] = found.get("steam_appid") or appid
        if found is None:                                  # not reached, which is no answer
            return False
        with self.known.edit() as data:
            data[game.id] = {**found, "at": time.time()}
        return bool(found)

    def gamesdb_id(self, game: StoreGame) -> str:
        return game.id

    def _art(self, game, kind: str) -> str | None:
        """Where the store has a picture. Asked by Playrax, off the interface thread, for a game that has none anywhere else."""
        key = game.entry.get("key", "")
        mine = self.game(key)
        if mine is None:
            return None
        if self._wants_looking_up(key) and (self.shop_art or not mine.art.get(kind)):
            self._look_up(mine)
        known = (self.known.peek().get(key) or {}).get("art") or {}
        return (known.get(kind) or mine.art.get(kind)) if self.shop_art else (mine.art.get(kind) or known.get(kind))

    # ── in Playrax's library ─────────────────────────────────────────────
    def _games(self) -> list[dict]:
        updates = set(self.library.peek().get("updates") or ())
        records = self.records.peek()
        shown = bool(self.config.get("show_uninstalled", True)) and (bool(self.account) or not self.needs_account)
        self._runners = {}                                 # looked up once for all of them: it means looking at the disk
        out = []
        for key, game in self.games_known().items():
            if key in records or (shown and game.installable):
                out.append(self._spec(game, records.get(key), key in updates))
        return out

    def _spec(self, game: StoreGame, record: dict | None, update: bool) -> dict:
        key = game.id
        known = self.known.peek().get(key) or {}
        about = {**(known.get("metadata") or {}), **{k: v for k, v in game.metadata.items() if v}}
        if known.get("steam_appid"):
            about["steam_appid"] = known["steam_appid"]
        platform = (record or {}).get("platform") or self.preferred_platform(game)
        chosen = self.chosen.peek().get(key) or {}
        spec: dict[str, Any] = {
            "key": key, "name": game.title, "platform": platform, "time_name": f"{self.id}:{key}",
            "metadata": about,
            "launch": self.play,
            "state": lambda _game: "missing" if self.record(key) is None else "update" if update else "ready",
            "status": lambda _game: self._status(key, update),
            "install": lambda _game: self.ask_install(key),
            "update": lambda _game: self.update(key),
            "actions": self._actions(game, record),
            "properties": self._pages(game, record),
        }
        if record and self.has_saves:
            spec["save_state"] = lambda _game: self.save_state(key)
            spec["save_cloud"] = lambda _game: (self.cloud_kind(key), self.store_name)
            spec["save_sync"] = lambda _game: self.saves.now(key)
        if record:
            spec.update(size_path=record["path"], install_dir=record["path"], move_to=lambda _game, folder: self.move(key, Path(folder)))
            if platform == "windows":
                wanted = str(chosen.get("proton_version") or "")
                if wanted not in self._runners:
                    self._runners[wanted] = resolve(wanted)
                runner = self._runners[wanted]
                spec.update(prefix=str(self.compat_dir(game)), runner_label=runner.name if runner else "", proton_version=wanted, program=lambda: self.program_of(key),
                            use_proton=lambda runner_id: self.save_launch_entry(key, {**self.launch_entry(key), "proton_version": runner_id}))
        elif game.size:
            spec["install_size"] = game.size
        return spec

    def program_of(self, key: str) -> str | None:
        """The program a Windows game starts with, for whoever wants to know what that needs."""
        game, record = self.game(key), self.record(key)
        try:
            return self.find_program(game, record) if game is not None and record else None
        except StepError:
            return None

    def find_program(self, game: StoreGame, record: dict) -> str | None:
        """The same, from what is on the disk. The window waits for this one: a store whose :meth:`start_of` runs its tool
        or asks somebody has to answer it in another way."""
        return self.start_of(game, record).exe

    def cloud_kind(self, key: str) -> str:
        """Whether this store keeps saves of a game online: ``yes``, ``no``, ``off`` where somebody does not want that, or ``""`` for not known."""
        game, record = self.game(key), self.record(key)
        has = self.has_cloud(game, record) if game is not None and record is not None else None
        return "" if has is None else "no" if not has else "yes" if self.saves.wanted(key) else "off"

    def has_cloud(self, game: StoreGame, record: dict) -> bool | None:
        """For a store to say, without asking anybody. ``None`` where it does not know."""
        return None

    def save_state(self, key: str) -> tuple[str, str, str] | None:
        """How the save of a game stands in this store's cloud: ``(kind, whose, more about it)``. ``None`` where it has none there."""
        kind, words = self.saves.states.get(key, ("", ""))
        known = (self.saves.kept.peek().get(key) or {}).values()
        when = max((float(p.get("when") or 0) for p in known), default=0.0)
        if not self.saves.wanted(key):
            return ("off", self.store_name, tr("saves_are_off", store=self.store_name)) if when else None
        if kind in ("busy", "asks", "wrong"):
            return kind, self.store_name, words
        return ("cloud", self.store_name, tr("saves_last_in", store=self.store_name, when=format_last_played(when))) if when else None

    def _save_said(self, key: str) -> None:
        game = self.api.games.find(key)
        if game is not None:
            self.api.games.updated(game)

    def _status(self, key: str, update: bool) -> str:
        record = self.record(key)
        if record is None:
            return tr("gameext_not_installed")
        version = str(record.get("version") or "")
        if len(version) > 24:                              # a build's long number says nothing to anybody
            version = ""
        if update:
            return tr("gameext_update_from", version=version) if version else tr("gameext_update_ready")
        return tr("gameext_ready_version", version=version) if version else tr("gameext_ready_to_play")

    def _actions(self, game: StoreGame, record: dict | None) -> list:
        key = game.id
        out = []
        if record:
            if self.can_verify:
                out.append((tr("gameext_repair"), lambda _g: self.repair(key)))
            if self.saves.wanted(key):
                out.append((tr("saves_now"), lambda _g: self.saves.now(key)))
            out.append((tr("store_move"), lambda _g: self.ask_move(key)))
            out.append((tr("gameext_uninstall"), lambda _g: self.ask_uninstall(key)))
        elif self.can_import:
            out.append((tr("store_import"), lambda _g: self.ask_import(key)))
        if game.url:
            out.append((tr("store_page_in_store", store=self.store_name), lambda _g: self.open_shop(game.url)))
        return [*out, *self.more_actions(game, record)]

    def _pages(self, game: StoreGame, record: dict | None) -> list:
        from .pages import store_pages
        return store_pages(self, game, record)

    def _account_page(self, parent):
        from .pages import AccountPage
        self._page = AccountPage(self, parent)
        return self._page

    def _tell_page(self) -> None:
        page = getattr(self, "_page", None)
        if page is not None:
            try:
                on_gui(page.refresh)
            except RuntimeError:                           # its window has been closed
                self._page = None

    # ── where things go ──────────────────────────────────────────────────
    def preferred_platform(self, game: StoreGame) -> str:
        """A game built for Linux is installed as that unless somebody prefers the Windows one."""
        if "linux" in game.platforms and not (self.config.get("prefer_windows") and "windows" in game.platforms):
            return "linux"
        return "windows" if "windows" in game.platforms or not game.platforms else game.platforms[0]

    def games_folder(self) -> Path:
        chosen = str(self.config.get("folder") or "").strip()
        if chosen:
            return Path(chosen).expanduser()
        return Path(str(self.api.settings.get("games_folder") or "~/Games")).expanduser() / self.store_name

    def compat_dir(self, game: StoreGame) -> Path:
        own = str((self.chosen.peek().get(game.id) or {}).get("prefix") or "").strip()
        return Path(own).expanduser() if own else self.default_prefix(game)

    def default_prefix(self, game: StoreGame) -> Path:
        return paths.prefix_for(f"{game.title} ({self.store_name})")

    # what was chosen for starting a game, in the shape a library entry has it
    def launch_entry(self, key: str) -> dict:
        return dict(self.chosen.peek().get(key) or {})

    def save_launch_entry(self, key: str, values: dict) -> None:
        with self.chosen.edit() as data:
            entry = {**(data.get(key) or {}), **values}
            data[key] = {k: v for k, v in entry.items() if v not in (None, "", {}, [])}

    # ── installing ───────────────────────────────────────────────────────
    @staticmethod
    def choice_of(record: dict) -> Choice:
        return Choice(folder=str(Path(record["path"]).parent), platform=record.get("platform") or "windows",
                      language=record.get("language") or "", dlcs=list(record.get("dlcs") or []),
                      data=dict(record.get("choice") or {}))

    def ready_to_work(self, key: str) -> bool:
        """Whether there is an account to download with. Asks for one if not."""
        return bool(not self.needs_account or self.account or self.sign_in())

    def ask_install(self, key: str) -> bool:
        from .dialogs import InstallDialog
        game = self.game(key)
        if game is None or not self.ready_to_work(key):
            return False
        if not game.installable:
            alert(self.api.window, game.title, game.why_not or tr("store_not_installable"), kind="warning")
            return False
        kept = dict(self.pending.peek().get(key) or {})
        if kept.pop("resume", False):
            return self.install(key, Choice(**kept))
        dialog = InstallDialog(self, game, Choice(**kept) if kept else None, self.api.window)
        if not dialog.exec():
            return self.ask_import(key) if dialog.wants_import else False
        return self.install(key, dialog.choice())

    def install(self, key: str, choice: Choice) -> bool:
        game, playrax_game = self.game(key), self.api.games.find(key)
        if game is None or playrax_game is None:
            return False
        with self.pending.edit() as data:
            data[key] = asdict(choice)

        def get(progress: Progress) -> None:
            self.ensure_tools(progress)
            Path(choice.folder).mkdir(parents=True, exist_ok=True)
            record = self.fetch(game, choice, None, progress)
            self.remember(key, {**record, "platform": record.get("platform") or choice.platform,
                                "language": choice.language, "dlcs": list(choice.dlcs), "choice": dict(choice.data),
                                "installed_at": time.time(), "set_up": False})

        def ready(progress: Progress) -> None:
            self.do_set_up(game, progress)

        def done() -> None:
            with self.pending.edit() as data:
                data.pop(key, None)
            self.changed()
            self._emit("game_installed", key)

        started = self.api.jobs.start(playrax_game, tr("gameext_installing", name=game.title),
                                      [Step(tr("store_step_download"), get), Step(tr("store_step_setup"), ready)],
                                      on_success=done, on_error=lambda _e: self.changed(), queue=QUEUE)
        if started:
            self._emit("game_installing", key)
        return started

    def _emit(self, event: str, key: str) -> None:
        game = self.api.games.find(key)
        if game is not None:
            self.api.events.emit(event, game)

    def remember(self, key: str, record: dict) -> None:
        with self.records.edit() as data:
            data[key] = {**(data.get(key) or {}), **record}

    def do_set_up(self, game: StoreGame, progress: Progress) -> None:
        """Make the prefix and put in it what the game wants. Not getting that right does not undo the download."""
        record = self.record(game.id)
        if record is None or record.get("platform") != "windows" or record.get("set_up"):
            return
        entry = self.launch_entry(game.id)
        runner = windows.need_runner(str(entry.get("proton_version") or ""), progress)
        box = windows.Box(runner, self.compat_dir(game), progress)
        box.make()
        try:
            self.set_up(game, record, box)
        except StepError as exc:
            progress.line(str(exc))
            self.log.warning("%s: %s", game.title, exc)
        self.remember(game.id, {"set_up": True})

    def update(self, key: str) -> bool:
        return self._work_on(key, tr("gameext_updating", name=self._title(key)), self._update_files)

    def repair(self, key: str) -> bool:
        def check(game, record, progress):
            fresh = self.verify(game, record, progress)
            self.remember(key, {**(fresh or {}), "set_up": False})
            self.do_set_up(game, progress)
        return self._work_on(key, tr("gameext_repairing", name=self._title(key)), check)

    def _update_files(self, game: StoreGame, record: dict, progress: Progress) -> None:
        fresh = self.fetch(game, self.choice_of(record), record, progress)
        self.remember(game.id, {**(fresh or {}), "set_up": False})
        self.no_update(game.id)
        self.do_set_up(game, progress)

    def no_update(self, key: str) -> None:
        with self.library.edit() as data:
            data["updates"] = [k for k in data.get("updates") or [] if k != key]

    def _title(self, key: str) -> str:
        game = self.game(key)
        return game.title if game is not None else ""

    def _work_on(self, key: str, title: str, work, *, account: bool = True) -> bool:
        """Run ``work(game, record, progress)`` for an installed game, in its turn."""
        game, record, there = self.game(key), self.record(key), self.api.games.find(key)
        if game is None or record is None or there is None:
            return False
        if self.api.process.busy(there):
            alert(self.api.window, game.title, tr("store_busy", name=game.title), kind="warning")
            return False
        if account and not self.ready_to_work(key):
            return False

        def step(progress: Progress) -> None:
            if account:
                self.ensure_tools(progress)
            work(game, self.record(key) or record, progress)

        return self.api.jobs.start(there, title, [Step(title, step)], on_success=self.changed,
                                   on_error=lambda _e: self.changed(), queue=QUEUE)

    # ── uninstalling ─────────────────────────────────────────────────────
    def ask_uninstall(self, key: str) -> None:
        from .dialogs import UninstallDialog
        game, record, there = self.game(key), self.record(key), self.api.games.find(key)
        if game is None or record is None:
            return
        if there is not None and self.api.process.busy(there):
            alert(self.api.window, game.title, tr("store_busy", name=game.title), kind="warning")
            return
        dialog = UninstallDialog(self, game, record, self.api.window)
        if dialog.exec():
            self.uninstall(key, files=dialog.files, prefix=dialog.prefix)

    def safe_to_delete(self, key: str) -> bool:
        """Whether the game's folder is the game's alone."""
        record = self.record(key)
        if record is None:
            return False
        others = [Path(r["path"]) for k, r in self.records.peek().items() if k != key and r.get("path")]
        keep = [self.games_folder(), Path(str(self.api.settings.get("games_folder") or "~/Games")).expanduser(),
                paths.DATA_HOME, paths.CONFIG_DIR, paths.PREFIXES_DIR]
        return windows.may_delete(Path(record["path"]), others, keep)

    def own_prefix(self, game: StoreGame) -> Path | None:
        """The prefix Playrax made for this game, if it is that one it uses."""
        folder = self.default_prefix(game)
        return folder if folder.is_dir() and self.compat_dir(game) == folder else None

    def uninstall(self, key: str, *, files: bool = True, prefix: bool = False) -> bool:
        game, there = self.game(key), self.api.games.find(key)
        if game is None or there is None:
            return False
        title = tr("gameext_uninstalling", name=game.title)

        def work(progress: Progress) -> None:
            record = self.record(key) or {}
            progress.text(title)
            keep = getattr(self.api.games, "keep_saves", None)             # Playrax 2.78
            if (files or prefix) and keep is not None:
                keep(there)                                # its save may be in there. When that cannot be copied, nothing is deleted
            if files and record.get("path") and self.safe_to_delete(key):
                shutil.rmtree(record["path"], ignore_errors=True)
            if prefix and self.has_saves:
                self.saves.put_by(key)                     # they are in there, and may not be in the cloud
            if prefix and self.own_prefix(game) is not None:
                shutil.rmtree(self.default_prefix(game), ignore_errors=True)
            try:
                self.left(game, record)
            except StepError as exc:
                progress.line(str(exc))
            with self.records.edit() as data:
                data.pop(key, None)
            self.no_update(key)

        def done() -> None:
            self.changed()
            self._emit("game_uninstalled", key)

        return self.api.jobs.start(there, title, [Step(title, work)], on_success=done,
                                   on_error=lambda _e: self.changed())

    # ── moving and importing ─────────────────────────────────────────────
    def ask_move(self, key: str) -> bool:
        record = self.record(key)
        if record is None:
            return False
        here = Path(record["path"])
        folder = self.api.ui.ask_folder(tr("store_move_where", name=self._title(key)), str(here.parent))
        if folder is None or Path(folder) == here.parent:
            return False
        return self.move(key, Path(folder))

    def move(self, key: str, folder: Path) -> bool:
        def work(game, record, progress):
            here = Path(record["path"])
            if not here.is_dir():
                raise StepError(tr("store_files_gone", path=str(here)))
            there = Path(folder) / here.name
            if here == there or here in there.parents:
                raise StepError(tr("store_move_inside"))
            windows.move_folder(here, there, progress)
            # Whatever else in the record is a place inside the old one.
            fresh = {k: str(there) + v[len(str(here)):] if isinstance(v, str) and (v == str(here) or v.startswith(f"{here}/")) else v
                     for k, v in record.items()}
            self.remember(key, fresh)
            self.moved(game, fresh)
        return self._work_on(key, tr("store_moving", name=self._title(key)), work, account=False)

    def ask_import(self, key: str) -> bool:
        game = self.game(key)
        if game is None or not self.ready_to_work(key):
            return False
        folder = self.api.ui.ask_folder(tr("store_import_where", name=game.title), str(self.games_folder().parent))
        return self.take_over(key, Path(folder)) if folder else False

    def take_over(self, key: str, folder: Path, *, into: Path | None = None, prefix: str = "") -> bool:
        """Put a copy that is on the disk already in the library.

        ``into`` is a folder it is moved into after that. ``prefix`` is what
        the launcher it is from keeps as its Windows folders: the saves are in
        there, and the game goes on with them.
        """
        game = self.game(key)
        if game is None:
            return False
        # It is not in the library yet when what is not installed is kept out of there.
        there = self.api.games.find(key) or f"{self.id}.{key}"

        def work(progress: Progress) -> None:
            self.ensure_tools(progress)
            record = self.adopt(game, folder, progress)
            self.remember(key, {"platform": "windows", "installed_at": time.time(), "set_up": False, "imported": True, **record})
            compat = adopt_prefix(prefix, f"{game.title} ({self.store_name})") if prefix else None
            if compat is not None and compat != self.default_prefix(game):
                self.save_launch_entry(key, {"prefix": str(compat)})
            try:
                old = key in self.fetch_updates({key: self.record(key)})
            except Exception as exc:                       # noqa: BLE001 – it is found out the next time the store is asked
                self.log.info("whether %s is the newest: %s", game.title, exc)
                old = False
            with self.library.edit() as data:
                data["updates"] = sorted({*(k for k in data.get("updates") or [] if k != key), *([key] if old else [])})
            self.do_set_up(game, progress)

        def over(error: str = "") -> None:
            self._adding.discard(key)
            self.changed()
            self._tell_page()
            if not error and into is not None and folder.parent != into:
                self.move(key, into)
            if error:
                alert(self.api.window, game.title, error, kind="error")

        title = tr("store_importing", name=game.title)
        started = self.api.jobs.start(there, title, [Step(title, work)], queue=QUEUE, on_success=over, on_error=lambda exc: over(str(exc)))
        if started:
            self._adding.add(key)
            self._tell_page()
        return started

    def adding(self, key: str) -> bool:
        """Whether a copy of a game is being put in the library right now."""
        return key in self._adding

    def found_elsewhere(self) -> dict:
        """The games another launcher installed that are not in here yet, by title, each with its ``title``."""
        try:
            found = self.elsewhere()
        except (OSError, ValueError, KeyError, TypeError) as exc:
            self.log.info("looking for another launcher's games: %s", exc)
            return {}
        records, mine = self.records.peek(), self.games_known()
        there = {k: {**(heroic_game(k) if v.get("by") == "Heroic" else {}), **v, "title": mine[k].title} for k, v in found.items() if k in mine and k not in records and Path(v["path"]).is_dir()}
        return dict(sorted(there.items(), key=lambda one: one[1]["title"].lower()))

    def take_over_all(self) -> int:
        found = self.found_elsewhere()
        return sum(bool(self.take_over(key, Path(entry["path"]), prefix=entry.get("prefix") or "")) for key, entry in found.items() if not self.adding(key))

    def to_import(self) -> list[dict]:
        """The same games, for Playrax's own page with everything that can be brought over from other launchers."""
        if self.needs_account and not self.account:
            return []
        return [{"key": key, "name": entry["title"], "path": entry["path"], "by": entry.get("by") or self.store_name, "platform": entry.get("platform") or "windows", "prefix": entry.get("prefix") or "", "seconds": entry.get("seconds") or 0, "last": entry.get("last") or 0}
                for key, entry in self.found_elsewhere().items() if not self.adding(key)]

    # ── playing ──────────────────────────────────────────────────────────
    def play(self, there) -> None:
        """Work out the command in the background, then start it like any other game."""
        key = there.entry.get("key", "")
        called_off = threading.Event()
        self.api.process.preparing(there, tr("store_starting"), cancel=called_off.set)

        def ready(plan) -> None:
            if called_off.is_set():
                self.api.process.preparing(there, None)
                return
            self.api.process.launch(there, plan.cmd, plan.env, plan.cwd, runner=plan.runner,
                                    wineprefix=plan.wineprefix)

        def work():
            self.saves.before(key, lambda text: self.api.process.preparing(there, text), called_off)
            return self.plan(key, Progress(report=lambda text, *_: self.api.process.preparing(there, text),
                                           log_line=lambda line: self.log.info("%s", line), cancel=called_off))

        def failed(exc) -> None:
            if called_off.is_set():
                self.api.process.preparing(there, None)
            else:
                self.api.process.failed(there, str(exc) or type(exc).__name__)

        self.api.jobs.run_async(work, on_done=ready, on_error=failed)

    def plan(self, key: str, progress: Progress):
        """The whole command for a game, with everything chosen for it. Not from the interface thread."""
        game, record = self.game(key), self.record(key)
        if game is None or record is None:
            raise StepError(tr("gameext_not_installed"))
        if not Path(record["path"]).is_dir():
            raise StepError(tr("store_files_gone", path=record["path"]))
        self.do_set_up(game, progress)
        progress.text(tr("store_starting"))
        start = self.start_of(game, record)
        entry = self.launch_entry(key)
        args = [*start.args, *split_command(str(entry.get("args") or ""))]
        cwd = start.cwd or str(Path(start.exe).parent)
        if start.platform == "windows":
            wants_umu = entry.get("use_umu")
            if wants_umu is None:
                wants_umu = self.api.settings.get("umu_enabled")
            found = ""
            if wants_umu and umu_available() and self.umu_store and not entry.get("umu_id"):
                found = windows.umu_id(self.api.storage.path("umu.json"), self.umu_store, self.umu_codename(game))
            plan = build_windows_plan(entry, start.exe, args, self.compat_dir(game), cwd, umu_id=found,
                                      umu_store=self.umu_store)
        else:
            from playrax.api.run import LaunchPlan
            make_runnable(Path(start.exe))
            plan = LaunchPlan([start.exe, *args], {}, cwd)
        plan.cmd = apply_wrappers(plan.cmd, entry)
        chosen = {**(self.api.settings.get("default_env") or {}), **(entry.get("env") or {})}
        plan.env = {**{str(k): str(v) for k, v in chosen.items()}, **plan.env, **start.env}
        return plan

    def umu_codename(self, game: StoreGame) -> str:
        return game.id


def make_runnable(program: Path) -> None:
    """A game from a zip has often lost the mark that says it may be run."""
    try:
        if program.is_file() and not os.access(program, os.X_OK):
            program.chmod(program.stat().st_mode | 0o755)
    except OSError:
        pass


__all__ = ["Choice", "Details", "QUEUE", "SignInPage", "Start", "Store", "StoreGame", "confirm", "format_size",
           "make_runnable"]
