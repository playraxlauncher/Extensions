# Hosting your own extension source

A source is one JSON file at an https address, and Playrax follows as many as you
like. Yours is in the same store as the official one. Two things are different:
everything from it is marked **Unofficial**, and Playrax asks people whether they
are sure before it installs any of it.

**Settings → Extensions → Sources → Add**, paste the address of your
`index.json`, and it is in the store beside everything else.

## The file

```json
{
  "name": "My extensions",
  "description": "A line about what is here.",
  "homepage": "https://github.com/me/my-extensions",
  "extensions": [
    {
      "id": "my_game",
      "name": "My Game",
      "version": "1.2.0",
      "kind": "game",
      "summary": "One line for the card.",
      "description": "The longer text on the extension's page.",
      "author": "Someone",
      "license": "MIT",
      "homepage": "https://example.com",
      "repository": "https://github.com/me/my-game",
      "tags": ["Strategy"],
      "icon": "extensions/my_game/assets/icon.png",
      "banner": "extensions/my_game/assets/hero.jpg",
      "screenshots": ["shots/1.jpg"],
      "playrax": ">=2.1",
      "requires": ["some_library"],
      "download": "dist/my_game-1.2.0.zip",
      "sha256": "4f3c…",
      "size": 1234567,
      "languages": {"en": 100, "es": 84},
      "translations": {"es": {"name": "Mi juego", "description": "…", "summary": "…"}},
      "updated": "2026-05-01"
    }
  ]
}
```

Only `id`, `name`, `version` and `download` are required. Publish `sha256` as well: Playrax checks it and refuses a download that
does not match.

`languages` says how much of it is translated, in per cent, and the store shows people whether theirs is among them.
`translations` is what the store shows in those languages. `tools/build_index.py` fills in both from the extension's `locales/`.

`thumb` is an optional small version of the banner, about 720 pixels wide. The store and the website use it for their lists, so they don't
have to load every full banner.

Relative `icon`, `banner`, `thumb`, `screenshots` and `download` paths are resolved
against the index's own address, so a source can be a folder of files
next to its index, as this repository is.

## The archive

A zip with the extension's folder inside it, or its files at the top level.
Either works; Playrax finds the `manifest.json` and unpacks the folder it sits
in. Nothing outside that folder is written, and `..` inside the archive is
ignored.

`tools/build_index.py` in this repository builds both the index and the
archives. An archive whose contents have not changed is left as it is, so its
checksum does not churn, and `--check` says whether anything is out of date
without touching a file. Copy it.

## Download counts

Optional. If your archives are attached to releases on GitHub, GitHub counts the downloads, and Playrax and the website can show them
and sort by them.

- `release` in an entry is the address of the same archive on a releases page. Playrax tries it first and falls back to `download`.
  Both have to match `sha256`.
- `"downloads": "downloads.json"` at the top of the index names a file with the totals, next to the index:

  ```json
  {"counted": "2027-01-01", "items": {"my_game": {"downloads": 128, "updated": "2026-12-30"}}}
  ```

`tools/releases.py publish` creates a release for every new version, and `tools/releases.py count` writes that file. The workflows in
`.github/workflows` run both. Updates count as downloads. For unofficial sources, Playrax says that the number comes from the source.

## Serving it

Anywhere that serves plain files over https. GitHub raw works, and is what
this repository uses:

```
https://raw.githubusercontent.com/<you>/<repo>/main/index.json
```

Playrax keeps a copy of what it last fetched and re-reads it for six hours, so
a source being briefly unreachable does not empty the store; **Refresh** in
the store asks again straight away.

## What yours cannot do

* Call itself official. Playrax goes by the address an index came from. What the
  index says about itself makes no difference.
* Take over an official extension. An entry with the id of an official one is
  ignored, whatever its version is.
* Update what came from elsewhere. An installed extension is updated from the
  source it was installed from, or from the official one.

## An Install button on your own page

Link to `playrax://store/extensions/<id>?source=<address of your index.json>`. Playrax opens its store at that extension and asks before it
installs anything. If the user doesn't follow your source yet, this only works for listed sources: Playrax offers to follow it first.

## Being offered in every Playrax

The official source keeps a list of other people's, and Playrax shows it under
**Sources** with a **Follow** button.
[CONTRIBUTING.md](../CONTRIBUTING.md#having-your-source-listed) says what it
takes and how to ask.

`tools/check_source.py` goes over an index the way we would, and runs nothing:

```bash
python3 tools/check_source.py https://raw.githubusercontent.com/you/yours/main/index.json
```

## What people are trusting

An extension is Python running inside Playrax with the permissions of whoever
started it. A source is a list of such programs. Say who you are in `author`,
point `repository` at code people can read, and publish checksums.
