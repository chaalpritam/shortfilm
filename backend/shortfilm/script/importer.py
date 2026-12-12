"""Turn a parsed screenplay into project scenes and starter Bible entries."""

from sqlmodel import Session, select

from shortfilm.models import Asset, BibleEntry, BibleKind, Scene, Shot, utcnow
from shortfilm.script.model import Screenplay


class ImportConflict(ValueError):
    pass


def scenes_blocking_replace(session: Session, project_id: str) -> list[str]:
    """Reasons the existing scenes cannot be replaced (locked, or have generated assets)."""
    reasons = []
    scenes = list(session.exec(select(Scene).where(Scene.project_id == project_id)))
    for scene in scenes:
        if scene.locked:
            reasons.append(f"Scene {scene.index + 1} is locked")
    scene_ids = [s.id for s in scenes]
    if scene_ids:
        has_assets = session.exec(select(Asset.id).where(Asset.scene_id.in_(scene_ids))).first()
        if has_assets:
            reasons.append("Scenes already have generated assets")
    return reasons


def import_screenplay(
    session: Session, project_id: str, play: Screenplay, script_asset_id: str, replace: bool
) -> list[Scene]:
    existing = list(session.exec(select(Scene).where(Scene.project_id == project_id)))
    if existing and not replace:
        raise ImportConflict("Project already has scenes; import again with replace to swap them")
    if existing:
        if reasons := scenes_blocking_replace(session, project_id):
            raise ImportConflict("; ".join(reasons))
        for scene in existing:
            for shot in session.exec(select(Shot).where(Shot.scene_id == scene.id)):
                session.delete(shot)
        session.flush()
        for scene in existing:
            session.delete(scene)
        session.flush()

    scenes = []
    for parsed in play.scenes:
        scene = Scene(
            project_id=project_id,
            index=parsed.index,
            heading=parsed.heading,
            int_ext=parsed.int_ext,
            location=parsed.location,
            time_of_day=parsed.time_of_day,
            scene_number=parsed.scene_number,
            synopsis=parsed.synopsis,
            characters=parsed.characters,
            elements=[e.model_dump(exclude_defaults=True) for e in parsed.elements],
            script_asset_id=script_asset_id,
        )
        session.add(scene)
        scenes.append(scene)

    _seed_bible(session, project_id, BibleKind.character, play.characters)
    locations = list(dict.fromkeys(s.location for s in play.scenes if s.location))
    _seed_bible(session, project_id, BibleKind.location, locations)
    session.commit()
    for scene in scenes:
        session.refresh(scene)
    return scenes


def _seed_bible(session: Session, project_id: str, kind: BibleKind, names: list[str]) -> None:
    """Add entries for new names; never overwrite what the user or breakdown already wrote."""
    have = set(
        session.exec(
            select(BibleEntry.name).where(
                BibleEntry.project_id == project_id, BibleEntry.kind == kind
            )
        )
    )
    for name in names:
        if name not in have:
            session.add(BibleEntry(project_id=project_id, kind=kind, name=name))
            have.add(name)


def upsert_bible(
    session: Session,
    project_id: str,
    kind: BibleKind,
    name: str,
    description: str,
    attributes: dict,
) -> BibleEntry:
    """Merge breakdown output into the Bible: fill blanks, keep user edits."""
    entry = session.exec(
        select(BibleEntry).where(
            BibleEntry.project_id == project_id, BibleEntry.kind == kind, BibleEntry.name == name
        )
    ).first()
    if entry is None:
        entry = BibleEntry(project_id=project_id, kind=kind, name=name)
    if description and not entry.description:
        entry.description = description
    merged = dict(attributes)
    merged.update({k: v for k, v in entry.attributes.items() if v})
    entry.attributes = merged
    entry.updated_at = utcnow()
    session.add(entry)
    return entry
