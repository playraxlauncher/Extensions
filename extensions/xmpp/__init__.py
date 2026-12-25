"""XMPP, for Chats: contacts and rooms on any server, also called Jabber.

:mod:`.stream` is the connection, :mod:`.client` what goes on in it, and
:mod:`.account` makes an account of Chats of that.
"""

from __future__ import annotations

from playrax.api import Extension, require

from .account import Xmpp

chats = require("chats")


class XmppExtension(Extension):
    def activate(self) -> None:
        self.account = Xmpp(self.api)
        chats.add(self.account)

    def deactivate(self) -> None:
        chats.remove(self.account)


__all__ = ["XmppExtension"]
