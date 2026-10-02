# Terminal launchers, for debugging

Two of the extensions are hard to debug from inside Playrax. Minecraft Bedrock
drives BedrockOnLinux through a probe and two Microsoft sign-ins, one of which
opens a Qt web view; Arknights: Endfield fetches 53 GiB in forty-odd packages
and then has to get a Proton environment and a mod loader exactly right for an
anti-cheat that audits the game's own folder. When either one fails, the failure
arrives as a line in a job panel, and the first question is always *whose* fault
it was.

These are the same extensions with the window taken off. Run one with no
arguments and it offers everything it can do as a list you move through with the
arrow keys; every entry is also a subcommand, for a script or for repeating the
one thing you are trying to fix.

```bash
cd extension_tests
./minecraft_bedrock.py
./arknights_endfield.py
```

| file | what it is |
| --- | --- |
| `minecraft_bedrock.py` | `extensions/minecraft_bedrock`, without `page.py` or `signin.py` |
| `bedrock_probe.py` | a copy of that extension's `probe.py` |
| `arknights_endfield.py` | `extensions/arknights_endfield`, with the mods |
| `migoto.py` | `extensions/migoto_mods/migoto.py` — the 3dmigoto loader |
| `winereg.py` | a verbatim copy of that extension's `winereg.py` |
| `neverness_to_everness.py` | `extensions/neverness_to_everness`, each install step on its own |
| `shim.py` | the parts of `playrax.api` they need, and the menu |

Nothing here imports Playrax, and nothing here is imported by the extensions.
These are copies: when one side changes, the other does not follow. `bedrock_probe.py`, `migoto.py` and
`winereg.py` are meant to stay as close to their originals as they can be; diff
them before trusting a result. `migoto.py` differs in two lines of imports and
three messages that named the Mods tab, and nothing else.

## What these found

Both launchers earned their keep, and both fixes are in the extensions now.

**Endfield's mods were never loading.** The loader was installed, enabled and
staged, and the game ran without it. `migoto_mods` sets `SafeDllSearchMode=0`
in the prefix — the one setting the whole outside-the-game placement depends on,
because it is what puts the working directory ahead of `system32` in Wine's DLL
search. It wrote it to a section named `System\CurrentControlSet\Control\Session
Manager`, but `CurrentControlSet` is a registry *link*: what a prefix stores is
`ControlSet001`. The literal section resolved to nothing and wineserver dropped
it, so `system32`'s DXVK `d3d11.dll` kept winning and 3dmigoto was never
reached. `TdrDelay` was going to the wrong key too — `GraphicsDrivers` instead
of `Control\GraphicsDrivers`. `winereg.resolve` now maps those to the control
set `System\Select` names, and `mods stage` is how to see the result.

**Bedrock was refusing to launch, for a reason printed nowhere Playrax looked.**
A Minecraft GPU session that never came back leaves
`.gpu-launch-in-progress.json`, and BedrockOnLinux then fails closed on every
later launch — deliberately, so a driver fault cannot lock the machine up a
second time. Nothing was missing, so the library still said the game was ready
and Play led nowhere. `gpu-safety` reads the marker and asks BedrockOnLinux, and
the extension now surfaces the block on the game's tile and its page. Neither
clears it: that is `doctor --acknowledge-gpu-crash`, which re-checks that the
fault belongs to a previous boot, and it is a thing somebody decides having
looked at the driver — not something a launcher should do on the way past.

## Neverness to Everness

Installing it is four things in order — fetch umu, fetch dwProton, build a
prefix, run the official Windows installer inside it — and from inside Playrax
any one of them failing looks the same: a job that stopped. Each is its own
subcommand here, so the one that fails can be run again by itself and watched.

```bash
./neverness_to_everness.py umu          # the Steam runtime wrapper
./neverness_to_everness.py proton       # the Windows engine
./neverness_to_everness.py prefix       # where this usually fails
./neverness_to_everness.py installer    # the game's own installer window
./neverness_to_everness.py wine winecfg # anything, inside the prefix
```

What it found straight away: umu, dwProton and the prefix all work, and the
official installer downloads and runs — the extension was passing `/DIR=`,
which is InnoSetup's switch, to an installer that is NSIS (the published .exe
carries the Nullsoft marker). NSIS wants `/D=`, unquoted and last, so the
target folder was being ignored and the extension was running the installer a
second time and moving the result afterwards to paper over it. The Bilibili
edition's download also answers 403, so only Global and China can be fetched.

## Running them

Python 3.10 or newer and `requests`. Bedrock also wants a Python with a real
`site-packages`, because BedrockOnLinux installs `cryptography` into it for the
Xbox Live token signing. Endfield wants `7z` on the path, and `cryptography` if
the 3dmigoto packages are to be signature-checked rather than merely downloaded.

Both work in `~/Games/Playrax`, the same folders the real extensions use, so a
game installed through Playrax is the game these drive and vice versa. To stay
away from that:

```bash
export PLAYRAX_HOME=/tmp/playrax-test
```

## The menu

Arrow keys move, Return runs, digits jump (they accumulate, so `2` `0` goes to
entry 20 and Return runs it), Backspace clears them, `q` leaves. An entry that
needs an argument asks for it afterwards, with the default in brackets — Return
takes the default, and an option left blank is left off the command line
entirely so the launcher's own default applies.

The list and the summary above it are rebuilt every time it is shown, so after
installing something the next pass says so. Picking an entry runs the same
subcommand you would have typed, through the same function, so the two ways in
cannot drift apart.

Piped into something, or on a terminal without `termios`, the same menu prints
numbered and reads a line instead — typing a subcommand's own name works there
too. `--help` still lists every subcommand.

## Both launchers

Every subcommand takes `-q`, which drops the progress and the log and leaves
only the answer. The answer goes to stdout and everything else to stderr, so
`./arknights_endfield.py -q status --json | jq .` works.

Ctrl-C sets the cancel flag rather than unwinding, so the real cancel paths run
— a resumable download stops where it is, and the Bedrock probe is given time to
take Microsoft's sign-in window down with it. A second Ctrl-C gives up waiting.

`launch-command` prints the command, the working directory and the environment
that `play` would use, and stops. `path` prints every folder involved.
`uninstall` deletes things and asks you to type a word first.

## Minecraft: Bedrock

```bash
./minecraft_bedrock.py setup                         # BedrockOnLinux's zipapp
./minecraft_bedrock.py login                         # the in-game account
./minecraft_bedrock.py store-login                   # the Store download's own sign-in
./minecraft_bedrock.py versions release
./minecraft_bedrock.py install-build 1.26.52.3 --edition release
./minecraft_bedrock.py play
```

`status` reads BedrockOnLinux's four small JSON files directly, which is what
the extension does to keep the library quick. `status --probe` also asks the
probe and merges its answer over the top — run that when the two might disagree,
because the probe is the authority and the files are the shortcut.

`bol -- --help` runs a raw BedrockOnLinux command in the same environment, for
when the question is about BedrockOnLinux rather than about this.

`gpu-safety` is the first thing to run when the game stops starting with nothing
to show for it — see above. `settings` and `set` reach BedrockOnLinux's own
settings (`renderer`, `input_backend`, `limit_frame_rate`, `ray_tracing`,
`confine_cursor`, `gamescope`, `xbl_presence`, `warn_offline_play`,
`diagnostics`, `custom_env`), written through its own writer so this and its
command line cannot disagree about what an unset key means.

**Sign-in is the device code here, not a web view.** The extension opens
Microsoft's page in a Qt window and reads the token out of the address it lands
on; there is no window here, so `login` uses the device code instead — eight
characters typed on another device. BedrockOnLinux writes the same token to the
same file with the same function either way, so the rest of it cannot tell which
was used. `sign-in-page` prints the address the extension would open, and
`save-token` takes a token on stdin, if you want to do the web half by hand.

## Arknights: Endfield

```bash
./arknights_endfield.py install                      # dwProton, then the game
./arknights_endfield.py set skip_volatile_check true
./arknights_endfield.py play
./arknights_endfield.py repair                       # re-check every file
```

`set` writes the extension's own `settings.json`, so a setting changed here is
the setting Playrax launches with.

### Mods

The whole 3dmigoto side came across, because it is the reason this game is worth
debugging: the EFMI package, the outside-the-game placement, the `d3dx.ini`
Playrax writes, the prefix registry edits, and the working directory handed to
the game.

```bash
./arknights_endfield.py mods install                 # 3dmigoto libraries + EFMI
./arknights_endfield.py mods on
./arknights_endfield.py mods add ~/Downloads/SomeMod.zip
./arknights_endfield.py mods list
./arknights_endfield.py mods disable SomeMod
./arknights_endfield.py mods option debug_logging on
./arknights_endfield.py mods stage                   # what `play` does, without starting
./arknights_endfield.py mods log                     # 3dmigoto's own log
```

`mods stage` is the one to reach for first. It does exactly what a start does to
the loader and then stops, so afterwards you can read the `d3dx.ini` that was
written, see which files were linked into the loader folder, check that the
game's own folder holds nothing of ours, and look at what went into the prefix's
`user.reg` and `system.reg`. Three things have to be true or the loader is there
and does nothing, and all three are visible at that point:

* `d3dx.ini` names the game as its `[Loader] target`;
* the prefix prefers a native `d3d11` and `d3dcompiler_47`;
* `SafeDllSearchMode` is off in that prefix, which is what puts the working
  directory ahead of `system32` in Wine's DLL search.

`mods on` sets the extension's own `use_xxmi`, and a start loads 3dmigoto only
when that is on *and* the loader is installed — `status` says which half is
missing rather than reporting mods as simply off. With mods off, `launch-command`
runs from the game's folder and the loader is cleared out of it, which is what
Anti-Cheat Expert has to see.
