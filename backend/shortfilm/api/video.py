"""Phase 4: take packs (make a take with any tool) and approving takes."""

import shutil
import tempfile
from pathlib import Path

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlmodel import select

from shortfilm.api.assets import _asset
from shortfilm.api.deps import SessionDep, StorageDep, project_or_404, shot_in_project
from shortfilm.assets import set_active
from shortfilm.breakdown.lint import parse_spec
from shortfilm.breakdown.spec import ShotSpec
from shortfilm.models import Asset, AssetKind, Stage
from shortfilm.providers import registry
from shortfilm.providers.base import ProviderError
from shortfilm.video.lipsync import take_sound, voice_of
from shortfilm.video.pack import TakePack, build_take_pack
from shortfilm.video.routing import KIND_LABELS, classify, wins

router = APIRouter(tags=["video"])


class TakePackRequest(BaseModel):
    mode: str = "auto"
    corrections: list[str] = []


class Approval(BaseModel):
    approved: bool


@router.post("/api/projects/{project_id}/shots/{shot_id}/take-pack")
def take_pack(project_id: str, shot_id: str, body: TakePackRequest, session: SessionDep,
              request: Request) -> TakePack:  # fmt: skip
    """Motion prompt, reference files and suggested models for one shot."""
    project = project_or_404(session, project_id)
    _, shot = shot_in_project(session, project_id, shot_id)
    return build_take_pack(
        session, project, shot, mode=body.mode, corrections=body.corrections,
        available=registry.available(request.app.state.secrets, Stage.video),
    )  # fmt: skip


@router.post("/api/projects/{project_id}/takes/{asset_id}/approve")
def approve_take(project_id: str, asset_id: str, body: Approval, session: SessionDep) -> Asset:
    """Approve a take: it becomes the one in the film, and teaches the model suggestions."""
    take = _asset(session, project_id, asset_id)
    if take.kind != AssetKind.video_take or not take.shot_id:
        raise HTTPException(400, "Only video takes can be approved")
    _, shot = shot_in_project(session, project_id, take.shot_id)
    if body.approved:
        for other in session.exec(select(Asset).where(
            Asset.shot_id == take.shot_id, Asset.kind == AssetKind.video_take)):  # fmt: skip
            if other.id != take.id and (other.meta or {}).get("approved"):
                other.meta = {**other.meta, "approved": False}
                session.add(other)
    kind = classify(parse_spec(shot) or ShotSpec())
    take.meta = {**(take.meta or {}), "approved": body.approved, "shot_kind": kind}
    session.add(take)
    return set_active(session, take) if body.approved else _commit(session, take)


@router.get("/api/projects/{project_id}/takes/{asset_id}/sound")
def take_dialogue(project_id: str, asset_id: str, session: SessionDep, storage: StorageDep,
                  background: BackgroundTasks) -> FileResponse:  # fmt: skip
    """The shot's lines, timed to this take, for lip-syncing it in another tool."""
    take = _asset(session, project_id, asset_id)
    if take.kind != AssetKind.video_take or not take.shot_id:
        raise HTTPException(400, "Only video takes have a matching sound track")
    voice = voice_of(session, take.shot_id, scratch=True)
    if voice is None:
        raise HTTPException(409, "This shot has no dialogue recorded yet")
    folder = Path(tempfile.mkdtemp(prefix="shortfilm-"))
    background.add_task(shutil.rmtree, folder, ignore_errors=True)
    try:
        out = take_sound(storage.resolve(project_id, take.path), storage.resolve(project_id, voice.path),
                         float((take.meta or {}).get("head_s") or 0), folder / "line.wav")  # fmt: skip
    except ProviderError as exc:
        raise HTTPException(409, str(exc)) from exc
    return FileResponse(out, media_type="audio/wav", filename=f"line_for_take_v{take.version}.wav",
                        background=background)  # fmt: skip


def _commit(session, asset: Asset) -> Asset:
    session.commit()
    session.refresh(asset)
    return asset


@router.get("/api/video/wins")
def model_wins(session: SessionDep) -> dict[str, dict[str, int]]:
    """Approved takes per kind of shot and model, in every project."""
    return {KIND_LABELS[kind]: dict(count.most_common()) for kind, count in wins(session).items()}
