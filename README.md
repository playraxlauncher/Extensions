# Playrax Extensions

The official extension source for [Playrax](https://github.com/playraxlauncher/Playrax).

Playrax ships with no extensions. It follows this source out of the box and
installs nothing from it until you ask — the games, tools, libraries and
themes here are all optional, and every one of them can be switched off,
reloaded or removed without touching the launcher.

```
https://raw.githubusercontent.com/playraxlauncher/Extensions/main/index.json
```

That address is the source. Anyone can host another one: it is a single JSON
file, the format is in [docs/source-format.md](docs/source-format.md), and
Playrax treats yours exactly the same as this one.

## What is here

| | Extension | What it is |
|---|---|---|
| 🎮 | **Arknights: Endfield** | Installed from the official Gryphline CDN into a Proton prefix, with XXMI mods. |
| 🎮 | **Boom Beach** | Supercell's PC build under Proton. The launcher works; the game's own protection currently refuses to start on Linux. |
| 🎮 | **Genshin Impact** | Through the An Anime Game Launcher helper, with GIMI mods. |
| 🎮 | **Honkai Impact 3rd** | Same helper, with HIMI mods. |
| 🎮 | **Honkai: Star Rail** | Same helper, with SRMI mods. |
| 🎮 | **Zenless Zone Zero** | Same helper, with ZZMI mods. |
| 🎮 | **Hytale** | Hypixel Studios' own Linux launcher, fetched from hytale.com and checked. Needs an account that owns the game. |
| 🎮 | **Luanti** | The voxel engine once called Minetest, from Flathub, with every game, mod and texture pack on ContentDB. |
| 🎮 | **Minecraft: Java Edition** | Instances in your own sections, Fabric/Quilt/Forge/NeoForge/Ornithe/Babric/LiteLoader/Rift/ModLoader, Better than Adventure!, Modrinth mods and modpacks with updates, Java picking, Microsoft or offline accounts with skins. |
| 🎮 | **Minecraft: Bedrock** | BedrockOnLinux's engine, driven entirely from Playrax — no second launcher window. |
| 🎮 | **Mindustry** | The free desktop version with its Java, kept up to date, and its thousand mods to browse. |
| 🎮 | **Neverness to Everness** | Installed into a Proton prefix. |
| 🎮 | **osu!** | The current version (lazer), from its own releases and kept up to date. |
| 🎮 | **Roblox** | Through Sober, the Vinegar team's Flatpak. |
| 🎮 | **Vintage Story** | Instances and mods. |
| 🎮 | **Yandere Simulator** | The developer's own build, kept up to date, under Proton. |
| 🔧 | **Achievements** | Steam-style achievements for games that are not on Steam – Windows or native Linux – read from Goldberg, GSE, CODEX, RUNE, TENOKE or Online-Fix. |
| 🔧 | **Game Roulette** | A dice in the toolbar that picks something to play. |
| 🔧 | **HowLongToBeat** | How long each game takes, over its artwork. |
| 📚 | **3dmigoto Mods** | The mod loader and Mods tab the five HoYoverse-style games share. |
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

* [docs/writing-extensions.md](docs/writing-extensions.md) — the guide
* [docs/api-reference.md](docs/api-reference.md) — everything on `api`
* [docs/manifest.md](docs/manifest.md) — every manifest field
* [docs/source-format.md](docs/source-format.md) — hosting your own source
* [playrax.org/docs](https://playrax.org/docs/) — the same, on the web, with the
  api reference generated from the source
* [examples/demonstration_extension](examples/demonstration_extension) — a
  working tour of all of it

An extension is ordinary Python running inside Playrax. It can add games,
metadata, artwork, runners, themes, buttons, menu entries, tabs on any game,
pages in Settings, whole screens of its own, keyboard shortcuts and
`playrax://` links; it can veto a launch or rewrite the command that runs.

It can also replace the launcher's entire layout.

It is not sandboxed and is not pretended to be — install extensions the way
you install anything else that runs on your machine.

## Themes

Themes are not extensions. They have no manifest, no version and no place in
the store — a theme is a file or a folder you drop in
`~/.config/playrax/themes`, and Playrax finds it.

```
themes/marquee/
    theme.json      colours, metrics, fonts
    style.qss       its own stylesheet
    assets/         pictures and fonts it ships
    layout.py       a whole window, if it goes that far
```

`themes/marquee` in this repository is the worked example, and it goes as far
as a theme can: its metrics square every corner in the application, and its
`layout.py` replaces the window outright — a thin top bar, the selected game
filling everything below it, and the library as one row of covers along the
bottom. Copy the folder into your themes directory and pick it in
**Settings → Appearance**.

Only the theme actually in use has its `layout.py` imported, and it is
forgotten again when you switch away, so editing one does not need a restart.

## Layout

```
extensions/<id>/     one extension, everything it needs inside it
themes/<id>/         one theme, to copy into ~/.config/playrax/themes
index.json           the source Playrax reads      (generated)
dist/<id>-<ver>.zip  what Playrax downloads        (generated)
tools/               build_index.py, check_extensions.py, and the two that make the art
tests/               tests for the extensions here
```

`index.json` and `dist/` are built from `extensions/`:

```bash
python3 tools/build_index.py
```

CI runs the same command on every push and commits the result, so a change to
an extension reaches the store as soon as its version is bumped.

## Contributing

1. Put your extension in `extensions/<id>/`, everything it needs inside that
   folder — code, art, translations, its own look. Nothing belongs in the
   launcher.
2. Give it a manifest with `"api": 3` and a version.
3. `python3 tools/build_index.py` and commit what changes.
4. Open a pull request.

Extensions here are GPL-3.0-or-later unless their manifest says otherwise.
Game artwork and trademarks belong to their publishers; see each extension's
`assets/CREDITS.md`.
