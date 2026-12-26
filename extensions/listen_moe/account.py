"""An account at LISTEN.moe: hearts for songs, and asking for one to be played. Both stations go without it.

Everything is asked the way their own app does it: https://github.com/LISTEN-moe/android-app
The password is sent to them once, to sign in with, and is not kept. What is
kept is the token they give for it, in a file nobody else can read.
"""

from __future__ import annotations

import os

import requests

from playrax.api import require, tr

music = require("music")

ASKED = "https://listen.moe/graphql"
KEPT = "account.json"
SONG = "id title titleRomaji duration artists { name nameRomaji image } albums { name nameRomaji image }"
SIGN_IN = "mutation ($username: String!, $password: String!) { login(username: $username, password: $password) { mfa token } }"
CODE = "mutation ($code: String!) { loginMFA(token: $code) { token } }"
WHO = '{ user(username: "@me") { username displayName } }'
FAVOURITES = f'query ($offset: Int!, $count: Int!, $kpop: Boolean) {{ user(username: "@me") {{ favorites(offset: $offset, count: $count, kpop: $kpop) {{ favorites {{ song {{ {SONG} }} }} }} }} }}'
TURN = "mutation ($id: Int!) { favoriteSong(id: $id) { id } }"
REQUEST = "mutation ($id: Int!, $kpop: Boolean) { requestSong(id: $id, kpop: $kpop) { id } }"
#: As many favourites as are fetched of one station.
MANY = 2500


class SignedOut(music.Trouble):
    """The token does not work any more."""


class Account:
    def __init__(self, api):
        self.api = api
        kept = api.storage.load(KEPT, {})
        self.kept: dict = kept if isinstance(kept, dict) and kept.get("token") else {}
        self._web = requests.Session()
        self._web.headers["User-Agent"] = "Playrax"

    def __bool__(self) -> bool:
        return bool(self.kept)

    @property
    def name(self) -> str:
        return str(self.kept.get("name") or "")

    def keep(self, kept: dict) -> None:
        self.kept = kept
        path = self.api.storage.path(KEPT)
        if kept:
            os.close(os.open(path, os.O_CREAT | os.O_WRONLY, 0o600))         # made for nobody else to read before there is anything in it
            path.chmod(0o600)
        self.api.storage.save(KEPT, kept)

    # ── on a worker ──
    def _ask(self, what: str, token: str | None = None, **about) -> dict:
        token = self.kept.get("token", "") if token is None else token
        try:
            answer = self._web.post(ASKED, json={"query": what, "variables": about}, headers={"Authorization": f"Bearer {token}"} if token else {}, timeout=20)
            said = answer.json()
        except (requests.RequestException, ValueError) as exc:
            self.api.log.info("LISTEN.moe: %s", type(exc).__name__)
            raise music.Trouble(tr("music_unreachable", name="LISTEN.moe")) from None
        wrong = said.get("errors") or [] if isinstance(said, dict) else [{}]
        if any((w.get("extensions") or {}).get("code") == "UNAUTHENTICATED" for w in wrong) and token and token == self.kept.get("token"):
            raise SignedOut(tr("listen_moe_over"))
        if wrong and not any((said.get("data") or {}).values() if isinstance(said, dict) else ()):
            raise music.Trouble(str(wrong[0].get("message") or tr("music_unreachable", name="LISTEN.moe"))[:200])
        return said.get("data") or {}

    def sign_in(self, user: str, password: str) -> tuple[str, dict]:
        """``("in", what is to be kept)``, or ``("code", …)`` when there is one to be entered as well."""
        said = self._ask(SIGN_IN, "", username=user, password=password).get("login") or {}
        if not said.get("token"):
            raise music.Trouble(tr("music_wrong_password"))
        return ("code", {"token": said["token"]}) if said.get("mfa") else ("in", self._who(said["token"], user))

    def code(self, token: str, code: str, user: str) -> dict:
        said = self._ask(CODE, token, code=code).get("loginMFA") or {}
        if not said.get("token"):
            raise music.Trouble(tr("listen_moe_wrong_code"))
        return self._who(said["token"], user)

    def _who(self, token: str, typed: str) -> dict:
        user = self._ask(WHO, token).get("user") or {}
        return {"token": token, "name": str(user.get("displayName") or user.get("username") or typed.partition("@")[0])}

    def check(self) -> None:
        """Whether the token still works. They answer with nobody when it does not."""
        if self and not self._ask(WHO).get("user"):
            raise SignedOut(tr("listen_moe_over"))

    def favourites(self, kpop: bool) -> list[dict]:
        user = self._ask(FAVOURITES, offset=0, count=MANY, kpop=kpop).get("user")
        if user is None:
            raise SignedOut(tr("listen_moe_over"))
        return [f["song"] for f in ((user.get("favorites") or {}).get("favorites") or []) if f and f.get("song")]

    def turn(self, song: int) -> None:
        """A heart is taken away where there is one, and given where there is none: there is only the one switch."""
        self._ask(TURN, id=song)

    def request(self, song: int, kpop: bool) -> None:
        self._ask(REQUEST, id=song, kpop=kpop)


__all__ = ["Account", "SignedOut"]
