"""Looks to start from: a look bible plus the finishing that suits it, by name.

A few are built in; the user's own are kept in the app's settings and work in every project.
"""

from pydantic import BaseModel, Field
from sqlmodel import Session

from shortfilm.edit.timeline import EditSettings, edit_settings, load, save
from shortfilm.lookdev.look import Look, project_look
from shortfilm.models import AppSetting, Project, utcnow

KEY = "look_presets"
# Finishing choices that travel between films; a LUT or a matched picture belongs to one project.
PORTABLE = ("match_colour", "grain", "deflicker", "smooth_motion", "fade_in_s", "fade_out_s",
            "loudness_lufs", "music_db", "effects_db", "duck_music")  # fmt: skip


class Preset(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    look: Look
    finish: dict = {}
    builtin: bool = False


BUILTIN = [
    Preset(name="Neo-noir night", builtin=True, finish={"grain": 0.35, "fade_out_s": 1.0}, look=Look(
        style="grounded neo-noir, naturalistic", palette=["#e08a3c", "#123840", "#0b0f14"],
        palette_notes="sodium orange against teal shadows", contrast="low-key, deep blacks",
        film_stock="Kodak Vision3 500T", grain="visible fine grain",
        lens="vintage anamorphic, oval bokeh", avoid="flat lighting, bright daylight")),
    Preset(name="Warm indie drama", builtin=True, finish={"grain": 0.2}, look=Look(
        style="intimate indie drama, available light", palette=["#d9a066", "#7a5c43", "#e8dcc6"],
        palette_notes="honeyed highlights, soft browns", contrast="gentle contrast, lifted shadows",
        film_stock="Kodak Vision3 250D", grain="fine grain", lens="soft vintage primes, shallow focus",
        avoid="neon, glossy commercial lighting")),
    Preset(name="Cold sci-fi", builtin=True, finish={"grain": 0.05}, look=Look(
        style="restrained, architectural science fiction", palette=["#9fb8c8", "#1c2a33", "#f2f5f7"],
        palette_notes="steel blue and clean white", contrast="crisp, controlled highlights",
        film_stock="large-format digital", lens="modern spherical, sharp to the edges",
        avoid="warm tungsten light, clutter")),
    Preset(name="Documentary", builtin=True, finish={"grain": 0.15, "match_colour": 0.3}, look=Look(
        style="observational documentary realism", palette_notes="true-to-life, slightly desaturated",
        contrast="natural contrast", film_stock="Super 16", grain="noticeable 16mm grain",
        lens="zoom lens, deep focus", avoid="stylised lighting, heavy colour grading")),
    Preset(name="Black and white", builtin=True, finish={"grain": 0.4}, look=Look(
        style="classic black-and-white cinema", palette=["#f0f0f0", "#7a7a7a", "#101010"],
        palette_notes="monochrome, full tonal range", contrast="strong directional light",
        film_stock="Kodak Double-X 5222", grain="organic grain", avoid="colour, sepia tint")),
]  # fmt: skip


def presets(session: Session) -> list[Preset]:
    row = session.get(AppSetting, KEY)
    mine = [Preset.model_validate(p) for p in (row.value.get("items", []) if row else [])]
    return [*mine, *BUILTIN]


def find(session: Session, name: str) -> Preset | None:
    return next((p for p in presets(session) if p.name.lower() == name.strip().lower()), None)


def save_from(session: Session, project: Project, name: str) -> Preset:
    """Keep this project's look and finishing under a name; the same name is replaced."""
    name = name.strip()
    settings = edit_settings(load(session, project.id)).model_dump()
    preset = Preset(name=name, look=project_look(project.look),
                    finish={k: settings[k] for k in PORTABLE})  # fmt: skip
    _store(session, [p for p in presets(session)
                     if not p.builtin and p.name.lower() != name.lower()] + [preset])  # fmt: skip
    return preset


def remove(session: Session, name: str) -> bool:
    mine = [p for p in presets(session) if not p.builtin]
    kept = [p for p in mine if p.name.lower() != name.strip().lower()]
    _store(session, kept)
    return len(kept) < len(mine)


def _store(session: Session, items: list[Preset]) -> None:
    row = session.get(AppSetting, KEY) or AppSetting(key=KEY)
    row.value = {"items": [p.model_dump() for p in items]}
    session.add(row)
    session.commit()


def apply(session: Session, project: Project, preset: Preset) -> Project:
    row = load(session, project.id)
    finish = {k: v for k, v in preset.finish.items() if k in PORTABLE}
    row.settings = EditSettings.model_validate({**(row.settings or {}), **finish}).model_dump()
    project.look = preset.look.model_dump()
    project.updated_at = utcnow()
    session.add(project)
    save(session, row)
    session.refresh(project)
    return project
