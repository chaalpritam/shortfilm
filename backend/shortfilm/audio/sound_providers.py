"""What can make a sound: the interface, and background beds made offline with FFmpeg.

Kept apart from the ``sound.generate`` job because the provider registry imports this.
"""

import asyncio
from abc import abstractmethod
from typing import Literal

from shortfilm.blockout.passes import _ffmpeg
from shortfilm.jobs.context import JobContext
from shortfilm.models import Stage
from shortfilm.providers.base import GeneratedFile, Provider, ProviderInfo, ProviderType

SoundKind = Literal["sfx", "music"]


class SoundProvider(Provider):
    @abstractmethod
    def estimate(self, kind: SoundKind, duration_s: float) -> float: ...

    @abstractmethod
    async def generate(self, kind: SoundKind, prompt: str, duration_s: float, loop: bool, ctx: JobContext,
                       secrets: dict[str, str]) -> GeneratedFile: ...  # fmt: skip


# Beds built from filtered noise and slow swells. Words that pick each, then (FFmpeg source,
# filters). They are background, not foley: nobody will mistake the drone for a score.
BEDS: dict[str, tuple[tuple[str, ...], str, str]] = {
    "Rain": (("rain", "storm", "drizzle", "shower"), "anoisesrc=c=pink:a=0.5",
             "highpass=f=900,lowpass=f=9000,tremolo=f=0.2:d=0.15"),
    "Wind": (("wind", "desert", "mountain", "gale"), "anoisesrc=c=brown:a=0.9",
             "bandpass=f=420:width_type=o:w=1.6,tremolo=f=0.13:d=0.7,volume=4dB"),
    "Sea": (("sea", "ocean", "beach", "wave", "shore"), "anoisesrc=c=pink:a=0.6",
            "lowpass=f=2400,tremolo=f=0.11:d=0.85"),
    "City": (("city", "street", "traffic", "road", "highway"), "anoisesrc=c=brown:a=0.9",
             "highpass=f=45,lowpass=f=420,tremolo=f=0.1:d=0.35,volume=4dB"),
    "Machine hum": (("hum", "fridge", "neon", "engine", "machine", "ship", "fluorescent"),
                    "aevalsrc=0.12*sin(2*PI*60*t)+0.07*sin(2*PI*120*t)+0.03*sin(2*PI*240*t)",
                    "tremolo=f=0.3:d=0.1"),
    "Night drone": (("drone", "tension", "dread", "score", "music", "eerie"),
                    ("aevalsrc=0.14*sin(2*PI*55*t)+0.09*sin(2*PI*82.6*t)+0.06*sin(2*PI*110.4*t)"
                    "+0.04*sin(2*PI*164.2*t)"), "tremolo=f=0.1:d=0.5,lowpass=f=600,aecho=0.8:0.7:400:0.3"),
    "Room tone": (("room", "tone", "interior", "quiet", "silence", "office", "kitchen"),
                  "anoisesrc=c=brown:a=0.35", "lowpass=f=700"),
}  # fmt: skip


def pick_bed(prompt: str) -> str:
    """The bed whose words the prompt mentions; room tone suits anything else."""
    words = prompt.lower()
    return next(
        (name for name, (keys, _, _) in BEDS.items() if any(k in words for k in keys)), "Room tone"
    )


class AmbienceProvider(SoundProvider):
    info = ProviderInfo(
        id="ambience",
        name="Background beds (offline)",
        type=ProviderType.sound,
        stages=[Stage.sound],
        modes=["sfx", "music"],
        preferred=True,
        notes="Rain, wind, sea, city, hum, room tone and a low drone, made on this Mac. Free.",
    )

    def estimate(self, kind: SoundKind, duration_s: float) -> float:
        return 0.0

    async def generate(self, kind: SoundKind, prompt: str, duration_s: float, loop: bool, ctx: JobContext,
                       secrets: dict[str, str]) -> GeneratedFile:  # fmt: skip
        name = "Night drone" if kind == "music" else pick_bed(prompt)
        _, source, filters = BEDS[name]
        out = ctx.workdir / "bed.m4a"
        # Two different halves make it stereo; the ends are soft so a loop doesn't click.
        left = f"{source}:seed=1" if source.startswith("anoisesrc") else source
        right = f"{source}:seed=2" if source.startswith("anoisesrc") else source
        rate = ":r=48000" if source.startswith("anoisesrc") else ":s=48000"
        fade = min(0.4, duration_s / 4)
        await asyncio.to_thread(_ffmpeg, [
            "-f", "lavfi", "-i", left + rate, "-f", "lavfi", "-i", right + rate, "-filter_complex",
            (f"[0:a]{filters}[l];[1:a]{filters}[r];[l][r]join=inputs=2:channel_layout=stereo,"
             f"atrim=duration={duration_s:.3f},afade=t=in:d={fade:.3f},"
             f"afade=t=out:st={duration_s - fade:.3f}:d={fade:.3f}[out]"),
            "-map", "[out]", "-c:a", "aac", "-b:a", "160k", str(out),
        ])  # fmt: skip
        return GeneratedFile(path=out, mime_type="audio/mp4", model=name)
