"""Project folder layout on disk.

data/projects/<project_id>/
    script/                         uploaded scripts
    bible/characters|locations|look reference sheets
    scenes/<NN>_<scene_id>/shots/<NN>_<shot_id>/<kind>/   per-shot assets
    edit/                           animatics, final cuts, timeline exports
"""

import re
import shutil
from pathlib import Path

PROJECT_SUBDIRS = ("script", "bible/characters", "bible/locations", "bible/look", "scenes", "edit")


class ProjectStorage:
    def __init__(self, projects_dir: Path):
        self.projects_dir = projects_dir

    def root(self, project_id: str) -> Path:
        return self.projects_dir / project_id

    def create(self, project_id: str) -> Path:
        root = self.root(project_id)
        for sub in PROJECT_SUBDIRS:
            (root / sub).mkdir(parents=True, exist_ok=True)
        return root

    def delete(self, project_id: str) -> None:
        shutil.rmtree(self.root(project_id), ignore_errors=True)

    def asset_dir(
        self,
        project_id: str,
        kind: str,
        scene: tuple[int, str] | None = None,
        shot: tuple[int, str] | None = None,
    ) -> Path:
        """Folder for a new asset. `scene`/`shot` are (index, id) pairs."""
        base = self.root(project_id)
        if scene:
            base = base / "scenes" / f"{scene[0]:02d}_{scene[1]}"
            if shot:
                base = base / "shots" / f"{shot[0]:02d}_{shot[1]}"
        elif kind.startswith("reference_") or kind == "look_frame":
            base = base / "bible"
        else:
            base = base / "edit"
        path = base / kind
        path.mkdir(parents=True, exist_ok=True)
        return path

    def resolve(self, project_id: str, relative: str) -> Path:
        """Turn a stored relative path into an absolute one, refusing path escapes."""
        root = self.root(project_id).resolve()
        path = (root / relative).resolve()
        if not path.is_relative_to(root):
            raise ValueError("path escapes project folder")
        return path

    def relative(self, project_id: str, path: Path) -> str:
        return str(path.resolve().relative_to(self.root(project_id).resolve()))


def safe_filename(name: str) -> str:
    name = Path(name).name
    return re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("._") or "file"
