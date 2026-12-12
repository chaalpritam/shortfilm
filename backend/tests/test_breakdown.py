from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from shortfilm.breakdown.base import BreakdownRequest, scene_to_screenplay
from shortfilm.breakdown.rules import RulesBreakdownProvider
from shortfilm.breakdown.spec import Continuity, ShotSpec, WardrobeState, normalize_spec
from shortfilm.config import Settings
from shortfilm.main import create_app
from tests.test_jobs import wait_for

FIX = Path(__file__).parent / "fixtures"


@pytest.fixture
def wc(tmp_path):
    with TestClient(create_app(Settings(data_dir=tmp_path / "data", start_worker=True))) as c:
        yield c


def imported_project(c, name="night_shift.fountain"):
    pid = c.post("/api/projects", json={"name": "NS"}).json()["id"]
    c.post(
        f"/api/projects/{pid}/script",
        files={"file": (name, (FIX / name).read_bytes(), "text/plain")},
    )
    scenes = c.post(f"/api/projects/{pid}/script/import", json={}).json()
    return pid, scenes


def run(c, pid, **params):
    res = c.post(
        f"/api/projects/{pid}/jobs",
        json={"kind": "script.breakdown", "params": {"provider": "rules-breakdown", **params}},
    )
    assert res.status_code == 201, res.text
    done = wait_for(c, pid, res.json()["id"])
    assert done["status"] == "succeeded", done
    return done


def test_scene_to_screenplay_round_trip():
    text = scene_to_screenplay(
        "INT. DINER - NIGHT",
        [
            {"type": "action", "text": "Rain."},
            {"type": "dialogue", "character": "MAYA", "parenthetical": "(quiet)", "text": "Hi."},
        ],
    )
    assert text == "INT. DINER - NIGHT\n\nRain.\n\nMAYA\n(quiet)\nHi.\n"


def test_normalize_spec_clamps():
    spec = normalize_spec(
        ShotSpec(description="x", size="close", lens_mm=0, duration_s=500, subjects=[" maya "])
    )
    assert (spec.lens_mm, spec.duration_s, spec.subjects) == (85, 60.0, ["MAYA"])


def test_rules_dialogue_coverage_and_eyelines():
    req = BreakdownRequest(
        heading="INT. DINER - NIGHT",
        time_of_day="NIGHT",
        scene_index=0,
        scene_count=1,
        scene_text="",
        characters=["MAYA", "OWEN"],
        elements=[
            {"type": "action", "text": "Maya wipes the counter."},
            {"type": "dialogue", "character": "MAYA", "text": "You've been here an hour."},
            {"type": "dialogue", "character": "OWEN", "text": "It's a good cup."},
            {"type": "dialogue", "character": "MAYA", "text": "It's cold."},
        ],
    )
    shots = RulesBreakdownProvider().build(req).shots
    assert shots[0].size == "wide"
    assert shots[1].subjects == ["MAYA"] and shots[1].size == "medium"
    talk = [s for s in shots if s.dialogue]
    assert [s.dialogue[0].character for s in talk] == ["MAYA", "OWEN", "MAYA"]
    # Speakers look at each other: opposite screen directions, consistent per character.
    assert [s.eyelines[0].looks for s in talk] == ["right", "left", "right"]
    assert {s.camera_side for s in shots} == {"A"}
    assert all(s.continuity.time_of_day == "NIGHT" for s in shots)


def test_rules_carries_continuity():
    prev = Continuity(
        time_of_day="NIGHT",
        weather="rain",
        wardrobe=[WardrobeState(character="MAYA", wardrobe="diner uniform, red apron")],
    )
    req = BreakdownRequest(
        heading="EXT. LOT - CONTINUOUS",
        time_of_day="CONTINUOUS",
        scene_index=1,
        scene_count=2,
        scene_text="",
        characters=["MAYA"],
        elements=[{"type": "action", "text": "Maya steps out."}],
        previous_continuity=prev,
    )
    c = RulesBreakdownProvider().build(req).shots[0].continuity
    assert c.time_of_day == "NIGHT" and c.weather == "rain"
    assert c.wardrobe[0].wardrobe == "diner uniform, red apron"


def test_breakdown_job_end_to_end(wc):
    pid, scenes = imported_project(wc)
    done = run(wc, pid)
    assert [r.get("shots", 0) > 0 for r in done["result"]["scenes"]] == [True, True, True]

    shots = wc.get(f"/api/projects/{pid}/scenes/{scenes[0]['id']}/shots").json()
    assert shots[0]["spec"]["size"] == "wide"
    assert any(s["spec"]["dialogue"] for s in shots)
    assert sum(s["duration_s"] for s in shots) > 5

    # A shot list asset per scene, made from the script asset.
    lists = wc.get(f"/api/projects/{pid}/assets", params={"kind": "shot_list"}).json()
    assert len(lists) == 3
    detail = wc.get(f"/api/projects/{pid}/assets/{lists[0]['id']}").json()
    assert detail["inputs"][0]["kind"] == "script"

    # Second run without replace skips everything; with replace it redoes them.
    again = run(wc, pid)
    assert {r.get("skipped") for r in again["result"]["scenes"]} == {"already has shots"}
    redo = run(wc, pid, replace_shots=True, scene_ids=[scenes[1]["id"]])
    assert redo["result"]["scenes"] == [{"scene_id": scenes[1]["id"], "shots": 2}]


def test_breakdown_skips_locked_scene(wc):
    pid, scenes = imported_project(wc)
    wc.patch(f"/api/projects/{pid}/scenes/{scenes[0]['id']}", json={"locked": True})
    done = run(wc, pid)
    assert done["result"]["scenes"][0] == {"scene_id": scenes[0]["id"], "skipped": "locked"}
    assert wc.get(f"/api/projects/{pid}/scenes/{scenes[0]['id']}/shots").json() == []


def test_new_script_version_makes_shot_lists_stale(wc):
    pid, _ = imported_project(wc)
    run(wc, pid)
    wc.post(
        f"/api/projects/{pid}/script",
        files={"file": ("v2.fountain", (FIX / "night_shift.fountain").read_bytes(), "text/plain")},
    )
    lists = wc.get(f"/api/projects/{pid}/assets", params={"kind": "shot_list"}).json()
    assert all(a["stale"] for a in lists)


def test_rules_voice_over_plays_over_a_reaction():
    req = BreakdownRequest(
        heading="INT. DINER - NIGHT", scene_index=0, scene_count=1, scene_text="",
        characters=["MAYA", "OWEN", "MCCLANE"],
        elements=[
            {"type": "dialogue", "character": "MAYA", "text": "Hi."},
            {"type": "dialogue", "character": "OWEN", "text": "Hello."},
            {"type": "dialogue", "character": "MCCLANE", "extension": "V.O.", "text": "Don't open it."},
        ],
    )  # fmt: skip
    vo = RulesBreakdownProvider().build(req).shots[-1]
    assert vo.subjects == ["OWEN"]
    assert vo.dialogue[0].character == "MCCLANE"
    assert "(V.O.) is heard" in vo.description
