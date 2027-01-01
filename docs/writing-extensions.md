# Writing a Playrax extension

An extension is a folder. Playrax looks in `~/.local/share/playrax/extensions/`, and
anything there with a `manifest.json` is an extension.

```
my_extension/
    manifest.json      what it is
    __init__.py        what it does
    assets/            its art, its icons, its own look
    locales/           its translations
```

The extensions in this repository are loaded by the same code as yours and get the same API.

## The smallest one that does something

`manifest.json`:

```json
{
  "id": "hello",
  "name": "Hello",
  "version": "1.0.0",
  "api": 3,
  "kind": "tool",
  "description": "Says hello."
}
```

`__init__.py`:

```python
from playrax.api import Extension


class Hello(Extension):
    def activate(self):
        self.api.ui.toolbar_button("star", "Say hello", self.hello)

    def hello(self):
        self.notify("Hello", f"{len(self.api.library.all())} games in the library")
```

Turn it on in **Settings → Extensions**. After an edit, press **Reload** on its row, and the version on disk runs. Playrax does not
have to be restarted.

## The one rule

**Import from `playrax.api` and nowhere else.**

```python
from playrax.api import Extension, require, tr
from playrax.api.run import Step, download, unpack      # doing things
from playrax.api.ui import Card, ToggleRow, label        # Playrax's widgets
from playrax.api import theme, icons                     # for painting your own
from playrax.api.game import GameController              # a whole game
```

`playrax.ui.main_window`, `playrax.core.games` and the other modules of the launcher are renamed and moved between releases. In
`playrax.api` things are added and nothing is taken away, so an extension from today still loads next year.

## Two shapes

A function, for something small:

```python
def setup(api):
    api.ui.toolbar_button("star", "Hello", lambda: api.ui.notify("Hi", "there"))

def teardown():
    ...
```

Or a class, for anything that remembers something:

```python
class Hello(Extension):
    def activate(self): ...
    def deactivate(self): ...
```

Prefer the class. What it remembers lives on `self` and goes when the
extension does; a module-level `_state = {}` outlives being switched off, and
the next load finds the last one's leavings. Playrax finds the class by
itself. If a file defines more than one, say which in the manifest:
`"entry": "__init__.py:Hello"`.

`deactivate` is only for what Playrax cannot see – a thread, a watcher, an
open file. Every button, menu entry, page, tab, filter, theme, command,
protocol handler and event handler you registered is removed for you.

## What you can add

Everything below is a line in `activate`.

### Games

```python
self.api.games.provide(self.games)

def games(self):
    return [{
        "key": "my_game",
        "name": "My Game",
        "platform": "linux",
        "metadata": {"description": "…", "genres": ["Strategy"]},
        "images": {"hero": str(self.asset("hero.jpg")), "icon": str(self.asset("icon.png"))},
        "launch": lambda game: self.api.process.launch(game, ["/usr/bin/mygame"]),
        "status": lambda game: "Ready",
    }]
```

A game that has to be fetched, updated or agreed to before it starts says so,
and Playrax puts the right button where Play would be:

```python
        "state":   lambda game: "missing" if not installed() else "ready",
        "install": lambda game: self.install(game),
        "update":  lambda game: self.update(game),
        "gate":    lambda game: ("Accept the EULA", self.show_eula) if not agreed() else None,
        "tabs":       [("Mods", lambda game, parent: ModsPage(parent))],
        "properties": [("My Game", lambda game, parent: SettingsPage(parent))],
        "actions":    [("Open the folder", lambda game: self.open_folder())],
```

For a game you install and launch, [`GameController`](#a-whole-game-in-one-class)
does all of this for you.

**Say how big it is.** A game extension is a few hundred kilobytes that
fetches tens of gigabytes, so `"install_size"` in the manifest (or on the
controller) is the number people actually need. Write it the way you would
say it – `"45 GB"` – and the store and the game's page both show it before
anything is downloaded.

**Name your own buttons.** "Install" is wrong for a first step that fetches a
runtime and then wants an account, so `"install_label"` and `"update_label"`
replace it on the big button and in the menu. Long labels shrink to fit; they
never draw past the edge.

**And say how big your page is.** A Properties page with a lot in it sets
`preferred_size = (width, height)` and the window opens at that, clamped to
the screen, instead of at the size that suits Playrax's own pages.

### Buttons, menus, tabs, pages, screens

```python
self.api.ui.toolbar_button("dice", "Pick a game", self.roll)
self.api.ui.game_action("Do something", self.do, predicate=lambda g: g.is_steam)
self.api.ui.game_tab("Mods", self.mods_tab, predicate=self.knows)   # on ANY game
self.api.ui.tabs_changed()                                          # knows() answers differently now
self.api.ui.game_page("My Game", self.page)                         # in Properties
self.api.ui.settings_page("My Extension", self.settings)
self.api.ui.sidebar_item("Browser", self.screen, icon="grid")       # a whole screen; with corner_buttons() it has buttons beside the bell
self.api.ui.store_section("My shop", self.shop, catalogue=Shelves(), web=True)
self.api.ui.home_card(self.card, id="progress")                      # on the home button's menu
self.api.ui.console_page("Quests", self.quests, games=True)          # a page in console mode
```

`game_tab` and `game_page` apply to any game, including Steam's – an extension
that recognises a game can give it a tab without the extension that provided
the game knowing anything about it.

A factory is called the first time its page is opened, with a parent, and
never for a screen nobody visits.

### A card on the home menu

The home button of a controller brings up a menu, over a game and in console
mode. `home_card` puts a card on it for the game being played:

```python
from playrax.api.types import HomeCard, HomeRow

def card(self, game):
    if game is None or not self.knows(game):
        return None                                      # nothing to say about that one
    return HomeCard("Quests", "Latest: The Well", "3 / 10", share=0.3, icon="list",
                    rows=lambda: [HomeRow("The Well", "Find the key", dim=True)])
```

`rows` is asked for when somebody looks at it. A `HomeRow` with a `run` can be
pressed, one without is only to be read. The card is asked for on the interface
thread every few seconds while the menu is open, so answer from what is known
already, and call `self.api.ui.home_changed()` when there is news. Pictures are
paths of files, because the menu over a game is drawn by a process of its own.
It takes on the look of the menu's theme by itself. Playrax has this since
2.24: check `hasattr(self.api.ui, "home_card")`, or ask for `"playrax": ">=2.24"`.

Since 2.28 a card can have a square `cover` and buttons of its own. Left and right go
from one to the next, and the `main` one is chosen to begin with:

```python
from playrax.api.types import Control, HomeCard

HomeCard(song.title, song.artist, share=0.4, cover="/path/of/cover.jpg", controls=[
    Control("previous", "Previous", self.previous),
    Control("pause", "Pause", self.pause, main=True),
    Control("next", "Next", self.next),
    Control("list", "Playlists", rows=self.playlists)])      # opens a list instead
```

A `HomeRow` can open another list (`rows`), have a tick (`on`), and be a slider: give it
a `share` and a `turn`, which is called with -1 or 1.

Since 2.29 a card can have a `page` in place of `rows`: the same kind of page as in console
mode, with parts, shelves of covers and something that plays. `name` is what the place is
called then, and `title` what is on just now:

```python
HomeCard(song.title, song.artist, name="My player", icon="music", cover=song.cover, share=0.4,
         playing=True, page=self.quests)
```

### A page in console mode

Say what is on the page, and Playrax paints it in the console theme and lets
people get about in it with a controller:

```python
from playrax.api.types import ConsolePage, ConsoleRow

self.api.ui.console_page("Quests", self.quests, icon="list", games=True,
                         predicate=self.knows, value=lambda game: self.count(game))

def quests(self, game):
    return ConsolePage(game.name, "3 of 10 done", share=0.3, tabs=[
        ("Open", lambda: [ConsoleRow("The Well", "Find the key", run=self.go)]),
        ("Done", lambda: [ConsoleRow("The Gate", dim=True)])])
```

With `games=True` the page is in the options of every game `predicate` says yes
to, and `make` is given that game. Without it the page is in console mode's own
menu, and `make` is given `None`. `value` is a word or two, as in "3 / 10", which
themes write beside the time played.

A page has `rows`, or `tabs` with rows of their own. `cards=True` makes it a wall
of pictures. A row can have a `picture`, a bar (`share`), something to do when it
is pressed (`run`), another page behind it (`page`) and a list for the options
button (`more`). A page is asked for about once a second while it is open, on the
interface thread, so answer from what is known already. `home_changed()` has it
asked again at once.

Since 2.28 there is more to put among the rows. A `ConsolePlayer` is something that
plays, large, with its cover, its bar and round buttons. `look="cover"` on a row, or
`cards="covers"` on the page, makes square pictures. A row with `turn` and `share` is a
slider, and one with `write` brings up the keyboard and is given what was typed:

Words that are to be read, and not a line of a list, are a `ConsoleText("A heading", "A paragraph.")` (Playrax 2.68). They are
large, and the controller goes through them one after the other. A page with one row that has `busy=True` shows a ring going round,
for while something is fetched. `api.ui.open_url` opens a web page inside console mode when somebody is in it.

```python
from playrax.api.types import ConsolePlayer, ConsoleRow, Control

[ConsolePlayer(song.title, song.artist, picture=cover, under=song.album, share=0.4,
               ends=("1:12", "3:05"), turn=self.skip, controls=[Control("pause", "Pause", self.pause, main=True)]),
 ConsoleRow("Volume", value="60 %", share=0.6, turn=self.louder),
 ConsoleRow("Search", text=self.words, write=self.search)]
```

For what cannot be said as a list, return a widget. It is shown as it is, with a
pointer that the controller moves. The tabs a game has in the window are in its
options in console mode that way without your doing anything. Playrax has this
since 2.25: check `hasattr(self.api.ui, "console_page")`.

A row's `look` says how it is shown. Since 2.30 there are `line`, `cover` for a square picture,
`card` for a wide one, `badge` for a small one whose words are written under the wall of them,
and `pill` for a button beside others (`strong=True` for the one most people want). Covers
and cards under a heading are a shelf that goes on to the side. A page with a `picture` has it
large beside its title, and its colour in the background.

### A source of music

The Music extension takes more sources than it comes with. Ask for `music` in your
manifest's `requires`, and bring one along:

```python
from playrax.api import Extension, require
music = require("music")

class Mine(music.Streamed):
    id, name = "mine", "My server"
    def home(self):                                      # on a worker, and so is open and search
        return [music.Shelf("Albums", [music.Thing("7", "album", "Seven", source=self.id)])]
    def open(self, thing):
        return [music.Shelf("", [music.Thing("71", "track", "One", seconds=200, source=self.id)])]
    def address(self, thing):                            # Playrax plays it from there
        return f"https://music.example.com/{thing.id}"

class MyExtension(Extension):
    def activate(self):
        music.add(Mine)
    def deactivate(self):
        music.remove("mine", Mine)
```

It is then in the window, in console mode, on the home menu and in the search. `home` is what it
has to offer. `library` is what is somebody's own, all of it, and goes by the `kind` of the
things: `playlist`, `album`, `artist`, `track` or `station`. Left out, it is what `home` says.
`music.Server` is a `Streamed` with an account, and `music.ServerSettings` the page to
enter it on. A program that plays by itself is a `music.Remote`.

A service that is played by its own website is a `music.Web`. Say where the page is and which
script knows its way about it, and make the extension a `music.WebExtension`:

```python
class Mine(music.Web):
    id, name, letter, colour = "mine", "My service", "M", "#4455cc"
    site = "https://music.example.com/"
    script = Path(__file__).parent / "mine.js"

class MyExtension(music.WebExtension):
    source = Mine
```

The page stays out of sight, and people sign in on it themselves. The script fills in `px.ask`
(`home`, `library`, `open`, `search`), `px.tell` (`play`, `pause`, `next` …), `px.now()` for
what is playing and `px.who()` for whoever is signed in, and ends with `hello(() => …)`, which
is true once the page is there. `extensions/deezer` is a short one to read. Music starts a song
again when a page gets stuck, so say `loading: true` while one is not to be heard yet, and
`{ broken: "why" }` when the page itself has given up. Never get round what a service asks of
people, adverts and subscriptions included, and leave the name of the browser as it is.

### Something that stays over a game

`screen_layer` keeps a small picture of yours over whatever fills the screen. A file of yours
has a class that paints it, and runs in a small process beside Playrax:

```python
# overlay.py
from playrax.api.layer import Layer

class Clock(Layer):
    def wanted(self):                                    # how large it is
        return 160, 50
    def paint(self, p):
        p.setFont(self.lettering(26, bold=True))
        p.setPen(self.colour("text"))
        p.drawText(20, 34, self.said["words"])

# __init__.py
self.layer = self.api.ui.screen_layer("overlay.py:Clock")
self.layer.tell(show=True, at="top-right", margin=(24, 24), words="12:30")
```

It takes no clicks and no keys, and goes when the extension does. Whatever is painted over a
game costs the game a little, so only say something when there is something new. While a game
runs, say `stay=True`: then `show=False` only makes it invisible. Some desktops hold a game up
for half a second whenever something over it is taken away. `available`
is `False` on a desktop where it cannot be done. Needs Playrax 2.31.

### A shop

`store_section` puts a shop into Playrax's store, beside Extensions and Themes.
The factory makes what the window shows. Console mode shows the `catalogue`:

```python
from playrax.api.types import Offer, Shelf

class Shelves:
    def shelves(self):                       # these three are not on the interface thread
        return [Shelf("On sale", [Offer("7", "Seven", price="€5", before="€10", off=50,
                                        picture="https://…", address="https://…")])]
    def find(self, words): ...               # a list of Offer
    def details(self, offer): ...            # the offer, with .about, .facts and .shots
    def game(self, offer): ...               # the game in the library, for one somebody has
```

Every method but `shelves` can be left out. Buying is on the page at `address`,
which console mode opens in your widget with a pointer over it. Say `web=True`
when there is a browser in the widget. What else the widget may have is written
down in `playrax.api.types.StoreSection`.

### Settings

Declare them and Playrax draws the page:

```python
self.config.declare([
    {"key": "keep_days", "type": "int", "default": 7, "min": 1, "max": 90,
     "title": "Keep downloads for", "hint": "Days."},
    {"key": "mode", "type": "choice", "options": ["fast", "careful"], "default": "fast",
     "title": "How to do it"},
])

if self.config.get("mode") == "careful":
    ...
```

Types: `bool`, `int`, `float`, `text`, `choice`, `path`, `folder`, `color`.
They can also live in the manifest's `"settings"`. Register a
`settings_page` instead if you would rather draw it yourself.

`self.config` is the extension's own settings; `self.api.settings` is
Playrax's.

### Events

```python
self.api.events.on("game_started", lambda game: self.log.info("%s", game.name))
self.api.events.on("pre_launch", lambda game: False)          # veto: stops the launch
self.api.events.on("launch_plan", self.change)                # filter: changes the command

def change(self, plan, game):
    return plan.wrap("gamemoderun").set_env(MANGOHUD="1")
```

Three kinds. **Notify** tells you. **Veto** (`pre_launch`, `game_stopping`)
stops what was about to happen if a handler returns `False`. **Filter**
(`launch_plan`, `game_metadata`, `game_artwork`) passes a value through every
handler in turn; return a new one or `None` to leave it.

`api.events.names()` lists them all. You can emit your own too – name it after
your extension, `"my_ext.something"`, and another extension can listen for it.

A handler that touches a widget needs `until=` that widget, or it will outlive
it and keep being called on something that is not there:

```python
api.events.on("game_started", lambda *_: self.refresh(), until=self)
api.events.on("game_stopped", self.refresh)      # a bound method says so itself
```

### Background work

```python
from playrax.api.run import Step, download, unpack

def fetch(progress):
    archive = download(URL, dest, progress, text="Getting it", checksum=DIGEST)
    unpack(archive, folder, progress)
    progress.line("done")           # to the job log

self.api.jobs.start(game, "Installing", [Step("Downloading", fetch)],
                    on_success=self.api.games.changed)
```

Steps run off the interface thread with the progress in place of the game's
Play button, so the person carries on using Playrax while it runs. `progress`
raises if they press cancel, so you do not have to check.

### Metadata, artwork, runners, themes, filters

```python
self.api.metadata.provide(lambda game: {"description": "…", "genres": ["RPG"]})
self.api.artwork.provide(lambda game, kind: url_for(game, kind), kinds=("hero",))
self.api.runners.provide(self.my_runners)
self.api.themes.add_folder(self.dir / "themes")
self.api.library.filter(LibraryFilter(id="unplayed", title="Never played",
                                      matches=lambda g: self.api.library.playtime(g) == 0))
```

Extension providers are asked before Playrax's own sources, so an extension
that knows a game properly beats a guess made from the title.

### Commands and links

```python
self.api.commands.add("roll", "Pick a random game", self.roll, shortcut="Ctrl+Shift+R")
self.api.protocol.handle("mystore", self.open_link)     # playrax://mystore/…
```

## A whole game in one class

Most game extensions are one game: some art, whether it is installed, the
steps that install it, and how it starts. `GameController` turns that into
Playrax's library entry, its Play/Install/Update button, its background
download and its Properties page.

```python
from playrax.api import Extension
from playrax.api.game import GameController
from playrax.api.run import GameSpec, Step, download, unpack


class MyGame(GameController):
    ext_id = "my_game"
    requires = ("7z",)                       # host commands the install needs
    spec = GameSpec(key="my_game", name="My Game", description="…",
                    genres=("Strategy",), release_year=2024)

    def installed(self):
        return (self.game_folder.root / "game.bin").exists()

    def install_steps(self, ask):
        folder = ask.folder("Where should it go?")
        if folder is None:
            return []
        def work(progress):
            archive = download(URL, folder / "game.zip", progress)
            unpack(archive, folder, progress)
        return [Step("Downloading", work)]

    def launch_spec(self):
        return [str(self.game_folder.root / "game.bin")], {}, str(self.game_folder.root)


class MyGameExtension(Extension):
    def activate(self):
        MyGame(folder=self.dir).setup(self.api)
```

`ask` asks its questions *before* the work starts, so nothing blocks half way
through a download. `FlatpakGameController` covers a game from Flathub and
`WindowsInstallerGameController` a Windows game with its own installer under
Proton – both need only a few lines.

Two pages come with it in Properties: **Setup**, and **Launch** with what every
other game has – GameMode, MangoHud, Gamescope, arguments, variables. Set
`launch_options = False` if they would mean nothing to your game.

`update_waiting` is asked off the interface thread and its answer is
remembered, so it is where to ask the game's servers. Answer whether there *is*
something newer, not whether it is time to look.

## Browsing for mods

A game whose mods live on a website gets Playrax's own browser for them: a
search, a list, a page about each with its pictures, a queue for what somebody
wants, and a look at what it all comes to before anything is installed. You say
where the mods come from and what installing one means.

```python
from playrax.api.browser import BrowserDialog, Catalogue, Entry, Found, Page, Release

class Mods(Catalogue):
    prompt = "Search mods…"

    def search(self, query):
        hits = get_json(URL, q=query.text, skip=query.offset, take=query.limit)
        return Found([Entry(h["id"], h["name"], h["summary"], icon=h["icon"]) for h in hits["items"]],
                     hits["total"])

    def open(self, entry, query):
        mod = get_json(f"{URL}/{entry.id}")
        return Page(mod["description"], markdown=True,
                    releases=[Release(r["id"], r["version"], data=r) for r in mod["files"]])

    def installed(self):
        return {mod_id: release_id for ...}

    def install(self, entry, release, progress):
        download(release.data["url"], self.folder / release.data["name"], progress)

BrowserDialog("Mods", Mods(), self.api.window).exec()
```

Where mods need each other, write `plan` too. It is given the whole queue at
once and answers with a `Plan`: an `Item` for each thing to install, with
`needed_by` for the ones that come along, and `problems` for what will not
work. A catalogue that would rather have everything fetched before it changes
anything writes `install_all` instead of `install`:

```python
    def plan(self, chosen, progress):
        plan = Plan([Item(entry, release or self.newest(entry)) for entry, release in chosen])
        for item in list(plan.items):
            for need in self.needs(item.release):
                plan.items.append(Item(need.entry, need.release, needed_by=[item.entry.id]))
        return plan
```

`search`, `open`, `installed`, `plan`, `install`, `install_all` and `remove` are
called on a worker thread, so they can take their time and must not touch a widget. `filters` and
`sorts` add the menus beside the search box. A `Browser(catalogue, pick=True)`
is the same thing as a widget that only chooses. The Minecraft and Vintage
Story extensions are the two to read.

## Instances

A game that is really several – instances, profiles, servers – gets tiles in
sections the player makes and drags about. Say what the tiles are and where
the order is kept:

```python
from playrax.api.board import Board, Card, Sections

self.order = Sections(lambda: self.config.get("layout"), lambda found: self.config.set("layout", found),
                      lambda: [i.id for i in self.instances()])
board = Board(self.order, lambda: [Card(i.id, i.name, i.version) for i in self.instances()], parent,
              new_text="New instance", state=lambda: (self.selected().id, self.running()))
board.play_clicked.connect(self.play)
```

Console mode reads the board and shows it as a list. When the board is the
game's `default_tab`, pressing the game there asks what to play first. What it
does then is what `activated` and `menu_requested` are connected to.

Call `board.refresh()` when something has changed. A tile nobody has put
anywhere is loose, and there is a section for those only while there are any.

## Sharing code between extensions

An extension with `"kind": "library"` exists for other extensions. It adds no
games and no UI, needs no entry point, and is loaded because something asked
for it – being switched off does not stop it, since on its own it does
nothing.

```json
{"id": "my_game", "requires": ["migoto_mods"]}
```

```python
from playrax.api import require

migoto = require("migoto_mods")
loader = migoto.ModLoader("GIMI", MIGOTO_DIR, GAME_DIR)
```

Requirements load first, only one copy of a library is ever loaded however
many extensions ask for it, a version can be required
(`{"id": "migoto_mods", "version": ">=3.0"}`), and Playrax refuses to remove
one that something still needs. `migoto_mods` in this repository is a real
one, shared by five games. A class deriving from `Extension` in a library is a
base for others to build on – `anime_games` has one – and is not started
unless the library's `entry` names it.

## Looking like the rest of the app

```python
from playrax.api.ui import Card, ToggleRow, button, label
from playrax.api import theme, icons
```

Use these and your pages follow whatever theme the person picked, down to the
shape of the buttons and what a chosen row looks like.

A widget that paints itself reads the colours **inside `paintEvent`**:

```python
def paintEvent(self, event):
    t = theme.current()
    r = t.round(9)                            # square, in a theme that squares everything
    painter.setBrush(t.c("raised"))
    painter.drawRoundedRect(self.rect(), r, r)
    painter.setPen(t.c("text_muted"))
    painter.setFont(theme.font(9))
    painter.drawText(12, 20, t.head("Playtime"))   # in capitals, if the theme has them
```

A list that paints its own rows gets the theme's from
`theme.paint_row(painter, t, box, selected=…, hovered=…, current=…)`, which
returns the colour to write in. A widget that needs a stylesheet of its own gets
it from `theme.styled(widget, lambda t: f"color: {t.warning};")`, which writes it
again whenever the theme changes.

Never copy a hex value into a stylesheet of your own, and never keep the
result of `theme.current()` – then your page is the one thing that does not
change when the person changes theme. `theme.on_change(callback)` is for
anything that has to be rebuilt rather than repainted.

An extension that should *not* follow the theme says so in its manifest:
`"theming": false` for Playrax's own look, or an object with a look of its own.
`theme.current()` answers with that inside the extension, and Playrax's widgets
wear it on the extension's pages and dialogs. The rest of the launcher is not
touched.

## Languages

Everything somebody reads belongs in `locales/`, in one file for each language:

```
locales/en.json
locales/es.json
```

```json
{
  "_language_name": "English",
  "_lang_code": "en",
  "about.description": "A dice that picks something to play.",
  "dice_pick": "Pick a game",
  "dice_found": "{n} games to choose from"
}
```

```python
from playrax.api import tr

self.api.ui.toolbar_button("dice", tr("dice_pick"), self.roll)
self.notify(tr("dice_pick"), tr("dice_found", n=12))
```

* English is the one the others are translated from. A sentence that a language does not have is shown in English.
* All extensions share one list, and Playrax's own words win. Begin your keys with something of yours: `dice_pick`, not `pick`.
* `{n}` is filled in from what you hand to `tr()`. Use names in them and whole sentences around them, because other languages put the
  words in another order.
* Keys that begin with `about.` are for the store and Settings: `about.name`, `about.description` and `about.status_note`. In English
  they say the same as the manifest.
* The files are read before your code is, so `tr()` also works at the top of a module. That needs `"playrax": ">=2.70"`.
* Log lines stay in English. They are for whoever helps with a problem.
* To see another language while you write, choose it in **Settings → General** and press **Reload**.

Playrax shows people on every extension whether it speaks their language. It counts the keys: at 90 per cent and more it is
translated, and below that it says how much. `tools/check_extensions.py` finds keys that are missing in English and `{places}` that do
not match.

## When something goes wrong

An extension that raises is logged against its own name and skipped – it never
takes a menu, a page or the app down with it. One that keeps raising is shut
out for the rest of the session and the person is told. Your errors are yours;
everybody else keeps working.

`~/.local/state/playrax/logs/playrax.log` has the traceback, and a job's whole
output is kept beside it in `job-<game>.log`.

## Publishing

Put it in a repository with an `index.json` – see
[source-format.md](source-format.md) – and anyone can follow your source
from **Settings → Extensions → Sources**. Or open a pull request here.
