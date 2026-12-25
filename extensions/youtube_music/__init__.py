"""YouTube Music in Playrax: its own page plays, out of sight, and :file:`youtube.js` knows its way about there. The rest is in Music."""

from __future__ import annotations

from pathlib import Path

from playrax.api import require, tr

music = require("music")


class YouTubeMusic(music.Web):
    id, name, order, letter, colour = "youtube", "YouTube Music", 30, "YT", "#d92626"
    site = "https://music.youtube.com/"
    script = Path(__file__).parent / "youtube.js"
    needs, protected = "none", False

    @property
    def about(self) -> str:
        return tr("youtube_about")


class YouTubeMusicExtension(music.WebExtension):
    source = YouTubeMusic


__all__ = ["YouTubeMusic", "YouTubeMusicExtension"]
