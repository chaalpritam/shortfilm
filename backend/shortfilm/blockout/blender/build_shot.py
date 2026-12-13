"""Runs inside Blender: build a blockout scene from a layout JSON and save it as a .blend.

    blender -b --factory-startup --python build_shot.py -- LAYOUT.json OUT.blend [RENDER_DIR PASSES SAMPLES]

With RENDER_DIR it also renders the passes (see render_passes.py) in the same process.
Self-contained on purpose: Blender's Python cannot import the app's packages or pydantic.
Mannequins are jointed primitives (empties for joints) so a pose is just joint rotations and
the joints double as pose keypoints.
"""

import json
import math
import sys
import traceback
from pathlib import Path

import bmesh
import bpy
from mathutils import Quaternion, Vector

sys.path.insert(0, str(Path(__file__).parent))

# Joint rotations in degrees (local X, Y, Z). A negative Y swings a hanging limb forward.
# "pelvis_z" is the pelvis height as a fraction of standing; "pelvis_pitch" tips the body.
POSES = {
    "stand": {},
    "walk": {},
    "sit": {"pelvis_z": 0.53, "hip_l": (0, -88, 0), "hip_r": (0, -88, 0), "knee_l": (0, 88, 0),
            "knee_r": (0, 88, 0), "spine": (0, -4, 0), "shoulder_l": (0, -28, 0),
            "shoulder_r": (0, -28, 0), "elbow_l": (0, -48, 0), "elbow_r": (0, -48, 0)},
    "lean": {"spine": (0, -22, 0), "shoulder_l": (0, -48, 0), "shoulder_r": (0, -48, 0),
             "elbow_l": (0, -22, 0), "elbow_r": (0, -22, 0)},
    "reach": {"spine": (0, -8, 0), "shoulder_r": (0, -80, 0), "elbow_r": (0, -6, 0)},
    "point": {"shoulder_r": (0, -90, 0), "elbow_r": (0, 0, 0)},
    "crouch": {"pelvis_z": 0.52, "hip_l": (0, -105, 0), "hip_r": (0, -105, 0),
               "knee_l": (0, 125, 0), "knee_r": (0, 125, 0), "spine": (0, -25, 0),
               "shoulder_l": (0, -30, 0), "shoulder_r": (0, -30, 0)},
    "lie": {"pelvis_z": 0.16, "pelvis_pitch": -90},
}  # fmt: skip
JOINTS = ["spine", "neck", "head", "shoulder_l", "elbow_l", "wrist_l", "shoulder_r", "elbow_r",
          "wrist_r", "hip_l", "knee_l", "ankle_l", "hip_r", "knee_r", "ankle_r"]  # fmt: skip


def script_args() -> list[str]:
    argv = sys.argv
    return argv[argv.index("--") + 1 :] if "--" in argv else []


# ---------- meshes ----------


def _unit_meshes() -> dict[str, bpy.types.Mesh]:
    meshes = {}
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    bmesh.ops.translate(bm, verts=bm.verts, vec=(0, 0, 0.5))  # origin at the bottom face
    meshes["box"] = bpy.data.meshes.new("unit_box")
    bm.to_mesh(meshes["box"])
    bm.free()

    bm = bmesh.new()
    bmesh.ops.create_cone(bm, cap_ends=True, segments=16, radius1=0.5, radius2=0.5, depth=1.0)
    bmesh.ops.translate(bm, verts=bm.verts, vec=(0, 0, 0.5))
    meshes["cylinder"] = bpy.data.meshes.new("unit_cylinder")
    bm.to_mesh(meshes["cylinder"])
    bm.free()

    bm = bmesh.new()  # limb: radius 1, hangs from its origin down to z = -1
    bmesh.ops.create_cone(bm, cap_ends=True, segments=12, radius1=1.0, radius2=1.0, depth=1.0)
    bmesh.ops.translate(bm, verts=bm.verts, vec=(0, 0, -0.5))
    meshes["limb"] = bpy.data.meshes.new("unit_limb")
    bm.to_mesh(meshes["limb"])
    bm.free()

    bm = bmesh.new()
    bmesh.ops.create_uvsphere(bm, u_segments=16, v_segments=10, radius=1.0)
    meshes["sphere"] = bpy.data.meshes.new("unit_sphere")
    bm.to_mesh(meshes["sphere"])
    bm.free()
    for m in meshes.values():
        for poly in m.polygons:
            poly.use_smooth = m.name in ("unit_sphere", "unit_limb")
    return meshes


def _object_color_material() -> bpy.types.Material:
    """One material for everything; each object's colour comes from ``Object.color``."""
    mat = bpy.data.materials.new("sf_object_color")
    mat.use_nodes = True
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    bsdf = nodes.get("Principled BSDF")
    info = nodes.new("ShaderNodeObjectInfo")
    links.new(info.outputs["Color"], bsdf.inputs["Base Color"])
    bsdf.inputs["Roughness"].default_value = 0.65
    return mat


def _mesh_obj(name, mesh, mat, color, parent=None, location=(0, 0, 0), scale=(1, 1, 1)):
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    if not obj.data.materials:
        obj.data.materials.append(mat)
    obj.color = (*color, 1.0)
    obj.parent = parent
    obj.location = location
    obj.scale = scale
    return obj


def _empty(name, parent=None, location=(0, 0, 0)):
    obj = bpy.data.objects.new(name, None)
    obj.empty_display_size = 0.05
    obj.empty_display_type = "SPHERE"
    bpy.context.scene.collection.objects.link(obj)
    obj.parent = parent
    obj.location = location
    obj.rotation_mode = "XYZ"
    return obj


# ---------- mannequins ----------


def build_mannequin(actor: dict, meshes, mat) -> dict:
    name, color, s = actor["name"], tuple(actor["color"]), actor["height"] / 1.72
    root = _empty(name)
    root.empty_display_type = "CIRCLE"
    root.empty_display_size = 0.35
    root["actor"] = name
    root["mask_color"] = list(actor["mask_color"])
    j = {"root": root}
    j["pelvis"] = _empty(f"{name}:pelvis", root, (0, 0, 0.95 * s))
    j["spine"] = _empty(f"{name}:spine", j["pelvis"])
    j["neck"] = _empty(f"{name}:neck", j["spine"], (0, 0, 0.55 * s))
    j["head"] = _empty(f"{name}:head", j["neck"], (0, 0, 0.13 * s))
    for side, sign in (("l", 1), ("r", -1)):
        j[f"shoulder_{side}"] = _empty(
            f"{name}:shoulder_{side}", j["spine"], (0, sign * 0.2 * s, 0.5 * s)
        )
        j[f"elbow_{side}"] = _empty(f"{name}:elbow_{side}", j[f"shoulder_{side}"], (0, 0, -0.3 * s))
        j[f"wrist_{side}"] = _empty(f"{name}:wrist_{side}", j[f"elbow_{side}"], (0, 0, -0.27 * s))
        j[f"hip_{side}"] = _empty(f"{name}:hip_{side}", j["pelvis"], (0, sign * 0.1 * s, -0.02 * s))
        j[f"knee_{side}"] = _empty(f"{name}:knee_{side}", j[f"hip_{side}"], (0, 0, -0.45 * s))
        j[f"ankle_{side}"] = _empty(f"{name}:ankle_{side}", j[f"knee_{side}"], (0, 0, -0.45 * s))
        # Keypoint helpers on the head.
        j[f"eye_{side}"] = _empty(
            f"{name}:eye_{side}", j["head"], (0.09 * s, sign * 0.035 * s, 0.03 * s)
        )
        j[f"ear_{side}"] = _empty(f"{name}:ear_{side}", j["head"], (0.0, sign * 0.1 * s, 0.0))
    j["nose"] = _empty(f"{name}:nose", j["head"], (0.115 * s, 0, 0))

    parts = [
        ("torso", "box", j["spine"], (0, 0, 0.02 * s), (0.22 * s, 0.36 * s, 0.53 * s)),
        ("pelvis_mesh", "box", j["pelvis"], (0, 0, -0.1 * s), (0.2 * s, 0.3 * s, 0.14 * s)),
        ("neck_mesh", "limb", j["neck"], (0, 0, 0.08 * s), (0.045 * s, 0.045 * s, 0.1 * s)),
        ("head_mesh", "sphere", j["head"], (0, 0, 0), (0.105 * s, 0.09 * s, 0.12 * s)),
        ("nose_mesh", "box", j["head"], (0.1 * s, 0, -0.02 * s), (0.05 * s, 0.03 * s, 0.04 * s)),
    ]
    for side in ("l", "r"):
        parts += [
            (f"upper_arm_{side}", "limb", j[f"shoulder_{side}"], (0, 0, 0), (0.05 * s, 0.05 * s, 0.3 * s)),
            (f"forearm_{side}", "limb", j[f"elbow_{side}"], (0, 0, 0), (0.042 * s, 0.042 * s, 0.27 * s)),
            (f"hand_{side}", "box", j[f"wrist_{side}"], (0, 0, -0.1 * s), (0.05 * s, 0.08 * s, 0.1 * s)),
            (f"thigh_{side}", "limb", j[f"hip_{side}"], (0, 0, 0), (0.075 * s, 0.075 * s, 0.45 * s)),
            (f"shin_{side}", "limb", j[f"knee_{side}"], (0, 0, 0), (0.055 * s, 0.055 * s, 0.45 * s)),
            (f"foot_{side}", "box", j[f"ankle_{side}"], (0.06 * s, 0, -0.03 * s), (0.24 * s, 0.09 * s, 0.07 * s)),
        ]  # fmt: skip
    for part, shape, parent, loc, scale in parts:
        obj = _mesh_obj(f"{name}:{part}", meshes[shape], mat, color, parent, loc, scale)
        obj["actor"] = name
    if actor.get("prop"):
        obj = _mesh_obj(
            f"{name}:prop",
            meshes["box"],
            mat,
            (0.9, 0.85, 0.3),
            j["wrist_r"],
            (0.04 * s, 0, -0.2 * s),
            (0.08 * s, 0.05 * s, 0.12 * s),
        )
        obj["prop"] = actor["prop"]
    return j


def _key_rot(obj, frame, rot_deg):
    obj.rotation_euler = tuple(math.radians(a) for a in rot_deg)
    obj.keyframe_insert("rotation_euler", frame=frame)


def apply_pose(j: dict, pose: str, frame: int, height: float, phase: float | None = None):
    spec = POSES.get(pose, {})
    s = height / 1.72
    pelvis = j["pelvis"]
    pelvis.location = (0, 0, 0.95 * s * spec.get("pelvis_z", 1.0))
    pelvis.keyframe_insert("location", frame=frame)
    _key_rot(pelvis, frame, (0, spec.get("pelvis_pitch", 0), 0))
    for joint in JOINTS:
        if joint == "head":
            continue  # the head is animated separately (talking)
        rot = spec.get(joint, (0, 0, 0))
        if pose == "walk" and phase is not None:
            swing = math.sin(phase)
            rot = {
                "hip_l": (0, -25 * swing, 0), "hip_r": (0, 25 * swing, 0),
                "knee_l": (0, max(0.0, 35 * -math.sin(phase - 1.2)), 0),
                "knee_r": (0, max(0.0, 35 * math.sin(phase - 1.2)), 0),
                "shoulder_l": (0, 18 * swing, 0), "shoulder_r": (0, -18 * swing, 0),
                "elbow_l": (0, -12, 0), "elbow_r": (0, -12, 0),
            }.get(joint, (0, 0, 0))  # fmt: skip
        _key_rot(j[joint], frame, rot)


def animate_actor(j: dict, actor: dict, frames: int):
    prefs = bpy.context.preferences.edit
    keys = sorted(actor["keys"], key=lambda k: k["frame"])
    root, height = j["root"], actor["height"]
    yaw_prev = None
    prefs.keyframe_new_interpolation_type = "LINEAR"
    for k in keys:
        yaw = k["yaw"]
        if yaw_prev is not None:  # unwrap so the actor never spins the long way round
            while yaw - yaw_prev > 180:
                yaw -= 360
            while yaw - yaw_prev < -180:
                yaw += 360
        yaw_prev = yaw
        root.location = (k["x"], k["y"], 0)
        root.keyframe_insert("location", frame=k["frame"])
        root.rotation_euler = (0, 0, math.radians(yaw))
        root.keyframe_insert("rotation_euler", frame=k["frame"])
    prefs.keyframe_new_interpolation_type = "BEZIER"

    for i, k in enumerate(keys):
        nxt = keys[i + 1] if i + 1 < len(keys) else None
        if k["pose"] == "walk" and nxt is not None and nxt["pose"] == "walk":
            for f in range(k["frame"], nxt["frame"] + 1, 6):
                apply_pose(j, "walk", f, height, phase=(f - k["frame"]) / 24 * 2 * math.pi)
        else:
            apply_pose(j, k["pose"], k["frame"], height)

    # Speakers nod a little so a dialogue shot does not look frozen.
    talking = any(k.get("talking") for k in keys)
    for f in range(1, frames + 1, 8 if talking else max(frames, 1)):
        nod = 4.0 * (1 if (f // 8) % 2 else -1) if talking else 0.0
        _key_rot(j["head"], f, (0, nod, 0))


# ---------- camera, lights, world ----------


def build_camera(keys: list[dict], sensor: float, aspect: float):
    data = bpy.data.cameras.new("Camera")
    data.sensor_fit = "HORIZONTAL"
    data.sensor_width = sensor
    data.clip_start = 0.05
    data.clip_end = 300
    cam = bpy.data.objects.new("Camera", data)
    bpy.context.scene.collection.objects.link(cam)
    cam.rotation_mode = "QUATERNION"
    prev = None
    for k in keys:
        loc, target = Vector(k["location"]), Vector(k["target"])
        direction = target - loc
        if direction.length < 1e-6:
            direction = Vector((0, 1, 0))
        q = direction.to_track_quat("-Z", "Y")
        if k.get("roll"):
            q = q @ Quaternion((0, 0, 1), math.radians(k["roll"]))
        if prev is not None and prev.dot(q) < 0:
            q.negate()
        prev = q
        cam.location = loc
        cam.rotation_quaternion = q
        cam.keyframe_insert("location", frame=k["frame"])
        cam.keyframe_insert("rotation_quaternion", frame=k["frame"])
        data.lens = k["lens_mm"]
        data.keyframe_insert("lens", frame=k["frame"])
    bpy.context.scene.camera = cam
    return cam


def build_lights(lights: list[dict]):
    kinds = {"sun": "SUN", "area": "AREA", "point": "POINT", "spot": "SPOT"}
    for spec in lights:
        data = bpy.data.lights.new(spec["name"], kinds[spec["kind"]])
        data.color = spec["color"]
        data.energy = spec["energy"]
        if spec["kind"] == "area":
            data.size = spec["size"]
        elif spec["kind"] in ("point", "spot"):
            data.shadow_soft_size = spec["size"]
        if spec["kind"] == "spot":
            data.spot_size = math.radians(45)
        obj = bpy.data.objects.new(spec["name"], data)
        bpy.context.scene.collection.objects.link(obj)
        loc = Vector(spec["location"])
        obj.location = loc
        direction = Vector(spec["target"]) - loc
        if direction.length > 1e-6:
            obj.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()


def build_world(color, strength):
    world = bpy.data.worlds.new("World")
    bpy.context.scene.world = world
    world.color = color
    if hasattr(world, "use_nodes"):
        world.use_nodes = True
    if world.node_tree:
        bg = world.node_tree.nodes.get("Background")
        if bg:
            bg.inputs["Color"].default_value = (*color, 1.0)
            bg.inputs["Strength"].default_value = strength


# ---------- the scene ----------


def build(layout: dict, samples: int = 8):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.name = layout.get("label") or "Shot"
    scene.render.fps = layout["fps"]
    scene.frame_start, scene.frame_end = 1, layout["frames"]
    scene.render.resolution_x, scene.render.resolution_y = layout["width"], layout["height"]
    scene.render.resolution_percentage = 100
    scene.render.engine = "BLENDER_EEVEE"
    scene.eevee.taa_render_samples = samples
    scene.unit_settings.system = "METRIC"

    meshes = _unit_meshes()
    mat = _object_color_material()
    for b in layout["boxes"]:
        obj = _mesh_obj(
            b["name"],
            meshes[b["shape"]],
            mat,
            tuple(b["color"]),
            location=tuple(b["location"]),
            scale=tuple(b["size"]),
        )
        obj.rotation_euler = (0, 0, math.radians(b.get("rotation_z", 0.0)))
        obj["set"] = True
    for actor in layout["actors"]:
        joints = build_mannequin(actor, meshes, mat)
        animate_actor(joints, actor, layout["frames"])
    build_camera(
        layout["camera"], layout.get("sensor_mm", 36.0), layout["width"] / layout["height"]
    )
    build_lights(layout["lights"])
    build_world(tuple(layout["world_color"]), layout["world_strength"])
    scene["shortfilm_layout"] = json.dumps({"label": layout.get("label"),
                                            "notes": layout.get("notes", []),
                                            "version": layout.get("version")})  # fmt: skip
    scene.frame_set(1)


def main():
    args = script_args()
    layout = json.loads(Path(args[0]).read_text())
    blend = Path(args[1])
    samples = int(args[4]) if len(args) > 4 else 8
    build(layout, samples)
    print("SF_PROGRESS 0.05 Built the set")
    blend.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(blend), compress=True)
    if len(args) > 3:
        import render_passes

        still = int(args[5]) if len(args) > 5 else None
        render_passes.render_all(
            Path(args[2]), args[3].split(","), samples, start=0.05, still=still
        )


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:  # noqa: BLE001 - report a readable error to the job, then fail
        traceback.print_exc()
        print(f"SF_ERROR {type(exc).__name__}: {exc}")
        sys.exit(1)
