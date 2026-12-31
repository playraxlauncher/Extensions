// Playrax's way into RecompLauncher's own code, without RecompLauncher.
//
// This file is added to a copy of their source and built with it (see
// generate.py). Their `run()` is never called: there is no window, no page, no
// tray icon, nothing of a launcher. What is left is their code, asked for one
// thing at a time over standard input, one line of JSON each:
//
//     in    {"id": 1, "cmd": "install", "args": {"id": "…"}}
//     out   {"id": 1, "ok": true, "v": …}
//     out   {"e": "install", "p": …}          whenever their code says something
//
// The calls are their own commands, matched by name from their signatures, so
// that a change in what one takes is followed by building again and nothing
// else.

use super::*;

use std::io::{BufRead, Write};
use std::os::fd::FromRawFd;
use tauri::{Listener, Manager};

/// The answers go out on what was standard output. Anything their code prints goes to the log.
static OUT: Mutex<Option<std::fs::File>> = Mutex::new(None);

fn say(value: serde_json::Value) {
    if let Ok(mut out) = OUT.lock() {
        if let Some(out) = out.as_mut() {
            let mut line = value.to_string();
            line.push('\n');
            let _ = out.write_all(line.as_bytes());
        }
    }
}

type Said = Result<serde_json::Value, serde_json::Value>;
type Args = serde_json::Map<String, serde_json::Value>;

/// One argument of a call, by the name their own window would give it.
fn arg<T: serde::de::DeserializeOwned>(args: &mut Args, name: &str) -> Result<T, serde_json::Value> {
    let value = args.remove(name).unwrap_or(serde_json::Value::Null);
    serde_json::from_value(value).map_err(|e| serde_json::Value::String(format!("{name}: {e}")))
}

fn plain<T: serde::Serialize>(value: T) -> Said {
    serde_json::to_value(value).map_err(|e| serde_json::Value::String(e.to_string()))
}

fn checked<T: serde::Serialize, E: serde::Serialize>(value: Result<T, E>) -> Said {
    match value {
        Ok(v) => plain(v),
        Err(e) => Err(serde_json::to_value(e).unwrap_or_else(|x| serde_json::Value::String(x.to_string()))),
    }
}

async fn blocking(f: impl FnOnce() -> Said + Send + 'static) -> Said {
    tauri::async_runtime::spawn_blocking(f).await.unwrap_or_else(|e| Err(serde_json::Value::String(e.to_string())))
}

/// Work that must not be cut off: a game being played, a download, a setup.
fn busy(app: &AppHandle) -> bool {
    let st = app.state::<App>();
    let running = !st.running.lock().unwrap().is_empty() || !st.pids.lock().unwrap().is_empty();
    let downloading = !st.jobs.lock().unwrap().is_empty();
    let setting_up = SETUP_STATUS.lock().unwrap().as_ref().is_some_and(|s| !s.is_empty());
    running || downloading || setting_up
}

pub fn headless() {
    // Before anything can print: keep the channel to Playrax to itself.
    let out = unsafe {
        let kept = libc::fcntl(1, libc::F_DUPFD_CLOEXEC, 3);
        libc::dup2(2, 1);
        std::fs::File::from_raw_fd(kept)
    };
    *OUT.lock().unwrap() = Some(out);
    crypto_start::start_aws_lc();

    let app = tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_opener::init())
        .plugin(tauri_plugin_notification::init())
        // Whatever a later release of theirs may try to open: there are no windows here.
        .plugin(
            tauri::plugin::Builder::<tauri::Wry>::new("playrax-no-windows")
                .on_window_ready(|window| {
                    let _ = window.hide();
                    let _ = window.destroy();
                })
                .build(),
        )
        .setup(|app| {
            start(app)?;
            Ok(())
        })
        .build(tauri::generate_context!());
    let app = match app {
        Ok(app) => app,
        Err(e) => {
            say(serde_json::json!({ "fatal": e.to_string() }));
            std::process::exit(1);
        }
    };
    app.run(|app, ev| match ev {
        // There is no window to close: only the end of the pipe ends this.
        tauri::RunEvent::ExitRequested { code: None, api, .. } => api.prevent_exit(),
        tauri::RunEvent::Exit => {
            stop_setups();
            let st = app.state::<App>();
            if !st.unsaved_notice().is_null() {
                let _ = st.try_save();
            }
        }
        _ => {}
    });
}

/// What their `run()` does before anything may be asked of it, less everything that is the launcher's face.
fn start(app: &mut tauri::App) -> Result<(), Box<dyn std::error::Error>> {
    let dir = app.path().app_data_dir()?;
    std::fs::create_dir_all(&dir)?;
    // One of these at a time writes the library. One from before may still be looking after a game.
    {
        use std::os::fd::AsRawFd;
        let lock = std::fs::OpenOptions::new().create(true).write(true).truncate(false).open(dir.join("playrax.lock"))?;
        if unsafe { libc::flock(lock.as_raw_fd(), libc::LOCK_EX | libc::LOCK_NB) } != 0 {
            return Err("another engine is running".into());
        }
        std::mem::forget(lock);
    }
    trail::start(&dir);
    {
        let h = app.handle().clone();
        install::playing_probe(move || h.try_state::<App>().map(|s| !s.running.lock().unwrap().is_empty()).unwrap_or(false));
    }
    //@INIT@
    let play: Option<String> = None;
    //@MANAGE@
    //@AFTER@

    for name in EVENTS {
        let handle = app.handle().clone();
        app.listen_any(*name, move |event| {
            let mut payload: serde_json::Value = serde_json::from_str(event.payload()).unwrap_or(serde_json::Value::Null);
            // Playrax only waits for a game that runs from here, and has to know which program it is.
            if *name == "game" {
                let pid = payload["id"].as_str().and_then(|id| handle.try_state::<App>().and_then(|s| s.pids.try_lock().ok().and_then(|p| p.get(id).copied())));
                if let Some(pid) = pid {
                    payload["pid"] = pid.into();
                }
            }
            say(serde_json::json!({ "e": name, "p": payload }));
        });
    }

    let handle = app.handle().clone();
    std::thread::spawn(move || listen(handle));
    say(serde_json::json!({ "ready": env!("CARGO_PKG_VERSION"), "commands": COMMANDS, "data": app.state::<App>().dir }));
    Ok(())
}

fn listen(app: AppHandle) {
    let stdin = std::io::stdin();
    for line in stdin.lock().lines() {
        let Ok(line) = line else { break };
        let Ok(mut request) = serde_json::from_str::<Args>(&line) else { continue };
        let id = request.remove("id").unwrap_or_default();
        let cmd = request.remove("cmd").and_then(|c| c.as_str().map(String::from)).unwrap_or_default();
        let args = match request.remove("args") {
            Some(serde_json::Value::Object(args)) => args,
            _ => Args::new(),
        };
        if cmd == "playrax_busy" {
            say(serde_json::json!({ "id": id, "ok": true, "v": busy(&app) }));
            continue;
        }
        let app = app.clone();
        tauri::async_runtime::spawn(async move {
            // A panic in their code must answer too, not leave Playrax waiting.
            let call = tauri::async_runtime::spawn(dispatch(app, cmd, args));
            match call.await {
                Ok(Ok(v)) => say(serde_json::json!({ "id": id, "ok": true, "v": v })),
                Ok(Err(v)) => say(serde_json::json!({ "id": id, "ok": false, "v": v })),
                Err(e) => say(serde_json::json!({ "id": id, "ok": false, "v": e.to_string() })),
            }
        });
    }
    // Playrax has gone. A game being played is seen to its end, so that its saves are looked after;
    // a download is stopped, as theirs is when their launcher is closed.
    let downloads: Vec<String> = app.state::<App>().jobs.lock().unwrap().keys().cloned().collect();
    for id in downloads {
        if let Some(flag) = app.state::<App>().jobs.lock().unwrap().get(&id) {
            flag.store(true, Ordering::Relaxed);
        }
    }
    std::thread::sleep(std::time::Duration::from_secs(1));
    while busy(&app) {
        std::thread::sleep(std::time::Duration::from_secs(1));
    }
    app.exit(0);
}

//@GENERATED@
