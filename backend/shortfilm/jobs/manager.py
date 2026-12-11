"""Persistent async job queue.

Jobs live in the database, so the UI can always list them and nothing is lost on restart.
A single asyncio loop starts queued jobs up to ``max_concurrent_jobs`` at a time.

On startup, jobs left ``running`` by a crash are marked **failed** rather than re-run:
re-running could pay a provider twice. The user can retry them explicitly.
"""

import asyncio
import contextlib
import logging
import traceback
from typing import Any

from sqlalchemy.engine import Engine
from sqlmodel import Session, select

from shortfilm.jobs.context import JobContext, job_event
from shortfilm.jobs.events import EventBus
from shortfilm.jobs.registry import get_handler
from shortfilm.models import Job, JobStatus, utcnow
from shortfilm.secrets import SecretStore
from shortfilm.storage import ProjectStorage

log = logging.getLogger(__name__)


class JobManager:
    def __init__(
        self,
        engine: Engine,
        storage: ProjectStorage,
        bus: EventBus,
        max_concurrent: int,
        secrets: SecretStore | None = None,
    ):
        self.engine = engine
        self.storage = storage
        self.bus = bus
        self.secrets = secrets
        self.max_concurrent = max_concurrent
        self._running: dict[str, asyncio.Task] = {}
        self._loop_task: asyncio.Task | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._wake: asyncio.Event | None = None

    # ---------- lifecycle ----------

    async def start(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._wake = asyncio.Event()
        self.recover()
        self._loop_task = asyncio.create_task(self._run_loop(), name="job-manager")

    async def stop(self) -> None:
        tasks = list(self._running.values())
        if self._loop_task:
            tasks.append(self._loop_task)
        for task in tasks:
            task.cancel()
        for task in tasks:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task

    def recover(self) -> None:
        with Session(self.engine) as s:
            for job in s.exec(select(Job).where(Job.status == JobStatus.running)):
                job.status = JobStatus.failed
                job.error = "Interrupted by an app restart. Retry to run it again."
                job.finished_at = utcnow()
                s.add(job)
            s.commit()

    def wake(self) -> None:
        if self._loop and self._wake and not self._loop.is_closed():
            self._loop.call_soon_threadsafe(self._wake.set)

    # ---------- public API (callable from any thread) ----------

    def enqueue(self, job: Job) -> Job:
        with Session(self.engine) as s:
            s.add(job)
            s.commit()
            s.refresh(job)
        self.bus.publish(job_event(job))
        self.wake()
        return job

    def cancel(self, job_id: str) -> Job | None:
        with Session(self.engine) as s:
            job = s.get(Job, job_id)
            if job is None:
                return None
            if job.status == JobStatus.queued:
                job.status = JobStatus.cancelled
                job.finished_at = utcnow()
                s.add(job)
                s.commit()
                s.refresh(job)
                self.bus.publish(job_event(job))
            elif job.status == JobStatus.running:
                task = self._running.get(job_id)
                if task and self._loop:
                    self._loop.call_soon_threadsafe(task.cancel)
            return job

    # ---------- internals ----------

    async def _run_loop(self) -> None:
        assert self._wake is not None
        while True:
            self._start_queued()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._wake.wait(), timeout=2.0)
            self._wake.clear()

    def _start_queued(self) -> None:
        free = self.max_concurrent - len(self._running)
        if free <= 0:
            return
        with Session(self.engine) as s:
            stmt = (
                select(Job)
                .where(Job.status == JobStatus.queued)
                .order_by(Job.created_at)
                .limit(free + len(self._running))
            )
            for job in s.exec(stmt):
                if job.id in self._running or len(self._running) >= self.max_concurrent:
                    continue
                job.status = JobStatus.running
                job.started_at = utcnow()
                job.message = job.message or "Starting"
                s.add(job)
                s.commit()
                s.refresh(job)
                self.bus.publish(job_event(job))
                self._running[job.id] = asyncio.create_task(self._execute(job), name=job.id)

    async def _execute(self, job: Job) -> None:
        ctx = JobContext(job, self.engine, self.storage, self.bus, self.secrets)
        status, result, error = JobStatus.failed, {}, None
        try:
            handler = get_handler(job.kind)
            if handler is None:
                raise RuntimeError(f"No handler registered for job kind {job.kind!r}")
            result = await handler.run(ctx, dict(job.params)) or {}
            status = JobStatus.succeeded
        except asyncio.CancelledError:
            status, error = JobStatus.cancelled, "Cancelled"
        except Exception as exc:  # any handler failure fails the job
            log.exception("Job %s failed", job.id)
            error = f"{type(exc).__name__}: {exc}"
            result = {"traceback": traceback.format_exc(limit=8)}
        finally:
            ctx.cleanup()
            self._finish(job.id, status, result, error)
            self._running.pop(job.id, None)
            if self._wake:
                self._wake.set()

    def _finish(self, job_id: str, status: JobStatus, result: dict[str, Any], error: str | None):
        with Session(self.engine) as s:
            job = s.get(Job, job_id)
            job.status = status
            job.result = result
            job.error = error
            job.finished_at = utcnow()
            if status == JobStatus.succeeded:
                job.progress = 1.0
                job.message = "Done"
            s.add(job)
            s.commit()
            s.refresh(job)
            self.bus.publish(job_event(job))
