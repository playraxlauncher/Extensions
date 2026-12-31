"""Discord on a television and over a game: the same pages for both, painted by Playrax in whatever theme it has."""

from __future__ import annotations

import time
from datetime import datetime

from playrax.api import tr
from playrax.api.types import ConsoleMessage, ConsolePage, ConsoleRow, HomeCard

from .app import NOTHING
from playrax.api import clock as clocks

STATES = {"online": "online", "streaming": "playing", "idle": "away", "dnd": "away"}


def when(stamp: str) -> str:
    """The time something was written, and the day where that is another."""
    try:
        there = datetime.fromisoformat(stamp.replace("Z", "+00:00")).astimezone()
    except ValueError:
        return ""
    return clocks.text(there, "%H:%M" if there.date() == datetime.now().astimezone().date() else "%d.%m. %H:%M")


class Pages:
    def __init__(self, extension):
        self.ext, self.app, self.pictures = extension, extension.app, extension.pictures
        self._going = ("", 0.0)                          # where Discord was sent last, and when

    @property
    def state(self) -> dict:
        return self.app.state if self.app.on else NOTHING

    # ── going somewhere in Discord ──
    def _go(self, key: str, there: bool) -> bool:
        """Have Discord open something, once, because somebody has opened it here. ``True`` when it is there."""
        if there:
            self._going = (key, 0.0)
            return True
        if self._going[0] != key or time.monotonic() - self._going[1] > 12:
            self._going = (key, time.monotonic())
            self.app.do("go", key)
        return False

    # ── the first page ──
    def page(self, _game=None) -> ConsolePage:
        how, name = self.app.how, self.app.name
        if how != "on":
            return ConsolePage(tr("discord_title"), rows=self._before(how, name))
        s = self.state
        tabs = [(tr("discord_chats"), self.chats), (tr("discord_servers"), self.servers)]
        if s["voice"].get("in"):
            tabs.insert(0, (tr("discord_call"), self.call))
        return ConsolePage(tr("discord_title"), note=s["voice"].get("where") or s["voice"].get("me", ""), tabs=tabs)

    def _before(self, how: str, name: str) -> list[ConsoleRow]:
        """What there is to do until Discord is there."""
        words = ConsoleRow(tr(f"discord_is_{how or 'off'}", name=name), hint=tr(f"discord_is_{how or 'off'}_text", name=name), icon="info", dim=True, lines=4)
        if how == "off":
            return [ConsoleRow(tr("discord_start", name=name), run=self.app.start, look="pill", icon="play", strong=True), words]
        if how == "elsewhere":
            return [ConsoleRow(tr("discord_restart", name=name), run=self.app.restart, look="pill", icon="refresh", strong=True), words]
        if how == "login":
            return [ConsoleRow(tr("discord_show", name=name), run=self.show, look="pill", icon="external", strong=True), words]
        return [words]

    def show(self) -> None:
        self.app.show(self.ext.api)

    # ── people and chats ──
    def chats(self) -> list[ConsoleRow]:
        out = [ConsoleRow(d["name"], hint=d.get("note", ""), value=tr("discord_new", count=d["unread"]) if d.get("unread") else "", icon="users" if d.get("many") else "user", picture=self.pictures.of(d.get("picture", "")), round=True,
                          state=STATES.get(d.get("state", ""), ""), dim=d.get("state") == "offline", id=f"dm {d['id']}", lines=1, page=lambda d=d: self.chat(d["key"], d["id"], d["name"], d.get("picture", ""))) for d in self.state["dms"]]
        if not out:                                      # they are only on the page when Discord shows them
            return [ConsoleRow(tr("discord_look_chats"), run=lambda: self.app.do("home"), icon="users")]
        return [*out, ConsoleRow(tr("discord_more"), run=lambda: self.app.do("more", "dms"), icon="chevron_down", id="more")]

    def chat(self, key: str, id: str, title: str, picture: str = "", ask: str = "") -> ConsolePage:
        s = self.state
        there = self._go(key, s["path"].endswith(f"/{id}"))
        rows = self.messages(s["messages"]) if there else [ConsoleRow(tr("discord_opening"), dim=True, icon="clock")]
        if there and not rows:
            rows = [ConsoleRow(tr("discord_nothing_written"), dim=True)]
        if there and rows and s["messages"]:
            rows.insert(0, ConsoleRow(tr("discord_earlier"), run=lambda: self.app.do("earlier"), icon="chevron_up", id="earlier"))
        if there and s.get("typing"):
            rows.append(ConsoleRow(s["typing"], head=True))
        return ConsolePage(title, rows=rows, picture=self.pictures.of(picture), round=True, state="away" if picture else "", ends=there and bool(s["messages"]), write=self.say if there and s["writes"] else None,
                           ask=ask or tr("discord_write_to", name=title))

    def say(self, words: str) -> None:
        self.app.do("say", words.strip())

    def messages(self, some: list[dict]) -> list[ConsoleRow]:
        me, out = self.state["voice"].get("me", ""), []
        for m in some[-40:]:
            words = "\n".join(filter(None, [m["words"], *(f"📎 {f}" for f in m["files"])]))
            answers = f"↪ {m['answered']}: {m['answers']}" if m.get("answers") else ""
            liked = "   ".join(f"{sign} {many}" for sign, many in m.get("liked") or [])
            out.append(ConsoleMessage(m["who"], hint=words, value=when(m["time"]), picture=self.pictures.of(m["picture"]), image=self.pictures.of(m["image"]), small=answers, under=liked, joined=m["joined"] and not answers, strong=bool(me) and m["who"] == me, id=m["id"]))
        if out and out[0].joined:
            out[0].joined = False
        return out

    # ── servers ──
    def servers(self) -> list[ConsoleRow]:
        chats = {d["id"] for d in self.state["dms"]}     # one with news is up there as well
        out = []
        for g in self.state["guilds"]:
            if g["id"] in chats:
                continue
            key = f"guildsnav___{g['id']}"
            row = ConsoleRow(g["name"], value=str(g["mentions"]) if g["mentions"] else "", icon="folder" if g.get("folder") else "globe", picture=self.pictures.of(g.get("picture", "")), look="cover", id=f"guild {g['id']}", hint=tr("discord_unread") if g.get("unread") else "")
            if g.get("folder"):
                row.run = lambda key=key: self.app.do("go", key)
            else:
                row.page = lambda g=g, key=key: self.server(key, g["id"], g["name"], g.get("picture", ""))
            out.append(row)
        return out or [ConsoleRow(tr("discord_no_servers"), dim=True)]

    def server(self, key: str, id: str, title: str, picture: str) -> ConsolePage:
        s = self.state
        there = self._going[0].startswith("channels___") or self._go(key, s["path"].startswith(f"/channels/{id}/"))
        rows = []
        for c in s["channels"] if there else []:
            if c["head"]:
                rows.append(ConsoleRow(c["name"], head=True))
            elif c["voice"]:
                inside = s["voice"].get("at", "").endswith(f"/{c['id']}")
                rows.append(ConsoleRow(c["name"], tr("discord_you_are_in") if inside else ", ".join(p["name"] for p in c["people"]), str(len(c["people"])) if c["people"] else "", "volume", run=None if inside else (lambda c=c: self.app.do("go", f"channels___{c['id']}")),
                                       id=f"voice {c['id']}", lines=2, on=True if inside else None))
            else:
                rows.append(ConsoleRow(c["name"], value=str(c["mentions"]) if c["mentions"] else tr("discord_unread") if c["unread"] else "", icon="list", id=f"text {c['id']}",
                                       page=lambda c=c: self.chat(f"channels___{c['id']}", c["id"], c["name"], ask=tr("discord_write_in", name=c["name"]))))
        if rows:
            rows += [ConsoleRow(tr("discord_more"), run=lambda: self.app.do("more", "channels"), icon="chevron_down", id="more"), ConsoleRow(tr("discord_less"), run=lambda: self.app.do("back", "channels"), icon="chevron_up", id="less")]
        return ConsolePage(title, rows=rows or [ConsoleRow(tr("discord_opening"), dim=True, icon="clock")], picture=self.pictures.of(picture))

    # ── the call ──
    def people(self) -> list[dict]:
        """Who is in the call with somebody, as far as Discord shows it now."""
        s = self.state
        if (s.get("call") or {}).get("people"):
            faces = {d["name"]: d.get("picture", "") for d in s["dms"]}
            return [{"picture": faces.get(p["name"], ""), **p} for p in s["call"]["people"]]
        at = s["voice"].get("at", "").split("/")[-1]
        return next((c["people"] for c in s["channels"] if at and c["id"] == at), [])

    def call(self) -> list[ConsoleRow]:
        v, app = self.state["voice"], self.app
        out = [ConsoleRow(tr("discord_unmute" if v.get("mute") else "discord_mute"), run=lambda: app.do("mute"), look="pill", icon="mic_off" if v.get("mute") else "mic", strong=bool(v.get("mute")), id="mute"),
               ConsoleRow(tr("discord_undeaf" if v.get("deaf") else "discord_deaf"), run=lambda: app.do("deaf"), look="pill", icon="headphones_off" if v.get("deaf") else "headphones", strong=bool(v.get("deaf")), id="deaf"),
               ConsoleRow(tr("discord_leave"), run=lambda: app.do("leave"), look="pill", icon="phone_off", danger=True, id="leave")]
        some = self.people()
        if some:
            out.append(ConsoleRow(tr("discord_in_call"), head=True))
        for p in some:
            live = p.get("live")
            out.append(ConsoleRow(p["name"], run=(lambda p=p: app.do("watch", p["name"])) if live else None, hint=tr("discord_speaking") if p["speaking"] else tr("discord_streams") if live else "", icon="user", picture=self.pictures.of(p.get("picture", "")), round=True,
                                  state="playing" if p["speaking"] else "online", id=f"person {p['name']}", lines=1))
        out.append(ConsoleRow(tr("discord_see_call"), run=lambda: app.do("call"), hint=tr("discord_see_call_text"), icon="eye", id="see"))
        if (self.state.get("call") or {}).get("film"):
            out.append(ConsoleRow(tr("discord_film_there"), hint=tr("discord_film_where"), icon="fullscreen", dim=True))
        return out

    # ── over a game ──
    def card(self, _game=None) -> HomeCard | None:
        if self.app.how == "none":
            return None
        s = self.state
        news = sum(d["unread"] for d in s["dms"]) + sum(g["mentions"] for g in s["guilds"] if g["id"] not in {d["id"] for d in s["dms"]})
        call = bool(s["voice"].get("in"))
        note = s["voice"].get("where", "") if call else tr("discord_new", count=news) if news else ""
        return HomeCard(tr("discord_title"), note=note, value=str(news) if news else "", icon=self.ext.sign, page=self.page, name=tr("discord_title"), playing=call)


__all__ = ["Pages", "when"]
