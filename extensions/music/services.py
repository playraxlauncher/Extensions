"""The services there are extensions for, for whoever has not got them yet. Each is an extension of its own, and Playrax's store has them."""

from __future__ import annotations

from dataclasses import dataclass

from playrax.api import tr


@dataclass(frozen=True)
class Service:
    ext_id: str                                   # the extension
    id: str                                       # the source it brings along
    name: str
    letter: str
    colour: str

    @property
    def mark(self) -> str:
        return self.letter

    @property
    def about(self) -> str:
        return tr(f"music_about_{self.id}")


SERVICES = (Service("spotify", "spotify", "Spotify", "S", "#1a9e4b"), Service("youtube_music", "youtube", "YouTube Music", "YT", "#d92626"), Service("soundcloud", "soundcloud", "SoundCloud", "SC", "#e8590c"),
            Service("deezer", "deezer", "Deezer", "D", "#8b3ff0"), Service("tidal", "tidal", "Tidal", "T", "#3f8f9e"), Service("apple_music", "apple", "Apple Music", "A", "#e0325a"),
            Service("amazon_music", "amazon", "Amazon Music", "AM", "#1586a8"), Service("listen_moe", "listen_moe", "LISTEN.moe", "LM", "#e0245e"), Service("navidrome", "navidrome", "Navidrome", "N", "#2f7fd6"), Service("jellyfin", "jellyfin", "Jellyfin", "J", "#8d4fc0"))

__all__ = ["SERVICES", "Service"]
