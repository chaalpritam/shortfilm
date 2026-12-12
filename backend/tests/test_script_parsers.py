from pathlib import Path

import pytest

from shortfilm.script import ScriptFormatError, parse_script
from shortfilm.script.model import parse_heading, split_character
from shortfilm.script.pdf import classify_layout_text

FIX = Path(__file__).parent / "fixtures"


def test_parse_heading_variants():
    h = parse_heading("INT. ALL-NIGHT DINER - NIGHT #1#")
    assert h == {
        "heading": "INT. ALL-NIGHT DINER - NIGHT",
        "int_ext": "INT",
        "location": "ALL-NIGHT DINER",
        "time_of_day": "NIGHT",
        "scene_number": "1",
    }
    assert parse_heading("INT./EXT. CAR - MOVING - DAY")["int_ext"] == "INT/EXT"
    assert parse_heading("INT./EXT. CAR - MOVING - DAY")["location"] == "CAR - MOVING"
    assert parse_heading("I/E. VAN - DAY")["int_ext"] == "INT/EXT"
    assert parse_heading("EXT. ROOFTOP")["time_of_day"] == ""
    # A forced heading with no INT/EXT keeps its whole text as the location.
    forced = parse_heading("FLASHBACK - MAYA'S KITCHEN")
    assert (forced["location"], forced["time_of_day"]) == ("FLASHBACK - MAYA'S KITCHEN", "")


def test_split_character():
    assert split_character("@McCLANE (V.O.) ^") == ("MCCLANE", "V.O.", True)
    assert split_character("MAYA (CONT'D)") == ("MAYA", None, False)


def test_fountain():
    play = parse_script("night_shift.fountain", (FIX / "night_shift.fountain").read_bytes())
    assert play.title == "Night Shift"
    assert play.authors == ["Test Writer"]
    assert [s.heading for s in play.scenes] == [
        "INT. ALL-NIGHT DINER - NIGHT",
        "EXT. DINER PARKING LOT - CONTINUOUS",
        "FLASHBACK - MAYA'S KITCHEN",
    ]
    diner = play.scenes[0]
    assert diner.scene_number == "1"
    assert diner.characters == ["MAYA", "OWEN", "MCCLANE"]
    dialogue = [e for e in diner.elements if e.type == "dialogue"]
    assert dialogue[0].parenthetical == "(without looking up)"
    assert dialogue[1].text == "It's a good cup.\nA very good cup."
    assert dialogue[2].text == "It's cold."  # emphasis stripped
    assert dialogue[3].extension == "V.O."
    assert "neon" not in diner.model_dump_json()  # notes removed
    assert diner.elements[-1].type == "transition" and diner.elements[-1].text == "CUT TO:"
    kitchen = play.scenes[2]
    assert [e.text for e in kitchen.elements] == ["SILENCE.", "FADE OUT."]
    assert play.scenes[1].synopsis.startswith("Maya steps out")


def test_fdx():
    play = parse_script("night_shift.fdx", (FIX / "night_shift.fdx").read_bytes())
    assert play.title == "Night Shift" and play.authors == ["Test Writer"]
    assert len(play.scenes) == 2
    d = [e for e in play.scenes[0].elements if e.type == "dialogue"]
    assert d[0].text == "You've been nursing that for an hour."
    assert d[1].character == "OWEN" and d[1].extension == "O.S."


def test_fdx_rejects_entity_expansion():
    bomb = b"""<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;">]>
    <FinalDraft><Content><Paragraph Type="Action"><Text>&b;</Text></Paragraph></Content></FinalDraft>"""
    with pytest.raises(ScriptFormatError):
        parse_script("bomb.fdx", bomb)


def test_pdf_layout_classification():
    play = classify_layout_text((FIX / "night_shift_layout.txt").read_text())
    assert [s.heading for s in play.scenes] == [
        "INT. ALL-NIGHT DINER - NIGHT",
        "EXT. DINER PARKING LOT - CONTINUOUS",
    ]
    els = play.scenes[0].elements
    assert els[0].type == "action" and "nurses a coffee" in els[0].text
    assert els[1].character == "MAYA" and els[1].parenthetical == "(without looking up)"
    assert els[1].text == "You've been nursing that for an\nhour."
    assert els[2].character == "OWEN" and els[2].text == "It's a good cup."
    # Action right after dialogue (no blank line) is recognised by its indent.
    assert els[3].type == "action" and els[3].text.startswith("Owen slides")
    assert els[4].type == "transition"


def test_unsupported_and_empty():
    with pytest.raises(ScriptFormatError, match="Unsupported"):
        parse_script("script.docx", b"PK..")
    with pytest.raises(ScriptFormatError, match="No scenes"):
        parse_script("empty.fountain", b"   \n\n")
