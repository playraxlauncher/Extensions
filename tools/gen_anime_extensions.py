#!/usr/bin/env python3
"""Generate the four an-anime-team game extensions from one set of templates.

Genshin Impact, Honkai Impact 3rd, Honkai: Star Rail and Zenless Zone Zero all
work the same way: Playrax builds a small helper on the an-anime-team launcher
SDK and drives it from its own windows. Only names, SDK features, the game's
executable and a few state variants differ, so the code lives in
``scripts/templates/anime`` and this script stamps it out.

    python3 scripts/gen_anime_extensions.py
"""

from __future__ import annotations

import json
import textwrap
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
TEMPLATES = REPO / "scripts" / "templates" / "anime"

SOPHON_REPAIR = '''fn repair() -> anyhow::Result<()> {
    let config = Config::get()?;
    let client = reqwest::blocking::Client::new();
    let path = config.game.path.for_edition(config.launcher.edition);
    let branches = sophon::api::get_game_branches_info(&client, &config.launcher.edition.into())?;
    let branch = branches
        .get_game_branch_by_id_or_biz_latest(config.launcher.edition.__GAME_ID_FN__())
        .ok_or_else(|| anyhow::anyhow!("the game's branch was not found"))?;
    let main = branch.main.as_ref().context("no main manifest")?;
    let downloads = sophon::api::get_game_download_sophon_info(&client, main, &config.launcher.edition.into())?;
    let manifest = downloads.manifests.iter()
        .find(|m| m.matching_field == "game")
        .context("the game manifest was not found")?;
    let mut installer = SophonInstaller::new(
        client.clone(), manifest,
        config.launcher.temp.as_ref().unwrap_or(&std::env::temp_dir()))?;
    installer.mode_repair = true;
    step("Checking every file");
    let _ = installer.install(path, config.launcher.repairer.threads as usize, Box::new(|update| match update {
        SophonRepairerUpdate::CheckingFilesProgress { passed, total } => progress("checking", passed, total),
        SophonRepairerUpdate::DownloadingProgressFiles { downloaded_files, total_files } =>
            progress("repairing", downloaded_files, total_files),
        _ => {}
    }));
    note("Repair finished.");
    Ok(())
}'''

INTEGRITY_REPAIR = '''fn repair() -> anyhow::Result<()> {
    let config = Config::get()?;
    let path = game_path()?;
    if !path.join("__EXE__").exists() {
        note("Nothing to repair – the game is not installed.");
        return Ok(());
    }
    step("Checking every file");
    let files = repairer::try_get_integrity_files(config.launcher.edition, None)
        .context("the file list could not be fetched")?;
    let total: u64 = files.iter().map(|f| f.size).sum();
    let threads = config.launcher.repairer.threads.max(1);
    let median = (total / threads as u64).max(1);
    let (tx, rx) = std::sync::mpsc::channel();
    let mut index = 0usize;
    for _ in 0..threads {
        let mut batch = Vec::new();
        let mut size = 0u64;
        while index < files.len() {
            batch.push(files[index].clone());
            size += files[index].size;
            index += 1;
            if size >= median { break; }
        }
        let tx = tx.clone();
        let path = path.clone();
        let fast = config.launcher.repairer.fast;
        std::thread::spawn(move || {
            for file in batch {
                let ok = if fast { file.fast_verify(&path) } else { file.verify(&path) };
                let _ = tx.send((file, ok));
            }
        });
    }
    drop(tx);
    let mut broken = Vec::new();
    let mut done = 0u64;
    while let Ok((file, ok)) = rx.recv() {
        done += file.size;
        if !ok { broken.push(file); }
        progress("checking", done, total);
    }
    let count = broken.len() as u64;
    for (i, file) in broken.into_iter().enumerate() {
        progress("repairing", i as u64 + 1, count);
        file.repair(&path)?;
    }
    note("Repair finished.");
    Ok(())
}'''

DIFF_ARMS = """        DiffUpdate::InstallerUpdate(InstallerUpdate::DownloadingProgress(curr, total)) =>
            progress("downloading", curr, total),
        DiffUpdate::InstallerUpdate(InstallerUpdate::UnpackingProgress(curr, total)) =>
            progress("unpacking", curr, total),
        DiffUpdate::SophonInstallerUpdate(sophon::installer::Update::DownloadingProgressBytes {
            downloaded_bytes, total_bytes }) => progress("downloading", downloaded_bytes, total_bytes),
        DiffUpdate::SophonInstallerUpdate(sophon::installer::Update::CheckingFilesProgress {
            passed, total }) => progress("checking", passed, total),
        DiffUpdate::SophonPatcherUpdate(sophon::updater::Update::DownloadingProgressBytes {
            downloaded_bytes, total_bytes }) => progress("downloading", downloaded_bytes, total_bytes),
        DiffUpdate::SophonPatcherUpdate(sophon::updater::Update::PatchingProgress {
            patched_files, total_files }) => progress("patching", patched_files, total_files),
        DiffUpdate::ApplyingHdiffProgress(curr, total) => progress("patching", curr, total),
        DiffUpdate::RemovingOutdatedProgress(curr, total) => progress("cleaning", curr, total),"""

CLASSIC_ARMS = """        DiffUpdate::InstallerUpdate(InstallerUpdate::DownloadingProgress(curr, total)) =>
            progress("downloading", curr, total),
        DiffUpdate::InstallerUpdate(InstallerUpdate::UnpackingProgress(curr, total)) =>
            progress("unpacking", curr, total),
        DiffUpdate::ApplyingHdiffProgress(curr, total) => progress("patching", curr, total),
        DiffUpdate::RemovingOutdatedProgress(curr, total) => progress("cleaning", curr, total),"""

HONKAI_ARMS = """        DiffUpdate::Installer(sophon::installer::Update::DownloadingProgressBytes {
            downloaded_bytes, total_bytes }) => progress("downloading", downloaded_bytes, total_bytes),
        DiffUpdate::Installer(sophon::installer::Update::CheckingFilesProgress {
            passed, total }) => progress("checking", passed, total),
        DiffUpdate::Patcher(sophon::updater::Update::DownloadingProgressBytes {
            downloaded_bytes, total_bytes }) => progress("downloading", downloaded_bytes, total_bytes),
        DiffUpdate::Patcher(sophon::updater::Update::PatchingProgress {
            patched_files, total_files }) => progress("patching", patched_files, total_files),"""

NO_REPAIR = '''fn repair() -> anyhow::Result<()> {
    note("The SDK cannot check __GAME_NAME__'s files yet – reinstalling is the only way to fix them.");
    Ok(())
}'''

ENV_EMULATION = '''    if config.launcher.environment != anime_launcher_sdk::__MODULE__::env_emulation::Environment::PC {
        let game = Game::new(&path, config.launcher.edition);
        if let Ok(version) = game.get_version() {
            fs::write(path.join("config.ini"),
                      config.launcher.environment.generate_config(version.to_string()))?;
        }
    }'''

PATCH_CMD = '''        "patch" => update_patch()?,'''

PATCH_FN = '''
fn update_patch() -> anyhow::Result<()> {
    let config = Config::get()?;
    step("Installing the community patch");
    let patch = jadeite::get_latest()?;
    patch.install(config.patch.path, move |update| match update {
        InstallerUpdate::DownloadingProgress(curr, total) => progress("downloading", curr, total),
        InstallerUpdate::UnpackingProgress(curr, total) => progress("unpacking", curr, total),
        _ => {}
    })?;
    note("The patch is installed.");
    Ok(())
}'''

GAMES = [
    dict(
        id="genshin_impact", short="GI", name="Genshin Impact", module="genshin",
        bin="playrax-genshin", exe="GenshinImpact.exe", config_dir="anime-game-launcher",
        features=["genshin", "config", "game", "states", "sessions", "components",
                  "fps-unlocker", "environment-emulation"],
        mod="GIMI",
        homepage="https://genshin.hoyoverse.com/", year=2020,
        genres=("Action RPG", "Open World", "Gacha"),
        modes=("Single player", "Co-operative"), themes=("Fantasy", "Anime"),
        # https://genshin.hoyoverse.com/en/home
        description=('Genshin Impact is an open-world action RPG. In the game, set forth on a journey across a '
                     'fantasy world called Teyvat. In this vast world, you can explore seven nations, meet a '
                     'diverse cast of characters with unique personalities and abilities, and fight powerful '
                     'enemies together with them, all on the way during your quest to find your lost sibling.'),
        voice=True, env_emulation=True, patch=False, repair="sophon", diff_arms="sophon",
        download_threads="config.launcher.sophon.threads as usize", game_id_fn="game_id",
        states=["PrefixNotExists", "DxvkNotInstalled", "TelemetryNotDisabled", "PredownloadAvailable",
                "FolderMigrationRequired"],
    ),
    dict(
        id="honkai_star_rail", short="HSR", name="Honkai: Star Rail", module="star_rail",
        bin="playrax-starrail", exe="StarRail.exe", config_dir="honkers-railway-launcher",
        features=["star-rail", "config", "game", "states", "sessions", "star-rail-patch", "components"],
        mod="SRMI",
        homepage="https://hsr.hoyoverse.com/", year=2023,
        genres=("Turn-Based RPG", "Sci-Fi", "Gacha"),
        modes=("Single player",), themes=("Sci-fi", "Anime", "Space"),
        # https://hsr.hoyoverse.com/en-us/home
        description=('Honkai: Star Rail is an all-new strategy-RPG title in the Honkai series that takes '
                     'players on a cosmic adventure across the stars. Hop aboard the Astral Express and '
                     "experience the galaxy's infinite wonders on this journey filled with adventure and "
                     'thrill.'),
        voice=True, env_emulation=False, patch=True, repair="sophon", diff_arms="sophon",
        download_threads="config.launcher.sophon.threads as usize", game_id_fn="api_game_id",
        states=["PrefixNotExists", "DxvkNotInstalled", "TelemetryNotDisabled", "Mfc140NotInstalled",
                "PredownloadAvailable", "PatchNotInstalled", "PatchUpdateAvailable",
                "PatchNotVerified", "PatchConcerning"],
    ),
    dict(
        id="zenless_zone_zero", short="ZZZ", name="Zenless Zone Zero", module="zzz",
        bin="playrax-zzz", exe="ZenlessZoneZero.exe", config_dir="sleepy-launcher",
        features=["zzz", "config", "game", "states", "sessions", "components",
                  "environment-emulation", "sandbox"],
        mod="ZZMI",
        homepage="https://zenless.hoyoverse.com/", year=2024,
        genres=("Action", "Urban Fantasy", "Gacha"),
        modes=("Single player",), themes=("Urban fantasy", "Anime"),
        # the App Store listing by COGNOSPHERE PTE. LTD.
        description=('Zenless Zone Zero is an all-new 3D action game from HoYoverse that takes place in a near '
                     'future, with the world plagued by a mysterious disaster known as “Hollows.”'),
        voice=True, env_emulation=True, patch=False, repair="none", diff_arms="classic",
        download_threads="4", game_id_fn="game_id",
        states=["PredownloadAvailable", "FolderMigrationRequired"],
    ),
    dict(
        id="honkai_impact_3rd", short="HI3", name="Honkai Impact 3rd", module="honkai",
        bin="playrax-honkai", exe="BH3.exe", config_dir="honkers-launcher",
        features=["honkai", "config", "game", "states", "sessions", "components"],
        mod="HIMI",
        homepage="https://honkaiimpact3.hoyoverse.com/", year=2016,
        genres=("Action", "Hack and slash", "Gacha"),
        modes=("Single player", "Multiplayer"), themes=("Sci-fi", "Anime"),
        # https://honkaiimpact3.hoyoverse.com/global/en-us/home
        description=('In this Honkai-corrupted world, the Valkyries, brave girls with Honkai resistance, have '
                     'been fighting for all that is beautiful in the world.'),
        voice=False, env_emulation=False, patch=False, repair="sophon", diff_arms="honkai",
        download_threads="1", game_id_fn="api_game_id",
        states=["PrefixNotExists"],
    ),
]

# variant -> (match pattern, the name Playrax uses for it)
STATES = {
    "PrefixNotExists": ("LauncherState::PrefixNotExists", "prefix-missing"),
    "DxvkNotInstalled": ("LauncherState::DxvkNotInstalled", "dxvk-missing"),
    "TelemetryNotDisabled": ("LauncherState::TelemetryNotDisabled", "telemetry"),
    "Mfc140NotInstalled": ("LauncherState::Mfc140NotInstalled", "mfc140-missing"),
    "PredownloadAvailable": ("LauncherState::PredownloadAvailable { .. }", "predownload"),
    "FolderMigrationRequired": ("LauncherState::FolderMigrationRequired { .. }", "migration"),
    "PatchNotInstalled": ("LauncherState::PatchNotInstalled", "patch-missing"),
    "PatchUpdateAvailable": ("LauncherState::PatchUpdateAvailable", "patch-update"),
    "PatchNotVerified": ("LauncherState::PatchNotVerified", "patch-unverified"),
    "PatchConcerning": ("LauncherState::PatchConcerning", "patch-concerning"),
    "VoiceNotInstalled": ("LauncherState::VoiceNotInstalled(_)", "voice-missing"),
    "VoiceUpdateAvailable": ("LauncherState::VoiceUpdateAvailable(_)", "voice-update"),
}


def config_json(game: dict) -> str:
    """The SDK's config.json, as Python source for the extension's aagl.py."""
    config = {
        "launcher": {
            "language": "en-us", "edition": 0, "style": "Modern", "video_background": True,
            "background_index": 0, "temp": "@TEMP@", "sophon": {"threads": 4},
            "repairer": {"threads": 4, "fast": False}, "environment": "PC", "behavior": "Hide",
        },
        "game": {
            "path": {"global": "@GAME@", "china": "@GAME@"},
            "wine": {
                "prefix": "@PREFIX@", "builds": "@RUNNERS@", "selected": None, "sync": "FSync",
                "language": "System", "borderless": False,
                "drives": {"drive_c": True, "game_folder": "G", "map_folders": {}},
                "virtual_desktop": {"enabled": False, "width": 1920, "height": 1080},
                "shared_libraries": {"wine": True, "gstreamer": True},
                "timeout_fix": True, "winewayland": False,
            },
            "dxvk": {"builds": "@DXVKS@"},
            "enhancements": {
                "fsr": {"strength": 2, "quality": "Balanced", "enabled": False},
                "gamemode": False, "hud": "None",
                "fps_unlocker": {"path": "@FPS@", "enabled": False,
                                 "config": {"fps": 120, "interval": 5000}},
                "gamescope": {"enabled": False, "window_mode": "Default"},
            },
            "environment": {}, "command": None,
        },
        "components": {"path": "@COMPONENTS@", "servers": ["https://github.com/an-anime-team/components"]},
    }
    import pprint
    text = pprint.pformat(config, indent=4, width=100, sort_dicts=False)
    for marker, expression in (("'@TEMP@'", "str(TEMP_DIR)"), ("'@GAME@'", "str(GAME_DIR)"),
                               ("'@PREFIX@'", "str(PREFIX)"), ("'@RUNNERS@'", "str(RUNNERS)"),
                               ("'@DXVKS@'", "str(DXVKS)"), ("'@COMPONENTS@'", "str(COMPONENTS)"),
                               ("'@FPS@'", 'str(CONFIG_PATH.parent / "fps-unlocker")')):
        text = text.replace(marker, expression)
    return textwrap.indent(text, "    ").lstrip()


def literal(text: str, indent: int, width: int = 112) -> str:
    pieces = []
    paragraphs = text.split("\n\n")
    for i, para in enumerate(paragraphs):
        lines = textwrap.wrap(para, width - indent - 4) or [""]
        for j, line in enumerate(lines):
            tail = " " if j < len(lines) - 1 else ("\n\n" if i < len(paragraphs) - 1 else "")
            pieces.append(json.dumps(line + tail, ensure_ascii=False))
    return ("\n" + " " * indent).join(pieces)


def rust(game: dict) -> str:
    text = (TEMPLATES / "main.rs.in").read_text()
    names = list(game["states"]) + (["VoiceNotInstalled", "VoiceUpdateAvailable"] if game["voice"] else [])
    state_arms = "\n".join(f'        {STATES[name][0]} => "{STATES[name][1]}",' for name in names)
    voice_diffs = (" | LauncherState::VoiceNotInstalled(diff) "
                   "| LauncherState::VoiceUpdateAvailable(diff)") if game["voice"] else ""
    repair = {"sophon": SOPHON_REPAIR, "integrity": INTEGRITY_REPAIR, "none": NO_REPAIR}[game["repair"]]
    extra_use = []
    repair_use = ("use anime_launcher_sdk::anime_game_core::sophon::installer::"
                  "{SophonInstaller, Update as SophonRepairerUpdate};") if game["repair"] == "sophon" else ""
    if game["repair"] == "integrity":
        extra_use.append(f"use anime_launcher_sdk::anime_game_core::{game['module']}::repairer;")
    text = text.replace("__REPAIR_USE__\n", repair_use + "\n" if repair_use else "")
    text = text.replace("__EXTRA_USE__", "\n".join(extra_use))
    text = text.replace("__PATCH_CMD__", PATCH_CMD if game["patch"] else "")
    text = text.replace("__STATE_ARMS__", state_arms)
    text = text.replace("__VOICE_DIFF_ARMS__", voice_diffs)
    text = text.replace("__ENV_EMULATION__", ENV_EMULATION if game["env_emulation"] else "")
    # the template's own repair() is replaced by the one this game can use
    start = text.index("fn repair() -> anyhow::Result<()> {")
    end = text.index("\n}\n", start) + 3
    text = text[:start] + repair.strip() + "\n" + text[end:]
    if game["patch"]:
        text = text.rstrip() + "\n" + PATCH_FN + "\n"
    for marker, value in (("__MODULE__", game["module"]), ("__EXE__", game["exe"]),
                          ("__GAME_NAME__", game["name"]),
                          ("__DOWNLOAD_THREADS__", game["download_threads"]),
                          ("__GAME_ID_FN__", game.get("game_id_fn", "game_id")),
                          ("__DIFF_ARMS__", {"sophon": DIFF_ARMS, "classic": CLASSIC_ARMS, "honkai": HONKAI_ARMS}[game["diff_arms"]])):
        text = text.replace(marker, value)
    return "\n".join(line.rstrip() for line in text.splitlines() if line.strip() or True) + "\n"


def cargo(game: dict) -> str:
    text = (TEMPLATES / "Cargo.toml.in").read_text()
    features = ", ".join(f'"{f}"' for f in game["features"])
    return text.replace("__BIN__", game["bin"]).replace("__FEATURES__", features)


def aagl(game: dict) -> str:
    text = (TEMPLATES / "aagl.py.in").read_text()
    text = text.replace("__CONFIG_JSON__", config_json(game))
    text = text.replace("__CORE_FEATURES__", '\\"all\\", \\"patch-mfc140\\", \\"sophon\\"')
    for marker, value in (("__ID__", game["id"]), ("__GAME_NAME__", game["name"]),
                          ("__SHORT__", game["short"]), ("__EXE__", game["exe"]),
                          ("__BIN__", game["bin"]), ("__CONFIG_DIR__", game["config_dir"]),
                          ("__MOD_NAME__", game["mod"])):
        text = text.replace(marker, value)
    return text


def init(game: dict) -> str:
    text = (TEMPLATES / "__init__.py.in").read_text()
    text = text.replace("__DESCRIPTION__", "(" + literal(game["description"], 21) + ")")
    text = text.replace("__GENRES__", repr(game["genres"]))
    text = text.replace("__MODES__", repr(game["modes"]))
    text = text.replace("__THEMES__", repr(game["themes"]))
    text = text.replace("__YEAR__", str(game["year"]))
    for marker, value in (("__ID__", game["id"]), ("__GAME_NAME__", game["name"]),
                          ("__MOD_NAME__", game["mod"]), ("__HOMEPAGE__", game["homepage"])):
        text = text.replace(marker, value)
    return text


def manifest(game: dict) -> str:
    return json.dumps({
        "id": game["id"], "name": game["name"], "version": "2.0.0", "api": 2, "kind": "game",
        # The mod loader and the Mods tab are a library extension; every one of
        # these games brings it along rather than carrying its own copy.
        "requires": ["migoto_mods"],
        "default_enabled": False,
        "description": game["description"].split("\n")[0],
        "author": "Playrax", "license": "GPL-3.0-or-later",
    }, indent=2, ensure_ascii=False) + "\n"


def main() -> None:
    for game in GAMES:
        folder = REPO / "extensions" / game["id"]
        (folder / "launcher").mkdir(parents=True, exist_ok=True)
        (folder / "assets").mkdir(parents=True, exist_ok=True)
        (folder / "launcher" / "main.rs").write_text(rust(game))
        (folder / "launcher" / "Cargo.toml.in").write_text(cargo(game))
        (folder / "aagl.py").write_text(aagl(game))
        (folder / "__init__.py").write_text(init(game))
        (folder / "manifest.json").write_text(manifest(game))
        print(f"  {game['id']:22} {game['module']:10} {game['mod']:5} repair={game['repair']}")


if __name__ == "__main__":
    main()
