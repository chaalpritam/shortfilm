"""Runs inside Blender: render a blockout's passes from the open .blend.

    blender -b SHOT.blend --python render_passes.py -- OUT_DIR PASSES SAMPLES

PASSES is a comma list of: beauty, depth, normal, mask, pose. Frames go to OUT_DIR/<pass>/;
pose keypoints to OUT_DIR/pose.json; depth range and mask colours to OUT_DIR/meta.json.
Works on any .blend made by build_shot.py, including one the user edited by hand: actors are
found by their ``actor`` custom property and joint names.
"""

import json
import sys
import traceback
from pathlib import Path

import bpy
from bpy_extras.object_utils import world_to_camera_view
from mathutils import Vector

# OpenPose COCO-18 order → joint empty suffix.
KEYPOINTS = [
    ("nose", "nose"), ("neck", "neck"), ("r_shoulder", "shoulder_r"), ("r_elbow", "elbow_r"),
    ("r_wrist", "wrist_r"), ("l_shoulder", "shoulder_l"), ("l_elbow", "elbow_l"),
    ("l_wrist", "wrist_l"), ("r_hip", "hip_r"), ("r_knee", "knee_r"), ("r_ankle", "ankle_r"),
    ("l_hip", "hip_l"), ("l_knee", "knee_l"), ("l_ankle", "ankle_l"), ("r_eye", "eye_r"),
    ("l_eye", "eye_l"), ("r_ear", "ear_r"), ("l_ear", "ear_l"),
]  # fmt: skip


def script_args() -> list[str]:
    argv = sys.argv
    return argv[argv.index("--") + 1 :] if "--" in argv else []


class Progress:
    def __init__(self, start: float, total_frames: int):
        self.start, self.total, self.done, self.label = start, max(total_frames, 1), 0, ""

    def frame_done(self, *_args):
        self.done += 1
        frac = self.start + (1 - self.start) * 0.97 * self.done / self.total
        print(f"SF_PROGRESS {frac:.3f} Rendering {self.label}", flush=True)


def _set_view(scene, name: str):
    try:
        scene.view_settings.view_transform = name
        return True
    except TypeError:
        return False


def _render(scene, out: Path, fmt: str):
    out.mkdir(parents=True, exist_ok=True)
    settings = scene.render.image_settings
    settings.file_format = fmt
    settings.color_mode = "RGB"
    if fmt == "JPEG":
        settings.quality = 90
    scene.render.filepath = str(out / "f_")
    bpy.ops.render.render(animation=True)


def _emission_override(name: str, build) -> bpy.types.Material:
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    emission = nt.nodes.new("ShaderNodeEmission")
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    nt.links.new(emission.outputs[0], out.inputs["Surface"])
    nt.links.new(build(nt), emission.inputs["Color"])
    return mat


def _black_world(scene, color=(0.0, 0.0, 0.0)):
    world = bpy.data.worlds.new("sf_pass_world")
    world.color = color
    if hasattr(world, "use_nodes"):
        world.use_nodes = True
    if world.node_tree and (bg := world.node_tree.nodes.get("Background")):
        bg.inputs["Color"].default_value = (*color, 1.0)
        bg.inputs["Strength"].default_value = 1.0
    scene.world = world


def _depth_range(scene, cam) -> tuple[float, float]:
    """Near/far planes that keep depth resolution on the people and the set."""
    actor_d, set_d = [], []
    frames = sorted(
        {scene.frame_start, (scene.frame_start + scene.frame_end) // 2, scene.frame_end}
    )
    for f in frames:
        scene.frame_set(f)
        view = cam.matrix_world.inverted()
        for obj in scene.objects:
            if obj.type != "MESH" or obj.hide_render:
                continue
            for corner in obj.bound_box:
                z = -(view @ (obj.matrix_world @ Vector(corner))).z
                if z > 0:
                    (actor_d if obj.get("actor") else set_d).append(z)
    near = max(0.1, min(actor_d or set_d or [1.0]) - 0.6)
    far = min(max(set_d + actor_d or [10.0]) * 1.02, 80.0)
    return near, max(far, near + 1.0)


def _pose_json(scene, cam, path: Path):
    actors = {o["actor"] for o in scene.objects if o.get("actor") and o.type == "EMPTY"}
    width, height = scene.render.resolution_x, scene.render.resolution_y
    frames = []
    for f in range(scene.frame_start, scene.frame_end + 1):
        scene.frame_set(f)
        people = {}
        for actor in sorted(actors):
            points = []
            for _, suffix in KEYPOINTS:
                obj = scene.objects.get(f"{actor}:{suffix}")
                if obj is None:
                    points.append([0, 0, 0])
                    continue
                co = world_to_camera_view(scene, cam, obj.matrix_world.translation)
                visible = co.z > 0 and 0 <= co.x <= 1 and 0 <= co.y <= 1
                points.append(
                    [round(co.x * width, 1), round((1 - co.y) * height, 1), 1 if visible else 0]
                )
            people[actor] = points
        frames.append(people)
    path.write_text(json.dumps({
        "format": "openpose-coco18", "width": width, "height": height, "fps": scene.render.fps,
        "joints": [name for name, _ in KEYPOINTS], "frames": frames,
    }))  # fmt: skip


def render_all(
    out_dir: Path, passes: list[str], samples: int, start: float = 0.0, still: int | None = None
):
    """Render ``passes``; with ``still``, only that frame (used for storyboards)."""
    scene = bpy.context.scene
    if still is not None:
        frame = min(max(still, scene.frame_start), scene.frame_end)
        scene.frame_start = scene.frame_end = frame
    cam = scene.camera
    if cam is None:
        raise RuntimeError("the scene has no camera")
    out_dir.mkdir(parents=True, exist_ok=True)
    n_frames = scene.frame_end - scene.frame_start + 1
    rendered = [p for p in passes if p in ("beauty", "depth", "normal", "mask")]
    progress = Progress(start, n_frames * len(rendered))
    bpy.app.handlers.render_post.append(progress.frame_done)

    meta = {"frames": n_frames, "fps": scene.render.fps, "mask_colors": {}}
    for obj in scene.objects:
        if obj.type == "EMPTY" and obj.get("actor") and obj.get("mask_color"):
            meta["mask_colors"][obj["actor"]] = list(obj["mask_color"])

    if "pose" in passes:
        _pose_json(scene, cam, out_dir / "pose.json")
    near, far = _depth_range(scene, cam)
    meta["depth_near_m"], meta["depth_far_m"] = round(near, 3), round(far, 3)
    scene.frame_set(scene.frame_start)

    if "beauty" in passes:
        progress.label = "beauty"
        scene.render.engine = "BLENDER_EEVEE"
        scene.eevee.taa_render_samples = samples
        _render(scene, out_dir / "beauty", "JPEG")

    # Data passes: exact values, no tone mapping, no anti-aliasing noise in the numbers.
    raw = _set_view(scene, "Raw") or _set_view(scene, "Standard")
    try:
        scene.view_settings.look = "None"
    except (TypeError, AttributeError):
        pass
    scene.render.film_transparent = False

    if "mask" in passes:
        progress.label = "character masks"
        scene.render.engine = "BLENDER_WORKBENCH"
        shading = scene.display.shading
        shading.light = "FLAT"
        shading.color_type = "OBJECT"
        shading.show_shadows = False
        shading.show_cavity = False
        shading.show_object_outline = False
        shading.show_specular_highlight = False
        scene.display.render_aa = "OFF"
        _black_world(scene)
        for obj in scene.objects:
            if obj.type != "MESH":
                continue
            actor = obj.get("actor")
            root = scene.objects.get(actor) if actor else None
            color = list(root["mask_color"]) if root and root.get("mask_color") else [0, 0, 0]
            obj.color = (*color, 1.0)
        _render(scene, out_dir / "mask", "PNG")

    scene.render.engine = "BLENDER_EEVEE"
    scene.eevee.taa_render_samples = 1
    layer = scene.view_layers[0]
    gamma = 1.0 if raw else 2.2

    if "depth" in passes:
        progress.label = "depth"

        def depth_nodes(nt):
            cam_data = nt.nodes.new("ShaderNodeCameraData")
            remap = nt.nodes.new("ShaderNodeMapRange")
            remap.clamp = True
            remap.inputs["From Min"].default_value = near
            remap.inputs["From Max"].default_value = far
            remap.inputs["To Min"].default_value = 1.0  # near = white
            remap.inputs["To Max"].default_value = 0.0
            nt.links.new(cam_data.outputs["View Z Depth"], remap.inputs["Value"])
            g = nt.nodes.new("ShaderNodeGamma")
            g.inputs["Gamma"].default_value = gamma
            nt.links.new(remap.outputs["Result"], g.inputs["Color"])
            return g.outputs["Color"]

        _black_world(scene)
        layer.material_override = _emission_override("sf_depth", depth_nodes)
        _render(scene, out_dir / "depth", "PNG")

    if "normal" in passes:
        progress.label = "normals"

        def normal_nodes(nt):
            geo = nt.nodes.new("ShaderNodeNewGeometry")
            to_cam = nt.nodes.new("ShaderNodeVectorTransform")
            to_cam.vector_type = "NORMAL"
            to_cam.convert_from = "WORLD"
            to_cam.convert_to = "CAMERA"
            nt.links.new(geo.outputs["Normal"], to_cam.inputs["Vector"])
            # Blender camera space looks down -Z; flip Z so surfaces facing the camera are blue.
            flip = nt.nodes.new("ShaderNodeVectorMath")
            flip.operation = "MULTIPLY"
            flip.inputs[1].default_value = (1.0, 1.0, -1.0)
            nt.links.new(to_cam.outputs["Vector"], flip.inputs[0])
            half = nt.nodes.new("ShaderNodeVectorMath")
            half.operation = "MULTIPLY_ADD"
            half.inputs[1].default_value = (0.5, 0.5, 0.5)
            half.inputs[2].default_value = (0.5, 0.5, 0.5)
            nt.links.new(flip.outputs["Vector"], half.inputs[0])
            g = nt.nodes.new("ShaderNodeGamma")
            g.inputs["Gamma"].default_value = gamma
            nt.links.new(half.outputs["Vector"], g.inputs["Color"])
            return g.outputs["Color"]

        _black_world(scene, (0.5, 0.5, 1.0))
        layer.material_override = _emission_override("sf_normal", normal_nodes)
        _render(scene, out_dir / "normal", "PNG")

    layer.material_override = None
    (out_dir / "meta.json").write_text(json.dumps(meta))
    print("SF_PROGRESS 1.0 Rendered", flush=True)


def main():
    args = script_args()
    samples = int(args[2]) if len(args) > 2 else 8
    render_all(Path(args[0]), args[1].split(","), samples)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:  # noqa: BLE001 - report a readable error to the job
        traceback.print_exc()
        print(f"SF_ERROR {type(exc).__name__}: {exc}")
        sys.exit(1)
