"""Provider catalog and per-stage resolution.

The catalog lists every provider the plan calls for. Ones with ``implemented=False`` show up in
Settings so the user can see what is coming and add keys early, but cannot be selected to run yet.

Capabilities listed for planned providers are what the plan expects; check each API's current
docs when writing its adapter, since model features change often.
"""

from typing import TYPE_CHECKING

from sqlmodel import Session

from shortfilm.models import AppSetting, Project, Shot, Stage
from shortfilm.providers.base import (
    ImageMode,
    Provider,
    ProviderInfo,
    ProviderType,
    VideoMode,
)
from shortfilm.providers.mock import MockImageProvider, MockVideoProvider

if TYPE_CHECKING:
    from shortfilm.secrets import SecretStore

_ADAPTERS: dict[str, Provider] = {}
_PLANNED: dict[str, ProviderInfo] = {}


def register_adapter(provider: Provider) -> None:
    _ADAPTERS[provider.info.id] = provider


def _planned(**kw) -> None:
    info = ProviderInfo(implemented=False, **kw)
    _PLANNED[info.id] = info


register_adapter(MockImageProvider())
register_adapter(MockVideoProvider())


def _register_builtin_breakdown() -> None:
    from shortfilm.breakdown.claude import ClaudeBreakdownProvider
    from shortfilm.breakdown.rules import RulesBreakdownProvider

    register_adapter(RulesBreakdownProvider())
    register_adapter(ClaudeBreakdownProvider())

    from shortfilm.audio.tts import MacSayProvider
    from shortfilm.blockout.provider import BlenderBlockoutProvider, SketchStoryboardProvider

    register_adapter(BlenderBlockoutProvider())
    register_adapter(SketchStoryboardProvider())
    register_adapter(MacSayProvider())

    from shortfilm.audio.elevenlabs import ElevenLabsSounds, ElevenLabsVoices
    from shortfilm.audio.sound_providers import AmbienceProvider

    register_adapter(AmbienceProvider())
    register_adapter(ElevenLabsVoices())
    register_adapter(ElevenLabsSounds())

    from shortfilm.qa.claude import ClaudeCritic
    from shortfilm.qa.critic import MeasuredCritic

    register_adapter(MeasuredCritic())
    register_adapter(ClaudeCritic())

    from shortfilm.providers import fal

    for cls in (
        fal.NanoBananaProvider, fal.FluxDepthProvider, fal.SeedanceProvider, fal.KlingProvider,
        fal.VeoProvider, fal.WanVaceProvider, fal.SyncLipsyncProvider,
    ):  # fmt: skip
        register_adapter(cls())


MANUAL = ProviderInfo(
    id="manual",
    name="Manual upload",
    type=ProviderType.image,
    stages=[
        Stage.storyboard,
        Stage.lookdev,
        Stage.keyframes,
        Stage.video,
        Stage.dialogue,
        Stage.sound,
        Stage.lipsync,
    ],
    modes=["upload"],
    upload_only=True,
    notes="Make the file anywhere (e.g. Midjourney's own app) and upload it to the shot.",
)

_planned(
    id="midjourney",
    name="Midjourney",
    type=ProviderType.image,
    stages=[Stage.lookdev, Stage.keyframes],
    modes=[ImageMode.text_to_image, ImageMode.reference_images],
    notes="No official API: copy the prompt from the shot and upload the result.",
)
_planned(
    id="runway",
    name="Runway",
    type=ProviderType.video,
    stages=[Stage.video],
    modes=[VideoMode.image_to_video, VideoMode.video_to_video],
    secrets=["RUNWAY_API_KEY"],
)
_planned(
    id="luma",
    name="Luma",
    type=ProviderType.video,
    stages=[Stage.video],
    modes=[VideoMode.image_to_video, VideoMode.video_to_video],
    secrets=["LUMA_API_KEY"],
)


def catalog() -> list[ProviderInfo]:
    infos = [p.current_info() for p in _ADAPTERS.values()] + [MANUAL] + list(_PLANNED.values())
    return sorted(infos, key=lambda i: (not i.implemented, i.type, i.name))


def info(provider_id: str) -> ProviderInfo | None:
    if provider_id == MANUAL.id:
        return MANUAL
    adapter = _ADAPTERS.get(provider_id)
    return adapter.current_info() if adapter else _PLANNED.get(provider_id)


def adapter(provider_id: str) -> Provider | None:
    return _ADAPTERS.get(provider_id)


def available(secrets: "SecretStore | None", stage: Stage) -> list[str]:
    """Providers that could run this stage right now: installed, with their keys."""
    return [
        i.id
        for i in runnable_for(stage)
        if not _ADAPTERS[i.id].problem()
        and all(secrets is not None and secrets.get(n) for n in i.secrets)
    ]


def known_secret_names() -> set[str]:
    return {name for i in catalog() for name in (*i.secrets, *i.optional_secrets)}


def runnable_for(stage: Stage) -> list[ProviderInfo]:
    infos = [p.info for p in _ADAPTERS.values() if stage in p.info.stages]
    return sorted(infos, key=lambda i: not i.preferred)  # stable: registration order otherwise


# ---------- stage defaults ----------

STAGE_DEFAULTS_KEY = "stage_defaults"


def stage_defaults(session: Session) -> dict[str, str]:
    row = session.get(AppSetting, STAGE_DEFAULTS_KEY)
    return dict(row.value) if row else {}


def set_stage_defaults(session: Session, defaults: dict[str, str]) -> dict[str, str]:
    row = session.get(AppSetting, STAGE_DEFAULTS_KEY) or AppSetting(key=STAGE_DEFAULTS_KEY)
    row.value = defaults
    session.add(row)
    session.commit()
    return defaults


def resolve(session: Session, stage: Stage, project: Project, shot: Shot | None) -> str | None:
    """Shot override → project override → global default → first runnable provider."""
    for choice in (
        shot.provider_overrides.get(stage) if shot else None,
        project.provider_overrides.get(stage),
        stage_defaults(session).get(stage),
    ):
        if choice:
            return choice
    runnable = runnable_for(stage)
    return runnable[0].id if runnable else None


_register_builtin_breakdown()
