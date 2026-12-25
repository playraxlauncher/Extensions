"""Apple Music in Playrax: its own page plays, out of sight, and :file:`apple.js` knows its way about there. The rest is in Music."""

from __future__ import annotations

from pathlib import Path

from playrax.api import require, tr

music = require("music")


class AppleMusic(music.Web):
    id, name, order, letter, colour = "apple", "Apple Music", 38, "A", "#e0325a"
    site = "https://music.apple.com/us/new"
    script = Path(__file__).parent / "apple.js"
    needs, protected = "paid", True

    @property
    def about(self) -> str:
        return tr("apple_about")


class AppleMusicExtension(music.WebExtension):
    source = AppleMusic


__all__ = ["AppleMusic", "AppleMusicExtension"]
