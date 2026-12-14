"""Blockout extras: Blender status, the staging plan, and "Open in Blender"."""

import subprocess
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from shortfilm.api.deps import SessionDep, StorageDep, project_or_404, shot_in_project
from shortfilm.assets import create_asset, recompute_stale
from shortfilm.blockout.job import _active, scene_layouts
from shortfilm.blockout.layout import ShotLayout
from shortfilm.blockout.provider import BlenderBlockoutProvider
from shortfilm.blockout.runner import find_blender
from shortfilm.models import Asset, AssetKind

router = APIRouter(tags=["blockout"])


class BlenderStatus(BaseModel):
    found: bool
    path: str | None = None
    version: str | None = None
    problem: str | None = None


@router.get("/api/settings/blender")
def blender_status() -> BlenderStatus:
    info = find_blender()
    problem = BlenderBlockoutProvider().problem()
    if info is None:
        return BlenderStatus(found=False, problem=problem)
    return BlenderStatus(found=True, path=str(info.path), version=info.version, problem=problem)


@router.get("/api/projects/{project_id}/shots/{shot_id}/blockout/layout")
def shot_layout(project_id: str, shot_id: str, session: SessionDep) -> ShotLayout:
    """The staging and camera plan for a shot as it would be built now (no render)."""
    project = project_or_404(session, project_id)
    scene, shot = shot_in_project(session, project_id, shot_id)
    shots, layouts = scene_layouts(session, project, scene)
    return layouts[[s.id for s in shots].index(shot.id)]


def launch_blender(path: Path) -> None:
    """Open a .blend in the Blender app (the server runs on the user's own machine)."""
    blender = find_blender()
    if blender is None:
        raise HTTPException(409, "Blender not found on this machine")
    subprocess.Popen(
        [str(blender.path), str(path)],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
    )  # fmt: skip


@router.post("/api/projects/{project_id}/shots/{shot_id}/blockout/open", status_code=201)
def open_in_blender(
    project_id: str, shot_id: str, session: SessionDep, storage: StorageDep, request: Request
) -> Asset:
    """Copy the active .blend to a new version, open it in Blender, and make it active.

    Edits saved in Blender land in that new version; "Re-render" then renders from it. The
    previous version is kept, so a hand edit can always be undone by switching back.
    """
    project_or_404(session, project_id)
    _, shot = shot_in_project(session, project_id, shot_id)
    current = _active(session, shot.id, AssetKind.blockout_scene)
    if current is None or not current.path:
        raise HTTPException(409, "This shot has no blockout yet: render one first")
    source = storage.resolve(project_id, current.path)
    meta = {k: v for k, v in current.meta.items() if k != "shot_spec_hash"}
    copy = create_asset(
        session, storage, project_id=project_id, kind=AssetKind.blockout_scene,
        scene_id=current.scene_id, shot_id=current.shot_id, source_file=source,
        mime_type=current.mime_type, provider="manual", model=current.model,
        params=current.params,
        meta={**meta, "edited_in_blender": True, "edited_from_version": current.version},
        notes=f"Opened in Blender from v{current.version}",
    )  # fmt: skip
    # The copy was built from the same spec as the original: inherit its freshness.
    if "shot_spec_hash" in current.meta:
        copy.meta = {**copy.meta, "shot_spec_hash": current.meta["shot_spec_hash"]}
        session.add(copy)
        recompute_stale(session, project_id)
        session.commit()
        session.refresh(copy)
    request.app.state.launch_blender(storage.resolve(project_id, copy.path))
    return copy


@router.get("/api/settings/voices")
async def voices(request: Request, provider: str = "macos-say") -> dict:
    """A provider's voices (set one per character in the Bible)."""
    from shortfilm.audio.job import provider_voices
    from shortfilm.providers import registry

    info = registry.info(provider)
    if info is None or info.type != "tts":
        raise HTTPException(404, f"No voices from {provider!r}")
    return await provider_voices(provider, request.app.state.secrets.resolved(set(info.secrets)))
