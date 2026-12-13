"""``dialogue.generate``: scratch dialogue per shot, and shot lengths from the real readings.

Each shot's lines are read in its characters' voices and joined with short gaps into one track
(a ``dialogue_audio`` asset whose meta has each line's start and end). With ``retime`` on, the
shot's duration becomes the reading plus a beat, so the animatic plays at a believable pace;
locked scenes are never retimed. Retiming changes the shot, so its blockout goes out of date.
"""

import asyncio
import json
import subprocess
from pathlib import Path
from typing import Any

from sqlmodel import Session, select

from shortfilm.assets import recompute_stale
from shortfilm.audio.tts import MacSayProvider, TTSProvider, rate_for
from shortfilm.blockout.passes import _ffmpeg
from shortfilm.breakdown.lint import parse_spec
from shortfilm.jobs.context import JobContext
from shortfilm.jobs.registry import job_handler
from shortfilm.models import Asset, AssetKind, BibleEntry, Scene, Shot, Stage
from shortfilm.providers import registry
from shortfilm.providers.base import ProviderError

LEAD_S = 0.25  # silence before the first line
GAP_S = 0.35  # between lines
TAIL_S = 0.8  # held after the last line before the cut
MIN_SHOT_S = 1.5


def probe_duration(path: Path) -> float:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
        capture_output=True, text=True, check=False,
    ).stdout.strip()  # fmt: skip
    try:
        return float(out)
    except ValueError as exc:
        raise ProviderError(f"Could not read the length of {path.name}") from exc


def character_order(session: Session, project_id: str) -> list[str]:
    scenes = session.exec(select(Scene).where(Scene.project_id == project_id).order_by(Scene.index))
    order: list[str] = []
    for scene in scenes:
        for c in scene.characters or []:
            if c.upper() not in order:
                order.append(c.upper())
    return order


def voice_map(session: Session, project_id: str, provider: TTSProvider) -> dict[str, str]:
    """Voice per character: the Bible's ``voice`` attribute, else cast automatically."""
    chosen = {
        e.name.upper(): str(e.attributes["voice"])
        for e in session.exec(select(BibleEntry).where(BibleEntry.project_id == project_id))
        if e.kind == "character" and e.attributes.get("voice")
    }
    available = {v.id for v in provider.voices()}
    voices = {}
    for i, name in enumerate(character_order(session, project_id)):
        voice = chosen.get(name)
        voices[name] = voice if voice in available else provider.cast(i)
    for name, voice in chosen.items():
        voices.setdefault(name, voice if voice in available else provider.cast(len(voices)))
    return voices


def _parenthetical(scene: Scene, character: str, line: str) -> str | None:
    norm = " ".join(line.split())
    for el in scene.elements or []:
        if (el.get("type") == "dialogue" and (el.get("character") or "").upper() == character
                and " ".join((el.get("text") or "").split()) == norm):  # fmt: skip
            return el.get("parenthetical")
    return None


def _targets(session: Session, ctx: JobContext, params: dict[str, Any]) -> list[tuple[Scene, Shot]]:
    shot_ids = set(params.get("shot_ids") or ([ctx.shot_id] if ctx.shot_id else []))
    scene_ids = set(params.get("scene_ids") or ([ctx.scene_id] if ctx.scene_id else []))
    out = []
    scenes = session.exec(
        select(Scene).where(Scene.project_id == ctx.project_id).order_by(Scene.index)
    )
    for scene in scenes:
        if scene_ids and scene.id not in scene_ids and not shot_ids:
            continue
        for shot in session.exec(
            select(Shot).where(Shot.scene_id == scene.id).order_by(Shot.index)
        ):
            if shot_ids and shot.id not in shot_ids:
                continue
            out.append((scene, shot))
    return out


def _provider(params: dict[str, Any]) -> TTSProvider:
    provider = registry.adapter(params.get("provider") or "macos-say")
    if not isinstance(provider, TTSProvider):
        raise ProviderError(f"{params.get('provider')} is not a voice provider")
    if problem := provider.problem():
        raise ProviderError(problem)
    return provider


async def _join(parts: list[Path], out: Path) -> list[tuple[float, float]]:
    """Concatenate line readings with gaps; returns each line's (start, end) in seconds."""
    lengths = [await asyncio.to_thread(probe_duration, p) for p in parts]
    args: list[str] = []
    labels = []
    spans = []
    t = LEAD_S
    for i, (part, length) in enumerate(zip(parts, lengths, strict=True)):
        pause = LEAD_S if i == 0 else GAP_S
        args += ["-f", "lavfi", "-t", f"{pause}", "-i", "anullsrc=r=48000:cl=mono", "-i", str(part)]
        labels += [f"[{2 * i}:a]", f"[{2 * i + 1}:a]"]
        if i:
            t += GAP_S
        spans.append((round(t, 3), round(t + length, 3)))
        t += length
    norm = ";".join(f"{lab}aresample=48000,aformat=sample_fmts=fltp:channel_layouts=mono[n{i}]"
                    for i, lab in enumerate(labels))  # fmt: skip
    joined = "".join(f"[n{i}]" for i in range(len(labels)))
    graph = f"{norm};{joined}concat=n={len(labels)}:v=0:a=1[out]"
    await asyncio.to_thread(_ffmpeg, [*args, "-filter_complex", graph, "-map", "[out]",
                                      "-c:a", "aac", "-b:a", "96k", str(out)])  # fmt: skip
    return spans


@job_handler(
    "dialogue.generate",
    title="Scratch dialogue",
    description="Read each shot's lines in the characters' voices and time the shots to them.",
    stage=Stage.dialogue,
)
async def generate_dialogue(ctx: JobContext, params: dict) -> dict:
    provider = _provider(params)
    retime = params.get("retime", True)
    only_missing = params.get("only_missing", True)
    with ctx.session() as s:
        voices = voice_map(s, ctx.project_id, provider)
        work = []
        for scene, shot in _targets(s, ctx, params):
            spec = parse_spec(shot)
            if spec is None or not spec.dialogue:
                continue
            current = s.exec(select(Asset).where(Asset.shot_id == shot.id, Asset.is_active,
                                                 Asset.kind == AssetKind.dialogue_audio)).first()  # fmt: skip
            explicit = bool(params.get("shot_ids") or ctx.shot_id)
            if only_missing and not explicit and current and not current.stale:
                continue
            lines = [(d.character, d.line, _parenthetical(scene, d.character, d.line))
                     for d in spec.dialogue if d.line.strip()]  # fmt: skip
            work.append(
                (scene.id, scene.locked, shot.id, f"{scene.index + 1}.{shot.index + 1}", lines)
            )
    if not work:
        ctx.progress(1.0, "Every shot with dialogue already has scratch audio")
        return {"shots": 0}

    ids, retimed = [], 0
    for n, (scene_id, locked, shot_id, label, lines) in enumerate(work):
        ctx.progress(n / len(work), f"Reading shot {label}")
        folder = ctx.workdir / shot_id
        folder.mkdir()
        parts = []
        for i, (character, text, paren) in enumerate(lines):
            voice = voices.get(character) or provider.cast(len(voices))
            voices.setdefault(character, voice)
            parts.append(await provider.synthesize(text, voice, folder / f"line_{i}",
                                                   rate=rate_for(paren)))  # fmt: skip
        track = folder / "dialogue.m4a"
        spans = await _join(parts, track)
        audio_s = spans[-1][1]
        meta: dict[str, Any] = {
            "audio_s": round(audio_s, 2),
            "lines": [
                {"character": c, "line": t, "voice": voices[c], "start_s": a, "end_s": b}
                for (c, t, _), (a, b) in zip(lines, spans, strict=True)
            ],
        }
        if retime and not locked:
            with ctx.session() as s:
                shot = s.get(Shot, shot_id)
                fitted = round(max(audio_s + TAIL_S, MIN_SHOT_S), 1)
                if abs(fitted - shot.duration_s) >= 0.15:
                    meta["retimed_from_s"] = shot.duration_s
                    shot.duration_s = fitted
                    shot.spec = {**shot.spec, "duration_s": fitted}
                    s.add(shot)
                    s.flush()
                    recompute_stale(s, ctx.project_id)
                    s.commit()
                    retimed += 1
        asset = ctx.add_asset(
            AssetKind.dialogue_audio, track, scene_id=scene_id, shot_id=shot_id,
            mime_type="audio/mp4", provider=provider.info.id, model=provider.info.name,
            prompt=json.dumps([t for _, t, _ in lines]), meta=meta,
        )  # fmt: skip
        ids.append(asset.id)
    ctx.progress(1.0, f"Read {len(work)} shot(s); retimed {retimed}")
    return {"shots": len(work), "retimed": retimed, "asset_ids": ids}


def provider_voices() -> dict[str, Any]:
    provider = MacSayProvider()
    problem = provider.problem()
    return {
        "provider": provider.info.id,
        "problem": problem,
        "voices": [v.model_dump() for v in provider.voices()] if not problem else [],
    }
