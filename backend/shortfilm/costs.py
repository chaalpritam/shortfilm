"""Spend tracking and budget checks.

- **spent**: money actually recorded (CostEntry rows).
- **reserved**: estimated cost of queued/running jobs not yet recorded as spent.
- A new job may start if ``spent + reserved + estimate <= budget`` (project, and scene if the
  scene has its own budget), unless the user explicitly allows going over.
"""

from pydantic import BaseModel
from sqlmodel import Session, func, select

from shortfilm.models import ACTIVE_JOB_STATUSES, CostEntry, Job, Project, Scene


class BudgetLine(BaseModel):
    scope: str  # "project" or "scene"
    scope_id: str
    budget_usd: float | None
    spent_usd: float
    reserved_usd: float

    @property
    def remaining_usd(self) -> float | None:
        if self.budget_usd is None:
            return None
        return self.budget_usd - self.spent_usd - self.reserved_usd


class BudgetExceeded(Exception):
    def __init__(self, line: BudgetLine, estimate: float):
        self.line = line
        self.estimate = estimate
        super().__init__(
            f"{line.scope} budget ${line.budget_usd:.2f} would be exceeded: "
            f"spent ${line.spent_usd:.2f} + reserved ${line.reserved_usd:.2f} "
            f"+ this job ${estimate:.2f}"
        )

    def detail(self) -> dict:
        return {
            "message": str(self),
            "scope": self.line.scope,
            "budget_usd": self.line.budget_usd,
            "spent_usd": self.line.spent_usd,
            "reserved_usd": self.line.reserved_usd,
            "estimate_usd": self.estimate,
        }


def _spent(session: Session, **where) -> float:
    stmt = select(func.coalesce(func.sum(CostEntry.amount_usd), 0.0))
    for key, value in where.items():
        stmt = stmt.where(getattr(CostEntry, key) == value)
    return float(session.exec(stmt).one())


def _reserved(session: Session, **where) -> float:
    stmt = select(Job).where(Job.status.in_(ACTIVE_JOB_STATUSES))
    for key, value in where.items():
        stmt = stmt.where(getattr(Job, key) == value)
    return sum(max(0.0, j.estimated_cost_usd - j.actual_cost_usd) for j in session.exec(stmt))


def project_line(session: Session, project: Project) -> BudgetLine:
    return BudgetLine(
        scope="project",
        scope_id=project.id,
        budget_usd=project.budget_usd,
        spent_usd=_spent(session, project_id=project.id),
        reserved_usd=_reserved(session, project_id=project.id),
    )


def scene_line(session: Session, scene: Scene) -> BudgetLine:
    return BudgetLine(
        scope="scene",
        scope_id=scene.id,
        budget_usd=scene.budget_usd,
        spent_usd=_spent(session, scene_id=scene.id),
        reserved_usd=_reserved(session, scene_id=scene.id),
    )


def check_budget(session: Session, project: Project, scene: Scene | None, estimate: float) -> None:
    """Raise BudgetExceeded if running a job with this estimate would go over a budget."""
    if estimate <= 0:
        return
    lines = [project_line(session, project)]
    if scene is not None:
        lines.append(scene_line(session, scene))
    for line in lines:
        remaining = line.remaining_usd
        if remaining is not None and estimate > remaining + 1e-9:
            raise BudgetExceeded(line, estimate)


class CostSummary(BaseModel):
    budget_usd: float | None
    spent_usd: float
    reserved_usd: float
    remaining_usd: float | None
    by_provider: dict[str, float]
    by_scene: dict[str, float]
    recent: list[CostEntry]


def summarize(session: Session, project: Project) -> CostSummary:
    line = project_line(session, project)
    by_provider = dict(
        session.exec(
            select(CostEntry.provider, func.sum(CostEntry.amount_usd))
            .where(CostEntry.project_id == project.id)
            .group_by(CostEntry.provider)
        ).all()
    )
    by_scene = {
        scene_id or "unassigned": total
        for scene_id, total in session.exec(
            select(CostEntry.scene_id, func.sum(CostEntry.amount_usd))
            .where(CostEntry.project_id == project.id)
            .group_by(CostEntry.scene_id)
        ).all()
    }
    recent = list(
        session.exec(
            select(CostEntry)
            .where(CostEntry.project_id == project.id)
            .order_by(CostEntry.created_at.desc())
            .limit(50)
        )
    )
    return CostSummary(
        budget_usd=line.budget_usd,
        spent_usd=line.spent_usd,
        reserved_usd=line.reserved_usd,
        remaining_usd=line.remaining_usd,
        by_provider=by_provider,
        by_scene=by_scene,
        recent=recent,
    )
