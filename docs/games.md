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
| **Minecraft: Java Edition** | Mojang's own files, checked against their checksums, with the mod loader and the Java each instance needs |
| **Neverness to Everness** | The launcher, file by file from its own update manifest, under dwProton; the launcher then downloads the game |
| **Roblox** | Sober, the Vinegar team's Android runtime, from Flathub |
| **Vintage Story** | The official Linux build, with Microsoft's .NET when the system has none that fits |
| **Yandere Simulator** | The developer's own build, under Proton |

Games that want a particular Proton – dwProton, GE – ask Playrax for it by
name. One copy serves all of them, in Playrax's own runners folder, and is kept
current from there.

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

3dmigoto is a `d3d11.dll` wrapper: the game loads it the way it loads any other
library, 3dmigoto chain-loads the real `d3d11` – DXVK's, out of `system32` –
and everything above it sees a normal Direct3D 11. Two things have to be true
or the loader is there and does nothing, and Playrax sets both before every
start:

- `d3dx.ini` has to name the game as its `[Loader] target`, or 3dmigoto decides
  it is in the wrong process and turns itself off.
- The prefix has to prefer a native `d3d11` and `d3dcompiler_47`. DXVK's own
  libraries are left alone – 3dmigoto chain-loads DXVK, so taking its DXGI away
  would break both.

**Where the loader goes** is the other half, and for a game with an anti-cheat
it is the half that decides whether mods work at all.

*Beside the game* is the simple placement: `d3d11.dll` in the game's own folder,
loaded as an ordinary import. It is what the HoYoverse games use, where the game
is started by a launcher of its own and Playrax does not control how.

*Outside it* is what [XXMI](https://github.com/SpectrumQT/XXMI-Launcher) does,
and what Arknights: Endfield needs. Endfield ships Anti-Cheat Expert, and ACE
audits the folder its executable is in: a loader left there is found and removed
part-way through a session, which is the "mods work, then the game crashes"
that this used to produce. XXMI does not put it there either – its Endfield
package runs in Inject mode, with the DLL in the launcher's own folder for the
whole session.

So the whole 3dmigoto tree lives in Playrax's folder and the game is started
with that folder as its working directory. Wine's DLL search order
(`get_dll_load_path` in `ntdll`) puts the working directory straight after the
executable's own folder when `SafeDllSearchMode` is off, which is ahead of
`system32` – so the game finds this `d3d11.dll` rather than DXVK's, and the
game's own folder ends up holding nothing of Playrax's at all. 3dmigoto has
always supported this: `verify_intended_target` reads the `d3dx.ini` next to
itself, matches `[Loader] target` against the executable it landed in, and
resolves `Core`, `ShaderFixes`, the shader cache and the log from its own
module rather than from the game.

Mods are not installed with the game. Installing a game installs the game; the
loader is fetched from the Mods tab, by somebody who wants it, and a game that
has never been modded never has one. An update to a loader nobody installed is
likewise not an update waiting on the game.

Mods live in a `Mods` folder next to whichever copy of `d3dx.ini` is in use,
which is where 3dmigoto reads them from, and nothing Playrax does ever deletes
it, removing the mod loader included – mods left in the game's folder by an
older Playrax are moved across rather than abandoned. A mod can be added as a
folder or as a zip, 7z, rar or tar of one. The Mods tab stays closed until the game itself is installed.

Game descriptions come from each publisher's own site or store listing, quoted
as written; the source is noted next to the text in the extension.

Everything the four share – driving the helper, the set-up page, updates,
telemetry – is the `anime_games` library, which comes along by itself. What is
left in each game's extension is its name, its art and its helper's source,
under `launcher/`.

The helper is built from the SDK release that game's own community launcher is
built with, read from that launcher's `Cargo.toml`. The SDK's newest commit is
no use for this: it is written for one of the games at a time and need not
compile for the others. Zenless Zone Zero is on the SDK's newer line and the
other three on the older one, which is why its `main.rs` reads differently.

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

Everything lands in `~/.local/share/playrax/games/minecraft_bedrock` — the engine,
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

The game itself does not start: `BoomBeach.exe` is wrapped in Promon SHIELD,
which stops with "failed to launch the protected process" under every Wine and
Proton tried. The extension is marked `broken` and says so before installing
and in place of Play.
