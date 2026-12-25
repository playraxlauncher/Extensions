"""The little pictures there are to pick from, and their names to find them by."""

from __future__ import annotations

import unicodedata
from functools import lru_cache

QUICK = ("👍", "❤️", "😂", "😮", "😢", "🎉")
PARTS = (
    ("smile", "😀😃😄😁😆😅🤣😂🙂🙃🫠😉😊😇🥰😍🤩😘😗😚😙🥲😋😛😜🤪😝🤑🤗🤭🫢🫣🤫🤔🫡🤐🤨😐😑😶🫥😏😒🙄😬🤥😌😔😪🤤😴😷🤒🤕🤢🤮🤧🥵🥶🥴😵🤯🤠🥳🥸😎🤓🧐😕🫤😟🙁😮😯😲😳🥺🥹😦😧😨😰😥😢😭😱😖😣😞😓😩😫🥱😤😡😠🤬😈👿💀💩🤡👹👻👽🤖😺😸😹😻😼😽🙀😿😾"),
    ("user", "👋🤚✋🖖🫱🫲👌🤌🤏✌🤞🫰🤟🤘🤙👈👉👆🖕👇☝🫵👍👎✊👊🤛🤜👏🙌🫶👐🤲🤝🙏✍💅🤳💪🧠👀👁👅👄🫦👶🧒👦👧🧑👨👩🧓👴👵🙍🙎🙅🙆💁🙋🙇🤦🤷👮🕵💂🥷👷🤴👸🦸🦹🧙🧚🧛🧟🏃💃🕺🧗🏄🏊🚴🧘"),
    ("heart", "❤🧡💛💚💙🩵💜🤎🖤🩶🤍💔❣💕💞💓💗💖💘💝💟💯💢💥💫💦💨💣💬💭💤✨⭐🌟🔥🎉🎊✅❌❓❗⚠♻🔴🟠🟡🟢🔵🟣⚫⚪"),
    ("cube", "🐶🐱🐭🐹🐰🦊🐻🐼🐨🐯🦁🐮🐷🐸🐵🙈🙉🙊🐔🐧🐦🦆🦅🦉🦇🐺🐴🦄🐝🐛🦋🐌🐞🐢🐍🦎🐙🦑🦐🦀🐡🐠🐟🐬🐳🦈🐊🐅🐘🦒🐂🐑🐐🦌🐕🐈🐓🦃🕊🐇🦝🦔🌵🎄🌲🌳🌴🌱🍀🍁🍄🌹🌻🌸🌍🌙☀⛅🌧❄🌈🌊"),
    ("bag", "🍎🍊🍋🍌🍉🍇🍓🫐🍒🍑🥭🍍🥥🥝🍅🥑🥦🌶🌽🥕🥔🥐🍞🧀🥚🍳🥓🥩🍗🌭🍔🍟🍕🥪🌮🌯🥗🍝🍜🍲🍣🍤🍙🍚🍦🍰🎂🧁🍫🍬🍭🍩🍪🍿☕🍵🥤🧋🍺🍻🥂🍷🥃🍸"),
    ("gamepad", "🎮🕹🎲🧩♟🎯🎳🎰🃏🏆🥇🥈🥉🏅⚽🏀🏈⚾🎾🏐🎱🏓🏸🥊🎿🛹🎣🎤🎧🎵🎶🎸🥁🎹🎬🎨🎭🎫🎁🎈🚗🏎🚓🚑🚒🚜🏍🚲✈🚀🛸🚁⛵🚢⚓🗺🏰🗼🏝🏔⛺💻🖥📱⌨🖱💾📷🔋🔌💡🔧🔨⚔🛡🗡🏹🔑🔒📎📌📅📚✏💰💎⏰⌛"),
)


def each(part: str) -> list[str]:
    """The signs of a part. Those that are older than colour are asked for in it."""
    return [c if ord(c) > 0x1F000 or c in "✊✋✅✨❌❓❗⭐⚡⚽⚾⛅⛄⛪⛳⛵⛺☕⏰⌛⚓⚪⚫" else f"{c}\ufe0f" for c in dict(PARTS)[part] if c != "\ufe0f"]


@lru_cache(maxsize=1)
def names() -> list[tuple[str, str]]:
    return [(sign, unicodedata.name(sign[0], "").lower()) for part, _some in PARTS for sign in each(part)]


def find(words: str, most: int = 60) -> list[str]:
    wanted = words.lower().replace("_", " ").split()
    some = [(sign, name) for sign, name in names() if all(w in name for w in wanted)]
    return [sign for sign, _n in sorted(some, key=lambda s: (not any(s[1].startswith(w) or f" {w} " in f" {s[1]} " for w in wanted), len(s[1])))[:most]]


__all__ = ["PARTS", "QUICK", "each", "find"]
