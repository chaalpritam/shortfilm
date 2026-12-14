"""ElevenLabs: final voices, sound effects and music (``ELEVENLABS_API_KEY``).

Written from the public API reference and price page (December 2026): v4 speech at $0.08 per
1,000 characters, effects at $0.12 and music at $0.15 per minute. Estimates only; a plan's
included credits can make the real cost lower.
"""

import re
from pathlib import Path
from typing import Any, ClassVar

import httpx

from shortfilm.audio.sound_providers import SoundKind, SoundProvider
from shortfilm.audio.tts import TTSProvider, Voice
from shortfilm.jobs.context import JobContext
from shortfilm.models import Stage
from shortfilm.providers.base import (
    ContentRefused,
    GeneratedFile,
    ProviderError,
    ProviderInfo,
    ProviderType,
)

KEY = "ELEVENLABS_API_KEY"
BASE = "https://api.elevenlabs.io"
SPEECH_MODEL = "eleven_v4"
NORMAL_WPM = 180
TAG = re.compile(r"^[A-Za-z ,'-]{3,40}$")


def _client(key: str) -> httpx.AsyncClient:
    return httpx.AsyncClient(base_url=BASE, headers={"xi-api-key": key}, timeout=300)


async def _call(client: httpx.AsyncClient, method: str, path: str, **kw: Any) -> httpx.Response:
    try:
        async with client:
            response = await client.request(method, path, **kw)
    except httpx.HTTPError as exc:
        raise ProviderError(f"Could not reach ElevenLabs: {exc or type(exc).__name__}") from exc
    if response.is_success:
        return response
    try:
        detail = response.json().get("detail")
    except ValueError:
        detail = response.text
    status = detail.get("status") if isinstance(detail, dict) else None
    text = detail.get("message") if isinstance(detail, dict) else str(detail)
    if response.status_code == 401:
        raise ProviderError(f"ElevenLabs refused the key or the plan has no credit left: {text}")
    if status and ("moderation" in status or "content" in status or "bad_prompt" in status):
        raise ContentRefused(f"ElevenLabs turned this down: {text}")
    raise ProviderError(f"ElevenLabs failed ({response.status_code}): {str(text)[:300]}")


class ElevenLabsVoices(TTSProvider):
    info = ProviderInfo(
        id="elevenlabs",
        name="ElevenLabs voices",
        type=ProviderType.tts,
        stages=[Stage.dialogue],
        secrets=[KEY],
        notes="Final voices that follow the script's parentheticals. Pick one per character in the "
        "Bible.",
    )
    voice_attribute = "final_voice"
    client = staticmethod(_client)  # tests replace this

    def __init__(self) -> None:
        self._voices: list[Voice] = []
        self._key = ""

    async def prepare(self, secrets: dict[str, str]) -> None:
        """Voices belong to the account, so they have to be asked for."""
        if self._voices and self._key == secrets.get(KEY):
            return
        voices: list[Voice] = []
        params: dict[str, Any] = {"page_size": 100}
        for _ in range(5):
            page = (
                await _call(self.client(secrets[KEY]), "GET", "/v2/voices", params=params)
            ).json()
            for v in page.get("voices", []):
                labels = v.get("labels") or {}
                about = ", ".join(
                    str(labels[k]) for k in ("gender", "age", "accent") if labels.get(k)
                )
                voices.append(Voice(id=v["voice_id"], name=v.get("name") or v["voice_id"],
                                    locale=about or "any"))  # fmt: skip
            if not page.get("has_more"):
                break
            params["next_page_token"] = page.get("next_page_token")
        self._voices, self._key = voices, secrets[KEY]

    def voices(self) -> list[Voice]:
        return self._voices

    def estimate(self, characters: int) -> float:
        return round(characters / 1000 * 0.08, 4)

    async def synthesize(self, text: str, voice: str, out: Path, *, rate: int | None = None,
                         direction: str | None = None, secrets: dict[str, str] | None = None) -> Path:  # fmt: skip
        tag = (direction or "").strip("() ")
        body: dict[str, Any] = {
            "text": f"[{tag}] {text}" if TAG.match(tag) else text,
            "model_id": SPEECH_MODEL,
        }
        if rate:
            body["voice_settings"] = {"speed": round(min(max(rate / NORMAL_WPM, 0.75), 1.2), 2)}
        response = await _call(self.client((secrets or {})[KEY]), "POST", f"/v1/text-to-speech/{voice}",
                               json=body, params={"output_format": "mp3_44100_128"})  # fmt: skip
        path = out.with_suffix(".mp3")
        path.write_bytes(response.content)
        return path


class ElevenLabsSounds(SoundProvider):
    info = ProviderInfo(
        id="elevenlabs-sound",
        name="ElevenLabs effects and music",
        type=ProviderType.sound,
        stages=[Stage.sound],
        modes=["sfx", "music"],
        secrets=[KEY],
        notes="Describe an effect (up to 30 s) or a piece of music (3 s to 10 minutes).",
    )
    client = staticmethod(_client)
    LIMITS: ClassVar = {"sfx": (0.5, 30.0), "music": (3.0, 600.0)}

    def estimate(self, kind: SoundKind, duration_s: float) -> float:
        low, high = self.LIMITS[kind]
        minutes = min(max(duration_s, low), high) / 60
        return round(minutes * (0.15 if kind == "music" else 0.12), 4)

    async def generate(self, kind: SoundKind, prompt: str, duration_s: float, loop: bool, ctx: JobContext,
                       secrets: dict[str, str]) -> GeneratedFile:  # fmt: skip
        low, high = self.LIMITS[kind]
        seconds = min(max(duration_s, low), high)
        if kind == "music":
            path, model = "/v1/music", "music_v1"
            body = {"prompt": prompt, "music_length_ms": round(seconds * 1000), "model_id": model,
                    "force_instrumental": True}  # fmt: skip
        else:
            path, model = "/v1/sound-generation", "eleven_text_to_sound_v2"
            body = {"text": prompt, "duration_seconds": seconds, "loop": loop, "model_id": model}
        response = await _call(self.client(secrets[KEY]), "POST", path, json=body)
        out = ctx.workdir / f"{kind}.mp3"
        out.write_bytes(response.content)
        return GeneratedFile(path=out, mime_type="audio/mpeg", model=model,
                             cost_usd=self.estimate(kind, duration_s))  # fmt: skip
