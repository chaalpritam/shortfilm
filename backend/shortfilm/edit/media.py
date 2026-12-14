"""FFmpeg work for the final film: shot segments, colour matching, joins and the sound mix."""

import json
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image, ImageStat

from shortfilm.blockout.job import _font, _label_filter
from shortfilm.blockout.passes import _ffmpeg
from shortfilm.providers.base import ProviderError

# Segments are only ever an in-between file: near-lossless, quick to write.
SEGMENT = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "12", "-pix_fmt", "yuv420p"]
CRF = {"draft": "21", "final": "17", "4k": "18"}
SPILL_S = 0.75  # a line may run this far past its shot's cut
LOUD = re.compile(r"\{[^{}]*\"input_i\"[^{}]*\}", re.DOTALL)


@dataclass
class Segment:
    """One shot's picture: ``frames`` long, ready to be joined."""

    path: Path | None  # None = slate
    still: bool
    start_s: float
    frames: int
    label: str | None = None  # drawn on shots that aren't finished
    grade: "Grade | None" = None
    deflicker: bool = False
    smooth_from_fps: float | None = None
    fade_in_s: float = 0.0
    fade_out_s: float = 0.0


@dataclass
class Grade:
    """Per-channel gain and offset that moves one picture's colours towards another's."""

    gain: tuple[float, float, float]
    offset: tuple[float, float, float]

    def filter(self) -> str:
        channels = ":".join(
            f"{c}='clip(val*{g:.4f}+{o:.3f},0,255)'"
            for c, g, o in zip("rgb", self.gain, self.offset, strict=True)
        )
        return f"format=gbrp,lutrgb={channels}"


def colour_stats(images: list[Image.Image]) -> tuple[list[float], list[float]]:
    """Mean and spread per channel, over all the pictures."""
    stats = [ImageStat.Stat(i.convert("RGB").resize((96, 54))) for i in images]
    n = len(stats)
    return ([sum(s.mean[c] for s in stats) / n for c in range(3)],
            [sum(s.stddev[c] for s in stats) / n for c in range(3)])  # fmt: skip


def match_grade(picture: tuple[list[float], list[float]], target: tuple[list[float], list[float]],
                strength: float) -> Grade | None:  # fmt: skip
    """Close the gap between two pictures' colours by ``strength``, within safe limits.

    The limits keep a close-up on a white shirt from being crushed to match a dark wide shot.
    """
    gains, offsets = [], []
    for mean, spread, to_mean, to_spread in zip(*picture, *target, strict=True):
        gain = 1 + (min(max((to_spread + 6) / (spread + 6), 0.75), 1.35) - 1) * strength
        goal = mean + min(max(to_mean - mean, -45), 45) * strength
        gains.append(gain)
        offsets.append(goal - mean * gain)
    if all(abs(g - 1) < 0.01 and abs(m * g + o - m) < 1 for g, o, m in
           zip(gains, offsets, picture[0], strict=True)):  # fmt: skip
        return None
    return Grade(tuple(gains), tuple(offsets))


def sample(path: Path, folder: Path, *, still: bool, at: list[float]) -> list[Image.Image]:
    """A few small frames from a clip, or the picture itself."""
    if still:
        with Image.open(path) as img:
            return [img.convert("RGB")]
    out = []
    for i, t in enumerate(at):
        frame = folder / f"sample_{i}.png"
        proc = subprocess.run(
            ["ffmpeg", "-v", "error", "-y", "-ss", f"{t:.3f}", "-i", str(path), "-frames:v", "1",
             "-vf", "scale=192:-2", str(frame)], capture_output=True, check=False)  # fmt: skip
        if proc.returncode == 0 and frame.exists():
            with Image.open(frame) as img:
                out.append(img.convert("RGB"))
            frame.unlink()
    return out


def probe(path: Path) -> dict:
    """Frame rate and whether there is sound."""
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,avg_frame_rate", "-of", "json",
         str(path)], capture_output=True, text=True, check=False).stdout  # fmt: skip
    streams = json.loads(out or "{}").get("streams", [])
    rate = next((s["avg_frame_rate"] for s in streams if s["codec_type"] == "video"), "0/1")
    top, _, bottom = rate.partition("/")
    fps = float(top) / float(bottom or 1) if float(bottom or 1) else 0.0
    return {"fps": fps, "audio": any(s["codec_type"] == "audio" for s in streams)}


def render_segment(seg: Segment, out: Path, size: tuple[int, int], fps: int, folder: Path) -> Path:
    w, h = size
    length = seg.frames / fps
    if seg.path is None:
        source = ["-f", "lavfi", "-i", f"color=c=0x202020:s={w}x{h}:r={fps}"]
        filters = []
    elif seg.still:
        source = ["-loop", "1", "-framerate", str(fps), "-i", str(seg.path)]
        filters = []
    else:
        # -ss before -i starts decoding there: exact, because the segment is re-encoded.
        source = ["-ss", f"{seg.start_s:.4f}", "-i", str(seg.path)]
        filters = ["setpts=PTS-STARTPTS"]
        if seg.deflicker:
            filters.append("deflicker=size=5:mode=pm")
        if seg.smooth_from_fps:
            filters.append(f"minterpolate=fps={fps}:mi_mode=mci:mc_mode=aobmc:vsbmc=1")
        filters.append(f"fps={fps}")
    filters += [f"scale={w}:{h}:force_original_aspect_ratio=increase:flags=lanczos",
                f"crop={w}:{h}", "setsar=1"]  # fmt: skip
    if seg.grade:
        filters.append(seg.grade.filter())
    filters.append("format=yuv420p")
    if not seg.still and seg.path is not None:
        filters.append("tpad=stop_mode=clone:stop=-1")  # hold the last frame if footage runs out
    if seg.label:
        text = folder / f"{out.stem}.txt"
        text.write_text(seg.label)
        filters.append(_label_filter(text, _font(), max(12, h // 26)))
    if seg.fade_in_s:
        filters.append(f"fade=t=in:st=0:d={seg.fade_in_s:.3f}")
    if seg.fade_out_s:
        start = max(0.0, length - seg.fade_out_s)
        filters.append(f"fade=t=out:st={start:.3f}:d={seg.fade_out_s:.3f}")
    _ffmpeg([*source, "-an", "-vf", ",".join(filters), "-frames:v", str(seg.frames), "-r", str(fps),
             *SEGMENT, str(out)])  # fmt: skip
    return out


def join_dissolves(parts: list[Path], overlaps: list[int], lengths: list[int], fps: int,
                   out: Path) -> Path:  # fmt: skip
    """Crossfade a run of segments. ``overlaps[i]`` frames of part i lie under part i+1."""
    graph, last, start = [], "[0:v]", 0
    for i in range(1, len(parts)):
        start += lengths[i - 1] - overlaps[i - 1]
        label = f"[x{i}]"
        graph.append(f"{last}[{i}:v]xfade=transition=fade:duration={overlaps[i - 1] / fps:.4f}:"
                     f"offset={start / fps:.4f}{label}")  # fmt: skip
        last = label
    total = start + lengths[-1]
    inputs = [a for p in parts for a in ("-i", str(p))]
    _ffmpeg([*inputs, "-filter_complex", ";".join(graph), "-map", last, "-frames:v", str(total),
             "-r", str(fps), *SEGMENT, str(out)])  # fmt: skip
    return out


def concat(parts: list[Path], out: Path) -> Path:
    listing = out.with_suffix(".txt")
    listing.write_text("".join(f"file '{p}'\n" for p in parts))
    _ffmpeg(["-f", "concat", "-safe", "0", "-i", str(listing), "-c", "copy", str(out)])
    return out


def finish_filter(lut: Path | None, lut_strength: float, grain: float, fade_in_s: float,
                  fade_out_s: float, total_s: float, folder: Path) -> str:  # fmt: skip
    """The look laid over the whole joined film: LUT, then grain, then fades."""
    steps = []
    if lut:
        cube = folder / "look.cube"  # a plain name: filter strings can't hold every path
        shutil.copyfile(lut, cube)
        steps.append(f"split[a][b];[b]lut3d='{cube}'[c];[a][c]blend=all_expr='A*{1 - lut_strength:.3f}"
                     f"+B*{lut_strength:.3f}'" if lut_strength < 1 else f"lut3d='{cube}'")  # fmt: skip
    if grain > 0:
        steps.append(f"noise=c0s={round(4 + grain * 20)}:c0f=t+u")
    if fade_in_s:
        steps.append(f"fade=t=in:st=0:d={fade_in_s:.3f}")
    if fade_out_s:
        steps.append(f"fade=t=out:st={max(0.0, total_s - fade_out_s):.3f}:d={fade_out_s:.3f}")
    return ",".join([*steps, "format=yuv420p"])


# ---------- sound ----------


@dataclass
class Sound:
    """One sound on a bus, at a time in the film."""

    path: Path
    at_s: float
    length_s: float
    skip_s: float = 0.0  # start this far into the file
    gain_db: float = 0.0
    loop: bool = False
    fade_in_s: float = 0.0
    fade_out_s: float = 0.0


@dataclass
class Mix:
    dialogue: list[Sound] = field(default_factory=list)
    effects: list[Sound] = field(default_factory=list)
    music: list[Sound] = field(default_factory=list)
    dialogue_db: float = 0.0
    effects_db: float = 0.0
    music_db: float = 0.0
    duck: bool = True
    loudness: float = -14.0

    def empty(self) -> bool:
        return not (self.dialogue or self.effects or self.music)


def mix_sound(mix: Mix, total_s: float, out: Path) -> dict | None:
    """Mix the buses to a loudness-normalised WAV. Returns the measured loudness, or None if
    there was nothing to hear."""
    rough = out.with_name("rough.wav")
    silence = f"anullsrc=r=48000:cl=stereo:d={total_s:.4f}"
    if mix.empty():
        _ffmpeg(["-f", "lavfi", "-i", silence, "-t", f"{total_s:.4f}", str(out)])
        return None
    inputs: list[str] = ["-f", "lavfi", "-t", f"{total_s:.4f}", "-i", silence]
    graph: list[str] = []
    n = 1

    def bus(sounds: list[Sound], gain: float, name: str) -> str | None:
        nonlocal n
        if not sounds:
            return None
        labels = []
        for s in sounds:
            inputs.extend([*(["-stream_loop", "-1"] if s.loop else []), "-i", str(s.path)])
            steps = [
                "aresample=48000", "aformat=sample_fmts=fltp:channel_layouts=stereo",
                f"atrim=start={s.skip_s:.4f}:duration={s.length_s:.4f}", "asetpts=PTS-STARTPTS",
                f"volume={s.gain_db + gain:.2f}dB",
            ]  # fmt: skip
            if s.fade_in_s:
                steps.append(f"afade=t=in:d={min(s.fade_in_s, s.length_s / 2):.3f}")
            if s.fade_out_s:
                fade = min(s.fade_out_s, s.length_s / 2)
                steps.append(f"afade=t=out:st={s.length_s - fade:.3f}:d={fade:.3f}")
            steps.append(f"adelay={round(s.at_s * 1000)}:all=1")
            graph.append(f"[{n}:a]{','.join(steps)}[s{n}]")
            labels.append(f"[s{n}]")
            n += 1
        graph.append(f"{''.join(labels)}amix=inputs={len(labels)}:normalize=0:duration=longest,"
                     f"apad,atrim=duration={total_s:.4f}[{name}]")  # fmt: skip
        return f"[{name}]"

    speech = bus(mix.dialogue, mix.dialogue_db, "speech")
    effects = bus(mix.effects, mix.effects_db, "effects")
    music = bus(mix.music, mix.music_db, "music")
    if speech and music and mix.duck:
        graph.append(f"{speech}asplit[speech1][key]")
        graph.append(
            f"{music}[key]sidechaincompress=threshold=0.02:ratio=6:attack=80:release=600[under]"
        )
        speech, music = "[speech1]", "[under]"
    heard = [b for b in (speech, effects, music) if b]
    graph.append(
        f"[0:a]{''.join(heard)}amix=inputs={len(heard) + 1}:normalize=0:duration=first[mix]"
    )
    _ffmpeg([*inputs, "-filter_complex", ";".join(graph), "-map", "[mix]", "-t", f"{total_s:.4f}",
             "-c:a", "pcm_f32le", "-ar", "48000", str(rough)])  # fmt: skip

    # Two passes: measure first, so the second can apply one steady gain instead of pumping.
    target = f"loudnorm=I={mix.loudness}:TP=-1.5:LRA=11"
    measured = measure_loudness(rough, target)
    if measured is None:
        _ffmpeg(["-i", str(rough), "-c:a", "pcm_s16le", str(out)])
        rough.unlink(missing_ok=True)
        return None
    second = (f"{target}:measured_I={measured['input_i']}:measured_TP={measured['input_tp']}:"
              f"measured_LRA={measured['input_lra']}:measured_thresh={measured['input_thresh']}:"
              f"offset={measured['target_offset']}:linear=true")  # fmt: skip
    _ffmpeg(["-i", str(rough), "-af", second, "-ar", "48000", "-c:a", "pcm_s16le", str(out)])
    rough.unlink(missing_ok=True)
    final = measure_loudness(out, target)
    return {"lufs": float(final["input_i"]), "peak_db": float(final["input_tp"])} if final else None


def measure_loudness(path: Path, target: str = "loudnorm") -> dict | None:
    """Integrated loudness and true peak. None when it's silent."""
    proc = subprocess.run(
        ["ffmpeg", "-hide_banner", "-i", str(path), "-af", f"{target}:print_format=json", "-f", "null",
         "-"], capture_output=True, text=True, check=False)  # fmt: skip
    found = LOUD.search(proc.stderr)
    if proc.returncode != 0 or not found:
        raise ProviderError(f"Could not measure the sound: {proc.stderr[-300:]}")
    data = json.loads(found[0])
    return None if "inf" in data["input_i"] else data


def finish(picture: Path, sound: Path, out: Path, vf: str, quality: str, fps: int) -> Path:
    _ffmpeg([
        "-i", str(picture), "-i", str(sound), "-filter_complex", f"[0:v]{vf}[v]", "-map", "[v]",
        "-map", "1:a", "-c:v", "libx264", "-preset", "medium", "-crf", CRF[quality], "-pix_fmt",
        "yuv420p", "-r", str(fps), "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc",
        "bt709", "-c:a", "aac", "-b:a", "256k", "-shortest", "-movflags", "+faststart", str(out),
    ])  # fmt: skip
    return out
