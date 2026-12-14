//! The Shortfilm Mac app: starts the Python backend and shows its UI in a window.
//!
//! The UI gets no access to Tauri's own commands. It talks to the backend over http, exactly
//! as it does in a browser.

mod backend;
mod downloads;
mod menu;

use std::process::Command;
use std::thread;

use tauri::webview::{Color, NewWindowResponse};
use tauri::{
    AppHandle, Manager, RunEvent, Url, WebviewUrl, WebviewWindow, WebviewWindowBuilder, WindowEvent,
};

use backend::Backend;

pub const WINDOW: &str = "main";

fn main() {
    let app = tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .manage(Backend::default())
        .manage(downloads::Downloads::default())
        .menu(menu::build)
        .on_menu_event(menu::handle)
        .on_window_event(|window, event| {
            // As in other Mac apps, closing the window is not quitting: jobs keep running,
            // and clicking the Dock icon brings it back.
            if let WindowEvent::CloseRequested { api, .. } = event {
                api.prevent_close();
                let _ = window.hide();
            }
        })
        .setup(|app| {
            let window = open_window(app.handle())?;
            let app = app.handle().clone();
            thread::spawn(move || follow_backend(app, window));
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("the app could not start");

    app.run(|app, event| match event {
        RunEvent::Reopen { .. } => {
            if let Some(window) = app.get_webview_window(WINDOW) {
                let _ = window.show();
                let _ = window.set_focus();
            }
        }
        RunEvent::Exit => app.state::<Backend>().stop(),
        _ => {}
    });
}

/// The window, on the "Starting…" page until the backend is ready.
fn open_window(app: &AppHandle) -> tauri::Result<WebviewWindow> {
    let handle = app.clone();
    WebviewWindowBuilder::new(app, WINDOW, WebviewUrl::App("index.html".into()))
        .title("Shortfilm")
        .inner_size(1360.0, 880.0)
        .min_inner_size(820.0, 560.0)
        .center()
        .background_color(Color(0x12, 0x12, 0x12, 0xff))
        // Tauri's own file-drop handling would stop drag and drop inside the page.
        .disable_drag_drop_handler()
        .on_navigation(move |url| {
            let ours = matches!(url.scheme(), "tauri" | "about" | "blob")
                || handle.state::<Backend>().serves(url);
            if !ours {
                open_in_browser(url);
            }
            ours
        })
        .on_new_window(|url, _| {
            open_in_browser(&url);
            NewWindowResponse::Deny
        })
        .on_download(downloads::handle)
        .build()
}

fn follow_backend(app: AppHandle, window: WebviewWindow) {
    let backend = app.state::<Backend>();
    let problem = backend.run(&app, |url| {
        let _ = window.navigate(url);
    });
    if let Some(problem) = problem {
        let mut page: Url = "tauri://localhost/index.html"
            .parse()
            .expect("a valid address");
        page.set_fragment(Some(&problem));
        let _ = window.navigate(page);
        let _ = window.show();
    }
}

fn open_in_browser(url: &Url) {
    if matches!(url.scheme(), "http" | "https") {
        let _ = Command::new("open").arg(url.as_str()).spawn();
    }
}
