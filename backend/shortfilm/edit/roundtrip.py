"""Bring an edit back from another app: read an OpenTimelineIO file and work out what changed.

Shots are recognised by the ids this app wrote into the file, else by their media file, else by
a name that starts with the shot number ("2.3 …"). Only the main picture track is read: order,
trims, lengths, dissolves and which shots were left out. Anything that can't be matched is
listed, never guessed.
"""

import json
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from pydantic import BaseModel

from shortfilm.edit.timeline import MIN_CLIP_S, Clip, ClipView, EditView


class ImportResult(BaseModel):
    clips: list[Clip]
    changes: list[str]
    unmatched: list[str]


class TimelineError(ValueError):
    pass


def _seconds(value: dict[str, Any] | None) -> float:
    return float(value["value"]) / float(value["rate"] or 1) if value else 0.0


def _url_path(item: dict[str, Any]) -> str | None:
    refs = item.get("media_references") or {"": item.get("media_reference")}
    active = refs.get(item.get("active_media_reference_key") or "") or next(
        iter(refs.values()), None
    )
    url = (active or {}).get("target_url")
    return unquote(urlparse(url).path) if url else None


def _media_start(item: dict[str, Any]) -> float:
    """Where the file's own clock starts (cameras and some apps don't start at zero)."""
    refs = item.get("media_references") or {"": item.get("media_reference")}
    active = refs.get(item.get("active_media_reference_key") or "") or next(
        iter(refs.values()), None
    )
    return _seconds(((active or {}).get("available_range") or {}).get("start_time"))


def _schema(item: dict[str, Any]) -> str:
    return str(item.get("OTIO_SCHEMA", "")).split(".")[0]


def _picture_track(doc: dict[str, Any]) -> list[dict[str, Any]]:
    if _schema(doc) == "SerializableCollection":
        doc = next((c for c in doc.get("children", []) if _schema(c) == "Timeline"), {})
    if _schema(doc) != "Timeline":
        raise TimelineError("This is not an OpenTimelineIO timeline")
    tracks = [t for t in (doc.get("tracks") or {}).get("children", []) if t.get("kind") == "Video"]
    if not tracks:
        raise TimelineError("The timeline has no picture track")
    # Titles and overlays sit on higher tracks: the film is the one with the most clips.
    main = max(
        tracks, key=lambda t: sum(_schema(c) in ("Clip", "Gap") for c in t.get("children", []))
    )
    return main.get("children", [])


def read_otio(text: str, view: EditView, files: dict[str, Path]) -> ImportResult:
    try:
        doc = json.loads(text)
        children = _picture_track(doc)
    except (json.JSONDecodeError, AttributeError) as exc:
        raise TimelineError("This is not an OpenTimelineIO file") from exc

    known = [*view.clips, *view.hidden]
    by_shot = {c.shot_id: c for c in known}
    by_path = {str(files[c.source.asset_id]): c for c in known if c.source.asset_id in files}
    by_name = {Path(p).name: c for p, c in by_path.items()}
    by_label = {c.label: c for c in known}

    def match(item: dict[str, Any]) -> ClipView | None:
        meta = (item.get("metadata") or {}).get("shortfilm") or {}
        if view_ := by_shot.get(meta.get("shot_id", "")):
            return view_
        path = _url_path(item)
        if path and (path in by_path or Path(path).name in by_name):
            return by_path.get(path) or by_name[Path(path).name]
        return by_label.get(str(item.get("name") or "").split(" ")[0])

    clips: list[Clip] = []
    unmatched: list[str] = []
    changes: list[str] = []
    used: set[str] = set()
    last: Clip | None = None
    for item in children:
        kind = _schema(item)
        if kind == "Transition":
            length = _seconds(item.get("in_offset")) + _seconds(item.get("out_offset"))
            if last is not None and length > 0:
                last.transition = "dissolve"
                last.transition_s = round(min(max(length, 0.1), 3.0), 3)
            continue
        if kind not in ("Clip", "Gap"):
            unmatched.append(f"{item.get('name') or kind} (a nested {kind.lower()})")
            continue
        found = match(item)
        if found is None:
            if kind == "Clip":
                unmatched.append(str(item.get("name") or _url_path(item) or "a clip"))
            last = None
            continue
        source = item.get("source_range") or {}
        length = _seconds(source.get("duration")) or found.duration_s
        # The same shot twice (cut away and back) becomes two clips of it.
        base = found.clip if found.shot_id not in used else Clip(shot_id=found.shot_id)
        used.add(found.shot_id)
        clip = base.model_copy(update={"hidden": False})
        if clip.transition == "dissolve":
            clip.transition = "cut"  # dissolves come from the file; fades are ours and are kept
        if found.source.kind in ("take", "blockout") and kind == "Clip" and source:
            start = _seconds(source.get("start_time")) - _media_start(item)
            clip.trim_s = round(min(max(start - found.source.head_s, -5), 120), 3)
        if abs(length - found.duration_s) > 0.5 / view.fps or clip.trim_s != found.clip.trim_s:
            clip.duration_s = round(min(max(length, MIN_CLIP_S), 120), 4)
        clips.append(clip)
        last = clip
    if not clips:
        raise TimelineError("None of this timeline's clips are shots of this film")

    changes += _describe(view, clips, by_shot)
    for c in known:
        if c.shot_id not in used:
            clips.append(c.clip.model_copy(update={"hidden": True}))
            if not c.clip.hidden:
                changes.append(f"Shot {c.label} was left out, so it is hidden")
    return ImportResult(clips=clips, changes=changes, unmatched=unmatched)


def _describe(view: EditView, clips: list[Clip], by_shot: dict[str, ClipView]) -> list[str]:
    out = []
    was = [c.shot_id for c in view.clips]
    now = [c.shot_id for c in clips]
    if [s for s in was if s in now] != [s for s in dict.fromkeys(now) if s in was]:
        out.append("The order of shots changed")
    for clip in clips:
        old = by_shot[clip.shot_id]
        length = clip.duration_s or old.duration_s
        if abs(length - old.duration_s) > 0.5 / view.fps:
            out.append(f"Shot {old.label}: {old.duration_s:.2f}s → {length:.2f}s")
        if abs(clip.trim_s - old.clip.trim_s) > 0.5 / view.fps:
            out.append(f"Shot {old.label} starts {abs(clip.trim_s - old.clip.trim_s):.2f}s "
                       f"{'later' if clip.trim_s > old.clip.trim_s else 'earlier'}")  # fmt: skip
        if clip.transition != old.clip.transition:
            out.append(f"Shot {old.label} now ends in a {clip.transition}")
    seen: set[str] = set()
    for shot_id in now:
        if shot_id in seen:
            out.append(f"Shot {by_shot[shot_id].label} is used more than once")
        seen.add(shot_id)
    return list(dict.fromkeys(out))
