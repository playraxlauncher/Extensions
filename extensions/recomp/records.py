"""What RecompLauncher keeps on disk: what is installed, and its copy of the catalogue.

Read only, and only so that Playrax's library can list the games without the
launcher running. Everything that changes them is done by the launcher.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path


def data_dir() -> Path:
    """Where their launcher keeps its things on Linux."""
    home = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(home) / "com.recomplauncher.app"


class Records:
    def __init__(self, folder: Path | None = None):
        self.folder = Path(folder) if folder else data_dir()
        self._read: dict[str, tuple[int, object]] = {}

    def _json(self, name: str, make):
        """``make`` of what is in that file, worked out again only when the file has changed."""
        path = self.folder / name
        try:
            stamp = path.stat().st_mtime_ns
            if self._read.get(name, (None,))[0] != stamp:
                self._read[name] = (stamp, make(json.loads(path.read_text(encoding="utf-8"))))
        except (OSError, ValueError, TypeError, AttributeError):
            return self._read.get(name, (0, make({})))[1]    # half written this moment, or not there
        return self._read[name][1]

    def installed(self) -> dict[str, dict]:
        def games(said):
            return {str(k): v for k, v in (said.get("installed") or {}).items() if isinstance(v, dict)}
        return self._json("library.json", games)

    def settings(self) -> dict:
        """Their settings, as their launcher last saved them."""
        try:
            return dict(json.loads((self.folder / "library.json").read_text(encoding="utf-8")).get("settings") or {})
        except (OSError, ValueError, TypeError, AttributeError):
            return {}

    def there(self, game_id: str) -> bool:
        entry = self.installed().get(game_id)
        return bool(entry) and bool(entry.get("path")) and Path(entry["path"]).exists()

    def catalogue(self) -> dict[str, dict]:
        def apps(said):
            found = said.get("apps") or (said.get("data") or {}).get("apps") or []
            return {str(a["id"]): a for a in found if isinstance(a, dict) and a.get("id")}
        return self._json("cache/pc-catalog.json", apps)

    def about(self, game_id: str) -> dict:
        """What is known of a game, for its page in the library."""
        entry = self.installed().get(game_id) or {}
        listed = self.catalogue().get(game_id) or {}
        about = listed.get("about") or {}
        released = str(about.get("released") or "")
        return {
            "name": str(entry.get("name") or listed.get("name") or game_id),
            "description": str(listed.get("description") or about.get("summary") or listed.get("blurb") or ""),
            "genres": tuple(str(g) for g in about.get("genres") or ()),
            "developers": tuple(x for x in (str(listed.get("author") or ""),) if x),
            "publishers": tuple(x for x in (str(about.get("publisher") or ""),) if x),
            "release_year": int(released[:4]) if released[:4].isdigit() else 0,
        }

    def picture(self, game_id: str, kind: str) -> str:
        """The picture their catalogue has for a game."""
        address = str((self.catalogue().get(game_id) or {}).get(kind) or "")
        return address if address.startswith("https://") else ""
