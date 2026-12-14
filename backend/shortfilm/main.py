"""FastAPI application factory."""

import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from shortfilm import __version__
from shortfilm.api import assets, blockout, edit, jobs, lookdev, projects, qa, review, script, video
from shortfilm.api import settings as settings_api
from shortfilm.audio import job as audio_job  # noqa: F401  (registers dialogue.generate)
from shortfilm.audio import sounds  # noqa: F401  (registers sound.generate)
from shortfilm.blockout import job as blockout_job  # noqa: F401  (registers blockout.*)
from shortfilm.blockout import storyboard  # noqa: F401  (registers storyboard.generate)
from shortfilm.breakdown import job as breakdown_job  # noqa: F401  (registers script.breakdown)
from shortfilm.config import Settings, get_settings
from shortfilm.db import make_engine
from shortfilm.edit import job as edit_job  # noqa: F401  (registers edit.render)
from shortfilm.jobs import (
    builtin,  # noqa: F401  (registers built-in job handlers)
    pipeline,  # noqa: F401  (registers pipeline.run)
)
from shortfilm.jobs.events import EventBus
from shortfilm.jobs.manager import JobManager
from shortfilm.lookdev import job as lookdev_job  # noqa: F401  (registers lookdev.*, keyframes.*)
from shortfilm.providers import jobs as provider_jobs  # noqa: F401  (registers generation jobs)
from shortfilm.qa import job as qa_job  # noqa: F401  (registers qa.review, keyframes.refine)
from shortfilm.secrets import SecretStore
from shortfilm.storage import ProjectStorage
from shortfilm.video import job as video_job  # noqa: F401  (registers takes.generate)
from shortfilm.video import lipsync  # noqa: F401  (registers takes.lipsync)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    engine = make_engine(settings.db_path)
    storage = ProjectStorage(settings.projects_dir)
    bus = EventBus()
    secrets = SecretStore(settings.secrets_path)
    manager = JobManager(engine, storage, bus, settings.max_concurrent_jobs, secrets)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        bus.bind(asyncio.get_running_loop())
        if settings.start_worker:
            await manager.start()
        try:
            yield
        finally:
            await manager.stop()

    app = FastAPI(title="Shortfilm", version=__version__, lifespan=lifespan)
    app.state.settings = settings
    app.state.engine = engine
    app.state.storage = storage
    app.state.bus = bus
    app.state.jobs = manager
    app.state.secrets = secrets
    # Swappable so tests can check "Open in Blender" without starting the app.
    app.state.launch_blender = blockout.launch_blender

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(projects.router)
    app.include_router(assets.router)
    app.include_router(jobs.router)
    app.include_router(settings_api.router)
    app.include_router(script.router)
    app.include_router(blockout.router)
    app.include_router(lookdev.router)
    app.include_router(qa.router)
    app.include_router(video.router)
    app.include_router(edit.router)
    app.include_router(review.router)

    @app.get("/api/health")
    def health() -> dict:
        return {"status": "ok", "version": __version__}

    return app


app = create_app()
