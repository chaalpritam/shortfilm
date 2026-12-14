"""Text to speech for scratch dialogue.

Scratch dialogue exists to time the cut: shot lengths come from real line readings, and the
animatic plays them. The built-in provider uses macOS's own voices (``say``): free, offline,
no key. Final voices (ElevenLabs etc.) come in Phase 6.
"""

import asyncio
import re
import shutil
import subprocess
from abc import abstractmethod
from functools import lru_cache
from pathlib import Path

from pydantic import BaseModel

from shortfilm.models import Stage
from shortfilm.providers.base import Provider, ProviderError, ProviderInfo, ProviderType


class Voice(BaseModel):
    id: str
    name: str
    locale: str


class TTSProvider(Provider):
    # Where the Bible keeps each character's voice for this provider.
    voice_attribute = "voice"

    async def prepare(self, secrets: dict[str, str]) -> None:
        """Called before anything else in a job, e.g. to fetch the account's voices."""

    @abstractmethod
    def voices(self) -> list[Voice]: ...

    @abstractmethod
    def estimate(self, characters: int) -> float: ...

    def cast(self, index: int) -> str:
        """Default voice for the ``index``-th character of the project."""
        voices = [v.id for v in self.voices()]
        if not voices:
            raise ProviderError("No voices available")
        return voices[index % len(voices)]

    @abstractmethod
    async def synthesize(
        self,
        text: str,
        voice: str,
        out: Path,
        *,
        rate: int | None = None,
        direction: str | None = None,
        secrets: dict[str, str] | None = None,
    ) -> Path:
        """Write speech to ``out`` (any format FFmpeg reads).

        ``direction`` is the script's parenthetical, for voices that can act on it.
        """


# Natural-sounding English voices, ordered so neighbours in a cast sound different.
# Novelty voices (Bubbles, Organ, Zarvox…) are never auto-cast.
CAST_ORDER = [
    "Samantha", "Daniel", "Karen", "Rishi", "Moira", "Reed (English (US))", "Tessa",
    "Eddy (English (UK))", "Flo (English (US))", "Rocko (English (US))", "Shelley (English (UK))",
    "Sandy (English (US))", "Aman", "Tara", "Grandpa (English (US))", "Grandma (English (UK))",
]  # fmt: skip
NOVELTY = {"Bad News", "Bahh", "Bells", "Boing", "Bubbles", "Cellos", "Good News", "Jester",
           "Organ", "Superstar", "Trinoids", "Whisper", "Wobble", "Zarvox"}  # fmt: skip
LINE = re.compile(r"^(?P<name>.+?)\s{2,}(?P<locale>[a-z]{2}_[A-Z]{2})\s+#")


@lru_cache(maxsize=1)
def _installed_voices() -> tuple[Voice, ...]:
    try:
        out = subprocess.run(["say", "-v", "?"], capture_output=True, text=True, timeout=30,
                             check=False).stdout  # fmt: skip
    except (OSError, subprocess.TimeoutExpired):
        return ()
    voices = []
    for line in out.splitlines():
        if (m := LINE.match(line)) and m["name"].strip() not in NOVELTY:
            name = m["name"].strip()
            voices.append(Voice(id=name, name=name, locale=m["locale"]))
    return tuple(voices)


class MacSayProvider(TTSProvider):
    info = ProviderInfo(
        id="macos-say",
        name="Mac voices (offline)",
        type=ProviderType.tts,
        stages=[Stage.dialogue],
        notes="The voices built into macOS. Free and instant; good enough to time the cut.",
    )

    def problem(self) -> str | None:
        if shutil.which("say") is None:
            return "Only available on macOS"
        if not self.voices():
            return "No English voices installed (System Settings → Accessibility → Spoken Content)"
        return None

    def voices(self) -> list[Voice]:
        return [v for v in _installed_voices() if v.locale.startswith("en_")]

    def cast(self, index: int) -> str:
        """Default voice for the ``index``-th character of the project."""
        names = {v.id for v in self.voices()}
        ordered = [v for v in CAST_ORDER if v in names] or sorted(names)
        if not ordered:
            raise ProviderError("No voices available")
        return ordered[index % len(ordered)]

    def estimate(self, characters: int) -> float:
        return 0.0

    async def synthesize(
        self,
        text: str,
        voice: str,
        out: Path,
        *,
        rate: int | None = None,
        direction: str | None = None,
        secrets: dict[str, str] | None = None,
    ) -> Path:
        if voice not in {v.id for v in _installed_voices()}:
            raise ProviderError(f"Voice {voice!r} is not installed")
        script = out.with_suffix(".txt")
        script.write_text(text)  # via a file, so a line like "-- no!" is never an option
        args = ["say", "-v", voice, "-o", str(out.with_suffix(".aiff")), "-f", str(script)]
        if rate:
            args += ["-r", str(rate)]
        proc = await asyncio.create_subprocess_exec(
            *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
        )
        _, err = await proc.communicate()
        if proc.returncode != 0:
            raise ProviderError(f"say failed: {err.decode(errors='replace')[-300:]}")
        return out.with_suffix(".aiff")


# Words-per-minute for a delivery hinted by the parenthetical.
RATES = [
    (("whisper", "quiet", "softly", "barely", "hushed", "murmur"), 150),
    (("shout", "yell", "scream", "angry", "furious", "urgent", "fast"), 215),
    (("slow", "tired", "drunk", "sad", "beat"), 160),
]


def rate_for(parenthetical: str | None) -> int | None:
    text = (parenthetical or "").lower()
    return next((rate for words, rate in RATES if any(w in text for w in words)), None)
