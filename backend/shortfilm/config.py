"""Application settings, read from environment variables prefixed with SHORTFILM_."""

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="SHORTFILM_", env_file=".env", extra="ignore")

    # Where projects, renders, the database and secrets live.
    data_dir: Path = REPO_ROOT / "data"
    # How many jobs may run at the same time.
    max_concurrent_jobs: int = 2
    # Origins allowed to call the API (the Vite dev server by default).
    cors_origins: list[str] = ["http://localhost:5173", "http://127.0.0.1:5173"]
    # Start the job worker together with the app (tests turn this off).
    start_worker: bool = True
    # Blender executable for the blockout stage. Found automatically when unset.
    blender_path: Path | None = None

    @property
    def db_path(self) -> Path:
        return self.data_dir / "shortfilm.db"

    @property
    def projects_dir(self) -> Path:
        return self.data_dir / "projects"

    @property
    def secrets_path(self) -> Path:
        return self.data_dir / "secrets.json"


@lru_cache
def get_settings() -> Settings:
    return Settings()
