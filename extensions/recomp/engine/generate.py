"""Make a copy of RecompLauncher's source into the windowless engine Playrax drives.

Nothing of theirs is rewritten. ``driver.rs`` is added beside their code, with
the parts that have to match it filled in from that very code:

* the call of each command in :data:`COMMANDS`, from its own signature;
* the events their code sends, so that all of them are passed on;
* the state their launcher keeps, taken word for word from where they make it.

Their window is taken out of the settings the build reads, and the program's
``main`` is pointed at the driver. So a release of theirs that adds to a
command, or to what they keep, is followed by building it. One that changes
what Playrax relies on fails here or in the compiler, and the engine already
built goes on being used.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent

#: Every command of theirs Playrax asks for.
COMMANDS = (
    # the catalogue and the library
    "get_state", "install_jobs", "recomp_games", "trending", "start_with_programs", "uninstall_keeps_saves", "setup_window_copy", "wine_tools",
"get_catalog", "get_releases", "release_builds", "repo_readme", "system_requirements", "install_room",
    "libraries", "game_info", "game_sizes", "game_size", "build_check", "versions", "update_info", "report_counts",
    # getting and removing
    "install", "cancel", "pause", "uninstall", "uninstall_keeps_saves", "check_updates", "move_game", "locate_game",
    "forget_game", "adopt_check", "adopt_add", "add_github", "github_lookup", "remove_github",
    # playing
    "play", "stop", "set_exe", "forget_program", "game_programs", "open_folder",
    # setting up
    "game_setup", "setup_begin", "setup_end", "setup_inputs_run", "setup_copy", "setup_cancel", "setup_status",
    "setup_input_set", "setup_key_remove", "set_game_copy", "set_update_copy", "set_setup_mode", "copy_check", "copy_files",
    "game_support", "edition_pick", "set_prepare_opts", "free_up_space", "missing_files", "open_setup_log",
    "convert_plan", "convert_copy", "convert_cancel", "game_root", "scan_roms", "rom_matches", "emulator_folders",
    # each game's own settings
    "set_game_setting", "set_game_slider", "set_game_binding", "reset_game_bindings", "set_game_options", "game_action",
    "set_look", "looks_info", "ge_proton_install", "proton_now", "umu_repair", "gpu_choice", "prefer_fast_gpu",
    "dlss_state", "dlss_set", "dlss_fetch", "dlss_remove", "install_vcredist", "dll_check", "dll_aside", "unblock_game",
    "troubleshoot", "clean_start_next", "recent_log",
    # saves and backups
    "backups", "backup_now", "restore_backup", "saves_info", "saves_status", "saves_open", "saves_backup", "saves_restore",
    "saves_set_place", "saves_set_override", "saves_add_place", "saves_remove_place",
    # mods
    "mods_state", "mod_install", "mod_remove", "open_mods", "gb_install",
    # their settings, and their account for cloud saves
    "save_settings", "reset_settings", "set_proxy", "download_limits", "account_state", "account_start", "account_poll",
    "account_cancel", "account_signout", "saves_check", "saves_pick", "saves_play_without_cloud", "saves_cloud",
)

#: What their ``run()`` does before anything may be asked of it. Each is theirs, in their order.
INIT = """
    net::init(app.handle());
    let _ = ON_UNSAVED.set(on_unsaved);
    net::on_back(back_online);
    proton::set_data(&dir);
    {
        let l = Library::load(&dir);
        let pass = secret::open(&l.settings.proxy_pass).unwrap_or_default();
        if let Err(e) = net::set_proxy(&l.settings.proxy, &l.settings.proxy_url, &l.settings.proxy_user, &pass) {
            trail::note(format!("Proxy setting not used: {e}"));
        }
        ech::set_mode(&l.settings.hide_name);
    }
    let http = net::client_builder().build()?;
    #[allow(unused_mut)]
    let mut lib = Library::load(&dir);
    for g in lib.installed.values() {
        if let Some(what) = swap::recover(&g.path, Some(g)) {
            trail::note(format!("Update {}: {what}", g.id));
        }
    }
    saves::set_root(lib.settings.save_dir.clone());
    ingame::set_shots_root(lib.settings.screenshots_dir.clone());
    library::set_libraries(lib.settings.all_libraries());
    {
        let d = dir.clone();
        let installed: Vec<Installed> = lib.installed.values().cloned().collect();
        std::thread::spawn(move || saves::gather(&d, &installed));
    }
    if !lib.settings.proton_auto {
        lib.settings.proton_auto = true;
        if !lib.settings.proton && proton::runner().is_some() {
            lib.settings.proton = true;
            trail::note("Proton found: Windows recomps play through it");
        }
        let _ = lib.save(&dir);
    }
    {
        let (d, ids): (PathBuf, Vec<String>) = (dir.clone(), lib.installed.keys().cloned().collect());
        std::thread::spawn(move || ids.iter().for_each(|id| looks::tidy(&d, id)));
    }
    plugins::restore_aside(&dir);
    saves::use_chosen_device(&lib.settings.ui);
"""

AFTER = """
    ach::init(&app.state::<App>().dir);
    ach::sync_at_start(app.handle());
    {
        let a = app.handle().clone();
        let _ = std::fs::remove_dir_all(app.state::<App>().dir.join("playing"));
        std::thread::spawn(move || loop {
            std::thread::sleep(std::time::Duration::from_secs(20));
            let st = a.state::<App>();
            let ids: Vec<String> = st.running.lock().unwrap().keys().cloned().collect();
            for id in ids {
                let f = playing_file(&st.dir, &id);
                if let Ok(fh) = std::fs::OpenOptions::new().append(true).open(&f) {
                    let _ = fh.set_modified(std::time::SystemTime::now());
                }
            }
        });
    }
    {
        let h = app.handle().clone();
        std::thread::spawn(move || upgrade_setups(&h.state::<App>()));
    }
    {
        let h = app.handle().clone();
        tauri::async_runtime::spawn(async move {
            cloud::finish_open_sessions(&h).await;
            cloud::upload_pending(&h).await;
        });
    }
"""


#: What would put something of theirs on the screen, or needs a plugin of the launcher's: each is made to do
#: nothing, or to tell Playrax instead. ``(file, function, what it does first)``.
QUIET = (
    # the window that says a game is starting, the quick menu over a game, and the achievement cards
    ("start_wait.rs", "open", "return None;"),
    ("lib.rs", "build_overlay", "return Err(tauri::Error::WindowNotFound);"),
    ("ach.rs", "build_toast", "return Err(tauri::Error::WindowNotFound);"),
    ("ach.rs", "toast", 'let _ = app.emit("playrax-achievement", card.clone()); return;'),
    # keys taken from the whole desktop, whose plugin is not here (asking for it would panic)
    ("ingame.rs", "set_hotkeys", "return;"),
    # desktop notifications: Playrax says these itself
    ("ingame.rs", "notify", 'use tauri::Emitter; let _ = app.emit("playrax-notice", serde_json::json!({"title": title, "body": body})); return;'),
)
#: Events of the engine's own, beside theirs.
OWN_EVENTS = ("playrax-achievement", "playrax-notice")


def hush(src: Path) -> list[str]:
    """Do what :data:`QUIET` says to the source in ``src``. Gives the functions that are not there to be quieted."""
    lacking = []
    for file, name, first in QUIET:
        path = src / file
        text = path.read_text(encoding="utf-8") if path.is_file() else ""
        found = re.search(rf"\bfn {name}\s*(?:<[^>(]*>)?\(", text)
        if not found:
            lacking.append(f"{file}: {name}")
            continue
        body = text.index("{", _balanced(text, found.end() - 1, "(", ")"))
        if not text.startswith(f"\n    {first}", body + 1):
            path.write_text(text[:body + 1] + f"\n    {first}" + text[body + 1:], encoding="utf-8")
    return lacking


class Unfit(Exception):
    """Their source is no longer what this expects. The message says what was looked for."""


def _balanced(text: str, start: int, opening: str, closing: str) -> int:
    """Where the bracket opened at ``start`` closes. Brackets in strings and comments do not count."""
    depth, i, end = 0, start, len(text)
    while i < end:
        c = text[i]
        if c == '"':
            i += 1
            while i < end and text[i] != '"':
                i += 2 if text[i] == "\\" else 1
        elif text.startswith("//", i):
            i = text.find("\n", i)
            if i < 0:
                break
        elif c == "'" and i + 2 < end and (text[i + 2] == "'" or text[i + 1] == "\\"):
            i = text.find("'", i + 2)
        elif c == opening:
            depth += 1
        elif c == closing and not (c == ">" and text[i - 1] == "-"):
            depth -= 1
            if not depth:
                return i
        i += 1
    raise Unfit(f"an unclosed {opening}")


def _split(params: str) -> list[str]:
    """The parameters of a signature, apart at the commas that are between them."""
    out, depth, last = [], 0, 0
    for i, c in enumerate(params):
        if c in "(<[{":
            depth += 1
        elif c in ")]}" or c == ">" and params[i - 1] != "-":
            depth -= 1
        elif c == "," and not depth:
            out.append(params[last:i])
            last = i + 1
    out.append(params[last:])
    return [p.strip() for p in out if p.strip()]


def handlers(lib: str) -> dict[str, str]:
    """``{name: path}`` of the commands their window may call, from the list they give Tauri."""
    at = lib.find("generate_handler![")
    if at < 0:
        raise Unfit("the list of commands")
    body = lib[at + len("generate_handler!["):_balanced(lib, at + len("generate_handler!"), "[", "]")]
    body = re.sub(r"#\[[^\]]*\]", "", re.sub(r"//[^\n]*", "", body))
    return {path.strip().split("::")[-1]: path.strip() for path in body.split(",") if path.strip()}


def signature(source: str, name: str) -> tuple[bool, list[tuple[str, str]], str, bool]:
    """``(is async, [(parameter, type)], what it gives back, snake case names)`` of one command."""
    found = None
    for found in re.finditer(rf"#\[tauri::command([^\]]*)\]\s*(?:(?:#\[[^\]]*\]|///[^\n]*)\s*)*(?:pub(?:\([^)]*\))?\s+)?(async\s+)?fn {re.escape(name)}\b", source):
        break
    if found is None:
        raise Unfit(f"the command {name}")
    at = found.end()
    if source[at] == "<":
        at = _balanced(source, at, "<", ">") + 1
    close = _balanced(source, at, "(", ")")
    params = []
    for one in _split(source[at + 1:close]):
        one = re.sub(r"^(?:#\[[^\]]*\]\s*|///[^\n]*\n\s*)*", "", one)
        said = re.match(r"(?:mut\s+)?(\w+)\s*:\s*(.+)$", one, re.S)
        if not said:
            raise Unfit(f"a parameter of {name}")
        params.append((said[1], " ".join(said[2].split())))
    body = source.index("{", close)
    gives = source[close + 1:body].strip().removeprefix("->").strip()
    return bool(found[2]), params, gives, "snake_case" in found[1]


def camel(name: str) -> str:
    head, *rest = name.strip("_").split("_")
    return head + "".join(word[:1].upper() + word[1:] for word in rest)


def arm(name: str, path: str, is_async: bool, params, gives: str, snake: bool) -> str | None:
    """The line of the dispatcher for one command, or ``None`` if it wants a window."""
    lets, passed, handle = [], [], False
    for index, (param, kind) in enumerate(params):
        bare = kind.replace("tauri::", "")
        if bare == "AppHandle" or bare.startswith("AppHandle<"):
            passed.append("app.clone()")
            handle = True
        elif bare.startswith("State<"):
            passed.append("app.state::<App>()")
            handle = True
        elif re.match(r"&?(Window|WebviewWindow|Webview|Request|ipc::)", bare) or "Channel<" in bare:
            return None
        else:
            wanted = f'let a{index} = arg(&mut args, "{param if snake else camel(param)}")?;'
            if kind in ("&str", "&'_ str"):
                wanted = f'let a{index}: String = arg(&mut args, "{param if snake else camel(param)}")?;'
                passed.append(f"&a{index}")
            else:
                passed.append(f"a{index}")
            lets.append(wanted)
    call = f"{path}({', '.join(passed)}){'.await' if is_async else ''}"
    wrap = "checked" if re.match(r"(?:\w+::)*(Res|Result)\b", gives) else "plain"
    answer = f"{wrap}({call})" if gives else f"{{ {call}; plain(()) }}"
    if is_async:
        body = answer
    else:
        body = ("let app = app.clone(); " if handle else "") + f"blocking(move || {answer}).await"
    return f'        "{name}" => {{ {" ".join(lets)} {body} }}\n'


def events(sources: list[str]) -> list[str]:
    found = set()
    for source in sources:
        found.update(re.findall(r'\.emit(?:_to\(\s*[^,()]+,)?\(?\s*"([\w:/-]+)"', source))
    return sorted(e for e in found if not e.startswith("tauri://"))


def managed(lib: str) -> str:
    """Their ``app.manage(App { … });``, word for word: what they keep, however many things that comes to be."""
    at = lib.find("app.manage(App {")
    if at < 0:
        raise Unfit("where their launcher makes its state")
    return "    " + lib[at:_balanced(lib, at + len("app.manage"), "(", ")") + 1] + ";"


def driver(tauri_dir: Path) -> tuple[str, list[str]]:
    """``(the driver filled in for this source, the commands it could not have)``."""
    src = tauri_dir / "src"
    texts = {path: path.read_text(encoding="utf-8") for path in sorted(src.rglob("*.rs"))}
    lib = texts[src / "lib.rs"]
    known = handlers(lib)
    arms, had, lacking = [], [], []
    for name in COMMANDS:
        path = known.get(name)
        line = None
        if path:
            module = path.split("::")[:-1]
            where = src.joinpath(*module).with_suffix(".rs") if module else src / "lib.rs"
            try:
                line = arm(name, path, *signature(texts[where], name))
            except (KeyError, Unfit):
                line = None
        if line:
            arms.append(line)
            had.append(name)
        else:
            lacking.append(name)
    for needed in ("get_state", "get_catalog", "install", "play", "game_setup"):
        if needed not in had:
            raise Unfit(f"the command {needed}")
    listed = lambda names: ", ".join(f'"{n}"' for n in names)
    generated = (f"const COMMANDS: &[&str] = &[{listed(had)}];\n"
                 f"const EVENTS: &[&str] = &[{listed([*events(list(texts.values())), *OWN_EVENTS])}];\n\n"
                 "async fn dispatch(app: AppHandle, cmd: String, mut args: Args) -> Said {\n"
                 "    match cmd.as_str() {\n" + "".join(arms) +
                 '        _ => Err(serde_json::Value::String(format!("unknown command {cmd}"))),\n'
                 "    }\n}\n")
    text = (HERE / "driver.rs").read_text(encoding="utf-8")
    for marker, value in (("//@INIT@", INIT.strip("\n")), ("//@MANAGE@", managed(lib)), ("//@AFTER@", AFTER.strip("\n")), ("//@GENERATED@", generated)):
        text = text.replace(f"    {marker}" if marker != "//@GENERATED@" else marker, value)
    return text, lacking


def prepare(source: Path) -> list[str]:
    """Turn the unpacked source at ``source`` into the engine's. Gives the commands this release does not have."""
    tauri_dir = Path(source) / "src-tauri"
    text, lacking = driver(tauri_dir)
    (tauri_dir / "src" / "playrax_driver.rs").write_text(text, encoding="utf-8")
    lacking += hush(tauri_dir / "src")
    lib = tauri_dir / "src" / "lib.rs"
    body = lib.read_text(encoding="utf-8")
    if "mod playrax_driver;" not in body:
        lib.write_text(body + "\nmod playrax_driver;\npub use playrax_driver::headless as playrax_headless;\n", encoding="utf-8")
    (tauri_dir / "src" / "main.rs").write_text("fn main() {\n    recomplauncher_lib::playrax_headless()\n}\n", encoding="utf-8")
    config = tauri_dir / "tauri.conf.json"
    said = json.loads(config.read_text(encoding="utf-8"))
    said.setdefault("app", {})["windows"] = []
    said.setdefault("build", {})["frontendDist"] = "../playrax-empty"
    config.write_text(json.dumps(said, indent=2), encoding="utf-8")
    empty = Path(source) / "playrax-empty"
    empty.mkdir(exist_ok=True)
    (empty / "index.html").write_text("<!doctype html>\n", encoding="utf-8")
    return lacking
