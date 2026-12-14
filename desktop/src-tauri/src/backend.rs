//! The Python backend: started with the app, stopped with it.

use std::fs::{self, File};
use std::io::{self, BufRead, BufReader, Read, Write};
use std::net::TcpStream;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::Mutex;
use std::thread;
use std::time::{Duration, Instant};

use tauri::{AppHandle, Manager, Url};

/// How long running jobs get to wind down before the backend is killed.
const STOP_TIMEOUT: Duration = Duration::from_secs(10);

#[derive(Default)]
pub struct Backend {
    child: Mutex<Option<Child>>,
    url: Mutex<Option<Url>>,
}

/// Which Python to run, and the built UI it serves.
struct Parts {
    python: PathBuf,
    ui: PathBuf,
}

fn parts(app: &AppHandle) -> io::Result<Parts> {
    // Debug builds use the repo's own environment, so there is nothing to bundle first.
    if cfg!(debug_assertions) {
        let repo = Path::new(env!("CARGO_MANIFEST_DIR")).join("../..");
        return Ok(Parts {
            python: repo.join("backend/.venv/bin/python"),
            ui: repo.join("frontend/dist"),
        });
    }
    let resources = app.path().resource_dir().map_err(io::Error::other)?;
    Ok(Parts {
        python: resources.join("python/bin/python3.13"),
        ui: resources.join("ui"),
    })
}

/// Projects, the database and keys: `SHORTFILM_DATA_DIR` if set, as for the backend itself.
pub fn data_dir(app: &AppHandle) -> io::Result<PathBuf> {
    if let Some(dir) = std::env::var_os("SHORTFILM_DATA_DIR") {
        return std::path::absolute(dir);
    }
    let support = app.path().data_dir().map_err(io::Error::other)?;
    Ok(support.join("Shortfilm"))
}

pub fn log_path(app: &AppHandle) -> io::Result<PathBuf> {
    let home = app.path().home_dir().map_err(io::Error::other)?;
    Ok(home.join("Library/Logs/Shortfilm/backend.log"))
}

fn open_log(app: &AppHandle) -> io::Result<File> {
    let path = log_path(app)?;
    fs::create_dir_all(path.parent().expect("the log has a folder"))?;
    // Keep the previous run's log: it is the one that matters after a crash.
    let _ = fs::rename(&path, path.with_extension("previous.log"));
    File::create(path)
}

fn spawn(app: &AppHandle) -> io::Result<Child> {
    let parts = parts(app)?;
    let data = data_dir(app)?;
    fs::create_dir_all(&data)?;
    Command::new(&parts.python)
        // Isolated from the user's own Python settings; never writes into the app bundle.
        .args(["-I", "-B", "-m", "shortfilm.desktop", "--ui"])
        .arg(&parts.ui)
        .env("SHORTFILM_DATA_DIR", &data)
        .current_dir(&data)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(open_log(app)?)
        .spawn()
}

impl Backend {
    /// Start the backend and follow it until it ends. Blocks, so call it on its own thread.
    ///
    /// `on_ready` gets the UI's address. The return value says why the backend ended, or is
    /// `None` when the app stopped it.
    pub fn run(&self, app: &AppHandle, on_ready: impl Fn(Url)) -> Option<String> {
        let mut child = match spawn(app) {
            Ok(child) => child,
            Err(err) => return Some(format!("Shortfilm could not start its backend: {err}")),
        };
        let stdout = child.stdout.take().expect("stdout is piped");
        *self.child.lock().unwrap() = Some(child);

        let mut reason = None;
        for line in BufReader::new(stdout).lines().map_while(Result::ok) {
            if let Some(url) = line
                .strip_prefix("SF_READY ")
                .and_then(|u| u.parse::<Url>().ok())
            {
                *self.url.lock().unwrap() = Some(url.clone());
                on_ready(url);
            } else if let Some(why) = line.strip_prefix("SF_FAILED ") {
                reason = Some(why.to_owned());
            }
        }
        *self.url.lock().unwrap() = None;
        // `stop` takes the child, so if it is still here the backend ended by itself.
        let mut child = self.child.lock().unwrap().take()?;
        let _ = child.wait();
        Some(reason.unwrap_or_else(|| {
            "Shortfilm's backend stopped unexpectedly. Quit and open the app again.\n\
             Help > Show Log has the details."
                .to_owned()
        }))
    }

    /// Whether `url` is part of the app's own UI.
    pub fn serves(&self, url: &Url) -> bool {
        let own = self.url.lock().unwrap();
        own.as_ref().is_some_and(|own| own.origin() == url.origin())
    }

    /// Jobs that quitting now would cut off. Zero if the backend can't be asked.
    pub fn running_jobs(&self) -> u32 {
        let url = self.url.lock().unwrap().clone();
        url.and_then(|url| ask_running_jobs(&url).ok()).unwrap_or(0)
    }

    /// Ask the backend to stop by closing its stdin, and kill it if it takes too long.
    pub fn stop(&self) {
        let Some(mut child) = self.child.lock().unwrap().take() else {
            return;
        };
        drop(child.stdin.take());
        let deadline = Instant::now() + STOP_TIMEOUT;
        while Instant::now() < deadline {
            if !matches!(child.try_wait(), Ok(None)) {
                return;
            }
            thread::sleep(Duration::from_millis(50));
        }
        let _ = child.kill();
        let _ = child.wait();
    }
}

fn ask_running_jobs(url: &Url) -> io::Result<u32> {
    let address = url.socket_addrs(|| None)?;
    let timeout = Duration::from_secs(2);
    let mut stream = TcpStream::connect_timeout(&address[0], timeout)?;
    stream.set_read_timeout(Some(timeout))?;
    write!(
        stream,
        "GET /api/desktop/status HTTP/1.0\r\nHost: {}\r\n\r\n",
        address[0]
    )?;
    let mut reply = String::new();
    stream.read_to_string(&mut reply)?;
    parse_running_jobs(&reply).ok_or_else(|| io::Error::other("unexpected reply"))
}

fn parse_running_jobs(reply: &str) -> Option<u32> {
    let (_, rest) = reply.split_once("\"running_jobs\":")?;
    let digits = rest.trim_start();
    let end = digits
        .find(|c: char| !c.is_ascii_digit())
        .unwrap_or(digits.len());
    digits[..end].parse().ok()
}

#[cfg(test)]
mod tests {
    use super::parse_running_jobs;

    #[test]
    fn reads_the_job_count() {
        let reply = "HTTP/1.1 200 OK\r\n\r\n{\"running_jobs\":12}";
        assert_eq!(parse_running_jobs(reply), Some(12));
        assert_eq!(parse_running_jobs("HTTP/1.1 500 Oops\r\n\r\n"), None);
    }
}
