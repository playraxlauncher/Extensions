"""Music services that have a player on their website: that player is what plays here, out of sight.

It is the service's own page with the service's own player, signed in to by
whoever has an account there, with whatever comes with that account: adverts
where it is free, and only a taste of every song where it is not paid for.
Nothing is taken out of a page or saved from it.

Each service is an extension of its own, and says where its page is and which
script knows its way about it::

    from pathlib import Path
    from playrax.api import require
    music = require("music")

    class Mine(music.Web):
        id, name, colour = "mine", "My service", "#4455cc"
        site = "https://music.example.com/"
        script = Path(__file__).parent / "mine.js"

    class MyExtension(music.WebExtension):
        source = Mine

What the script is to say is in :file:`common.js`. A page is only opened once
something is wanted of it, and is closed again when nothing was for a while.
"""

from __future__ import annotations

import glob
import json
import logging
import os
import secrets
import shutil
import threading
import time
from pathlib import Path

from PySide6.QtCore import QLocale, Qt, QThread, QTimer, QUrl

from playrax.api import Extension, on_gui, tr

from ..engine import silent
from ..model import Now, Shelf, Thing
from ..source import Source, Trouble

log = logging.getLogger("playrax.ext.music.web")

HERE = Path(__file__).parent
#: How long a page may take to be there, and to answer, in seconds.
OPENS, ANSWERS = 40.0, 25.0
#: How long it may take from being told to play until something does, in seconds.
STARTS = 15.0
#: How long a page may say that nobody is signed in before that is believed, in milliseconds. Some do so for a moment while they load.
LOST = 20_000
#: How long one that plays nothing and is asked nothing is kept open, in minutes.
IDLE = 12
#: A song that was to play and does not get any further: after how many seconds its button is pressed again, the song is started
#: again where it was, the page is loaded anew, and it is given up.
STUCK = (7.0, 14.0, 24.0, 55.0)
#: How often a page may be loaded anew in five minutes before it is left alone.
AGAIN = 4
#: Where the part of a browser is that protected music needs. It is not Playrax's to give away, but most who have a browser have it.
WIDEVINE = ("/usr/lib/chromium/libwidevinecdm.so", "/usr/lib/chromium/WidevineCdm/_platform_specific/linux_x64/libwidevinecdm.so", "/usr/lib/qt/plugins/ppapi/libwidevinecdmadapter.so",
            "/opt/google/chrome*/WidevineCdm/_platform_specific/linux_x64/libwidevinecdm.so", "~/.config/google-chrome*/WidevineCdm/*/_platform_specific/linux_x64/libwidevinecdm.so",
            "~/.config/BraveSoftware/*/WidevineCdm/*/_platform_specific/linux_x64/libwidevinecdm.so", "~/.config/chromium/WidevineCdm/*/_platform_specific/linux_x64/libwidevinecdm.so",
            "~/.config/vivaldi/WidevineCdm/*/_platform_specific/linux_x64/libwidevinecdm.so", "~/.config/microsoft-edge*/WidevineCdm/*/_platform_specific/linux_x64/libwidevinecdm.so",
            "~/.cache/spotify/WidevineCdm/*/_platform_specific/linux_x64/libwidevinecdm.so", "~/.mozilla/firefox/*/gmp-widevinecdm/*/libwidevinecdm.so", "~/.config/mozilla/firefox/*/gmp-widevinecdm/*/libwidevinecdm.so",
            "~/.config/zen/*/gmp-widevinecdm/*/libwidevinecdm.so", "~/.config/librewolf/*/*/gmp-widevinecdm/*/libwidevinecdm.so")


def widevine() -> str:
    """The newest one there is on this computer, or ``""``."""
    found = [p for place in WIDEVINE for p in glob.glob(os.path.expanduser(place)) if os.path.isfile(p)]

    def newness(path: str) -> tuple:
        number = next((part for part in reversed(path.split("/")) if part.count(".") == 3 and part.replace(".", "").isdigit()), "0")
        return tuple(map(int, number.split(".")))
    return max(found, key=newness, default="")


def prepare() -> None:
    """Tell Qt's browser where that part is. Before the first page of anything is opened, or it does not hear it."""
    flags = os.environ.get("QTWEBENGINE_CHROMIUM_FLAGS", "")
    path = widevine() if "--widevine-path" not in flags else ""
    if path and " " not in path:
        os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = f"{flags} --widevine-path={path}".strip()


class Failed(Exception):
    """The page could not do or say something, in its own words."""


def _page_class():
    from PySide6.QtWebEngineCore import QWebEnginePage

    class Hidden(QWebEnginePage):
        """``heard`` is told what the script says. It says it on the console, with a word in front that only it knows."""

        def __init__(self, profile, heard, key: str, parent=None):
            super().__init__(profile, parent)
            self._heard, self._key, self.windows = heard, key, []

        def javaScriptConsoleMessage(self, _level, words, _line, _where):          # noqa: N802 – Qt
            if words.startswith(self._key):
                try:
                    self._heard(json.loads(words[len(self._key):]))
                except (ValueError, TypeError):
                    log.debug("nonsense from a page")

        def createWindow(self, _kind):                                             # noqa: N802
            """Signing in often happens in a window of its own."""
            from .window import Window
            page = QWebEnginePage(self.profile(), self)
            window = Window(page, "", None)
            self.windows.append(window)
            page.windowCloseRequested.connect(window.close)
            window.show()
            return page
    return Hidden


class Web(Source):
    """One such service. A subclass says where it is and what it is called; its script does the rest."""

    site = ""                                     # the address of its player
    login = ""                                    # and where one signs in, if that is somewhere else
    script: Path | None = None                    # what knows its way about there
    colour = ""
    #: What somebody needs for it: "none" for nothing at all, "free" for an account that costs nothing, "paid" for a subscription.
    needs = "none"
    #: Whether anything plays there for somebody without an account, if only for a while.
    plays_alone = True
    #: Whether its songs are protected, so that the browser needs the part that can play those.
    protected = False
    icon = "music"
    searched = True

    def __init__(self, hub, api=None):
        super().__init__(hub)
        self.own = api or hub.api                 # the extension it is of: what is kept is kept there
        self.page = self.view = None
        self.who = str((self.own.storage.load("account.json", {}) or {}).get("who") or "")          # who is signed in, as the page said the last time
        self._profile = None
        self._key = f"playrax-{secrets.token_hex(8)}:"
        self._there = threading.Event()           # the script has said hello
        self._next = 0
        self._waiting: dict[int, tuple[threading.Event, list, dict]] = {}
        self._told: dict[int, tuple[float, dict]] = {}       # what it was told and has not said to have done
        self._up: list[Thing] = []
        self._likes: dict[str, bool] = {}
        self._used = time.monotonic()
        self._begun = -100.0                      # when something was last told to play
        self._closed = False
        self._window = None
        self._idle = QTimer(self)
        self._idle.setInterval(60_000)
        self._idle.timeout.connect(self._rest)
        # What it is to be playing, and how far it was when it last got any further. A page stops now and then, and does not say so.
        self._list: tuple[list[Thing], Thing | None, bool] = ([], None, False)
        self._wants = False
        self._moved, self._last_at, self._step = 0.0, -1.0, 0
        self._again: list[float] = []             # when it was loaded anew
        self._song: Thing | None = None           # what it is about, also while an advert is on
        self._before = ""                         # what played before something else was pressed
        self._refused = ""                        # the song at which the page said that it cannot go on
        self._back_to = 0.0                       # where in the song to go on once it plays
        self._watch = QTimer(self)
        self._watch.setInterval(1000)
        self._watch.timeout.connect(self._look_after)

    # ── how it stands ──
    @property
    def waiting(self) -> str:
        if self.protected and not widevine():
            return f"{self.about} {tr('music_web_protected')}"
        return self.about

    @property
    def signed_in(self) -> bool:
        return bool(self.who)

    @property
    def state(self):
        if self.signed_in:
            return tr("music_signed_in", user=self.who) if self.who != self.name else tr("music_service_on"), True
        return (tr("music_signed_out"), False) if self.needs != "none" else (tr("music_no_account_needed"), True)

    accounts = True

    @property
    def who_is(self) -> str:
        return self.who

    def come_in(self) -> None:
        self.show()

    def ways(self):
        return [(tr("music_open_page", name=self.name), "external", self.show)] if self.signed_in else [(tr("music_sign_in"), "user", self.show)]

    def settings(self, parent=None):
        from .page import WebSettings
        return WebSettings(self, parent)

    # ── its page ──
    @property
    def folder(self) -> Path:
        """Where what the browser keeps of it is: whoever is signed in is signed in by what is in there."""
        return self.own.storage.path("web", "x").parent

    def _take_over(self) -> None:
        """Until 3.0 all of them were in one extension. Whoever had signed in there still is."""
        old, folder = self.api.storage.path("web", self.id, "x").parent, self.folder
        if old == folder:
            return
        if any(old.iterdir()) and not any(folder.iterdir()):
            folder.rmdir()
            shutil.move(old, folder)
        elif not any(old.iterdir()):
            old.rmdir()

    def _open(self) -> None:
        """Have the page there. On the interface thread."""
        self._used = time.monotonic()
        if self.page is not None or self._closed:
            return
        from PySide6.QtWebEngineCore import QWebEngineProfile, QWebEngineScript, QWebEngineSettings
        from PySide6.QtWebEngineWidgets import QWebEngineView
        from PySide6.QtWidgets import QApplication
        if self._profile is None:
            try:
                self._take_over()
            except OSError as exc:
                self.own.log.info("what was kept before stays where it is: %s", exc)
            folder = self.folder
            folder.chmod(0o700)
            made = self._profile = QWebEngineProfile(f"playrax-music-{self.id}", QApplication.instance())
            made.setPersistentStoragePath(str(folder))
            made.setCachePath(str(self.own.storage.cache_dir / "web"))
            made.setHttpCacheMaximumSize(150 * 1024 * 1024)
            made.setPersistentCookiesPolicy(QWebEngineProfile.PersistentCookiesPolicy.ForcePersistentCookies)
            # It goes by the name it has. Called something else, YouTube stopped every song after a minute.
            here = QLocale.system().name().replace("_", "-")
            made.setHttpAcceptLanguage(",".join(dict.fromkeys([here, "en;q=0.8"])))
            script = QWebEngineScript()
            script.setName("playrax")
            words = (HERE / "common.js").read_text(encoding="utf-8").replace("/*KEY*/", self._key) + "\n" + self.words()
            script.setSourceCode(f"(() => {{\nif (window.top !== window || window.__playrax) return;\n{words}\n}})();")
            script.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
            script.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)          # it has to see the page's own player
            made.scripts().insert(script)
        self.page = _page_class()(self._profile, self._said, self._key, self)
        settings, on = self.page.settings(), QWebEngineSettings.WebAttribute
        settings.setAttribute(on.PlaybackRequiresUserGesture, False)
        settings.setAttribute(on.JavascriptCanOpenWindows, True)
        self.page.setAudioMuted(silent())
        # Pages leave out what nobody could see, their player among it. So there is a view of it, which is never on a screen.
        view = self.view = QWebEngineView()
        view.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
        view.setAttribute(Qt.WidgetAttribute.WA_QuitOnClose, False)
        view.resize(1280, 860)
        view.setPage(self.page)
        view.show()
        self.page.renderProcessTerminated.connect(lambda how, code: QTimer.singleShot(0, lambda: self._fell_over(how, code)))
        self.page.load(QUrl(self.site))
        self._idle.start()

    def words(self) -> str:
        """The script of this service."""
        return Path(self.script).read_text(encoding="utf-8")

    def _put_away(self) -> None:
        """The page is gone. What was playing is not forgotten by that."""
        self._idle.stop()
        self._there.clear()
        for event, *_rest in list(self._waiting.values()):
            event.set()
        self._waiting.clear()
        self._told.clear()
        window, self._window = self._window, None
        if window is not None:
            window.close()
        page, view, self.page, self.view = self.page, self.view, None, None
        if view is not None:
            view.hide()
            view.setPage(None)
            view.deleteLater()
        if page is not None:
            page.deleteLater()

    def shut(self) -> None:
        """Close the page. Whoever is signed in stays so."""
        self._want(False)
        self._put_away()
        self._up, self._list = [], ([], None, False)
        if self.now.track is not None:
            self.now = Now()
            self.changed.emit()

    def close(self) -> None:
        self._closed = True
        self.shut()
        self._watch.stop()
        profile, self._profile = self._profile, None
        if profile is not None:
            profile.deleteLater()

    def _rest(self) -> None:
        """Nobody has wanted anything of it for a while. The song that was paused is still there, and its page is opened again for it."""
        if not self.now.playing and not self._wants and self._window is None and time.monotonic() - self._used > IDLE * 60:
            at = self.now.position
            self._put_away()
            self._back_to = at

    def sign_out(self) -> None:
        """Forget who is signed in, and all else the browser keeps of it."""
        self.shut()
        profile, self._profile = self._profile, None
        if profile is not None:
            profile.cookieStore().deleteAllCookies()
            profile.clearHttpCache()
            profile.deleteLater()
        folder = self.folder

        def clear() -> None:
            shutil.rmtree(folder, ignore_errors=True)
        QTimer.singleShot(1500, clear)                # Qt lets go of its files a moment after
        self._is(None)
        self.found()
        self.stocked.emit()

    def show(self) -> None:
        """Show the page itself: to sign in, or for whatever only it has."""
        from .window import Window
        self._open()
        if self.page is None or self._window is not None:
            return
        if self.login and not self.signed_in:
            self.page.load(QUrl(self.login))
        self._window = Window(self.page, self.name, self._hidden, view=self.view, note=tr("music_web_note", name=self.name))
        self._window.open()                       # over Playrax's own window, or as a page in console mode

    def _hidden(self) -> None:
        self._window = None
        if self.page is not None and self.page.url().host() != QUrl(self.site).host():
            self._there.clear()                   # it was left where one signs in
            self.page.load(QUrl(self.site))
        self.tell("look")                         # somebody may be signed in now who was not before
        self.stocked.emit()

    # ── what the script says ──
    def _thing(self, said: dict) -> Thing:
        return Thing.unpack({**said, "source": self.id})

    def _is(self, who: str | None) -> None:
        if (who or "") != self.who:
            if who:
                self.found()
            elif self._profile is not None:           # not because of "sign out": that lets go of it first
                QTimer.singleShot(LOST, self, lambda: self.lost() if not self.signed_in and self._profile is not None else None)
            self.who = who or ""
            self.own.storage.save("account.json", {"who": self.who})
            self.stocked.emit()

    def _said(self, said: dict) -> None:
        if "hello" in said:
            self._there.set()
            # Some go to another page by loading it anew, and what was asked for on the way there is forgotten with the old one.
            for what in [w for _e, _a, w in self._waiting.values()] + [w for when, w in self._told.values() if time.monotonic() - when < OPENS]:
                self._run(what)
        elif "did" in said:
            self._told.pop(said["did"], None)
        elif "who" in said:
            self._is(str(said["who"] or ""))
        elif "beat" in said:
            self._got_on(float(said["beat"] or 0))
        elif "now" in said:
            self._playing(said["now"] or {})
        elif "id" in said and said["id"] in self._waiting:
            event, answer, _what = self._waiting.pop(said["id"])
            answer.append(said)
            event.set()
        elif "trouble" in said:
            self.own.log.info("%s: %s", self.name, str(said["trouble"])[:300])
            if "only for who is signed in" in str(said["trouble"]) and said.get("tell") == "play":
                self._is(None)                    # it was somebody until now, and they have been signed out
                self._ask_to_sign_in()
            if said.get("tell") and said["tell"] != "play":      # that one is looked after
                self.hub.said.emit(tr("music_web_trouble", name=self.name))

    def _playing(self, said: dict) -> None:
        track = self._thing(said["track"]) if said.get("track") else None
        early, advert = time.monotonic() - self._begun < STARTS, bool(said.get("advert"))
        if said.get("broken"):
            self._cannot(str(said["broken"]))
            return
        if track is None and (early or self._wants):
            return                                # it is on its way to what was pressed, or between two songs
        if track is not None and early and not advert and track.id == self._before and (self._song is None or track.id != self._song.id):
            return                                # still the song from before
        if track is not None and not advert:
            self._song = track
            if said.get("liked") is not None:
                self._likes[track.id] = bool(said["liked"])
        if "up" in said:
            self._up = [self._thing(t) for t in said["up"] or []]
        volume, plays, at = said.get("volume"), bool(said.get("playing")) and track is not None, float(said.get("at") or 0)
        loading = bool(said.get("loading")) and (plays or self._wants) or self._wants and not plays and early
        if plays and not self._wants:
            self._want(True)                      # it was begun on the page, or by the desktop's own keys
        elif not plays and not loading and self._wants:
            self._want(False)                     # it was paused on the page itself, or is over
        self.now = Now(track, plays or loading, at, length=float(said.get("length") or 0), shuffle=said.get("shuffle"), repeat=said.get("repeat"),
                       volume=float(volume) if volume is not None else None, liked=said.get("liked"), of=str(said.get("of") or ""), seeks=bool(said.get("seeks", True)), skips=bool(said.get("next", True)),
                       returns=bool(said.get("previous", True)), advert=advert, loading=loading, asks=tr("music_still_there") if said.get("asks") else "")
        if plays and not loading:
            if not advert and self._back_to > 3 and at < self._back_to - 3:
                to, self._back_to = self._back_to, 0.0
                self.tell("seek", to=to)
            if at > 0:
                self._begun = -100.0
                self._got_on(at)
        self._used = time.monotonic()
        self.changed.emit()

    def _cannot(self, words: str) -> None:
        """The page says itself that it cannot go on. A new one may; if that one says so as well, it is to be believed."""
        song = self._song.id if self._song is not None else ""
        if not self._wants or self._step >= 3:
            return
        self.own.log.info("%s cannot go on: %s", self.name, words[:200])
        if self._refused == song:
            self._give_up()
        else:
            self._refused = song
            self._load_anew()

    # ── a song that gets stuck ──
    def _want(self, on: bool) -> None:
        self._wants = on
        self._step, self._moved = 0, time.monotonic()
        self._watch.start() if on else self._watch.stop()

    def _got_on(self, at: float) -> None:
        if abs(at - self._last_at) > 0.05:
            self._moved, self._last_at, self._step = time.monotonic(), at, 0

    def _look_after(self) -> None:
        """Once a second while something is to play: does it? The page only speaks up when something is otherwise than it was."""
        if not self._wants or self._window is not None:       # somebody has the page itself in front of them, and can see for themselves
            self._moved = time.monotonic()
            return
        still = time.monotonic() - self._moved
        if still > 2.5 and self.now.length > 0 and self.now.position >= self.now.length - 2.5 and not self.now.advert:
            self._want(False)                                 # there was nothing after it
            self._at_once(playing=False, loading=False)
            return
        if still > 2.5 and not self.now.loading and self.now.track is not None:
            self.now = self.now.but(at=max(0.0, self.now.position - 2.5), loading=True, playing=True)
            self.changed.emit()
        if self._step >= len(STUCK) or still < STUCK[self._step]:
            return
        self._step += 1
        self.own.log.info("%s has not got any further for %.0f seconds", self.name, still)
        if self._step == 1:
            self.tell("resume")
        elif self._step == 2:
            self._play_again()
        elif self._step == 3:
            self._load_anew()
        else:
            self._give_up()

    def _play_again(self) -> None:
        """The same song from where it was."""
        things, of, _shuffle = self._list
        song, at = self._song, self.now.at
        if song is None:
            return
        i = next((i for i, t in enumerate(things) if t.id == song.id), None)
        if i is None:
            things, i, of = [song], 0, None                   # it went on by itself, to something that was never in the list
        self._back_to = at if at > 5 and self.now.seeks and not self.now.advert else self._back_to
        self._send_play(things, i, of, False)

    def _load_anew(self) -> None:
        """The page itself is no good any more. A new one, and the same song in it."""
        now = time.monotonic()
        self._again = [t for t in self._again if now - t < 300]
        if len(self._again) >= AGAIN:
            self._give_up()
            return
        self._again.append(now)
        self.own.log.info("the page of %s is loaded anew", self.name)
        wants, step, moved = self._wants, max(self._step, 3), self._moved
        self._put_away()
        self._open()
        self._play_again()
        self._wants, self._step, self._moved = wants, step, moved
        self.now = self.now.but(loading=True, playing=True)
        self.changed.emit()

    def _give_up(self) -> None:
        self._want(False)
        self._at_once(playing=False, loading=False)
        self.hub.said.emit(tr("music_web_stuck", name=self.name, title=self._song.title if self._song is not None else ""))

    def _fell_over(self, how, code) -> None:
        if self.page is None or self._closed:
            return
        self.own.log.warning("the page of %s fell over (%s, %s)", self.name, getattr(how, "name", how), code)
        if self._wants:
            self._load_anew()
        else:
            self._back_to = self.now.position
            self._put_away()

    # ── telling it, and asking ──
    def _run(self, what: dict) -> None:
        if self.page is not None:
            self.page.runJavaScript(f"window.__playrax && window.__playrax.hear({json.dumps(what)})", 0)

    def tell(self, what: str, **args) -> None:
        """Have something done, as soon as the page is there, and do not wait for it."""
        self._open()
        if self.page is None:
            return
        self._next += 1
        whole = {"tell": what, "n": self._next, "with": args}
        if what == "play" or not self._there.is_set():
            if what == "play":                    # another song was asked for in the meantime
                self._told.clear()
            self._told[self._next] = (time.monotonic(), whole)
        if self._there.is_set():
            self._run(whole)

    def ask(self, what: str, **args):
        """What the page answers. On a worker: it waits."""
        assert QThread.currentThread() != self.thread(), "this would wait for itself"
        on_gui(self._open)
        until = time.monotonic() + OPENS
        while not self._there.wait(0.1):          # a little at a time: Playrax may be closing, and would wait for this
            if self._closed or time.monotonic() > until:
                break
        if not self._there.is_set():
            raise Trouble(tr("music_unreachable", name=self.name))
        event, answer = threading.Event(), []

        def send() -> None:
            self._next += 1
            whole = {"id": self._next, "ask": what, "with": args}
            self._waiting[self._next] = (event, answer, whole)
            self._run(whole)
        on_gui(send)
        event.wait(ANSWERS)
        if not answer or "failed" in answer[0]:
            self.own.log.info("%s did not answer %s: %s", self.name, what, str(answer[0]["failed"])[:300] if answer else "nothing")
            alone = bool(answer) and "only for who is signed in" in str(answer[0]["failed"])
            raise Trouble(tr("music_web_signed" if alone else "music_unreachable", name=self.name))
        return answer[0].get("found")

    def _shelves(self, said) -> list[Shelf]:
        names = {key: tr(f"music_part_{key}") for key in ("songs", "albums", "artists", "playlists", "stations")}
        out = []
        for one in said or []:
            things = [self._thing(t) for t in one.get("things") or [] if t.get("id") and t.get("title")]
            if things:
                more = self._thing(one["more"]) if one.get("more") else None
                out.append(Shelf(names.get(one.get("title"), str(one.get("title") or "")), things, more))
        return out

    # ── what a source is asked ──
    def home(self):
        return self._shelves(self.ask("home"))

    def library(self):
        return self._shelves(self.ask("library")) if self.signed_in or self.needs != "none" else []

    def open(self, thing):
        found = self._shelves(self.ask("open", thing={"id": thing.id, "kind": thing.kind, "title": thing.title, "data": thing.data}))
        for shelf in found:
            for t in shelf.things:
                t.cover = t.cover or (thing.cover if thing.kind == "album" else "")
                if t.data.get("liked") is not None:
                    self._likes[t.id] = bool(t.data["liked"])
        return found

    def search(self, words):
        return self._shelves(self.ask("search", words=words))

    # ── and told ──
    def _ask_to_sign_in(self) -> None:
        self._want(False)
        self._at_once(playing=False, loading=False)
        self.hub.said.emit(tr("music_web_sign_in", name=self.name))
        self.show()

    def play(self, things, at=0, of=None, *, shuffle=False):
        if not self.plays_alone and not self.signed_in:
            self._ask_to_sign_in()
            return
        self._list, self._back_to, self._last_at, self._refused = (list(things), of, shuffle), 0.0, -1.0, ""
        self._before = self._song.id if self._song is not None else ""
        self._song = things[min(at, len(things) - 1)] if things else None
        self._send_play(things, at, of, shuffle)
        self._begun = time.monotonic()
        self._want(True)
        if self._song is not None:
            first = self._song
            self.now = Now(first, True, 0.0, length=first.seconds, volume=self.now.volume, of=of.title if of is not None else "", loading=True, liked=self._likes.get(first.id))
            self.changed.emit()                   # it takes a moment, and what was pressed is to be seen at once

    def _send_play(self, things, at, of, shuffle) -> None:
        some = things[max(0, at - 5):at + 60]     # an address is not to be as long as a library
        self.tell("play", things=[{"id": t.id, "kind": t.kind, "title": t.title, "data": t.data} for t in some], at=min(at, 5) if at >= 5 else at, index=at,
                  of={"id": of.id, "kind": of.kind, "title": of.title, "data": of.data} if of is not None else None, shuffle=shuffle)

    def dismiss(self) -> None:
        self.shut()                               # and the page goes with it, which was only there to play

    def pause(self):
        self._want(False)
        self.tell("pause")
        self._at_once(playing=False, loading=False)

    def resume(self):
        if self.now.track is None:
            return
        self._want(True)
        if self.page is None:                     # it was closed because nobody had wanted anything for so long
            at = self._back_to or self.now.at
            self._play_again()
            self._back_to, self._begun = at, time.monotonic()
        else:
            self.tell("resume")
        self._at_once(playing=True, loading=True, asks="")

    def next(self):
        self._skipped()
        self.tell("next")

    def previous(self):
        self._skipped()
        self.tell("previous")

    def _skipped(self) -> None:
        self._back_to = 0.0
        if not self.now.advert:
            self._want(True)
            self._at_once(playing=True, loading=True)

    def seek(self, seconds):
        self.tell("seek", to=seconds)
        self._last_at = -1.0
        self._at_once(at=seconds)

    def set_volume(self, loud):
        self.tell("volume", to=loud)
        self._at_once(volume=loud)

    def set_shuffle(self, on):
        self.tell("shuffle", on=on)
        self._at_once(shuffle=on)

    def set_repeat(self, how):
        self.tell("repeat", how=how)
        self._at_once(repeat=how)

    def _at_once(self, **changes) -> None:
        """Shown before the page has said that it is so."""
        self.now = self.now.but(**changes)
        self.changed.emit()

    def can_like(self, thing):
        return self.signed_in and thing.kind == "track"

    def liked(self, thing):
        return self._likes.get(thing.id)

    def like(self, thing, on):
        self._likes[thing.id] = on
        self.tell("like", id=thing.id, on=on, data=thing.data)

    def enqueue(self, thing):
        if self.now.track is None:
            return False
        self.tell("enqueue", id=thing.id, data=thing.data)
        return True

    def upcoming(self):
        return list(self._up)

    def jump(self, i):
        self._skipped()
        self.tell("jump", i=i)


class WebExtension(Extension):
    """What an extension with one such service in it is. It only has to say which: :attr:`source`."""

    source: type[Web] = Web

    def activate(self) -> None:
        from .. import add
        self._make = lambda hub: self.source(hub, self.api)
        self.api.ui.settings_page(self.source.name, self._settings, icon=self.api.ui.mark(self.source.letter, self.source.colour), id=self.source.id)
        self.shown = add(self._make)

    def deactivate(self) -> None:
        from .. import remove
        remove(self.source.id, self._make)

    def _settings(self, parent):
        from .. import source
        return source(self.source.id).settings(parent)


__all__ = ["Web", "WebExtension", "prepare", "widevine"]
