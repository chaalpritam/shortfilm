"""Jobs: submit, list, cancel, retry, and a live event stream (SSE)."""

import asyncio
import json
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlmodel import select

from shortfilm.api.deps import (
    SessionDep,
    get_or_404,
    project_or_404,
    scene_in_project,
    shot_in_project,
)
from shortfilm.costs import BudgetExceeded, check_budget
from shortfilm.jobs.manager import JobManager
from shortfilm.jobs.pipeline import Step, plan
from shortfilm.jobs.registry import all_handlers, get_handler
from shortfilm.models import ACTIVE_JOB_STATUSES, Job, JobStatus, Project, Scene, Stage
from shortfilm.providers import registry as providers
from shortfilm.secrets import SecretStore

router = APIRouter(tags=["jobs"])


class JobSubmit(BaseModel):
    kind: str
    params: dict[str, Any] = {}
    scene_id: str | None = None
    shot_id: str | None = None
    # Run even if it takes the project or scene over budget (the UI asks first).
    allow_over_budget: bool = False


class JobEstimate(BaseModel):
    estimate_usd: float
    over_budget: dict[str, Any] | None = None


class JobKind(BaseModel):
    kind: str
    title: str
    description: str


def _manager(request: Request) -> JobManager:
    return request.app.state.jobs


def _job(session, project_id: str, job_id: str) -> Job:
    job = get_or_404(session, Job, job_id)
    if job.project_id != project_id:
        raise HTTPException(404, f"Job {job_id} not found in project")
    return job


@router.get("/api/job-kinds")
def list_job_kinds() -> list[JobKind]:
    return [JobKind(kind=h.kind, title=h.title, description=h.description) for h in all_handlers()]


@router.get("/api/projects/{project_id}/jobs")
def list_jobs(
    project_id: str, session: SessionDep, active_only: bool = False, limit: int = 100
) -> list[Job]:
    project_or_404(session, project_id)
    stmt = select(Job).where(Job.project_id == project_id)
    if active_only:
        stmt = stmt.where(Job.status.in_(ACTIVE_JOB_STATUSES))
    return list(session.exec(stmt.order_by(Job.created_at.desc()).limit(min(limit, 500))))


def _prepare(
    session, project_id: str, body: JobSubmit, request: Request
) -> tuple[Project, Scene | None, float]:
    """Validate a submission and work out its cost estimate."""
    project = project_or_404(session, project_id)
    handler = get_handler(body.kind)
    if handler is None:
        raise HTTPException(400, f"Unknown job kind {body.kind!r}")
    scene = shot = None
    if body.shot_id:
        scene, shot = shot_in_project(session, project_id, body.shot_id)
        if body.scene_id and body.scene_id != scene.id:
            raise HTTPException(400, "shot_id does not belong to scene_id")
    elif body.scene_id:
        scene = scene_in_project(session, project_id, body.scene_id)

    if handler.stage is not None:
        stage = handler.stage(body.params) if callable(handler.stage) else handler.stage
        if stage is not None:  # a job that picks providers as it goes has no stage
            body.params["provider"] = _check_provider(
                request.app.state.secrets,
                stage,
                body.params.get("provider") or providers.resolve(session, stage, project, shot),
            )
    # Estimators only get params, so tell them which scene or shot the job is for, and which
    # video models have their keys.
    scope = {"scene_id": body.scene_id, "shot_id": body.shot_id,
             "available": providers.available(request.app.state.secrets, Stage.video),
             "keys": [n for n in providers.known_secret_names()
                      if request.app.state.secrets.get(n)]}  # fmt: skip
    priced = {**{k: v for k, v in scope.items() if v}, **body.params}
    return project, scene, handler.estimate(priced, project, session)


def _check_provider(secrets: SecretStore, stage: Stage, provider_id: str | None) -> str:
    """Make sure the chosen provider can actually run this stage right now."""
    info = providers.info(provider_id) if provider_id else None
    if info is None:
        raise HTTPException(400, f"No provider available for stage {stage!r}")
    if info.upload_only:
        raise HTTPException(400, f"{info.name} is upload-only; add the file to the shot instead")
    if not info.implemented:
        raise HTTPException(400, f"{info.name} is planned but its adapter is not built yet")
    if stage not in info.stages:
        raise HTTPException(400, f"{info.name} does not handle the {stage} stage")
    if info.problem:
        raise HTTPException(400, f"{info.name} cannot run: {info.problem}")
    missing = [n for n in info.secrets if not secrets.get(n)]
    if missing:
        raise HTTPException(400, f"{info.name} needs API key(s): {', '.join(missing)}")
    return info.id


@router.post("/api/projects/{project_id}/jobs/estimate")
def estimate_job(
    project_id: str, body: JobSubmit, session: SessionDep, request: Request
) -> JobEstimate:
    """Price a job before submitting it, and say whether it would break a budget."""
    project, scene, estimate = _prepare(session, project_id, body, request)
    try:
        check_budget(session, project, scene, estimate)
    except BudgetExceeded as exc:
        return JobEstimate(estimate_usd=estimate, over_budget=exc.detail())
    return JobEstimate(estimate_usd=estimate)


@router.get("/api/projects/{project_id}/run-plan")
def run_plan(project_id: str, session: SessionDep, request: Request,
             scene_id: str | None = None) -> list[Step]:  # fmt: skip
    """What "Run everything" would do now: each step, its provider, its cost, or why it can't."""
    project = project_or_404(session, project_id)
    if scene_id:
        scene_in_project(session, project_id, scene_id)
    return plan(session, project, request.app.state.secrets, scene_id)


@router.post("/api/projects/{project_id}/jobs", status_code=201)
def submit_job(project_id: str, body: JobSubmit, session: SessionDep, request: Request) -> Job:
    project, scene, estimate = _prepare(session, project_id, body, request)
    if not body.allow_over_budget:
        try:
            check_budget(session, project, scene, estimate)
        except BudgetExceeded as exc:
            raise HTTPException(402, exc.detail()) from exc
    job = Job(
        project_id=project_id,
        scene_id=scene.id if scene else None,
        shot_id=body.shot_id,
        kind=body.kind,
        params=body.params,
        estimated_cost_usd=estimate,
        message="Queued",
    )
    return _manager(request).enqueue(job)


@router.get("/api/projects/{project_id}/jobs/{job_id}")
def get_job(project_id: str, job_id: str, session: SessionDep) -> Job:
    return _job(session, project_id, job_id)


@router.post("/api/projects/{project_id}/jobs/{job_id}/cancel")
def cancel_job(project_id: str, job_id: str, session: SessionDep, request: Request) -> Job:
    job = _job(session, project_id, job_id)
    if job.status not in ACTIVE_JOB_STATUSES:
        raise HTTPException(409, f"Job is already {job.status}")
    return _manager(request).cancel(job_id)


@router.post("/api/projects/{project_id}/jobs/{job_id}/retry", status_code=201)
def retry_job(
    project_id: str,
    job_id: str,
    session: SessionDep,
    request: Request,
    allow_over_budget: bool = False,
) -> Job:
    old = _job(session, project_id, job_id)
    if old.status not in (JobStatus.failed, JobStatus.cancelled):
        raise HTTPException(409, "Only failed or cancelled jobs can be retried")
    return submit_job(
        project_id,
        JobSubmit(
            kind=old.kind,
            params=old.params,
            scene_id=old.scene_id,
            shot_id=old.shot_id,
            allow_over_budget=allow_over_budget,
        ),
        session,
        request,
    )


@router.get("/api/projects/{project_id}/events")
async def project_events(project_id: str, request: Request):
    """Server-Sent Events: one ``data:`` line per job/asset change in this project."""
    bus = request.app.state.bus
    queue = bus.subscribe(project_id)

    async def stream():
        try:
            yield "retry: 3000\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=15)
                    yield f"event: {event['type']}\ndata: {json.dumps(event)}\n\n"
                except TimeoutError:
                    # A named event (not a comment), so clients can tell a live stream from
                    # one a proxy left hanging after the backend went away.
                    yield "event: ping\ndata: {}\n\n"
        finally:
            bus.unsubscribe(queue)

    headers = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    return StreamingResponse(stream(), media_type="text/event-stream", headers=headers)
