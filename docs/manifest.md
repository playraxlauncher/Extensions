# `manifest.json`

The only thing Playrax reads before it runs any of an extension's code, so
everything needed to decide *whether* to run it lives here.

The smallest that works:

```json
{"id": "my_ext", "name": "My Extension", "version": "1.0.0", "api": 3}
```

Everything:

```json
{
  "id": "my_ext",
  "name": "My Extension",
  "version": "1.4.2",
  "api": 3,
  "kind": "tool",
  "entry": "main.py:MyExtension",
  "description": "One or two sentences. The first is the card's summary.",
  "author": "Someone",
  "license": "MIT",
  "homepage": "https://example.com",
  "repository": "https://github.com/someone/my-extension",
  "tags": ["Strategy", "Mods"],
  "keywords": ["modding"],
  "icon": "assets/icon.png",
  "banner": "assets/hero.jpg",
  "platforms": ["linux"],
  "playrax": ">=2.1",
  "python": ">=3.11",
  "requires": ["migoto_mods"],
  "packages": ["requests>=2.28"],
  "capabilities": ["network", "filesystem", "ui"],
  "install_size": "45 GB",
  "default_enabled": true,
  "settings": [
    {"key": "keep_days", "type": "int", "default": 7, "title": "Keep downloads for"}
  ]
}
```

Unknown keys are kept, not rejected, so a manifest written for a later Playrax
still loads on an earlier one.

## Fields

| Field | What it does |
|---|---|
| **`id`** | Its name everywhere: the folder it installs into, its data folder, what `require()` takes. Lowercase letters, digits, `_`, `-`, `.`; 2–64 characters. Reverse-DNS (`com.example.thing`) is fine if you want to be sure nobody collides with you. |
| **`name`** | What a person sees. |
| **`version`** | Dotted. Playrax compares these to find updates, so bump it or nobody gets your change. |
| **`api`** | The extension API you wrote against. `3` is current; `2` still loads. |
| `kind` | `game`, `tool`, `library`, `theme`, `metadata`, `artwork`, `runner`, `source`, `other`. Only `library` changes anything — it is loaded on demand rather than on its own, and is never offered as a choice. The rest are for the person choosing. |
| `entry` | The file to run, and optionally the class in it: `"main.py"` or `"main.py:MyExtension"`. Default `__init__.py`, with the class found by looking. |
| `description` | Its first sentence is the store card's summary; the whole thing is its page. |
| `author`, `license`, `homepage`, `repository` | Shown in the store and in Settings. |
| `tags`, `keywords` | What the store filters and searches on. |
| `icon`, `banner` | Paths inside the extension. Ship them; do not link to somebody's server. The icon is square; the banner is about three times as wide as it is tall, with nothing that matters in its lower half, where the name goes. |
| `platforms` | Refused elsewhere. Only `linux` means anything today. |
| `playrax` | Which Playrax it needs: `">=2.1"`, `">=2.1,<3"`, `"~=2.1"`, `"2.*"`. Refused politely, with the reason, on anything older. |
| `python` | The same, for the interpreter. |
| `requires` | Other extensions. `["migoto_mods"]`, or `[{"id": "migoto_mods", "version": ">=3.0", "optional": true}]`. They load first, and Playrax will not remove one something still needs. |
| `packages` | Third-party Python modules. Checked before loading; if one is missing the extension is not run and the person is told which. Playrax does not install them. |
| `capabilities` | What it will do: `network`, `process`, `filesystem`, `ui`, `library`, `settings`, `shell`. Shown before installing. **Advisory, not enforced** — an extension is Python inside Playrax and can do anything Playrax can. This is honest labelling, not a sandbox. |
| `install_size` | Roughly how much space the thing it installs ends up taking. Written the way you would say it — `"45 GB"`, `"1.5 GB"`, `"900 MB"` — and shown in the store beside the download size and on the game's page before it is fetched. A 400 KB download that pulls down 45 GB has to say so. |
| `default_enabled` | Whether it runs as soon as it is installed. Game extensions usually say `false`, so installing one does not silently add a game. |
| `theming` | How its pages look. Leave it out and they follow the theme the person chose, which is what everything should do that has no reason not to. `false` keeps them in Playrax's own look whatever theme is on. An object is a theme of its own for its pages and nothing else: `{"extends": "obsidian", "accent": "#ff66aa", "metrics": {"radius": 2}}`, in the [format themes use](https://github.com/playraxlauncher/Themes/blob/main/docs/writing-themes.md). |
| `settings` | The settings page Playrax builds for you. Same shape as `api.config.declare`. |

## Version constraints

Used by `playrax`, `python` and `requires`, and they mean what you expect:

| | |
|---|---|
| `">=2.1"` | 2.1 or later |
| `">2.1"` | after 2.1 |
| `"<3"` | before 3 |
| `"==2.1.4"` | exactly |
| `"!=2.1.0"` | anything but |
| `"~=2.1"` | 2.1 or later, below 3 |
| `"2.*"` | any 2.x |
| `">=2.1,<3"` | both |
| `"2.1"` | 2.1 or later |
| *empty* | anything |
