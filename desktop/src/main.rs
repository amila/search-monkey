//! The window of the app for the Mac and for Windows. It starts `search-monkey app`, with the Python that is inside the app, and shows its page.
//! Closing the window closes the pipe that Search Monkey reads, and it stops, with its monkeys.

#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::fs;
use std::io::{BufRead, BufReader, Read};
use std::path::PathBuf;
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::Mutex;
use std::thread;
use std::time::{Duration, Instant};

use tauri::webview::NewWindowResponse;
use tauri::{AppHandle, Manager, RunEvent, Url, WebviewUrl, WebviewWindow, WebviewWindowBuilder};

/// Begins the line with which Search Monkey says where its page is. The same is in control/desktop.py.
const LINK: &str = "search-monkey-page ";
/// The line with which it asks for the window to close, so that a newer version can take its place.
const QUIT: &str = "search-monkey-quit";
const STOPPING: Duration = Duration::from_secs(20);

/// Search Monkey, while it runs.
struct Running(Mutex<Option<(Child, Option<ChildStdin>)>>);

/// The Python inside the app. SEARCH_MONKEY_PYTHON names another, for working on the app.
fn python(app: &AppHandle) -> tauri::Result<PathBuf> {
    Ok(match std::env::var_os("SEARCH_MONKEY_PYTHON") {
        Some(found) => found.into(),
        None => app.path().resource_dir()?.join(if cfg!(windows) { "python/python.exe" } else { "python/bin/python3" }),
    })
}

fn start(app: &AppHandle) -> tauri::Result<()> {
    let logs = app.path().app_log_dir()?;
    fs::create_dir_all(&logs)?;
    let log = logs.join("search-monkey.log");
    let mut command = Command::new(python(app)?);
    #[cfg(windows)]
    std::os::windows::process::CommandExt::creation_flags(&mut command, 0x0800_0000); // CREATE_NO_WINDOW
    let mut child = command
        .args(["-m", "search_monkey.cli", "app", "--window"])
        // Nothing is written into the app, which would break its signature.
        .envs([("PYTHONDONTWRITEBYTECODE", "1"), ("PYTHONUTF8", "1"), ("PYTHONSAFEPATH", "1")])
        .env_remove("PYTHONHOME")
        .env_remove("PYTHONPATH")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(fs::File::create(&log)?)
        .spawn()?;
    let said = BufReader::new(child.stdout.take().expect("piped"));
    let stdin = child.stdin.take();
    *app.state::<Running>().0.lock().unwrap() = Some((child, stdin));
    let app = app.clone();
    thread::spawn(move || {
        let mut page = false;
        for line in said.lines().map_while(Result::ok) {
            if line == QUIT {
                app.exit(0);
                return;
            }
            if let Some(link) = line.strip_prefix(LINK).and_then(|link| Url::parse(link).ok()) {
                if let Some(window) = app.get_webview_window("main") {
                    let _ = window.navigate(link);
                    page = true;
                }
            }
        }
        // It has ended. If Search Monkey was open already, it only said where the page is, which another window keeps up.
        let ended = app.state::<Running>().0.lock().unwrap().as_mut().and_then(|(child, _)| child.wait().ok());
        if page && ended.is_some_and(|status| status.success()) {
            return;
        }
        // If the window is still there, that was not asked for.
        let mut text = String::new();
        let _ = fs::File::open(&log).and_then(|mut file| file.read_to_string(&mut text));
        let last: Vec<&str> = text.lines().rev().take(12).collect();
        let last = last.into_iter().rev().collect::<Vec<_>>().join("\n");
        failed(&app, &format!("{last}\n\nAll of it is in {}", log.display()));
    });
    Ok(())
}

/// As a string of JavaScript.
fn js_text(one: &str) -> String {
    let inside: String = one.chars().map(|c| format!("\\u{{{:x}}}", u32::from(c))).collect();
    format!("\"{inside}\"")
}

fn failed(app: &AppHandle, why: &str) {
    let Some(window) = app.get_webview_window("main") else { return };
    let own = if cfg!(windows) { "http://tauri.localhost/index.html" } else { "tauri://localhost/index.html" };
    let _ = window.navigate(Url::parse(own).expect("an address"));
    let script = format!(
        "document.getElementById('title').textContent='Search Monkey stopped';\
         document.getElementById('what').textContent='Close this window and open Search Monkey again.';\
         document.getElementById('said').textContent={};",
        js_text(why)
    );
    thread::spawn(move || {
        thread::sleep(Duration::from_millis(500)); // until the page is there
        let _ = window.eval(&script);
    });
}

fn stop(app: &AppHandle) {
    let Some((mut child, stdin)) = app.state::<Running>().0.lock().unwrap().take() else { return };
    drop(stdin);
    let until = Instant::now() + STOPPING;
    while Instant::now() < until {
        if !matches!(child.try_wait(), Ok(None)) {
            return;
        }
        thread::sleep(Duration::from_millis(100));
    }
    let _ = child.kill();
}

/// In the browser or mail program of the computer.
fn outside(url: &Url) {
    if matches!(url.scheme(), "http" | "https" | "mailto") {
        let (with, first): (&str, &[&str]) = match std::env::consts::OS {
            "macos" => ("open", &[]),
            "windows" => ("rundll32", &["url.dll,FileProtocolHandler"]),
            _ => ("xdg-open", &[]),
        };
        let _ = Command::new(with).args(first).arg(url.as_str()).spawn();
    }
}

fn window(app: &AppHandle) -> tauri::Result<WebviewWindow> {
    static OPENED: AtomicUsize = AtomicUsize::new(0);
    let handle = app.clone();
    WebviewWindowBuilder::new(app, "main", WebviewUrl::App("index.html".into()))
        .title("Search Monkey")
        .inner_size(1200.0, 820.0)
        .min_inner_size(720.0, 560.0)
        .disable_drag_drop_handler() // so that files can be dropped on the page
        .on_download(|_, _| true)
        .on_new_window(move |url, features| {
            // A page of ours, such as a cited document, gets a window, which is signed in. All else goes to the browser.
            let main = handle.get_webview_window("main").and_then(|one| one.url().ok());
            if main.is_some_and(|one| one.origin() == url.origin()) {
                let label = format!("page-{}", OPENED.fetch_add(1, Ordering::Relaxed));
                let blank = WebviewUrl::External("about:blank".parse().expect("an address"));
                let built = WebviewWindowBuilder::new(&handle, label, blank)
                    .window_features(features)
                    .title("Search Monkey")
                    .inner_size(1000.0, 760.0)
                    .on_download(|_, _| true)
                    .build();
                if let Ok(window) = built {
                    return NewWindowResponse::Create { window };
                }
            } else {
                outside(&url);
            }
            NewWindowResponse::Deny
        })
        .build()
}

fn main() {
    tauri::Builder::default()
        .manage(Running(Mutex::new(None)))
        .setup(|app| {
            let app = app.handle();
            window(app)?;
            if let Err(why) = start(app) {
                failed(app, &why.to_string());
            }
            Ok(())
        })
        .on_window_event(|window, event| {
            // Closing the main window quits, also while another page is open.
            if window.label() == "main" && matches!(event, tauri::WindowEvent::Destroyed) {
                window.app_handle().exit(0);
            }
        })
        .build(tauri::generate_context!())
        .expect("the window could not be made")
        .run(|app, event| {
            if let RunEvent::Exit = event {
                stop(app);
            }
        });
}
