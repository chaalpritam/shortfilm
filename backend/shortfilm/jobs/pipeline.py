"""``pipeline.run``: take a scene (or the film) as far as it can go in one go.

Each step is the same job the buttons run, only filling in what is missing or out of date.
Steps that need a tool that isn't set up are skipped and say why, so without any API key this
still gets a scene to boards, scratch dialogue, blockouts and a playable cut. Nothing is
approved on the user's behalf.
"""

import shutil
from collections.abc import Iterable

from pydantic import BaseModel
from sqlmodel import Session

from shortfilm.jobs.context import JobContext
from shortfilm.jobs.registry import get_handler, job_handler
from shortfilm.models import Project, Stage
from shortfilm.providers import registry
from shortfilm.providers.base import ProviderError

# step id → (title, job, stage that picks the provider, share of the progress bar)
STEPS: dict[str, tuple[str, str, Stage | None, float]] = {
    "storyboards": ("Storyboards", "storyboard.generate", Stage.storyboard, 1),
    "dialogue": ("Scratch dialogue", "dialogue.generate", Stage.dialogue, 1),
    "blockout": ("Blockouts", "blockout.render", Stage.blockout, 4),
    "keyframes": ("Keyframes", "keyframes.generate", Stage.keyframes, 3),
    "takes": ("Video takes", "takes.generate", Stage.video, 6),
    "qa": ("Quality check", "qa.review", Stage.qa, 1),
    "render": ("Cut together", "edit.render", None, 1),
}
PRACTICE = {"mock-image", "mock-video"}  # only used when picked by name


class Step(BaseModel):
    id: str
    title: str
    ready: bool
    provider: str | None = None
    why_not: str | None = None
    estimate_usd: float = 0.0


def plan(session: Session, project: Project, secrets, scene_id: str | None = None) -> list[Step]:
    """What each step would use and cost now. Costs of later steps are rough: they depend on
    what the earlier ones make."""
    out = []
    for step_id, (title, kind, stage, _) in STEPS.items():
        step = Step(id=step_id, title=title, ready=True)
        params: dict = {}
        if stage == Stage.video:
            ready = [p for p in registry.available(secrets, stage) if p not in PRACTICE]
            chosen = project.provider_overrides.get(stage) or registry.stage_defaults(session).get(
                stage
            )
            if chosen:
                _choose(step, chosen, secrets)
            elif ready:
                step.provider = "auto"
            else:
                step.ready, step.why_not = False, "No video model has a key: make takes by hand"
            params["available"] = ready
        elif stage:
            _choose(step, registry.resolve(session, stage, project, None), secrets,
                    picked=bool(project.provider_overrides.get(stage)
                                or registry.stage_defaults(session).get(stage)))  # fmt: skip
        if step.ready:
            params |= {"provider": step.provider, "scene_id": scene_id, "variants": 2}
            handler = get_handler(kind)
            step.estimate_usd = round(handler.estimate(params, project, session), 4)
        out.append(step)
    return out


def _choose(step: Step, provider_id: str | None, secrets, *, picked: bool = True) -> None:
    info = registry.info(provider_id or "")
    step.provider = provider_id
    if info is None or info.upload_only or not info.implemented:
        step.why_not = "Made by hand: upload the files to each shot"
    elif info.id in PRACTICE and not picked:
        step.why_not = "No model has a key: copy the prompts and upload the pictures by hand"
    elif info.problem:
        step.why_not = info.problem
    elif missing := [n for n in info.secrets if not (secrets and secrets.get(n))]:
        step.why_not = f"{info.name} needs {', '.join(missing)}"
    step.ready = step.why_not is None


def _wanted(params: dict) -> list[str]:
    steps = params.get("steps") or list(STEPS)
    if unknown := set(steps) - set(STEPS):
        raise ProviderError(f"Unknown steps: {', '.join(sorted(unknown))}")
    return [s for s in STEPS if s in steps]


class _Keys:
    """Estimators get params, not the key store; ``available`` says which models have keys."""

    def __init__(self, names: Iterable[str]):
        self.names = set(names)

    def get(self, name: str) -> str | None:
        return "set" if name in self.names else None


def _estimate(params: dict, project: Project, session: Session) -> float:
    keys = _Keys(params.get("keys") or [])
    wanted = set(params.get("steps") or STEPS)
    return round(sum(s.estimate_usd for s in plan(session, project, keys, params.get("scene_id"))
                     if s.id in wanted), 4)  # fmt: skip


class StepContext(JobContext):
    """The same job, with its own working folder and its own slice of the progress bar."""

    def __init__(self, parent: JobContext, name: str, base: float, share: float):
        self.__dict__.update(parent.__dict__)
        self.workdir = parent.workdir / name
        self.workdir.mkdir()
        self._parent, self._base, self._share = parent, base, share

    def progress(self, fraction: float, message: str = "") -> None:
        fraction = max(0.0, min(1.0, fraction))
        self._parent.progress(self._base + self._share * fraction, message)

    def cleanup(self) -> None:
        shutil.rmtree(self.workdir, ignore_errors=True)


@job_handler(
    "pipeline.run",
    title="Run everything",
    description="Every step that can run without you, for a scene or the whole film.",
    estimate=_estimate,
)
async def run_pipeline(ctx: JobContext, params: dict) -> dict:
    wanted = _wanted(params)
    total = sum(STEPS[s][3] for s in wanted)
    done: list[dict] = []
    base = 0.0
    for step_id in wanted:
        title, kind, _, weight = STEPS[step_id]
        # Planned again each time: what came before decides what this step has to do.
        with ctx.session() as s:
            step = next(p for p in plan(s, s.get(Project, ctx.project_id), ctx.secrets, ctx.scene_id)
                        if p.id == step_id)  # fmt: skip
        if not step.ready:
            done.append({"step": title, "status": "skipped", "detail": step.why_not})
            base += weight / total
            continue
        child = StepContext(ctx, step_id, base, weight / total)
        child.progress(0.0, title)
        options = {"provider": step.provider} if step.provider else {}
        options |= (params.get("options") or {}).get(step_id, {})
        try:
            result = await get_handler(kind).run(child, options) or {}
            counts = {k: v for k, v in result.items() if isinstance(v, int | float)}
            done.append({"step": title, "status": "done", "detail": counts,
                         "problems": result.get("problems") or []})  # fmt: skip
        except ProviderError as exc:
            # One step failing shouldn't waste the rest: the film still cuts with what it has.
            done.append({"step": title, "status": "failed", "detail": str(exc)[:400]})
        finally:
            child.cleanup()
        base += weight / total
    if done and all(d["status"] == "failed" for d in done):
        raise ProviderError("; ".join(f"{d['step']}: {d['detail']}" for d in done)[:600])
    return {"steps": done}
