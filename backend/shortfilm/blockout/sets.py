"""Proxy sets for the blockout, picked from the scene heading.

A set is a handful of grey boxes and cylinders plus named **marks**: places a character can
stand or sit. Blocking text like "behind the counter" or "by the door" is matched against
each mark's keywords. Units are metres; +z is up; the set is centred on the origin.
"""

from dataclasses import dataclass, field
from typing import Literal

Shape = Literal["box", "cylinder"]
Pose = Literal["stand", "sit", "lean", "lie", "crouch"]
RGB = tuple[float, float, float]

WALL: RGB = (0.62, 0.62, 0.6)
FLOOR: RGB = (0.36, 0.35, 0.33)
WOOD: RGB = (0.45, 0.33, 0.24)
METAL: RGB = (0.55, 0.57, 0.6)
FABRIC: RGB = (0.32, 0.38, 0.5)
GROUND: RGB = (0.3, 0.31, 0.3)
CAR: RGB = (0.25, 0.3, 0.38)
FOLIAGE: RGB = (0.22, 0.35, 0.22)


@dataclass
class Prop:
    name: str
    size: tuple[float, float, float]  # x, y, z extent (cylinder: diameter, diameter, height)
    location: tuple[float, float, float]  # centre of the bottom face
    color: RGB = WOOD
    shape: Shape = "box"
    rotation_z: float = 0.0  # degrees


@dataclass
class Mark:
    name: str
    x: float
    y: float
    pose: Pose = "stand"
    keywords: tuple[str, ...] = ()
    yaw: float | None = None  # degrees, 0 = facing +x; None = face the scene partner


@dataclass
class Practical:
    """A light that is part of the set (ceiling panel, street lamp)."""

    kind: Literal["area", "point"]
    location: tuple[float, float, float]
    color: RGB = (1.0, 0.85, 0.65)
    power_w: float = 300.0
    size: float = 1.0


@dataclass
class SetTemplate:
    name: str
    interior: bool
    width: float  # x extent
    depth: float  # y extent
    height: float = 3.0
    props: list[Prop] = field(default_factory=list)
    marks: list[Mark] = field(default_factory=list)
    practicals: list[Practical] = field(default_factory=list)

    def mark(self, name: str) -> Mark | None:
        return next((m for m in self.marks if m.name == name), None)

    def match_mark(self, text: str) -> Mark | None:
        """The mark whose keywords appear in ``text`` (longest keyword wins)."""
        text = f" {text.lower()} "
        best: tuple[int, Mark] | None = None
        for m in self.marks:
            for kw in m.keywords:
                if kw in text and (best is None or len(kw) > best[0]):
                    best = (len(kw), m)
        return best[1] if best else None

    def shell(self) -> list[Prop]:
        """Floor, and walls for interiors: open on the -y side so cameras can see in."""
        w, d, h = self.width, self.depth, self.height
        if not self.interior:
            return [Prop("ground", (w, d, 0.02), (0, 0, -0.02), GROUND)]
        t = 0.1
        return [
            Prop("floor", (w, d, 0.02), (0, 0, -0.02), FLOOR),
            Prop("wall_back", (w, t, h), (0, d / 2 + t / 2, 0), WALL),
            Prop("wall_left", (t, d, h), (-w / 2 - t / 2, 0, 0), WALL),
            Prop("wall_right", (t, d, h), (w / 2 + t / 2, 0, 0), WALL),
        ]


def _diner() -> SetTemplate:
    s = SetTemplate("diner", True, 10, 7, 3.2)
    s.props += [
        Prop("counter", (5.0, 0.7, 1.05), (0, 0.9, 0), WOOD),
        Prop("back_counter", (5.0, 0.5, 0.95), (0, 3.1, 0), METAL),
        *[Prop(f"stool_{i}", (0.38, 0.38, 0.72), (x, 0.25, 0), METAL, "cylinder")
          for i, x in enumerate((-2.0, -1.0, 0.0, 1.0, 2.0))],
        Prop("booth_table", (1.4, 0.8, 0.75), (-3.8, -1.6, 0), WOOD),
        Prop("booth_seat_a", (1.4, 0.55, 0.45), (-3.8, -0.85, 0), FABRIC),
        Prop("booth_seat_b", (1.4, 0.55, 0.45), (-3.8, -2.35, 0), FABRIC),
        Prop("door", (1.0, 0.12, 2.1), (4.2, 3.44, 0), WOOD),
        Prop("window", (3.0, 0.05, 1.3), (-2.5, 3.47, 1.1), (0.5, 0.6, 0.75)),
    ]  # fmt: skip
    s.marks += [
        Mark("behind_counter", 0.0, 1.6, keywords=("behind the counter", "behind counter",
             "back of the counter", "waitress", "cook", "kitchen", "grill")),
        Mark("at_counter", 0.0, 0.25, "sit", ("at the counter", "at counter", "stool",
             "customer", "counter seat", "nurses", "sits")),
        Mark("at_counter_2", 1.0, 0.25, "sit", ("next stool",)),
        Mark("booth", -3.8, -0.85, "sit", ("booth", "table")),
        Mark("door", 4.2, 2.8, keywords=("door", "entrance", "exit", "outside", "into the rain")),
        Mark("window", -2.5, 2.9, keywords=("window",)),
        Mark("centre", 1.5, -1.5, keywords=("centre", "center", "middle of the room")),
    ]  # fmt: skip
    s.practicals += [Practical("area", (x, 0.5, 3.1), (1.0, 0.95, 0.85), 220, 1.2)
                     for x in (-3, 0, 3)]  # fmt: skip
    return s


def _kitchen() -> SetTemplate:
    s = SetTemplate("kitchen", True, 5.5, 4.5, 2.7)
    s.props += [
        Prop("counter_run", (4.0, 0.65, 0.92), (0, 1.9, 0), WOOD),
        Prop("stove", (0.75, 0.65, 0.92), (1.2, 1.9, 0), METAL),
        Prop("fridge", (0.8, 0.75, 1.85), (2.3, 1.8, 0), METAL),
        Prop("table", (1.2, 0.8, 0.75), (-0.8, -0.6, 0), WOOD),
        Prop("chair_a", (0.45, 0.45, 0.46), (-0.8, 0.05, 0), WOOD),
        Prop("chair_b", (0.45, 0.45, 0.46), (-0.8, -1.25, 0), WOOD),
        Prop("door", (0.95, 0.12, 2.05), (-2.2, 2.19, 0), WOOD),
    ]
    s.marks += [
        Mark("at_table", -0.8, 0.05, "sit", ("at the table", "table", "sits", "breakfast")),
        Mark("at_table_2", -0.8, -1.25, "sit", ("across the table", "opposite")),
        Mark("stove", 1.2, 1.35, keywords=("stove", "cooking", "cooks", "pan", "kettle")),
        Mark("sink", -0.3, 1.35, keywords=("sink", "dishes", "washes", "counter")),
        Mark("fridge", 2.3, 1.2, keywords=("fridge", "refrigerator")),
        Mark("door", -2.2, 1.6, keywords=("door", "enters", "exits", "doorway")),
        Mark("centre", 0.6, -0.4, keywords=("centre", "center", "middle")),
    ]
    s.practicals.append(Practical("area", (0, 0, 2.65), (1.0, 0.9, 0.75), 250, 1.0))
    return s


def _living_room(bedroom: bool = False) -> SetTemplate:
    s = SetTemplate("bedroom" if bedroom else "living room", True, 6, 5, 2.7)
    if bedroom:
        s.props += [
            Prop("bed", (1.6, 2.1, 0.55), (0, 1.3, 0), FABRIC),
            Prop("nightstand", (0.45, 0.4, 0.55), (1.1, 2.1, 0), WOOD),
            Prop("wardrobe", (1.2, 0.6, 2.0), (-2.2, 2.1, 0), WOOD),
        ]
        s.marks += [
            Mark("bed", 0, 0.6, "sit", ("bed", "edge of the bed", "sits")),
            Mark("in_bed", 0, 1.4, "lie", ("in bed", "lies", "lying", "asleep", "sleeps")),
        ]
    else:
        s.props += [
            Prop("sofa", (2.2, 0.9, 0.8), (0, 1.6, 0), FABRIC),
            Prop("coffee_table", (1.1, 0.6, 0.42), (0, 0.5, 0), WOOD),
            Prop("armchair", (0.9, 0.9, 0.8), (-2.0, 0.4, 0), FABRIC, rotation_z=60),
            Prop("tv_stand", (1.6, 0.45, 0.55), (0, -1.9, 0), WOOD),
        ]
        s.marks += [
            Mark("sofa", 0.4, 1.45, "sit", ("sofa", "couch", "sits")),
            Mark("armchair", -2.0, 0.4, "sit", ("armchair", "chair")),
        ]
    s.props += [
        Prop("door", (0.95, 0.12, 2.05), (2.4, 2.54, 0), WOOD),
        Prop("window", (1.8, 0.05, 1.3), (-1.2, 2.57, 0.9), (0.5, 0.6, 0.75)),
    ]
    s.marks += [
        Mark("door", 2.4, 1.9, keywords=("door", "enters", "exits", "doorway", "hall")),
        Mark("window", -1.2, 1.9, keywords=("window",)),
        Mark("centre", 0.8, -0.6, keywords=("centre", "center", "middle")),
    ]
    s.practicals.append(Practical("area", (0, 0, 2.65), (1.0, 0.85, 0.65), 200, 1.0))
    return s


def _office() -> SetTemplate:
    s = SetTemplate("office", True, 7, 6, 2.8)
    s.props += [
        Prop("desk", (1.6, 0.8, 0.75), (0, 1.2, 0), WOOD),
        Prop("desk_chair", (0.55, 0.55, 0.48), (0, 1.95, 0), FABRIC),
        Prop("visitor_chair", (0.5, 0.5, 0.46), (0, 0.35, 0), FABRIC),
        Prop("shelves", (2.0, 0.4, 2.0), (-2.4, 2.75, 0), WOOD),
        Prop("door", (0.95, 0.12, 2.05), (2.8, 3.04, 0), WOOD),
    ]
    s.marks += [
        Mark("behind_desk", 0, 1.95, "sit", ("behind the desk", "behind desk", "at the desk",
             "desk", "boss")),
        Mark("visitor", 0, 0.35, "sit", ("across the desk", "visitor", "opposite", "sits")),
        Mark("door", 2.8, 2.4, keywords=("door", "enters", "exits", "doorway")),
        Mark("window", -2.8, 0.5, keywords=("window",)),
        Mark("centre", 1.2, -0.8, keywords=("centre", "center", "middle")),
    ]  # fmt: skip
    s.practicals.append(Practical("area", (0, 0.5, 2.75), (0.92, 0.96, 1.0), 300, 1.6))
    return s


def _car() -> SetTemplate:
    s = SetTemplate("car interior", True, 4.6, 1.9, 1.45)
    s.props = [
        Prop("floor", (4.6, 1.9, 0.02), (0, 0, -0.02), (0.2, 0.2, 0.2)),
        Prop("dashboard", (0.6, 1.7, 0.95), (1.3, 0, 0), (0.18, 0.18, 0.2)),
        Prop("seat_driver", (0.55, 0.55, 0.45), (0.3, 0.4, 0), FABRIC),
        Prop("seat_passenger", (0.55, 0.55, 0.45), (0.3, -0.4, 0), FABRIC),
        Prop("back_seat", (0.6, 1.5, 0.45), (-0.8, 0, 0), FABRIC),
        Prop("roof", (2.6, 1.7, 0.05), (0, 0, 1.4), CAR),
    ]
    s.marks += [
        Mark("driver", 0.3, 0.4, "sit", ("driver", "driving", "drives", "wheel"), yaw=0),
        Mark("passenger", 0.3, -0.4, "sit", ("passenger", "shotgun"), yaw=0),
        Mark("back_seat", -0.8, 0.3, "sit", ("back seat", "backseat"), yaw=0),
    ]
    return s


def _street(lot: bool = False) -> SetTemplate:
    s = SetTemplate("parking lot" if lot else "street", False, 40, 30)
    s.props += [
        Prop("building", (24, 8, 6), (0, 12, 0), WALL),
        Prop("building_door", (1.2, 0.1, 2.2), (2.0, 7.95, 0), WOOD),
        Prop("car_1", (4.4, 1.8, 1.45), (-3.5, 1.5, 0), CAR),
        Prop("car_2", (4.4, 1.8, 1.45), (4.0, -2.5, 0), (0.45, 0.2, 0.18)),
        Prop("lamp_post_1", (0.15, 0.15, 5.0), (-6, 4, 0), METAL, "cylinder"),
        Prop("lamp_post_2", (0.15, 0.15, 5.0), (8, 4, 0), METAL, "cylinder"),
    ]
    if not lot:
        s.props.append(Prop("sidewalk", (40, 3, 0.15), (0, 6.5, 0), (0.45, 0.45, 0.43)))
    s.marks += [
        Mark("building_door", 2.0, 7.2, keywords=("door", "steps out", "doorway", "entrance",
             "exits", "out into")),
        Mark("car", -3.5, 0.2, keywords=("car", "vehicle", "truck", "van")),
        Mark("centre", 0.5, -0.5, keywords=("centre", "center", "middle", "lot", "street")),
        Mark("far", -9.0, -4.0, keywords=("far end", "distance", "across the")),
    ]  # fmt: skip
    s.practicals += [Practical("point", (x, 4, 4.9), (1.0, 0.75, 0.45), 4000, 0.3)
                     for x in (-6, 8)]  # fmt: skip
    return s


def _nature() -> SetTemplate:
    s = SetTemplate("woods", False, 40, 30)
    trees = [(-6, 5), (-2, 8), (3, 6), (7, 9), (-9, -3), (9, -4), (-4, -8), (5, -9), (0, 12)]
    for i, (x, y) in enumerate(trees):
        s.props.append(Prop(f"trunk_{i}", (0.4, 0.4, 3.5), (x, y, 0), WOOD, "cylinder"))
        s.props.append(Prop(f"crown_{i}", (2.6, 2.6, 2.6), (x, y, 2.6), FOLIAGE, "cylinder"))
    s.props.append(Prop("rock", (1.4, 1.0, 0.6), (-1.5, -1.0, 0), (0.45, 0.45, 0.45)))
    s.marks += [
        Mark("rock", -1.5, -0.3, "sit", ("rock", "log", "sits")),
        Mark("treeline", 2.5, 5.0, keywords=("tree", "treeline", "woods", "forest")),
        Mark("centre", 0.5, 0.5, keywords=("centre", "center", "clearing", "path")),
    ]
    return s


def _rooftop() -> SetTemplate:
    s = SetTemplate("rooftop", False, 20, 16)
    s.props += [
        Prop("parapet_n", (20, 0.3, 1.0), (0, 8, 0), WALL),
        Prop("parapet_e", (0.3, 16, 1.0), (10, 0, 0), WALL),
        Prop("stair_hut", (3, 3, 2.6), (-6, 4, 0), WALL),
        Prop("hut_door", (1.0, 0.1, 2.1), (-6, 2.45, 0), WOOD),
        Prop("vent", (1.2, 1.2, 1.2), (4, 3, 0), METAL),
    ]
    s.marks += [
        Mark("edge", 2.0, 7.3, keywords=("edge", "ledge", "parapet", "railing", "city")),
        Mark("door", -6, 1.8, keywords=("door", "stairwell", "enters", "exits")),
        Mark("centre", 0, 0, keywords=("centre", "center", "middle")),
    ]
    return s


def _generic(interior: bool) -> SetTemplate:
    if not interior:
        s = _street(lot=True)
        s.name = "exterior"
        return s
    s = SetTemplate("room", True, 6, 5, 2.8)
    s.props += [
        Prop("table", (1.2, 0.8, 0.75), (-0.5, 0.8, 0), WOOD),
        Prop("chair_a", (0.45, 0.45, 0.46), (-0.5, 1.5, 0), WOOD),
        Prop("chair_b", (0.45, 0.45, 0.46), (-0.5, 0.1, 0), WOOD),
        Prop("door", (0.95, 0.12, 2.05), (2.3, 2.54, 0), WOOD),
        Prop("window", (1.8, 0.05, 1.3), (-1.6, 2.57, 0.9), (0.5, 0.6, 0.75)),
    ]
    s.marks += [
        Mark("at_table", -0.5, 1.5, "sit", ("at the table", "table", "sits")),
        Mark("at_table_2", -0.5, 0.1, "sit", ("across the table", "opposite")),
        Mark("door", 2.3, 1.9, keywords=("door", "enters", "exits", "doorway")),
        Mark("window", -1.6, 1.9, keywords=("window",)),
        Mark("centre", 0.8, -0.5, keywords=("centre", "center", "middle")),
    ]
    s.practicals.append(Practical("area", (0, 0, 2.75), (1.0, 0.88, 0.7), 220, 1.0))
    return s


RULES: list[tuple[tuple[str, ...], object]] = [
    (("car", "van", "truck", "taxi", "cab", "bus"), _car),
    (("diner", "cafe", "café", "coffee", "restaurant", "bar", "pub", "bistro"), _diner),
    (("kitchen",), _kitchen),
    (("bedroom",), lambda: _living_room(bedroom=True)),
    (("living room", "apartment", "flat", "house", "lounge", "home"), _living_room),
    (("office", "study", "station", "precinct", "bank"), _office),
    (("parking", "lot", "garage"), lambda: _street(lot=True)),
    (("street", "road", "alley", "sidewalk", "highway", "avenue"), _street),
    (("forest", "woods", "park", "field", "garden", "beach", "river", "lake"), _nature),
    (("rooftop", "roof"), _rooftop),
]


def pick_set(location: str, int_ext: str = "", heading: str = "") -> SetTemplate:
    """Choose a set template from the scene's location words."""
    text = f" {location} {heading} ".lower()
    exterior = int_ext.upper().startswith("EXT")
    for words, make in RULES:
        if any(w in text for w in words):
            st = make()  # type: ignore[operator]
            # "EXT. DINER PARKING LOT" is the lot, not the diner; "EXT. CAR" is not inside it.
            if exterior and st.interior:
                continue
            return st
    return _generic(interior=not exterior)
