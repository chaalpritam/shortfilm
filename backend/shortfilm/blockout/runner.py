"""Find Blender and run it headless.

Scripts inside Blender report progress by printing ``SF_PROGRESS <fraction> <message>`` lines,
which are forwarded to the job. Cancelling the job kills Blender.
"""

import asyncio
import os
import re
import shutil
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from shortfilm.config import get_settings
from shortfilm.providers.base import ProviderError

SCRIPTS_DIR = Path(__file__).parent / "blender"
MAC_APP = Path("/Applications/Blender.app/Contents/MacOS/Blender")
MIN_VERSION = (4, 2)
PROGRESS = re.compile(r"^SF_PROGRESS ([0-9.]+) ?(.*)$")
ERROR = re.compile(r"^SF_ERROR (.*)$")


@dataclass(frozen=True)
class BlenderInfo:
    path: Path
    version: str


def candidate_paths() -> list[Path]:
    configured = get_settings().blender_path
    found = shutil.which("blender")
    return [p for p in (configured, Path(found) if found else None, MAC_APP) if p is not None]


@lru_cache(maxsize=8)
def _probe(path: str, mtime: float) -> str | None:
    try:
        out = subprocess.run(
            [path, "--version"], capture_output=True, text=True, timeout=60, check=False
        ).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    match = re.search(r"Blender (\d+\.\d+(?:\.\d+)?)", out)
    return match.group(1) if match else None


def find_blender() -> BlenderInfo | None:
    """The first working Blender: SHORTFILM_BLENDER_PATH, then PATH, then /Applications."""
    for path in candidate_paths():
        if path.is_file() and os.access(path, os.X_OK):
            version = _probe(str(path), path.stat().st_mtime)
            if version:
                return BlenderInfo(path=path, version=version)
    return None


def version_problem(version: str) -> str | None:
    parts = tuple(int(x) for x in version.split(".")[:2])
    if parts < MIN_VERSION:
        return f"Blender {version} is too old; install {'.'.join(map(str, MIN_VERSION))} or newer"
    return None


async def run_blender(
    script: str,
    args: list[str],
    *,
    blend_file: Path | None = None,
    on_progress: Callable[[float, str], None] | None = None,
    timeout_s: float = 1800,
) -> list[str]:
    """Run ``blender -b [file] --python <script> -- <args>``; returns its output lines."""
    blender = find_blender()
    if blender is None:
        raise ProviderError("Blender not found. Install it or set SHORTFILM_BLENDER_PATH.")
    cmd = [str(blender.path), "-b"]
    if blend_file is not None:
        cmd.append(str(blend_file))
    else:
        cmd.append("--factory-startup")
    cmd += ["--python-exit-code", "1", "--python", str(SCRIPTS_DIR / script), "--", *args]

    proc = await asyncio.create_subprocess_exec(
        *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT
    )
    lines: list[str] = []
    errors: list[str] = []

    async def pump() -> None:
        assert proc.stdout is not None
        async for raw in proc.stdout:
            line = raw.decode(errors="replace").rstrip()
            lines.append(line)
            if m := PROGRESS.match(line):
                if on_progress:
                    on_progress(float(m.group(1)), m.group(2))
            elif m := ERROR.match(line):
                errors.append(m.group(1))

    try:
        await asyncio.wait_for(pump(), timeout_s)
        code = await proc.wait()
    except (asyncio.CancelledError, TimeoutError):
        proc.kill()
        await proc.wait()
        raise
    if code != 0 or errors:
        detail = errors[-1] if errors else _last_error(lines)
        raise ProviderError(f"Blender failed: {detail}")
    return lines


def _last_error(lines: list[str]) -> str:
    for line in reversed(lines):
        if "Error" in line or "error" in line:
            return line.strip()[-400:]
    return (lines[-1] if lines else "no output")[-400:]
