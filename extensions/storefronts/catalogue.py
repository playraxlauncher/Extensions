"""What a shop has, for console mode: rows of games to look through with a controller.

A website is made for a mouse. Most stores also say what they have in a way a
program can read, without an account and without a key, and a store that does
has a :class:`Catalogue`. Buying stays on the store's own page, always.

Everything here but :meth:`Catalogue.game` runs off the interface thread.
"""

from __future__ import annotations

import re
import threading
import time
from html import unescape
from urllib.parse import quote_plus

import requests
from PySide6.QtCore import QLocale

from playrax.api import tr
from playrax.api.run import UA

#: How long an answer is believed. Prices change by the day, and a row that was just looked at does not.
FRESH = 15 * 60


def country() -> str:
    """Whose prices to ask for, as in ``DE``."""
    code = QLocale.territoryToCode(QLocale.system().territory())
    return code if len(code) == 2 and code.isalpha() else "US"


def currency() -> str:
    code = QLocale.system().currencySymbol(QLocale.CurrencySymbolFormat.CurrencyIsoCode)
    return code if len(code) == 3 and code.isalpha() else "USD"


def words_of(text: str) -> str:
    """What a piece of a web page says, in plain words."""
    text = re.sub(r"(?is)<(script|style|video|iframe)\b.*?</\1>", " ", str(text or ""))
    text = re.sub(r"(?i)<br\s*/?>|</p>|</li>|</h\d>|</div>", "\n", text)
    text = unescape(re.sub(r"<[^>]+>", " ", text)).replace("\xa0", " ")
    lines = [" ".join(line.split()) for line in text.split("\n")]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def day(stamp: float) -> str:
    """A day as somebody here writes it."""
    from PySide6.QtCore import QDateTime
    return QLocale.system().toString(QDateTime.fromSecsSinceEpoch(int(stamp)).date(), QLocale.FormatType.ShortFormat)


class Catalogue:
    """Derive from this, and fill in :meth:`shelves` and whatever else the store can say."""

    def __init__(self, store):
        self.store = store
        self._kept: dict[tuple, tuple[float, object]] = {}
        self._lock = threading.Lock()

    # ── for the store ──
    def shelves(self) -> list:
        raise NotImplementedError

    def details(self, offer):
        return offer

    #: ``find(words)`` as well, for a store that can be searched. For one that cannot, its own page is shown.

    # ── the same for all of them ──
    def search_page(self, words: str) -> str:
        """The page of the shop with what was looked for."""
        return self.store.shop_search.replace("{}", quote_plus(words)) if self.store.shop_search else ""

    def game(self, offer):
        """The game in the library that an offer is, if somebody has it."""
        known = self.store.shop_game(offer.address) if offer.address else None
        return self.store.api.games.find(known.id) if known is not None else None

    def ask(self, address: str, *, text: bool = False, **params):
        """What a store answers, as it was a moment ago if it has just been asked."""
        key = (address, *sorted((k, str(v)) for k, v in params.items()))
        with self._lock:
            at, kept = self._kept.get(key, (0.0, None))
        if kept is not None and time.monotonic() - at < FRESH:
            return kept
        answer = requests.get(address, params=params, headers=UA, timeout=20)
        answer.raise_for_status()
        found = answer.text if text else answer.json()
        with self._lock:
            self._kept[key] = (time.monotonic(), found)
            for old in sorted(self._kept, key=lambda k: self._kept[k][0])[:-60]:
                del self._kept[old]
        return found


def price_of(shown: str, amount: float | None = None) -> str:
    """A price as the store writes it, and in a word for what costs nothing."""
    if amount == 0 or not amount and re.sub(r"[^\d]", "", shown or "0").strip("0") == "" and shown:
        return tr("shop_free")
    return shown or ""


__all__ = ["Catalogue", "country", "currency", "day", "price_of", "words_of"]
