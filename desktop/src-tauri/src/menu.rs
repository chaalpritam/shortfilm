//! The menu bar. Quit is our own item, so it can warn about running jobs first.

use std::path::Path;
use std::process::Command;
use std::thread;

use tauri::menu::{AboutMetadata, Menu, MenuBuilder, MenuEvent, MenuItem, SubmenuBuilder};
use tauri::{AppHandle, Manager};
use tauri_plugin_dialog::{DialogExt, MessageDialogButtons, MessageDialogKind};

use crate::backend::{self, Backend};

pub fn build(app: &AppHandle) -> tauri::Result<Menu<tauri::Wry>> {
    let item =
        |id: &str, text: &str, keys: Option<&str>| MenuItem::with_id(app, id, text, true, keys);
    let shortfilm = SubmenuBuilder::new(app, "Shortfilm")
        .about(Some(AboutMetadata::default()))
        .separator()
        .hide()
        .hide_others()
        .show_all()
        .separator()
        .item(&item("quit", "Quit Shortfilm", Some("Cmd+Q"))?)
        .build()?;
    let file = SubmenuBuilder::new(app, "File")
        .item(&item("data", "Show Projects Folder", None)?)
        .separator()
        .close_window()
        .build()?;
    let edit = SubmenuBuilder::new(app, "Edit")
        .undo()
        .redo()
        .separator()
        .cut()
        .copy()
        .paste()
        .select_all()
        .build()?;
    let view = SubmenuBuilder::new(app, "View")
        .item(&item("reload", "Reload", Some("Cmd+R"))?)
        .separator()
        .fullscreen()
        .build()?;
    let window = SubmenuBuilder::new(app, "Window")
        .minimize()
        .maximize()
        .build()?;
    let help = SubmenuBuilder::new(app, "Help")
        .item(&item("log", "Show Log", None)?)
        .build()?;
    MenuBuilder::new(app)
        .items(&[&shortfilm, &file, &edit, &view, &window, &help])
        .build()
}

pub fn handle(app: &AppHandle, event: MenuEvent) {
    match event.id().as_ref() {
        "quit" => quit(app.clone()),
        "reload" => {
            if let Some(window) = app.get_webview_window(crate::WINDOW) {
                let _ = window.reload();
            }
        }
        "data" => {
            if let Ok(dir) = backend::data_dir(app) {
                open(&dir, false);
            }
        }
        "log" => {
            if let Ok(path) = backend::log_path(app) {
                open(&path, true);
            }
        }
        _ => {}
    }
}

fn open(path: &Path, reveal: bool) {
    let mut command = Command::new("open");
    if reveal {
        command.arg("-R");
    }
    let _ = command.arg(path).spawn();
}

/// Quit, asking first if that would cut off running jobs.
fn quit(app: AppHandle) {
    // Not on the main thread: the dialog needs it.
    thread::spawn(move || {
        let jobs = app.state::<Backend>().running_jobs();
        if jobs > 0 {
            let what = if jobs == 1 {
                "A job is"
            } else {
                "Some jobs are"
            };
            let mut question = app
                .dialog()
                .message(format!(
                    "{what} still running. Quitting stops the work, and anything already sent \
                     to a paid service may still be charged."
                ))
                .title("Quit Shortfilm?")
                .kind(MessageDialogKind::Warning)
                .buttons(MessageDialogButtons::OkCancelCustom(
                    "Quit Anyway".into(),
                    "Keep Running".into(),
                ));
            if let Some(window) = app.get_webview_window(crate::WINDOW) {
                let _ = window.show();
                let _ = window.set_focus();
                question = question.parent(&window);
            }
            if !question.blocking_show() {
                return;
            }
        }
        app.exit(0);
    });
}
