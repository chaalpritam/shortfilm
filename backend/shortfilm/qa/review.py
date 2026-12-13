"""Review one picture or clip: gather what it should match, measure it, ask the critic, and
store the report."""

import asyncio
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from sqlmodel import Session, select

from shortfilm.assets import shot_spec_hash
from shortfilm.jobs.context import JobContext
from shortfilm.lookdev.prompts import FRAMES, PackError, Target, build_pack, extract_frame
from shortfilm.models import Asset, AssetKind, Project, QAReport, Shot
from shortfilm.providers.base import ProviderError
from shortfilm.providers.jobs import frame_size
from shortfilm.qa import measure
from shortfilm.qa.critic import Critic, CriticDeclined, CriticRequest, CriticResult, Reference
from shortfilm.qa.report import Check, overall
from shortfilm.storage import ProjectStorage

REVIEWABLE = (AssetKind.keyframe, AssetKind.video_take)
CLIP_FRAMES = 5


@dataclass
class Subject:
    """Everything a review needs, read from the database up front."""

    asset_id: str
    path: Path
    request: CriticRequest
    aspect_ratio: str
    wanted: tuple[int, int]
    duration_s: float
    frame: str
    compared_with: list[str]
    spec_hash: str
    mask: Path | None = None
    mask_colors: dict[str, list[float]] = field(default_factory=dict)


def prepare(session: Session, storage: ProjectStorage | None, project: Project,
            asset: Asset) -> Subject:  # fmt: skip
    """``storage=None`` (pricing) never writes: the blockout still isn't saved, paths are dummies."""
    shot = session.get(Shot, asset.shot_id or "")
    if asset.kind not in REVIEWABLE or shot is None or not asset.path:
        raise ProviderError("Only a shot's keyframes and video takes can be reviewed")
    is_clip = asset.kind == AssetKind.video_take
    frame = asset.slot if asset.slot in FRAMES and not is_clip else "first"
    try:
        pack = build_pack(session, storage, project,
                          Target(target="keyframe", shot_id=shot.id, frame=frame))  # fmt: skip
    except PackError as exc:
        raise ProviderError(str(exc)) from exc

    def path_of(a: Asset) -> Path:
        return storage.resolve(project.id, a.path) if storage else Path("not-saved")

    refs = [session.get(Asset, r.asset_id) for r in pack.refs]
    mask = session.exec(select(Asset).where(
        Asset.shot_id == shot.id, Asset.kind == AssetKind.control_pass, Asset.slot == "mask",
        Asset.is_active, Asset.stale == False,
    )).first()  # fmt: skip
    request = CriticRequest(
        title=pack.title if not is_clip else pack.title.replace("first frame", "video take"),
        brief=pack.prompt, expected=pack.people, is_clip=is_clip,
        references=[Reference(role=r.role, label=r.label, path=path_of(a))
                    for r, a in zip(pack.refs, refs, strict=True) if a and a.path],
        frames=[Path("not-saved")] * CLIP_FRAMES if is_clip else [path_of(asset)],
    )  # fmt: skip
    return Subject(
        asset_id=asset.id, path=path_of(asset), request=request,
        aspect_ratio=project.aspect_ratio,
        wanted=frame_size(project.aspect_ratio, project.quality_mode),
        duration_s=shot.duration_s, frame=frame,
        compared_with=[r.asset_id for r in pack.refs] + ([mask.id] if mask else []),
        spec_hash=shot_spec_hash(shot),
        mask=path_of(mask) if mask and mask.path else None,
        mask_colors=(mask.meta or {}).get("colors", {}) if mask else {},
    )  # fmt: skip


def _clip_seconds(path: Path) -> float:
    proc = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
        capture_output=True, text=True, check=False,
    )  # fmt: skip
    try:
        return float(proc.stdout.strip())
    except ValueError:
        return 0.0


def _sample(path: Path, seconds: float, folder: Path) -> list[Path]:
    """Evenly spaced frames, first to (almost) last."""
    out = []
    for n in range(CLIP_FRAMES):
        at = seconds * 0.97 * n / (CLIP_FRAMES - 1)
        frame = folder / f"frame_{n}.png"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{at:.3f}", "-i", str(path),
                        "-frames:v", "1", str(frame)], capture_output=True, check=False)  # fmt: skip
        if frame.exists():
            out.append(frame)
    return out


def _to_film(box: measure.Box, crop: measure.Box) -> measure.Box:
    """A box in the whole picture → the part of it the film will show."""
    w, h = crop[2] - crop[0], crop[3] - crop[1]
    return ((box[0] - crop[0]) / w, (box[1] - crop[1]) / h, (box[2] - crop[0]) / w,
            (box[3] - crop[1]) / h)  # fmt: skip


def _composition(subject: Subject, frames: list[Path], people: dict, seen: CriticResult) -> Check | None:  # fmt: skip
    if not people or not frames:
        return None
    img = measure.open_image(frames[0])
    size = next(iter(people.values())).size
    if seen.located:
        _, crop = measure.fit_to(img, size[0] / size[1])
        boxes = {n: _to_film(b, crop) for n, b in seen.boxes.items()}
        return measure.composition_by_boxes(people, boxes, seen.extras)
    return measure.composition_by_outline(img, people)


async def review(ctx: JobContext, critic: Critic, subject: Subject, secrets: dict[str, str],
                 *, reuse_references: bool = False) -> QAReport:  # fmt: skip
    folder = ctx.workdir / f"qa-{subject.asset_id}"
    folder.mkdir(exist_ok=True)
    request = subject.request
    clip = None
    if request.is_clip:
        seconds = await asyncio.to_thread(_clip_seconds, subject.path)
        frames = await asyncio.to_thread(_sample, subject.path, seconds, folder)
        clip = measure.Clip(seconds, subject.duration_s)
    else:
        frames = request.frames
    technical = await asyncio.to_thread(
        measure.technical, frames, subject.aspect_ratio, subject.wanted, clip
    )

    people = {}
    mask_frame = folder / "mask.png"
    if subject.mask and await asyncio.to_thread(
        extract_frame, subject.mask, mask_frame, subject.frame
    ):
        people = await asyncio.to_thread(
            measure.silhouettes, measure.open_image(mask_frame), subject.mask_colors
        )

    seen, note = CriticResult(), ""
    usable = technical.score > 10  # don't pay to hear that a blank picture is blank
    if usable:
        expected = list(dict.fromkeys([*request.expected, *people]))
        try:
            seen = await critic.review(
                request.model_copy(update={"frames": frames, "expected": expected,
                                           "reuse_references": reuse_references}),
                ctx, secrets,
            )  # fmt: skip
        except CriticDeclined as exc:
            note = f"{exc}; only the measured checks were made."
            seen = CriticResult(cost_usd=exc.cost_usd, model=exc.model)
    if seen.cost_usd:
        ctx.record_cost(critic.info.id, seen.cost_usd, model=seen.model,
                        description=f"Review: {request.title}")  # fmt: skip
    composition = (
        await asyncio.to_thread(_composition, subject, frames, people, seen) if usable else None
    )
    checks = [c for c in (technical, composition, *seen.checks) if c]
    score, verdict = overall(checks)
    if note and verdict == "pass":
        verdict = "warn"  # nobody has looked at the faces
    problems = [c.problem for c in sorted(checks, key=lambda c: c.score) if c.problem]
    return _save(ctx, QAReport(
        project_id=ctx.project_id, asset_id=subject.asset_id, job_id=ctx.job_id,
        provider="measured" if note or not usable else critic.info.id, model=seen.model,
        verdict=verdict, score=score, summary=note or seen.summary or (problems or [""])[0],
        checks=[c.model_dump() for c in checks], compared_with=subject.compared_with,
        shot_spec_hash=subject.spec_hash, cost_usd=seen.cost_usd,
    ))  # fmt: skip


def _save(ctx: JobContext, report: QAReport) -> QAReport:
    with ctx.session() as s:
        previous = latest_reports(s, ctx.project_id).get(report.asset_id)
        if previous and previous.decision and not is_outdated(s, previous):
            report.decision = previous.decision  # the user's call stands
        s.add(report)
        s.commit()
        s.refresh(report)
        s.expunge(report)
        return report


# ---------- reading reports ----------


def latest_reports(session: Session, project_id: str) -> dict[str, QAReport]:
    """Asset id → its newest report."""
    stmt = select(QAReport).where(QAReport.project_id == project_id).order_by(QAReport.created_at)
    return {r.asset_id: r for r in session.exec(stmt)}


def is_outdated(session: Session, report: QAReport) -> bool:
    """Something the review compared with has changed since."""
    asset = session.get(Asset, report.asset_id)
    shot = session.get(Shot, asset.shot_id) if asset and asset.shot_id else None
    if shot and report.shot_spec_hash != shot_spec_hash(shot):
        return True
    refs = [session.get(Asset, i) for i in report.compared_with]
    return any(a is None or not a.is_active for a in refs)


def effective_verdict(report: QAReport) -> str:
    return {"accepted": "pass", "rejected": "fail"}.get(report.decision or "", report.verdict)
