"""One lasting browser session for a store, used by its shop and its sign-in page alike.

Whoever signs in once is signed in at both. The session is the store's own
cookies in a folder of the store's extension, and signing out leaves that
folder behind for a new one: Qt can empty the cookies of a session, but not
the rest of what a website keeps.
"""

from __future__ import annotations

import logging
import re
import shutil
import time
from pathlib import Path

from PySide6.QtCore import QLocale, QTimer
from PySide6.QtWidgets import QApplication

log = logging.getLogger("playrax.ext.storefronts")


#: How long the cookies have to be left alone before what they say is believed, in milliseconds.
SETTLES = 450
#: How long after its sign has gone somebody still counts as signed in, in seconds. Some websites take it away and give out
#: the next one in the same breath, on the way through two or three other addresses: Steam does so once a day.
RENEWS = 6.0
#: The browser writes its cookies down half a minute after they came. What is noted about them must not be ahead
#: of that: after a crash in between they are gone, and nobody is signed in.
WRITTEN = 35_000
#: Where it is noted which of a store's signs there are.
NOTED = "web_signs"
#: Qt adds its own name to what the browser says it is, and some sign-in pages turn away what they do not know.
_QT_TOKEN = "QtWebEngine"


def plain_agent(agent: str) -> str:
    return " ".join(part for part in agent.split(" ") if not part.startswith(_QT_TOKEN))


def languages(code: str) -> str:
    """What a page is asked to be in: the language Playrax is in, and English where there is no such page."""
    code = code or "en"
    here = QLocale.system().name().replace("_", "-")
    first = here if here.split("-")[0] == code else code
    return ",".join(dict.fromkeys([first, f"{code};q=0.9", "en;q=0.8"])) if code != "en" else ",".join(dict.fromkeys([first, "en;q=0.9"]))


def claim(profile, scheme: str):
    """Have a session take addresses like ``steam://…``, which no page is at.

    Qt drops one nobody has claimed without a word. Claimed, a page is asked
    about it like about any other address, and that is where it is caught.
    """
    from PySide6.QtWebEngineCore import QWebEngineUrlRequestJob, QWebEngineUrlSchemeHandler

    class Nothing(QWebEngineUrlSchemeHandler):
        def requestStarted(self, job):                     # noqa: N802 – Qt
            job.fail(QWebEngineUrlRequestJob.Error.RequestAborted)
    if profile.urlSchemeHandler(scheme.encode()) is not None:
        return None
    handler = Nothing(profile)
    profile.installUrlSchemeHandler(scheme.encode(), handler)
    return handler


def listen(profile, pattern: str, heard):
    """Tell ``heard`` of every request that matches, as ``(address, the page it was made on)``.

    A shop puts a game in somebody's library without going to another page.
    What is looked at is ``POST https://…``: the way it is asked and the
    address, and nothing of what is in it.
    """
    from PySide6.QtWebEngineCore import QWebEngineUrlRequestInterceptor
    wanted = re.compile(pattern)

    class Ears(QWebEngineUrlRequestInterceptor):
        def interceptRequest(self, info):                  # noqa: N802 – Qt
            address = info.requestUrl().toString()
            if wanted.search(f"{bytes(info.requestMethod()).decode('latin-1')} {address}"):
                page = info.firstPartyUrl().toString()
                QTimer.singleShot(0, lambda: heard(address, page))
    ears = Ears(profile)
    profile.setUrlRequestInterceptor(ears)
    return ears


class Session:
    """``profile()`` is Qt's name for it. It is made when it is first wanted, and there is never a second one."""

    def __init__(self, api, *, cookie=None, seed=None, download=None, schemes=(), signs=(), told=None, host=None, claims="", claimed=None):
        self.api = api
        self.cookie = cookie                               # told about every cookie, for a store that is its website
        self.seed = seed                                   # the cookies a new session begins with
        self.download = download                           # given every file a page offers
        self.schemes = tuple(schemes)                      # the addresses of the store's own launcher
        self.signs = frozenset(signs)                      # the cookies only somebody who is signed in has
        self.host = host                                   # asked whose website it is: a sign for another of the store's is none here
        self.claims, self.claimed = claims, claimed        # the requests that put something in somebody's library, and who is told
        self.told = told                                   # told when that has changed, with whether anybody is now
        # Which of them there are, where, and until when (0: until they are taken away). Never what is in them. The
        # browser keeps its cookies from one time to the next and does not say which, so that is noted here.
        self._have: dict[tuple, float] = {}
        self._going: dict[tuple, float] = {}               # those that were taken away just now, and when they are gone for good
        self._note = QTimer()
        self._note.setSingleShot(True)
        self._note.setInterval(WRITTEN)
        self._note.timeout.connect(self._write_down)
        self._was: bool | None = None
        self._tell = QTimer()                              # one is taken away and given again all the time
        self._tell.setSingleShot(True)
        self._tell.setInterval(SETTLES)
        self._tell.timeout.connect(self._settled)
        self._ask_then: list = []
        self._claimed: list = []
        self._profile = None
        self._have = self._noted()                         # for whoever asks before the session is opened
        self._users: list = []                             # what has pages open in it, and has to close them first

    @property
    def folder(self) -> Path:
        return self.api.storage.path("web", "x").parent

    @property
    def _number(self) -> int:
        return int(self.api.config.get("web_session") or 1)

    @property
    def begun(self) -> bool:
        """Whether anybody has been in the shop, or signed in, since the last signing out."""
        return self._profile is not None or (self.folder / str(self._number)).is_dir()

    def profile(self):
        if self._profile is None:
            from PySide6.QtWebEngineCore import QWebEngineProfile, QWebEngineSettings
            new = not self.begun
            here = self.folder / str(self._number)
            here.mkdir(parents=True, exist_ok=True)
            here.chmod(0o700)
            made = QWebEngineProfile(f"playrax-{self.api.id}-{self._number}", QApplication.instance())
            made.setPersistentStoragePath(str(here))
            made.setCachePath(str(self.api.storage.cache_dir / "web"))
            made.setHttpCacheMaximumSize(200 * 1024 * 1024)
            made.setPersistentCookiesPolicy(QWebEngineProfile.PersistentCookiesPolicy.ForcePersistentCookies)
            made.setPersistentPermissionsPolicy(QWebEngineProfile.PersistentPermissionsPolicy.AskEveryTime)
            made.setHttpUserAgent(plain_agent(made.httpUserAgent()))
            made.setHttpAcceptLanguage(languages(self.api.i18n.language))
            settings, on = made.settings(), QWebEngineSettings.WebAttribute
            for what, wanted in ((on.FullScreenSupportEnabled, True), (on.ScrollAnimatorEnabled, True), (on.BackForwardCacheEnabled, True),
                                 (on.ErrorPageEnabled, False), (on.PlaybackRequiresUserGesture, True), (on.NavigateOnDropEnabled, False)):
                settings.setAttribute(what, wanted)
            store = made.cookieStore()
            if self.cookie is not None:
                store.cookieAdded.connect(self._cookie)
            self._claimed = [claim(made, scheme) for scheme in self.schemes]
            if self.signs:
                store.cookieAdded.connect(self._came)
                store.cookieRemoved.connect(self._left)
            self._have = {} if new else self._noted()
            self._going.clear()
            self._was = None
            self._tell.start(0)
            if self.claims and self.claimed is not None:
                self._ears = listen(made, self.claims, self.claimed)
            if self.download is not None:
                made.downloadRequested.connect(self._download)
            if new and self.seed is not None:
                for cookie, origin in self.seed():
                    store.setCookie(cookie, origin)
            self._profile = made
        return self._profile

    def _cookie(self, cookie) -> None:
        self.cookie(cookie)

    # ── whether anybody is signed in to the website ──
    @property
    def signed_in(self) -> bool:
        return self.has(self.signs)

    def has(self, names) -> bool:
        """Whether there is one of these, and it still counts."""
        now, moment = time.time(), time.monotonic()
        return any(where[0] in names and (not until or until > now) and self._ours(where[1]) for where, until in self._have.items()) \
            or any(where[0] in names and until > moment and self._ours(where[1]) for where, until in self._going.items())

    def _ours(self, domain: str) -> bool:
        """Whether the shop itself is given a cookie of this domain. Steam signs in to five websites, one after the other."""
        host, domain = self.host() if self.host is not None else "", domain.lstrip(".")
        return not host or host == domain or host.endswith("." + domain)

    def when_known(self, then) -> None:
        """Call ``then`` once it has been looked up whether anybody is signed in from the last time."""
        self.profile()
        if self._was is None:
            self._ask_then.append(then)
        else:
            then()

    def _came(self, cookie) -> None:
        name = bytes(cookie.name()).decode("latin-1")
        if name in self.signs and bytes(cookie.value()):
            ends = cookie.expirationDate()
            self._going.pop((name, cookie.domain(), cookie.path()), None)
            self._have[name, cookie.domain(), cookie.path()] = float(ends.toSecsSinceEpoch()) if ends.isValid() else 0.0
            self._tell.start(SETTLES)
            if not self._note.isActive():
                self._note.start()

    def _left(self, cookie) -> None:
        where = bytes(cookie.name()).decode("latin-1"), cookie.domain(), cookie.path()
        if self._have.pop(where, None) is not None:
            self._going[where] = time.monotonic() + RENEWS
            self._tell.start(round(RENEWS * 1000) + 50)
            self._note.start(SETTLES)                      # what is on the disk is gone at once, whatever comes after it

    def _noted(self) -> dict[tuple, float]:
        """What was written down about this very session."""
        note = self.api.config.get(NOTED)
        if not isinstance(note, dict) or note.get("session") != self._number:
            return {}
        out = {}
        for one in note.get("have") or []:
            if isinstance(one, list) and len(one) == 4 and one[0] in self.signs and isinstance(one[3], (int, float)):
                out[str(one[0]), str(one[1]), str(one[2])] = float(one[3])
        return out

    def _write_down(self) -> None:
        self._note.stop()
        if self.signs and self._have != self._noted():
            self.api.config.set(NOTED, {"session": self._number, "have": [[*where, until] for where, until in sorted(self._have.items())]})

    def _settled(self) -> None:
        self._going = {where: until for where, until in self._going.items() if until > time.monotonic()}
        now, was = self.signed_in, self._was
        self._was = now
        then, self._ask_then = self._ask_then, []
        for one in then:
            one()
        if self._going:                                    # and looked at again once that is over
            self._tell.start(round((min(self._going.values()) - time.monotonic()) * 1000) + 50)
        if self.told is not None and now != was and (now or was is not None):
            self.told(now)

    def _download(self, wanted) -> None:
        self.download(wanted)

    def used_by(self, close):
        """``close`` shuts whatever pages somebody has open in here. Called before the session goes.

        Returns what to call once there is nobody there any more.
        """
        self._users.append(close)
        return lambda: self._users.remove(close) if close in self._users else None

    def close(self) -> None:
        """Put it away. What is in it stays on the disk for the next time."""
        for close in list(self._users):
            close()
        profile, self._profile = self._profile, None
        if profile is not None:
            self._write_down()                             # and the browser does the same when its session is closed
            profile.deleteLater()

    def forget(self) -> None:
        """Signed out: the next one knows nothing of this one."""
        if not self.begun:
            return
        profile = self._profile
        if profile is not None:
            profile.cookieStore().deleteAllCookies()
        self._have, self._going = {}, {}
        self.close()
        self.api.config.set("web_session", self._number + 1)
        self.api.jobs.run_async(self.tidy, 4.0)

    def tidy(self, wait: float = 0.0) -> None:
        """Delete the sessions that were left behind. Not on the interface thread."""
        time.sleep(wait)                                   # the last pages may still be writing to it
        now = str(self._number)
        for old in self.folder.iterdir():
            if old.is_dir() and not old.is_symlink() and old.name.isdigit() and old.name != now:
                shutil.rmtree(old, ignore_errors=True)


def quiet_page(page, background=None) -> None:
    """What holds for every page of a store: it asks for nothing, and is not white before it is there."""
    page.permissionRequested.connect(lambda wanted: wanted.deny())
    if background is not None:
        page.setBackgroundColor(background)


__all__ = ["Session", "claim", "languages", "listen", "plain_agent", "quiet_page"]
