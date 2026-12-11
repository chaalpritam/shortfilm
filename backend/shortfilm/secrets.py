"""API keys, kept out of the database in a local file readable only by the user.

Environment variables with the same name take effect when no key is saved in the app.
Keys are never returned by the API; it only reports whether each is configured.
"""

import json
import os
import threading
from pathlib import Path


class SecretStore:
    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.Lock()

    def _read(self) -> dict[str, str]:
        if not self.path.exists():
            return {}
        return json.loads(self.path.read_text() or "{}")

    def _write(self, data: dict[str, str]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as fh:
            json.dump(data, fh, indent=2)
        os.replace(tmp, self.path)
        os.chmod(self.path, 0o600)

    def get(self, name: str) -> str | None:
        return self._read().get(name) or os.environ.get(name) or None

    def resolved(self, names: set[str]) -> dict[str, str]:
        return {n: v for n in names if (v := self.get(n))}

    def source(self, name: str) -> str | None:
        """Where a key comes from: "app", "env", or None if missing."""
        if self._read().get(name):
            return "app"
        if os.environ.get(name):
            return "env"
        return None

    def set(self, name: str, value: str) -> None:
        with self._lock:
            data = self._read()
            data[name] = value
            self._write(data)

    def delete(self, name: str) -> None:
        with self._lock:
            data = self._read()
            if data.pop(name, None) is not None:
                self._write(data)
