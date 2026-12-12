from pathlib import Path

FIX = Path(__file__).parent / "fixtures"


def upload(client, pid, name="night_shift.fountain"):
    return client.post(
        f"/api/projects/{pid}/script",
        files={"file": (name, (FIX / name).read_bytes(), "text/plain")},
    )


def test_upload_import_and_bible(client):
    pid = client.post("/api/projects", json={"name": "NS"}).json()["id"]
    assert client.get(f"/api/projects/{pid}/script").json() is None

    res = upload(client, pid)
    assert res.status_code == 201, res.text
    summary = res.json()["summary"]
    assert summary["scene_count"] == 3
    assert summary["characters"] == ["MAYA", "OWEN", "MCCLANE"]
    # Uploading alone does not create scenes.
    assert client.get(f"/api/projects/{pid}/scenes").json() == []

    scenes = client.post(f"/api/projects/{pid}/script/import", json={}).json()
    assert [s["heading"] for s in scenes][:2] == [
        "INT. ALL-NIGHT DINER - NIGHT",
        "EXT. DINER PARKING LOT - CONTINUOUS",
    ]
    assert scenes[0]["time_of_day"] == "NIGHT"
    assert scenes[0]["characters"] == ["MAYA", "OWEN", "MCCLANE"]
    assert scenes[0]["elements"][1]["character"] == "MAYA"

    bible = client.get(f"/api/projects/{pid}/bible").json()
    names = {(b["kind"], b["name"]) for b in bible}
    assert ("character", "MAYA") in names
    assert ("location", "ALL-NIGHT DINER") in names

    # Re-import without replace is refused; with replace it works.
    assert client.post(f"/api/projects/{pid}/script/import", json={}).status_code == 409
    upload(client, pid, "night_shift.fdx")
    again = client.post(f"/api/projects/{pid}/script/import", json={"replace": True})
    assert again.status_code == 200 and len(again.json()) == 2
    # Bible entries are kept, not duplicated.
    assert len(client.get(f"/api/projects/{pid}/bible").json()) == len(bible)

    # Project deletion copes with scenes pointing at the script asset.
    assert client.delete(f"/api/projects/{pid}").status_code == 204


def test_replace_refused_when_scene_locked(client):
    pid = client.post("/api/projects", json={"name": "NS"}).json()["id"]
    upload(client, pid)
    scenes = client.post(f"/api/projects/{pid}/script/import", json={}).json()
    client.patch(f"/api/projects/{pid}/scenes/{scenes[0]['id']}", json={"locked": True})
    res = client.post(f"/api/projects/{pid}/script/import", json={"replace": True})
    assert res.status_code == 409 and "locked" in res.json()["detail"]


def test_bad_script_rejected(client):
    pid = client.post("/api/projects", json={"name": "NS"}).json()["id"]
    res = client.post(
        f"/api/projects/{pid}/script", files={"file": ("notes.docx", b"PK\x03\x04", "x")}
    )
    assert res.status_code == 400


def test_bible_crud(client):
    pid = client.post("/api/projects", json={"name": "NS"}).json()["id"]
    url = f"/api/projects/{pid}/bible"
    e = client.post(url, json={"kind": "prop", "name": "Folded napkin"}).json()
    assert client.post(url, json={"kind": "prop", "name": "Folded napkin"}).status_code == 409
    res = client.patch(f"{url}/{e['id']}", json={"attributes": {"color": "white"}})
    assert res.json()["attributes"] == {"color": "white"}
    assert client.delete(f"{url}/{e['id']}").status_code == 204
    assert client.get(url).json() == []
