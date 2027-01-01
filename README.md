# Playrax Extensions

The official extension source for [Playrax](https://github.com/playraxlauncher/Playrax).

Playrax comes without extensions. It reads this source and installs nothing from it until you ask. Each one can be switched off or
removed at any time.

```
https://raw.githubusercontent.com/playraxlauncher/Extensions/main/index.json
```

That address is the source. What comes from it is marked **Official** in
Playrax. Anyone can host another one – it is a single JSON file, and the format
is in [docs/source-format.md](docs/source-format.md). What comes from there is
marked **Unofficial**, and Playrax warns people before it installs it.

## Other people's sources

This repository also keeps the list of sources Playrax offers under
**Extensions → Sources**. To have yours on it,
[open a request](https://github.com/playraxlauncher/Extensions/issues/new?template=add-a-source.yml).
[CONTRIBUTING.md](CONTRIBUTING.md) says what an extension has to have – pictures,
a description, code that can be read – and how a request is looked at.

A listed source stays unofficial. We read it once, and nobody can promise that it
is safe.

## What is here

| | Extension | What it is |
|---|---|---|
| 🛒 | **Epic Games** | The Epic library: install, update, repair, move and play, with DLC and cloud saves. Through legendary. |
| 🛒 | **GOG** | The GOG library, Windows and Linux builds, languages, DLC and cloud saves. Through gogdl. |
| 🛒 | **Amazon Games** | What was claimed with Prime. Through nile. |
| 🛒 | **Steam Library** | Every game in a Steam account, also those that are not installed. Through Aurelia, which is not made by Valve. |
| 🛒 | **itch.io** | Bought games, bundles and collections. Through butler. |
| 🛒 | **Humble Bundle** | The DRM-free games in a Humble library. |
| 🕹️ | **Emulation** | Games for 64 consoles, handhelds and old computers, most of them played by Playrax itself, with its own menu, save states and controls. Finds your games and shows step by step what a console still needs. Fetches no games, and a file from the console itself only where its maker gives it to everybody or there is a free one in its place. |
| 🔧 | **RecompLauncher** | Every game of [RecompLauncher](https://recomplauncher.com/) by elripalda inside Playrax: the catalogue in the store, installing, setup with your own game files, settings, saves, mods and updates, in the window and in console mode. Their launcher is never started: its code is built from their release, once, on your computer (needs Rust, CMake and the WebKitGTK headers, and a few minutes). Linux. |
| 🎮 | **Arknights: Endfield** | Installed from the official Gryphline CDN into a Proton prefix, with XXMI mods. |
| 🎮 | **Genshin Impact** | Through the An Anime Game Launcher helper, with GIMI mods. |
| 🎮 | **Honkai Impact 3rd** | Same helper, with HIMI mods. |
| 🎮 | **Honkai: Star Rail** | Same helper, with SRMI mods. |
| 🎮 | **Zenless Zone Zero** | Same helper, with ZZMI mods. |
| 🎮 | **Hytale** | Hypixel Studios' own Linux launcher, fetched from hytale.com and checked. Needs an account that owns the game. |
| 🎮 | **Luanti** | The voxel engine once called Minetest, from Flathub, with every game, mod and texture pack on ContentDB. |
| 🎮 | **Minecraft: Java Edition** | Instances in your own sections, Fabric/Quilt/Forge/NeoForge/Ornithe/Babric/LiteLoader/Rift/ModLoader, Better than Adventure!, Horizon, Modrinth mods and modpacks with updates, Java picking, Microsoft or offline accounts with skins. |
| 🎮 | **Minecraft: Bedrock** | BedrockOnLinux's engine, driven entirely from Playrax – no second launcher window. |
| 🎮 | **Mindustry** | The free desktop version with its Java, kept up to date, and its thousand mods to browse. |
| 🎮 | **Neverness to Everness** | Installed into a Proton prefix. |
| 🎮 | **osu!** | The current version (lazer), from its own releases and kept up to date. |
| 🎮 | **Roblox** | Through Sober, the Vinegar team's Flatpak. |
| 🎮 | **Vintage Story** | Instances and mods. |
| 🎮 | **Yandere Simulator** | The developer's own build, kept up to date, under Proton. |
| 🔧 | **Achievements** | Steam-style achievements for games on Steam and games that are not, Windows or native Linux, also when they are played offline. |
| 🔧 | **Amazon Music** | For Music. Picking any song you like needs Music Unlimited. |
| 🔧 | **Apple Music** | For Music. Needs a subscription. |
| 🔧 | **Chats** | All your chats in one place, in the window, in console mode and over a game. Every service is an extension that you add from in there. |
| 🔧 | **Deezer** | For Music. Needs Deezer Premium for whole songs. |
| 🔧 | **Free Games** | Says when a game that costs something is given away on Steam, Epic, GOG, itch.io or elsewhere, with a page of all of them. With the help of [GamerPower](https://www.gamerpower.com). |
| 🔧 | **Game Roulette** | A dice in the toolbar that picks something to play. |
| 🔧 | **HowLongToBeat** | How long each game takes, over its artwork. |
| 🔧 | **IRC** | For Chats. Libera.Chat, OFTC, Twitch chat and any other network, several at once, picked from a list, with a finder for their channels and messages kept for as long as you say. |
| 🔧 | **Jellyfin** | The music on your Jellyfin server, for Music. |
| 🔧 | **LISTEN.moe** | For Music. Two radio stations for Japanese and Korean pop, without adverts or an account, with the song and its cover. |
| 🔧 | **Matrix** | For Chats. Rooms, spaces and people on any Matrix server, encrypted from end to end, with encrypted voice and video calls through Element Call. |
| 🔧 | **Music** | All your music in one place, in the window, in console mode and over a game, with an overlay that shows what is playing. Files and radio are in it, and every service is an extension that you add from in there. |
| 🔧 | **Navidrome** | Music from your own server, for Music. Also Gonic, Airsonic, Funkwhale and others that speak Subsonic. |
| 🔧 | **ProtonDB** | How well each Windows game runs on Linux, by the people who play it there, over its artwork and as a filter. |
| 🔧 | **SoundCloud** | For Music. Needs an account, and a free one is enough. |
| 🔧 | **Spotify** | Your playlists, search and likes, for Music. Plays in Playrax itself, best with Premium, or through the Spotify that is installed. |
| 🔧 | **Tidal** | For Music. Needs a subscription. |
| 🔧 | **Wishlist** | Games you want, with the price in every official shop and what each key is for, bundles, and a notification when one is cheap enough. Your Steam wishlist stays in step. With the help of [CheapShark](https://www.cheapshark.com) and [IsThereAnyDeal](https://isthereanydeal.com). |
| 🔧 | **XMPP** | For Chats. Contacts and rooms on any XMPP (Jabber) server, a search for public rooms, and a list of servers to make an account on. Not encrypted from end to end. |
| 🔧 | **YouTube Music** | For Music. Works without an account, with adverts. |
| 📚 | **3dmigoto Mods** | The mod loader and Mods tab the five HoYoverse-style games share. |
| 📚 | **Storefronts** | What the stores share: signing in, the library, their shops as parts of Playrax's store, downloads, and running Windows games under Proton. |
| 📚 | **Anime Games** | What the four HoYoverse games share: their launcher helper, set-up page and updates. |

## Writing one

An extension is a folder with a `manifest.json` and some Python:

```python
from playrax.api import Extension

class Hello(Extension):
    def activate(self):
        self.api.ui.toolbar_button("star", "Say hello", self.hello)

    def hello(self):
        self.notify("Hello", f"{len(self.api.library.all())} games")
```

```json
{"id": "hello", "name": "Hello", "version": "1.0.0", "api": 3, "kind": "tool"}
```

Drop that folder in `~/.local/share/playrax/extensions/` and turn it on in
**Settings → Extensions**. Press **Reload** there after every edit; you do not
need to restart Playrax.

Every extension here is in English and Spanish. Playrax shows on each one whether it speaks your language, and
[anybody can add another](https://playraxlauncher.github.io/docs/translating.html).

* [docs/writing-extensions.md](docs/writing-extensions.md) – the guide
* [docs/api-reference.md](docs/api-reference.md) – everything on `api`
* [docs/manifest.md](docs/manifest.md) – every manifest field
* [docs/source-format.md](docs/source-format.md) – hosting your own source
* [playraxlauncher.github.io/docs](https://playraxlauncher.github.io/docs/) – the same, on the web, with the
  api reference generated from the source
* [CLAUDE.md](CLAUDE.md) – the same in short, for an AI that helps you
* [examples/demonstration_extension](examples/demonstration_extension) – a
  working tour of all of it

An extension is ordinary Python running inside Playrax. It can add games,
metadata, artwork, runners, themes, buttons, menu entries, tabs on any game,
pages in Settings, whole screens of its own, keyboard shortcuts and
`playrax://` links; it can veto a launch or rewrite the command that runs.

It can also replace the launcher's entire layout.

There is no sandbox. An extension can do whatever you can do on your computer, so
install one only if you trust whoever wrote it.

## Themes

Themes are not extensions, and have a repository and a store of their own:
[playraxlauncher/Themes](https://github.com/playraxlauncher/Themes). An
extension follows the chosen theme without doing anything about it. One that
wants to look like itself says so in its manifest, with
[`theming`](docs/manifest.md).

## Layout

```
extensions/<id>/     one extension, everything it needs inside it
index.json           the source Playrax reads      (generated)
dist/<id>-<ver>.zip  what Playrax downloads        (generated)
sources.json         other people's sources, which Playrax offers as unofficial
tools/               build_index.py, check_extensions.py, check_source.py, and the ones that make the art
tests/               tests for the extensions here
```

`index.json` and `dist/` are built from `extensions/`:

```bash
python3 tools/build_index.py
```

CI runs the same command on every push and commits the result, so a change to
an extension reaches the store as soon as its version is bumped.

## Made with AI

Playrax and the extensions here are made with the help of AI. Today that is Claude, by Anthropic, through Claude Code. Before it, Grok (xAI) and
DeepSeek were used. They write code, texts and tests; Swight decides what is made and tries it out.

Since 22 December 2026 every commit an AI had a part in says so with a `Co-Authored-By` line. Older ones do not say it, and
AI was used for many of them as well.

## Contributing

[CONTRIBUTING.md](CONTRIBUTING.md) has all of it: what an extension needs before it can be in here, how to send one, and how
to have a source of your own listed. For something broken,
[open an issue](https://github.com/playraxlauncher/Extensions/issues/new/choose).

Extensions here are GPL-3.0-or-later unless their manifest says otherwise.
Game artwork and trademarks belong to their publishers; see each extension's
`assets/CREDITS.md`.
