"""Phase 6: voices, sounds, lip-sync, running a whole scene, looks, merging, and review notes."""

import io
import json
import zipfile

import httpx
import pytest
from PIL import Image

from shortfilm.audio.elevenlabs import ElevenLabsSounds, ElevenLabsVoices
from shortfilm.audio.sound_providers import pick_bed
from shortfilm.providers import fal, registry
from tests.fal_stub import FalStub, video
from tests.test_blockout_job import assets, submit
from tests.test_breakdown import wc  # noqa: F401
from tests.test_edit import edit, film, tone, upload
from tests.test_jobs import wait_for
from tests.test_providers import needs_ffmpeg
from tests.test_takes import clip

pytestmark = needs_ffmpeg
VOICES = {"voices": [{"voice_id": "v1", "name": "Ada", "labels": {"gender": "female"}},
                     {"voice_id": "v2", "name": "Ben"}], "has_more": False}  # fmt: skip


def lines(c, pid, shot, *said):
    spec = {**shot["spec"], "subjects": ["MAYA"],
            "dialogue": [{"character": "MAYA", "line": t} for t in said]}  # fmt: skip
    res = c.patch(f"/api/projects/{pid}/shots/{shot['id']}", json={"spec": spec})
    assert res.status_code == 200, res.text


@pytest.fixture
def eleven(wc, tmp_path, monkeypatch):  # noqa: F811
    """ElevenLabs answered locally; returns the requests it was sent."""
    speech = tone(tmp_path / "speech.mp3", 1.0).read_bytes()
    seen: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path == "/v2/voices":
            return httpx.Response(200, json=VOICES)
        if b"forbidden" in request.content:
            return httpx.Response(
                400, json={"detail": {"status": "content_moderated", "message": "no"}}
            )
        return httpx.Response(200, content=speech)

    def client(key):
        return httpx.AsyncClient(base_url="https://eleven.test", headers={"xi-api-key": key},
                                 transport=httpx.MockTransport(answer))  # fmt: skip

    monkeypatch.setattr(ElevenLabsVoices, "client", staticmethod(client))
    monkeypatch.setattr(ElevenLabsSounds, "client", staticmethod(client))
    monkeypatch.setattr(registry.adapter("elevenlabs"), "_voices", [])
    wc.put("/api/settings/secrets/ELEVENLABS_API_KEY", json={"value": "test-key"})
    return seen


# ---------- voices ----------


def test_final_voices(wc, eleven):  # noqa: F811
    pid, _, [shot] = film(wc, 5)
    lines(wc, pid, shot, "You came back.", "Why?")
    wc.post(f"/api/projects/{pid}/bible", json={
        "kind": "character", "name": "MAYA", "attributes": {"final_voice": "v2"}})  # fmt: skip
    offered = wc.get("/api/settings/voices?provider=elevenlabs").json()
    assert [v["name"] for v in offered["voices"]] == ["Ada", "Ben"]
    body = {"kind": "dialogue.generate", "params": {"provider": "elevenlabs", "final": True}}
    cost = wc.post(f"/api/projects/{pid}/jobs/estimate", json=body).json()["estimate_usd"]
    assert cost == pytest.approx(18 / 1000 * 0.08, abs=1e-4)
    submit(wc, pid, body["kind"], params=body["params"])
    [track] = assets(wc, pid, kind="dialogue_audio")
    assert track["slot"] == "final" and track["cost_usd"] == pytest.approx(cost, abs=1e-4)
    spoken = [r for r in eleven if "text-to-speech" in r.url.path]
    assert all(r.url.path.endswith("/v2") and r.headers["xi-api-key"] == "test-key" for r in spoken)
    scenes = wc.get(f"/api/projects/{pid}/scenes").json()
    now = wc.get(f"/api/projects/{pid}/scenes/{scenes[0]['id']}/shots").json()[0]
    assert now["duration_s"] == 5  # the final recording never moves the cut
    assert edit(wc, pid)["clips"][0]["voice"]["final"]


def test_voices_need_a_key(wc):  # noqa: F811
    assert (
        "ELEVENLABS_API_KEY" in wc.get("/api/settings/voices?provider=elevenlabs").json()["problem"]
    )
    assert wc.get("/api/settings/voices?provider=mock-image").status_code == 404


# ---------- sounds ----------


def test_offline_beds(wc):  # noqa: F811
    assert pick_bed("Heavy rain on a tin roof") == "Rain"
    assert pick_bed("something") == "Room tone"
    pid, _, [shot] = film(wc, 2)
    for prompt in ("rain", "wind", "sea", "city street", "fridge hum", "quiet room"):
        submit(wc, pid, "sound.generate", params={
            "kind": "sfx", "prompt": prompt, "duration_s": 2, "loop": True,
            "place": {"shot_id": shot["id"], "gain_db": -6}})  # fmt: skip
    submit(
        wc, pid, "sound.generate", params={"kind": "music", "prompt": "tension", "duration_s": 2}
    )
    made = assets(wc, pid, kind="sfx")
    assert len(made) == 6 and all(a["is_active"] for a in made)  # a library, not versions
    assert all(a["meta"]["duration_s"] == pytest.approx(2, abs=0.1) for a in made)
    assert len(edit(wc, pid)["cues"]) == 6
    assert submit(wc, pid, "edit.render", params={})["result"]["loudness"]["lufs"] > -20


def test_paid_sounds(wc, eleven):  # noqa: F811
    pid, _, _ = film(wc, 2)
    params = {
        "provider": "elevenlabs-sound",
        "kind": "sfx",
        "prompt": "a door slams",
        "duration_s": 0.1,
    }
    submit(wc, pid, "sound.generate", params=params)
    sent = json.loads(eleven[-1].content)
    assert sent["duration_seconds"] == 0.5 and sent["text"] == "a door slams"
    submit(wc, pid, "sound.generate", params={**params, "kind": "music", "duration_s": 60})
    assert json.loads(eleven[-1].content)["music_length_ms"] == 60_000
    assert assets(wc, pid, kind="music")[0]["cost_usd"] == pytest.approx(0.15)
    job = wc.post(f"/api/projects/{pid}/jobs", json={
        "kind": "sound.generate", "params": {**params, "prompt": "forbidden"}}).json()  # fmt: skip
    assert "turned this down" in wait_for(wc, pid, job["id"], "failed")["error"]


# ---------- lip-sync ----------


def test_lipsync(wc, tmp_path, monkeypatch):  # noqa: F811
    pid, _, [shot] = film(wc, 2)
    take = upload(wc, pid, clip(tmp_path / "t.mp4", 3), "video_take", shot_id=shot["id"])
    url = f"/api/projects/{pid}/takes/{take['id']}/sound"
    assert wc.get(url).status_code == 409
    voice = upload(wc, pid, tone(tmp_path / "v.wav", 1), "dialogue_audio", slot="final",
                   shot_id=shot["id"])  # fmt: skip
    sound = wc.get(url)
    assert sound.status_code == 200 and sound.content[:4] == b"RIFF"
    assert len(sound.content) == pytest.approx(3 * 48000 * 2, rel=0.05)  # as long as the take

    result = clip(tmp_path / "synced.mp4", 3)
    stub = FalStub(lambda endpoint, args: {"video": video(result)["video"]})
    monkeypatch.setattr(fal.SyncLipsyncProvider, "open", staticmethod(stub.session))
    wc.put("/api/settings/secrets/FAL_KEY", json={"value": "k"})
    job = submit(wc, pid, "takes.lipsync", params={"asset_id": take["id"]})
    new = wc.get(f"/api/projects/{pid}/assets/{job['result']['asset_ids'][0]}").json()
    assert new["asset"]["meta"]["lipsync_of"] == take["id"] and not new["asset"]["is_active"]
    assert [a["id"] for a in new["inputs"]] == [voice["id"]]
    wc.post(f"/api/projects/{pid}/assets/{new['asset']['id']}/activate")
    assert not wc.get(f"/api/projects/{pid}/assets/{new['asset']['id']}").json()["asset"]["stale"]
    assert submit(wc, pid, "takes.lipsync", params={})["result"]["takes"] == 0  # already done


def test_a_take_finished_by_hand_keeps_its_handles(wc, tmp_path):  # noqa: F811
    from sqlmodel import Session

    from shortfilm.models import Asset

    pid, _, [shot] = film(wc, 1)
    take = upload(wc, pid, clip(tmp_path / "t.mp4", 2), "video_take", shot_id=shot["id"])
    with Session(wc.app.state.engine) as s:
        row = s.get(Asset, take["id"])
        row.meta = {**row.meta, "head_s": 0.5}
        s.add(row)
        s.commit()
    back = upload(wc, pid, clip(tmp_path / "u.mp4", 2), "video_take", from_take=take["id"])
    assert back["shot_id"] == shot["id"] and back["meta"]["head_s"] == 0.5
    assert edit(wc, pid)["clips"][0]["source_in_s"] == 0.5


# ---------- run everything ----------


def test_run_plan_without_keys(wc):  # noqa: F811
    pid, scene, _ = film(wc, 1)
    plan = {
        s["id"]: s for s in wc.get(f"/api/projects/{pid}/run-plan?scene_id={scene['id']}").json()
    }
    assert plan["render"]["ready"] and not plan["keyframes"]["ready"] and not plan["takes"]["ready"]
    assert "by hand" in plan["keyframes"]["why_not"]
    assert sum(s["estimate_usd"] for s in plan.values()) == 0


def test_run_everything(wc):  # noqa: F811
    """Practice models stand in for the paid ones, so the AI steps really run."""
    pid, scene, shots = film(wc, 1, 1)
    overrides = {"storyboard": "mock-image", "keyframes": "mock-image", "video": "mock-video"}
    res = wc.patch(f"/api/projects/{pid}", json={"provider_overrides": overrides})
    assert res.status_code == 200, res.text
    steps = ["storyboards", "keyframes", "takes", "qa", "render"]
    job = submit(wc, pid, "pipeline.run", scene_id=scene["id"], params={"steps": steps})
    done = {d["step"]: d for d in job["result"]["steps"]}
    assert {d["status"] for d in done.values()} == {"done"}, done
    assert {a["shot_id"] for a in assets(wc, pid, kind="video_take")} == {s["id"] for s in shots}
    [cut] = assets(wc, pid, kind="final_cut")
    assert cut["scene_id"] == scene["id"] and cut["meta"]["sources"] == {"take": 2}
    # Nothing is approved for the user, and running again finds nothing left to make.
    assert not any(a["meta"].get("approved") for a in assets(wc, pid, kind="video_take"))
    again = submit(wc, pid, "pipeline.run", scene_id=scene["id"], params={"steps": steps[:3]})
    assert len(assets(wc, pid, kind="video_take")) == 2, again


def test_run_everything_skips_what_it_cannot_do(wc):  # noqa: F811
    pid, _, _ = film(wc, 1)
    job = submit(wc, pid, "pipeline.run", params={"steps": ["keyframes", "takes", "render"]})
    assert [d["status"] for d in job["result"]["steps"]] == ["skipped", "skipped", "done"]


def test_run_everything_is_priced_before_it_starts(wc):  # noqa: F811
    pid, _, _ = film(wc, 4, 4)
    wc.put("/api/settings/secrets/FAL_KEY", json={"value": "k"})
    wc.patch(f"/api/projects/{pid}", json={"budget_usd": 0.01,
                                           "provider_overrides": {"keyframes": "nano-banana"}})  # fmt: skip
    body = {"kind": "pipeline.run", "params": {"steps": ["keyframes", "takes"]}}
    quote = wc.post(f"/api/projects/{pid}/jobs/estimate", json=body).json()
    assert quote["estimate_usd"] > 0.5 and quote["over_budget"]
    assert wc.post(f"/api/projects/{pid}/jobs", json=body).status_code == 402


# ---------- looks ----------


def test_look_presets(wc):  # noqa: F811
    pid, _, _ = film(wc, 1)
    names = [p["name"] for p in wc.get("/api/look-presets").json()]
    assert "Neo-noir night" in names
    project = wc.post(
        f"/api/projects/{pid}/look-presets/apply", json={"name": "Neo-noir night"}
    ).json()
    assert "teal" in project["look"]["palette_notes"]
    assert edit(wc, pid)["settings"]["grain"] == 0.35
    wc.patch(f"/api/projects/{pid}/edit/settings", json={"grain": 0.6})
    url = f"/api/projects/{pid}/look-presets"
    assert wc.post(url, json={"name": "Neo-noir night"}).status_code == 400
    assert wc.post(url, json={"name": "Mine"}).status_code == 201
    other, _, _ = film(wc, 1)
    wc.post(f"/api/projects/{other}/look-presets/apply", json={"name": "mine"})
    assert edit(wc, other)["settings"]["grain"] == 0.6
    assert wc.delete("/api/look-presets/Mine").status_code == 204
    assert wc.delete("/api/look-presets/Documentary").status_code == 404


# ---------- merging ----------


def test_merge_shots(wc, tmp_path):  # noqa: F811
    pid, scene, shots = film(wc, 2, 3, 1)
    lines(wc, pid, shots[1], "Second.")
    bang = upload(wc, pid, tone(tmp_path / "b.wav", 0.2), "sfx")
    wc.post(f"/api/projects/{pid}/edit/cues", json={"asset_id": bang["id"], "shot_id": shots[1]["id"],
                                                    "at_s": 1})  # fmt: skip
    before = [c["start_s"] for c in edit(wc, pid)["cues"]]
    merged = wc.post(f"/api/projects/{pid}/shots/{shots[0]['id']}/merge-next").json()
    assert merged["duration_s"] == 5 and merged["spec"]["duration_s"] == 5
    assert merged["spec"]["description"] == "Shot number 1 Shot number 2"
    assert merged["spec"]["dialogue"][0]["line"] == "Second."
    left = wc.get(f"/api/projects/{pid}/scenes/{scene['id']}/shots").json()
    assert [s["index"] for s in left] == [0, 1]
    assert [c["start_s"] for c in edit(wc, pid)["cues"]] == before == [3]

    # A picture made by hand is never thrown away by a merge.
    Image.new("RGB", (32, 18)).save(tmp_path / "k.png")
    upload(wc, pid, tmp_path / "k.png", "keyframe", slot="first", shot_id=shots[2]["id"])
    assert wc.post(f"/api/projects/{pid}/shots/{shots[0]['id']}/merge-next").status_code == 409
    assert wc.post(f"/api/projects/{pid}/shots/{shots[2]['id']}/merge-next").status_code == 400


def test_merge_drops_what_can_be_remade_even_after_a_cut(wc, tmp_path):  # noqa: F811
    pid, _scene, shots = film(wc, 1, 1)
    for shot in shots:
        blend = upload(wc, pid, tone(tmp_path / "x.wav", 0.1), "blockout_scene", provider="blender",
                       shot_id=shot["id"])  # fmt: skip
        upload(wc, pid, clip(tmp_path / "b.mp4", 1), "blockout_video", provider="blender",
               shot_id=shot["id"], inputs=blend["id"])  # fmt: skip
    submit(wc, pid, "edit.render", params={})
    res = wc.post(f"/api/projects/{pid}/shots/{shots[0]['id']}/merge-next")
    assert res.status_code == 200, res.text
    [cut] = assets(wc, pid, kind="final_cut")
    assert cut["stale"]
    assert len(assets(wc, pid, kind="blockout_video")) == 1


# ---------- review ----------


def test_review_package_and_notes_back(wc, tmp_path):  # noqa: F811
    pid, _, shots = film(wc, 1, 1)
    wc.patch(f"/api/projects/{pid}", json={"name": "</script><b>Night"})
    cut = submit(wc, pid, "edit.render", params={})["result"]["asset_id"]
    url = f"/api/projects/{pid}/notes"
    mine = wc.post(url, json={"asset_id": cut, "at_s": 1.2, "text": "private thought"}).json()
    assert mine["shot_id"] == shots[1]["id"]  # worked out from the moment

    res = wc.get(f"{url}/package/{cut}")
    assert res.status_code == 200, res.text
    files = zipfile.ZipFile(io.BytesIO(res.content))
    names = sorted(n.split("/")[1] for n in files.namelist())
    assert names == ["Open me.html", "film.mp4"]
    page = files.read(next(n for n in files.namelist() if n.endswith("html"))).decode()
    assert page.count("</script>") == 1 and cut in page and '"label": "1.2"' in page
    assert "private thought" not in page
    assert b"private thought" in zipfile.ZipFile(io.BytesIO(
        wc.get(f"{url}/package/{cut}?with_notes=true").content)).read(files.namelist()[0])  # fmt: skip

    back = json.dumps({"asset_id": cut, "notes": [
        {"text": "Hold longer", "at_s": 0.4, "author": "Sam"}, {"text": "Lovely", "at_s": 1.5}]})  # fmt: skip
    added = wc.post(f"{url}/import", files={"file": ("notes.json", back)}).json()
    assert [n["shot_id"] for n in added] == [s["id"] for s in shots]
    assert wc.post(f"{url}/import", files={"file": ("notes.json", back)}).json() == []
    assert wc.post(f"{url}/import", files={"file": ("n.json", "{}")}).status_code == 400

    wc.patch(f"{url}/{mine['id']}", json={"resolved": True})
    assert len(wc.get(f"{url}?open_only=true").json()) == 2
    assert wc.delete(f"{url}/{mine['id']}").status_code == 204
    assert wc.delete(f"/api/projects/{pid}").status_code == 204
