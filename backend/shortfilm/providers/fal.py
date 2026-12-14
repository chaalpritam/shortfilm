"""Image, video and lip-sync models served by fal.ai: one key (``FAL_KEY``) covers them all.

Endpoints, inputs and prices were read from each model's public page (``fal.ai/models/<id>``)
in December 2026. Prices are estimates: fal bills the account, and it can change them.

Files are uploaded to fal for a day, then expire. Cancelling a job cancels the request, but a
request that had already started may still be billed.
"""

import asyncio
import math
from pathlib import Path
from typing import Any

import httpx

from shortfilm.jobs.context import JobContext
from shortfilm.models import QualityMode, Stage
from shortfilm.providers.base import (
    ContentRefused,
    GeneratedFile,
    ImageMode,
    ImageProvider,
    ImageRequest,
    Provider,
    ProviderError,
    ProviderInfo,
    ProviderType,
    VideoMode,
    VideoProvider,
    VideoRequest,
)

KEY = "FAL_KEY"
UPLOAD_LIFETIME = "1d"
EXT = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp", "video/mp4": ".mp4"}


# ---------- talking to fal ----------


class FalSession:
    """Uploads, queue requests and downloads for one job. Tests swap in a stub client."""

    def __init__(self, key: str, client: Any = None, download: Any = None):
        self._client = client or _default_client(key)
        self._download = download or _download
        self._uploads: dict[Path, str] = {}

    async def upload(self, path: Path) -> str:
        if path not in self._uploads:
            try:
                self._uploads[path] = await self._client.upload_file(
                    path, lifecycle=_storage_settings()
                )
            except Exception as exc:
                raise _problem(exc, "fal upload") from exc
        return self._uploads[path]

    async def run(self, endpoint: str, arguments: dict[str, Any]) -> dict[str, Any]:
        arguments = {k: v for k, v in arguments.items() if v is not None}
        try:
            handle = await self._client.submit(endpoint, arguments)
            try:
                async for _ in handle.iter_events(interval=2.0):
                    pass
                return await handle.get()
            except asyncio.CancelledError:
                # Don't leave a request running (and billing) that nobody is waiting for.
                await asyncio.shield(handle.cancel())
                raise
        except Exception as exc:
            raise _problem(exc, endpoint) from exc

    async def save(self, media: dict[str, Any] | None, out: Path, fallback_mime: str) -> Path:
        if not media or not media.get("url"):
            raise ProviderError("fal finished but returned no file")
        ext = EXT.get((media.get("content_type") or fallback_mime).split(";")[0], out.suffix)
        path = out.with_suffix(ext)
        await self._download(media["url"], path)
        return path


def _default_client(key: str) -> Any:
    import fal_client

    return fal_client.AsyncClient(key=key)


def _storage_settings() -> Any:
    from fal_client.client import StorageSettings

    return StorageSettings(expires_in=UPLOAD_LIFETIME)


async def _download(url: str, out: Path) -> None:
    async with (
        httpx.AsyncClient(timeout=300, follow_redirects=True) as http,
        http.stream("GET", url) as response,
    ):
        response.raise_for_status()
        with out.open("wb") as fh:
            async for chunk in response.aiter_bytes():
                fh.write(chunk)


def _problem(exc: Exception, where: str) -> ProviderError:
    """A readable error, with content refusals told apart from everything else."""
    if isinstance(exc, ProviderError):
        return exc
    detail = getattr(exc, "message", None)
    status = getattr(exc, "status_code", None)
    items = detail if isinstance(detail, list) else []
    types = {i.get("type") for i in items if isinstance(i, dict)} | {
        getattr(exc, "error_type", None)
    }
    text = "; ".join(str(i.get("msg", i)) for i in items if isinstance(i, dict)) or str(exc)
    if "content_policy_violation" in types:
        return ContentRefused(f"The content filter turned this down: {text}")
    if status in (401, 403):
        return ProviderError(f"fal.ai refused the key or the account has no credit: {text}")
    if status == 429:
        return ProviderError("fal.ai is rate-limiting this account; try again in a minute")
    return ProviderError(f"{where} failed: {text or type(exc).__name__}")


def nearest_aspect(width: int, height: int, options: list[str]) -> str:
    def distance(option: str) -> float:
        w, h = (float(x) for x in option.split(":"))
        return abs(math.log((w / h) / (width / height)))

    return min(options, key=distance)


class _Fal(Provider):
    # Tests replace this with a stub.
    def open(self, secrets: dict[str, str]) -> FalSession:
        return FalSession(secrets[KEY])


# ---------- images ----------


IMAGE_ASPECTS = ["21:9", "16:9", "3:2", "4:3", "5:4", "1:1", "4:5", "3:4", "2:3", "9:16"]


class NanoBananaProvider(_Fal, ImageProvider):
    info = ProviderInfo(
        id="nano-banana",
        name="Nano Banana 2 (fal.ai)",
        type=ProviderType.image,
        stages=[Stage.storyboard, Stage.lookdev, Stage.keyframes],
        modes=[ImageMode.text_to_image, ImageMode.reference_images, ImageMode.edit],
        secrets=[KEY],
        notes="Follows several reference images at once: best for keeping faces the same.",
    )

    def _price(self, quality: QualityMode) -> tuple[str, float]:
        return ("2K", 0.12) if quality == QualityMode.final else ("1K", 0.08)

    def estimate(self, req: ImageRequest) -> float:
        return req.count * self._price(req.quality)[1]

    async def generate(
        self, req: ImageRequest, ctx: JobContext, secrets: dict[str, str]
    ) -> list[GeneratedFile]:
        fal = self.open(secrets)
        resolution, price = self._price(req.quality)
        # The composition frame goes first; the prompt says what it is for.
        pictures = [p for p in (req.control_image, *req.reference_images) if p]
        prompt = req.prompt
        if req.control_image and req.mode != ImageMode.edit:
            prompt += (
                " The first reference image is a grey 3D layout: copy its framing, camera angle "
                "and where each person stands, not its materials or colours."
            )
        if req.negative_prompt:
            prompt += f" Avoid: {req.negative_prompt}."
        arguments: dict[str, Any] = {
            "prompt": prompt,
            "num_images": min(req.count, 4),
            "resolution": resolution,
            "seed": req.seed,
            "output_format": "png",
            "aspect_ratio": "auto"
            if req.mode == ImageMode.edit
            else nearest_aspect(req.width, req.height, IMAGE_ASPECTS),
        }
        endpoint = "fal-ai/nano-banana-2"
        if pictures:
            endpoint += "/edit"
            arguments["image_urls"] = [await fal.upload(p) for p in pictures]
        out: list[GeneratedFile] = []
        while len(out) < req.count:
            arguments["num_images"] = min(req.count - len(out), 4)
            result = await fal.run(endpoint, arguments)
            images = result.get("images") or []
            if not images:
                raise ProviderError("Nano Banana returned no images")
            for image in images:
                path = await fal.save(image, ctx.workdir / f"nb_{len(out)}.png", "image/png")
                out.append(GeneratedFile(path=path, mime_type=image.get("content_type") or "image/png",
                                         seed=req.seed, model=endpoint, cost_usd=price))  # fmt: skip
        return out


class FluxDepthProvider(_Fal, ImageProvider):
    info = ProviderInfo(
        id="flux",
        name="FLUX depth control (fal.ai)",
        type=ProviderType.image,
        stages=[Stage.storyboard, Stage.keyframes],
        modes=[ImageMode.control],
        secrets=[KEY],
        notes="Locks the composition to the blockout's depth. Ignores character sheets, so faces "
        "will vary: use it when framing matters more than identity.",
    )
    PRICE_PER_MP = 0.05

    def estimate(self, req: ImageRequest) -> float:
        megapixels = math.ceil(req.width * req.height / 1_000_000)
        return req.count * megapixels * self.PRICE_PER_MP

    async def generate(
        self, req: ImageRequest, ctx: JobContext, secrets: dict[str, str]
    ) -> list[GeneratedFile]:
        if req.control_image is None:
            raise ProviderError("FLUX depth needs the shot's blockout: render it first")
        fal = self.open(secrets)
        endpoint = "fal-ai/flux-pro/v1/depth"
        each = self.estimate(req.model_copy(update={"count": 1}))
        out: list[GeneratedFile] = []
        while len(out) < req.count:
            result = await fal.run(endpoint, {
                "prompt": req.prompt, "control_image_url": await fal.upload(req.control_image),
                "image_size": {"width": req.width, "height": req.height},
                "num_images": min(req.count - len(out), 4), "seed": req.seed, "output_format": "png",
            })  # fmt: skip
            images = result.get("images") or []
            if not images:
                raise ProviderError("FLUX returned no images")
            for image in images:
                path = await fal.save(image, ctx.workdir / f"flux_{len(out)}.png", "image/png")
                out.append(GeneratedFile(path=path, mime_type=image.get("content_type") or "image/png",
                                         seed=result.get("seed"), model=endpoint, cost_usd=each))  # fmt: skip
        return out


# ---------- video ----------


class _FalVideo(_Fal, VideoProvider):
    """One generation = one request; subclasses say which endpoint, inputs and price."""

    def endpoint(self, req: VideoRequest) -> str:
        raise NotImplementedError

    def rate(self, req: VideoRequest) -> float:
        """Dollars per second of video."""
        raise NotImplementedError

    async def arguments(self, req: VideoRequest, fal: FalSession) -> dict[str, Any]:
        raise NotImplementedError

    def estimate(self, req: VideoRequest) -> float:
        return round(self.clip_length(req.duration_s) * self.rate(req), 4)

    async def generate(
        self, req: VideoRequest, ctx: JobContext, secrets: dict[str, str]
    ) -> list[GeneratedFile]:
        fal = self.open(secrets)
        endpoint = self.endpoint(req)
        result = await fal.run(endpoint, await self.arguments(req, fal))
        path = await fal.save(
            result.get("video"), ctx.workdir / f"{self.info.id}_take.mp4", "video/mp4"
        )
        return [GeneratedFile(path=path, mime_type="video/mp4", seed=result.get("seed"),
                              model=endpoint, cost_usd=self.estimate(req))]  # fmt: skip


def _resolution(req: VideoRequest) -> str:
    return "1080p" if req.quality == QualityMode.final else "720p"


class SeedanceProvider(_FalVideo):
    info = ProviderInfo(
        id="seedance",
        name="Seedance 2.0 (fal.ai)",
        type=ProviderType.video,
        stages=[Stage.video],
        modes=[VideoMode.image_to_video, VideoMode.first_last_frame, VideoMode.text_to_video],
        secrets=[KEY],
        durations_s=[float(n) for n in range(4, 16)],
        max_duration_s=15,
        notes="Strong motion and camera work; up to 15 s, first and last frame. Draft quality uses "
        "the cheaper Fast version.",
    )

    def endpoint(self, req: VideoRequest) -> str:
        tier = "" if req.quality == QualityMode.final else "/fast"
        kind = "text-to-video" if req.mode == VideoMode.text_to_video else "image-to-video"
        return f"bytedance/seedance-2.0{tier}/{kind}"

    def rate(self, req: VideoRequest) -> float:
        return 0.682 if req.quality == QualityMode.final else 0.2419

    async def arguments(self, req: VideoRequest, fal: FalSession) -> dict[str, Any]:
        options = ["21:9", "16:9", "4:3", "1:1", "3:4", "9:16"]
        return {
            "prompt": req.prompt, "duration": str(int(self.clip_length(req.duration_s))),
            "resolution": _resolution(req), "generate_audio": req.with_audio,
            "aspect_ratio": nearest_aspect(req.width, req.height, options),
            **await _frames(req, fal, "image_url", "end_image_url"),
        }  # fmt: skip


class KlingProvider(_FalVideo):
    info = ProviderInfo(
        id="kling",
        name="Kling 3 Pro (fal.ai)",
        type=ProviderType.video,
        stages=[Stage.video],
        modes=[VideoMode.image_to_video, VideoMode.first_last_frame, VideoMode.text_to_video],
        secrets=[KEY],
        durations_s=[float(n) for n in range(3, 16)],
        max_duration_s=15,
        notes="Natural faces and small performances; 3 to 15 s, first and last frame.",
    )

    def endpoint(self, req: VideoRequest) -> str:
        kind = "text-to-video" if req.mode == VideoMode.text_to_video else "image-to-video"
        return f"fal-ai/kling-video/v3/pro/{kind}"

    def rate(self, req: VideoRequest) -> float:
        return 0.168 if req.with_audio else 0.112

    async def arguments(self, req: VideoRequest, fal: FalSession) -> dict[str, Any]:
        arguments = {
            "prompt": req.prompt, "duration": str(int(self.clip_length(req.duration_s))),
            "generate_audio": req.with_audio, "negative_prompt": req.negative_prompt or None,
            **await _frames(req, fal, "start_image_url", "end_image_url"),
        }  # fmt: skip
        if req.mode == VideoMode.text_to_video:
            options = ["16:9", "9:16", "1:1"]
            arguments["aspect_ratio"] = nearest_aspect(req.width, req.height, options)
        return arguments


class VeoProvider(_FalVideo):
    info = ProviderInfo(
        id="veo",
        name="Veo 3.1 (fal.ai)",
        type=ProviderType.video,
        stages=[Stage.video],
        modes=[VideoMode.image_to_video, VideoMode.first_last_frame, VideoMode.text_to_video],
        secrets=[KEY],
        durations_s=[4, 6, 8],
        max_duration_s=8,
        aspect_ratios=["16:9", "9:16"],
        notes="Landscapes, light and weather; 4, 6 or 8 s, only 16:9 or 9:16. Draft quality uses "
        "the cheaper Fast version.",
    )

    def endpoint(self, req: VideoRequest) -> str:
        base = "fal-ai/veo3.1" + ("" if req.quality == QualityMode.final else "/fast")
        return base + {
            VideoMode.image_to_video: "/image-to-video",
            VideoMode.first_last_frame: "/first-last-frame-to-video",
        }.get(req.mode, "")

    def rate(self, req: VideoRequest) -> float:
        if req.quality == QualityMode.final:
            return 0.40 if req.with_audio else 0.20
        return 0.15 if req.with_audio else 0.10

    async def arguments(self, req: VideoRequest, fal: FalSession) -> dict[str, Any]:
        first = "first_frame_url" if req.mode == VideoMode.first_last_frame else "image_url"
        return {
            "prompt": req.prompt, "duration": f"{int(self.clip_length(req.duration_s))}s",
            "resolution": _resolution(req), "generate_audio": req.with_audio, "seed": req.seed,
            "negative_prompt": req.negative_prompt or None,
            "aspect_ratio": nearest_aspect(req.width, req.height, self.info.aspect_ratios),
            **await _frames(req, fal, first, "last_frame_url"),
        }  # fmt: skip


async def _frames(req: VideoRequest, fal: FalSession, first: str, last: str) -> dict[str, str]:
    """Uploaded start and end frames under the names this endpoint uses."""
    if req.mode == VideoMode.text_to_video:
        return {}
    if req.first_frame is None:
        raise ProviderError("This mode starts from a keyframe: make or upload one first")
    frames = {first: await fal.upload(req.first_frame)}
    if req.mode == VideoMode.first_last_frame:
        if req.last_frame is None:
            raise ProviderError("First and last frame needs a last keyframe")
        frames[last] = await fal.upload(req.last_frame)
    return frames


class WanVaceProvider(_FalVideo):
    """Depth control: the blockout's own movement and camera, dressed from the keyframe."""

    MAX_FRAMES = 241
    info = ProviderInfo(
        id="wan-vace",
        name="Wan VACE depth control (fal.ai)",
        type=ProviderType.video,
        stages=[Stage.video],
        modes=[VideoMode.video_to_video],
        secrets=[KEY],
        max_duration_s=8,  # 241 frames at up to 30 fps
        notes="Follows the blockout's depth frame by frame: exact blocking and camera, 720p.",
    )

    def endpoint(self, req: VideoRequest) -> str:
        return "fal-ai/wan-vace-14b/depth"

    def rate(self, req: VideoRequest) -> float:
        return 0.08 * req.fps / 16  # billed per 16 frames

    async def arguments(self, req: VideoRequest, fal: FalSession) -> dict[str, Any]:
        if req.control_video is None:
            raise ProviderError("Wan VACE needs the shot's blockout depth: render it first")
        return {
            "prompt": req.prompt, "video_url": await fal.upload(req.control_video),
            "negative_prompt": req.negative_prompt or None, "seed": req.seed,
            "match_input_num_frames": True, "match_input_frames_per_second": True,
            "resolution": "720p", "aspect_ratio": "auto", "preprocess": False,
            "first_frame_url": await fal.upload(req.first_frame) if req.first_frame else None,
            "last_frame_url": await fal.upload(req.last_frame) if req.last_frame else None,
            "ref_image_urls": [await fal.upload(p) for p in req.reference_images[:3]] or None,
        }  # fmt: skip


# ---------- lip-sync ----------


class SyncLipsyncProvider(_Fal):
    """Redraws the mouth in a finished take so it speaks a recorded line."""

    info = ProviderInfo(
        id="sync-lipsync",
        name="Sync Lipsync 2 (fal.ai)",
        type=ProviderType.lipsync,
        stages=[Stage.lipsync],
        secrets=[KEY],
        notes="Matches the mouth in a take to the final dialogue. One visible speaker works best.",
    )

    def estimate(self, duration_s: float, quality: QualityMode) -> float:
        per_minute = 3.0 * (1.67 if quality == QualityMode.final else 1)
        return round(duration_s / 60 * per_minute, 4)

    async def sync(
        self, video: Path, audio: Path, duration_s: float, quality: QualityMode, ctx: JobContext,
        secrets: dict[str, str],
    ) -> GeneratedFile:  # fmt: skip
        fal = self.open(secrets)
        endpoint = "fal-ai/sync-lipsync/v2"
        model = "lipsync-2-pro" if quality == QualityMode.final else "lipsync-2"
        result = await fal.run(endpoint, {
            "video_url": await fal.upload(video), "audio_url": await fal.upload(audio),
            "model": model, "sync_mode": "cut_off",
        })  # fmt: skip
        path = await fal.save(result.get("video"), ctx.workdir / "lipsync.mp4", "video/mp4")
        return GeneratedFile(path=path, mime_type="video/mp4", model=model,
                             cost_usd=self.estimate(duration_s, quality))  # fmt: skip
