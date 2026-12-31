"""What is said about a message where it is not somebody's own words, and what is made of the words somebody types."""

from __future__ import annotations

import html as _html
import re
from datetime import date, datetime, timedelta

from playrax.api import tr
from playrax.api import clock as clocks

SIGNS = {"image": "🖼", "video": "🎬", "audio": "🎵", "file": "📎", "sticker": "", "poll": "📊", "place": "📍"}
#: What a line that is nothing but these is written larger for.
_SIGN = re.compile("^(?:[\U0001F000-\U0001FAFF\u2600-\u27BF\u2190-\u21FF\u2300-\u23FF\u2B00-\u2BFF\u3030\u303D\u3297\u3299\u00A9\u00AE\u203C\u2049][\uFE0F\u200D\u20E3\U0001F3FB-\U0001F3FF\U000E0020-\U000E007F]*|\\s){1,12}$")
_LINK = re.compile(r"(?<![\w/\"'>])(https?://[^\s<>\"']+[^\s<>\"'.,;:!?)\]}])")


def many(key: str, count: int) -> str:
    """A text with a number in it. One of something is written another way than two."""
    return tr(f"{key}_one" if count == 1 else key, count=count)


def moment(ms: float) -> datetime:
    return datetime.fromtimestamp(ms / 1000)


def clock(ms: float) -> str:
    return clocks.text(moment(ms))


def when(ms: float) -> str:
    """Short, for a list: the time today, the day before that."""
    if not ms:
        return ""
    then, today = moment(ms), date.today()
    if then.date() == today:
        return clocks.text(then)
    if then.date() == today - timedelta(days=1):
        return tr("chats_yesterday")
    return then.strftime("%a") if today - then.date() < timedelta(days=7) else then.strftime("%d.%m.%y" if then.year != today.year else "%d.%m.")


def day(ms: float) -> str:
    then, today = moment(ms).date(), date.today()
    if then == today:
        return tr("chats_today")
    if then == today - timedelta(days=1):
        return tr("chats_yesterday")
    return then.strftime("%A, %d %B" if then.year == today.year else "%d %B %Y")


def size(count: float) -> str:
    for unit in ("B", "KB", "MB"):
        if count < 1024:
            return f"{count:.0f} {unit}" if unit != "MB" else f"{count:.1f} {unit}"
        count /= 1024
    return f"{count:.1f} GB"


def long(ms: float) -> str:
    seconds = round(ms / 1000)
    return f"{seconds // 60}:{seconds % 60:02d}"


def signs_only(text: str) -> bool:
    return bool(text) and len(text) < 40 and bool(_SIGN.match(text))


def happened(message) -> str:
    """The line for something that was not written, but done."""
    about, who = message.about or {}, message.name
    if message.kind == "call":
        if about.get("old"):
            return tr("chats_call_old", who=who)
        return tr("chats_call_began", who=who)
    what = about.get("what") or ""
    if what == "several":
        return tr("chats_did_several", count=about["count"])
    whom = about.get("name") or about.get("whom") or ""
    said = tr(f"chats_did_{what}", who=who, whom=whom, more=about.get("more") or "")
    if said.startswith("chats_did_"):
        return ""
    return f"{said} ({about['more']})" if what in ("removed", "banned") and about.get("more") else said


def folded(messages: list, opened=()) -> list:
    """The same with many things in a row that nobody has written made into one line, unless that is in ``opened``."""
    out, run = [], []

    def put() -> None:
        if len(run) > 3 and run[0].id not in opened:
            first = run[0]
            out.append(type(first)(id=f"several {first.id}", who="", time=run[-1].time, kind="event", about={"what": "several", "count": len(run), "of": first.id}))
        else:
            out.extend(run)
        run.clear()
    for m in messages:
        if m.kind == "event":
            if happened(m):
                run.append(m)
        else:
            put()
            out.append(m)
    put()
    return out


def locked(message) -> str:
    """Why somebody cannot read something."""
    why = message.why
    kind = {"soon": "soon", "omemo": "omemo", "HISTORICAL_MESSAGE_NO_KEY_BACKUP": "before", "HISTORICAL_MESSAGE_BACKUP_UNCONFIGURED": "prove", "HISTORICAL_MESSAGE_WORKING_BACKUP": "before", "HISTORICAL_MESSAGE_USER_NOT_JOINED": "away",
            "MEGOLM_KEY_WITHHELD_FOR_UNVERIFIED_DEVICE": "withheld", "MEGOLM_KEY_WITHHELD": "withheld", "SENDER_IDENTITY_PREVIOUSLY_VERIFIED": "changed", "UNSIGNED_SENDER_DEVICE": "unsigned", "UNKNOWN_SENDER_DEVICE": "unsigned"}.get(why, "wait")
    return tr(f"chats_locked_{kind}")


def shield(message) -> tuple[str, str]:
    """``(colour, words)`` for what is not right about how something was sent: "red", "grey" or nothing."""
    if not message.shield:
        return "", ""
    if message.shield == "open":
        return "red", tr("chats_shield_open")
    colour, _, why = message.shield.partition(":")
    return colour, tr(f"chats_shield_{why if why in '12345678' and why else '0'}")


def line(message, *, named: bool = False) -> str:
    """A message in one line."""
    if isinstance(message, dict):
        kind, text, name = message.get("kind") or "text", message.get("text") or "", message.get("name") or ""
    else:
        kind, text, name = message.kind, message.text or (message.file or {}).get("name", ""), message.name
    if kind == "hidden" or kind == "locked":
        out = tr("chats_locked")
    elif kind == "deleted":
        out = tr("chats_deleted")
    else:
        out = " ".join(filter(None, [SIGNS.get(kind, ""), " ".join(text.split())]))
    if kind == "emote":
        return f"{name} {out}"
    return f"{name}: {out}" if named and name else out


def linked(text: str) -> str:
    """Plain words as HTML, with what is an address made into a link."""
    out, at = [], 0
    for m in _LINK.finditer(text):
        out += [_html.escape(text[at:m.start()]), f'<a href="{_html.escape(m[1], quote=True)}">{_html.escape(m[1])}</a>']
        at = m.end()
    return "".join([*out, _html.escape(text[at:])]).replace("\n", "<br>")


def formatted(text: str, people: dict[str, str] | None = None, link=None) -> str:
    """The HTML for what somebody has typed with ``**`` and the like, or ``""`` where there is nothing of that in it.

    ``people`` are those named in it, by the name that was typed, and ``link`` makes an address of who that is.
    """
    import markdown2
    made = markdown2.markdown(text, safe_mode="escape", extras={"fenced-code-blocks": None, "highlightjs-lang": None, "strike": None, "cuddled-lists": None, "break-on-newline": None, "tables": None, "code-friendly": None}).strip()
    made = re.sub(r"\|\|(.+?)\|\|", r"<span data-mx-spoiler>\1</span>", made)
    for name, who in sorted((people or {}).items(), key=lambda p: -len(p[0])):
        if link is not None:
            made = made.replace(f"@{_html.escape(name, quote=False)}", f'<a href="{link(who)}">{_html.escape(name)}</a>')
    alone = re.fullmatch(r"<p>((?:(?!<p>).)*)</p>", made, re.S)
    made = alone[1] if alone else made
    return "" if made == _html.escape(text, quote=False).replace("\n", "<br />\n") or made == _html.escape(text, quote=False) else made


__all__ = ["SIGNS", "clock", "day", "folded", "formatted", "happened", "line", "linked", "locked", "long", "many", "moment", "shield", "signs_only", "size", "when"]
