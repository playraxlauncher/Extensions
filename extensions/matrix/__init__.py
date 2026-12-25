"""Matrix, for Chats: rooms, spaces and people on any server, encrypted from end to end, with calls through Element Call.

The Matrix foundation's own library does the work, in a page out of sight:
see :mod:`.engine`. What is on the screen is painted by Chats.
"""

from __future__ import annotations

from playrax.api import Extension, require, tr

from .account import Matrix

chats = require("chats")


class MatrixExtension(Extension):
    def activate(self) -> None:
        self.api.config.declare([
            {"key": "strict", "type": "bool", "default": False, "title": tr("matrix_set_strict"), "hint": tr("matrix_set_strict_hint")},
            {"key": "shun", "type": "bool", "default": False, "title": tr("matrix_set_shun"), "hint": tr("matrix_set_shun_hint")},
        ])
        self.account = Matrix(self.api)
        chats.add(self.account)
        self.api.protocol.handle("matrix", self._link, description=tr("matrix_links"))

    def deactivate(self) -> None:
        chats.remove(self.account)

    def _link(self, *parts) -> None:
        """``playrax://matrix/#room:server`` opens the room."""
        target = "/".join(str(p) for p in parts).strip("/")
        if target and self.account.on:
            self.account.do("chat" if target.startswith("@") else "join", {"who": target} if target.startswith("@") else {"room": target})


__all__ = ["MatrixExtension"]
