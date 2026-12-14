"""The edit as files other editing apps open: OpenTimelineIO, Final Cut XML, CMX 3600 EDL, and
subtitles. They point at the media in the project folder, so nothing is copied.

Colour, grain, the LUT, loudness and ducking are not carried over: an editor gets the raw shots
and redoes the finish there.
"""

import json
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

from shortfilm.edit.timeline import ClipView, EditView

FORMATS = {
    "otio": ("OpenTimelineIO", "application/json", ".otio"),
    "fcpxml": ("Final Cut Pro XML", "application/xml", ".fcpxml"),
    "edl": ("CMX 3600 EDL", "text/plain", ".edl"),
    "srt": ("Subtitles", "text/plain", ".srt"),
}
STILLS = {"keyframe", "storyboard"}


@dataclass
class Media:
    path: Path
    length_s: float | None  # None for stills and anything unmeasured


class _Frames:
    def __init__(self, fps: int):
        self.fps = fps

    def __call__(self, seconds: float) -> int:
        return round(seconds * self.fps)


def export(view: EditView, files: dict[str, Media], name: str, fmt: str) -> str:
    return {"otio": to_otio, "fcpxml": to_fcpxml, "edl": to_edl, "srt": to_srt}[fmt](
        view, files, name
    )


def _sounds(view: EditView) -> dict[str, list[tuple[str, str, float, float, float]]]:
    """Per track: (name, asset id, film time, length, start in the file)."""
    tracks: dict[str, list] = {"Dialogue": [], "Effects": [], "Music": []}
    if view.settings.dialogue:
        for c in view.clips:
            if c.voice:
                tracks["Dialogue"].append((f"{c.label} dialogue", c.voice.asset_id,
                    c.start_s + max(0.0, -c.clip.trim_s), c.duration_s, max(0.0, c.clip.trim_s)))  # fmt: skip
    for cue in view.cues:
        if view.settings.music if cue.bus == "music" else view.settings.effects:
            length = min(cue.duration_s, cue.sound_s or cue.duration_s)  # a loop is laid once
            tracks[cue.bus.title()].append((cue.name, cue.asset_id, cue.start_s, length, 0.0))
    return tracks


def _lanes(rows: list, frames: _Frames) -> list[list]:
    """Split overlapping sounds over as many tracks as they need."""
    lanes: list[list] = []
    for row in sorted(rows, key=lambda r: r[2]):
        lane = next((x for x in lanes if frames(x[-1][2] + x[-1][3]) <= frames(row[2])), None)
        if lane is None:
            lanes.append(lane := [])
        lane.append(row)
    return lanes


# ---------- OpenTimelineIO ----------


def to_otio(view: EditView, files: dict[str, Media], name: str) -> str:
    f, fps = _Frames(view.fps), view.fps

    def time(frames: int) -> dict:
        return {"OTIO_SCHEMA": "RationalTime.1", "rate": float(fps), "value": float(frames)}

    def span(start: int, length: int) -> dict:
        return {"OTIO_SCHEMA": "TimeRange.1", "start_time": time(start), "duration": time(length)}

    def reference(media: Media | None) -> dict:
        if media is None:
            return {"OTIO_SCHEMA": "MissingReference.1", "metadata": {}, "name": "",
                    "available_range": None}  # fmt: skip
        available = span(0, f(media.length_s)) if media.length_s else None
        return {"OTIO_SCHEMA": "ExternalReference.1", "metadata": {}, "name": media.path.name,
                "available_range": available, "target_url": media.path.as_uri()}  # fmt: skip

    def item(title: str, media: Media | None, start: int, length: int, meta: dict) -> dict:
        return {"OTIO_SCHEMA": "Clip.2", "name": title, "source_range": span(start, length),
                "effects": [], "markers": [], "enabled": True, "metadata": {"shortfilm": meta},
                "media_references": {"DEFAULT_MEDIA": reference(media)},
                "active_media_reference_key": "DEFAULT_MEDIA"}  # fmt: skip

    def gap(length: int, meta: dict | None = None, title: str = "") -> dict:
        return {"OTIO_SCHEMA": "Gap.1", "name": title, "source_range": span(0, length), "effects": [],
                "markers": [], "enabled": True, "metadata": {"shortfilm": meta} if meta else {}}  # fmt: skip

    def track(kind: str, title: str, children: list) -> dict:
        return {"OTIO_SCHEMA": "Track.1", "name": title, "kind": kind, "children": children,
                "source_range": None, "effects": [], "markers": [], "enabled": True,
                "metadata": {}}  # fmt: skip

    video = []
    for c in view.clips:
        meta = {"clip_id": c.clip.id, "shot_id": c.shot_id, "label": c.label, "source": c.source.kind,
                "transition": c.clip.transition, "transition_s": c.clip.transition_s,
                "head_s": c.source.head_s}  # fmt: skip
        length = f(c.end_s) - f(c.start_s)
        title = f"{c.label} {c.name}"[:80].strip()
        media = files.get(c.source.asset_id or "")
        # A slate is a gap, so an editor shows an empty space the right length.
        video.append(item(title, media, 0 if c.source.kind in STILLS else f(c.source_in_s), length, meta)
                     if media else gap(length, meta, title))  # fmt: skip
        if c.overlap_s:
            video.append({"OTIO_SCHEMA": "Transition.1", "name": "Dissolve", "metadata": {},
                          "transition_type": "SMPTE_Dissolve", "in_offset": time(0),
                          "out_offset": time(f(c.overlap_s))})  # fmt: skip
    tracks = [track("Video", "Picture", video)]
    for title, rows in _sounds(view).items():
        for i, lane in enumerate(_lanes(rows, f)):
            children, at = [], 0
            for sound, asset_id, start, length, skip in lane:
                if f(start) > at:
                    children.append(gap(f(start) - at))
                children.append(item(sound, files.get(asset_id), f(skip), f(length), {}))
                at = f(start) + f(length)
            tracks.append(track("Audio", title if i == 0 else f"{title} {i + 1}", children))
    doc = {
        "OTIO_SCHEMA": "Timeline.1", "name": name, "global_start_time": None,
        "metadata": {"shortfilm": {"fingerprint": view.fingerprint}},
        "tracks": {"OTIO_SCHEMA": "Stack.1", "name": "tracks", "children": tracks, "source_range": None,
                   "effects": [], "markers": [], "enabled": True, "metadata": {}},
    }  # fmt: skip
    return json.dumps(doc, indent=2)


# ---------- Final Cut Pro XML (also read by Resolve) ----------


def to_fcpxml(view: EditView, files: dict[str, Media], name: str) -> str:
    from shortfilm.edit.timeline import output_size

    f, fps = _Frames(view.fps), view.fps

    def at(frames: int) -> str:
        value = Fraction(frames, fps)
        return (
            f"{value.numerator}/{value.denominator}s"
            if value.denominator > 1
            else f"{value.numerator}s"
        )

    width, height = output_size(view.aspect_ratio, "final")
    root = ET.Element("fcpxml", version="1.10")
    resources = ET.SubElement(root, "resources")
    ET.SubElement(resources, "format", id="r1", name="Film", frameDuration=at(1), width=str(width),
                  height=str(height))  # fmt: skip
    ET.SubElement(resources, "format", id="r2", name="FFVideoFormatRateUndefined", width=str(width),
                  height=str(height))  # fmt: skip
    ids: dict[str, str] = {}

    def asset(asset_id: str, *, sound: bool = False, still: bool = False, at_least: int = 0) -> str:
        if asset_id not in ids:
            media = files[asset_id]
            ids[asset_id] = f"a{len(ids) + 1}"
            length = "0s" if still else at(max(f(media.length_s or 0), at_least))
            kind = {"hasAudio": "1", "audioSources": "1", "audioChannels": "2"} if sound else {
                "hasVideo": "1", "format": "r2" if still else "r1"}  # fmt: skip
            node = ET.SubElement(resources, "asset", id=ids[asset_id], name=media.path.name, start="0s",
                                 duration=length, **kind)  # fmt: skip
            ET.SubElement(node, "media-rep", kind="original-media", src=media.path.as_uri())
        return ids[asset_id]

    event = ET.SubElement(ET.SubElement(root, "library"), "event", name="Shortfilm")
    project = ET.SubElement(event, "project", name=name)
    sequence = ET.SubElement(project, "sequence", format="r1", duration=at(f(view.duration_s)),
                             tcStart="0s", tcFormat="NDF")  # fmt: skip
    spine = ET.SubElement(sequence, "spine")
    sounds = [(lane, row) for i, (_, rows) in enumerate(_sounds(view).items())
              for j, lane_rows in enumerate(_lanes(rows, f)) for row in lane_rows
              for lane in [-(1 + i * 4 + j)]]  # fmt: skip
    for c in view.clips:
        start, length = f(c.start_s), f(c.end_s) - f(c.start_s)
        common = {
            "name": f"{c.label} {c.name}"[:80].strip(),
            "offset": at(start),
            "duration": at(length),
        }
        begins = 0
        if c.source.asset_id not in files:
            node = ET.SubElement(spine, "gap", start="0s", **common)
        elif c.source.kind in STILLS:
            node = ET.SubElement(spine, "video", ref=asset(c.source.asset_id, still=True), start="0s",
                                 **common)  # fmt: skip
        else:
            begins = f(c.source_in_s)
            ref = asset(c.source.asset_id, at_least=begins + length)
            node = ET.SubElement(spine, "asset-clip", ref=ref, start=at(begins), **common)
        for lane, (sound, asset_id, when, lasts, skip) in sounds:
            # A connected sound hangs off the shot it starts under, timed in that shot's own clock.
            if start <= f(when) < start + length and asset_id in files:
                ET.SubElement(node, "asset-clip", ref=asset(asset_id, sound=True, at_least=f(skip) + f(lasts)),
                              name=sound, lane=str(lane), offset=at(begins + f(when) - start),
                              start=at(f(skip)), duration=at(f(lasts)))  # fmt: skip
        # A marker keeps the dissolve visible: FCPXML transitions overlap differently from ours.
        if c.overlap_s:
            ET.SubElement(node, "marker", start=at(begins + length - 1), duration=at(1),
                          value=f"Dissolve into next shot, {c.overlap_s:.2f}s")  # fmt: skip
    ET.indent(root)
    return '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE fcpxml>\n' + ET.tostring(
        root, "unicode"
    )


# ---------- EDL ----------


def timecode(frames: int, fps: int) -> str:
    seconds, rest = divmod(frames, fps)
    return f"{seconds // 3600:02d}:{seconds // 60 % 60:02d}:{seconds % 60:02d}:{rest:02d}"


def to_edl(view: EditView, files: dict[str, Media], name: str) -> str:
    """Picture only. Film time starts at 01:00:00:00, as editors expect."""
    f, fps = _Frames(view.fps), view.fps
    hour = 3600 * fps
    lines = [f"TITLE: {name[:60]}", "FCM: NON-DROP FRAME", ""]
    before: ClipView | None = None

    def tc(frames: int) -> str:
        return timecode(frames, fps)

    for event, c in enumerate(view.clips, 1):
        start, length = f(c.start_s), f(c.end_s) - f(c.start_s)
        source = 0 if c.source.kind in STILLS | {"slate"} else f(c.source_in_s)
        media = files.get(c.source.asset_id or "")
        reel = "AX" if media else "BL"
        film = f"{tc(hour + start)} {tc(hour + start + length)}"
        if before and before.overlap_s:
            # A dissolve event names both shots: the old one at its out point, then the new one.
            out = f(before.source_in_s) + f(before.end_s) - f(before.start_s)
            old = "AX" if before.source.asset_id in files else "BL"
            lines.append(f"{event:03d}  {old:<8} V     C        {tc(out)} {tc(out)} "
                         f"{tc(hour + start)} {tc(hour + start)}")  # fmt: skip
            lines.append(f"{event:03d}  {reel:<8} V     D    {f(before.overlap_s):03d} {tc(source)} "
                         f"{tc(source + length)} {film}")  # fmt: skip
        else:
            lines.append(
                f"{event:03d}  {reel:<8} V     C        {tc(source)} {tc(source + length)} {film}"
            )
        lines.append(f"* FROM CLIP NAME: {media.path.name if media else c.label + ' (slate)'}")
        lines.append(f"* COMMENT: SHOT {c.label}")
        if media:
            lines.append(f"* SOURCE FILE: {media.path}")
        before = c
    return "\n".join(lines) + "\n"


# ---------- subtitles ----------


def _stamp(seconds: float) -> str:
    ms = round(seconds * 1000)
    return f"{ms // 3_600_000:02d}:{ms // 60_000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def to_srt(view: EditView, files: dict[str, Media], name: str) -> str:
    """Dialogue as subtitles, timed from the recordings (or spread over the shot without one)."""
    rows: list[tuple[float, float, str]] = []
    for c in view.clips:
        for line in c.voice.lines if c.voice else []:
            start = c.start_s + float(line["start_s"]) - c.clip.trim_s
            end = min(c.start_s + float(line["end_s"]) - c.clip.trim_s + 0.3, view.duration_s)
            if start >= c.start_s - 0.05 and start < c.end_s and end > start:
                rows.append((max(start, 0), end, str(line["line"]).strip()))
    rows.sort()
    out = []
    for i, (start, end, text) in enumerate(rows):
        if i + 1 < len(rows):
            end = min(end, max(rows[i + 1][0] - 0.04, start + 0.2))
        out.append(f"{i + 1}\n{_stamp(start)} --> {_stamp(end)}\n{text}\n")
    return "\n".join(out)


def media_map(view: EditView, assets: dict[str, Any], resolve) -> dict[str, Media]:
    """Files for every picture and sound in the edit."""
    return {
        a.id: Media(resolve(a.path), (a.meta or {}).get("duration_s")
                    or next((c.source.length_s for c in view.clips if c.source.asset_id == a.id), None))
        for a in assets.values() if a.path
    }  # fmt: skip
