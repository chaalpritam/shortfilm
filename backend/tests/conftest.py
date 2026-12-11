import pytest
from fastapi.testclient import TestClient

from shortfilm.config import Settings
from shortfilm.main import create_app


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(data_dir=tmp_path / "data", start_worker=False)


@pytest.fixture
def client(settings):
    with TestClient(create_app(settings)) as c:
        yield c
