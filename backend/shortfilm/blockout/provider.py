"""The blockout stage's provider: Blender running on this machine."""

from shortfilm.blockout.runner import find_blender, version_problem
from shortfilm.models import Stage
from shortfilm.providers.base import Provider, ProviderInfo, ProviderType

ALL_PASSES = ["beauty", "depth", "normal", "mask", "edges", "pose"]


class BlenderBlockoutProvider(Provider):
    info = ProviderInfo(
        id="blender",
        name="Blender (local)",
        type=ProviderType.blockout,
        stages=[Stage.blockout],
        modes=ALL_PASSES,
        notes="Proxy sets and mannequins staged from the shot list. Renders the shot plus depth, "
        "normals, character masks, edges and pose for the video models. Free; runs on this Mac.",
    )

    def problem(self) -> str | None:
        blender = find_blender()
        if blender is None:
            return "Blender not found: install it, or set SHORTFILM_BLENDER_PATH"
        return version_problem(blender.version)

    def model(self) -> str:
        blender = find_blender()
        return f"Blender {blender.version}" if blender else "Blender"


class SketchStoryboardProvider(Provider):
    info = ProviderInfo(
        id="sketch",
        name="Pencil sketch from staging (local)",
        type=ProviderType.image,
        stages=[Stage.storyboard],
        preferred=True,
        notes="Draws each shot as a pencil board from the blockout staging. Free, a few seconds "
        "per shot, and the framing matches what the blockout will render.",
    )

    def problem(self) -> str | None:
        blender = find_blender()
        if blender is None:
            return "Needs Blender: install it, or set SHORTFILM_BLENDER_PATH"
        return version_problem(blender.version)
