"""The backend as the Mac app runs it: ``python -m shortfilm.desktop --ui <built UI>``.

One process serves the API and the built UI on 127.0.0.1. The app window (``desktop/``)
starts it, waits for ``SF_READY <url>`` on stdout, and holds its stdin open. When stdin
closes, because the app quit or crashed, the server stops, so it is never left running.
"""

import argparse
import fcntl
import os
import socket
import sys
import threading
from pathlib import Path
from urllib.parse import urlsplit

import uvicorn
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from sqlmodel import Session, func, select
from starlette.datastructures import Headers
from starlette.responses import PlainTextResponse

from shortfilm.config import Settings, get_settings
from shortfilm.main import create_app
from shortfilm.models import Job, JobStatus

HOST = "127.0.0.1"
# Tried first, so the address (and what the window caches for it) is the same each time.
PREFERRED_PORT = 47615
# Apps opened from Finder get a bare PATH, without the places Homebrew installs to.
TOOL_DIRS = ["/opt/homebrew/bin", "/usr/local/bin"]


class LocalOnly:
    """Refuse requests that come from other websites open in the user's browser.

    The server has no login, so a page elsewhere must not be able to post to it, or reach
    it through a domain name that points at 127.0.0.1.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            headers = Headers(scope=scope)
            host, origin = headers.get("host", ""), headers.get("origin")
            own_host = urlsplit(f"//{host}").hostname == HOST
            if not own_host or (origin is not None and origin != f"http://{host}"):
                await PlainTextResponse("Not allowed", 403)(scope, receive, send)
                return
        await self.app(scope, receive, send)


class UIFiles(StaticFiles):
    """The built UI. Pages are always rechecked, so an updated app never shows an old one."""

    def file_response(self, *args, **kwargs):
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = "no-cache"
        return response


def create_desktop_app(settings: Settings, ui_dir: Path) -> FastAPI:
    app = create_app(settings)
    app.add_middleware(LocalOnly)

    @app.get("/api/desktop/status")
    def status() -> dict:
        """What the app checks before quitting."""
        with Session(app.state.engine) as s:
            stmt = select(func.count()).select_from(Job).where(Job.status == JobStatus.running)
            return {"running_jobs": s.exec(stmt).one()}

    app.mount("/", UIFiles(directory=ui_dir, html=True), name="ui")
    return app


def add_tool_dirs(path: str) -> str:
    dirs = [d for d in path.split(os.pathsep) if d]
    return os.pathsep.join([*dirs, *(d for d in TOOL_DIRS if d not in dirs)])


def bind(port: int = PREFERRED_PORT) -> socket.socket:
    """Listen on ``port``, or on any free one if something else has it."""
    for candidate in (port, 0):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((HOST, candidate))
            return sock
        except OSError:
            sock.close()
            if candidate == 0:
                raise
    raise AssertionError("unreachable")


def lock_data_dir(data_dir: Path):
    """Hold the data folder for this process, or return None if another copy has it.

    A second copy would mark the first one's running jobs as interrupted.
    """
    data_dir.mkdir(parents=True, exist_ok=True)
    handle = (data_dir / ".lock").open("w")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        return None
    return handle


class Server(uvicorn.Server):
    async def startup(self, sockets=None) -> None:
        await super().startup(sockets=sockets)
        if self.started and sockets:
            host, port = sockets[0].getsockname()
            print(f"SF_READY http://{host}:{port}/", flush=True)


def stop_when_stdin_closes(server: uvicorn.Server) -> None:
    def watch() -> None:
        # Unbuffered: a buffered read would hold a lock that crashes Python's own exit.
        while os.read(0, 1024):
            pass
        server.should_exit = True

    threading.Thread(target=watch, daemon=True, name="stdin-watch").start()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="shortfilm.desktop")
    parser.add_argument("--ui", type=Path, required=True, help="folder with the built UI")
    args = parser.parse_args(argv)

    os.environ["PATH"] = add_tool_dirs(os.environ.get("PATH", ""))
    settings = get_settings()
    lock = lock_data_dir(settings.data_dir)
    if lock is None:
        print("SF_FAILED Shortfilm is already running with this data folder.", flush=True)
        return 1
    with lock:
        # Open event streams never finish by themselves, so don't wait long for them.
        config = uvicorn.Config(
            create_desktop_app(settings, args.ui), log_level="info", timeout_graceful_shutdown=2
        )
        server = Server(config)
        stop_when_stdin_closes(server)
        server.run(sockets=[bind()])
    return 0


if __name__ == "__main__":
    sys.exit(main())
