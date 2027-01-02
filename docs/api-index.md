# Everything in the API

Generated from Playrax's source by `tools/build_api.py` of the website. What is not in here does not exist, or is not for extensions.
[writing-extensions.md](writing-extensions.md) explains how it is used, and [api-reference.md](api-reference.md) goes into the details.

## `api.library`

| Call | What it does |
|---|---|
| `all()` | Every game in the library, hidden ones included. |
| `get(game_id)` | The game with this id, or `None`. |
| `find(name)` | A game by name, case-insensitively. |
| `search(text)` | The games that have `text` in their name. |
| `visible()` | What the library panel is showing – search and filters applied. |
| `selected()` | The game whose page is open, or `None`. |
| `refresh()` | Read the library again and draw it. For when files of a game have changed outside of Playrax. |
| `reload()` | Rebuild the library now and redraw it (same as pressing F5). |
| `is_favorite(game)` | Whether somebody has marked it with the star. |
| `set_favorite(game, value=True)` | Mark it with the star, or take that away. |
| `is_hidden(game)` | Whether it is hidden from the library. |
| `set_hidden(game, value=True)` | Hide it, or show it again. |
| `collections()` | The names of the collections somebody has made. |
| `collections_of(game)` | The names of the collections a game is in. |
| `set_in_collection(game, name, member=True)` | Put a game into a collection, or take it out. The collection is made if there is none of that name. |
| `prefix(game)` | The Wine or Proton prefix a game runs in, whichever kind it is. |
| `prefixes()` | Every prefix Playrax knows about, its own and Steam's. |
| `playtime(game)` | Seconds this game has been played, as far as Playrax knows. |
| `last_played(game)` | When it was last played, in seconds since 1970. 0 for never, or not known. |
| `family(game)` | Whose copy of a Steam game this is, for somebody in a Steam family. |
| `filter(filter_, *, order=0)` | Add a way to narrow the library, beside Playrax's own filters. |
| `is_here(game)` | Whether a game is installed, wherever it is from. |
| `leave_out(rule, *, id='left_out')` | Leave games out of the lists by a rule somebody has switched on: `rule(game)` answers whether. "Show hidden games" shows them all the same, and nothing is changed about the game. Call `redraw` when the rule answers differently from now on. |
| `redraw()` | What is in the list of games may be something else now. |
| `screenshots(provider, *, order=0)` | Say where a game keeps its own pictures: `provider(game)` answers with folders, or with nothing. They are in the gallery then. |
| `saves(provider, *, order=0)` | Say where games save that no list knows: `provider(game)` answers with `{name: folder}`, with `"online"` for a game that keeps everything on its maker's servers, or with nothing. It is asked on a worker. |
| `length(provider, *, order=0)` | Say how long games take: `provider(game)` answers with hours, or with nothing. Suggestions and the backlog go by it. |
| `progress(provider, *, order=0)` | Say how far somebody is with a game's achievements: `provider(game)` answers with `(got, there are)`, or with nothing. A game with all of them is taken to be completed where nothing else was said of it. It is asked often, so it has to be quick. |
| `status(game)` | How far somebody is with a game, and whether that is a guess from their hours rather than what they said. `("", False)` where neither says anything. Since 2.61. |
| `journal(game)` | What somebody has written down about a game: `status` ("backlog", "playing", "paused", "finished", "completed", "endless" or "dropped"), `rating` (1 to 10, which are half stars) and `notes`. Only what there is. |
| `write_journal(game, **values)` | Change that, because somebody has asked for it: `status="completed"`. |
| `importer(importer, *, order=0)` | Have a store's games that another launcher has installed listed under "Import games", with everything else that can be brought over. |

## `api.games`

| Call | What it does |
|---|---|
| `provide(provider, *, id='', order=0)` | Register a source of games. |
| `changed()` | Say that the extension's games are not what they were – rebuild the library. |
| `updated(game)` | Say that one game has moved on – installed, updated, now running. |
| `keep_saves(game)` | Copy a game's save before a folder of its is deleted, whatever somebody has set about backups. Not for the interface's thread. |
| `mine()` | This extension's games, as they are in the library right now. |
| `find(key)` | One of this extension's games by the `key` it was given. |

## `api.ui`

| Call | What it does |
|---|---|
| `toolbar_button(icon, tooltip, callback, *, id='', order=0, menu=None)` | A button beside the library search box. |
| `game_action(label, callback=None, *, predicate=None, icon='puzzle', id='', order=0)` | An entry in a game's right-click menu. |
| `game_tab(title, factory=None, *, predicate=None, id='', order=0)` | A tab on a game's page – on *any* game, not only the extension's own. |
| `tabs_changed()` | Say that a `game_tab` predicate now answers differently for some game. |
| `game_page(title, factory=None, *, predicate=None, icon='', id='', order=0)` | A page in a game's Properties window. |
| `settings_page(title, factory=None, *, icon='puzzle', id='', order=0)` | A page in Settings, under the Extensions heading. |
| `sign_in(id, name='', who=None, run=None, *, icon='user', text='', website=None, website_waits=None)` | Say how somebody signs in here. The first start of Playrax offers it: see `SignIn`. |
| `sign_in_over(entry)` | Take back what `sign_in` returned: there is nothing to sign in to any more, and the extension goes on. |
| `store_section(title, factory=None, *, icon='bag', id='', order=0, catalogue=None, web=False, hosts=())` | A shop in Playrax's store, beside Extensions and Themes. |
| `home_card(make, *, id='', order=0)` | A card on the menu the home button of a controller brings up, over a game and in console mode. |
| `quick_switch(title, get=None, set=None, *, id='', hint='', icon='puzzle', order=0)` | A switch under Overlays in the home menu, for something of yours that lies over a game. |
| `console_page(title, make=None, *, icon='puzzle', games=False, predicate=None, value=None, id='', order=0)` | A page in console mode. |
| `show_console_page(id, game=None)` | Open a `console_page` of this extension's, where console mode is what somebody is using. |
| `home_changed()` | Say that a `home_card` or a `console_page` has something else on it now. Safe to call from any thread. |
| `game_menu(card='', *, hands=False)` | Open the menu of the home button over the game that runs, at your `home_card` with the id `card`. |
| `close_game_menu()` | Close that menu, after something in it that is to be seen in the game. Since 2.61. |
| `game_key(id, title='', down=None, *, up=None, keys=(), anywhere=False, when=None)` | Keys that are heard while a game has the keyboard: `down()` when they are pressed, and `up()` when they are let go of. |
| `game_keys_changed()` | Have the `when` of every `game_key` asked again. Safe to call from any thread. |
| `glyph(file)` | A drawing of the extension's own, for wherever an `icon` is asked for. |
| `mark(letters, colour)` | A letter or two on a round spot of a colour, for wherever an `icon` is asked for: a service, beside others of its kind. |
| `sidebar_item(title, factory=None, *, icon='puzzle', id='', order=0, badge=None, web=False)` | A screen of the extension's own, reached from the main window. |
| `on_pad(widget, callback)` | Hear the controller while `widget` is on the screen and its window is the one in front. |
| `badges_changed()` | Have the `badge` of every `sidebar_item` asked again. Safe to call from any thread. |
| `shell(factory=None, *, id='', name='', description='', order=0, keep_shortcuts=True, preview='')` | Replace Playrax's whole layout with one of the extension's own. |
| `region(slot, factory=None, *, id='', order=0, replace=False, predicate=None)` | Put a widget in a named place in Playrax's own layout. |
| `slots()` | Every place a `region` can go, and what is there. |
| `library_view(factory=None, *, id='', name='', icon='grid', order=0)` | A different way of drawing the list of games. |
| `overlay(factory=None, *, id='', order=0)` | A layer over the whole window – pop-ups, a HUD, a now-playing bar. |
| `shell_host` | What a `shell` needs to be a good host to everything else. |
| `screen_notice(title, text='', *, note='', icon='', sign='', corner='', seconds=0.0, highlight=False)` | A card in the corner of the *screen*, and so over a running game. |
| `screen_layer(painter, *, id='')` | Something small of your own that stays over a game: what is playing, a clock, a frame counter. |
| `screen_notices_available()` | Whether `screen_notice` can actually put one on the screen. |
| `notify(title, message='', *, action=None, key='')` | Tell the person something, in the two places they might look. |
| `notice(key, title, message='', *, kind='info', action=None, standing=False)` | A line in Playrax's notifications, without a desktop notification. |
| `withdraw(key)` | Take back a notice that is no longer true. |
| `status(text='')` | The quiet line at the foot of the library, with its spinner. |
| `toast(text, kind='info', timeout=3500, action=None)` | A small message in the corner of the window. `kind`: info, success, error. |
| `alert(title, text, *, kind='info', details='')` | Say something in a window with one button. `kind` is `info`, `warning` or `error`. |
| `confirm(title, text, *, ok_text='', danger=False)` | Ask a question. `True` for yes. `danger` paints the button red, for what cannot be undone. |
| `ask_text(title, prompt, text='', *, placeholder='')` | Ask for a line of text. `None` when it was called off. |
| `ask_file(title, filters='', start='')` | Have somebody pick a file. `None` when it was called off. `filters` is as Qt writes it: `"Images (*.png *.jpg)"`. |
| `ask_folder(title, start='')` | Have somebody pick a folder. `None` when it was called off. |
| `ask_choice(title, text, options, current=0)` | Have somebody pick one of `options`. `None` when it was called off. |
| `open_link(address)` | Show a web address where it is best seen: in the shop of Playrax's own store whose address it is, and in the person's browser when there is no such shop. `True` when it was a shop. |
| `in_console` | Whether console mode is what somebody is looking at right now. |
| `open_url(url)` | Open an address in the person's browser. In console mode a web page is shown in there, where a controller can use it. |
| `open_path(path)` | Open a file or a folder with the program the desktop has for it. |
| `select_game(game)` | Open the page of a game in the library. Takes the game or its id. |
| `show_page(item_id)` | Open one of this extension's own screens. |
| `open_settings(page=None)` | Open Settings, on the page with this key if there is one. |
| `open_store(item_id='', address='')` | Open Playrax's store, at the `store_section` of this extension that is named, and at `address` in it. |
| `theme` | The colours this extension is drawn in right now – read at paint time, never cached. |
| `icon(name, size=16, color=None)` | One of Playrax's icons, or a QIcon from a path the extension ships. |
| `widgets()` | Playrax's widget set, so an extension's pages look like the rest of the app. |
| `library_view_base()` | The base class for a replacement list of games. |

## `api.events`

| Call | What it does |
|---|---|
| `on(event, callback=None, *, priority=0, once=False, tag='', until=None)` | Listen for `event`. Usable as a decorator:: |
| `once(event, callback=None, *, priority=0, until=None)` | Like `on`, but only the first time. |
| `off(event, callback=None)` | Stop listening. Only needed before the extension is switched off: then it is done for you. |
| `emit(event, *args, **kwargs)` | Emit an event of the extension's own – other extensions can listen for it. |
| `names()` | Every event Playrax emits, and what a handler is given. |

## `api.jobs`

| Call | What it does |
|---|---|
| `start(game, title, steps, *, on_success=None, on_error=None, queue='', pausable=True)` | Run `steps` in the background, with the progress on `game`'s page. |
| `start_task(key, title, steps, *, on_success=None, on_error=None, queue='', pausable=True, about='')` | The same, for work that is not about a game (`key` is any name). |
| `state(game)` | The running job for `game`, or `None`. |
| `running(game)` | Whether there is work going on for a game. |
| `cancel(game)` | Call the work for a game off. It stops at the next thing it reports. |
| `pause(game)` | Have the job for `game` stop where it is. Whatever comes by `progress.check()` waits there. |
| `resume(game)` | Let a paused job go on. |
| `under_way(title, *, percent=None)` | Work of your own that closing Playrax would cut off: `with api.jobs.under_way("Building the pack"):`. |
| `output(game)` | What the work for a game has written so far, as lines. |
| `run_async(fn, *args, on_done=None, on_error=None, **kwargs)` | Run something off the GUI thread; the callbacks come back on it. |

## `api.process`

| Call | What it does |
|---|---|
| `launch(game, cmd, env=None, cwd=None, *, in_terminal=False, track_playtime=True, output_filter=None, runner=None, wineprefix=None)` | Start `cmd` as `game` – logged, timed and stoppable like the rest. |
| `is_running(game)` | Whether a game is running right now. |
| `running()` | The ids of everything that is running. |
| `away()` | Whether a game runs and somebody is not looking at it: they are at their desktop. What would be put over the game is then better said as a desktop notification. `False` where the desktop does not say. |
| `hold_restart(busy)` | Keep Playrax from restarting by itself while `busy()` is true: a song of yours is playing, a call is on. |
| `follow(game, pid)` | Say which program the running `game` really is, where `launch` only started something that waits for it. |
| `stop(game)` | Stop a game and everything it started. |
| `preparing(game, text, cancel=None)` | Show `text` under a busy Play button while getting ready (`None` clears). |
| `preparing_text(game)` | What a game is busy getting ready to do, or `None` if it is not. |
| `busy(game)` | Running, getting ready to run, or installing – anything that is under way. |
| `play(game)` | Do whatever the big button would do for this game. |
| `failed(game, message)` | Report a launch that could not start, the way any launch error is reported. |
| `run_detached(cmd, env=None)` | Start something that Playrax does not track at all. |
| `run_aside(cmd, window, env=None, *, seconds=40.0)` | Start a program that is needed and not looked at, with its window out of sight. |
| `show_window(window)` | Bring a program's window to the front, by its class. `False` where Playrax cannot, or there is none. |

## `api.data`

| Call | What it does |
|---|---|
| `files(title, names, *, id='data', hint='', merge=None, then=None, default=True, order=100)` | The short way: these JSON files of `api.storage` are it. |
| `section(title, export, restore, *, id='data', hint='', default=True, order=100)` | The long way, for what is not a JSON file of yours. |
| `sync(title, run, *, id='sync', hint='')` | A service somebody keeps their games on: it is offered in Settings → Your data with a button beside it. |
| `records()` | What somebody has said and played, a record per game: `id`, `title`, `steam` (its number there, or ""), `status`, `rating` (out of ten, 0 for none), `notes`, `hours`, `last_played` and `changed`. |

## `api.stats`

| Call | What it does |
|---|---|
| `count(what, amount=1, *, label='', part='', game='', at=None)` | Add to something. From any thread, and as often as you like: it is added up by the hour. |
| `show(what, title, *, unit='count', labels='', parts='', icon='chart', order=100)` | Have Playrax make a page of what is counted as `what`. |
| `page(title, build, *, id='', icon='chart', order=100, games=True)` | A page of your own. `build(ask)` answers with blocks, on a worker. `games`: it has something to say about a single game as well, on whose page it is then. |
| `ask(period='all', game=None)` | What was played and what you have counted, for a widget of your own: an `Ask`. `period` is `day`, `week`, `month`, `year` or `all`. What was counted is read from the disk, so ask for that on a worker. |
| `forget(what='')` | Take back all you have counted, or all of one kind. |

## `api.storage`

| Call | What it does |
|---|---|
| `dir` | The folder for this extension's own files. It is kept when the extension is updated. |
| `cache_dir` | A folder for what can be fetched again. It may be emptied at any time. |
| `path(*parts)` | A path inside the extension's data folder, with the parents made. |
| `app_key(service)` | Playrax's own key for `service`, where this computer has one: `keys/app/<service>.json` among your settings. |
| `load(name, default=None)` | Read one of its JSON files, or `default` if it is not there or broken. |
| `save(name, data)` | Write one of its JSON files. The old one stays whole until the new one is. |
| `store(name, kind=dict)` | A `JsonStore` – for anything edited often. |
| `read_text(name, default='')` | Read one of its text files, or `default`. |
| `write_text(name, text)` | Write one of its text files. |
| `clear()` | Throw everything the extension has stored away. |

## `api.config`

| Call | What it does |
|---|---|
| `declare(fields, *, icon='')` | Describe the settings. Each field is `{"key", "type", "default", "title", …}`. |
| `schema()` | The settings as they were declared. |
| `form(parent=None)` | The controls for all of these as a widget, to be put on a page of the extension's own. |
| `defaults()` | What each setting is while nobody has changed it. |
| `all()` | Every setting: what was chosen, over what the extension declared. |
| `get(key, default=None)` | One setting: what somebody chose, the declared default, or `default`. |
| `set(key, value)` | Change one setting and save it. |
| `update(values)` | Change several settings at once. |
| `reset()` | Put every setting back to its default. |
| `on_change(callback)` | Have `callback(values, changed)` called when settings change. `changed` is a set of keys. |

## `api.net`

| Call | What it does |
|---|---|
| `download(url, dest, progress=None, *, text='', sha256='', timeout=60.0)` | Fetch a file to `dest`, in parts and with progress. With `sha256` it is checked, and thrown away if it is another one. |
| `get_json(url, timeout=30.0)` | Ask an address for JSON. |
| `unpack(archive, dest, progress=None, *, inner='')` | Unpack a zip, tar or 7z archive into a folder. |
| `run(cmd, progress=None, *, cwd=None, env=None, text='')` | Run a command with its output going to the job log. |
| `user_agent` | How Playrax introduces itself to servers. |

## `api.themes`

| Call | What it does |
|---|---|
| `add(theme, *, order=0)` | Register a `ThemeDef`. |
| `add_folder(folder)` | Register every theme in a folder the extension ships – files and folders, as in the themes folder. |
| `apply(key)` | Switch to a theme now. |

## `api.metadata`

| Call | What it does |
|---|---|
| `provide(provider, *, order=0)` | Offer descriptions and details: `provider(game)` returns a dict, or `None` if it does not know the game. Called on a worker. See `MetadataProvider`. |
| `of(game)` | What Playrax currently knows about a game. |
| `search_steam(title)` | The Steam app id of the game called `title`, or `""`. Asks the Steam store, so not from the interface. |
| `search_igdb(title)` | What IGDB says about the game called `title`: its description, genres, developers, year and so on. |
| `refresh(game, *, force=True)` | Have a game looked up again. |
| `steam_appid(game)` | The Steam app id Playrax associates with a game, or `""`. |

## `api.artwork`

| Call | What it does |
|---|---|
| `provide(provider, *, order=0, kinds=('hero', 'logo', 'cover', 'icon'))` | Offer pictures: `provider(game, kind)` returns an address, a path or `None`. Called on a worker. See `ArtworkProvider`. |
| `path(game, kind)` | The picture Playrax would show for this game, if there is one. |
| `set(game, kind, path)` | Use a picture the extension has for this game. |
| `forget(games)` | Throw away what was fetched for some games, and look for it again. Pictures somebody has chosen stay. |

## `api.steam`

| Call | What it does |
|---|---|
| `available` | Whether there is a Steam here at all. |
| `root` | Steam's own folder, or `None` if it is not installed. |
| `wishlist()` | What is on the wishlist of whoever is signed in to Steam here: `[{"app", "added", "priority"}]`, the most wanted first. |
| `libraries()` | Every Steam library folder (each contains a `steamapps`). |
| `installed(*, include_tools=False)` | Every installed Steam app, as `SteamApp` records. |
| `app(appid)` | One app's record – its name, library, folder and size – or `None`. |
| `install_path(appid)` | Where a Steam game is installed. |
| `manifest_path(appid)` | A game's `appmanifest_<appid>.acf`. |
| `compat_data(appid)` | A game's Proton prefix folder, if it has one. |
| `launch_options(appid)` | What Steam will put around a game's command, as the user set it. |
| `set_launch_options(appid, options)` | Set a game's launch options. `False` if they could not be written. |
| `is_running()` | Whether Steam itself is running, which decides whether it is safe to write to its configuration. |
| `state()` | How far Steam itself is: `off`, `starting`, `updating` or `ready`. Reads its log, so not in a loop. |
| `settle(appid, progress=None)` | Wait until Steam is up and has looked at a game that was put in its library, or changed there, without it. |
| `start()` | Start Steam in the background, without its window, if it is not running. |
| `compat_tool(appid)` | The Proton build Steam is set to use for a game. |

## `api.runners`

| Call | What it does |
|---|---|
| `provide(provider, *, order=0)` | Offer other ways to run games: a callable that returns `RunnerInfo` objects, or a `RunnerProvider`. |
| `all()` | Every runner Playrax knows about, its own and the extensions'. |
| `default()` | The runner that is used where none was chosen for the game. |
| `resolve(runner_id)` | The runner with this id, or the usual one where there is none. |

## `api.commands`

| Call | What it does |
|---|---|
| `add(command_id, title='', callback=None, *, shortcut='', description='', when=None)` | Add a named action. It can have a shortcut, and be run by other extensions and from `playrax://` links. |
| `run(command_id, *args, **kwargs)` | Run a command – this extension's, or anybody's. |
| `all()` | Every command there is, of all extensions. |

## `api.protocol`

| Call | What it does |
|---|---|
| `handle(name, callback, *, description='')` | Have `callback(url)` called for every address that begins with `playrax://name`. |

## `api.i18n`

| Call | What it does |
|---|---|
| `add_folder(folder)` | Merge a folder of locale JSON files (its `locales` folder, usually). |
| `tr(key, **kwargs)` | The sentence for a key in the language in use, with `{places}` filled in. English if that language has none, and the key itself if there is none at all. |
| `language` | The code of the language in use, such as `en` or `es`. |

## `api.extensions`

| Call | What it does |
|---|---|
| `require(ext_id)` | Another extension's module, loaded if it is not already. |
| `optional(ext_id)` | The same, but `None` instead of raising when it is not there. |
| `fetch(ext_id)` | Install another extension from Playrax's own store and run it, with a window that shows how far it is. |
| `get(ext_id)` | What is known about an extension, loaded or not. |
| `all()` | Every extension that is installed. |
| `installed(ext_id)` | Whether one is installed. |
| `loaded(ext_id)` | Whether one is installed and running. |

## `playrax.api`

The basics. Nearly every extension starts with this.

| Name | What it is |
|---|---|
| `API_VERSION` | `3` |
| `ArtworkProvider(name, fetch, order=…, kinds=…, handles=…, last=…)` | Somewhere to get a game's pictures. |
| `Command(id, title, callback, shortcut=…, description=…, when=…)` | A named action: usable from a keyboard shortcut, a menu or another extension. |
| `Extension` | Subclass this, fill in `activate`, and Playrax does the rest. |
| `ExtensionError` | Base for everything in this package. |
| `GameAction(label, callback, predicate=…, icon=…, id=…, order=…)` | An entry in a game's context menu. |
| `GamePage(title, factory, predicate=…, icon=…, id=…, order=…)` | A page in a game's Properties window. |
| `GameProvider(games, id=…, order=…, refresh=…, source=…, icon=…)` | Games an extension puts in the library. |
| `GameTab(title, factory, predicate=…, id=…, order=…)` | A tab on a game's page in the main window. |
| `IncompatibleError` | The extension asks for a Playrax, Python or platform it cannot have here. |
| `InstallError` | An extension could not be installed, updated or removed. |
| `JsonStore` | A JSON file with an in-memory cache that notices external edits. |
| `Importer(name, find, take)` | A store whose games may have been installed by another launcher. |
| `LaunchPlan(cmd, env=…, cwd=…, in_terminal=…, track_playtime=…, output_filter=…, runner=…, wineprefix=…)` | A launch as it is about to happen – handed to the `launch_plan` filter. |
| `LibraryFilter(id, title, matches, order=…)` | An extra way to narrow the library, shown with Playrax's own filters. |
| `LibraryView(factory, id=…, name=…, icon=…, order=…)` | A different way of drawing the list of games. |
| `LoadError` | The extension's own code raised while it was being loaded or activated. |
| `ManifestError` | The manifest is missing, unreadable, or says something impossible. |
| `MetadataProvider(name, fetch, order=…, handles=…)` | Somewhere to get a game's description, genres and the rest. |
| `MissingRequirement` | An extension needs another one that is not there, or would not load. |
| `Overlay(factory, id=…, order=…)` | A layer over the whole window, for things that are not part of it. |
| `ProtocolHandler(name, callback, description=…)` | Handles `playrax://<name>/<rest>` links. |
| `Region(slot, factory, id=…, order=…, replace=…, predicate=…)` | A widget put into a named place in Playrax's own layout. |
| `RunnerProvider(name, runners, build=…, order=…)` | A new way to run games – another Proton build, an emulator, a container. |
| `SLOTS` |  |
| `SettingsPage(title, factory, icon=…, id=…, order=…)` | A page in Settings, under the extension's own heading. |
| `Shelf(title, offers=…, id=…)` | A row of `Offer` with something in common: "On sale", "New". |
| `Shell(factory, id=…, name=…, description=…, order=…, keep_shortcuts=…, preview=…)` | A complete replacement for Playrax's layout. |
| `SidebarItem(title, factory, icon=…, id=…, order=…, badge=…, web=…)` | A whole screen of the extension's own, reached from the main window. |
| `StoreSection(title, factory, icon=…, id=…, order=…, catalogue=…, web=…, hosts=…)` | A part of Playrax's store, beside Extensions and Themes: somebody's shop. |
| `ThemeDef(key, name, dark=…, colors=…, qss=…, preview=…, metrics=…, fonts=…, assets=…, shell=…, base=…, style=…, backdrop=…)` | A whole look, offered in Settings → Appearance alongside Playrax's own. |
| `ToolbarButton(icon, tooltip, callback, id=…, order=…, menu=…)` | A button beside the library's search box. |
| `Waiting(title, text=…, share=…, button=…, run=…)` | A shop that cannot be gone through yet, and how far it is from that. Since 2.56. |
| `events()` | Every event Playrax emits, and what a handler is given. |
| `logger(name)` | A logger under `playrax.ext`, for a module that has no `api` to hand. |
| `on_gui(fn, *args)` | Call `fn(*args)` on the interface thread – now, if this already is it. |
| `points()` | Every extension point, and what goes in it. |
| `read_json(path, default=None)` | Return the parsed file, or a deep copy of `default` if missing/corrupt. |
| `require(ext_id)` | Another extension's module, loaded if it is not already. |
| `run_async(fn, *args, on_done=None, on_error=None, lane=None, until=None, **kwargs)` | Run `fn(*args, **kwargs)` on a worker thread; callbacks run on the GUI thread. |
| `satisfies(version, constraint)` | Whether `version` meets `constraint`. |
| `tr(key, **kwargs)` | The sentence for a key in the language in use, with its `{places}` filled in from the arguments. |
| `write_json(path, data, *, indent=2)` | Atomically replace `path` with `data` serialised as JSON. |

## `playrax.api.types`

Data types you pass to Playrax, such as console pages, store sections and search results.

| Name | What it is |
|---|---|
| `SLOTS` |  |
| `ArtworkProvider(name, fetch, order=…, kinds=…, handles=…, last=…)` | Somewhere to get a game's pictures. |
| `Command(id, title, callback, shortcut=…, description=…, when=…)` | A named action: usable from a keyboard shortcut, a menu or another extension. |
| `ConsolePage(title=…, note=…, rows=…, tabs=…, cards=…, share=…, menu=…, value=…, picture=…, round=…, tint=…, shelves=…, state=…, ends=…, write=…, ask=…)` | A page in console mode, painted by Playrax in whatever theme that has. |
| `ConsoleRow(words, hint=…, value=…, icon=…, picture=…, share=…, dim=…, run=…, head=…, on=…, danger=…, turn=…, rows=…, slide=…, id=…, page=…, more=…, look=…, write=…, text=…, round=…, strong=…, state=…, lines=…, busy=…)` | A line, or a card, on a `ConsolePage`. A plain `HomeRow` does as well. |
| `ConsoleText(words, hint=…, value=…, icon=…, picture=…, share=…, dim=…, run=…, head=…, on=…, danger=…, turn=…, rows=…, slide=…, id=…, page=…, more=…, look=…, write=…, text=…, round=…, strong=…, state=…, lines=…, busy=…)` | Something to read: a paragraph of `hint`, with `words` over it where it has a heading. Large, all of it is there, and the controller goes through it piece by piece. A row with more than five `lines` and nothing to press is one as well. |
| `ConsoleScreen(title, make, icon=…, id=…, order=…, games=…, predicate=…, value=…, menu=…)` | A page of the extension's own in console mode. |
| `GameAction(label, callback, predicate=…, icon=…, id=…, order=…)` | An entry in a game's context menu. |
| `GamePage(title, factory, predicate=…, icon=…, id=…, order=…)` | A page in a game's Properties window. |
| `GameProvider(games, id=…, order=…, refresh=…, source=…, icon=…)` | Games an extension puts in the library. |
| `GameTab(title, factory, predicate=…, id=…, order=…)` | A tab on a game's page in the main window. |
| `HomeCard(title, note=…, value=…, share=…, icon=…, pictures=…, rows=…, run=…, cover=…, controls=…, page=…, name=…, playing=…)` | What an extension has on the home menu for the game being played: a card, and a list behind it. |
| `Importer(name, find, take)` | A store whose games may have been installed by another launcher. |
| `ConsoleMessage(words, hint=…, value=…, icon=…, picture=…, share=…, dim=…, run=…, head=…, on=…, danger=…, turn=…, rows=…, slide=…, id=…, page=…, more=…, look=…, write=…, text=…, round=…, strong=…, state=…, lines=…, busy=…, image=…, small=…, under=…, joined=…)` | Something somebody wrote: `words` is who, `hint` what, `value` when, and `picture` their face. |
| `ConsolePicture(words, hint=…, value=…, icon=…, picture=…, share=…, dim=…, run=…, head=…, on=…, danger=…, turn=…, rows=…, slide=…, id=…, page=…, more=…, look=…, write=…, text=…, round=…, strong=…, state=…, lines=…, busy=…, image=…)` | A picture as wide as the page has room for: a chart, a map. `image` is a file, and `words` what is on it for whoever does not see it. |
| `GameKey(id, title, down, up=…, keys=…, anywhere=…, when=…)` | Keys that are heard while a game has the keyboard. Settings, Controls has them, and there they can be changed. |
| `HomeItem(make, id=…, order=…)` | `make(game)` answers with a `HomeCard`, or `None` when there is nothing to say about that game. |
| `QuickSwitch(title, get, set, id=…, hint=…, icon=…, order=…)` | Something of an extension's that lies over a game, to be had on and off under Overlays in the home menu and the keyboard's overlay. |
| `HomeRow(words, hint=…, value=…, icon=…, picture=…, share=…, dim=…, run=…, head=…, on=…, danger=…, turn=…, rows=…, slide=…)` | A line in the list a `HomeCard` opens. Without `run` it is only to be read; `head` makes it a heading. |
| `LaunchPlan(cmd, env=…, cwd=…, in_terminal=…, track_playtime=…, output_filter=…, runner=…, wineprefix=…)` | A launch as it is about to happen – handed to the `launch_plan` filter. |
| `LibraryFilter(id, title, matches, order=…)` | An extra way to narrow the library, shown with Playrax's own filters. |
| `LibraryView(factory, id=…, name=…, icon=…, order=…)` | A different way of drawing the list of games. |
| `MetadataProvider(name, fetch, order=…, handles=…)` | Somewhere to get a game's description, genres and the rest. |
| `Offer(key, title, address=…, picture=…, cover=…, price=…, before=…, off=…, about=…, note=…, facts=…, shots=…, data=…)` | One thing a shop has: what a `StoreSection`'s catalogue is made of. |
| `Overlay(factory, id=…, order=…)` | A layer over the whole window, for things that are not part of it. |
| `ProtocolHandler(name, callback, description=…)` | Handles `playrax://<name>/<rest>` links. |
| `Region(slot, factory, id=…, order=…, replace=…, predicate=…)` | A widget put into a named place in Playrax's own layout. |
| `RunnerProvider(name, runners, build=…, order=…)` | A new way to run games – another Proton build, an emulator, a container. |
| `SettingsPage(title, factory, icon=…, id=…, order=…)` | A page in Settings, under the extension's own heading. |
| `Shelf(title, offers=…, id=…)` | A row of `Offer` with something in common: "On sale", "New". |
| `Shell(factory, id=…, name=…, description=…, order=…, keep_shortcuts=…, preview=…)` | A complete replacement for Playrax's layout. |
| `SidebarItem(title, factory, icon=…, id=…, order=…, badge=…, web=…)` | A whole screen of the extension's own, reached from the main window. |
| `SignIn(id, name, who, run, icon=…, text=…, website=…, website_waits=…)` | A place somebody can have an account at, for the first start of Playrax, which offers to sign in to what was chosen. |
| `StoreSection(title, factory, icon=…, id=…, order=…, catalogue=…, web=…, hosts=…)` | A part of Playrax's store, beside Extensions and Themes: somebody's shop. |
| `Waiting(title, text=…, share=…, button=…, run=…)` | A shop that cannot be gone through yet, and how far it is from that. Since 2.56. |
| `ThemeDef(key, name, dark=…, colors=…, qss=…, preview=…, metrics=…, fonts=…, assets=…, shell=…, base=…, style=…, backdrop=…)` | A whole look, offered in Settings → Appearance alongside Playrax's own. |
| `ToolbarButton(icon, tooltip, callback, id=…, order=…, menu=…)` | A button beside the library's search box. |

## `playrax.api.ui`

Playrax's widgets. They follow the theme and also work in console mode.

| Name | What it is |
|---|---|
| `Card` | Rounded panel used to group settings and details. |
| `Chip` | Rounded pill; checkable chips are used as filter toggles. |
| `ChipGroup` | A wrapping group of checkable chips. `selected()` returns the checked texts. |
| `ElidedLabel` | A label that shortens its text rather than demanding more room. |
| `EmptyState` | An icon, a line, and a few words about why there is nothing here. |
| `EnvTable` | Editable KEY / VALUE table. |
| `FlowLayout` | Lays widgets side by side and begins a new line where there is no more room. |
| `FormRow` | Label (+ optional hint) on the left, a control on the right. |
| `IconButton` | Small square tool button with a vector icon. |
| `NavList` | Sidebar navigation that looks like the library list; supports section headers. |
| `NavPanel` | Holder for a NavList sidebar. |
| `PathField` | Line edit + browse button. |
| `PlayraxDialog` | Frameless, rounded dialog with a title bar and a footer button row. |
| `RunnerCombo` | Choose a Windows runner; item data is the id stored in games.json ("" = default). |
| `ScrollArea` | A scroll area that stays where it is. |
| `SearchField` | A line edit with the magnifier on the left and a clear button on the right. |
| `Segmented` | Row of mutually exclusive buttons. |
| `SoftButton` | A sign without a box. What is behind it lights up, round and softly, when somebody points at it. |
| `Spinner` | A ring that turns while something is on its way. |
| `Toast` | Non-blocking notification that slides in at the bottom of a window. |
| `Toggle` | A switch. `toggled` tells what it was set to. |
| `ToggleRow` | A line with a title, a hint and a switch at its end. |
| `Veil` | A spinning circle in the middle of something that has nothing on it yet. |
| `alert(parent, title, text, *, kind='info', details='')` | Say something in a window with one button. |
| `ask_text(parent, title, prompt, text='', *, placeholder='')` | Ask for a line of text. `None` when it was called off. |
| `button(text, variant=None, *, icon_name=None, on_click=None, parent=None, compact=False)` | A push button. `compact` for one that sits beside a line of text. |
| `confirm(parent, title, text, *, ok_text=None, danger=False, details='', no_text=None)` | Ask a question. `True` for yes. |
| `discard(widget)` | Take `widget` off the screen for good. |
| `field(caption, control, hint='')` | A caption directly above its control (tight spacing), with an optional hint below. |
| `font(size=10, weight=None, *, mono=False)` | The theme's font at a size. |
| `hline()` | A thin line across. |
| `icon(name, size=16, color=None)` | One of Playrax's icons, drawn in the current theme's colours. |
| `icon_names()` | Every icon Playrax draws, for picking one. |
| `label(text='', role=None, *, wrap=False, size=None, bold=False, parent=None)` | Words in the theme's colours. `role` is `title`, `muted`, `faint`, `error` or nothing. |
| `make_menu(parent=None)` | A menu in the theme's look, to put actions in. |
| `library_view_base()` | The base class for a replacement list of games. |
| `on_theme_changed(callback)` | Be told when the person changes theme or accent colour. |
| `picture(address, size, widget=None)` | A picture from the web, no larger than `size` either way, for painting: a `QImage`, or `None` while it is on its way. |
| `popup_below(menu, anchor, gap=6)` | Show `menu` under `anchor` with a small gap (flips above when there's no room). |
| `run_task(parent, title, steps, *, subtitle='', show_log=True)` | Run `steps` in a window that holds still until they finish. |
| `section_label(text)` | A small heading over a group of things. |
| `shell_host(window)` | Playrax's parts and actions, for a theme's own `layout.py`. |
| `stop_watching_theme(callback)` | Stop hearing of changes of the theme. |
| `theme()` | The colours in use right now. Read it at paint time, never keep it. |
| `turning(area, way=(1, 0))` | Change what is in `area` inside of this, and it is seen to change. |

## `playrax.api.game`

Base classes for games: install, update, repair, page and buttons.

| Name | What it is |
|---|---|
| `Ask` | GUI questions a step may need answered *before* the work starts. |
| `CompatPage` | What a Windows game runs in – the page a game added by hand has, for one an extension runs under Proton. |
| `FlatpakGameController` | A game that comes as a Flatpak application (installed from Flathub). |
| `GameController` | Base class: subclass it, fill in the pieces, call `setup(api)`. |
| `GamePage` | The game's page in Properties: what it is, how it stands, what you can do. |
| `GameSpec(key, name, description=…, genres=…, developers=…, publishers=…, game_modes=…, themes=…, perspectives=…, release_year=…, logo_anchor=…)` | What a game extension tells Playrax about its game. |
| `InstalledGame` | State every game extension keeps: installed or not, and where. |
| `LaunchPage` | How the game is started – the same choices a game added by hand has. |
| `Step(title, run, skip_if=…)` | One named piece of work in an install. |
| `WindowsInstallerGameController` | A Windows game you install from its own official installer, under Proton. |

## `playrax.api.run`

Downloads, archives, steps, runners, Wine prefixes and Flatpak.

| Name | What it is |
|---|---|
| `adopt_prefix(prefix, name)` | The Windows folders of another launcher as Playrax keeps them: a folder with `pfx` in it. `None` where there are none. |
| `heroic_game(key)` | What Heroic knows of a game it has from a store: its Windows folders, and how long and when it was played. |
| `build_jobs()` | How many things a build may do at once, for a program that wants to be told. |
| `gently(pid, under='', *, itself=True)` | While inside, the program `pid` and all it starts keep to their share. |
| `Cancelled` | The user stopped the job. |
| `LaunchError` | Raised with a user-facing message when a game can't be started. |
| `Progress` | Passed into every step: say what is happening, and check for a cancel. |
| `Step(title, run, skip_if=…)` | One named piece of work in an install. |
| `StepError` | Something went wrong in a way worth showing as it is. |
| `Tally` | Bytes done out of bytes wanted, shared by every thread of one download. |
| `UA` |  |
| `as_progress(progress)` | Whatever a caller passed for progress, as a real `Progress`. |
| `download(url, dest, progress=None, text='', *, checksum='', sha256='', timeout=60.0)` | Download with progress. Carries on from where it stopped, if it was stopped. |
| `fetch(url, dest, *, headers=None, timeout=30.0, refresh=False)` | Fetch one small file to `dest`, keeping it once it is there. |
| `get_json(url, timeout=30.0)` | Ask an address for JSON. Raises what `requests` raises when that fails. |
| `run(cmd, progress=None, *, cwd=None, env=None, text='', on_line=None, gentle=None)` | Run a command, sending its output to the log view. Raises on failure. |
| `seven_zip()` | Where 7-Zip is on this computer, or `None`. |
| `unpack(archive, dest, progress=None, *, inner='')` | Unpack a zip/tar/7z archive. `inner` extracts only that member path. |
| `untar(archive, dest, progress=None, *, inner='', trusted=False)` | Unpack a tar, however it is compressed, saying how far through it is. |
| `build_update_waiting(source, here=None)` | Whether a newer build of a family is out than the one here – or than `here`, a build kept somewhere else. Asks a server now and then, so not from the interface thread. |
| `ensure_build(source, progress=None, *, update=False)` | A build of one family, fetched if there is none – or if `update` and there is a newer. |
| `installed_build(source)` | The newest build of one family that Playrax has, or `None`. |
| `newest_build(source, *, force=False)` | The newest build of a family that is published. Asked for at most every few hours. |
| `flatpak()` | Where `flatpak` is on this computer, or `None`. |
| `flatpak_install(app_id, progress)` | Install a Flatpak from Flathub for this user, with its output in `progress`. |
| `flatpak_installed(app_id)` | Whether a Flatpak with this id is installed. |
| `forget_flatpaks()` | After installing or removing one, so the next answer is the new truth. |
| `GameSpec(key, name, description=…, genres=…, developers=…, publishers=…, game_modes=…, themes=…, perspectives=…, release_year=…, logo_anchor=…)` | What a game extension tells Playrax about its game. |
| `InstalledGame` | State every game extension keeps: installed or not, and where. |
| `images(folder, anchor=(0.5, 0.45, 0.42))` | The art an extension ships in its `assets` folder. |
| `library_entry(name)` | What the library has written down about a game that was added by hand. |
| `remove_library_entry(name)` | Take a game that was added by hand out of the library. Its files stay. |
| `save_library_entry(name, entry)` | Write down something about a game that was added by hand. |
| `LaunchPlan(cmd, env=…, cwd=…, runner=…, wineprefix=…, in_terminal=…, output_filter=…, secrets=…, track_playtime=…)` | A launch as it is going to happen: the command, its environment and where it runs. |
| `LaunchSpec(cmd, env=…, runner=…, wineprefix=…)` | A fully resolved command line for a Windows game. |
| `Runner(id, name, kind, path, source)` |  |
| `RunnerInfo(id, name, kind, path, source)` | Runner(id: 'str', name: 'str', kind: 'str', path: 'Path', source: 'str') |
| `apply_wrappers(cmd, entry)` | `cmd` with whatever this game, or every game, is to be started through. |
| `build_windows_launch(runner, exe, args, compat_dir, *, use_umu=False, umu_game_id='', proton_options=None, umu_store='')` | Command + environment to run `exe` with `runner` inside `compat_dir`. |
| `build_windows_plan(entry, exe, args, compat_dir, cwd=None, *, game=None, umu_id='', umu_store='')` | How a Windows program is started with what `entry` has chosen for it. |
| `default_runner()` | The runner that is used where none was chosen. |
| `ensure_prefix_dir(compat_dir)` | Create `compat_dir` (Proton compat-data layout) and return the WINEPREFIX (`pfx`). |
| `init_prefix(runner, compat_dir, progress)` | Create the Wine prefix if it isn't there yet. |
| `kill_prefix(runner, wineprefix)` | `wineserver -k` using the runner's own wineserver (not the system one). |
| `list_runners(include_steam=True)` | Every Proton and Wine there is on this computer. |
| `pick_runner(runner_id=None)` | The best runner for somebody who has not chosen one. |
| `prefix_command(runner, compat_dir, exe, args)` | The command that runs a program inside a Windows prefix. |
| `resolve(runner_id, *, allow_default=True)` | Turn a stored runner id into a `Runner` (`None` if not installed). |
| `tool_command(runner, compat_dir, tool, args=None)` | Run a Wine built-in (`winecfg`, `regedit`, `explorer`, …) inside a prefix. |
| `umu_available()` | Whether the UMU launcher is here, Playrax's own or the system's. |
| `wait_prefix(runner, wineprefix, timeout=None)` | Block until every process in the prefix has exited (`wineserver -w`). |
| `winetricks_command(runner, compat_dir, verbs=None)` | The command that runs winetricks for a prefix, or `None` without winetricks. |
| `dir_size(path, *, max_entries=500000)` | Total size of files below `path` (symlinks are not followed). |
| `discrete_gpu_env()` | What puts a program on the faster of two graphics cards. |
| `format_last_played(timestamp, *, played=False)` | When something was last played. `played` for one that has been, though nobody wrote down when. |
| `format_playtime(minutes)` | Minutes as somebody would say them, in the language in use. |
| `format_size(num_bytes)` | Bytes as somebody would say them: `1.4 GB`. |
| `parse_env_lines(text)` | Parse `KEY=value` lines (`#` comments allowed). |
| `sanitize(name)` | Filename-safe version of a game name (the scheme 1.x used for artwork). |
| `split_command(text)` | Shell-like split that tolerates unbalanced quotes instead of raising. |
| `terminal_command(cmd, title='Playrax', *, hold=True)` | Wrap `cmd` so it opens in a terminal window. `None` if no terminal exists. |
| `version_key(version)` | Sort key for versions as people actually write them. |

## `playrax.api.browser`

A browser for mods and other content. You provide the source.

| Name | What it is |
|---|---|
| `Browser` | The search box, the list and the page. Give it a `Catalogue`. |
| `BrowserDialog` | A `Browser` in a window of its own, with a button for when somebody is done. |
| `Catalogue` | Where a `Browser` gets its list, and what it does with a choice. |
| `Entry(id, title, summary=…, author=…, icon=…, downloads=…, follows=…, updated=…, tags=…, link=…, data=…)` | One thing in the list. |
| `Filter(key, options, value=…, first=…)` | A choice that narrows the list. `options` may be a function, called on another thread. |
| `Found(entries, total)` | One page of what a search found, and how many there are in all. |
| `Item(entry, release=…, needed_by=…, replaces=…, size=…, data=…)` | One thing in a `Plan`: something that was picked, or something one of those needs. |
| `Outcome(failed=…, notes=…)` | How it went. |
| `Page(text=…, markdown=…, releases=…, links=…, pictures=…, warning=…)` | Everything about one entry that the list does not say. |
| `Plan(items=…, problems=…, already=…)` | What installing a queue comes to. |
| `Query(text=…, sort=…, filters=…, offset=…, limit=…)` | What is being looked for: the words, the order and what was chosen in the filters. |
| `Release(id, name, note=…, date=…, fits=…, changes=…, data=…)` | One version of it that can be installed. |
| `Shelf` | What is installed from a catalogue, and the way to more: a tab for a game's page. |
| `review(catalogue, chosen, parent=None)` | Show what installing some things comes to, and install them. `True` when any of it was. |
| `short_number(n)` | A large number in few letters: `12.3k`. |

## `playrax.api.stats`

Building blocks for statistics pages.

| Name | What it is |
|---|---|
| `Ask` | Handed to whoever builds a page. It is made for a worker: nothing in it may be painted with, and it can take its time. |
| `Bar(words, amount, note=…, game=…, picture=…, icon=…)` | One line of `Bars` or part of `Shares`. With `game`, an id of the library, it has that game's name and picture, and leads to it. |
| `Bars(title, items, unit=…, note=…, shown=…, wide=…, ordered=…)` | Things in order, the most first. |
| `Columns(title, points, series=…, unit=…, note=…, wide=…)` | Something over time. `points` are `(short label, {series: amount}, what it is called in full)`. |
| `Counted(when, game, label, part, amount, times)` | Something an extension has counted, added up over an hour. |
| `Facts(title, lines, wide=…)` | A few sentences: `(icon, words)`. |
| `Figure(words, value, note=…, change=…, icon=…)` | One number. `change` is how it is beside the period before: 0.2 is a fifth more. |
| `Figures(items, title=…, wide=…)` | Numbers side by side, each a `Figure`. |
| `Page(id, title, build, icon=…, order=…, games=…, owner=…, about=…)` | One page of statistics. `build(ask)` answers with blocks, on a worker. `games` is for one that also has something to say about a single game. |
| `Period(kind, began, ended)` | A day, a week, a month, a year or all there is, and the one before it to compare with. |
| `Played(game, name, began, ended, seconds, id=…, source=…, front=…, pad=…, origin=…, runs=…, code=…, machine=…)` | One session. |
| `Series(key, name, game=…)` | What one colour stands for in `Columns`. |
| `Sessions(title, items, note=…, shown=…, wide=…)` | Single sessions under each other. `items` are `Played`. |
| `Shares(title, items, unit=…, note=…, wide=…)` | The parts of a whole. |
| `Sums` | Over the sessions of one period. One that goes beyond it only counts for as long as it was in it. |
| `Week(title, cells, unit=…, note=…, wide=…)` | When in the week, hour by hour: `cells[weekday][hour]`, Monday first. |
| `Words(words, icon=…, wide=…)` | Something to read, where there is nothing to see. |
| `Year(title, days, unit=…, note=…, wide=…)` | Every day of up to a year. |
| `long(seconds)` | `45 min`, `3 h 20 min`, `240 h`. |
| `number(value)` | A number as it is written in the statistics: `12 500`, `7` or `3.4`. |
| `percent(value)` | Of a share from 0 to 1. |
| `said(value, unit)` | An amount in its unit, which is a name from `UNITS` or a function that writes it. |

## `playrax.api.theme`

Colours, sizes and fonts of the current theme, for widgets that draw themselves.

| Name | What it is |
|---|---|
| `Theme(key, name, dark, base, surface, raised, elevated, input, accent, text, text_muted, text_faint, border, success=…, warning=…, danger=…, accent2=…, play=…, play2=…, metrics=…, style=…, backdrop=…, fonts=…, assets=…, sketch=…, shell=…, options=…, picked=…)` | Everything a theme decides: colours, sizes, fonts and the shapes of things. |
| `add_listener(cb)` | Have `cb()` called when the theme changes. Use `styled` for a widget, which ends with the widget. |
| `all_presets()` | Every theme that can be chosen, by its key. |
| `color(token, alpha=None)` | One colour of the current theme: `color("accent", 0.4)`. |
| `current()` | The theme your extension is drawn in: the chosen one, unless your manifest has a `theming` of its own. |
| `font(size=None, weight=None, *, mono=False, display=False)` | A font in the theme's families. `size` defaults to its body size, `display` is for headings. |
| `mix(one, other, share)` | `share` of the way from one colour to another. |
| `of(widget)` | The theme `widget` is in: the one in use, except inside an extension that has its own. |
| `on_change(callback)` | Be told when the theme or the accent colour changes. |
| `paint_backdrop(p, widget, rect=None)` | Fill `rect` with what is behind everything: the theme's base colour, or its backdrop. |
| `paint_row(p, t, box, *, selected, hovered, current)` | One row of a list, behind what is written on it. Returns the colour to write in. |
| `parse_color(value)` | QColor from `#rrggbb` / names / CSS `rgba(r,g,b,a)` (which QColor can't parse). |
| `remove_listener(cb)` | Stop hearing of changes. |
| `stop_watching(callback)` | Stop hearing of changes. |
| `styled(widget, make_sheet)` | Give `widget` the stylesheet `make_sheet(theme)` returns – now, and after every change of theme. |

## `playrax.api.icons`

Playrax's icons in any colour.

| Name | What it is |
|---|---|
| `app_icon()` | Window/tray icon: the Playrax logo, rendered crisply at every size. |
| `clear_cache()` | Forget every icon that was drawn, for when the theme has changed. |
| `icon(name, size=16, color=None, active_color=None)` | QIcon with an optional brighter variant for hover/checked states. |
| `ink(name, size=16, weight=1.8)` | The part of the square an icon really covers, in pixels of its own `size`. |
| `logo(size, dpr=None)` | The Playrax logo (T-rex × controller) at `size` logical pixels. |
| `names()` | Every icon Playrax can draw, for picking one. |
| `pixmap(name, size=16, color=None, dpr=None, *, weight=0)` | One icon as a picture. `weight` is the thickness of its lines on the 24-unit grid, the theme's by default. |

## `playrax.api.layout`

Building blocks for custom layouts.

| Name | What it is |
|---|---|
| `activity(app_host, game, done, *, until)` | All that was posted about a game on Steam lately, the newest first: `done([Post])` is called with what is kept at once, and again if Steam has something newer. A `Post` has `title`, `url`, `when`, `words`, `body`, `kind` ("major", "update", "content", "release" or "news") and `picture`, which is an address: `activity_picture` has its file. Nothing is called for a game with no activity. Since 2.61. |
| `activity_picture(post, done, *, until)` | The file of a post's picture: `done(path)`, for `file`. Since 2.61. |
| `activity_view(app_host, game, parent=None)` | The launcher's own list of a game's activity, as a widget, for a theme that makes its own game page. `None` for a game Steam does not know. Since 2.61. |
| `LEFT` | `<AlignmentFlag.AlignLeft\|AlignVCenter: 129>` |
| `MIDDLE` | `<AlignmentFlag.AlignCenter: 132>` |
| `RIGHT` | `<AlignmentFlag.AlignRight\|AlignVCenter: 130>` |
| `Canvas` | `paint(c)` paints the page on `c.p` and returns its height. `c` is this. |
| `Card(p, game, box, foot, near, chosen, first, state, wall)` | What a painting function is given for one game. |
| `Covers` | Games as pictures, in sections. Only what can be seen is painted, so there can be thousands. |
| `Go` | The button that says what a game needs next, and does it. `paint(p, box, button)` draws it. |
| `Look(width=…, ratio=…, gap=…, radius=…, fill=…, foot=…, row=…, first=…, lift=…, grow=…, grey=…, logo=…, icon=…, marks=…)` | How the games in one section are laid out. |
| `MenuLook(back=…, line=…, ink=…, soft=…, hover=…, accent=…, on_accent=…, radius=…, row=…, size=…, inset=…, round_rows=…, tick=…)` | How a menu is drawn. What is left out comes from the theme. |
| `Painted` | A piece of a window that is only a painting: `paint(p, box)`. |
| `Press` | Something to press, painted by `paint(p, box, button)`. `button.near` says whether the pointer is on it. |
| `Row(words, run=…, icon=…, on=…, keep=…, note=…, heading=…, many=…)` | One line of a menu. `on` says whether it is ticked: `None` for something that cannot be. |
| `Search` | A box that searches the library. It and the one over Playrax's own list say the same. |
| `Section(title, games, look=…, note=…, heading=…, alone=…, fold=…)` | A heading in the library with the games under it. |
| `across(box, *colours, down=False)` | A gradient over a box, from the left to the right or from the top `down`. |
| `brand(p, box, colour=None)` | Playrax's logo in `box`, or with a `colour` only the head out of it, in that one. |
| `breadth(words, size, bold=False, *, spacing=0.0)` | How many pixels wide some words are in `lettering`. |
| `clear(layout)` | Take everything out of a layout, and off the screen. |
| `column(*parts, parent=None, margins=(0, 0, 0, 0), spacing=0)` | Widgets, layouts, gaps (a number) and springs (`None`) one under the other. |
| `description(game)` | What a game is about, in words alone. `prose` shows the links in it as well. |
| `details(game)` | Its genres, developers and so on. |
| `host(window)` | The `ShellHost` for a window, for a theme's own layout. |
| `last_played(app_host, game)` | When it was last played, in words. |
| `lettering(size, bold=False, *, spacing=0.0, display=False)` | The theme's font for painting, `size` pixels high. |
| `mark(p, middle, standing, size=24.0, colour='')` | The sign for a game that is not installed, has an update, has lost its files or is being played by somebody else in the family, on something dark. `False` when there is none. |
| `news(app_host, games, done, *, until, about_one=False)` | What was written about some games lately, from Steam: `done([News])` is called with it, unless there is none. |
| `panel(p, box, colour, radius=0.0, line=None, width=1.0)` | Paint a box with a colour or a gradient, round corners and a line round it. |
| `played(game)` | How long a game has been played, in words. |
| `recently(host, games, look, *, first=None, heading=44.0, most=24)` | What was played last, in sections by when: today, this week, this month. |
| `release_year(game)` | The year a game came out, or "" where nobody knows. |
| `row(*parts, parent=None, margins=(0, 0, 0, 0), spacing=0)` | Widgets, layouts, gaps (a number) and springs (`None`) side by side. |
| `save_state(app_host, game)` | Where a game's save is, in words, with the colour the theme has for it: `("In the cloud", "#3fb950")`. `None` where nothing is known, or nobody wants to see it. |
| `shelves(host, games, look, *, heading=44.0, title='', count=True)` | The games in the parts Playrax's own list has them in: what is installed, and under it what is not. |
| `sign(p, name, middle, size, colour, weight=1.8)` | One of Playrax's icons – or an extension's own – round a point. |
| `size_on_disk(app_host, game, done, *, until)` | Work out how large a game's folder is, to one side, and call `done(words)` with it: `""` when nobody can say. |
| `swap(layout, old, new)` | Put `new` where `old` is, and let that go. Returns `new`. |
| `tr(key, **kwargs)` | The sentence for a key in the language in use, with its `{places}` filled in from the arguments. |
| `write(p, box, words, size, colour, *, bold=False, align=…, spacing=0.0, display=False)` | One line of text, `size` in pixels, shortened to fit. Returns how wide it is. |

## `playrax.api.board`

A board of cards in sections, for example for game instances.

| Name | What it is |
|---|---|
| `ICON` | `34` |
| `LOOSE` | `'default'` |
| `Board` | All the tiles, with a bar above them: a tab for a game's page. |
| `Card(id, name, detail=…, stats=…, icon=…, tip=…, search=…, waiting=…, trouble=…)` | What one tile says. |
| `Sections` | Which tile is in which section, and in what order. Kept wherever `save` puts it. |

## `playrax.api.layer`

A surface above all other windows, if the desktop supports it.

| Name | What it is |
|---|---|
| `PLACES` |  |
| `Layer` | Told what to show in `said`, and painted by `paint`. It takes neither the mouse nor the keys. |
| `every(widget, seconds, run)` | Do something now and then, for as long as `widget` lives: once a second is often enough for a clock. |

## `playrax.api.clock`

Formats times and dates the way the user has chosen.

| Name | What it is |
|---|---|
| `hour(h)` | The hour `h` of a day, 0 to 24, as an axis writes it. |
| `text(when=None, of='%H:%M', theme_says='')` | `when` – seconds since 1970, a `datetime` or nothing for now – written by the pattern `of`. |
| `twelve(theme_says='')` | Whether the 12-hour clock is used. `theme_says` is "12" or "24" for a theme with a clock of its own, which counts where nothing was chosen. |

## `playrax.api.anticheat`

Information about a game's anti-cheat and whether it supports Linux.

| Name | What it is |
|---|---|
| `BATTLEYE` | `'battleye'` |
| `EAC` | `'eac'` |
| `Standing(name, status, names=…, page=…, v2=…)` | What the AreWeAntiCheatYet project says of a game. |
| `checks()` | Which of Epic's requirements this computer meets, as it is running now. |
| `found_in(folder, depth=4, most=3000)` | Which of the two a game's folder has in it. Looks at the disk, so not from the interface thread. |
| `is_installer(program)` | Whether a program only installs an anti-cheat, which Proton has no use for. |
| `load_list()` | Have the list at hand, fetched anew when it is a few days old. Not from the interface thread. |
| `standing(name, steam_appid='')` | What is known of a game, as of the last `load_list`. |
| `wants_v2(name)` | Whether a game is on EasyAntiCheat for Linux v2. |

## Events

`api.events.on(name, handler)`. A *veto* event is stopped by returning `False`, a *filter* hands on what you return.

| Event | Handler is given | Kind |
|---|---|---|
| `app_started` | () – the window is up and the library has loaded once; an extension installed later hears it right after that | notify |
| `app_quit` | () – Playrax is shutting down | notify |
| `library_loading` | () – a refresh has begun | notify |
| `library_loaded` | (games) – the library has been rebuilt | notify |
| `game_selected` | (game \| None) – the selection changed | notify |
| `game_added` | (game) | notify |
| `game_removed` | (game) | notify |
| `game_updated` | (game, what) – what is 'artwork', 'metadata', 'state', 'save', 'family' or 'journal' | notify |
| `pre_launch` | (game) – return False to stop the launch | veto |
| `launch_plan` | (plan, game) – filter: change the command, env or cwd | filter |
| `game_started` | (game) | notify |
| `game_stopping` | (game) – veto: return False to keep it running | veto |
| `game_stopped` | (game, code, seconds) | notify |
| `launch_failed` | (game, message) | notify |
| `game_installing` | (game) | notify |
| `game_installed` | (game) | notify |
| `game_uninstalled` | (game) | notify |
| `job_started` | (key, title) | notify |
| `job_finished` | (key, ok, error) | notify |
| `game_metadata` | (metadata, game) – filter: change what is shown on a game's page | filter |
| `game_artwork` | (images, game) – filter: change which pictures are used | filter |
| `settings_changed` | (values, changed) | notify |
| `theme_changed` | (theme) | notify |
| `language_changed` | (code) | notify |
| `cache_cleared` | () – somebody has emptied the cache in Settings → Storage: what was kept there has gone, and its folders are still there | notify |
| `shell_changed` | (shell_id) – the window's layout was replaced ('' is Playrax's own) | notify |
| `home_menu` | (there) – the home menu has come up over a game, or has gone | notify |
| `page_changed` | (item_id) – the main area switched screen ('' is the game page; 'store', 'settings' and 'logs' are Playrax's own) | notify |
| `extension_loaded` | (info) | notify |
| `extension_unloaded` | (ext_id) | notify |
| `window_shown` | () | notify |
| `window_hidden` | () | notify |
