"""Talking to HowLongToBeat.

There is no public API, so this is the site's own: the search page asks for a
token and then posts searches with it.

    GET  /api/search/site/init?t=<now>   -> {"token": "..."}
    POST /api/search/site                 with x-auth-token

The token expires, and the site answers 403 when it has — so one retry with a
fresh token is part of the normal path rather than an error.

Both halves are things the website changes when it likes. The failure that
matters is therefore "it stopped working", not "it was wrong", so everything
here fails to ``None`` and says so in the log rather than guessing. Times are
cached hard: a game's length does not change, and a library of eighty games
should be eighty requests once, not on every start-up.
"""

from __future__ import annotations

import json
import logging
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

log = logging.getLogger(__name__)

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
        data = self._get(url)
        token = str((data or {}).get("token") or "")
        if token:
            self._token, self._got_at = token, time.time()
        return token

    # ── searching ──
    def search(self, title: str, *, limit: int = 8) -> list[Times]:
        """Games matching ``title``, best match first. Empty on any failure."""
        found = self._search(title, limit=limit, refresh=False)
        if found is None:
            # 403 means the token aged out, which is ordinary rather than wrong.
            found = self._search(title, limit=limit, refresh=True)
        return found or []

    def _search(self, title: str, *, limit: int, refresh: bool) -> list[Times] | None:
        token = self.token(refresh=refresh)
        if not token:
            return None
        payload = {
            "searchType": "games",
            "searchTerms": [t for t in re.split(r"\s+", title.strip()) if t],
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
            with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
                body = json.loads(response.read().decode("utf-8", "replace"))
        except urllib.error.HTTPError as exc:
            if exc.code == 403:
                return None                 # the caller retries with a new token
            log.info("HowLongToBeat said %s for %r", exc.code, title)
            return []
        except (urllib.error.URLError, OSError, ValueError) as exc:
            log.info("HowLongToBeat could not be reached: %s", exc)
            return []
        return [_from_result(item) for item in (body.get("data") or [])
                if isinstance(item, dict)]

    def by_id(self, game_id: int) -> Times | None:
        """One game by its HowLongToBeat id, for an id the user typed in.

        There is no lookup-by-id endpoint, so this searches for the id and
        keeps the result that actually has it — which works because the site
        indexes the number.
        """
        for found in self.search(str(game_id), limit=20):
            if found.game_id == int(game_id):
                return found
        return None

    # ── plumbing ──
    @staticmethod
    def _get(url: str) -> dict | None:
        request = urllib.request.Request(url, headers=HEADERS)
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
                return json.loads(response.read().decode("utf-8", "replace"))
        except (urllib.error.URLError, OSError, ValueError) as exc:
            log.info("HowLongToBeat could not be reached: %s", exc)
            return None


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
    text = _PUNCT.sub(" ", title.lower())
    text = text.replace("™", " ").replace("®", " ")
    text = _NOISE.sub(" ", text)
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
    # Otherwise the one whose words most overlap, and only if most of them do.
    words = set(wanted.split())
    best, score = None, 0.0
    for result in results:
        other = set(normalise(result.name).split())
        if not other:
            continue
        overlap = len(words & other) / max(len(words), len(other))
        if overlap > score:
            best, score = result, overlap
    return best if score >= 0.6 else None
