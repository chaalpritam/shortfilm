//! Downloads go to the Downloads folder, and are shown in Finder when they finish.

use std::collections::HashMap;
use std::path::PathBuf;
use std::process::Command;
use std::sync::Mutex;

use tauri::webview::DownloadEvent;
use tauri::{Manager, Webview};

/// Where each download in progress is going, by address: macOS doesn't say at the end.
#[derive(Default)]
pub struct Downloads(Mutex<HashMap<String, PathBuf>>);

pub fn handle(webview: Webview, event: DownloadEvent<'_>) -> bool {
    let downloads = webview.state::<Downloads>();
    let mut going = downloads.0.lock().unwrap();
    match event {
        // The destination is already a free name in Downloads, so nothing is overwritten.
        DownloadEvent::Requested { url, destination } => {
            going.insert(url.to_string(), destination.clone());
        }
        DownloadEvent::Finished { url, success, .. } => {
            let path = going.remove(url.as_str());
            if let (true, Some(path)) = (success, path) {
                let _ = Command::new("open").arg("-R").arg(path).spawn();
            }
        }
        _ => {}
    }
    true
}
