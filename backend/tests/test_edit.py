"""Phase 5: the edit, rendering the film, exports and the round trip."""

import json
import subprocess
from xml.etree import ElementTree as ET

import opentimelineio as otio
import pytest
from PIL import Image

from shortfilm.edit import media
from shortfilm.edit.timeline import cut_points
from tests.test_blockout_job import assets, submit
from tests.test_breakdown import wc  # noqa: F401
from tests.test_providers import needs_ffmpeg
from tests.test_takes import clip, probe

pytestmark = needs_ffmpeg
FPS = 24


def film(c, *durations, ratio="16:9"):
    """One scene with a shot per duration."""
    pid = c.post("/api/projects", json={"name": "Night Shift", "aspect_ratio": ratio}).json()["id"]
    scene = c.post(f"/api/projects/{pid}/scenes", json={"heading": "INT. DINER"}).json()
    shots = [c.post(f"/api/projects/{pid}/scenes/{scene['id']}/shots", json={
        "duration_s": d, "spec": {"description": f"Shot number {i + 1}"}}).json()
        for i, d in enumerate(durations)]  # fmt: skip
    return pid, scene, shots


def upload(c, pid, path, kind, **data):
    with path.open("rb") as fh:
        res = c.post(f"/api/projects/{pid}/assets/upload", files={"file": (path.name, fh)},
                     data={"kind": kind, **data})  # fmt: skip
    assert res.status_code == 201, res.text
    return res.json()


def colour_clip(path, colour, seconds):
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
                    f"color=c={colour}:s=320x180:r=24", "-t", str(seconds), "-pix_fmt", "yuv420p",
                    str(path)], check=True)  # fmt: skip
    return path


def tone(path, seconds, freq=440, volume=0.3):
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
                    f"sine=frequency={freq}:duration={seconds}", "-af", f"volume={volume}", str(path)],
                   check=True)  # fmt: skip
    return path


def edit(c, pid):
    return c.get(f"/api/projects/{pid}/edit").json()


def put(c, pid, clips):
    res = c.put(f"/api/projects/{pid}/edit/clips", json={"clips": clips})
    assert res.status_code == 200, res.text
    return res.json()


def rendered(c, pid, job) -> str:
    asset = c.get(f"/api/projects/{pid}/assets/{job['result']['asset_id']}").json()["asset"]
    return str(c.app.state.storage.resolve(pid, asset["path"]))


def pixel(path, at, tmp_path):
    out = tmp_path / "px.png"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", str(at), "-i", path, "-frames:v", "1",
                    str(out)], check=True)  # fmt: skip
    with Image.open(out) as img:
        return img.convert("RGB").getpixel((img.width // 2, img.height // 2))


# ---------- the edit follows the shots ----------


def test_the_edit_follows_the_shot_list(wc):  # noqa: F811
    pid, scene, shots = film(wc, 2, 3)
    view = edit(wc, pid)
    assert [c["shot_id"] for c in view["clips"]] == [s["id"] for s in shots]
    assert view["duration_s"] == 5 and [c["start_s"] for c in view["clips"]] == [0, 2]
    assert {c["source"]["kind"] for c in view["clips"]} == {"slate"}

    # Reordering shots moves the edit along, until the edit has its own order.
    flipped = [shots[1]["id"], shots[0]["id"]]
    wc.post(f"/api/projects/{pid}/scenes/{scene['id']}/shots/reorder", json={"shot_ids": flipped})
    assert [c["shot_id"] for c in edit(wc, pid)["clips"]] == flipped
    clips = [c["clip"] for c in edit(wc, pid)["clips"]]
    view = put(wc, pid, clips[::-1])
    assert view["custom_order"] and [c["shot_id"] for c in view["clips"]] == flipped[::-1]

    # A shot added later goes in after its neighbour; a deleted one drops out.
    new = wc.post(f"/api/projects/{pid}/shots/{shots[0]['id']}/duplicate").json()
    order = [c["shot_id"] for c in edit(wc, pid)["clips"]]
    assert order == [shots[0]["id"], new["id"], shots[1]["id"]]
    wc.delete(f"/api/projects/{pid}/shots/{shots[0]['id']}")
    assert shots[0]["id"] not in [c["shot_id"] for c in edit(wc, pid)["clips"]]
    assert not wc.post(f"/api/projects/{pid}/edit/reset").json()["custom_order"]


def test_the_best_picture_and_voice_win(wc, tmp_path):  # noqa: F811
    pid, _, [shot] = film(wc, 2)
    picture = tmp_path / "k.png"
    Image.new("RGB", (64, 36), (200, 30, 30)).save(picture)
    sound = tone(tmp_path / "v.wav", 1)
    kinds = []
    for path, kind, slot in ((picture, "storyboard", "main"), (picture, "keyframe", "first"),
                             (clip(tmp_path / "b.mp4", 2), "blockout_video", "main"),
                             (clip(tmp_path / "t.mp4", 1), "video_take", "main")):  # fmt: skip
        upload(wc, pid, path, kind, slot=slot, shot_id=shot["id"])
        kinds.append(edit(wc, pid)["clips"][0]["source"]["kind"])
    assert kinds == ["storyboard", "keyframe", "blockout", "take"]
    view = edit(wc, pid)
    assert view["clips"][0]["short_s"] == pytest.approx(1, abs=0.05)
    assert "too short" in view["problems"][0]
    upload(wc, pid, sound, "dialogue_audio", shot_id=shot["id"])
    assert edit(wc, pid)["clips"][0]["voice"]["final"] is False
    final = upload(wc, pid, sound, "dialogue_audio", slot="final", shot_id=shot["id"])
    assert edit(wc, pid)["clips"][0]["voice"]["asset_id"] == final["id"]


def test_bad_edits_are_refused(wc):  # noqa: F811
    pid, _, _ = film(wc, 2)
    bad = [{"shot_id": "nope"}]
    assert wc.put(f"/api/projects/{pid}/edit/clips", json={"clips": bad}).status_code == 400
    assert wc.patch(f"/api/projects/{pid}/edit/settings", json={"grain": 9}).status_code == 400


def test_cut_points_come_from_the_blockout():
    def key(frame, x, pose="stand"):
        return {"frame": frame, "x": x, "y": 0, "yaw": 0, "pose": pose}

    keys = [key(1, 0, "walk"), key(49, 2, "walk"), key(60, 2, "stand"), key(84, 2, "sit")]
    points = cut_points({"fps": 24, "actors": [{"name": "MAYA", "keys": keys}]})
    assert [p.at_s for p in points] == [1.04, 2.32, 3.1]
    assert "moving" in points[0].why and "stand to sit" in points[2].why


# ---------- rendering ----------


def test_render_is_frame_accurate_with_every_transition(wc, tmp_path):  # noqa: F811
    pid, _, shots = film(wc, 1.03, 1.51, 1.27, 1)
    for shot, colour in zip(shots, ("red", "blue", "green", "white"), strict=True):
        upload(wc, pid, colour_clip(tmp_path / f"{colour}.mp4", colour, 2), "video_take",
               shot_id=shot["id"])  # fmt: skip
    wc.patch(f"/api/projects/{pid}/edit/settings", json={"match_colour": 0})
    clips = [c["clip"] for c in edit(wc, pid)["clips"]]
    clips[0] |= {"transition": "dissolve", "transition_s": 0.5}
    clips[1] |= {"transition": "dissolve", "transition_s": 0.3}
    clips[2] |= {"transition": "fade", "transition_s": 0.5}
    view = put(wc, pid, clips)
    job = submit(wc, pid, "edit.render", params={"quality": "draft"})
    path = rendered(wc, pid, job)
    seconds, frames = probe(path)
    assert frames == round(view["duration_s"] * FPS)
    assert seconds == pytest.approx(view["duration_s"], abs=0.06)
    starts = [c["start_s"] for c in view["clips"]]
    r, _g, b = pixel(path, 0.5, tmp_path)
    assert r > 200 and b < 60
    # The dissolve begins when the next shot does, and is over half a second later.
    r, _g, b = pixel(path, starts[1] + 0.25, tmp_path)
    assert 60 < r < 200 and 60 < b < 200
    r, _g, b = pixel(path, starts[1] + 0.7, tmp_path)
    assert r < 40 and b > 200
    assert max(pixel(path, starts[3] - 0.04, tmp_path)) < 40  # through black
    assert min(pixel(path, starts[3] + 0.6, tmp_path)) > 220
    asset = assets(wc, pid, kind="final_cut")[0]
    assert asset["meta"]["sources"] == {"take": 4} and len(asset["meta"]["cut"]) == 4


def test_unfinished_film_still_plays_and_handles_are_skipped(wc, tmp_path):  # noqa: F811
    pid, _, shots = film(wc, 1, 1, 1)
    # A take whose first half second is a handle: the shot must start after it.
    red = colour_clip(tmp_path / "r.mp4", "red", 0.5)
    blue = colour_clip(tmp_path / "b.mp4", "blue", 1.5)
    both = media.concat([red, blue], tmp_path / "both.mp4")
    take = upload(wc, pid, both, "video_take", shot_id=shots[0]["id"])
    from sqlmodel import Session

    from shortfilm.models import Asset

    with Session(wc.app.state.engine) as s:
        row = s.get(Asset, take["id"])
        row.meta = {**row.meta, "head_s": 0.5}
        s.add(row)
        s.commit()
    still = tmp_path / "k.png"
    Image.new("RGB", (640, 360), (20, 160, 20)).save(still)
    upload(wc, pid, still, "keyframe", slot="first", shot_id=shots[1]["id"])
    path = rendered(wc, pid, submit(wc, pid, "edit.render", params={}))
    assert probe(path)[1] == 72
    r, _, b = pixel(path, 0.02, tmp_path)
    assert b > 150 and r < 80
    assert pixel(path, 1.5, tmp_path)[1] > 120


def test_colours_are_pulled_together(tmp_path):
    warm, cool = (
        Image.new("RGB", (96, 54), (150, 110, 80)),
        Image.new("RGB", (96, 54), (90, 110, 150)),
    )
    a, b = media.colour_stats([cool]), media.colour_stats([warm])
    assert media.match_grade(a, a, 1.0) is None
    grade = media.match_grade(a, b, 1.0)
    out = [m * g + o for m, g, o in zip(a[0], grade.gain, grade.offset, strict=True)]
    assert out[0] == pytest.approx(135, abs=1)  # 60 apart, but never moved more than 45
    assert media.match_grade(a, b, 0.5).offset != grade.offset


def test_finishing_options_render(wc, tmp_path):  # noqa: F811
    pid, _, [one, two] = film(wc, 1, 1)
    low = tmp_path / "low.mp4"  # a 12 fps take
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=12", "-t",
                    "1.5", "-pix_fmt", "yuv420p", str(low)], check=True)  # fmt: skip
    upload(wc, pid, low, "video_take", shot_id=one["id"])
    upload(wc, pid, clip(tmp_path / "x.mp4", 1.5), "video_take", shot_id=two["id"])
    cube = tmp_path / "invert me.cube"
    rows = [f"{1 - r} {1 - g} {1 - b}" for b in (0, 1) for g in (0, 1) for r in (0, 1)]
    cube.write_text("LUT_3D_SIZE 2\n" + "\n".join(rows) + "\n")
    lut = upload(wc, pid, cube, "other", slot="lut")
    for strength in (1, 0.4):
        res = wc.patch(f"/api/projects/{pid}/edit/settings", json={
            "lut_asset_id": lut["id"], "lut_strength": strength, "grain": 0.5, "deflicker": True,
            "smooth_motion": True, "fade_in_s": 0.2, "fade_out_s": 0.2, "aspect_ratio": "2.39:1"})  # fmt: skip
        assert res.status_code == 200, res.text
        job = submit(wc, pid, "edit.render", params={"quality": "draft"})
        assert probe(rendered(wc, pid, job))[1] == 48
    size = wc.get(f"/api/projects/{pid}/assets/{job['result']['asset_id']}").json()["asset"][
        "meta"
    ]["size"]
    assert size == [1280, 536]


def test_sound_mix(wc, tmp_path):  # noqa: F811
    pid, _, shots = film(wc, 2, 2)
    upload(wc, pid, tone(tmp_path / "line.wav", 1.5, 300), "dialogue_audio", shot_id=shots[0]["id"])
    upload(wc, pid, tone(tmp_path / "score.wav", 1.2, 800), "music")  # shorter than the film: loops
    bang = upload(wc, pid, tone(tmp_path / "bang.wav", 0.3, 120), "sfx", slot="bang")
    cue = wc.post(f"/api/projects/{pid}/edit/cues", json={
        "asset_id": bang["id"], "shot_id": shots[1]["id"], "at_s": 0.5}).json()  # fmt: skip
    cues = edit(wc, pid)["cues"]
    assert {c["bus"]: c["start_s"] for c in cues} == {"effects": 2.5, "music": 0}
    job = submit(wc, pid, "edit.render", params={})
    assert job["result"]["loudness"]["lufs"] == pytest.approx(-14, abs=1.5)
    assert job["result"]["loudness"]["peak_db"] <= -1

    # A sound that is in the film can't be deleted from under it.
    assert wc.delete(f"/api/projects/{pid}/assets/{bang['id']}").status_code == 409
    assert wc.delete(f"/api/projects/{pid}/edit/cues/{cue['id']}").status_code == 204
    assert wc.delete(f"/api/projects/{pid}").status_code == 204


def test_music_ducks_under_speech(tmp_path):
    def level(path, start):
        out = subprocess.run(["ffmpeg", "-hide_banner", "-ss", str(start), "-t", "0.8", "-i", str(path),
                              "-af", "highpass=f=600,highpass=f=600,volumedetect", "-f", "null", "-"],
                             capture_output=True, text=True, check=True).stderr  # fmt: skip
        return float(out.split("mean_volume: ")[1].split(" ")[0])

    voice, score = tone(tmp_path / "v.wav", 2, 150, 1), tone(tmp_path / "m.wav", 6, 2000)
    mix = media.Mix(dialogue=[media.Sound(voice, 0, 2)], music=[media.Sound(score, 0, 6)])
    media.mix_sound(mix, 6, tmp_path / "mix.wav")
    assert level(tmp_path / "mix.wav", 1) < level(tmp_path / "mix.wav", 4.5) - 4


def test_silent_film_renders(wc):  # noqa: F811
    pid, _, _ = film(wc, 1)
    assert submit(wc, pid, "edit.render", params={})["result"]["loudness"] is None


# ---------- other apps ----------


@pytest.fixture
def cut(wc, tmp_path):  # noqa: F811
    pid, _, shots = film(wc, 2, 3, 2.5, 1)
    for shot in shots[:3]:
        upload(wc, pid, clip(tmp_path / f"{shot['id']}.mp4", 4), "video_take", shot_id=shot["id"])
    upload(wc, pid, tone(tmp_path / "l.wav", 1), "dialogue_audio", shot_id=shots[0]["id"])
    clips = [c["clip"] for c in edit(wc, pid)["clips"]]
    clips[0] |= {"transition": "dissolve", "transition_s": 0.5}
    put(wc, pid, clips)
    return pid, shots


def test_otio_opens_in_the_reference_library(wc, cut):  # noqa: F811
    pid, _ = cut
    res = wc.get(f"/api/projects/{pid}/edit/export/otio")
    assert "Night_Shift.otio" in res.headers["content-disposition"]
    timeline = otio.adapters.read_from_string(res.text, "otio_json")
    picture = timeline.video_tracks()[0]
    assert picture.duration().to_seconds() == pytest.approx(8.5)
    assert len(list(timeline.find_clips())) == 4  # three takes and a line
    assert isinstance(picture[1], otio.schema.Transition)
    assert isinstance(picture[-1], otio.schema.Gap)  # nothing filmed yet
    assert otio.schema.TrackKind.Audio in {t.kind for t in timeline.tracks}


def test_fcpxml_and_edl(wc, cut):  # noqa: F811
    pid, _ = cut
    root = ET.fromstring(
        wc.get(f"/api/projects/{pid}/edit/export/fcpxml").text.split("<!DOCTYPE fcpxml>")[1]
    )
    spine = root.find(".//spine")
    assert [n.tag for n in spine] == ["asset-clip", "asset-clip", "asset-clip", "gap"]
    refs = {a.get("id") for a in root.findall(".//asset")}
    assert all(n.get("ref") in refs for n in root.iter("asset-clip"))
    assert spine[1].get("offset") == "2s"

    edl = wc.get(f"/api/projects/{pid}/edit/export/edl").text
    assert "001  AX       V     C        00:00:00:00 00:00:02:00 01:00:00:00 01:00:02:00" in edl
    assert "V     D    012 00:00:00:00 00:00:03:00 01:00:02:00 01:00:05:00" in edl
    assert wc.get(f"/api/projects/{pid}/edit/export/avi").status_code == 404


def test_round_trip_unchanged_changes_nothing(wc, cut):  # noqa: F811
    pid, _ = cut
    text = wc.get(f"/api/projects/{pid}/edit/export/otio").text
    res = wc.post(f"/api/projects/{pid}/edit/import", files={"file": ("e.otio", text)}).json()
    assert res["changes"] == [] and res["unmatched"] == [] and not res["applied"]


def test_round_trip_from_another_app(wc, cut):  # noqa: F811
    """Reorder, trim, drop and add clips with the reference library, then bring it back."""
    pid, _shots = cut
    text = wc.get(f"/api/projects/{pid}/edit/export/otio").text
    timeline = otio.adapters.read_from_string(text, "otio_json")
    picture = timeline.video_tracks()[0]
    items = [x.clone() for x in picture if isinstance(x, otio.schema.Clip)]
    for item in items:
        item.metadata.clear()  # apps often drop what they don't know
        item.name = "renamed"
    one, _, three = items
    three.source_range = otio.opentime.TimeRange(
        otio.opentime.RationalTime(12, 24), otio.opentime.RationalTime(36, 24))  # fmt: skip
    extra = otio.schema.Clip("Title card", source_range=three.source_range)
    del picture[:]
    picture.extend([three, one, extra])
    body = {"file": ("e.otio", otio.adapters.write_to_string(timeline, "otio_json"))}

    preview = wc.post(f"/api/projects/{pid}/edit/import", files=body).json()
    assert preview["unmatched"] == ["Title card"]
    assert any("order" in c for c in preview["changes"])
    assert "Shot 1.3 starts 0.50s later" in preview["changes"]
    assert "Shot 1.2 was left out, so it is hidden" in preview["changes"]
    assert len(edit(wc, pid)["clips"]) == 4  # only a preview so far

    wc.post(f"/api/projects/{pid}/edit/import?apply=true", files=body)
    view = edit(wc, pid)
    assert [c["label"] for c in view["clips"]] == ["1.3", "1.1"]
    assert view["clips"][0]["duration_s"] == 1.5 and view["clips"][0]["source_in_s"] == 0.5
    assert view["clips"][1]["clip"]["transition"] == "cut"
    assert {c["label"] for c in view["hidden"]} == {"1.2", "1.4"}


def test_not_a_timeline(wc, cut):  # noqa: F811
    pid, _ = cut
    for text in ("hello", "[]", json.dumps({"OTIO_SCHEMA": "Clip.2"})):
        res = wc.post(f"/api/projects/{pid}/edit/import", files={"file": ("e.otio", text)})
        assert res.status_code == 400, text
