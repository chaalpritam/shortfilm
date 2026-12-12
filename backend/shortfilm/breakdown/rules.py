"""Offline, rule-based breakdown: a sensible first shot list with no API key and no cost.

Per scene: an establishing wide, a shot per action paragraph, and shot/reverse-shot coverage
for dialogue on one side of the line, with eyelines that face each other. Good enough to
drive the blockout and to edit by hand; the Claude breakdown is far better at intent.
"""

from shortfilm.breakdown.base import BreakdownProvider, BreakdownRequest, BreakdownResult
from shortfilm.breakdown.spec import (
    SIZE_LENS_MM,
    BlockingBeat,
    Continuity,
    DialogueLine,
    Eyeline,
    SceneBreakdown,
    ShotSpec,
    WardrobeState,
)
from shortfilm.models import Stage
from shortfilm.providers.base import ProviderInfo, ProviderType


def _words(text: str) -> int:
    return len(text.split())


def _clamp(x: float, lo: float, hi: float) -> float:
    return round(min(max(x, lo), hi), 1)


class RulesBreakdownProvider(BreakdownProvider):
    info = ProviderInfo(
        id="rules-breakdown",
        name="Rule-based breakdown (offline)",
        type=ProviderType.llm,
        stages=[Stage.breakdown],
        notes="Wide + action shots + shot/reverse-shot dialogue coverage. Free; edit by hand.",
    )

    def estimate(self, requests: list[BreakdownRequest]) -> float:
        return 0.0

    async def breakdown_scene(self, req: BreakdownRequest, ctx, secrets) -> BreakdownResult:
        return BreakdownResult(breakdown=self.build(req), model="rules")

    def build(self, req: BreakdownRequest) -> SceneBreakdown:
        continuity = self._continuity(req)
        present = list(req.characters)
        shots: list[ShotSpec] = []

        def shot(size: str, description: str, **kw) -> ShotSpec:
            s = ShotSpec(
                description=description,
                size=size,
                lens_mm=SIZE_LENS_MM[size],
                camera_side="A",
                continuity=continuity.model_copy(deep=True),
                **kw,
            )
            shots.append(s)
            return s

        where = req.location.title() if req.location else "the location"
        shot(
            "wide",
            f"Establishing wide of {where}.",
            subjects=present,
            duration_s=3.0,
            blocking=[
                BlockingBeat(character=c, action="in place as the scene opens", position="")
                for c in present
            ],
        )

        # Who looks which way: first speaker frame-left looking right, the other the reverse.
        speakers = [e["character"] for e in req.elements if e.get("type") == "dialogue"]
        order = list(dict.fromkeys(speakers))
        looks = {name: ("right" if i % 2 == 0 else "left") for i, name in enumerate(order)}
        last_speaker = None
        for el in req.elements:
            kind = el.get("type")
            if kind == "action":
                text = " ".join(el.get("text", "").split())
                named = [c for c in present if c.lower() in text.lower()]
                shot(
                    "medium_wide" if len(named) != 1 else "medium",
                    text,
                    subjects=named,
                    duration_s=_clamp(_words(text) / 3, 2, 8),
                    blocking=[
                        BlockingBeat(character=c, action=text[:120], position="") for c in named
                    ],
                )
            elif kind == "dialogue":
                name = el["character"]
                line = " ".join(el.get("text", "").split())
                ext = (el.get("extension") or "").upper().replace(" ", "")
                if any(x in ext for x in ("V.O", "O.S", "O.C", "VO", "OS")):
                    # Off-screen voice: play the line over whoever is on screen reacting.
                    on_screen = [c for c in present if c != name and c in order] or [
                        c for c in present if c != name
                    ]
                    listener = on_screen[-1] if on_screen else None
                    voice = f"{name.title()} ({el.get('extension')})"
                    shot(
                        "medium_close" if listener else "insert",
                        f"{listener.title()} reacts as {voice} is heard."
                        if listener
                        else f"{voice} is heard.",
                        subjects=[listener] if listener else [],
                        dialogue=[DialogueLine(character=name, line=line)],
                        eyelines=[Eyeline(character=listener, looks=looks.get(listener, "left"))]
                        if listener
                        else [],
                        duration_s=_clamp(_words(line) / 2.5 + 1.5, 1.5, 15),
                    )
                    continue
                listener = next((o for o in order if o != name), None)
                first_time = name != last_speaker and len(shots) <= 2
                size = "over_the_shoulder" if first_time and listener else "close"
                shot(
                    size,
                    f"{name.title()} speaks"
                    + (
                        f" over {listener.title()}'s shoulder"
                        if size == "over_the_shoulder"
                        else ""
                    )
                    + ".",
                    subjects=[name],
                    dialogue=[DialogueLine(character=name, line=line)],
                    eyelines=[Eyeline(character=name, looks=looks.get(name, "right"))],
                    duration_s=_clamp(_words(line) / 2.5 + 1.0, 1.5, 15),
                )
                last_speaker = name
        synopsis = next(
            (" ".join(e["text"].split()) for e in req.elements if e.get("type") == "action"),
            req.heading,
        )
        return SceneBreakdown(synopsis=synopsis[:200], shots=shots)

    def _continuity(self, req: BreakdownRequest) -> Continuity:
        wardrobe = []
        for note in req.bible:
            outfit = note.attributes.get("wardrobe")
            if note.kind == "character" and note.name in req.characters and outfit:
                wardrobe.append(WardrobeState(character=note.name, wardrobe=str(outfit)))
        prev = req.previous_continuity
        if prev:
            # Wardrobe carries across cuts unless the Bible says otherwise.
            known = {w.character for w in wardrobe}
            wardrobe += [
                w
                for w in prev.wardrobe
                if w.character in req.characters and w.character not in known
            ]
        weather = prev.weather if prev and req.time_of_day in {"CONTINUOUS", "SAME"} else ""
        time = req.time_of_day
        if prev and time in {"CONTINUOUS", "SAME", "LATER", "MOMENTS LATER"}:
            time = prev.time_of_day or time
        return Continuity(time_of_day=time, weather=weather, wardrobe=wardrobe)
