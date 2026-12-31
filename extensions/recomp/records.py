"""The library RecompLauncher's code keeps on disk.

Read only, so that Playrax can list what is installed without the engine
running. Everything that changes it is done by their code.
"""

from __future__ import annotations

import json
import os
from pathlib import Path


def data_dir() -> Path:
    """Where their code keeps its things on Linux: the same place their own launcher would."""
    home = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(home) / "com.recomplauncher.app"


class Records:
    def __init__(self, folder: Path | None = None):
        self.folder = Path(folder) if folder else data_dir()
        self._stamp: tuple = ()
        self._said: dict = {}

    def library(self) -> dict:
        """``library.json``, read again only when it has changed."""
        path = self.folder / "library.json"
        try:
            stat = path.stat()
            stamp = (stat.st_mtime_ns, stat.st_size)
            if stamp != self._stamp:
                said = json.loads(path.read_text(encoding="utf-8"))
                self._said, self._stamp = said if isinstance(said, dict) else {}, stamp
        except (OSError, ValueError):
            pass                                            # half written this moment, or not there
        return self._said

    def installed(self) -> dict[str, dict]:
        said = self.library().get("installed")
        return {str(k): v for k, v in said.items() if isinstance(v, dict)} if isinstance(said, dict) else {}

    def settings(self) -> dict:
        said = self.library().get("settings")
        return said if isinstance(said, dict) else {}

    def entry(self, game_id: str) -> dict:
        return self.installed().get(game_id) or {}

    def there(self, game_id: str) -> bool:
        path = self.entry(game_id).get("path")
        return bool(path) and Path(path).exists()
