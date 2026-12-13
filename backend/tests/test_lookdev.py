"""Phase 3: look bible, prompt packs, kits and keyframes."""

from shortfilm.lookdev.job import MOVING
from shortfilm.lookdev.look import Look
from shortfilm.lookdev.prompts import mj_aspect
from tests.test_blockout_job import assets, first_scene_shots, needs_blender, submit
from tests.test_breakdown import imported_project, run, wc  # noqa: F401  (fixture)

LOOK = {
    "style": "grounded neo-noir",
    "palette": ["#E07a2f", "1d3b4a"],
    "palette_notes": "sodium orange against teal shadows",
    "film_stock": "Kodak Vision3 500T",
    "avoid": "cartoon, 3d render",
}


def pack(c, pid, **target):
    res = c.post(f"/api/projects/{pid}/prompt-pack", json=target)
    assert res.status_code == 200, res.text
    return res.json()


def bible(c, pid, kind, name):
    return next(
        e
        for e in c.get(f"/api/projects/{pid}/bible").json()
        if e["kind"] == kind and e["name"] == name
    )


def test_look_phrase_and_aspect():
    look = Look.model_validate(LOOK)
    assert look.palette == ["#e07a2f", "#1d3b4a"]
    assert (
        look.phrase()
        == "grounded neo-noir, sodium orange against teal shadows, shot on Kodak Vision3 500T"
    )
    assert Look().is_empty() and Look().phrase() == ""
    assert mj_aspect("16:9") == "16:9"
    assert mj_aspect("2.39:1") == "43:18"
    assert mj_aspect("nonsense") == "16:9"


def test_look_is_validated(wc):  # noqa: F811
    pid, _ = imported_project(wc)
    bad = wc.patch(f"/api/projects/{pid}", json={"look": {"palette": ["orange"]}})
    assert bad.status_code == 400 and "hex colour" in bad.text
    ok = wc.patch(f"/api/projects/{pid}", json={"look": LOOK}).json()
    assert ok["look"]["palette"] == ["#e07a2f", "#1d3b4a"] and ok["look"]["grain"] == ""


def test_prompt_packs(wc):  # noqa: F811
    pid, _ = imported_project(wc)
    run(wc, pid)
    empty = pack(wc, pid, target="look", index=0)
    assert empty["kind"] == "look_frame" and empty["slot"] == "frame-1"
    assert any("look" in h for h in empty["hints"])
    wc.patch(f"/api/projects/{pid}", json={"look": LOOK})

    maya = bible(wc, pid, "character", "MAYA")
    sheet = pack(wc, pid, target="character", entry_id=maya["id"], view="sheet")
    assert sheet["slot"] == "MAYA:sheet" and sheet["kind"] == "reference_character"
    assert sheet["prompt"].startswith("Character turnaround reference sheet of Maya")
    assert "Kodak Vision3 500T" in sheet["prompt"]
    assert sheet["negative"].startswith("cartoon, 3d render, text")
    assert sheet["midjourney"].endswith(f"--ar 16:9 --style raw --no {sheet['negative']}")

    diner = bible(wc, pid, "location", "ALL-NIGHT DINER")
    est = pack(wc, pid, target="location", entry_id=diner["id"], view="establishing")
    assert est["prompt"].startswith("Empty interior: All-Night Diner")
    assert "night light" in est["prompt"] and est["negative"].endswith("people")

    _, shots = first_scene_shots(wc, pid)
    key = pack(wc, pid, target="keyframe", shot_id=shots[2]["id"])
    assert key["kind"] == "keyframe" and key["slot"] == "first" and key["shot_id"] == shots[2]["id"]
    assert key["prompt"].startswith(
        "Cinematic film still, over-the-shoulder shot, eye level, 50mm lens."
    )
    assert "Maya speaks over Owen's shoulder." in key["prompt"]
    assert "Setting: INT. ALL-NIGHT DINER - NIGHT" in key["prompt"]
    assert "Style: grounded neo-noir" in key["prompt"]
    assert any("blockout" in h for h in key["hints"])
    assert any("Maya" in h for h in key["hints"])  # no reference sheet yet

    assert (
        wc.post(
            f"/api/projects/{pid}/prompt-pack", json={"target": "character", "entry_id": "nope"}
        ).status_code
        == 404
    )
    assert wc.post(f"/api/projects/{pid}/prompt-pack",
                   json={"target": "keyframe", "shot_id": shots[0]["id"], "frame": "middle"}).status_code == 400  # fmt: skip


def test_kits_keyframes_and_hero(wc):  # noqa: F811
    pid, _ = imported_project(wc)
    run(wc, pid)
    wc.patch(f"/api/projects/{pid}", json={"look": LOOK})
    done = submit(
        wc, pid, "lookdev.generate", params={"provider": "mock-image", "kit": "all", "variants": 2}
    )
    characters = [
        e for e in wc.get(f"/api/projects/{pid}/bible").json() if e["kind"] == "character"
    ]
    locations = [e for e in wc.get(f"/api/projects/{pid}/bible").json() if e["kind"] == "location"]
    expected = 3 + 2 * len(characters) + 2 * len(locations)
    assert done["result"]["images"] == 2 * expected

    sheets = assets(wc, pid, kind="reference_character", slot="MAYA:sheet")
    assert len(sheets) == 2 and sum(a["is_active"] for a in sheets) == 1
    face = next(
        a for a in assets(wc, pid, kind="reference_character", slot="MAYA:face") if a["is_active"]
    )
    assert {r["role"] for r in face["meta"]["refs"]} == {"character", "style"}

    scene, shots = first_scene_shots(wc, pid)
    key = pack(wc, pid, target="keyframe", shot_id=shots[2]["id"])
    roles = [(r["role"], r["label"]) for r in key["refs"]]
    assert ("character", "Maya sheet") in roles and ("character", "Owen face") in roles
    assert ("location", "All-Night Diner establishing") in roles
    assert roles[-1][0] == "style"
    assert not any("reference sheet" in h for h in key["hints"])

    done = submit(
        wc,
        pid,
        "keyframes.generate",
        scene_id=scene["id"],
        params={"provider": "mock-image", "variants": 2},
    )
    expected_slots = {(s["id"], "first") for s in shots} | {
        (s["id"], "last") for s in shots if s["spec"]["camera_move"] in MOVING
    }
    keys = assets(wc, pid, kind="keyframe")
    assert {(k["shot_id"], k["slot"]) for k in keys} == expected_slots
    assert done["result"]["images"] == len(keys) == 2 * len(expected_slots)

    # Pick the second variant as the hero.
    mine = sorted((k for k in keys if k["shot_id"] == shots[2]["id"]), key=lambda k: k["version"])
    assert mine[0]["is_active"] and not mine[1]["is_active"]
    wc.post(f"/api/projects/{pid}/assets/{mine[1]['id']}/activate")
    mine = sorted(
        assets(wc, pid, kind="keyframe", shot_id=shots[2]["id"]), key=lambda k: k["version"]
    )
    assert [k["is_active"] for k in mine] == [False, True]

    # Nothing changed, so a second pass makes nothing; the sheet changing makes keyframes stale.
    again = submit(
        wc, pid, "keyframes.generate", scene_id=scene["id"], params={"provider": "mock-image"}
    )
    assert again["result"]["images"] == 0
    other = next(a for a in sheets if not a["is_active"])
    wc.post(f"/api/projects/{pid}/assets/{other['id']}/activate")
    stale = assets(wc, pid, kind="keyframe", shot_id=shots[2]["id"])
    assert all(k["stale"] for k in stale)


def test_midjourney_by_hand(wc):  # noqa: F811
    """Copy the pack's prompt into Midjourney, upload the result with the pack's details."""
    pid, _ = imported_project(wc)
    run(wc, pid)
    _, shots = first_scene_shots(wc, pid)
    key = pack(wc, pid, target="keyframe", shot_id=shots[1]["id"])
    png = b"\x89PNG\r\n\x1a\n" + b"\0" * 64
    res = wc.post(
        f"/api/projects/{pid}/assets/upload",
        data={"kind": key["kind"], "slot": key["slot"], "scene_id": key["scene_id"],
              "shot_id": key["shot_id"], "prompt": key["midjourney"], "provider": "midjourney",
              "inputs": ",".join(r["asset_id"] for r in key["refs"])},
        files={"file": ("mj.png", png, "image/png")},
    )  # fmt: skip
    assert res.status_code == 201, res.text
    up = res.json()
    assert up["provider"] == "midjourney" and up["is_active"] and up["slot"] == "first"
    assert "--ar 16:9" in up["prompt"]


@needs_blender
def test_blockout_frame_is_the_composition(wc):  # noqa: F811
    pid, _ = imported_project(wc)
    run(wc, pid)
    _, shots = first_scene_shots(wc, pid)
    shot = shots[2]
    wc.patch(f"/api/projects/{pid}/shots/{shot['id']}", json={"duration_s": 1.0,
             "spec": {**shot["spec"], "duration_s": 1.0}})  # fmt: skip
    submit(wc, pid, "blockout.render", shot_id=shot["id"], params={"passes": ["beauty"]})
    key = pack(wc, pid, target="keyframe", shot_id=shot["id"])
    comp = key["refs"][0]
    assert comp["role"] == "composition" and comp["mime_type"] == "image/png"
    assert "Staging: " in key["prompt"] and "Maya frame" in key["prompt"]
    assert "Maya frame centre, standing" in key["prompt"]
    assert not any("blockout" in h for h in key["hints"])
    # The same still is reused until the blockout is re-rendered.
    assert (
        pack(wc, pid, target="keyframe", shot_id=shot["id"])["refs"][0]["asset_id"]
        == comp["asset_id"]
    )

    submit(
        wc,
        pid,
        "keyframes.generate",
        shot_id=shot["id"],
        params={"provider": "mock-image", "variants": 1},
    )
    submit(wc, pid, "blockout.render", shot_id=shot["id"], params={"passes": ["beauty"]})
    assert (
        pack(wc, pid, target="keyframe", shot_id=shot["id"])["refs"][0]["asset_id"]
        != comp["asset_id"]
    )
    assert all(k["stale"] for k in assets(wc, pid, kind="keyframe", shot_id=shot["id"]))
