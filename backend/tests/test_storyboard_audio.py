"""Phase 1.5: scratch dialogue, storyboards and the timed animatic."""

import shutil
import subprocess
from pathlib import Path

import pytest

from shortfilm.audio.tts import MacSayProvider, rate_for
from shortfilm.blockout.storyboard import shot_prompt
from shortfilm.breakdown.spec import ShotSpec
from tests.test_blockout_job import assets, first_scene_shots, needs_blender, submit
from tests.test_breakdown import imported_project, run, wc  # noqa: F401  (fixture)

needs_say = pytest.mark.skipif(
    shutil.which("say") is None or MacSayProvider().problem() is not None,
    reason="macOS voices not available",
)


def probe(path: Path, entry: str) -> str:
    return subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", entry, "-of", "csv=p=0", str(path)],
        capture_output=True, text=True, check=True,
    ).stdout.strip()  # fmt: skip


def test_delivery_rate_and_prompt():
    assert rate_for("(whispering)") == 150
    assert rate_for("(shouting)") == 215
    assert rate_for(None) is None and rate_for("(to Owen)") is None

    class FakeScene:
        heading = "INT. ALL-NIGHT DINER - NIGHT"

    spec = ShotSpec(size="close", lens_mm=85, subjects=["MAYA"], description="Maya looks up.",
                    lighting="neon from the window")  # fmt: skip
    prompt = shot_prompt(spec, FakeScene(), {"MAYA": "30s, waitress, ink-stained fingers"})
    assert prompt.startswith("close shot, eye level angle, 85mm lens. Maya looks up.")
    assert "Maya (30s, waitress, ink-stained fingers)" in prompt
    assert "Lighting: neon from the window" in prompt


@needs_say
def test_voices_cast_and_bible_override(wc):  # noqa: F811
    voices = wc.get("/api/settings/voices").json()
    assert voices["problem"] is None and len(voices["voices"]) >= 2
    provider = MacSayProvider()
    assert provider.cast(0) != provider.cast(1)

    pid, _ = imported_project(wc)
    run(wc, pid)
    bible = wc.get(f"/api/projects/{pid}/bible").json()
    maya = next(e for e in bible if e["name"] == "MAYA")
    wc.patch(f"/api/projects/{pid}/bible/{maya['id']}",
             json={"attributes": {**maya["attributes"], "voice": "Daniel"}})  # fmt: skip

    scene, shots = first_scene_shots(wc, pid)
    talking = next(s for s in shots if s["spec"]["dialogue"])
    before = talking["duration_s"]
    submit(wc, pid, "storyboard.generate", scene_id=scene["id"], params={"provider": "mock-image"})
    done = submit(wc, pid, "dialogue.generate", scene_id=scene["id"], params={})
    with_lines = [s for s in shots if s["spec"]["dialogue"]]
    assert done["result"]["shots"] == len(with_lines)

    audio = assets(wc, pid, kind="dialogue_audio")
    assert len(audio) == len(with_lines)
    mine = next(a for a in audio if a["shot_id"] == talking["id"])
    lines = mine["meta"]["lines"]
    assert lines[0]["start_s"] == pytest.approx(0.25)
    assert all(ln["voice"] == "Daniel" for ln in lines if ln["character"] == "MAYA")
    data = Path(wc.app.state.settings.data_dir) / "projects" / pid
    assert float(probe(data / mine["path"], "format=duration")) == pytest.approx(
        mine["meta"]["audio_s"], abs=0.15
    )

    # The shot now lasts as long as its reading plus a beat.
    after = wc.get(f"/api/projects/{pid}/scenes/{scene['id']}/shots").json()
    shot = next(s for s in after if s["id"] == talking["id"])
    assert shot["duration_s"] == pytest.approx(mine["meta"]["audio_s"] + 0.8, abs=0.1)
    if abs(shot["duration_s"] - before) >= 0.15:
        assert mine["meta"]["retimed_from_s"] == before
    # A retimed shot's board was drawn for the old length, so it is out of date.
    retimed = {a["shot_id"] for a in audio if "retimed_from_s" in a["meta"]}
    assert retimed
    for board in assets(wc, pid, kind="storyboard"):
        assert board["stale"] == (board["shot_id"] in retimed)

    # Nothing changed, so a second pass reads nothing.
    again = submit(wc, pid, "dialogue.generate", scene_id=scene["id"], params={})
    assert again["result"]["shots"] == 0


def test_mock_storyboards_and_board_animatic(wc):  # noqa: F811
    pid, _ = imported_project(wc)
    run(wc, pid)
    scene, shots = first_scene_shots(wc, pid)
    done = submit(wc, pid, "storyboard.generate", scene_id=scene["id"],
                  params={"provider": "mock-image"})  # fmt: skip
    assert done["result"]["boards"] == len(shots)
    boards = assets(wc, pid, kind="storyboard")
    assert {b["shot_id"] for b in boards} == {s["id"] for s in shots}
    assert all("lens" in b["prompt"] for b in boards)

    # Temp music, uploaded by hand, goes under the cut.
    data = Path(wc.app.state.settings.data_dir)
    tone = data / "tone.m4a"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=f=220:d=2",
                    "-c:a", "aac", str(tone)], check=True)  # fmt: skip
    res = wc.post(f"/api/projects/{pid}/assets/upload", data={"kind": "music"},
                  files={"file": ("tone.m4a", tone.read_bytes(), "audio/mp4")})  # fmt: skip
    assert res.status_code == 201, res.text

    done = submit(wc, pid, "animatic.cut", scene_id=scene["id"], params={})
    assert done["result"]["sources"] == {"blockout": 0, "storyboard": len(shots), "slate": 0}
    film = next(a for a in assets(wc, pid, kind="animatic"))
    assert film["meta"]["music"] is True
    path = data / "projects" / pid / film["path"]
    total = sum(s["duration_s"] for s in shots)
    assert float(probe(path, "format=duration")) == pytest.approx(total, abs=0.3)
    assert "audio" in probe(path, "stream=codec_type")


@needs_blender
def test_sketch_storyboard(wc):  # noqa: F811
    pid, _ = imported_project(wc)
    run(wc, pid)
    _, shots = first_scene_shots(wc, pid)
    shot = shots[2]
    done = submit(wc, pid, "storyboard.generate", shot_id=shot["id"], params={})
    assert done["result"]["boards"] == 1
    board = assets(wc, pid, kind="storyboard", shot_id=shot["id"])[0]
    assert board["provider"] == "sketch" and board["mime_type"] == "image/jpeg"
    assert board["meta"]["caption"][0].startswith("1.3   OTS")
    path = Path(wc.app.state.settings.data_dir) / "projects" / pid / board["path"]
    width, height = map(int, probe(path, "stream=width,height").split(","))
    assert width == 640 and height > 360  # the frame plus a caption strip
