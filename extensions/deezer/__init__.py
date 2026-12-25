"""Deezer in Playrax: its own page plays, out of sight, and :file:`deezer.js` knows its way about there. The rest is in Music."""

from __future__ import annotations

from pathlib import Path

from playrax.api import require, tr

music = require("music")


class Deezer(music.Web):
    id, name, order, letter, colour = "deezer", "Deezer", 34, "D", "#8b3ff0"
    site = "https://www.deezer.com/en/channels/explore/"
    script = Path(__file__).parent / "deezer.js"
    needs, protected = "paid", False

    @property
    def about(self) -> str:
        return tr("deezer_about")


class DeezerExtension(music.WebExtension):
    source = Deezer


__all__ = ["Deezer", "DeezerExtension"]
