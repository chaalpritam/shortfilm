import pytest


@pytest.fixture
def shot_ctx(client):
    pid = client.post("/api/projects", json={"name": "Film"}).json()["id"]
    scene = client.post(f"/api/projects/{pid}/scenes", json={"heading": "INT. ROOM"}).json()
    shot = client.post(
        f"/api/projects/{pid}/scenes/{scene['id']}/shots", json={"spec": {"size": "wide"}}
    ).json()
    return pid, scene["id"], shot["id"]


def upload(client, pid, kind, *, shot_id=None, slot="main", inputs=(), content=b"x", name="a.png"):
    res = client.post(
        f"/api/projects/{pid}/assets/upload",
        data={
            "kind": kind,
            "slot": slot,
            "shot_id": shot_id or "",
            "inputs": ",".join(inputs),
        },
        files={"file": (name, content, "image/png")},
    )
    assert res.status_code == 201, res.text
    return res.json()


def get(client, pid, asset_id):
    return client.get(f"/api/projects/{pid}/assets/{asset_id}").json()["asset"]


def test_versions_and_active_switch(client, shot_ctx):
    pid, _, shot_id = shot_ctx
    v1 = upload(client, pid, "keyframe", shot_id=shot_id, content=b"one")
    v2 = upload(client, pid, "keyframe", shot_id=shot_id, content=b"two")
    assert (v1["version"], v2["version"]) == (1, 2)
    assert get(client, pid, v1["id"])["is_active"] is False
    assert v2["is_active"] is True

    client.post(f"/api/projects/{pid}/assets/{v1['id']}/activate")
    assert get(client, pid, v1["id"])["is_active"] is True
    assert get(client, pid, v2["id"])["is_active"] is False

    assert client.get(f"/api/projects/{pid}/assets/{v1['id']}/file").content == b"one"
    assert v2["path"].endswith("keyframe/main_v002.png")


def test_new_character_version_makes_downstream_stale(client, shot_ctx):
    pid, _, shot_id = shot_ctx
    char_v1 = upload(client, pid, "reference_character", slot="maya")
    key = upload(client, pid, "keyframe", shot_id=shot_id, inputs=[char_v1["id"]])
    take = upload(client, pid, "video_take", shot_id=shot_id, inputs=[key["id"]], name="t.mp4")
    assert get(client, pid, take["id"])["stale"] is False

    # New wardrobe → new reference version → keyframe and take are stale (transitively).
    upload(client, pid, "reference_character", slot="maya")
    assert get(client, pid, key["id"])["stale"] is True
    assert get(client, pid, take["id"])["stale"] is True

    stale = client.get(f"/api/projects/{pid}/assets", params={"stale_only": True}).json()
    assert {a["id"] for a in stale} == {key["id"], take["id"]}

    # Switching back to v1 makes them fresh again.
    client.post(f"/api/projects/{pid}/assets/{char_v1['id']}/activate")
    assert get(client, pid, take["id"])["stale"] is False


def test_shot_spec_change_makes_shot_assets_stale(client, shot_ctx):
    pid, _, shot_id = shot_ctx
    blockout = upload(client, pid, "blockout_video", shot_id=shot_id, name="b.mp4")
    client.patch(f"/api/projects/{pid}/shots/{shot_id}", json={"spec": {"size": "close"}})
    assert get(client, pid, blockout["id"])["stale"] is True


def test_cannot_delete_asset_with_dependents(client, shot_ctx):
    pid, _, shot_id = shot_ctx
    v1 = upload(client, pid, "keyframe", shot_id=shot_id)
    v2 = upload(client, pid, "keyframe", shot_id=shot_id)
    take = upload(client, pid, "video_take", shot_id=shot_id, inputs=[v2["id"]], name="t.mp4")
    assert client.delete(f"/api/projects/{pid}/assets/{v2['id']}").status_code == 409

    assert client.delete(f"/api/projects/{pid}/assets/{take['id']}").status_code == 204
    assert client.delete(f"/api/projects/{pid}/assets/{v2['id']}").status_code == 204
    # The remaining version becomes active again.
    assert get(client, pid, v1["id"])["is_active"] is True


def test_upload_rejects_foreign_input(client, shot_ctx):
    pid, _, _ = shot_ctx
    other = client.post("/api/projects", json={"name": "Other"}).json()["id"]
    foreign = upload(client, other, "look_frame")
    res = client.post(
        f"/api/projects/{pid}/assets/upload",
        data={"kind": "keyframe", "inputs": foreign["id"]},
        files={"file": ("a.png", b"x", "image/png")},
    )
    assert res.status_code == 400
