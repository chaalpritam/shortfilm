"""Phase 3.5: the checks that need no model."""

from PIL import Image, ImageDraw

from shortfilm.models import QualityMode
from shortfilm.qa import measure
from shortfilm.qa.report import check, corrections, overall

COLORS = {"MAYA": [1.0, 0.0, 0.0], "OWEN": [0.0, 1.0, 0.0]}
W, H = 1280, 720


def person(draw, x, y, scale, fill):
    """A head and shoulders, feet on the bottom edge."""
    draw.ellipse([x - 45 * scale, y, x + 45 * scale, y + 110 * scale], fill=fill)
    draw.rectangle([x - 90 * scale, y + 110 * scale, x + 90 * scale, H], fill=fill)


def mask(maya=300, owen=950):
    img = Image.new("RGB", (W, H))
    d = ImageDraw.Draw(img)
    person(d, maya, 200, 1.2, (255, 0, 0))
    person(d, owen, 220, 1.1, (0, 255, 0))
    return img


def frame(maya=300, owen=950, size=(W, H)):
    """A textured set with two people standing in it."""
    img = Image.new("RGB", (W, H), (70, 80, 90))
    d = ImageDraw.Draw(img)
    for i in range(0, W, 80):
        d.line([i, 0, i, H], fill=(85, 95, 105), width=3)
    for j in range(0, H, 90):
        d.line([0, j, W, j], fill=(60, 70, 80), width=3)
    person(d, maya, 200, 1.2, (200, 150, 120))
    person(d, owen, 220, 1.1, (30, 30, 40))
    return img.resize(size)


def save(tmp_path, img, name="a.png"):
    img.save(tmp_path / name)
    return tmp_path / name


def technical(*paths, **kw):
    return measure.technical(list(paths), "16:9", QualityMode.draft, **kw)


def test_technical(tmp_path):
    assert technical(save(tmp_path, frame())).verdict == "pass"
    blank = technical(save(tmp_path, Image.new("RGB", (W, H), (90, 90, 90))))
    assert blank.verdict == "fail" and "blank" in blank.problem
    small = technical(save(tmp_path, frame(size=(640, 360))))
    assert small.verdict == "warn" and "640×360" in small.problem
    square = technical(save(tmp_path, frame(size=(1280, 1280))))
    assert square.verdict == "warn" and "44% will be cropped" in square.problem
    broken = tmp_path / "b.png"
    broken.write_bytes(b"\x89PNG nonsense")
    assert technical(broken).verdict == "fail"


def test_clip_length_and_stillness(tmp_path):
    stills = [save(tmp_path, frame(), f"{i}.png") for i in range(3)]
    frozen = technical(*stills, clip=measure.Clip(4.0, 4.0))
    assert frozen.verdict == "warn" and "Nothing moves" in frozen.problem
    moving = [save(tmp_path, frame(maya=300 + 60 * i), f"m{i}.png") for i in range(3)]
    assert technical(*moving, clip=measure.Clip(4.1, 4.0)).verdict == "pass"
    assert technical(*moving, clip=measure.Clip(5.0, 4.0)).verdict == "pass"  # trim handles
    short = technical(*moving, clip=measure.Clip(2.0, 4.0))
    assert short.verdict == "fail" and "needs 4.0s" in short.problem


def test_outline_match_tells_right_from_wrong_staging():
    people = measure.silhouettes(mask(), COLORS)
    assert set(people) == {"MAYA", "OWEN"}
    right = measure.composition_by_outline(frame(), people)
    wrong = measure.composition_by_outline(frame(maya=640, owen=1180), people)
    assert right.verdict == "pass"
    assert wrong.verdict == "warn"  # never a rejection on its own
    assert wrong.fix == (
        "Placement as in the composition reference: Maya frame left; Owen frame right"
    )
    assert measure.composition_by_outline(frame(), {}) is None


def test_box_match():
    people = measure.silhouettes(mask(), COLORS)
    maya, owen = (measure.box_of(people[n]) for n in ("MAYA", "OWEN"))
    assert 0.1 < maya[0] < 0.2 and maya[3] == 1.0
    good = measure.composition_by_boxes(people, {"MAYA": maya, "OWEN": owen})
    assert (good.score, good.verdict, good.problem) == (100, "pass", "")
    swapped = measure.composition_by_boxes(people, {"MAYA": owen, "OWEN": maya})
    assert swapped.verdict == "fail" and "Maya is frame right" in swapped.problem
    assert "Maya frame left" in swapped.fix
    gone = measure.composition_by_boxes(people, {"MAYA": maya})
    assert gone.verdict == "fail" and "Owen is missing" in gone.problem
    crowd = measure.composition_by_boxes(people, {"MAYA": maya, "OWEN": owen}, extras=2)
    assert crowd.verdict == "warn" and "2 extra people" in crowd.problem


def test_one_bad_check_sinks_the_verdict_and_fixes_come_worst_first():
    checks = [
        check("technical", 100, "measured"),
        check("style", 60, "critic", "Too clean", "Heavier grain"),
        check("identity", 20, "critic", "Not Maya", "Maya as in the sheet"),
    ]
    score, verdict = overall(checks)
    assert verdict == "fail" and score == round((100 + 60 + 60) / 5)
    assert corrections(checks) == ["Maya as in the sheet", "Heavier grain"]
    assert overall([]) == (0, "fail")
