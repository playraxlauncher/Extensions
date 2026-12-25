"""Amazon Music in Playrax: its own page plays, out of sight, and :file:`amazon.js` knows its way about there. The rest is in Music."""

from __future__ import annotations

from pathlib import Path

from playrax.api import require, tr

music = require("music")


class AmazonMusic(music.Web):
    id, name, order, letter, colour = "amazon", "Amazon Music", 40, "AM", "#1586a8"
    site = "https://music.amazon.com/"
    script = Path(__file__).parent / "amazon.js"
    needs, protected = "paid", True

    @property
    def about(self) -> str:
        return tr("amazon_about")


class AmazonMusicExtension(music.WebExtension):
    source = AmazonMusic


__all__ = ["AmazonMusic", "AmazonMusicExtension"]
