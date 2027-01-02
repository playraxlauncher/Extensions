# The `api` object

Everything an extension can do hangs off the one object it is handed. In a
class that is `self.api`; in a `setup(api)` function it is the argument.

```python
api.id  api.name  api.version  api.manifest      what this extension is
api.dir                                          its folder, with its assets
api.data_dir                                     somewhere to keep things
api.log                                          a logger named after it
api.tr(key, **kwargs)                            translations
api.settings                                     Playrax's settings
api.paths                                        every folder Playrax uses
api.app  api.window                              the running application. Changes without notice
```

`api.app` and `api.window` are the launcher itself. They are there for the
thing nobody thought of, they are not a stable interface, and an extension
that reaches for them is on its own when they change. Everything below is.

---

## `api.games` – putting games in the library

| | |
|---|---|
| `provide(fn, *, id="", order=0)` | Register a source of games. `fn()` returns a list of game specs. Called on every refresh, so keep it cheap. |
| `provide(GameProvider(games=fn, source="My Store", icon="bag"))` | The same for a store. With a `source`, its games are listed under that name beside Steam and Playrax, in the filters and in themes. |
| `changed()` | The games are not what they were – rebuild the library. |
| `updated(game)` | One game has moved on. Redraws its row, and its page if it is open, from whatever `state`, `gate` and `status` now answer. |
| `mine()` | This extension's games, as they are in the library now. |
| `find(key)` | One of them, by the `key` it was given. |

### A game spec

```python
{
  "key": "unique-within-this-extension",
  "name": "My Game",
  "platform": "linux",                       # or "windows"
  "metadata": {"description": …, "genres": [...], "developers": [...],
               "release_year": 2024},
  "images": {"hero": path, "logo": path, "icon": path, "cover": path,
             "logo_anchor_x": .5, "logo_anchor_y": .45, "logo_scale": .42},
  "launch": callable(game),                  # the Play button
  "status": callable(game) -> str,           # the small line under it
  "save_state": callable(game) -> (kind, store, more) | None,   # where its save is (2.77), shown with the facts on its page; kind is one of
                                             # "cloud", "waiting", "newer", "busy", "asks", "wrong", "off". Say games.updated(game) when it changes
  "save_cloud": callable(game) -> (kind, store),   # whether the store keeps saves of it online (2.78): "yes", "no", "off" or "" for not known
  "save_sync": callable(game),               # brings both together now, offered where its save is shown (2.78)
  "proton_name": callable() -> str,          # what it is started with, where that is not one of Playrax's own (2.78). It may be slow
  "proton_newer": callable(progress),        # fetches a newer one, offered when the game would end by itself with an old one (2.78)
  "use_proton": callable(runner_id),         # keeps another one of Playrax's own for it (2.78)
  "tabs": [(title, factory(game, parent))],
  "properties": [(title, factory(game, parent))],
  "actions": [(label, callable(game))],
  "size_path": "/where/it/is",               # for the size shown on its page
  "movable": True,                           # its folder in paths.INSTALLED_GAMES_DIR may become a link to another drive (2.17)
  "move_to": lambda game, folder: ...,       # or move it yourself, into this folder (2.17)
  "prefix": "/its/proton/folder",            # the folder with pfx in it. With it a Windows game gets installers, Windows parts and their check before a start
  "proton_version": "GE-Proton10-34",        # what was chosen to run it with, if anything (2.77)
  "program": "/where/game.exe",              # or a callable: its program, to see what of Windows it wants (2.77)
  "uses_prefix": "/its/wine/prefix",         # so that Settings, Storage knows that it is needed (2.17)
  "size": 734003200,                         # or the bytes themselves, for a game that is one file among many
  "art_name": "Tetris (Game Boy)",           # what its pictures are kept under, if its name is not only its own
  "time_name": "Tetris (Game Boy)",          # the same for the hours played
  "stands_for": "steam:620",                 # a Steam game that is not installed: Steam's own takes its place once it is
  "runner_label": "GE-Proton10-34",          # what it is actually run with

  # a game that has to be fetched, updated or agreed to first
  "state":   callable(game) -> "ready" | "missing" | "update",
  "install": callable(game),
  "update":  callable(game),
  "gate":    callable(game) -> (label, callable(game)) | None,
}
```

`install`, `update` and `gate` normally hand their work to `api.jobs.start`,
so the download runs in the background with its progress on the game's page.
A game whose `state` is `missing` is listed under "Not installed", and one
with `update` gets a sign for it, in every theme.

`platform` is the *game's*, not the launcher's. A Windows build run under
Proton is `windows` even when the thing Playrax starts is a Linux binary that
runs Wine itself – saying `linux` because of that is how a Windows game came
to be described on its page as native. Say which Proton or Wine build with
`runner_label`, and the page reads "Windows (GE-Proton10-34)".

A `GameController` has all three as methods to fill in – `platform`,
`runner_label()` and `version()` – and writes the status line itself from
them, so every game says where it stands and which build in the same words:

```python
class MyGame(GameController):
    platform = "windows"

    def version(self):       return read_the_installed_version()
    def runner_label(self):  return "dwproton-11.0-13-x86_64"
    # -> "Ready to play · 5.2.0"   ·   "Windows (dwproton-11.0-13-x86_64)"
```

Override `status_text()` only for something this cannot say – a game that
needs signing in to first, say – and call `super().status_text()` for the
ordinary case.

---

## `api.library` – reading the library

| | |
|---|---|
| `all()` / `get(id)` / `find(name)` / `search(text)` | Every game, whoever provided it. |
| `visible()` | What the panel is showing, search and filters applied. |
| `selected()` | The game on screen. |
| `refresh()` | Rebuild it now. |
| `is_favorite(g)` / `set_favorite(g, v)` | |
| `is_hidden(g)` / `set_hidden(g, v)` | |
| `collections()` / `collections_of(g)` / `set_in_collection(g, name, v)` | |
| `playtime(g)` | Seconds, as far as Playrax knows. |
| `last_played(g)` | A timestamp. |
| `filter(LibraryFilter(...))` | Another way to narrow the library, beside Playrax's own. |

---

## `api.ui` – the interface

### Contributing

| | |
|---|---|
| `toolbar_button(icon, tooltip, cb, *, id, order, menu)` | Beside the search box. |
| `game_action(label, cb, *, predicate, icon, id, order)` | In a game's right-click menu. |
| `game_tab(title, factory, *, predicate, id, order)` | A tab on a game's page – **any** game. |
| `tabs_changed()` | A tab's `predicate` answers differently now: ask again. |
| `game_page(title, factory, *, predicate, icon, id, order)` | A page in a game's Properties. |
| `settings_page(title, factory, *, icon, id, order)` | A page in Settings. |
| `sidebar_item(title, factory, *, icon, id, order, badge, web)` | A whole screen, reached from the main window. `web` says that there will be a browser in it: since 2.35. |
| `badges_changed()` | Have every `badge` asked again. Safe from any thread. Since 2.35. |
| `glyph(file)` | A drawing of your own for any `icon`: an SVG in one colour, which takes the colour of the icons beside it. Since 2.36. |
| `mark(letters, colour)` | A letter or two on a coloured spot, for any `icon`. For a service beside others of its kind. Since 2.36. |
| `sign_in(id, name, who, run, *, icon, text, website, website_waits)` | How somebody signs in here. The first start of Playrax offers it for what was chosen. `who()` is who is signed in, or `""`. Playrax 2.69. |
| `store_section(title, factory, *, icon, id, order, catalogue, web)` | A shop in Playrax's store, beside Extensions and Themes. |
| `home_card(make, *, id, order)` | A place on the menu of the controller's home button. `make(game)` returns a `HomeCard` or `None`. Since 2.24. A `cover`, `controls` and lists in its list: since 2.28. A whole `page`: since 2.29. |
| `console_page(title, make, *, icon, games, predicate, value, id, order)` | A page in console mode. Without `games` it is in the menu, unless `ConsoleScreen(menu=False)` says that it is opened from somewhere else (2.70). `make(game)` returns a `ConsolePage` or a widget. Since 2.25. `ConsolePlayer`, square covers, sliders and text to type: since 2.28. Shelves, badges, pills, a `picture` and a `value`: since 2.30. `ConsoleMessage` for what people wrote, `ends`, and `write` for a page that can be written on: since 2.33. |
| `game_key(id, title, down, *, up, keys, anywhere, when)` | Keys that are heard while a game has the keyboard. They are in Settings → Controls and can be changed there. `when()` says whether they do anything now, and until then the game keeps them. Since 2.33. |
| `game_keys_changed()` | Have every `when` asked again. Safe from any thread. |
| `home_changed()` | A `home_card` or a `console_page` has something else to say. Safe from any thread. |
| `open_store(id, address)` | Open the store, at a section of yours and an address in it. |
| `screen_layer(painter, *, id)` | Something small of yours that stays over a game. `painter` is a file and a class in it: see `playrax.api.layer`. Since 2.31. |
| `region(slot, factory, *, id, order, predicate, replace)` | Something of yours in a named place of Playrax's own window. `playrax.api.SLOTS` lists the places. |

Factories are `(parent) -> QWidget`, or `(game, parent) -> QWidget` where a
game is in play, and are called the first time the page is opened – a tab
nobody opens is never built, so it may do its looking-up in its constructor.

### Talking to the person

`notify(title, message, action=, key=)` · `notice(key, title, message, kind=, action=, standing=)` ·
`withdraw(key)` · `toast(text, kind)` · `alert(title, text, kind=)` ·
`confirm(title, text)` · `ask_text(...)` · `ask_file(...)` · `ask_folder(...)` ·
`ask_choice(...)` · `open_url(url)` · `open_path(path)`

In console mode `open_url` shows a web page in Playrax. A few websites refuse its browser. `in_console` says whether that is where
somebody is, for an extension that has a second address to offer. Since 2.70

`notify` is a desktop notification *and* a line in Playrax's own notifications,
in the top right. `notice` is only the latter, for something that does not
deserve to interrupt. Both take `action=(label, callback)` for a button, so that somebody can do something about it.

`standing=True` is for something that is *true* rather than something that
*happened* ("this game has an update"): saying it again does not make it unread
again, and `withdraw(key)` takes it back when it stops being true.

Playrax fills the same list itself: every running download with its progress,
every install or update as it finishes or fails, every game whose `state` says
`update`, and every extension a source has published a newer version of.

### Moving about

`select_game(game)` · `show_page(item_id)` · `open_settings(page=None)`

### Looks

`theme` (the colours in use – read at paint time, never keep) ·
`icon(name, size, color)` · `widgets()`

---

## `api.events` – what Playrax says, and what you can say back

```python
api.events.on(event, callback, *, priority=0, once=False, until=None)  # also a decorator
api.events.once(event, callback)
api.events.off(event, callback=None)
api.events.emit("my_ext.thing_happened", …)                 # your own
api.events.names()                                          # all of them
```

Lower priority runs first, so `priority=-100` gets the first word.

**A handler on a widget must not outlive it.** A Qt connection dies with the
object it was made on; an event handler does not, so a page rebuilt three
times leaves three handlers calling into widgets that are gone. Say which
widget it belongs to:

```python
api.events.on("game_started", lambda *_: self.refresh(), until=self)
api.events.on("game_stopped", self.refresh)      # a bound method says so itself
```

`until` is only needed for a lambda closing over a widget. A bound method of a
QObject is recognised on its own.

| Event | Handler gets | |
|---|---|---|
| `app_started` | nothing | the window is up and the library has loaded once |
| `app_quit` | nothing | |
| `library_loading` / `library_loaded` | `(games)` | |
| `game_selected` | `(game \| None)` | |
| `game_added` / `game_removed` | `(game)` | |
| `game_updated` | `(game, what)` | `artwork`, `metadata` or `state` |
| **`pre_launch`** | `(game)` | **veto** – return `False` to stop it |
| **`launch_plan`** | `(plan, game)` | **filter** – change the command, env or cwd |
| `game_started` | `(game)` | |
| **`game_stopping`** | `(game)` | **veto** |
| `game_stopped` | `(game, code, seconds)` | |
| `launch_failed` | `(game, message)` | |
| `game_installing` / `game_installed` / `game_uninstalled` | `(game)` | |
| `job_started` / `job_finished` | `(key, …)` | |
| **`game_metadata`** | `(metadata, game)` | **filter** |
| **`game_artwork`** | `(images, game)` | **filter** |
| `settings_changed` | `(values, changed)` | |
| `theme_changed` | `(theme)` | |
| `language_changed` | `(code)` | |
| `extension_loaded` / `extension_unloaded` | | |
| `window_shown` / `window_hidden` | nothing | |

A `LaunchPlan` has `cmd`, `env`, `cwd`, `in_terminal`, `track_playtime`, and
`wrap(*prefix)` / `set_env(**values)` for the two things you usually want.

---

## `api.jobs` – background work

| | |
|---|---|
| `start(game, title, steps, *, on_success, on_error)` | Progress replaces the game's Play button. `False` if it is already busy. |
| `start_task(key, title, steps, …)` | The same, for work that is not about a game. |
| `state(game)` / `running(game)` / `cancel(game)` / `output(game)` | |
| `run_async(fn, *args, on_done=, on_error=, until=)` | Off the interface thread; callbacks come back on it. With `until=self` in a page, an answer that comes after the page was closed is dropped. |

A `Step(title, run)` gets a `Progress`: `progress.text(what, done, total)`,
`progress.line(text)` for the log, and it raises if the person cancels – so
you do not have to check.

Code of yours that is already off the interface thread, and has something to
show, hands it over with `playrax.api.on_gui(fn, *args)`.

---

## `api.process` – starting and stopping things

| | |
|---|---|
| `launch(game, cmd, env=, cwd=, in_terminal=, track_playtime=, output_filter=, runner=, wineprefix=)` | Run a command *as* this game. `runner` and `wineprefix` are for a Windows game a helper of yours starts, so that Stop knows what to end. |
| `play(game)` | Do whatever the big button would do – Play, Install, Update, or the gate. For an extension with its own list of things to start. |
| `is_running(game)` · `running()` · `stop(game)` | |
| `busy(game)` | Running, getting ready, or installing – anything under way. |
| `preparing(game, text, cancel=)` · `preparing_text(game)` | The line under a busy Play button. With `cancel` the button says Stop, and pressing it calls that. |
| `failed(game, message)` | Report a launch that could not start. |
| `run_detached(cmd, env)` | Something Playrax does not track at all. |
| `run_aside(cmd, window, env, *, seconds)` | The same, with its window out of sight. `window` is its class. On Hyprland; elsewhere it opens as always. Since 2.28. |
| `show_window(window)` | Bring a program's window to the front, by its class. `False` where that is not possible. Since 2.28. |

Anything launched this way is tracked, timed, logged and stoppable like any
other game, and goes through the `launch_plan` filter first.

---

## `api.storage` and `api.config`

```python
api.storage.dir  api.storage.cache_dir  api.storage.path(*parts)
api.storage.load(name, default)   api.storage.save(name, data)
api.storage.store(name)           # a JsonStore, for something edited often
api.storage.read_text / write_text / clear
```

```python
api.config.declare([...])   api.config.schema()   api.config.defaults()
api.config.get(key, default)   api.config.set(key, value)   api.config.update({...})
api.config.all()   api.config.reset()   api.config.on_change(cb)
api.config[key]                 # and api.config[key] = value
```

`api.config` is the extension's settings, with a Settings page built from
them. `declare([...], icon=…)` gives that page an icon, and an extension that
draws a page of its own can put the same controls on it with
`api.config.form()`: both since 2.36. `api.settings` is Playrax's own.

---

## The rest

| | |
|---|---|
| `api.net` | `download(url, dest, progress, checksum=)` · `get_json(url)` · `unpack(archive, dest, progress)` · `run(cmd, progress)` |
| `api.themes` | `add(ThemeDef(...))` · `add_folder(path)` · `apply(key)` |
| `api.metadata` | `provide(fn)` – `fn(game)` returns a dict or `None` · `search_steam(title)` · `search_igdb(title)` |
| `api.artwork` | `provide(fn, kinds=(...))` – `fn(game, kind)` returns a URL, a path or `None`. An `ArtworkProvider` with `last=True` is only asked when SteamGridDB has nothing · `forget(games)` throws away what was fetched and looks again |
| `api.runners` | `provide(fn)` · `all()` · `default()` · `resolve(id)` |
| `api.commands` | `add(id, title, cb, *, shortcut=, when=)` · `run(id)` · `all()` |
| `api.protocol` | `handle(name, cb)` – `playrax://<name>/…` |
| `api.i18n` | `add_folder(path)` · `tr(key)` · `language` |
| `api.extensions` | `require(id)` · `optional(id)` · `get(id)` · `all()` · `installed(id)` · `loaded(id)` |

Extension metadata and artwork providers are asked **before** Playrax's own
sources, so an extension that knows a game properly beats a guess made from
the title.

---

[api-index.md](api-index.md) has every call and every module on one page. It is generated from Playrax's source.

---

## The modules

```python
from playrax.api import Extension, require, tr, paths, run_async, on_gui, read_json, write_json
from playrax.api.types import GameProvider, ToolbarButton, ThemeDef, LibraryFilter, …
from playrax.api.run import Step, Progress, download, unpack, run, GameSpec, InstalledGame, …
from playrax.api.ui import Card, ToggleRow, button, label, PlayraxDialog, EnvTable, …
from playrax.api import theme          # theme.current(), theme.font(), theme.on_change()
from playrax.api import icons          # icons.icon(), icons.pixmap(), icons.names()
from playrax.api import anticheat      # anticheat.is_installer(), anticheat.standing(), anticheat.found_in()
from playrax.api.game import GameController, FlatpakGameController, WindowsInstallerGameController
```

A few in `playrax.api.run` worth knowing are there, because most games end up
needing one of them:

| | |
|---|---|
| `download(url, dest, progress, text=, checksum=)` | Carries on from where it was stopped, checks there is room, and takes whichever checksum the publisher gives – MD5, SHA-1, SHA-256 or SHA-512, told apart by length. |
| `unpack(archive, dest, progress)` · `untar(…)` | zip, tar in any compression, 7z, rar. Can be stopped half-way through. |
| `run(cmd, progress, on_line=)` | Output to the job's log; `on_line(text)` sees each line first and returns `True` for one it has dealt with. |
| `ensure_build(family, progress, update=)` | A Proton by family – `"proton-ge"`, `"cachyos"`, `"dwproton"` – shared with every other game that wants it. `installed_build(family)` and `build_update_waiting(family)` go with it. |
| `Tally(progress, total, label)` | One bar for a game that arrives as many files at once. |
| `discrete_gpu_env()` | The variables that put a game on the faster of two graphics cards. |
| `version_key(text)` | Sorts versions the way people mean them: 1.9 before 1.10, a beta before its release. |

A Windows game with EasyAntiCheat or BattlEye needs nothing from you: whichever
extension it is from, Playrax tells Proton where the runtimes are and fetches one
that is missing before the game starts. Only do not run the installers such a
game brings (`anticheat.is_installer(program)` knows them). They are for Windows,
and in a prefix all they do is put up an empty window.

Text made with `label` can be marked and copied. On something that is pressed –
a button, or a widget with a `mousePressEvent` of its own – it is left alone.

A `PlayraxDialog` of yours is a window of its own. With `INSIDE = True` on the
class it lies over Playrax's window instead, which is right for a question and
wrong for an editor somebody keeps open. With `LIVE = True` console mode shows
it as it is, with a pointer, and does not read it as a list. That is for one
with a web page in it.

`theme` and `icons` are what a widget that paints itself needs:

```python
from playrax.api import theme

def paintEvent(self, event):
    t = theme.current()                       # inside paintEvent, never cached
    painter.fillRect(self.rect(), t.c("raised"))
    painter.setFont(theme.font(10, QFont.Weight.Bold))
```

| `playrax.api.theme` | |
|---|---|
| `current()` | The theme this extension is drawn in |
| `of(widget)` | The same, asked of a widget |
| `t.c(name, alpha)` · `t.m(metric)` · `t.s(style)` | A colour, a measure, a choice |
| `t.round(9)` | A corner of nine pixels, as this theme has it |
| `t.head(text)` | A small caption, in capitals if the theme has them |
| `font(size, weight, mono=, display=)` | A font in the theme's families |
| `styled(widget, make)` | A stylesheet written again when the theme changes |
| `paint_row(p, t, box, selected=, hovered=, current=)` | A row of a list, as the theme draws them |
| `on_change(cb)` · `stop_watching(cb)` | Be told |

`playrax.api.events()` and `playrax.api.points()` list every event and every
extension point at runtime, which is the version that cannot go stale.
