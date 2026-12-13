"""Checks that need no model: is the file usable, and do the people sit where they were staged?

The blockout's mask pass knows each character's silhouette. Two comparisons use it:

- ``outline_match`` (always): a frame composed like the blockout has edges along those
  silhouettes. It compares edge strength there with the same outlines slid elsewhere in the
  frame, so busy pictures don't score well by accident. It is a hint, never a reason to reject.
- ``box_match`` (when a vision model has located the people): overlap (IoU) between each
  person's box and their silhouette's box.

Pure Pillow on thumbnails: well under a second per picture.
"""

import math
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageChops, ImageFilter, ImageOps, ImageStat, UnidentifiedImageError

from shortfilm.providers.jobs import frame_size
from shortfilm.qa.report import Check, check

GRID = 192  # long side of the thumbnails compared
Box = tuple[float, float, float, float]  # left, top, right, bottom as fractions of the frame


@dataclass
class Clip:
    """Facts about a video take that its sampled frames don't show."""

    duration_s: float
    wanted_s: float


def open_image(path: Path) -> Image.Image:
    with Image.open(path) as img:
        return ImageOps.exif_transpose(img).convert("RGB")


def _aspect(text: str) -> float:
    try:
        w, h = (float(x) for x in text.split(":"))
        return w / h
    except (ValueError, ZeroDivisionError):
        return 16 / 9


def _thumb(img: Image.Image) -> Image.Image:
    scale = GRID / max(img.size)
    return img.resize((max(8, round(img.width * scale)), max(8, round(img.height * scale))))


def _edges(img: Image.Image) -> Image.Image:
    """Edge strength, without the frame FIND_EDGES draws around the picture."""
    grey = ImageOps.autocontrast(img.convert("L"), cutoff=1)
    edges = grey.filter(ImageFilter.GaussianBlur(0.7)).filter(ImageFilter.FIND_EDGES)
    inner = Image.new("L", edges.size)
    inner.paste(edges.crop((2, 2, edges.width - 2, edges.height - 2)), (2, 2))
    return inner


def technical(paths: list[Path], aspect_ratio: str, quality, clip: Clip | None = None) -> Check:
    """Readable, big enough, the right shape, exposed, and not blank."""
    try:
        images = [open_image(p) for p in paths]
    except (UnidentifiedImageError, OSError):
        return check("technical", 0, "measured", "The file can't be read as a picture.")
    if not images:
        return check("technical", 0, "measured", "The clip has no readable frames.")
    img = images[0]
    problems: list[tuple[int, str, str]] = []  # (score cap, problem, fix)

    want_w, want_h = frame_size(aspect_ratio, quality)
    if max(img.size) < 0.75 * max(want_w, want_h):
        problems.append((60, (f"Only {img.width}×{img.height}; this project works at "
                             f"{want_w}×{want_h}. Upscale it before use."), ""))  # fmt: skip
    shape = (img.width / img.height) / _aspect(aspect_ratio)
    if abs(math.log(shape)) > 0.04:
        lost = round((1 - min(shape, 1 / shape)) * 100)
        problems.append((60, (f"{img.width}×{img.height} is not {aspect_ratio}: {lost}% will be "
                             "cropped off."), ""))  # fmt: skip
    for picture in images:
        small = _thumb(picture)
        light = ImageStat.Stat(small.convert("L"))
        mean, spread = light.mean[0], light.stddev[0]
        detail = ImageStat.Stat(small.convert("L").filter(ImageFilter.FIND_EDGES)
                                .crop((2, 2, small.width - 2, small.height - 2))).mean[0]  # fmt: skip
        if spread < 4 or detail < 1.2:
            problems.append((10, "The picture is blank or has almost no detail.", ""))
        elif mean < 10:
            problems.append((60, "Almost black: hard to read on most screens.",
                             "Visible key light on the faces, shadows with detail"))  # fmt: skip
        elif mean > 240:
            problems.append((60, "Blown out: the highlights have no detail.",
                             "Controlled exposure with detail in the highlights"))  # fmt: skip
    if clip and abs(clip.duration_s - clip.wanted_s) > max(0.25, 0.1 * clip.wanted_s):
        if clip.duration_s < clip.wanted_s:
            problems.append((45, (f"Runs {clip.duration_s:.1f}s; the shot needs "
                                 f"{clip.wanted_s:.1f}s."), ""))  # fmt: skip
        elif clip.duration_s > clip.wanted_s + 3:
            problems.append(
                (70, f"Runs {clip.duration_s:.1f}s for a {clip.wanted_s:.1f}s shot.", "")
            )
    if len(images) > 2 and _frozen(images):
        problems.append((60, "Nothing moves: the clip looks like a still.", ""))
    if not problems:
        return check("technical", 100, "measured")
    unique = list(dict.fromkeys(problems))
    return check("technical", min(p[0] for p in unique), "measured",
                 " ".join(p[1] for p in unique), ". ".join(p[2] for p in unique if p[2]))  # fmt: skip


def _frozen(images: list[Image.Image]) -> bool:
    first = _thumb(images[0])
    return all(
        ImageStat.Stat(ImageChops.difference(first, _thumb(i).resize(first.size))).rms[0] < 1.5
        for i in images[1:]
    )


# ---------- composition ----------


def silhouettes(mask: Image.Image, colors: dict[str, list[float]]) -> dict[str, Image.Image]:
    """Character → black/white silhouette, for everyone the camera sees."""
    size = _thumb(mask).size
    small = mask.convert("RGB").resize(size, Image.Resampling.NEAREST)
    palette = [("", (0, 0, 0))] + [
        (name, tuple(round(min(max(v, 0), 1) * 255) for v in c[:3])) for name, c in colors.items()
    ]
    data = small.tobytes()
    out = {name: bytearray(size[0] * size[1]) for name in colors}
    for i in range(size[0] * size[1]):
        r, g, b = data[i * 3 : i * 3 + 3]
        if r + g + b < 90:
            continue  # background; compression leaves it slightly off black
        name = min(palette, key=lambda p: (p[1][0] - r) ** 2 + (p[1][1] - g) ** 2
                   + (p[1][2] - b) ** 2)[0]  # fmt: skip
        if name:
            out[name][i] = 255
    enough = size[0] * size[1] * 0.002  # ignore stray pixels
    return {
        name: Image.frombytes("L", size, bytes(px))
        for name, px in out.items()
        if sum(px) / 255 >= enough
    }


def box_of(silhouette: Image.Image) -> Box:
    left, top, right, bottom = silhouette.getbbox() or (0, 0, 0, 0)
    w, h = silhouette.size
    return left / w, top / h, right / w, bottom / h


def fit_to(img: Image.Image, aspect: float) -> tuple[Image.Image, Box]:
    """Centre-crop to the film's shape, as the picture will be used. Also returns the crop."""
    w, h = img.size
    cw, ch = (round(h * aspect), h) if w / h > aspect else (w, round(w / aspect))
    left, top = (w - cw) // 2, (h - ch) // 2
    return img.crop((left, top, left + cw, top + ch)), (left / w, top / h, (left + cw) / w,
                                                        (top + ch) / h)  # fmt: skip


def outline_match(img: Image.Image, people: dict[str, Image.Image]) -> float | None:
    """0..1: how much better the blockout's outlines fit here than slid elsewhere."""
    if not people:
        return None
    size = next(iter(people.values())).size
    fitted, _ = fit_to(img, size[0] / size[1])
    edges = _edges(fitted.resize(size)).filter(ImageFilter.MaxFilter(5)).tobytes()
    w, h = size
    everyone = Image.new("L", size)
    for s in people.values():
        everyone = ImageChops.lighter(everyone, s)
    rim = ImageChops.difference(
        everyone.filter(ImageFilter.MaxFilter(3)), everyone.filter(ImageFilter.MinFilter(3))
    ).tobytes()
    points = [(i % w, i // w) for i, v in enumerate(rim)
              if v and 4 < i % w < w - 4 and 4 < i // w < h - 4]  # fmt: skip
    if len(points) < 30:
        return None  # e.g. an extreme close-up that fills the frame

    def strength(dx: int, dy: int) -> float:
        total = n = 0
        for x, y in points:
            px, py = x + dx, y + dy
            if 0 <= px < w and 0 <= py < h:
                total += edges[py * w + px]
                n += 1
        return total / n if n > len(points) / 2 else -1.0

    here = strength(0, 0)
    step = max(6, w // 20)
    others = [
        s
        for dx in range(-4 * step, 4 * step + 1, step)
        for dy in range(-2 * step, 2 * step + 1, step)
        if (dx or dy) and (s := strength(dx, dy)) >= 0
    ]
    if not others or here <= 0:
        return 0.0
    return sum(here > s for s in others) / len(others)


def iou(a: Box, b: Box) -> float:
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    if w <= 0 or h <= 0:
        return 0.0
    inter = w * h
    area = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1])
    return inter / (area - inter)


def _side(box: Box) -> str:
    x = (box[0] + box[2]) / 2
    return "frame left" if x < 0.4 else "frame right" if x > 0.6 else "frame centre"


def composition_by_outline(img: Image.Image, people: dict[str, Image.Image]) -> Check | None:
    match = outline_match(img, people)
    if match is None:
        return None
    if match >= 0.75:
        return check("composition", 70 + 30 * match, "measured")
    where = "; ".join(f"{n.title()} {_side(box_of(s))}" for n, s in people.items())
    return check("composition", 100 * match, "measured",
                 "The outlines don't line up with the blockout: people may be in different places.",
                 f"Placement as in the composition reference: {where}", worst="warn")  # fmt: skip


def composition_by_boxes(
    people: dict[str, Image.Image], found: dict[str, Box], extras: int = 0
) -> Check | None:
    """Where a vision model found each person against where the blockout put them."""
    if not people:
        return None
    scores, problems, fixes = [], [], []
    for name, silhouette in people.items():
        want = box_of(silhouette)
        got = found.get(name)
        side = _side(want)
        if got is None:
            scores.append(0)
            problems.append(f"{name.title()} is missing.")
            fixes.append(f"{name.title()} clearly visible {side}")
            continue
        overlap = iou(want, got)
        # Mannequins are slimmer than dressed people, so 0.6 overlap is already a match.
        scores.append(min(100, round(overlap / 0.6 * 100)))
        if overlap < 0.45:
            problems.append(f"{name.title()} is {_side(got)}; the blockout has them {side} "
                            f"({round(overlap * 100)}% overlap).")  # fmt: skip
            size = (want[3] - want[1]) / max(got[3] - got[1], 0.01)
            scale = (
                ", larger in frame" if size > 1.3 else ", smaller in frame" if size < 0.75 else ""
            )
            fixes.append(f"{name.title()} {side}{scale}")
    score = sum(scores) / len(scores)
    if 0 in scores and "missing" in " ".join(problems):
        score = min(score, 40)
    if extras:
        score = min(score, 60)
        problems.append(f"{extras} extra {'person' if extras == 1 else 'people'} in frame.")
        fixes.append(f"Only {' and '.join(n.title() for n in people)} in the frame")
    return check("composition", score, "measured", " ".join(problems), "; ".join(fixes))
