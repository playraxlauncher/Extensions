# Playrax Extensions, for AI assistants

This is the official source of extensions for [Playrax](https://github.com/playraxlauncher/Playrax), a game launcher for Linux.
An extension is a folder with a `manifest.json` and Python code that runs inside Playrax.

Read these before writing one. They are short, and the API is not one you know from somewhere else:

1. [docs/writing-extensions.md](docs/writing-extensions.md), the guide
2. [docs/api-reference.md](docs/api-reference.md), everything `api` has. Do not call what is not in there
3. [docs/manifest.md](docs/manifest.md), every field of the manifest
4. [examples/demonstration_extension](examples/demonstration_extension), a small one that uses nearly all of it

For a game, [docs/games.md](docs/games.md) as well. The closest existing extension is the best thing to copy from: `osu` for a
program with its own releases, `luanti` for one on Flathub, `arknights_endfield` for a Windows game, `gog` for a store,
`navidrome` for a music service.

## Where things are

| | |
|---|---|
| `extensions/<id>/` | One extension, with everything it needs: code, `locales/`, `assets/` |
| `tools/` | `check_extensions.py`, `build_index.py`, `check_source.py`, `releases.py` |
| `tests/` | pytest. They need Playrax checked out next to this repository |
| `index.json`, `dist/`, `thumbs/`, `downloads.json` | Generated. Never edit them by hand. Every new version also becomes a release on GitHub |

## Rules

1. Import from `playrax.api` (and its parts, such as `playrax.api.ui`) and from PySide6. Never from `playrax.core` or
   `playrax.ui`: the checker refuses it. If the API lacks something, say so instead of working around it.
2. Keep state on the `Extension` object, not in module variables. A module variable survives being switched off.
3. Nothing slow in `activate()` or on the interface thread. `self.run_async(fn, on_done=...)`, or `api.jobs` with steps.
4. Every sentence somebody reads is in `locales/en.json` and comes from `tr("key")`. Keys begin with a short name of the
   extension (`gog_sign_in`), because all extensions share one list. Log lines stay in English.
   `about.name` and `about.description` are what the store shows, and have to match the manifest in English.
5. Downloads come from the publisher, over https, checked against a checksum where there is one.
6. Sign-ins and tokens stay in the extension's own data folder. Never log or print them.
7. Ask before deleting anything the extension did not make.
8. Raise `version` in the manifest with every change, or nobody is offered it. If it uses something new in Playrax, raise
   `playrax` too.

## Trying it

```bash
python3 tools/check_extensions.py        # the manifest, the pictures, the words, the imports
python3 -m pytest tests/test_irc.py      # one file
python3 tools/build_index.py             # index.json and dist/, for a maintainer
```

With Playrax next to this folder (`../Playrax`), `PLAYRAX_HOME=/tmp/playrax-try python3 ../Playrax/run.py` starts it with this
copy as its source. **Settings → Extensions → Reload** reads an extension again without a restart.

Tests must not need the network, an account or somebody's own files. Stand in for a server with a function.

## Writing

A description says what the extension does, what it needs, and what is odd about it. No slogans. AI may be used, and is named in
the commit with a `Co-Authored-By` line.

New extensions by other people belong in a repository of their own, which can be listed as a source. Do not open a pull request that
adds one here unless Swight has agreed to it in an issue. [CONTRIBUTING.md](CONTRIBUTING.md) has the rules.
