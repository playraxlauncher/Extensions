# Playrax Extensions

The official extensions for [Playrax](https://github.com/playraxlauncher/Playrax), a game launcher for Linux.

You can install them from the store inside Playrax, or [browse them on the website](https://playraxlauncher.github.io/extensions.html).
Playrax doesn't install any of them by itself.

Extensions are not sandboxed. They can do anything you can do on your computer, so only install the ones you trust.

## Extensions by other people

Anyone can publish extensions from their own repository. It takes one `index.json` file, which makes the repository a *source* that
Playrax can follow. Sources that follow [the rules](CONTRIBUTING.md) can be listed here, and then show up in Playrax and on the website.
They are marked **Unofficial**, and Playrax shows a warning before it installs anything from them.

- [How to publish a source](docs/source-format.md)
- [Ask for your source to be listed](https://github.com/playraxlauncher/Extensions/issues/new?template=add-a-source.yml)

The extensions in this repository are maintained by Swight, who decides what is added. New extensions normally belong in a repository of
their own. [CONTRIBUTING.md](CONTRIBUTING.md) explains why.

## List of extensions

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

## Writing an extension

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

Put the folder in `~/.local/share/playrax/extensions/` and enable it in **Settings → Extensions**. Press **Reload** there after an edit.
You don't need to restart Playrax.

- [Guide](docs/writing-extensions.md)
- [API reference](docs/api-reference.md)
- [Manifest](docs/manifest.md)
- [Example extension](examples/demonstration_extension)
- [The same documentation on the website](https://playraxlauncher.github.io/docs/)
- [CLAUDE.md](CLAUDE.md), notes for AI tools

Themes have [their own repository](https://github.com/playraxlauncher/Themes).

## Repository layout

```
extensions/<id>/     one folder per extension
tests/               tests
tools/               checks, the index builder and the release script
sources.json         listed sources by other people
index.json           what Playrax reads                 (generated)
dist/, thumbs/       archives and small banners         (generated)
downloads.json       download counts                    (generated)
```

After every push, a workflow rebuilds the generated files and publishes
[a release](https://github.com/playraxlauncher/Extensions/releases) for each new version. Download counts are updated once a day from
those releases.

## Made with AI

Playrax and the extensions are made with the help of AI: Claude (Anthropic) today, and Grok (xAI) and DeepSeek before it. They write code,
texts and tests. Swight decides what gets made and tests it. Since 22 December 2026, commits that AI worked on have a `Co-Authored-By`
line. Many older ones had AI help too, without the line.

## Contributing

Bug reports, fixes and translations are welcome. Start with [CONTRIBUTING.md](CONTRIBUTING.md).

## Licence

GPL-3.0-or-later, unless an extension's manifest says otherwise. Game artwork and trademarks belong to their owners. See
`assets/CREDITS.md` in each extension.
