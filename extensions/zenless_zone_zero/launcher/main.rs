// Playrax's helper for Zenless Zone Zero, built on the an-anime-team launcher SDK.
//
// It does exactly what Playrax's old terminal launcher did – state, download,
// update, repair, Wine and DXVK builds, telemetry, launch – but it never asks
// anything and never draws a menu. Playrax's own window drives it and reads
// the lines below:
//
//     @step <text>                  what is happening now
//     @progress <stage> <cur> <max> a progress bar
//     @log <text>                   a line for the output view
//     @json <payload>               the answer to `status` or `wine-list`
//
// Zenless Zone Zero is the one game on the SDK's newer line (1.37 and up),
// where everything there is to download is one state holding a VersionDiff. The
// other three are on 1.36, whose states are finer; see their main.rs.

use anyhow::Context;
use anime_launcher_sdk::zzz::game;
use anime_launcher_sdk::zzz::states::LauncherState;
use anime_launcher_sdk::config::ConfigExt;
use anime_launcher_sdk::zzz::config::Config;
use anime_launcher_sdk::anime_game_core::prelude::*;
use anime_launcher_sdk::anime_game_core::zzz::prelude::*;
use anime_launcher_sdk::anime_game_core::sophon;
use anime_launcher_sdk::anime_game_core::sophon::api::ApiContext;
use anime_launcher_sdk::anime_game_core::sophon::installer::{SophonInstaller, Update as RepairUpdate};
use anime_launcher_sdk::components::{wine, dxvk};
use anime_launcher_sdk::wincompatlib::prelude::*;

use std::fs;
use std::path::PathBuf;

fn step(text: &str) { println!("@step {}", text); }
fn note(text: &str) { println!("@log {}", text); }
fn progress(stage: &str, curr: u64, total: u64) { println!("@progress {} {} {}", stage, curr, total); }
fn answer(value: serde_json::Value) { println!("@json {}", value); }

fn main() -> anyhow::Result<()> {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let command = args.first().map(String::as_str).unwrap_or("status");
    ensure_config()?;
    match command {
        "status" => status()?,
        "prepare" => prepare()?,
        "update" => update()?,
        "repair" => repair()?,
        "telemetry" => disable_telemetry()?,
        "wine-list" => wine_list()?,
        "wine-install" => wine_install(args.get(1).map(String::as_str))?,
        "wine-use" => wine_use(args.get(1).context("no Wine version given")?)?,
        "dxvk" => install_dxvk()?,
        "launch" => launch()?,

        other => {
            eprintln!("unknown command: {}", other);
            std::process::exit(2);
        }
    }
    Ok(())
}

// ── config ───────────────────────────────────────────────────────────────────
// Playrax writes config.json before calling this, so here we only make sure the
// folders it points at exist.
fn ensure_config() -> anyhow::Result<()> {
    let config = Config::get()?;
    fs::create_dir_all(&config.game.wine.builds)?;
    fs::create_dir_all(&config.game.dxvk.builds)?;
    fs::create_dir_all(&config.components.path)?;
    if let Some(ref temp) = config.launcher.temp {
        fs::create_dir_all(temp)?;
    }
    Ok(())
}

fn game_path() -> anyhow::Result<PathBuf> {
    let config = Config::get()?;
    Ok(config.game.path.for_edition(&config.launcher.edition).to_path_buf())
}

fn state_name(state: &LauncherState) -> &'static str {
    match state {
        LauncherState::Launch => "ready",
        LauncherState::WineNotInstalled => "wine-missing",
        LauncherState::PrefixNotExists => "prefix-missing",
        LauncherState::DxvkNotInstalled => "dxvk-missing",
        LauncherState::FolderMigrationRequired { .. } => "migration",
        LauncherState::GameDiff(VersionDiff::NotInstalled { .. }) => "game-missing",
        LauncherState::GameDiff(VersionDiff::Diff { .. }) => "game-update",
        LauncherState::GameDiff(VersionDiff::Predownload { .. }) => "predownload",
        LauncherState::GameDiff(VersionDiff::Latest { .. }) => "ready",
        _ => "other",
    }
}

fn pending_diff(state: &LauncherState) -> Option<VersionDiff> {
    match state {
        LauncherState::GameDiff(diff @ (VersionDiff::NotInstalled { .. } | VersionDiff::Diff { .. })) => Some(diff.clone()),
        _ => None,
    }
}

// ── status ───────────────────────────────────────────────────────────────────
fn status() -> anyhow::Result<()> {
    let config = Config::get()?;
    let path = game_path()?;
    let state = LauncherState::get_from_config()?;
    let diff = pending_diff(&state);
    let version = Game::new(&path, config.launcher.edition).get_version().ok().map(|v| v.to_string());
    let downloaded = wine::get_downloaded(&config.components.path, &config.game.wine.builds)
        .map(|groups| groups.iter().flat_map(|g| g.versions.iter().map(|v| v.name.clone())).collect::<Vec<_>>())
        .unwrap_or_default();
    let name = state_name(&state);
    // The debug text is only useful when Playrax has no name for the state; it
    // is enormous otherwise (the whole download manifest).
    let detail = if name == "other" {
        let text = format!("{:?}", state);
        text.chars().take(200).collect::<String>()
    } else {
        String::new()
    };
    answer(serde_json::json!({
        "state": name,
        "detail": detail,
        "installed": path.join("ZenlessZoneZero.exe").exists(),
        "version": version,
        "download_size": diff.as_ref().and_then(|d| d.downloaded_size()).unwrap_or(0),
        "game_path": path.to_string_lossy(),
        "prefix": config.game.wine.prefix.join("drive_c").exists(),
        "wine_selected": config.game.wine.selected,
        "wine_downloaded": downloaded,
    }));
    Ok(())
}

// ── getting ready ────────────────────────────────────────────────────────────
fn prepare() -> anyhow::Result<()> {
    let config = Config::get()?;
    if config.get_selected_wine()?.is_none() || config.game.wine.selected.is_none() {
        step("Downloading Wine");
        wine_install(None)?;
    }
    if !config.game.wine.prefix.join("drive_c").exists() {
        step("Creating the Wine prefix");
        create_prefix()?;
    }
    step("Installing DXVK");
    install_dxvk()?;
    step("Installing the Visual C++ runtime");
    let config = Config::get()?;
    anime_launcher_sdk::anime_game_core::patches::mfc140::install(
        &config.game.wine.prefix, config.launcher.temp.as_ref())?;
    note("The Windows environment is ready.");
    Ok(())
}

fn create_prefix() -> anyhow::Result<()> {
    let config = Config::get()?;
    let selected = config.get_selected_wine()?.context("no Wine version selected")?;
    let builds_dir = config.game.wine.builds.join(&selected.name);
    let wine = selected.to_wine(&config.components.path, Some(&builds_dir))
        .with_prefix(&config.game.wine.prefix)
        .with_loader(WineLoader::Current);
    wine.init_prefix(None::<&str>)?;
    Ok(())
}

fn install_dxvk() -> anyhow::Result<()> {
    let config = Config::get()?;
    let selected = config.get_selected_wine()?.context("no Wine version selected")?;
    let builds_dir = config.game.wine.builds.join(&selected.name);
    let wine = selected.to_wine(&config.components.path, Some(&builds_dir))
        .with_prefix(&config.game.wine.prefix)
        .with_loader(WineLoader::Current);
    let latest = dxvk::Version::latest(&config.components.path)?;
    let dxvk_path = config.game.dxvk.builds.join(&latest.name);
    if !dxvk_path.exists() {
        let mut installer = Installer::new(&latest.uri)?;
        if let Some(temp) = &config.launcher.temp {
            installer = installer.with_temp_folder(temp.clone());
        }
        installer.install(&config.game.dxvk.builds, move |update| match update {
            InstallerUpdate::DownloadingProgress(curr, total) => progress("downloading", curr, total),
            InstallerUpdate::UnpackingProgress(curr, total) => progress("unpacking", curr, total),
            _ => {}
        });
    }
    Dxvk::install(&wine, dxvk_path, InstallParams::default())?;
    Ok(())
}

// ── the game itself ──────────────────────────────────────────────────────────
fn update() -> anyhow::Result<()> {
    // The game and its voice packs are separate diffs; the state reports one at
    // a time, so keep going until there is nothing left to do.
    for _ in 0..8 {
        let state = LauncherState::get_from_config()?;
        match pending_diff(&state) {
            None => {
                note(&format!("Nothing left to download ({}).", state_name(&state)));
                return Ok(());
            }
            Some(diff) => {
                let size = diff.downloaded_size().unwrap_or(0);
                step(&format!("Downloading {}", prettify_bytes(size)));
                install_diff(diff)?;
            }
        }
    }
    Ok(())
}

fn install_diff(mut diff: VersionDiff) -> anyhow::Result<()> {
    let config = Config::get()?;
    let path = game_path()?;
    if let Some(temp) = config.launcher.temp.clone() {
        diff = diff.with_temp_folder(temp);
    }
    diff.install_to(path, config.launcher.sophon.threads as usize, move |update| match update {
        DiffUpdate::InstallerUpdate(InstallerUpdate::DownloadingProgress(curr, total)) =>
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
        DiffUpdate::RemovingOutdatedProgress(curr, total) => progress("cleaning", curr, total),
        _ => {}
    }).context("the update could not be installed")?;
    note("Update installed.");
    Ok(())
}

fn repair() -> anyhow::Result<()> {
    let config = Config::get()?;
    let path = game_path()?;
    if !path.join("ZenlessZoneZero.exe").exists() {
        anyhow::bail!("Zenless Zone Zero is not installed yet");
    }
    let edition = config.launcher.edition;
    let api = ApiContext::new(edition.into());
    let branches = api.game_branches()?;
    let package = branches.as_ref().package_latest(edition.api_game_id(), false)
        .context("the game's branch was not found")?;
    let downloads = package.downloads()?;
    let game = downloads.as_ref().for_component("game").context("the game manifest was not found")?;
    let mut installer = SophonInstaller::new(
        game, config.launcher.temp.clone().unwrap_or_else(std::env::temp_dir))?;
    installer.mode_repair = true;
    step("Checking every file");
    installer.install(&path, config.launcher.repairer.threads as usize, Box::new(|update| match update {
        RepairUpdate::CheckingFilesProgress { passed, total } => progress("checking", passed, total),
        RepairUpdate::DownloadingProgressFiles { downloaded_files, total_files } =>
            progress("repairing", downloaded_files, total_files),
        _ => {}
    })).context("the files could not be repaired")?;
    note("Repair finished.");
    Ok(())
}

fn disable_telemetry() -> anyhow::Result<()> {
    let config = Config::get()?;
    let servers = config.launcher.edition.telemetry_servers();
    let entries = servers.iter().map(|s| format!("0.0.0.0 {}", s)).collect::<Vec<_>>().join(" ; ");
    let command = format!("echo '\n{}\n' >> /etc/hosts", entries);
    let status = std::process::Command::new("pkexec").arg("bash").arg("-c").arg(&command).status()?;
    if status.success() {
        note("The telemetry servers are blocked in /etc/hosts.");
    } else {
        anyhow::bail!("the change to /etc/hosts was refused");
    }
    Ok(())
}

// ── Wine builds ──────────────────────────────────────────────────────────────
fn wine_list() -> anyhow::Result<()> {
    let config = Config::get()?;
    let groups = wine::get_groups(&config.components.path)?;
    let downloaded: Vec<String> = wine::get_downloaded(&config.components.path, &config.game.wine.builds)
        .map(|g| g.iter().flat_map(|g| g.versions.iter().map(|v| v.name.clone())).collect())
        .unwrap_or_default();
    let mut versions = Vec::new();
    for group in &groups {
        for version in &group.versions {
            versions.push(serde_json::json!({
                "name": version.name,
                "title": version.title,
                "group": group.title,
                "downloaded": downloaded.contains(&version.name),
                "suggested": versions.is_empty(),        // the newest build of the first group
            }));
        }
    }
    answer(serde_json::json!({
        "selected": config.game.wine.selected,
        "versions": versions,
    }));
    Ok(())
}

fn wine_install(name: Option<&str>) -> anyhow::Result<()> {
    let config = Config::get()?;
    let groups = wine::get_groups(&config.components.path)?;
    let mut chosen: Option<wine::Version> = None;
    for group in &groups {
        for version in &group.versions {
            let wanted = match name {
                Some(name) => version.name == name,
                None => true,                            // no name given: the newest build
            };
            if wanted && chosen.is_none() {
                chosen = Some(version.clone());
            }
        }
    }
    let version = chosen.context("that Wine version is not on the list")?;
    if !version.is_downloaded_in(&config.game.wine.builds) {
        fs::create_dir_all(&config.game.wine.builds)?;
        step(&format!("Downloading {}", version.title));
        let mut installer = Installer::new(&version.uri)?;
        if let Some(temp) = &config.launcher.temp {
            installer = installer.with_temp_folder(temp.clone());
        }
        installer.install(&config.game.wine.builds, move |update| match update {
            InstallerUpdate::DownloadingProgress(curr, total) => progress("downloading", curr, total),
            InstallerUpdate::UnpackingProgress(curr, total) => progress("unpacking", curr, total),
            _ => {}
        });
    }
    wine_use(&version.name)?;
    Ok(())
}

fn wine_use(name: &str) -> anyhow::Result<()> {
    let mut config = Config::get()?;
    config.game.wine.selected = Some(name.to_string());
    Config::update_raw(config)?;
    let config = Config::get()?;
    let selected = config.get_selected_wine()?.context("that Wine version is not installed")?;
    let builds_dir = config.game.wine.builds.join(&selected.name);
    let wine = selected.to_wine(&config.components.path, Some(&builds_dir))
        .with_prefix(&config.game.wine.prefix)
        .with_loader(WineLoader::Current);
    if config.game.wine.prefix.join("drive_c").exists() {
        wine.update_prefix(None::<&str>)?;
    }
    note(&format!("Using {}.", selected.title));
    Ok(())
}

// ── play ─────────────────────────────────────────────────────────────────────
fn launch() -> anyhow::Result<()> {
    let config = Config::get()?;
    let path = game_path()?;
    if !path.join("ZenlessZoneZero.exe").exists() {
        anyhow::bail!("Zenless Zone Zero is not installed yet");
    }
    if !config.game.wine.prefix.join("drive_c").exists() {
        step("Creating the Wine prefix");
        create_prefix()?;
    }
    if config.launcher.environment != anime_launcher_sdk::zzz::env_emulation::Environment::PC {
        let game = Game::new(&path, config.launcher.edition);
        if let Ok(version) = game.get_version() {
            fs::write(path.join("config.ini"),
                      config.launcher.environment.generate_config(version.to_string()))?;
        }
    }
    step("Starting Zenless Zone Zero");
    let _ = game::run()?;
    note("The game has closed.");
    Ok(())
}
