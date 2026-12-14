"""Phase 3: prompt packs for look frames, kits and keyframes (generate by API or by hand)."""

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from shortfilm.api.deps import SessionDep, StorageDep, project_or_404
from shortfilm.lookdev import presets as library
from shortfilm.lookdev.presets import Preset
from shortfilm.lookdev.prompts import PackError, PromptPack, Target, build_pack
from shortfilm.models import Project

router = APIRouter(tags=["lookdev"])


@router.post("/api/projects/{project_id}/prompt-pack")
def prompt_pack(
    project_id: str, target: Target, session: SessionDep, storage: StorageDep
) -> PromptPack:
    """The prompt, Midjourney prompt and reference images for one image.

    POST because it may save the blockout frame as a reference image the first time.
    To add a result made elsewhere, upload it with the pack's kind, slot, scene, shot and refs.
    """
    project = project_or_404(session, project_id)
    try:
        return build_pack(session, storage, project, target)
    except PackError as exc:
        raise HTTPException(404 if "not found" in str(exc) else 400, str(exc)) from exc


# ---------- looks to start from ----------


class PresetName(BaseModel):
    name: str = Field(min_length=1, max_length=60)


@router.get("/api/look-presets")
def list_presets(session: SessionDep) -> list[Preset]:
    return library.presets(session)


@router.post("/api/projects/{project_id}/look-presets", status_code=201)
def save_preset(project_id: str, body: PresetName, session: SessionDep) -> Preset:
    """Keep this film's look and finishing to use in other films."""
    project = project_or_404(session, project_id)
    existing = library.find(session, body.name)
    if not body.name.strip() or (existing and existing.builtin):
        raise HTTPException(400, "Pick another name")
    return library.save_from(session, project, body.name)


@router.post("/api/projects/{project_id}/look-presets/apply")
def apply_preset(project_id: str, body: PresetName, session: SessionDep) -> Project:
    project = project_or_404(session, project_id)
    preset = library.find(session, body.name)
    if preset is None:
        raise HTTPException(404, f"No look called {body.name!r}")
    return library.apply(session, project, preset)


@router.delete("/api/look-presets/{name}", status_code=204)
def delete_preset(name: str, session: SessionDep) -> None:
    if not library.remove(session, name):
        raise HTTPException(404, f"No saved look called {name!r}")
