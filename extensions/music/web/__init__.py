"""Music services that have a player on their website: that player is what plays here, out of sight.

It is the service's own page with the service's own player, signed in to by
whoever has an account there, with whatever comes with that account: adverts
where it is free, and only a taste of every song where it is not paid for.
Nothing is taken out of a page or saved from it. A script beside each source
(:file:`*.js`) says what is on the page and presses its buttons.

A page is only opened once something is wanted of it, and is closed again when
nothing was for a while.
"""

from __future__ import annotations

import glob
import json
import logging
import os
import secrets
import threading
import time
from pathlib import Path

from PySide6.QtCore import QLocale, Qt, QThread, QTimer, QUrl

from playrax.api import on_gui, tr

from ..engine import silent
from ..model import Now, Shelf, Thing
from ..source import Source, Trouble

log = logging.getLogger("playrax.ext.music.web")

HERE = Path(__file__).parent
#: How long a page may take to be there, and to answer, in seconds.
OPENS, ANSWERS = 40.0, 25.0
#: How long it may take from being told to play until something does, in seconds.
STARTS = 15.0
#: How long one that plays nothing and is asked nothing is kept open, in minutes.
IDLE = 12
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
    colour = ""
    #: What somebody needs for it: "none" for nothing at all, "free" for an account that costs nothing, "paid" for a subscription.
    needs = "none"
    #: Whether its songs are protected, so that the browser needs the part that can play those.
    protected = False
    icon = "music"
    searched = True

    def __init__(self, hub):
        super().__init__(hub)
        self.about = tr(f"music_{self.id}_about")
        self.page = self.view = None
        self.who = ""                             # who is signed in, as the page says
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

    # ── how it stands ──
    @property
    def on(self) -> bool:
        return bool(self.api.config.get(f"web_{self.id}"))

    @property
    def ready(self) -> bool:
        return self.on

    @property
    def waiting(self) -> str:
        if self.protected and not widevine():
            return f"{self.about} {tr('music_web_protected')}"
        return self.about

    @property
    def state(self):
        if self.on and self.needs != "none" and not self.who:
            return tr("music_signed_out"), False
        return super().state

    def ways(self):
        if not self.on:
            return [(tr("music_turn_on"), "power", self.switch_on)]
        known = tr("music_signed_in", user=self.who) if self.who else tr("music_sign_in")
        return [(known, "user", self.show), (tr("music_turn_off"), "close", self.switch_off)]

    def switch_on(self) -> None:
        self.api.config.set(f"web_{self.id}", True)
        self.stocked.emit()
        self.hub.changed.emit()
        if self.needs != "none":
            self.show()                           # there is nothing to be had without an account

    def switch_off(self) -> None:
        self.api.config.set(f"web_{self.id}", False)
        self.shut()
        self.stocked.emit()

    # ── its page ──
    def _open(self) -> None:
        """Have the page there. On the interface thread."""
        self._used = time.monotonic()
        if self.page is not None or not self.on or self._closed:
            return
        from PySide6.QtWebEngineCore import QWebEngineProfile, QWebEngineScript, QWebEngineSettings
        from PySide6.QtWebEngineWidgets import QWebEngineView
        from PySide6.QtWidgets import QApplication
        folder = self.api.storage.path("web", self.id, "x").parent
        folder.mkdir(parents=True, exist_ok=True)
        folder.chmod(0o700)                       # whoever is signed in is signed in by what is in there
        if self._profile is None:
            made = self._profile = QWebEngineProfile(f"playrax-music-{self.id}", QApplication.instance())
            made.setPersistentStoragePath(str(folder))
            made.setCachePath(str(self.api.storage.cache_dir / "web" / self.id))
            made.setHttpCacheMaximumSize(150 * 1024 * 1024)
            made.setPersistentCookiesPolicy(QWebEngineProfile.PersistentCookiesPolicy.ForcePersistentCookies)
            made.setHttpUserAgent(" ".join(p for p in made.httpUserAgent().split(" ") if not p.startswith("QtWebEngine")))
            here = QLocale.system().name().replace("_", "-")
            made.setHttpAcceptLanguage(",".join(dict.fromkeys([here, "en;q=0.8"])))
            script = QWebEngineScript()
            script.setName("playrax")
            words = (HERE / "common.js").read_text(encoding="utf-8").replace("/*KEY*/", self._key) + "\n" + (HERE / f"{self.id}.js").read_text(encoding="utf-8")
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
        self.page.renderProcessTerminated.connect(lambda *_: QTimer.singleShot(0, self.shut))
        self.page.load(QUrl(self.site))
        self._idle.start()

    def shut(self) -> None:
        """Close the page. Whoever is signed in stays so."""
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
        self._up = []
        if self.now.track is not None:
            self.now = Now()
            self.changed.emit()

    def close(self) -> None:
        self._closed = True
        self.shut()
        profile, self._profile = self._profile, None
        if profile is not None:
            profile.deleteLater()

    def _rest(self) -> None:
        if not self.now.playing and self._window is None and time.monotonic() - self._used > IDLE * 60:
            self.shut()

    def show(self) -> None:
        """Show the page itself: to sign in, or for whatever only it has."""
        from .window import Window
        self._open()
        if self.page is None or self._window is not None:
            return
        if self._window is None:
            self._window = Window(self.page, self.name, self._hidden, view=self.view, note=tr("music_web_note", name=self.name))
        self._window.open()                       # over Playrax's own window, or as a page in console mode

    def _hidden(self) -> None:
        self._window = None
        self.tell("look")                         # somebody may be signed in now who was not before
        self.stocked.emit()

    # ── what the script says ──
    def _thing(self, said: dict) -> Thing:
        return Thing.unpack({**said, "source": self.id})

    def _said(self, said: dict) -> None:
        if "hello" in said:
            self._there.set()
            # Some go to another page by loading it anew, and what was asked for on the way there is forgotten with the old one.
            for what in [w for _e, _a, w in self._waiting.values()] + [w for when, w in self._told.values() if time.monotonic() - when < OPENS]:
                self._run(what)
        elif "did" in said:
            self._told.pop(said["did"], None)
        elif "who" in said:
            if said["who"] != self.who:
                self.who = str(said["who"] or "")
                self.stocked.emit()
        elif "now" in said:
            self._playing(said["now"] or {})
        elif "id" in said and said["id"] in self._waiting:
            event, answer, _what = self._waiting.pop(said["id"])
            answer.append(said)
            event.set()
        elif "trouble" in said:
            self.api.log.info("%s: %s", self.name, str(said["trouble"])[:300])
            if said.get("tell"):
                self.hub.said.emit(tr("music_web_trouble", name=self.name))

    def _playing(self, said: dict) -> None:
        track = self._thing(said["track"]) if said.get("track") else None
        if track is None and time.monotonic() - self._begun < STARTS:
            return                                # it is still on its way to what was pressed
        if track is not None and said.get("liked") is not None:
            self._likes[track.id] = bool(said["liked"])
        if "up" in said:
            self._up = [self._thing(t) for t in said["up"] or []]
        volume = said.get("volume")
        self.now = Now(track, bool(said.get("playing")) and track is not None, float(said.get("at") or 0), length=float(said.get("length") or 0), shuffle=said.get("shuffle"), repeat=said.get("repeat"),
                       volume=float(volume) if volume is not None else None, liked=said.get("liked"), of=str(said.get("of") or ""), seeks=bool(said.get("seeks", True)), skips=bool(said.get("next", True)),
                       returns=bool(said.get("previous", True)), advert=bool(said.get("advert")))
        self._used = time.monotonic()
        self.changed.emit()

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
            if self._closed or not self.on or time.monotonic() > until:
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
            self.api.log.info("%s did not answer %s: %s", self.name, what, str(answer[0]["failed"])[:300] if answer else "nothing")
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
        return self._shelves(self.ask("library")) if self.who or self.needs != "none" else []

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
    def play(self, things, at=0, of=None, *, shuffle=False):
        some = things[max(0, at - 5):at + 60]     # an address is not to be as long as a library
        self.tell("play", things=[{"id": t.id, "kind": t.kind, "title": t.title, "data": t.data} for t in some], at=min(at, 5) if at >= 5 else at, index=at,
                  of={"id": of.id, "kind": of.kind, "title": of.title, "data": of.data} if of is not None else None, shuffle=shuffle)
        self._begun = time.monotonic()
        if things:
            self.now = Now(things[min(at, len(things) - 1)], False, 0.0, length=things[min(at, len(things) - 1)].seconds, volume=self.now.volume, of=of.title if of is not None else "")
            self.changed.emit()                   # it takes a moment, and what was pressed is to be seen at once

    def pause(self):
        self.tell("pause")
        self._at_once(playing=False)

    def resume(self):
        self.tell("resume")

    def next(self):
        self.tell("next")

    def previous(self):
        self.tell("previous")

    def seek(self, seconds):
        self.tell("seek", to=seconds)
        self._at_once(at=seconds)

    def set_volume(self, loud):
        self.tell("volume", to=loud)
        self._at_once(volume=loud)

    def set_shuffle(self, on):
        self.tell("shuffle", on=on)

    def set_repeat(self, how):
        self.tell("repeat", how=how)

    def _at_once(self, **changes) -> None:
        """Shown before the page has said that it is so."""
        self.now = self.now.but(**changes)
        self.changed.emit()

    def can_like(self, thing):
        return bool(self.who) and thing.kind == "track"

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
        self.tell("jump", i=i)


class YouTubeMusic(Web):
    id, name, order, colour = "youtube", "YouTube Music", 30, "#d92626"
    site = "https://music.youtube.com/"


class SoundCloud(Web):
    id, name, order, colour = "soundcloud", "SoundCloud", 32, "#e8590c"
    site = "https://soundcloud.com/discover"
    needs = "free"


class Deezer(Web):
    id, name, order, colour = "deezer", "Deezer", 34, "#8b3ff0"
    site = "https://www.deezer.com/en/channels/explore/"
    needs = "free"


class Tidal(Web):
    id, name, order, colour = "tidal", "Tidal", 36, "#3b4252"
    site = "https://tidal.com/view/pages/explore"
    needs, protected = "paid", True


class AppleMusic(Web):
    id, name, order, colour = "apple", "Apple Music", 38, "#e0325a"
    site = "https://music.apple.com/us/new"
    needs, protected = "paid", True


class AmazonMusic(Web):
    id, name, order, colour = "amazon", "Amazon Music", 40, "#1586a8"
    site = "https://music.amazon.com/"
    needs, protected = "free", True


SERVICES = (YouTubeMusic, SoundCloud, Deezer, Tidal, AppleMusic, AmazonMusic)

__all__ = ["SERVICES", "Web", "prepare", "widevine"]
