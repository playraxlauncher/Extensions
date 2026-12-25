"""IRC, for Chats: any number of networks, Twitch's chat among them.

:mod:`.wire` is the connection, :mod:`.network` what goes on in one, and
:mod:`.account` makes an account of Chats of all of them.
"""

from __future__ import annotations

from playrax.api import Extension, require

from .account import Irc

chats = require("chats")


class IrcExtension(Extension):
    def activate(self) -> None:
        self.account = Irc(self.api)
        chats.add(self.account)

    def deactivate(self) -> None:
        chats.remove(self.account)


__all__ = ["IrcExtension"]
