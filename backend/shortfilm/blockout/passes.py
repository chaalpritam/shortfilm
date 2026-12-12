"""Turn Blender's rendered frames into the clips later stages use.

Every pass becomes an H.264 MP4 at the shot's frame rate. Frames are deleted as soon as their
clip is encoded, so a render never holds more than one pass of PNGs on disk.

- ``edges`` is a Canny-style line pass made from the normals (clean geometric edges).
- ``pose`` is drawn from the joint keypoints in OpenPose colours, ready for pose control.
"""

import json
import shutil
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw

from shortfilm.providers.base import ProviderError

# OpenPose COCO-18 limbs and colours.
LIMBS = [(1, 2), (1, 5), (2, 3), (3, 4), (5, 6), (6, 7), (1, 8), (8, 9), (9, 10), (1, 11),
         (11, 12), (12, 13), (1, 0), (0, 14), (14, 16), (0, 15), (15, 17)]  # fmt: skip
COLORS = [(255, 0, 0), (255, 85, 0), (255, 170, 0), (255, 255, 0), (170, 255, 0), (85, 255, 0),
          (0, 255, 0), (0, 255, 85), (0, 255, 170), (0, 255, 255), (0, 170, 255), (0, 85, 255),
          (0, 0, 255), (85, 0, 255), (170, 0, 255), (255, 0, 255), (255, 0, 170), (255, 0, 85)]  # fmt: skip

CRF = {"beauty": 20, "depth": 16, "normal": 18, "mask": 12, "edges": 18, "pose": 16}


def _ffmpeg(args: list[str], stdin: bytes | None = None) -> None:
    if shutil.which("ffmpeg") is None:
        raise ProviderError("ffmpeg is not installed (brew install ffmpeg)")
    proc = subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *args],
        input=stdin, capture_output=True, check=False,
    )  # fmt: skip
    if proc.returncode != 0:
        raise ProviderError(f"ffmpeg failed: {proc.stderr.decode(errors='replace')[-400:]}")


def _encode_args(fps: int, crf: int, out: Path, vf: str | None = None) -> list[str]:
    return [*(["-vf", vf] if vf else []), "-r", str(fps), "-c:v", "libx264", "-preset", "medium",
            "-crf", str(crf), "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(out)]  # fmt: skip


def encode_frames(frame_dir: Path, fps: int, out: Path, crf: int, *, keep: bool = False,
                  vf: str | None = None) -> Path:  # fmt: skip
    frames = sorted(frame_dir.glob("f_*"))
    if not frames:
        raise ProviderError(f"Blender rendered no frames for {frame_dir.name}")
    pattern = str(frame_dir / f"f_%04d{frames[0].suffix}")
    _ffmpeg(["-framerate", str(fps), "-start_number", "1", "-i", pattern,
             *_encode_args(fps, crf, out, vf)])  # fmt: skip
    if not keep:
        shutil.rmtree(frame_dir, ignore_errors=True)
    return out


def draw_pose(pose_json: Path, out: Path) -> Path:
    """Render OpenPose-style skeletons on black, one frame per keypoint frame."""
    data = json.loads(pose_json.read_text())
    w, h, fps = data["width"], data["height"], data["fps"]
    width = max(2, round(h / 90))
    if shutil.which("ffmpeg") is None:
        raise ProviderError("ffmpeg is not installed (brew install ffmpeg)")
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "rawvideo",
           "-pix_fmt", "rgb24", "-s", f"{w}x{h}", "-r", str(fps), "-i", "-",
           *_encode_args(fps, CRF["pose"], out)]  # fmt: skip
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    assert proc.stdin is not None
    try:
        for people in data["frames"]:  # streamed: never more than one frame in memory
            img = Image.new("RGB", (w, h))
            draw = ImageDraw.Draw(img)
            for points in people.values():
                for i, (a, b) in enumerate(LIMBS):
                    pa, pb = points[a], points[b]
                    if pa[2] and pb[2]:
                        draw.line([(pa[0], pa[1]), (pb[0], pb[1])], fill=COLORS[i], width=width)
                for i, (x, y, v) in enumerate(points):
                    if v:
                        r = width + 1
                        draw.ellipse([x - r, y - r, x + r, y + r], fill=COLORS[i])
            proc.stdin.write(img.tobytes())
    finally:
        proc.stdin.close()
        stderr = proc.stderr.read() if proc.stderr else b""
        proc.wait()
    if proc.returncode != 0:
        raise ProviderError(f"ffmpeg failed: {stderr.decode(errors='replace')[-400:]}")
    return out


def encode_passes(render_dir: Path, passes: list[str], fps: int) -> dict[str, Path]:
    """Encode what Blender rendered into ``render_dir``; returns pass name → clip."""
    clips: dict[str, Path] = {}
    if "edges" in passes and (render_dir / "normal").is_dir():
        clips["edges"] = encode_frames(
            render_dir / "normal", fps, render_dir / "edges.mp4", CRF["edges"], keep=True,
            vf="edgedetect=low=0.08:high=0.22:mode=wires",
        )  # fmt: skip
    for name in ("beauty", "depth", "normal", "mask"):
        if name in passes and (render_dir / name).is_dir():
            clips[name] = encode_frames(
                render_dir / name, fps, render_dir / f"{name}.mp4", CRF[name]
            )
    if "normal" not in passes:
        shutil.rmtree(render_dir / "normal", ignore_errors=True)
    if "pose" in passes and (render_dir / "pose.json").is_file():
        clips["pose"] = draw_pose(render_dir / "pose.json", render_dir / "pose.mp4")
    return clips
