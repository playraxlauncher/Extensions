"""Tidal in Playrax: its own page plays, out of sight, and :file:`tidal.js` knows its way about there. The rest is in Music."""

from __future__ import annotations

from pathlib import Path

from playrax.api import require, tr

music = require("music")


class Tidal(music.Web):
    id, name, order, letter, colour = "tidal", "Tidal", 36, "T", "#3f8f9e"
    site = "https://tidal.com/view/pages/explore"
    script = Path(__file__).parent / "tidal.js"
    needs, protected = "paid", True

    @property
    def about(self) -> str:
        return tr("tidal_about")


class TidalExtension(music.WebExtension):
    source = Tidal


__all__ = ["Tidal", "TidalExtension"]
