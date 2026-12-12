"""Job handler registry.

A handler is an async function ``run(ctx, params) -> dict`` plus an optional cost estimator.
Register with::

    @job_handler("demo.countdown", title="Demo countdown")
    async def countdown(ctx: JobContext, params: dict) -> dict: ...
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from sqlmodel import Session

    from shortfilm.jobs.context import JobContext
    from shortfilm.models import Project, Stage

RunFn = Callable[["JobContext", dict[str, Any]], Awaitable[dict[str, Any] | None]]
EstimateFn = Callable[[dict[str, Any], "Project", "Session"], float]


@dataclass(frozen=True)
class JobHandler:
    kind: str
    title: str
    run: RunFn
    estimate: EstimateFn
    description: str = ""
    # Pipeline stage whose provider this job uses (resolved at submit time).
    stage: "Stage | None" = None


_HANDLERS: dict[str, JobHandler] = {}


def job_handler(
    kind: str,
    *,
    title: str,
    description: str = "",
    estimate: EstimateFn | None = None,
    stage: "Stage | None" = None,
):
    def decorator(fn: RunFn) -> RunFn:
        _HANDLERS[kind] = JobHandler(
            kind=kind,
            title=title,
            run=fn,
            estimate=estimate or (lambda _params, _project, _session: 0.0),
            description=description,
            stage=stage,
        )
        return fn

    return decorator


def get_handler(kind: str) -> JobHandler | None:
    return _HANDLERS.get(kind)


def all_handlers() -> list[JobHandler]:
    return sorted(_HANDLERS.values(), key=lambda h: h.kind)
