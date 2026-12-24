"""What a game is and what it looks like, from GOG's public games database.

It knows a game by the id each store has for it – Steam's, Epic's, GOG's – and
asks for no account and no key.
"""

from __future__ import annotations

import requests

from playrax.api.run import UA

ADDRESS = "https://gamesdb.gog.com/platforms/{store}/external_releases/{id}"
ART = {"cover": "vertical_cover", "hero": "background", "logo": "logo", "icon": "square_icon"}
ENDING = {"cover": "jpg", "hero": "jpg", "logo": "png", "icon": "png"}


def fetch(store: str, release: str) -> dict | None:
    """``{metadata, art, steam_appid, title}``, ``{}`` for a game it does not know, ``None`` when it could not be asked."""
    try:
        answer = requests.get(ADDRESS.format(store=store, id=requests.utils.quote(str(release), safe="")),
                              headers=UA, timeout=20)
        if answer.status_code == 404:
            return {}
        answer.raise_for_status()
        return read(answer.json())
    except (requests.RequestException, ValueError):
        return None


def _names(things) -> list[str]:
    out = []
    for thing in things or []:
        name = thing.get("name")
        name = name.get("*") or name.get("en-US") if isinstance(name, dict) else name
        if name:
            out.append(str(name))
    return out


def read(found: dict) -> dict:
    game = found.get("game") or {}
    summary = game.get("summary") or found.get("summary") or {}
    year = str(game.get("first_release_date") or found.get("first_release_date") or "")[:4]
    metadata = {"description": str(summary.get("*") or summary.get("en-US") or "").strip(),
                "genres": _names(game.get("genres")), "themes": _names(game.get("themes")),
                "game_modes": _names(game.get("game_modes")), "developers": _names(game.get("developers")),
                "publishers": _names(game.get("publishers"))}
    if year.isdigit():
        metadata["release_year"] = int(year)
    art = {}
    for kind, name in ART.items():
        address = (game.get(name) or {}).get("url_format")
        if address:
            art[kind] = address.replace("{formatter}", "").replace("{ext}", ENDING[kind])
    steam = next((str(r.get("external_id")) for r in game.get("releases") or []
                  if r.get("platform_id") == "steam" and str(r.get("external_id")).isdigit()), "")
    title = found.get("title") or game.get("title") or {}
    return {"type": str(found.get("type") or game.get("type") or ""),
            "platforms": [s.get("slug") for s in found.get("supported_operating_systems") or [] if s.get("slug")],
            "title": str(title.get("*") or title.get("en-US") or ""),
            "metadata": {k: v for k, v in metadata.items() if v}, "art": art, "steam_appid": steam}
