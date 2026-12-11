from sqlmodel import Session

from shortfilm.models import CostEntry


def add_spend(client, pid, amount, scene_id=None, provider="gemini"):
    engine = client.app.state.engine
    with Session(engine) as s:
        s.add(CostEntry(project_id=pid, scene_id=scene_id, provider=provider, amount_usd=amount))
        s.commit()


def job(client, pid, cost, **extra):
    return client.post(
        f"/api/projects/{pid}/jobs",
        json={"kind": "demo.countdown", "params": {"simulated_cost_usd": cost}, **extra},
    )


def test_project_budget_blocks_and_can_be_overridden(client):
    pid = client.post("/api/projects", json={"name": "B", "budget_usd": 10}).json()["id"]
    add_spend(client, pid, 6)

    assert job(client, pid, 3).status_code == 201  # 6 spent + 3 reserved
    res = job(client, pid, 2)  # 6 + 3 + 2 > 10
    assert res.status_code == 402
    assert res.json()["detail"]["scope"] == "project"
    assert res.json()["detail"]["reserved_usd"] == 3

    est = client.post(
        f"/api/projects/{pid}/jobs/estimate",
        json={"kind": "demo.countdown", "params": {"simulated_cost_usd": 2}},
    ).json()
    assert est["estimate_usd"] == 2 and est["over_budget"] is not None

    assert job(client, pid, 2, allow_over_budget=True).status_code == 201


def test_scene_budget(client):
    pid = client.post("/api/projects", json={"name": "B"}).json()["id"]
    scene = client.post(f"/api/projects/{pid}/scenes", json={"budget_usd": 1}).json()
    add_spend(client, pid, 0.8, scene_id=scene["id"])
    res = job(client, pid, 0.5, scene_id=scene["id"])
    assert res.status_code == 402
    assert res.json()["detail"]["scope"] == "scene"
    # Not tied to the scene → only the (unlimited) project budget applies.
    assert job(client, pid, 0.5).status_code == 201


def test_cost_summary(client):
    pid = client.post("/api/projects", json={"name": "B", "budget_usd": 20}).json()["id"]
    scene = client.post(f"/api/projects/{pid}/scenes", json={}).json()
    add_spend(client, pid, 1.5, scene_id=scene["id"], provider="gemini")
    add_spend(client, pid, 4.0, provider="seedance")
    job(client, pid, 2)

    summary = client.get(f"/api/projects/{pid}/costs").json()
    assert summary["spent_usd"] == 5.5
    assert summary["reserved_usd"] == 2
    assert summary["remaining_usd"] == 12.5
    assert summary["by_provider"] == {"gemini": 1.5, "seedance": 4.0}
    assert summary["by_scene"] == {scene["id"]: 1.5, "unassigned": 4.0}
