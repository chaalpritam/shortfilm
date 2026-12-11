def make_project(client, **kw):
    res = client.post("/api/projects", json={"name": "Test Film", **kw})
    assert res.status_code == 201, res.text
    return res.json()


def test_project_crud_creates_folders(client, settings):
    project = make_project(client, budget_usd=50)
    root = settings.projects_dir / project["id"]
    assert (root / "bible" / "characters").is_dir()
    assert (root / "scenes").is_dir()

    assert [p["id"] for p in client.get("/api/projects").json()] == [project["id"]]

    res = client.patch(f"/api/projects/{project['id']}", json={"quality_mode": "final"})
    assert res.json()["quality_mode"] == "final"
    assert res.json()["budget_usd"] == 50

    assert client.delete(f"/api/projects/{project['id']}").status_code == 204
    assert client.get(f"/api/projects/{project['id']}").status_code == 404
    assert not root.exists()


def test_scenes_and_shots_are_ordered(client):
    pid = make_project(client)["id"]
    s1 = client.post(f"/api/projects/{pid}/scenes", json={"heading": "INT. KITCHEN - NIGHT"}).json()
    s2 = client.post(f"/api/projects/{pid}/scenes", json={"heading": "EXT. ROAD - DAY"}).json()
    assert (s1["index"], s2["index"]) == (0, 1)

    url = f"/api/projects/{pid}/scenes/{s1['id']}/shots"
    a = client.post(url, json={"spec": {"size": "wide", "lens_mm": 24}}).json()
    b = client.post(url, json={"spec": {"size": "close"}, "duration_s": 2.5}).json()
    assert [s["id"] for s in client.get(url).json()] == [a["id"], b["id"]]

    res = client.patch(f"/api/projects/{pid}/shots/{b['id']}", json={"spec": {"size": "medium"}})
    assert res.json()["spec"] == {"size": "medium"}


def test_locked_scene_rejects_edits(client):
    pid = make_project(client)["id"]
    scene = client.post(f"/api/projects/{pid}/scenes", json={}).json()
    shots_url = f"/api/projects/{pid}/scenes/{scene['id']}/shots"
    shot = client.post(shots_url, json={}).json()

    client.patch(f"/api/projects/{pid}/scenes/{scene['id']}", json={"locked": True})
    assert client.post(shots_url, json={}).status_code == 409
    assert client.patch(f"/api/projects/{pid}/shots/{shot['id']}", json={}).status_code == 409

    unlock = client.patch(f"/api/projects/{pid}/scenes/{scene['id']}", json={"locked": False})
    assert unlock.status_code == 200


def test_scene_from_other_project_is_404(client):
    p1 = make_project(client)["id"]
    p2 = make_project(client)["id"]
    scene = client.post(f"/api/projects/{p1}/scenes", json={}).json()
    assert client.get(f"/api/projects/{p2}/scenes/{scene['id']}/shots").status_code == 404
