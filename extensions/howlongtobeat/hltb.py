"""Talking to HowLongToBeat.

There is no public API, so this is the site's own: the search page asks for a
token and then posts searches with it.

    GET  /api/search/site/init?t=<now>   -> {"token": "..."}
    POST /api/search/site                 with x-auth-token

The token expires, and the site answers 403 when it has — so one retry with a
fresh token is part of the normal path rather than an error.

Both halves are things the website changes when it likes, so "it could not be
asked" (:class:`Unreachable`) is kept apart from "it has no such game" (an
empty list). Only the second is worth remembering: taking the first for the
second is how one start-up without a connection emptied a whole library of its
times for a month. Times are cached hard: a game's length does not change, and
a library of eighty games should be eighty requests once.
"""

from __future__ import annotations

import http.client
import json
import re
import time
import unicodedata
import urllib.error
import urllib.request
from dataclasses import dataclass

BASE = "https://howlongtobeat.com"
#: The site serves a different page to something that does not look like a
#: browser, so this has to look like one. It is not a disguise — the requests
#: are the ones the site's own search box makes.
UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/120.0.0.0 Safari/537.36")
HEADERS = {"User-Agent": UA, "Referer": BASE + "/", "Origin": BASE,
           "Accept": "application/json, text/plain, */*"}
TIMEOUT = 20.0

#: How long a search token is reused before asking for another one.
TOKEN_TTL = 15 * 60

_MARKS = re.compile("[™®©]")
_DRESSING = re.compile(r"\b(definitive|complete|deluxe|enhanced|ultimate|gold|goty|remastered|"
                       r"game of the year|special|standard|digital|edition)\b", re.IGNORECASE)
_PAGE_DATA = re.compile(r'id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.DOTALL)


class Unreachable(Exception):
    """HowLongToBeat could not be asked, which says nothing about the game."""


@dataclass
class Times:
    """How long a game takes, in seconds, as HowLongToBeat has it."""

    game_id: int
    name: str = ""
    main: int = 0
    main_extra: int = 0
    completionist: int = 0
    all_styles: int = 0

    @property
    def url(self) -> str:
        return f"{BASE}/game/{self.game_id}"

    @property
    def any(self) -> bool:
        return bool(self.main or self.main_extra or self.completionist or self.all_styles)

    def to_dict(self) -> dict:
        return {"game_id": self.game_id, "name": self.name, "main": self.main,
                "main_extra": self.main_extra, "completionist": self.completionist,
                "all_styles": self.all_styles}

    @classmethod
    def from_dict(cls, data: dict) -> "Times":
        return cls(game_id=int(data.get("game_id") or 0), name=str(data.get("name") or ""),
                   main=int(data.get("main") or 0), main_extra=int(data.get("main_extra") or 0),
                   completionist=int(data.get("completionist") or 0),
                   all_styles=int(data.get("all_styles") or 0))


def hours(seconds: int) -> str:
    """``"15.8h"``, the way HowLongToBeat writes it.

    One decimal under a hundred hours and none above, because "112.4h" is
    precision nobody asked for and it is wider than the column.
    """
    if not seconds:
        return "—"
    value = seconds / 3600.0
    if value < 1:
        return f"{int(round(seconds / 60))}m"
    return f"{value:.1f}h" if value < 100 else f"{value:.0f}h"


class Client:
    """One connection's worth of state: the token, and when it was got."""

    def __init__(self):
        self._token = ""
        self._got_at = 0.0

    # ── the token ──
    def token(self, *, refresh: bool = False) -> str:
        if not refresh and self._token and time.time() - self._got_at < TOKEN_TTL:
            return self._token
        url = f"{BASE}/api/search/site/init?t={int(time.time() * 1000)}"
        try:
            token = str(json.loads(_ask(urllib.request.Request(url, headers=HEADERS)))["token"])
        except (KeyError, TypeError, ValueError) as exc:
            raise Unreachable("HowLongToBeat did not hand out a search token") from exc
        self._token, self._got_at = token, time.time()
        return token

    # ── searching ──
    def search(self, title: str, *, limit: int = 8) -> list[Times]:
        """Games matching ``title``, best match first; empty when there are none.

        Every word has to be in the name for the site to find it, so a title
        dressed up by a store – "Definitive Edition", a trademark sign – is
        tried plainly when it finds nothing as it stands.
        """
        spoken = _MARKS.sub("", title).strip()
        found = self._search(spoken, limit)
        plain = " ".join(_DRESSING.sub(" ", spoken).split()).strip(" -–—:")
        if not found and plain and plain.lower() != spoken.lower():
            found = self._search(plain, limit)
        return found

    def _search(self, title: str, limit: int) -> list[Times]:
        try:
            body = self._post(title, limit, self.token())
        except PermissionError:
            # The token aged out, which is ordinary rather than wrong.
            try:
                body = self._post(title, limit, self.token(refresh=True))
            except PermissionError as exc:
                raise Unreachable("HowLongToBeat refused the search") from exc
        return [_from_result(item) for item in body if isinstance(item, dict)]

    @staticmethod
    def _post(title: str, limit: int, token: str) -> list:
        payload = {
            "searchType": "games",
            "searchTerms": title.split(),
            "searchPage": 1,
            "size": max(1, limit),
            "useCache": True,
            "searchOptions": {
                "games": {
                    "userId": 0, "platform": "", "sortCategory": "popular",
                    "rangeCategory": "main",
                    "rangeTime": {"min": None, "max": None},
                    "gameplay": {"perspective": "", "flow": "", "genre": "",
                                 "difficulty": ""},
                    "rangeYear": {"min": "", "max": ""}, "modifier": "",
                },
                "users": {"sortCategory": "postcount"},
                "lists": {"sortCategory": "follows"},
                "filter": "", "sort": 0, "randomizer": 0,
            },
        }
        request = urllib.request.Request(
            f"{BASE}/api/search/site", method="POST",
            data=json.dumps(payload).encode("utf-8"),
            headers={**HEADERS, "Content-Type": "application/json", "x-auth-token": token})
        try:
            return json.loads(_ask(request)).get("data") or []
        except (AttributeError, ValueError) as exc:
            raise Unreachable("HowLongToBeat's answer could not be read") from exc

    @staticmethod
    def by_id(game_id: int) -> Times | None:
        """One game by its HowLongToBeat id, for an id somebody typed in.

        The search does not know ids, so this reads the game's own page, which
        carries what it shows as data.
        """
        page = _ask(urllib.request.Request(f"{BASE}/game/{int(game_id)}", headers=HEADERS),
                    missing="")
        found = _PAGE_DATA.search(page)
        if found is None:
            return None
        try:
            games = json.loads(found.group(1))["props"]["pageProps"]["game"]["data"]["game"]
            return _from_result(games[0])
        except (KeyError, IndexError, TypeError, ValueError):
            return None


def _ask(request: urllib.request.Request, *, missing: str | None = None) -> str:
    """What the site answers. 403 is a :class:`PermissionError`; ``missing`` is what a 404 means."""
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            return response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        if exc.code == 403:
            raise PermissionError from exc
        if exc.code == 404 and missing is not None:
            return missing
        raise Unreachable(f"HowLongToBeat answered {exc.code}") from exc
    except (OSError, http.client.HTTPException) as exc:
        raise Unreachable(f"HowLongToBeat could not be reached ({exc})") from exc


def _from_result(item: dict) -> Times:
    def number(key: str) -> int:
        try:
            return max(0, int(item.get(key) or 0))
        except (TypeError, ValueError):
            return 0

    return Times(
        game_id=number("game_id"),
        name=str(item.get("game_name") or "").strip(),
        main=number("comp_main"),
        main_extra=number("comp_plus"),
        completionist=number("comp_100"),
        all_styles=number("comp_all"))


# ── matching a library title to a result ─────────────────────────────────────
_NOISE = re.compile(r"\b(the|a|an|edition|remastered|definitive|goty|game of the year|"
                    r"complete|deluxe|enhanced|hd|vr)\b")
_PUNCT = re.compile(r"[^a-z0-9 ]+")


def normalise(title: str) -> str:
    """A title reduced to what two spellings of it have in common."""
    text = unicodedata.normalize("NFKD", _MARKS.sub("", title)).lower()
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = _NOISE.sub(" ", _PUNCT.sub(" ", text))
    return " ".join(text.split())


def best_match(title: str, results: list[Times]) -> Times | None:
    """The result that is most likely the game, or ``None`` if none is close.

    Returning nothing is a real answer. A library full of games HowLongToBeat
    has never heard of should end up with no times, not with the times of
    whatever happened to be first.
    """
    if not results:
        return None
    wanted = normalise(title)
    if not wanted:
        return None

    exact = [r for r in results if normalise(r.name) == wanted]
    if exact:
        return exact[0]
    # Otherwise the one whose words most overlap, and only if most of them do –
    # and never one with another number in it. "Resident Evil 5" has two words
    # of three in common with "Resident Evil 4" and is not it.
    words = set(wanted.split())
    best, score = None, 0.0
    for result in results:
        other = set(normalise(result.name).split())
        if not other or _numbers(words) != _numbers(other):
            continue
        overlap = len(words & other) / max(len(words), len(other))
        if overlap > score:
            best, score = result, overlap
    return best if score >= 0.6 else None


_ROMAN = {"ii": "2", "iii": "3", "iv": "4", "v": "5", "vi": "6", "vii": "7", "viii": "8",
          "ix": "9", "x": "10", "xi": "11", "xii": "12", "xiii": "13", "xiv": "14", "xv": "15",
          "xvi": "16"}


def _numbers(words: set[str]) -> set[str]:
    """Which one of a series a title says it is: ``{"4"}``. A year is not that."""
    found = {_ROMAN.get(word, word) for word in words}
    return {word for word in found if word.isdigit() and len(word) < 4}
