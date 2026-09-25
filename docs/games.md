<!-- Moved out of the Playrax README: this is about the extensions, so it
     lives with them. -->

# How each game extension works

One game each, off until you install them from the store. They carry their own
art and their own description – Playrax never looks these games up on
SteamGridDB or IGDB.

A game that is not installed yet, or has an update waiting, says so where it
matters: the Play button becomes **Install** or **Update**, and pressing it
opens nothing. The download runs in the background, the button becomes the bar
it is filling, and the rest of the library stays where it is. What a game
needs settling before its first start – blocking the HoYoverse telemetry
servers, for instance – takes the same place, so the game cannot begin until
it has been dealt with. Everything else about a game lives in its
**Properties**, next to every other game's settings. No terminal.

| Game | How it is installed |
|---|---|
| **Arknights: Endfield** | The official Gryphline CDN, under dwProton, with 3dmigoto for mods |
| **Boom Beach** | The official Supercell launcher under Proton, with the fix below |
| **Genshin Impact**, **Honkai Impact 3rd**, **Honkai: Star Rail**, **Zenless Zone Zero** | Playrax's own helper, built from the an-anime-team launcher SDK: it downloads, updates, repairs and starts the game, picks the Wine build itself, and loads the 3dmigoto mods itself |
| **Minecraft: Bedrock** | BedrockOnLinux's engine, driven from Playrax – see below |
| **Neverness to Everness** | umu + dwProton, then the game's own installer |
| **Roblox** | Sober, the Vinegar team's Android runtime, from Flathub |

## The HoYoverse games

There is no second launcher window anywhere. Playrax builds a small helper from
the [an-anime-team launcher SDK](https://github.com/an-anime-team/anime-launcher-sdk)
(`cargo` and `git` are needed once, and the build takes a few minutes), then
drives it itself.

Nothing has to be set up by hand. The game is asked where it stands when the
library loads and whenever you look at it, so an update turns the Play button
into **Update** on its own; the Wine build is whatever the an-anime-team
components list marks as current, downloaded and selected without being asked;
and the telemetry servers are offered for blocking in place of Play before the
game is ever started. Checking for updates by hand, a full file repair,
rebuilding the helper and uninstalling are all in the game's **Properties**.

Mods are [3dmigoto](https://github.com/bo3b/3Dmigoto)'s, with one model importer
per game – GIMI, SRMI, ZZMI, HIMI and EFMI. Playrax handles the loader itself:
no second launcher, no injector, no extra Windows process. The two releases
[XXMI](https://github.com/SpectrumQT/XXMI-Launcher) publishes are where the
builds come from, and Playrax downloads them, checks them against the
signatures their authors publish, keeps them current, and does the rest. The
Mods tab is the whole interface.

3dmigoto is a `d3d11.dll` wrapper, so it goes in the game's own folder and the
game loads it the way it loads any other library; 3dmigoto then chain-loads the
real `d3d11` – DXVK's, out of `system32` – and everything above it sees a
normal Direct3D 11. Three things have to be true or the loader is there and
does nothing, and Playrax sets all three before every start:

- `d3dx.ini` has to name the game as its `[Loader] target`, or 3dmigoto decides
  it is in the wrong process and turns itself off.
- The prefix has to prefer a native `d3d11` and `d3dcompiler_47`. DXVK's own
  libraries are left alone – 3dmigoto chain-loads DXVK, so taking its DXGI away
  would break both.
- The game's anti-cheat reads its own folder and deletes `d3d11.dll` out of it
  part-way through a session. Making that file immutable is what stops it,
  which needs root once per install; without it mods work until the game gets
  around to looking, and Playrax says so rather than letting it surprise you.

Mods live in the game's own `Mods` folder, which is where 3dmigoto reads them
from, and nothing Playrax does ever deletes it. Because the loader goes in
beside the game, the Mods tab stays closed until the game itself is installed.

Game descriptions come from each publisher's own site or store listing, quoted
as written; the source is noted next to the text in the extension.

The helper's source lives in each extension under `launcher/main.rs`; the four
are stamped out of one template with:

```bash
python3 tools/gen_anime_extensions.py
```

## Minecraft: Bedrock

Minecraft Bedrock has no Linux build. What runs is the *Windows* one, under
[BedrockOnLinux](https://github.com/Wyze3306/BedrockOnLinux)'s GDK-Proton
engine with its Xbox Live GameInput and XUser shims, its prefix fixups, and
its Store downloader. That project does the hard part and follows Minecraft's
releases; this extension does not try to.

What it does do is keep BedrockOnLinux out of sight. The extension takes the
one-megabyte **zipapp** BedrockOnLinux publishes — not the 174 MB AppImage,
which wants libfuse, unpacks itself into your temp directory, and opens a
launcher window of its own. A game in Playrax should not need a second
launcher to be played.

So everything that window would offer is a Playrax page instead, in the
game's **Properties**:

* the Microsoft account — both sign-ins, one to download from the Store and
  one to play online
* which build to install, from Microsoft's own catalogue of releases and
  previews
* the builds already downloaded, with their sizes, and removing one
* the Wine prefix, the system check, and BedrockOnLinux's own version

Play starts the game and nothing else. Until there is an account and a build,
the Play button is a **Set up Minecraft** button that opens that page, so the
game can never be started into a failure.

**How Playrax talks to it.** Questions — which builds exist, is an account
linked, what is installed — go to `probe.py`, which runs in a throwaway
interpreter with the zipapp on its path and prints JSON. Nothing from
BedrockOnLinux is ever imported into Playrax's own process: `bol.config`
decides where everything lives at import time, its logger writes to stdout,
it calls `sys.exit` on fatal errors, and it brings its own dependencies. Work
— install, update, repair — runs the zipapp's command line inside a Playrax
job with its output in the job log. Playing runs `play`, tracked like any
other game.

**Sign-in.** Twice, the first time: once for the Store, which is what
downloads the game, and once for Xbox Live, which is what plays it online.
Both are Microsoft's own pages — Playrax shows the address and the code to
type there and waits to be told it worked. No password is ever typed into
Playrax, and none could be. Minecraft itself is downloaded from the Store
with your own account, which has to own the game; neither BedrockOnLinux nor
Playrax ships any Minecraft files.

Everything lands in `~/Games/Playrax/games/minecraft_bedrock` — the engine,
the prefix, the builds and your worlds — rather than in `~/.local/share`.

## Boom Beach

Supercell's official Windows launcher refused to install the game under Wine
because its disk-space check asks PowerShell – and Wine's PowerShell is a stub
that answers nothing. With PowerShell taken off the prefix's `PATH` the
launcher falls back to `wmic`, whose output Wine writes as UTF-16 into a pipe
where Windows writes plain text, so the launcher's parser still found nothing.
The extension puts a 20 KB `wmic.exe` stand-in first on the prefix's `PATH`
([`extensions/boom_beach/bin/wmic_fix.c`](../extensions/boom_beach/bin/wmic_fix.c)) that answers in plain text and passes
everything else to Wine's own wmic.
