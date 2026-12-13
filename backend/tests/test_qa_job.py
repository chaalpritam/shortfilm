"""Phase 3.5: reviews and refining, end to end with stand-in models."""

import io

import pytest
from sqlmodel import Session

from shortfilm.assets import create_asset
from shortfilm.models import AssetKind, Stage
from shortfilm.providers import registry
from shortfilm.providers.base import GeneratedFile, ImageProvider, ProviderInfo, ProviderType
from shortfilm.providers.mock import run_ffmpeg
from shortfilm.qa import measure
from shortfilm.qa.critic import Critic, CriticDeclined, CriticResult
from shortfilm.qa.report import check
from tests.test_blockout_job import assets, first_scene_shots, needs_blender, submit
from tests.test_breakdown import imported_project, run, wc  # noqa: F401  (fixture)
from tests.test_qa_measure import COLORS, frame, mask


class Painter(ImageProvider):
    """Paints two people; wrong until the prompt carries a correction."""

    info = ProviderInfo(id="painter", name="Painter", type=ProviderType.image,
                        stages=[Stage.keyframes])  # fmt: skip

    def __init__(self, learns=True):
        self.prompts, self.learns = [], learns

    def estimate(self, req):
        return 0.05 * req.count

    async def generate(self, req, ctx, secrets):
        self.prompts.append(req.prompt)
        out = []
        for i in range(req.count):
            path = ctx.workdir / f"p{len(self.prompts)}_{i}.png"
            frame().save(path)
            out.append(GeneratedFile(path=path, mime_type="image/png", cost_usd=0.05))
        return out


class Judge(Critic):
    """Fails faces until it has been shown a corrected picture."""

    info = ProviderInfo(id="judge", name="Judge", type=ProviderType.vision, stages=[Stage.qa])

    def __init__(self, painter=None, declines=False):
        self.painter, self.declines, self.seen = painter, declines, []

    def estimate(self, req):
        return 0.02

    async def review(self, req, ctx, secrets):
        self.seen.append(req)
        if self.declines:
            raise CriticDeclined("Declined", 0.01)
        p = self.painter
        good = p and p.learns and p.prompts and "Must show: Maya in her twenties" in p.prompts[-1]
        people = measure.silhouettes(mask(), COLORS)
        return CriticResult(
            checks=[check("identity", 90, "critic") if good
                    else check("identity", 30, "critic", "Too old.", "Maya in her twenties")],
            summary="Fine." if good else "Maya looks too old.", cost_usd=0.02, located=True,
            boxes={n: measure.box_of(s) for n, s in people.items()},
        )  # fmt: skip


@pytest.fixture
def film(wc, monkeypatch):  # noqa: F811
    pid, _ = imported_project(wc)
    run(wc, pid)
    scene, shots = first_scene_shots(wc, pid)
    painter = Painter()
    judge = Judge(painter)
    monkeypatch.setitem(registry._ADAPTERS, "painter", painter)
    monkeypatch.setitem(registry._ADAPTERS, "judge", judge)
    return wc, pid, scene, shots[2], painter, judge


def upload(c, pid, shot, img, slot="first"):
    buf = io.BytesIO()
    img.save(buf, "PNG")
    res = c.post(
        f"/api/projects/{pid}/assets/upload",
        data={"kind": "keyframe", "slot": slot, "shot_id": shot["id"], "provider": "midjourney"},
        files={"file": ("mj.png", buf.getvalue(), "image/png")},
    )
    assert res.status_code == 201, res.text
    return res.json()


def add_mask(c, pid, shot, tmp_path):
    """The blockout's mask pass, without needing Blender."""
    png, clip = tmp_path / "m.png", tmp_path / "mask.mp4"
    mask().save(png)
    import asyncio

    asyncio.run(run_ffmpeg("-loop", "1", "-i", str(png), "-t", "1", "-r", "24", "-crf", "12",
                           "-pix_fmt", "yuv420p", str(clip)))  # fmt: skip
    with Session(c.app.state.engine) as s:
        return create_asset(s, c.app.state.storage, project_id=pid, kind=AssetKind.control_pass,
                            slot="mask", shot_id=shot["id"], source_file=clip,
                            meta={"colors": COLORS}).id  # fmt: skip


def reports(c, pid):
    return {r["report"]["asset_id"]: r for r in c.get(f"/api/projects/{pid}/qa").json()}


def test_free_review_of_uploads(film, tmp_path):
    c, pid, _scene, shot, *_ = film
    add_mask(c, pid, shot, tmp_path)
    good = upload(c, pid, shot, frame())
    moved = upload(c, pid, shot, frame(maya=640, owen=1180))
    done = submit(c, pid, "qa.review", shot_id=shot["id"])
    assert done["params"]["provider"] == "measured" and done["actual_cost_usd"] == 0
    assert done["result"] == {"reviewed": 2, "pass": 1, "warn": 1, "fail": 0}
    rows = reports(c, pid)
    assert rows[good["id"]]["verdict"] == "pass" and rows[good["id"]]["corrections"] == []
    bad = rows[moved["id"]]
    assert "Maya frame left" in bad["corrections"][0]
    # The corrections go straight into a Midjourney prompt.
    pack = c.post(f"/api/projects/{pid}/prompt-pack", json={
        "target": "keyframe", "shot_id": shot["id"], "corrections": bad["corrections"]}).json()  # fmt: skip
    assert (
        "Must show: Placement as in the composition reference: Maya frame left"
        in pack["midjourney"]
    )

    # Nothing new, so nothing is checked again; editing the shot puts reviews out of date.
    assert submit(c, pid, "qa.review", shot_id=shot["id"])["result"] == {"reviewed": 0}
    c.patch(f"/api/projects/{pid}/shots/{shot['id']}", json={"duration_s": 7.0})
    assert all(r["outdated"] for r in reports(c, pid).values())


def test_critic_review_cost_and_decisions(film, tmp_path):
    c, pid, scene, shot, _, judge = film
    add_mask(c, pid, shot, tmp_path)
    key = upload(c, pid, shot, frame())
    body = {"kind": "qa.review", "scene_id": scene["id"], "params": {"provider": "judge"}}
    price = c.post(f"/api/projects/{pid}/jobs/estimate", json=body).json()
    assert price["estimate_usd"] == pytest.approx(0.02)
    done = submit(c, pid, **body)
    assert done["actual_cost_usd"] == pytest.approx(0.02)
    assert judge.seen[0].expected == ["MAYA", "OWEN"]
    row = reports(c, pid)[key["id"]]
    assert row["verdict"] == "fail" and row["report"]["summary"] == "Maya looks too old."
    assert {x["name"]: x["source"] for x in row["report"]["checks"]} == {
        "technical": "measured", "composition": "measured", "identity": "critic",
    }  # fmt: skip

    url = f"/api/projects/{pid}/qa/{row['report']['id']}"
    assert c.patch(url, json={"decision": "accepted"}).json()["verdict"] == "pass"
    assert c.patch(url, json={"decision": "maybe"}).status_code == 422
    submit(c, pid, "qa.review", params={"provider": "judge", "asset_ids": [key["id"]]})
    again = reports(c, pid)[key["id"]]
    assert again["report"]["id"] != row["report"]["id"] and again["verdict"] == "pass"

    assert c.delete(f"/api/projects/{pid}/assets/{key['id']}").status_code == 204
    assert reports(c, pid) == {}
    upload(c, pid, shot, frame())
    submit(c, pid, "qa.review", shot_id=shot["id"])
    assert c.delete(f"/api/projects/{pid}").status_code == 204


def test_blank_pictures_never_reach_a_paid_critic(film):
    c, pid, _, shot, _, judge = film
    submit(c, pid, "keyframes.generate", shot_id=shot["id"],
           params={"provider": "mock-image", "variants": 1})  # fmt: skip
    done = submit(c, pid, "qa.review", shot_id=shot["id"], params={"provider": "judge"})
    assert done["result"]["fail"] == 1 and judge.seen == []


def test_a_declined_review_is_not_a_pass(film):
    c, pid, _, shot, _, judge = film
    judge.declines = True
    key = upload(c, pid, shot, frame())
    done = submit(c, pid, "qa.review", shot_id=shot["id"], params={"provider": "judge"})
    assert done["actual_cost_usd"] == pytest.approx(0.01)
    row = reports(c, pid)[key["id"]]
    assert row["verdict"] == "warn" and "only the measured checks" in row["report"]["summary"]


def test_video_take(film):
    c, pid, _, shot, *_ = film
    submit(c, pid, "video.generate", shot_id=shot["id"],
           params={"provider": "mock-video", "mode": "text_to_video", "duration_s": 1})  # fmt: skip
    take = assets(c, pid, kind="video_take")[0]
    submit(c, pid, "qa.review", shot_id=shot["id"])
    row = reports(c, pid)[take["id"]]["report"]
    assert row["verdict"] == "fail" and "Runs 1.0s" in row["checks"][0]["problem"]


def refine(c, pid, shot, **params):
    params = {"provider": "painter", "critic": "judge", "frames": ["first"], **params}
    return submit(c, pid, "keyframes.refine", shot_id=shot["id"], params=params)


def test_refine_learns_from_the_review(film):
    c, pid, _, shot, painter, _ = film
    done = refine(c, pid, shot)
    result = done["result"]["frames"][0]
    assert result["outcome"] == "passed" and result["rounds"] == 2
    assert "Must show" not in painter.prompts[0]
    assert "Must show: Maya in her twenties." in painter.prompts[1]
    assert done["estimated_cost_usd"] == pytest.approx(2 * (2 * 0.05 + 2 * 0.02))
    assert done["actual_cost_usd"] == pytest.approx(result["spent_usd"]) == pytest.approx(0.28)
    pick = next(a for a in assets(c, pid, kind="keyframe") if a["is_active"])
    assert pick["id"] == result["asset_id"]
    assert pick["params"]["target"]["corrections"] == ["Maya in her twenties"]
    # Already passed: running it again makes nothing.
    again = refine(c, pid, shot)
    assert again["result"]["frames"][0]["rounds"] == 0 and again["actual_cost_usd"] == 0


def test_refine_stops_at_its_limits_and_keeps_the_users_pick(film):
    c, pid, _, shot, painter, _ = film
    painter.learns = False
    mine = upload(c, pid, shot, frame())
    broke = refine(c, pid, shot, frame_budget_usd=0.2, max_rounds=5)
    result = broke["result"]["frames"][0]
    assert result["outcome"] == "budget" and result["rounds"] == 1
    assert broke["actual_cost_usd"] <= 0.2
    tired = refine(c, pid, shot, max_rounds=1)["result"]["frames"][0]
    assert tired["outcome"] == "rounds" and tired["rounds"] == 1
    pick = next(a for a in assets(c, pid, kind="keyframe") if a["is_active"])
    assert pick["id"] == mine["id"]  # nothing passed, so the choice stays theirs


def test_refine_respects_the_project_budget(film):
    c, pid, _, shot, *_ = film
    c.patch(f"/api/projects/{pid}", json={"budget_usd": 0.1})
    res = c.post(f"/api/projects/{pid}/jobs", json={
        "kind": "keyframes.refine", "shot_id": shot["id"],
        "params": {"provider": "painter", "critic": "judge"}})  # fmt: skip
    assert res.status_code == 402


@needs_blender
def test_a_real_blockout_matches_itself_and_not_a_shifted_copy(film):
    c, pid, _, shot, *_ = film
    c.patch(f"/api/projects/{pid}/shots/{shot['id']}", json={"duration_s": 0.5,
            "spec": {**shot["spec"], "duration_s": 0.5}})  # fmt: skip
    submit(c, pid, "blockout.render", shot_id=shot["id"], params={"passes": ["beauty", "mask"]})
    pack = c.post(f"/api/projects/{pid}/prompt-pack",
                  json={"target": "keyframe", "shot_id": shot["id"]}).json()  # fmt: skip
    still = measure.Image.open(io.BytesIO(
        c.get(f"/api/projects/{pid}/assets/{pack['refs'][0]['asset_id']}/file").content))  # fmt: skip
    still = still.convert("RGB").resize((1280, 720))
    shifted = measure.ImageChops.offset(still, 200, 0)
    same, off = upload(c, pid, shot, still), upload(c, pid, shot, shifted)
    submit(c, pid, "qa.review", shot_id=shot["id"])
    rows = reports(c, pid)
    scores = [next(x["score"] for x in rows[a["id"]]["report"]["checks"] if x["name"] == "composition")
              for a in (same, off)]  # fmt: skip
    print("composition same/shifted:", scores)
    assert scores[0] >= 90 and scores[1] < 75
