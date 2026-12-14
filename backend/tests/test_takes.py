"""Phase 4: routing, take packs, the takes job, and the fal adapters against a stub client."""

import asyncio
import subprocess
from collections import Counter

import pytest
from PIL import Image

from shortfilm.breakdown.spec import ShotSpec
from shortfilm.models import QualityMode, Stage
from shortfilm.providers import fal, registry
from shortfilm.providers.base import (
    ContentRefused,
    ImageRequest,
    ProviderError,
    VideoMode,
    VideoRequest,
)
from shortfilm.video.pack import TakePack, TakeRef, plan_take
from shortfilm.video.routing import classify, rank
from tests.fal_stub import FalStub, Refusal, video
from tests.test_blockout_job import assets, first_scene_shots, submit
from tests.test_breakdown import imported_project, run, wc  # noqa: F401
from tests.test_jobs import wait_for
from tests.test_providers import needs_ffmpeg


def probe(path) -> tuple[float, int]:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v", "-count_frames", "-show_entries",
         "stream=nb_read_frames:format=duration", "-of", "csv=p=0", str(path)],
        capture_output=True, text=True, check=True).stdout.split()  # fmt: skip
    return float(out[1]), int(out[0].strip(","))


def clip(path, seconds, size="320x180"):
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=s={size}:r=24",
         "-t", str(seconds), "-pix_fmt", "yuv420p", str(path)], check=True)  # fmt: skip
    return path


def pack(shot_s=3.0, *roles) -> TakePack:
    return TakePack(shot_id="s", scene_id="c", title="Shot 1.1", shot_kind="general", prompt="move",
                    plain_prompt="plain", full_prompt="all", negative="", shot_s=shot_s, make_s=4,
                    refs=[TakeRef(asset_id=r, role=r, label=r) for r in roles])  # fmt: skip


# ---------- which model ----------


def test_shots_are_classified():
    says = [{"character": "A", "line": "Hi"}]
    assert classify(ShotSpec(size="close", subjects=["A"], dialogue=says)) == "dialogue"
    assert classify(ShotSpec(size="extreme_wide")) == "landscape"
    assert classify(ShotSpec(size="insert", subjects=["KEY"])) == "insert"
    assert classify(ShotSpec(size="wide", subjects=["A"], camera_move="crane")) == "controlled_move"
    runs = [{"character": "A", "action": "runs", "position": "left"}]
    assert classify(ShotSpec(size="wide", subjects=["A"], blocking=runs)) == "action"
    assert classify(ShotSpec(size="medium", subjects=["A"])) == "general"


def test_approvals_move_a_model_to_the_front():
    assert rank("dialogue", Counter())[0][0] == "kling"
    assert rank("dialogue", Counter(veo=2))[0][0] == "kling"  # too few to go on
    first = rank("dialogue", Counter(veo=3))[0]
    assert first[0] == "veo" and "won 3" in first[1]
    assert rank("dialogue", Counter(veo=3))[-1][0] == "mock-video"


# ---------- plans ----------


def test_first_frame_takes_get_a_tail_and_round_up_to_what_the_model_offers():
    plan = plan_take(registry.adapter("seedance"), pack(3.2, "first_frame"))
    assert plan.mode == VideoMode.image_to_video
    assert [c.keep_s for c in plan.chunks] == [5.0]
    assert (plan.head_s, plan.tail_s) == (0.0, pytest.approx(1.8))


def test_a_handle_never_causes_a_join():
    plan = plan_take(registry.adapter("veo"), pack(7.5, "first_frame"))
    assert len(plan.chunks) == 1 and plan.tail_s == pytest.approx(0.5)


def test_long_shots_are_chained():
    plan = plan_take(registry.adapter("veo"), pack(14.0, "first_frame", "last_frame"),
                     mode="first_last_frame")  # fmt: skip
    assert [c.mode for c in plan.chunks] == [VideoMode.image_to_video, VideoMode.first_last_frame]
    assert sum(c.keep_s for c in plan.chunks) >= 14.0


def test_first_and_last_frame_is_sped_up_to_fit_or_avoided():
    frames = ("first_frame", "last_frame")
    fitted = plan_take(registry.adapter("seedance"), pack(3.0, *frames))
    assert fitted.mode == VideoMode.first_last_frame and fitted.fit_s == 3.0
    assert fitted.tail_s == 0
    # 4 seconds squeezed into 2 would look rushed: use only the first frame.
    assert plan_take(registry.adapter("seedance"), pack(2.0, *frames)).mode == "image_to_video"


def test_plans_say_what_is_missing():
    with pytest.raises(ProviderError, match="depth"):
        plan_take(registry.adapter("wan-vace"), pack(3.0, "first_frame"))
    with pytest.raises(ProviderError, match="first keyframe"):
        plan_take(registry.adapter("kling"), pack(3.0), mode="image_to_video")
    assert plan_take(registry.adapter("kling"), pack(3.0)).mode == VideoMode.text_to_video


# ---------- fal adapters ----------


class Ctx:
    def __init__(self, workdir):
        self.workdir = workdir


@pytest.fixture
def picture(tmp_path):
    path = tmp_path / "frame.png"
    Image.new("RGB", (64, 36), (90, 60, 30)).save(path)
    return path


def test_video_requests_match_each_endpoint(tmp_path, picture, monkeypatch):
    made = tmp_path / "made.mp4"
    made.write_bytes(b"x")
    stub = FalStub(lambda *_: video(made))
    base = VideoRequest(prompt="p", duration_s=4.5, first_frame=picture, last_frame=picture,
                        control_video=picture, width=1280, height=720)  # fmt: skip

    def ask(provider_id, mode, **kw):
        provider = registry.adapter(provider_id)
        monkeypatch.setattr(type(provider), "open", lambda self, s: stub.session(s))
        req = base.model_copy(update={"mode": mode, **kw})
        file = asyncio.run(provider.generate(req, Ctx(tmp_path), {}))[0]
        assert file.cost_usd == pytest.approx(provider.estimate(req))
        return *stub.calls[-1], file

    endpoint, args, file = ask("seedance", VideoMode.image_to_video)
    assert endpoint == "bytedance/seedance-2.0/fast/image-to-video"
    assert args["duration"] == "5" and args["resolution"] == "720p"
    assert args["generate_audio"] is False and "end_image_url" not in args
    assert file.cost_usd == pytest.approx(5 * 0.2419)

    endpoint, args, _ = ask("seedance", VideoMode.first_last_frame, quality=QualityMode.final)
    assert endpoint == "bytedance/seedance-2.0/image-to-video"
    assert args["resolution"] == "1080p" and args["end_image_url"].startswith("https://")

    endpoint, args, _ = ask("kling", VideoMode.text_to_video)
    assert endpoint == "fal-ai/kling-video/v3/pro/text-to-video"
    assert args["aspect_ratio"] == "16:9" and "start_image_url" not in args

    endpoint, args, _ = ask("veo", VideoMode.first_last_frame)
    assert endpoint == "fal-ai/veo3.1/fast/first-last-frame-to-video"
    assert args["duration"] == "6s" and {"first_frame_url", "last_frame_url"} <= set(args)

    endpoint, args, file = ask("wan-vace", VideoMode.video_to_video)
    assert endpoint == "fal-ai/wan-vace-14b/depth"
    assert args["match_input_num_frames"] and args["video_url"]
    assert file.cost_usd == pytest.approx(0.08 * 4.5 * 24 / 16)


def test_nano_banana_sends_the_layout_first(tmp_path, picture, monkeypatch):
    sheet = tmp_path / "sheet.png"
    Image.new("RGB", (8, 8)).save(sheet)

    def answer(_endpoint, args):
        return {"images": [{"url": f"file://{picture}", "content_type": "image/png"}]
                * args["num_images"]}  # fmt: skip

    stub = FalStub(answer)
    provider = registry.adapter("nano-banana")
    monkeypatch.setattr(type(provider), "open", lambda self, s: stub.session(s))
    req = ImageRequest(prompt="Maya", control_image=picture, reference_images=[sheet], count=5,
                       width=1920, height=804, negative_prompt="text")  # fmt: skip
    files = asyncio.run(provider.generate(req, Ctx(tmp_path), {}))
    assert len(files) == 5 and len({f.path for f in files}) == 5
    assert [a["num_images"] for _, a in stub.calls] == [4, 1]  # four at most per request
    endpoint, args = stub.calls[0]
    assert endpoint == "fal-ai/nano-banana-2/edit"
    assert [u.rsplit("/", 1)[1] for u in args["image_urls"]] == ["frame.png", "sheet.png"]
    assert "first reference image" in args["prompt"] and args["aspect_ratio"] == "21:9"
    assert sum(f.cost_usd for f in files) == pytest.approx(provider.estimate(req))


def test_fal_errors_are_readable():
    assert isinstance(fal._problem(Refusal(), "x"), ContentRefused)

    class Denied(Exception):
        message, status_code, error_type = "no", 401, None

    assert "key" in str(fal._problem(Denied(), "x"))


def test_cancelling_a_job_cancels_the_request():
    class Slow(FalStub):
        async def submit(self, endpoint, arguments):
            handle = await super().submit(endpoint, arguments)

            async def forever(interval=None):
                await asyncio.sleep(60)
                yield

            handle.iter_events = forever
            self.handle = handle
            return handle

    async def go():
        stub = Slow(lambda *_: {})
        task = asyncio.create_task(stub.session({}).run("m", {}))
        await asyncio.sleep(0.05)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        return stub.handle.cancelled

    assert asyncio.run(go())


# ---------- the job ----------


def film(c):
    """A project with its script imported and broken down into shots."""
    pid, _ = imported_project(c)
    assert run(c, pid)["status"] == "succeeded"
    return pid


def add_keyframe(c, pid, shot_id, path, slot="first"):
    with path.open("rb") as fh:
        res = c.post(f"/api/projects/{pid}/assets/upload", files={"file": ("k.png", fh, "image/png")},
                     data={"kind": "keyframe", "slot": slot, "shot_id": shot_id})  # fmt: skip
    assert res.status_code == 201, res.text
    return res.json()["id"]


@needs_ffmpeg
def test_takes_without_any_keys(wc, picture, monkeypatch):  # noqa: F811
    monkeypatch.delenv("FAL_KEY", raising=False)
    pid = film(wc)
    shot = first_scene_shots(wc, pid)[1][0]
    frame = add_keyframe(wc, pid, shot["id"], picture)
    view = wc.post(f"/api/projects/{pid}/shots/{shot['id']}/take-pack", json={}).json()
    ready = [s["provider"] for s in view["suggestions"] if s["ready"]]
    assert ready == ["mock-video"]
    assert any("FAL_KEY" in (s["problem"] or "") for s in view["suggestions"])
    assert any(s["estimate_usd"] for s in view["suggestions"])  # priced before adding a key

    job = submit(wc, pid, "takes.generate", shot_id=shot["id"], params={"takes": 2})
    assert job["status"] == "succeeded", job
    takes = assets(wc, pid, kind="video_take")
    assert [t["is_active"] for t in sorted(takes, key=lambda t: t["version"])] == [True, False]
    meta = takes[0]["meta"]
    assert meta["duration_s"] == pytest.approx(shot["duration_s"] + 1, abs=0.1)
    assert meta["tail_s"] == pytest.approx(1, abs=0.1) and meta["mode"] == "image_to_video"
    detail = wc.get(f"/api/projects/{pid}/assets/{takes[0]['id']}").json()
    assert [i["id"] for i in detail["inputs"]] == [frame]

    # Approving puts it in the film, and only one take per shot is approved.
    spare = next(t for t in takes if not t["is_active"])
    for take in (takes[0], spare):
        res = wc.post(f"/api/projects/{pid}/takes/{take['id']}/approve", json={"approved": True})
        assert res.status_code == 200 and res.json()["is_active"]
    approved = [t["id"] for t in assets(wc, pid, kind="video_take") if t["meta"].get("approved")]
    assert approved == [spare["id"]]
    assert wc.get("/api/video/wins").json() == {}  # placeholders don't teach anything


@needs_ffmpeg
def test_long_take_is_chained_and_paid_per_piece(wc, tmp_path, picture, monkeypatch):  # noqa: F811
    made = clip(tmp_path / "made.mp4", 8)
    stub = FalStub(lambda *_: video(made))
    monkeypatch.setenv("FAL_KEY", "k")
    monkeypatch.setattr(fal.VeoProvider, "open", lambda self, s: stub.session(s))
    pid = film(wc)
    shot = first_scene_shots(wc, pid)[1][0]
    wc.patch(f"/api/projects/{pid}/shots/{shot['id']}", json={"duration_s": 12})
    add_keyframe(wc, pid, shot["id"], picture)
    job = submit(wc, pid, "takes.generate", shot_id=shot["id"],
                 params={"provider": "veo", "mode": "image_to_video"})  # fmt: skip
    assert job["status"] == "succeeded", job
    assert len(stub.calls) == 2
    # The second piece starts from the first one's last frame, not from the keyframe.
    assert stub.uploads[0].name != stub.uploads[1].name and "carry" in stub.uploads[1].name
    take = assets(wc, pid, kind="video_take")[0]
    assert take["meta"]["parts"] == 2 and take["meta"]["duration_s"] >= 12.9
    assert job["actual_cost_usd"] == pytest.approx(job["estimated_cost_usd"])
    assert take["cost_usd"] == pytest.approx(job["actual_cost_usd"])


@needs_ffmpeg
def test_refused_prompts_fall_back(wc, tmp_path, picture, monkeypatch):  # noqa: F811
    made = clip(tmp_path / "made.mp4", 5)
    monkeypatch.setenv("FAL_KEY", "k")
    pid = film(wc)
    shot = next(s for s in first_scene_shots(wc, pid)[1] if s["spec"]["dialogue"])
    add_keyframe(wc, pid, shot["id"], picture)
    stub = FalStub(lambda e, a: Refusal() if "says" in a["prompt"] else video(made))
    for cls in (fal.KlingProvider, fal.SeedanceProvider, fal.VeoProvider):
        monkeypatch.setattr(cls, "open", lambda self, s: stub.session(s))

    body = {"provider": "kling", "fallback": False}
    queued = wc.post(f"/api/projects/{pid}/jobs",
                     json={"kind": "takes.generate", "shot_id": shot["id"], "params": body})  # fmt: skip
    strict = wait_for(wc, pid, queued.json()["id"])
    assert strict["status"] == "failed" and "content filter" in strict["error"]

    job = submit(wc, pid, "takes.generate", shot_id=shot["id"], params={"provider": "kling"})
    assert job["status"] == "succeeded", job
    take = assets(wc, pid, kind="video_take")[0]
    assert take["meta"]["after_refusal"] == "plainer prompt" and "says" not in take["prompt"]

    # Automatic choice may move on to another model as well.
    stub.answer = lambda e, a: video(made) if "veo" in e else Refusal()
    job = submit(wc, pid, "takes.generate", shot_id=shot["id"], params={"provider": "auto"})
    assert job["status"] == "succeeded", job
    newest = max(assets(wc, pid, kind="video_take"), key=lambda t: t["version"])
    assert newest["provider"] == "veo"


def test_available_needs_keys(wc, monkeypatch):  # noqa: F811
    monkeypatch.delenv("FAL_KEY", raising=False)
    secrets = wc.app.state.secrets
    assert registry.available(secrets, Stage.video) == ["mock-video"]
    monkeypatch.setenv("FAL_KEY", "k")
    assert {"kling", "veo", "wan-vace"} <= set(registry.available(secrets, Stage.video))


def test_change_one_thing_in_a_picture(wc, picture, monkeypatch):  # noqa: F811
    pid = film(wc)
    shot = first_scene_shots(wc, pid)[1][0]
    source = add_keyframe(wc, pid, shot["id"], picture)
    stub = FalStub(lambda *_: {"images": [{"url": f"file://{picture}"}]})
    monkeypatch.setenv("FAL_KEY", "k")
    monkeypatch.setattr(fal.NanoBananaProvider, "open", lambda self, s: stub.session(s))
    job = submit(wc, pid, "image.edit", params={
        "provider": "nano-banana", "asset_id": source, "change": "Make the coat red"})  # fmt: skip
    _, args = stub.calls[0]
    assert args["prompt"].startswith("Make the coat red.") and args["aspect_ratio"] == "auto"
    edited = next(a for a in assets(wc, pid, kind="keyframe") if a["id"] != source)
    assert job["actual_cost_usd"] == pytest.approx(0.08)
    assert not edited["is_active"] and edited["meta"]["edited_from"] == source
    assert wc.post(f"/api/projects/{pid}/assets/{edited['id']}/activate").json()["stale"] is False
