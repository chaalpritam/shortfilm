import time

import pytest
from fastapi.testclient import TestClient

from shortfilm.config import Settings
from shortfilm.main import create_app
from shortfilm.models import Job, JobStatus


@pytest.fixture
def worker_client(tmp_path):
    settings = Settings(data_dir=tmp_path / "data", start_worker=True, max_concurrent_jobs=1)
    with TestClient(create_app(settings)) as c:
        yield c


def wait_for(client, pid, job_id, statuses=("succeeded", "failed", "cancelled"), timeout=10):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = client.get(f"/api/projects/{pid}/jobs/{job_id}").json()
        if job["status"] in statuses:
            return job
        time.sleep(0.05)
    raise AssertionError(f"job stuck in {job['status']}")


def submit(client, pid, **params):
    res = client.post(
        f"/api/projects/{pid}/jobs", json={"kind": "demo.countdown", "params": params}
    )
    assert res.status_code == 201, res.text
    return res.json()


@pytest.fixture
def pid(worker_client):
    return worker_client.post("/api/projects", json={"name": "Jobs"}).json()["id"]


def test_demo_job_runs_and_creates_asset(worker_client, pid):
    job = submit(worker_client, pid, steps=3, delay_s=0.01, simulated_cost_usd=0.25)
    assert job["estimated_cost_usd"] == 0.25
    done = wait_for(worker_client, pid, job["id"])
    assert done["status"] == "succeeded", done
    assert done["progress"] == 1.0
    assert done["actual_cost_usd"] == 0.25

    asset = worker_client.get(f"/api/projects/{pid}/assets/{done['result']['asset_id']}").json()
    assert asset["asset"]["job_id"] == job["id"]
    file = worker_client.get(f"/api/projects/{pid}/assets/{asset['asset']['id']}/file")
    assert file.json() == {"steps": 3}


def test_failed_job_can_be_retried(worker_client, pid):
    job = submit(worker_client, pid, steps=1, delay_s=0, fail=True)
    done = wait_for(worker_client, pid, job["id"])
    assert done["status"] == "failed"
    assert "Demo failure" in done["error"]

    retry = worker_client.post(f"/api/projects/{pid}/jobs/{job['id']}/retry")
    assert retry.status_code == 201
    assert retry.json()["id"] != job["id"]


def test_cancel_running_and_queued(worker_client, pid):
    running = submit(worker_client, pid, steps=50, delay_s=0.1)
    queued = submit(worker_client, pid, steps=1, delay_s=0)  # waits: concurrency is 1
    wait_for(worker_client, pid, running["id"], statuses=("running",))

    worker_client.post(f"/api/projects/{pid}/jobs/{queued['id']}/cancel")
    worker_client.post(f"/api/projects/{pid}/jobs/{running['id']}/cancel")
    assert wait_for(worker_client, pid, running["id"])["status"] == "cancelled"
    assert wait_for(worker_client, pid, queued["id"])["status"] == "cancelled"
    # Cancelling again is a conflict.
    res = worker_client.post(f"/api/projects/{pid}/jobs/{running['id']}/cancel")
    assert res.status_code == 409


def test_unknown_kind_rejected(client):
    pid = client.post("/api/projects", json={"name": "X"}).json()["id"]
    res = client.post(f"/api/projects/{pid}/jobs", json={"kind": "nope"})
    assert res.status_code == 400


def test_project_with_active_job_cannot_be_deleted(client):
    # Worker is off in this fixture, so the job stays queued.
    pid = client.post("/api/projects", json={"name": "X"}).json()["id"]
    submit(client, pid, steps=1)
    assert client.delete(f"/api/projects/{pid}").status_code == 409


def test_running_jobs_fail_after_restart(tmp_path):
    from sqlmodel import Session

    settings = Settings(data_dir=tmp_path / "data", start_worker=False)
    app = create_app(settings)
    with TestClient(app) as c:
        pid = c.post("/api/projects", json={"name": "X"}).json()["id"]
    with Session(app.state.engine) as s:
        s.add(Job(id="stuck", project_id=pid, kind="demo.countdown", status=JobStatus.running))
        s.commit()

    restarted = create_app(Settings(data_dir=tmp_path / "data", start_worker=True))
    with TestClient(restarted) as c:
        job = c.get(f"/api/projects/{pid}/jobs/stuck").json()
        assert job["status"] == "failed"
        assert "restart" in job["error"]
