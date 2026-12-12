"""Blockout jobs end to end. Rendering tests need Blender and are skipped without it."""

import json
from pathlib import Path

import pytest

from shortfilm.blockout import runner
from tests.test_breakdown import imported_project, run, wc  # noqa: F401  (fixture)
from tests.test_jobs import wait_for

needs_blender = pytest.mark.skipif(runner.find_blender() is None, reason="Blender not installed")


def first_scene_shots(c, pid):
    scene = c.get(f"/api/projects/{pid}/scenes").json()[0]
    shots = c.get(f"/api/projects/{pid}/scenes/{scene['id']}/shots").json()
    return scene, shots


def submit(c, pid, kind, **body):
    res = c.post(f"/api/projects/{pid}/jobs", json={"kind": kind, **body})
    assert res.status_code == 201, res.text
    done = wait_for(c, pid, res.json()["id"], timeout=240)
    assert done["status"] == "succeeded", done
    return done


def assets(c, pid, **filters):
    rows = c.get(f"/api/projects/{pid}/assets").json()
    return [a for a in rows if all(a.get(k) == v for k, v in filters.items())]


def test_blender_status_and_missing_blender(wc, monkeypatch):  # noqa: F811
    status = wc.get("/api/settings/blender").json()
    assert status["found"] == (runner.find_blender() is not None)
    monkeypatch.setattr(runner, "find_blender", lambda: None)
    monkeypatch.setattr("shortfilm.blockout.provider.find_blender", lambda: None)
    pid, _ = imported_project(wc)
    res = wc.post(f"/api/projects/{pid}/jobs", json={"kind": "blockout.render", "params": {}})
    assert res.status_code == 400
    assert "Blender not found" in res.json()["detail"]
    blender = next(p for p in wc.get("/api/settings").json()["providers"] if p["id"] == "blender")
    assert blender["problem"]


def test_layout_endpoint(wc):  # noqa: F811
    pid, _ = imported_project(wc)
    run(wc, pid)
    _, shots = first_scene_shots(wc, pid)
    layout = wc.get(f"/api/projects/{pid}/shots/{shots[1]['id']}/blockout/layout").json()
    assert layout["set_name"] == "diner"
    assert {a["name"] for a in layout["actors"]} == {"MAYA", "OWEN"}
    assert layout["notes"][0].startswith("medium wide")


@needs_blender
def test_render_edit_rerender_and_animatic(wc, tmp_path):  # noqa: F811
    pid, _ = imported_project(wc)
    run(wc, pid)
    scene, shots = first_scene_shots(wc, pid)
    shot = shots[2]
    # Keep the render short.
    wc.patch(f"/api/projects/{pid}/shots/{shot['id']}", json={"duration_s": 1.0,
             "spec": {**shot["spec"], "duration_s": 1.0}})  # fmt: skip

    done = submit(wc, pid, "blockout.render", shot_id=shot["id"], params={})
    assert done["result"]["rendered"] == 1
    mine = assets(wc, pid, shot_id=shot["id"])
    kinds = {(a["kind"], a["slot"]) for a in mine}
    assert {("blockout_scene", "main"), ("blockout_video", "main"), ("control_pass", "depth"),
            ("control_pass", "normal"), ("control_pass", "mask"), ("control_pass", "edges"),
            ("control_pass", "pose"), ("control_pass", "pose_keypoints")} <= kinds  # fmt: skip
    data = Path(wc.app.state.settings.data_dir)
    beauty = next(a for a in mine if a["kind"] == "blockout_video")
    assert (data / "projects" / pid / beauty["path"]).stat().st_size > 1000
    keypoints = next(a for a in mine if a["slot"] == "pose_keypoints")
    pose = json.loads((data / "projects" / pid / keypoints["path"]).read_text())
    assert pose["format"] == "openpose-coco18" and len(pose["frames"]) == 24
    mask = next(a for a in mine if a["slot"] == "mask")
    assert mask["meta"]["colors"]["MAYA"] == [1.0, 0.0, 0.0]

    # Open in Blender: a new .blend version becomes active and the passes go stale.
    opened: list[Path] = []
    wc.app.state.launch_blender = opened.append
    res = wc.post(f"/api/projects/{pid}/shots/{shot['id']}/blockout/open")
    assert res.status_code == 201, res.text
    assert opened and opened[0].suffix == ".blend"
    assert res.json()["version"] == 2 and res.json()["meta"]["edited_in_blender"]
    assert all(a["stale"] for a in assets(wc, pid, shot_id=shot["id"], kind="control_pass",
                                          is_active=True))  # fmt: skip

    submit(wc, pid, "blockout.rerender", shot_id=shot["id"], params={"passes": ["beauty", "depth"]})
    fresh = assets(wc, pid, shot_id=shot["id"], is_active=True)
    assert not next(a for a in fresh if a["kind"] == "blockout_video")["stale"]
    assert not next(a for a in fresh if a["slot"] == "depth")["stale"]

    # Editing the shot makes its blockout stale.
    wc.patch(f"/api/projects/{pid}/shots/{shot['id']}", json={"spec": {**shot["spec"],
             "duration_s": 1.0, "lens_mm": 40}})  # fmt: skip
    video = next(a for a in assets(wc, pid, shot_id=shot["id"], is_active=True)
                 if a["kind"] == "blockout_video")  # fmt: skip
    assert video["stale"]

    # The animatic cuts every shot of the scene, slating the ones not rendered yet.
    done = submit(wc, pid, "blockout.animatic", scene_id=scene["id"], params={})
    assert done["result"]["missing"] == len(shots) - 1
    animatic = assets(wc, pid, kind="animatic")[0]
    assert animatic["slot"] == "blockout" and animatic["scene_id"] == scene["id"]
