from shortfilm.breakdown.lint import lint_across_scenes, lint_scene
from shortfilm.breakdown.spec import ShotSpec
from shortfilm.models import Scene, Shot


def scene(elements=(), characters=("MAYA", "OWEN"), time="NIGHT"):
    return Scene(
        id="sc", project_id="p", index=0, heading="INT. DINER", time_of_day=time,
        elements=list(elements), characters=list(characters),
    )  # fmt: skip


def shots(*specs, scene_id="sc"):
    return [
        Shot(id=f"s{i}", scene_id=scene_id, index=i, spec=ShotSpec(**spec).model_dump())
        for i, spec in enumerate(specs)
    ]


def rules(issues):
    return [i.rule for i in issues]


def test_clean_scene_has_no_issues():
    el = [
        {"type": "dialogue", "character": "MAYA", "text": "Cold coffee."},
        {"type": "dialogue", "character": "OWEN", "text": "Good cup."},
    ]
    issues = lint_scene(
        scene(el),
        shots(
            {"size": "wide", "subjects": ["MAYA", "OWEN"], "duration_s": 3},
            {"size": "close", "subjects": ["MAYA"], "eyelines": [{"character": "MAYA", "looks": "right"}],
             "dialogue": [{"character": "MAYA", "line": "Cold coffee."}], "duration_s": 2},
            {"size": "close", "subjects": ["OWEN"], "eyelines": [{"character": "OWEN", "looks": "left"}],
             "dialogue": [{"character": "OWEN", "line": "Good cup."}], "duration_s": 2},
        ),
    )  # fmt: skip
    assert issues == []


def test_axis_eyeline_and_coverage_problems():
    el = [
        {"type": "dialogue", "character": "MAYA", "text": "Cold coffee."},
        {"type": "dialogue", "character": "OWEN", "text": "Good cup."},
        {"type": "dialogue", "character": "OWEN", "text": "A line nobody shot."},
    ]
    issues = lint_scene(
        scene(el),
        shots(
            {"size": "medium", "subjects": ["MAYA"], "eyelines": [{"character": "MAYA", "looks": "right"}],
             "dialogue": [{"character": "MAYA", "line": "Cold coffee."}]},
            {"size": "medium", "subjects": ["OWEN"], "camera_side": "B",
             "eyelines": [{"character": "OWEN", "looks": "right"}],
             "dialogue": [{"character": "OWEN", "line": "Good cup."}]},
            {"size": "medium", "subjects": ["OWEN"], "camera_side": "B"},
        ),
    )  # fmt: skip
    found = rules(issues)
    assert "axis.crossed" in found
    assert "eyeline.mismatch" in found
    assert "coverage.dialogue_missing" in found
    assert "coverage.no_closeups" in found
    assert "cut.jump" in found
    assert "coverage.no_establishing" in found


def test_neutral_shot_bridges_the_axis():
    issues = lint_scene(
        scene(),
        shots(
            {"size": "wide", "camera_side": "A"},
            {"size": "medium", "camera_side": "neutral", "camera_move": "truck"},
            {"size": "close", "camera_side": "B"},
        ),
    )
    assert "axis.crossed" not in rules(issues)


def test_timing_direction_wardrobe_and_invalid_spec():
    wardrobe = lambda w: {"wardrobe": [{"character": "MAYA", "wardrobe": w}]}
    sc = scene()
    bad = Shot(id="bad", scene_id="sc", index=3, spec={"size": "gigantic"})
    issues = lint_scene(
        sc,
        shots(
            {"size": "wide", "movement_direction": "left", "continuity": wardrobe("red apron")},
            {"size": "close", "movement_direction": "right", "duration_s": 1,
             "dialogue": [{"character": "MAYA", "line": "one two three four five six seven"}],
             "continuity": wardrobe("blue coat")},
            {"size": "medium", "subjects": ["STRANGER"], "duration_s": 30},
        ) + [bad],
    )  # fmt: skip
    found = rules(issues)
    for rule in (
        "direction.flip", "timing.dialogue_too_fast", "continuity.wardrobe_change",
        "timing.very_long", "continuity.unknown_subject", "spec.invalid",
    ):  # fmt: skip
        assert rule in found, rule


def test_wardrobe_across_continuous_cut():
    a = Scene(id="a", project_id="p", index=0, heading="INT. DINER", time_of_day="NIGHT")
    b = Scene(id="b", project_id="p", index=1, heading="EXT. LOT", time_of_day="CONTINUOUS")
    w = lambda x: {"continuity": {"wardrobe": [{"character": "MAYA", "wardrobe": x}]}}
    issues = lint_across_scenes(
        [a, b], {"a": shots(w("red apron"), scene_id="a"), "b": shots(w("raincoat"), scene_id="b")}
    )
    assert rules(issues) == ["continuity.wardrobe_across_cut"]


def test_api_lint_reorder_duplicate(client):
    pid = client.post("/api/projects", json={"name": "L"}).json()["id"]
    sc = client.post(f"/api/projects/{pid}/scenes", json={}).json()
    url = f"/api/projects/{pid}/scenes/{sc['id']}/shots"
    a = client.post(url, json={"spec": {"size": "wide"}}).json()
    b = client.post(url, json={"spec": {"size": "close"}}).json()

    dup = client.post(f"/api/projects/{pid}/shots/{a['id']}/duplicate").json()
    assert [s["id"] for s in client.get(url).json()] == [a["id"], dup["id"], b["id"]]
    res = client.post(f"{url}/reorder", json={"shot_ids": [b["id"], a["id"], dup["id"]]})
    assert [s["id"] for s in res.json()] == [b["id"], a["id"], dup["id"]]
    assert client.post(f"{url}/reorder", json={"shot_ids": [a["id"]]}).status_code == 400

    issues = client.get(f"/api/projects/{pid}/lint").json()
    assert "cut.jump" in [i["rule"] for i in issues]  # a and its duplicate are identical
