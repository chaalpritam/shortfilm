"""What a running job handler gets to work with."""

import tempfile
from pathlib import Path
from typing import Any

from sqlalchemy.engine import Engine
from sqlmodel import Session

from shortfilm.assets import create_asset
from shortfilm.jobs.events import EventBus
from shortfilm.models import Asset, AssetKind, CostEntry, Job, Project
from shortfilm.secrets import SecretStore
from shortfilm.storage import ProjectStorage


class JobContext:
    def __init__(
        self,
        job: Job,
        engine: Engine,
        storage: ProjectStorage,
        bus: EventBus,
        secrets: SecretStore | None = None,
    ):
        self.job_id = job.id
        self.project_id = job.project_id
        self.scene_id = job.scene_id
        self.shot_id = job.shot_id
        self.engine = engine
        self.storage = storage
        self.bus = bus
        self.secrets = secrets
        self._tmp = tempfile.TemporaryDirectory(prefix=f"shortfilm-{job.id}-")
        self.workdir = Path(self._tmp.name)

    def session(self) -> Session:
        return Session(self.engine)

    def project(self) -> Project:
        with self.session() as s:
            return s.get(Project, self.project_id)

    def progress(self, fraction: float, message: str = "") -> None:
        """Report progress (0..1) and a short status line to the UI."""
        with self.session() as s:
            job = s.get(Job, self.job_id)
            job.progress = max(0.0, min(1.0, fraction))
            if message:
                job.message = message
            s.add(job)
            s.commit()
            s.refresh(job)
            self.bus.publish(job_event(job))

    def record_cost(
        self, provider: str, amount_usd: float, *, model: str | None = None, description: str = ""
    ) -> None:
        """Record money actually spent with a provider during this job."""
        with self.session() as s:
            s.add(
                CostEntry(
                    project_id=self.project_id,
                    scene_id=self.scene_id,
                    job_id=self.job_id,
                    provider=provider,
                    model=model,
                    amount_usd=amount_usd,
                    description=description,
                )
            )
            job = s.get(Job, self.job_id)
            job.actual_cost_usd += amount_usd
            s.add(job)
            s.commit()

    def add_asset(
        self,
        kind: AssetKind,
        source_file: Path,
        *,
        inputs: list[str] = (),
        **fields: Any,
    ) -> Asset:
        """Store a produced file as a new (active) asset version linked to this job."""
        fields.setdefault("scene_id", self.scene_id)
        fields.setdefault("shot_id", self.shot_id)
        with self.session() as s:
            asset = create_asset(
                s,
                self.storage,
                project_id=self.project_id,
                kind=kind,
                inputs=inputs,
                source_file=source_file,
                move=True,
                job_id=self.job_id,
                **fields,
            )
            self.bus.publish(
                {
                    "type": "asset",
                    "project_id": self.project_id,
                    "asset": asset.model_dump(mode="json"),
                }
            )
            return asset

    def cleanup(self) -> None:
        self._tmp.cleanup()


def job_event(job: Job) -> dict[str, Any]:
    return {"type": "job", "project_id": job.project_id, "job": job.model_dump(mode="json")}
