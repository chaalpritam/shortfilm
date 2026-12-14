"""The backend as the Mac app runs it."""

import os
import socket
import subprocess
import sys

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from shortfilm.desktop import HOST, add_tool_dirs, bind, create_desktop_app, lock_data_dir
from shortfilm.models import Job, JobStatus

BASE = f"http://{HOST}:5000"


@pytest.fixture
def ui(tmp_path):
    folder = tmp_path / "ui"
    folder.mkdir()
    (folder / "index.html").write_text("<title>Shortfilm</title>")
    return folder


@pytest.fixture
def desktop(settings, ui):
    with TestClient(create_desktop_app(settings, ui), base_url=BASE) as c:
        yield c


def test_serves_the_ui_and_the_api(desktop):
    page = desktop.get("/")
    assert "Shortfilm" in page.text
    assert page.headers["cache-control"] == "no-cache"
    assert desktop.get("/api/health").json()["status"] == "ok"
    assert desktop.get("/api/nothing-here").status_code == 404


def test_other_websites_are_refused(desktop):
    body = {"name": "Film"}
    evil = desktop.post("/api/projects", json=body, headers={"Origin": "https://evil.example"})
    assert evil.status_code == 403
    assert desktop.get("/api/projects", headers={"Host": "evil.example"}).status_code == 403
    assert desktop.get("/api/projects").json() == []
    own = desktop.post("/api/projects", json=body, headers={"Origin": BASE})
    assert own.status_code < 300


def test_status_counts_running_jobs(desktop):
    assert desktop.get("/api/desktop/status").json() == {"running_jobs": 0}
    project = desktop.post("/api/projects", json={"name": "Film"}).json()["id"]
    with Session(desktop.app.state.engine) as s:
        s.add(Job(project_id=project, kind="x", status=JobStatus.running))
        s.add(Job(project_id=project, kind="x", status=JobStatus.queued))
        s.commit()
    assert desktop.get("/api/desktop/status").json() == {"running_jobs": 1}


def test_tool_dirs_are_added_once():
    assert add_tool_dirs("/usr/bin:/opt/homebrew/bin") == (
        "/usr/bin:/opt/homebrew/bin:/usr/local/bin"
    )


def test_bind_falls_back_when_the_port_is_taken():
    with socket.socket() as taken:
        taken.bind((HOST, 0))
        taken.listen()
        port = taken.getsockname()[1]
        with bind(port) as sock:
            assert sock.getsockname()[1] != port


def test_only_one_copy_per_data_folder(tmp_path):
    with lock_data_dir(tmp_path):
        assert lock_data_dir(tmp_path) is None
    with lock_data_dir(tmp_path) as again:
        assert again


def test_runs_until_stdin_closes(tmp_path, ui):
    env = {**os.environ, "SHORTFILM_DATA_DIR": str(tmp_path / "data")}
    proc = subprocess.Popen(
        [sys.executable, "-m", "shortfilm.desktop", "--ui", str(ui)],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        text=True, env=env,
    )  # fmt: skip
    try:
        line = proc.stdout.readline()
        assert line.startswith("SF_READY http://127.0.0.1:")
        url = line.split()[1]
        project = httpx.post(f"{url}api/projects", json={"name": "Film"}).json()
        # An open event stream must not keep it alive.
        with httpx.stream("GET", f"{url}api/projects/{project['id']}/events") as events:
            next(events.iter_lines())
            proc.stdin.close()
            assert proc.wait(timeout=15) == 0
    finally:
        proc.kill()
