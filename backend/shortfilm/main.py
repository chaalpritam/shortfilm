"""FastAPI application factory."""

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from shortfilm import __version__
from shortfilm.api import assets, projects
from shortfilm.config import Settings, get_settings
from shortfilm.db import make_engine
from shortfilm.storage import ProjectStorage


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        yield

    app = FastAPI(title="Shortfilm", version=__version__, lifespan=lifespan)
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    app.state.settings = settings
    app.state.engine = make_engine(settings.db_path)
    app.state.storage = ProjectStorage(settings.projects_dir)
    app.include_router(projects.router)
    app.include_router(assets.router)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/api/health")
    def health() -> dict:
        return {"status": "ok", "version": __version__}

    return app


app = create_app()
