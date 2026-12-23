#!/usr/bin/env python3
"""Fetch each game extension's art from the game's own official source.

Playrax does not look games up on SteamGridDB or IGDB any more: a game
extension carries its own pictures and its own words. This script is how those
pictures get into ``extensions/<id>/assets`` – run it when a publisher
refreshes their art.

    python3 tools/fetch_art.py                        # every game
    python3 tools/fetch_art.py genshin_impact roblox_sober

Each extension gets a CREDITS.md saying where its art came from; the art stays
the property of the game's publisher.
"""

from __future__ import annotations

import io
import sys
from pathlib import Path

import requests
from PIL import Image

REPO = Path(__file__).resolve().parents[1]
EXTENSIONS = REPO / "extensions"
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/120.0 Safari/537.36"}

HOYO_API = ("https://sg-hyp-api.hoyoverse.com/hyp/hyp-connect/api/getGames"
            "?launcher_id=VYTpXlbWo8&language=en-us")
HOYO_GAMES = {"genshin_impact": "hk4e_global", "honkai_star_rail": "hkrpg_global",
              "zenless_zone_zero": "nap_global", "honkai_impact_3rd": "bh3_global"}
HOYO_NOTE = ("HoYoverse's own launcher (HoYoPlay) publishes this art through "
             "sg-hyp-api.hoyoverse.com; it belongs to HoYoverse.")


def fetch(url: str, timeout: float = 60, referer: str = "") -> bytes:
    headers = {**UA, **({"Referer": referer} if referer else {})}
    r = requests.get(url, headers=headers, timeout=timeout)
    r.raise_for_status()
    return r.content


def shape(img: Image.Image, name: str, across: float | None) -> Image.Image:
    """A tall cover cut out of a wide picture, ``across`` of the way along it, or a logo set on a square."""
    if across is not None:
        width = img.height * 2 // 3
        left = int((img.width - width) * across)
        return img.crop((left, 0, left + width, img.height))
    if name == "icon.png" and img.width != img.height:
        side = max(img.size)
        square = Image.new("RGBA", (side, side))
        square.paste(img.convert("RGBA"), ((side - img.width) // 2, (side - img.height) // 2))
        return square
    return img


def save(data: bytes, dest: Path, *, max_size: tuple[int, int] | None = None, jpeg: bool = False,
         across: float | None = None) -> None:
    img = Image.open(io.BytesIO(data))
    img.load()
    img = shape(img, dest.name, across)
    if max_size:
        img.thumbnail(max_size, Image.LANCZOS)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if jpeg:
        img.convert("RGB").save(dest, "JPEG", quality=88, optimize=True)
    else:
        img.convert("RGBA").save(dest, "PNG", optimize=True)
    print(f"    {dest.relative_to(REPO)}  {img.size[0]}x{img.size[1]}")


def credits(ext_id: str, lines: list[str]) -> None:
    (EXTENSIONS / ext_id / "assets" / "CREDITS.md").write_text(
        "# Artwork\n\nThe pictures in this folder come from the game's own publisher.\n\n"
        + "\n".join(f"- {line}" for line in lines)
        + "\n\nThey are used to show the game inside Playrax and stay the property of "
          "their owners. Playrax claims no rights to them.\n")


# ── HoYoverse (four games, one API) ──────────────────────────────────────────
def hoyo(ids: list[str]) -> None:
    wanted = {biz: ext for ext, biz in HOYO_GAMES.items() if ext in ids}
    if not wanted:
        return
    data = requests.get(HOYO_API, headers=UA, timeout=60).json()
    for game in (data.get("data") or {}).get("games", []):
        ext_id = wanted.get(game.get("biz"))
        if ext_id is None:
            continue
        print(f"  {ext_id} ← HoYoPlay ({game['display']['name']})")
        assets = EXTENSIONS / ext_id / "assets"
        display = game["display"]
        # "thumbnail" is a wide tile, not a portrait cover – Playrax would
        # letterbox it, so it is left out.
        for key, name, size, jpeg in (("background", "hero.jpg", (1920, 1080), True),
                                      ("logo", "logo.png", (1200, 600), False),
                                      ("icon", "icon.png", (256, 256), False)):
            url = (display.get(key) or {}).get("url")
            if not url:
                continue
            try:
                save(fetch(url), assets / name, max_size=size, jpeg=jpeg)
            except Exception as exc:                        # noqa: BLE001 – reported and skipped
                print(f"    ! {name}: {exc}")
        credits(ext_id, [HOYO_NOTE])


# ── anything with a plain list of URLs ───────────────────────────────────────
OSU = "https://raw.githubusercontent.com/ppy/"
MINDUSTRY = "https://shared.akamai.steamstatic.com/store_item_assets/steam/apps/1127400/"
HYTALE = "https://cdn.hytale.com/"
SUPERCELL = "https://supercell.com/images/"
MINECLONIA = "https://cdn.content.luanti.org/uploads/864a6133e4.png"

#: ``name: address``, or ``name: (address, 0.5)`` for a cover cut out of the middle of a wide picture.
SIMPLE: dict[str, dict] = {
    "osu": {
        "source": "osu!'s own repositories",
        "images": {"hero.jpg": OSU + "osu-resources/master/osu.Game.Resources/Textures/Menu/menu-background-1.jpg",
                   "cover.jpg": (OSU + "osu-resources/master/osu.Game.Resources/Textures/Menu/menu-background-1.jpg",
                                 0.5),
                   "icon.png": OSU + "osu/master/assets/lazer.png",
                   "logo.png": OSU + "osu-resources/master/osu.Game.Resources/Textures/Menu/logo.png"},
        "credits": ["The logo and the menu's background from osu! itself (github.com/ppy/osu-resources, CC BY-NC 4.0); "
                    "they belong to ppy Pty Ltd."],
    },
    "mindustry": {
        "source": "Steam (the developer's own store page) and the game",
        "images": {"hero.jpg": MINDUSTRY + "library_hero.jpg", "cover.jpg": MINDUSTRY + "library_600x900.jpg",
                   "logo.png": MINDUSTRY + "logo.png",
                   "icon.png": "https://raw.githubusercontent.com/Anuken/Mindustry/master/core/assets/icons/icon.png"},
        "credits": ["Art from the game's own Steam page and repository; it belongs to Anuken."],
    },
    "hytale": {
        "source": "hytale.com",
        "images": {"hero.jpg": HYTALE + "5e7a961e5e334000189a2a7a_1__1_.jpg",
                   "cover.jpg": (HYTALE + "5e7a961e5e334000189a2a7b_2.jpg", 0.72),
                   "logo.png": "https://hytale.com/images/logo.webp", "icon.png": "https://hytale.com/images/logo.webp"},
        "credits": ["Wallpapers and logo from Hytale's own site (hytale.com/media); they belong to Hypixel Studios."],
    },
    "luanti": {
        "source": "ContentDB and Flathub",
        "images": {"hero.jpg": MINECLONIA, "cover.jpg": (MINECLONIA, 0.62),
                   "icon.png": "https://dl.flathub.org/media/org/luanti/luanti/8f1bccd1f9458ad6cf82531e417a3ede/"
                               "icons/128x128/org.luanti.luanti.png"},
        "credits": ["The icon is Luanti's own (CC BY-SA 3.0).",
                    "The picture is a screenshot of Mineclonia, a game for Luanti, from its page on ContentDB "
                    "(content.luanti.org/packages/ryvnf/mineclonia); it belongs to its authors."],
    },
    "boom_beach": {
        "source": "supercell.com",
        # The page's own background, not the picture it is shared with: that one has
        # the logo painted into it, and Playrax puts the logo on by itself.
        "images": {"hero.jpg": SUPERCELL + "13530b2bff1f89c695fcc22f83bba464/hero_bg_boombeach.f7ef7c57.jpg",
                   "cover.jpg": (SUPERCELL + "13530b2bff1f89c695fcc22f83bba464/hero_bg_boombeach.f7ef7c57.jpg", 0.78),
                   "logo.png": SUPERCELL + "cdff383f3540f99efadcf9b28a6065b1/main_logo_boombeach.b38e7830.webp"},
        "credits": ["Key art and logo from Supercell's own Boom Beach page (supercell.com/en/games/boombeach/); "
                    "they belong to Supercell."],
    },
    "minecraft_bedrock": {
        "source": "minecraft.net",
        "referer": "https://www.minecraft.net/",
        "images": {"hero.jpg": "https://www.minecraft.net/content/dam/minecraftnet/games/minecraft/"
                               "key-art/Hero-Image_Vanilla_Deluxe_1200x675.jpg",
                   "cover.jpg": "https://www.minecraft.net/content/dam/minecraftnet/games/minecraft/"
                                "key-art/Games_Subnav_Minecraft-300x465.jpg"},
        "credits": ["Key art from Minecraft's own site (minecraft.net); it belongs to Mojang Studios "
                    "and Microsoft."],
    },
    "roblox_sober": {
        "source": "roblox.com and Flathub",
        "images": {"hero.jpg": "https://images.rbxcdn.com/5348266ea6c5e67b19d6a814cbbb70f6.jpg",
                   "icon.png": "https://dl.flathub.org/media/org/vinegarhq/Sober/"
                               "53a35f34cedfbd06c961a0f84bfb076f/icons/128x128/org.vinegarhq.Sober.png"},
        "credits": ["Key art from roblox.com; it belongs to Roblox Corporation.",
                    "The icon is Sober's own, published on Flathub by the Vinegar team."],
    },
    "vintage_story": {
        "source": "vintagestory.at",
        "images": {"hero.jpg": "https://media.vintagestory.at/monthly_2024_12/"
                               "2024-12-04_18-33-17.jpg.1d9a95995179fbf21292b3184ca44f63.jpg",
                   "icon.png": "https://media.vintagestory.at/monthly_2018_02/"
                               "gamelogo-vintagestory-square.png.d938fbc6101feaae3bbc38019e392ff0.png"},
        "credits": ["Screenshot and logo from the official Vintage Story site (vintagestory.at); they "
                    "belong to Anego Studios."],
    },
    "arknights_endfield": {
        "source": "Steam (publisher's own store page)",
        "images": {"hero.jpg": "https://shared.akamai.steamstatic.com/store_item_assets/steam/apps/"
                               "4732690/8706edd47de4d7fa8d99e7265e3905448b718397/page_bg_raw.jpg",
                   "icon.png": "https://web-static.hg-cdn.com/endfield/official-v4/_next/static/media/"
                               "share-oversea.6f430b84.jpg"},
        "credits": ["Art from the game's own Steam page and endfield.gryphline.com; it belongs to "
                    "Hypergryph and Gryphline."],
    },
}


def simple(ids: list[str]) -> None:
    for ext_id, cfg in SIMPLE.items():
        if ext_id not in ids:
            continue
        print(f"  {ext_id} ← {cfg['source']}")
        assets = EXTENSIONS / ext_id / "assets"
        for name, url in cfg["images"].items():
            jpeg = name.endswith(".jpg")
            size = {"hero.jpg": (1920, 1080), "cover.jpg": (600, 900), "logo.png": (1200, 600),
                    "icon.png": (256, 256)}.get(name)
            try:
                url, across = url if isinstance(url, tuple) else (url, None)
                save(fetch(url, referer=cfg.get("referer", "")), assets / name, max_size=size, jpeg=jpeg,
                     across=across)
            except Exception as exc:                        # noqa: BLE001 – reported and skipped
                print(f"    ! {name}: {exc}")
        credits(ext_id, cfg["credits"])


def main() -> None:
    ids = sys.argv[1:] or sorted(p.name for p in EXTENSIONS.iterdir() if p.is_dir())
    hoyo(ids)
    simple(ids)


if __name__ == "__main__":
    main()
