"""Staging and camera placement (pure Python, no Blender needed)."""

import math

from shortfilm.blockout.job import offscreen_characters
from shortfilm.blockout.layout import (
    SceneInfo,
    StagingContext,
    layout_scene,
    project,
    resolve_times,
)
from shortfilm.blockout.sets import pick_set
from shortfilm.breakdown.spec import BlockingBeat, Continuity, DialogueLine, ShotSpec
from shortfilm.models import Scene

CTX = StagingContext(character_order=["MAYA", "OWEN", "MCCLANE"], width=640, height=360)
ASPECT = 640 / 360
DINER = SceneInfo(heading="INT. ALL-NIGHT DINER - NIGHT", int_ext="INT", location="ALL-NIGHT DINER",
                  time_of_day="NIGHT", characters=["MAYA", "OWEN", "MCCLANE"],
                  offscreen=["MCCLANE"])  # fmt: skip


def shot(**kw) -> ShotSpec:
    return ShotSpec(**kw)


def opening() -> list[ShotSpec]:
    return [
        shot(size="wide", subjects=["MAYA", "OWEN"], duration_s=3,
             description="MAYA, the waitress, wipes the counter. A customer, OWEN, nurses a coffee.",
             dialogue=[DialogueLine(character="MAYA", line="More coffee?")]),
        shot(size="close", subjects=["MAYA"], lens_mm=85,
             dialogue=[DialogueLine(character="MAYA", line="You've been nursing that.")]),
        shot(size="close", subjects=["OWEN"], lens_mm=85),
        shot(size="over_the_shoulder", subjects=["MAYA"], lens_mm=50),
        shot(size="medium_close", subjects=["OWEN"], lens_mm=50,
             dialogue=[DialogueLine(character="MCCLANE", line="Don't open it.")]),
    ]  # fmt: skip


def screen_x(layout, name: str, frame_index: int = 0) -> float:
    actor = next(a for a in layout.actors if a.name == name)
    key = actor.keys[0]
    return project((key.x, key.y, 1.3), layout.camera[frame_index], ASPECT)[0]


def test_pick_set():
    assert pick_set("ALL-NIGHT DINER", "INT").name == "diner"
    assert pick_set("DINER PARKING LOT", "EXT").name == "parking lot"
    assert pick_set("CAR - MOVING", "INT").name == "car interior"
    assert pick_set("CAR", "EXT").interior is False
    assert pick_set("SOMEWHERE ODD", "INT").name == "room"
    assert pick_set("MAYA'S KITCHEN", "INT").name == "kitchen"


def test_resolve_times_carries_continuous():
    assert resolve_times(["NIGHT", "CONTINUOUS", "DAY", "LATER", ""]) == [
        "NIGHT", "NIGHT", "DAY", "DAY", "DAY",
    ]  # fmt: skip


def test_staging_uses_marks_and_keeps_offscreen_voices_out():
    layouts = layout_scene(DINER, opening(), CTX)
    actors = {a.name: a for a in layouts[0].actors}
    assert set(actors) == {"MAYA", "OWEN"}  # McClane is only heard
    assert actors["OWEN"].keys[0].pose == "sit"  # the customer sits at the counter
    assert actors["MAYA"].keys[0].y > actors["OWEN"].keys[0].y  # waitress behind the counter
    # The two face each other.
    m, o = actors["MAYA"].keys[0], actors["OWEN"].keys[0]
    assert abs(math.degrees(math.atan2(o.y - m.y, o.x - m.x)) - m.yaw) < 1
    # Stable colours per character across the project.
    assert actors["MAYA"].mask_color == (1.0, 0.0, 0.0)
    assert actors["OWEN"].mask_color == (0.0, 1.0, 0.0)


def test_side_a_puts_the_main_speaker_frame_left_and_side_b_flips():
    layouts = layout_scene(DINER, opening(), CTX)
    assert screen_x(layouts[0], "MAYA") < screen_x(layouts[0], "OWEN")
    flipped = opening()
    flipped[0].camera_side = "B"
    layouts_b = layout_scene(DINER, flipped, CTX)
    assert screen_x(layouts_b[0], "MAYA") > screen_x(layouts_b[0], "OWEN")


def test_singles_frame_the_subject_with_look_room():
    layouts = layout_scene(DINER, opening(), CTX)
    maya_close, owen_close = layouts[1], layouts[2]
    x_maya = screen_x(maya_close, "MAYA")
    x_owen = screen_x(owen_close, "OWEN")
    assert abs(x_maya) < 0.6 and abs(x_owen) < 0.6
    # Maya looks right (towards Owen), so she sits left of centre; Owen the reverse.
    assert x_maya < 0 < x_owen
    # A close-up at 85mm is roughly a metre and a bit away.
    cam = maya_close.camera[0]
    assert 0.8 < math.dist(cam.location, cam.target) < 2.0


def test_over_the_shoulder_sits_behind_the_partner():
    layouts = layout_scene(DINER, opening(), CTX)
    ots = layouts[3]
    owen = next(a for a in ots.actors if a.name == "OWEN").keys[0]
    cam = ots.camera[0]
    assert math.dist(cam.location[:2], (owen.x, owen.y)) < 1.0
    assert abs(screen_x(ots, "MAYA")) < 0.8
    assert any("shoulder" in n for n in ots.notes)


def test_camera_moves_and_frame_count():
    specs = opening()
    specs[1].camera_move = "push_in"
    specs[1].duration_s = 2.5
    specs[2].camera_move = "handheld"
    layouts = layout_scene(DINER, specs, CTX)
    push = layouts[1]
    assert push.frames == 60
    first, last = push.camera[0], push.camera[-1]
    assert math.dist(last.location, last.target) < math.dist(first.location, first.target)
    assert len(layouts[2].camera) > 5  # handheld jitter keys


def test_dutch_rolls_and_high_angle_looks_down():
    specs = opening()
    specs[1].angle = "dutch"
    specs[2].angle = "high"
    layouts = layout_scene(DINER, specs, CTX)
    assert layouts[1].camera[0].roll != 0
    high = layouts[2].camera[0]
    assert high.location[2] > high.target[2] + 0.8


def test_exit_walks_to_the_door_and_stays_in_frame():
    specs = [
        shot(size="wide", subjects=["MAYA"], description="MAYA wipes the counter."),
        shot(size="medium_wide", subjects=["MAYA"], duration_s=4,
             blocking=[BlockingBeat(character="MAYA", action="walks out the door", position="")]),
        shot(size="medium", subjects=["MAYA"]),
    ]  # fmt: skip
    info = SceneInfo(heading="INT. DINER - NIGHT", int_ext="INT", location="DINER",
                     time_of_day="NIGHT", characters=["MAYA"])  # fmt: skip
    layouts = layout_scene(info, specs, CTX)
    walk = next(a for a in layouts[1].actors if a.name == "MAYA")
    assert walk.keys[0].pose == "walk"
    end = walk.keys[-1]
    door = next(m for m in pick_set("DINER", "INT").marks if m.name == "door")
    start = (walk.keys[0].x, walk.keys[0].y)
    assert math.dist((end.x, end.y), (door.x, door.y)) < math.dist(start, (door.x, door.y))
    # The static camera frames the whole walk.
    cam = layouts[1].camera[0]
    for key in (walk.keys[0], end):
        assert abs(project((key.x, key.y, 1.2), cam, ASPECT)[0]) <= 1.0
    # She is still where the walk left her in the next shot.
    nxt = next(a for a in layouts[2].actors if a.name == "MAYA").keys[0]
    assert (nxt.x, nxt.y) == (end.x, end.y)


def test_lighting_follows_time_of_day():
    night = layout_scene(DINER, opening()[:1], CTX)[0]
    assert any(light.name == "moon" for light in night.lights)
    day_info = DINER.model_copy(update={"time_of_day": "DAY"})
    day = layout_scene(day_info, opening()[:1], CTX)[0]
    assert any(light.name == "sun" for light in day.lights)
    assert sum(day.world_color) > sum(night.world_color)
    # Continuity time of day on the shot wins over the heading.
    spec = opening()[0]
    spec.continuity = Continuity(time_of_day="DUSK")
    dusk = layout_scene(day_info, [spec], CTX)[0]
    assert next(li for li in dusk.lights if li.kind == "sun").color[2] < 0.5


def test_offscreen_characters_from_script_elements():
    scene = Scene(project_id="p", index=0, elements=[
        {"type": "action", "text": "Maya wipes the counter."},
        {"type": "dialogue", "character": "MAYA", "text": "Hi."},
        {"type": "dialogue", "character": "MCCLANE", "extension": "V.O.", "text": "Don't."},
        {"type": "dialogue", "character": "OWEN", "extension": "O.S.", "text": "Coming!"},
        {"type": "action", "text": "Owen bursts in."},
    ])  # fmt: skip
    assert offscreen_characters(scene) == ["MCCLANE"]
