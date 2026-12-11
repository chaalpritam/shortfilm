"""Offline placeholder providers built on FFmpeg.

They let the whole pipeline run with no API keys and no spend: images are seeded gradients,
videos are a slow push-in on the first frame (or moving gradients without one).
"""

import asyncio
import random
import shutil

from shortfilm.jobs.context import JobContext
from shortfilm.models import Stage
from shortfilm.providers.base import (
    GeneratedFile,
    ImageMode,
    ImageProvider,
    ImageRequest,
    ProviderError,
    ProviderInfo,
    ProviderType,
    VideoMode,
    VideoProvider,
    VideoRequest,
)


async def run_ffmpeg(*args: str) -> None:
    if shutil.which("ffmpeg") is None:
        raise ProviderError("ffmpeg is not installed (brew install ffmpeg)")
    proc = await asyncio.create_subprocess_exec(
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )  # fmt: skip
    _, stderr = await proc.communicate()
    if proc.returncode != 0:
        raise ProviderError(f"ffmpeg failed: {stderr.decode(errors='replace')[-500:]}")


def _even(n: int) -> int:
    return max(2, n - n % 2)


class MockImageProvider(ImageProvider):
    info = ProviderInfo(
        id="mock-image",
        name="Mock images (offline)",
        type=ProviderType.image,
        stages=[Stage.storyboard, Stage.lookdev, Stage.keyframes],
        modes=[m.value for m in ImageMode],
        notes="Seeded gradient placeholders via FFmpeg. Free; for testing the pipeline.",
    )

    def estimate(self, req: ImageRequest) -> float:
        return 0.0

    async def generate(self, req: ImageRequest, ctx: JobContext, secrets) -> list[GeneratedFile]:
        base_seed = req.seed if req.seed is not None else random.randrange(1 << 30)
        size = f"{_even(req.width)}x{_even(req.height)}"
        out: list[GeneratedFile] = []
        for i in range(req.count):
            seed = base_seed + i
            path = ctx.workdir / f"mock_image_{seed}.png"
            await run_ffmpeg(
                "-f", "lavfi", "-i", f"gradients=s={size}:seed={seed}:n=4",
                "-frames:v", "1", str(path),
            )  # fmt: skip
            out.append(GeneratedFile(path=path, mime_type="image/png", seed=seed, model="mock"))
        return out


class MockVideoProvider(VideoProvider):
    info = ProviderInfo(
        id="mock-video",
        name="Mock video (offline)",
        type=ProviderType.video,
        stages=[Stage.video],
        modes=[VideoMode.text_to_video, VideoMode.image_to_video],
        max_duration_s=30,
        notes="Push-in on the first frame, or moving gradients. Free; for testing.",
    )

    def estimate(self, req: VideoRequest) -> float:
        return 0.0

    async def generate(self, req: VideoRequest, ctx: JobContext, secrets) -> list[GeneratedFile]:
        seed = req.seed if req.seed is not None else random.randrange(1 << 30)
        w, h = _even(req.width), _even(req.height)
        frames = max(1, round(req.duration_s * req.fps))
        path = ctx.workdir / f"mock_video_{seed}.mp4"
        encode = ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-r", str(req.fps), str(path)]
        if req.first_frame:
            zoom = f"zoompan=z='min(zoom+0.0015,1.25)':d={frames}:s={w}x{h}:fps={req.fps}"
            await run_ffmpeg(
                "-loop", "1", "-i", str(req.first_frame),
                "-vf", f"scale={w * 2}:{h * 2},{zoom}", "-frames:v", str(frames), *encode,
            )  # fmt: skip
        else:
            await run_ffmpeg(
                "-f", "lavfi",
                "-i", f"gradients=s={w}x{h}:seed={seed}:speed=0.02:r={req.fps}",
                "-frames:v", str(frames), *encode,
            )  # fmt: skip
        return [GeneratedFile(path=path, mime_type="video/mp4", seed=seed, model="mock")]
