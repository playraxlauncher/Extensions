"""IRC, for Chats: any number of networks, Twitch's chat among them.

:mod:`.wire` is the connection, :mod:`.network` what goes on in one, and
:mod:`.account` makes an account of Chats of all of them.
"""

from __future__ import annotations

from playrax.api import Extension, require, tr

from .account import Irc

chats = require("chats")


class IrcExtension(Extension):
    def activate(self) -> None:
        number = lambda key, values: [[v, tr(f"irc_{key}_{v}")] for v in values]
        self.api.config.declare([
            {"key": "keep", "type": "bool", "default": True, "title": tr("irc_set_keep"), "hint": tr("irc_set_keep_hint")},
            {"key": "keep_days", "type": "choice", "default": 30, "title": tr("irc_set_days"), "options": number("days", (1, 7, 30, 90, 365, 0))},
            {"key": "keep_count", "type": "choice", "default": 2000, "title": tr("irc_set_count"), "options": number("count", (200, 600, 2000, 10000, 0))},
            {"key": "keep_size", "type": "choice", "default": 50, "title": tr("irc_set_size"), "options": number("size", (10, 50, 200, 1000, 0))},
            {"key": "replies", "type": "choice", "default": "quote", "title": tr("irc_set_replies"), "hint": tr("irc_set_replies_hint"), "options": number("replies", ("quote", "name", "plain"))},
            {"key": "events", "type": "bool", "default": False, "title": tr("irc_set_events"), "hint": tr("irc_set_events_hint")},
            {"key": "words", "type": "text", "default": "", "title": tr("irc_set_words"), "hint": tr("irc_set_words_hint")},
        ])
        self.account = Irc(self.api)
        chats.add(self.account)

    def deactivate(self) -> None:
        chats.remove(self.account)
        self.account.history.close()


__all__ = ["IrcExtension"]
