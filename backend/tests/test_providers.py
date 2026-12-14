import json
import shutil
import stat

import pytest

from shortfilm.providers.jobs import frame_size
from tests.test_jobs import wait_for

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")


def test_frame_size():
    assert frame_size("16:9", "draft") == (1280, 720)
    assert frame_size("16:9", "final") == (1920, 1080)
    assert frame_size("2.39:1", "final") == (1920, 804)
    assert frame_size("9:16", "draft") == (720, 1280)
    assert frame_size("nonsense", "draft") == (1280, 720)


def test_settings_lists_catalog_and_secrets(client):
    view = client.get("/api/settings").json()
    ids = {p["id"]: p for p in view["providers"]}
    assert ids["mock-image"]["implemented"] is True
    assert ids["nano-banana"]["implemented"] is True
    assert ids["runway"]["implemented"] is False
    assert ids["manual"]["upload_only"] is True
    names = {s["name"] for s in view["secrets"]}
    assert {"FAL_KEY", "ANTHROPIC_API_KEY"} <= names


def test_secrets_are_stored_privately_and_never_returned(client, settings, monkeypatch):
    monkeypatch.delenv("FAL_KEY", raising=False)
    assert client.put("/api/settings/secrets/FAL_KEY", json={"value": "abc"}).status_code == 204
    assert client.put("/api/settings/secrets/NOT_A_KEY", json={"value": "x"}).status_code == 404

    body = client.get("/api/settings").text
    assert "abc" not in body
    status = {s["name"]: s for s in json.loads(body)["secrets"]}["FAL_KEY"]
    assert status == {**status, "configured": True, "source": "app"}

    mode = stat.S_IMODE(settings.secrets_path.stat().st_mode)
    assert mode == 0o600

    client.delete("/api/settings/secrets/FAL_KEY")
    monkeypatch.setenv("FAL_KEY", "from-env")
    status = {s["name"]: s for s in client.get("/api/settings").json()["secrets"]}
    assert status["FAL_KEY"]["source"] == "env"


def test_stage_defaults_validation(client):
    ok = client.put("/api/settings/stage-defaults", json={"keyframes": "mock-image"})
    assert ok.json() == {"keyframes": "mock-image"}
    bad_stage = client.put("/api/settings/stage-defaults", json={"video": "mock-image"})
    assert bad_stage.status_code == 400
    unknown = client.put("/api/settings/stage-defaults", json={"video": "nope"})
    assert unknown.status_code == 400


def test_submit_rejects_unrunnable_providers(client, monkeypatch):
    pid = client.post("/api/projects", json={"name": "P"}).json()["id"]

    def submit(provider):
        return client.post(
            f"/api/projects/{pid}/jobs",
            json={"kind": "image.generate", "params": {"prompt": "x", "provider": provider}},
        )

    monkeypatch.delenv("FAL_KEY", raising=False)
    assert "not built yet" in submit("midjourney").json()["detail"]
    assert "needs API key(s): FAL_KEY" in submit("nano-banana").json()["detail"]
    assert "upload-only" in submit("manual").json()["detail"]
    assert "does not handle" in submit("mock-video").json()["detail"]
    # No provider given → resolves to the first runnable one for the stage.
    res = submit(None)
    assert res.status_code == 201
    assert res.json()["params"]["provider"] == "mock-image"


def test_shot_override_beats_project_override(client):
    pid = client.post("/api/projects", json={"name": "P"}).json()["id"]
    res = client.patch(
        f"/api/projects/{pid}", json={"provider_overrides": {"keyframes": "midjourney"}}
    )
    assert res.status_code == 200
    scene = client.post(f"/api/projects/{pid}/scenes", json={}).json()
    shot = client.post(f"/api/projects/{pid}/scenes/{scene['id']}/shots", json={}).json()

    def submit(**extra):
        return client.post(
            f"/api/projects/{pid}/jobs",
            json={"kind": "image.generate", "params": {"prompt": "x"}, **extra},
        )

    # Project prefers a model with no adapter.
    assert submit(shot_id=shot["id"]).status_code == 400
    client.patch(
        f"/api/projects/{pid}/shots/{shot['id']}",
        json={"provider_overrides": {"keyframes": "mock-image"}},
    )
    assert submit(shot_id=shot["id"]).json()["params"]["provider"] == "mock-image"


@needs_ffmpeg
def test_mock_keyframes_then_video_take(tmp_path):
    from fastapi.testclient import TestClient

    from shortfilm.config import Settings
    from shortfilm.main import create_app

    app = create_app(Settings(data_dir=tmp_path / "data", start_worker=True))
    with TestClient(app) as c:
        pid = c.post("/api/projects", json={"name": "P"}).json()["id"]
        scene = c.post(f"/api/projects/{pid}/scenes", json={}).json()
        shot = c.post(
            f"/api/projects/{pid}/scenes/{scene['id']}/shots", json={"duration_s": 1}
        ).json()

        job = c.post(
            f"/api/projects/{pid}/jobs",
            json={
                "kind": "image.generate",
                "shot_id": shot["id"],
                "params": {"prompt": "rainy street", "count": 2, "seed": 7, "slot": "first"},
            },
        ).json()
        done = wait_for(c, pid, job["id"], timeout=30)
        assert done["status"] == "succeeded", done
        first, second = done["result"]["asset_ids"]
        a1 = c.get(f"/api/projects/{pid}/assets/{first}").json()["asset"]
        a2 = c.get(f"/api/projects/{pid}/assets/{second}").json()["asset"]
        # First variant of a new slot becomes active; the other waits for the user.
        assert (a1["is_active"], a2["is_active"]) == (True, False)
        assert (a1["seed"], a2["seed"]) == (7, 8)
        assert c.get(f"/api/projects/{pid}/assets/{first}/file").content[:4] == b"\x89PNG"

        job = c.post(
            f"/api/projects/{pid}/jobs",
            json={
                "kind": "video.generate",
                "shot_id": shot["id"],
                "params": {"prompt": "slow push in", "first_frame_asset_id": first},
            },
        ).json()
        done = wait_for(c, pid, job["id"], timeout=60)
        assert done["status"] == "succeeded", done
        take_id = done["result"]["asset_ids"][0]
        detail = c.get(f"/api/projects/{pid}/assets/{take_id}").json()
        assert [i["id"] for i in detail["inputs"]] == [first]
        assert detail["asset"]["mime_type"] == "video/mp4"
