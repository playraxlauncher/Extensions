"""SoundCloud in Playrax: its own page plays, out of sight, and :file:`soundcloud.js` knows its way about there. The rest is in Music."""

from __future__ import annotations

from pathlib import Path

from playrax.api import require, tr

music = require("music")


class SoundCloud(music.Web):
    id, name, order, letter, colour = "soundcloud", "SoundCloud", 32, "SC", "#e8590c"
    site = "https://soundcloud.com/discover"
    script = Path(__file__).parent / "soundcloud.js"
    needs, protected = "free", False
    plays_alone = False

    @property
    def about(self) -> str:
        return tr("soundcloud_about")


class SoundCloudExtension(music.WebExtension):
    source = SoundCloud


__all__ = ["SoundCloud", "SoundCloudExtension"]
