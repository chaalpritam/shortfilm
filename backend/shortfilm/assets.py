"""Asset versioning, lineage and stale tracking.

Rules
- Assets of the same (scene, shot, kind, slot) are versions of one thing; at most one is active.
- An asset is **stale** when it was made from something that is no longer current:
  * one of its inputs is not the active version (or is itself stale), or
  * it was made for a shot whose spec has changed since (``meta.shot_spec_hash``).
- ``Asset.stale`` is a cached flag; ``recompute_stale`` refreshes it for a whole project
  after anything that can change it (new version, activation, shot edit, deletion).
"""

import hashlib
import json
import mimetypes
import shutil
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from sqlmodel import Session, func, select

from shortfilm.models import (
    Asset,
    AssetInput,
    AssetKind,
    QAReport,
    ReviewNote,
    Scene,
    Shot,
    SoundCue,
)
from shortfilm.storage import ProjectStorage, safe_filename


class AssetError(ValueError):
    pass


def shot_spec_hash(shot: Shot) -> str:
    payload = json.dumps({"spec": shot.spec, "duration_s": shot.duration_s}, sort_keys=True)
    return hashlib.sha256(payload.encode()).hexdigest()[:16]


def _siblings_stmt(asset: Asset):
    return select(Asset).where(
        Asset.project_id == asset.project_id,
        Asset.scene_id == asset.scene_id,
        Asset.shot_id == asset.shot_id,
        Asset.kind == asset.kind,
        Asset.slot == asset.slot,
    )


def create_asset(
    session: Session,
    storage: ProjectStorage,
    *,
    project_id: str,
    kind: AssetKind,
    slot: str = "main",
    scene_id: str | None = None,
    shot_id: str | None = None,
    inputs: Iterable[str] = (),
    source_file: Path | None = None,
    filename: str | None = None,
    move: bool = False,
    activate: bool = True,
    **fields: Any,
) -> Asset:
    """Record a new asset version, copying/moving ``source_file`` into the project folder.

    Extra ``fields`` (provider, model, prompt, seed, params, meta, cost_usd, job_id, notes)
    are stored for reproducibility.
    """
    scene = session.get(Scene, scene_id) if scene_id else None
    shot = session.get(Shot, shot_id) if shot_id else None
    if shot:
        if scene and shot.scene_id != scene.id:
            raise AssetError("shot does not belong to scene")
        scene = scene or session.get(Scene, shot.scene_id)
    if scene and scene.project_id != project_id:
        raise AssetError("scene does not belong to project")

    input_ids = list(dict.fromkeys(inputs))
    for input_id in input_ids:
        parent = session.get(Asset, input_id)
        if parent is None or parent.project_id != project_id:
            raise AssetError(f"input asset {input_id} not found in project")

    asset = Asset(
        project_id=project_id,
        scene_id=scene.id if scene else None,
        shot_id=shot.id if shot else None,
        kind=kind,
        slot=slot,
        **fields,
    )
    current_max = session.exec(
        select(func.max(Asset.version)).where(
            Asset.project_id == project_id,
            Asset.scene_id == asset.scene_id,
            Asset.shot_id == asset.shot_id,
            Asset.kind == kind,
            Asset.slot == slot,
        )
    ).one()
    asset.version = (current_max or 0) + 1
    if shot and "shot_spec_hash" not in asset.meta:
        # Jobs pass the hash of the spec they planned from, so a shot edited mid-job still
        # leaves the result stale; otherwise the shot as it is now.
        asset.meta = {**asset.meta, "shot_spec_hash": shot_spec_hash(shot)}

    if source_file is not None:
        folder = storage.asset_dir(
            project_id,
            kind.value,
            scene=(scene.index, scene.id) if scene else None,
            shot=(shot.index, shot.id) if shot else None,
        )
        name = safe_filename(filename or source_file.name)
        stem = f"{slot}_v{asset.version:03d}"
        dest = folder / f"{stem}{Path(name).suffix}"
        (shutil.move if move else shutil.copy2)(source_file, dest)
        asset.path = storage.relative(project_id, dest)
        asset.mime_type = asset.mime_type or mimetypes.guess_type(dest.name)[0]

    session.add(asset)
    session.flush()
    for input_id in input_ids:
        session.add(AssetInput(asset_id=asset.id, input_asset_id=input_id))
    if activate:
        _activate(session, asset)
    session.flush()
    recompute_stale(session, project_id)
    session.commit()
    session.refresh(asset)
    return asset


def _activate(session: Session, asset: Asset) -> None:
    for sibling in session.exec(_siblings_stmt(asset).where(Asset.is_active)):
        if sibling.id != asset.id:
            sibling.is_active = False
            session.add(sibling)
    asset.is_active = True
    session.add(asset)


def set_active(session: Session, asset: Asset) -> Asset:
    _activate(session, asset)
    session.flush()
    recompute_stale(session, asset.project_id)
    session.commit()
    session.refresh(asset)
    return asset


def inputs_of(session: Session, asset_id: str) -> list[Asset]:
    stmt = select(Asset).join(AssetInput, AssetInput.input_asset_id == Asset.id)
    return list(session.exec(stmt.where(AssetInput.asset_id == asset_id)))


def dependents_of(session: Session, asset_id: str) -> list[Asset]:
    stmt = select(Asset).join(AssetInput, AssetInput.asset_id == Asset.id)
    return list(session.exec(stmt.where(AssetInput.input_asset_id == asset_id)))


def delete_asset(session: Session, storage: ProjectStorage, asset: Asset) -> None:
    if dependents_of(session, asset.id):
        raise AssetError("other assets were made from this one; delete those first")
    if session.exec(select(Scene.id).where(Scene.script_asset_id == asset.id)).first():
        raise AssetError("scenes were imported from this script; re-import another version first")
    if session.exec(select(SoundCue.id).where(SoundCue.asset_id == asset.id)).first():
        raise AssetError("this sound is placed in the film; remove it from the edit first")
    for note in session.exec(select(ReviewNote).where(ReviewNote.asset_id == asset.id)):
        session.delete(note)
    for edge in session.exec(select(AssetInput).where(AssetInput.asset_id == asset.id)):
        session.delete(edge)
    for report in session.exec(select(QAReport).where(QAReport.asset_id == asset.id)):
        session.delete(report)
    session.flush()  # edges and reviews must go before the asset row (FK)
    if asset.path:
        storage.resolve(asset.project_id, asset.path).unlink(missing_ok=True)
    was_active = asset.is_active
    project_id = asset.project_id
    session.delete(asset)
    session.flush()
    if was_active:
        # Fall back to the newest remaining version.
        newest = session.exec(_siblings_stmt(asset).order_by(Asset.version.desc())).first()
        if newest:
            _activate(session, newest)
    session.flush()
    recompute_stale(session, project_id)
    session.commit()


def recompute_stale(session: Session, project_id: str) -> int:
    """Refresh ``Asset.stale`` for every asset in the project. Returns how many are stale."""
    assets = {a.id: a for a in session.exec(select(Asset).where(Asset.project_id == project_id))}
    if not assets:
        return 0
    edges: dict[str, list[str]] = {}
    for edge in session.exec(select(AssetInput).where(AssetInput.asset_id.in_(list(assets)))):
        edges.setdefault(edge.asset_id, []).append(edge.input_asset_id)
    shot_ids = {a.shot_id for a in assets.values() if a.shot_id}
    spec_hashes = {
        s.id: shot_spec_hash(s)
        for s in session.exec(select(Shot).where(Shot.id.in_(list(shot_ids))))
    }

    memo: dict[str, bool] = {}

    def is_stale(asset_id: str, visiting: frozenset[str] = frozenset()) -> bool:
        if asset_id in memo:
            return memo[asset_id]
        if asset_id in visiting:  # defensive: lineage should never cycle
            return False
        asset = assets[asset_id]
        recorded = asset.meta.get("shot_spec_hash") if asset.meta else None
        stale = bool(asset.shot_id and recorded and recorded != spec_hashes.get(asset.shot_id))
        for parent_id in edges.get(asset_id, []):
            if stale:
                break
            parent = assets.get(parent_id)
            if parent is None:
                continue
            stale = (not parent.is_active) or is_stale(parent_id, visiting | {asset_id})
        memo[asset_id] = stale
        return stale

    count = 0
    for asset in assets.values():
        stale = is_stale(asset.id)
        count += stale
        if asset.stale != stale:
            asset.stale = stale
            session.add(asset)
    return count
