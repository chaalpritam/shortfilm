"""Join a shot with the one after it, for when a breakdown cuts too much."""

from shortfilm.breakdown.spec import ShotSpec, normalize_spec


def merge_specs(a: ShotSpec, b: ShotSpec, seconds: float) -> ShotSpec:
    """The first shot's framing, with the second's action, lines and time added on."""
    out = a.model_copy(deep=True)
    out.description = " ".join(x.strip() for x in (a.description, b.description) if x.strip())
    out.subjects = list(dict.fromkeys([*a.subjects, *b.subjects]))
    out.dialogue = [*a.dialogue, *b.dialogue]
    out.duration_s = seconds
    if out.camera_move == "static":
        out.camera_move = b.camera_move
    if out.movement_direction == "none":
        out.movement_direction = b.movement_direction
    acts = {beat.character: beat for beat in out.blocking}
    for beat in b.blocking:
        mine = acts.get(beat.character)
        if mine is None:
            out.blocking.append(beat)
        elif beat.action and beat.action != mine.action:
            mine.action = f"{mine.action}, then {beat.action}" if mine.action else beat.action
    seen = {e.character for e in out.eyelines}
    out.eyelines += [e for e in b.eyelines if e.character not in seen]
    for field in ("wardrobe", "props_in_hand", "physical_state"):
        mine = getattr(out.continuity, field)
        have = {x.character for x in mine}
        mine += [x for x in getattr(b.continuity, field) if x.character not in have]
    return normalize_spec(out)
