"""Phase 4: take packs (make a take with any tool) and approving takes."""

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel
from sqlmodel import select

from shortfilm.api.assets import _asset
from shortfilm.api.deps import SessionDep, project_or_404, shot_in_project
from shortfilm.assets import set_active
from shortfilm.breakdown.lint import parse_spec
from shortfilm.breakdown.spec import ShotSpec
from shortfilm.models import Asset, AssetKind, Stage
from shortfilm.providers import registry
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


def _commit(session, asset: Asset) -> Asset:
    session.commit()
    session.refresh(asset)
    return asset


@router.get("/api/video/wins")
def model_wins(session: SessionDep) -> dict[str, dict[str, int]]:
    """Approved takes per kind of shot and model, in every project."""
    return {KIND_LABELS[kind]: dict(count.most_common()) for kind, count in wins(session).items()}
