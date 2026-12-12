"""Parsed screenplay structure, shared by every script format."""

import re
from typing import Literal

from pydantic import BaseModel

ElementType = Literal["action", "dialogue", "transition"]


class Element(BaseModel):
    type: ElementType
    text: str
    character: str | None = None  # dialogue only, normalised name
    parenthetical: str | None = None  # e.g. "(quietly)"
    extension: str | None = None  # V.O., O.S., CONT'D…
    dual: bool = False


class ParsedScene(BaseModel):
    index: int
    heading: str
    int_ext: str = ""
    location: str = ""
    time_of_day: str = ""
    scene_number: str | None = None
    elements: list[Element] = []

    @property
    def characters(self) -> list[str]:
        seen: dict[str, None] = {}
        for el in self.elements:
            if el.character:
                seen.setdefault(el.character)
        return list(seen)

    @property
    def synopsis(self) -> str:
        """First action line, as a short scene summary until the breakdown writes a better one."""
        for el in self.elements:
            if el.type == "action":
                text = " ".join(el.text.split())
                return text if len(text) <= 160 else text[:157].rstrip() + "…"
        return ""


class Screenplay(BaseModel):
    title: str = ""
    authors: list[str] = []
    format: str = ""
    scenes: list[ParsedScene] = []

    @property
    def characters(self) -> list[str]:
        seen: dict[str, None] = {}
        for scene in self.scenes:
            for name in scene.characters:
                seen.setdefault(name)
        return list(seen)

    def summary(self) -> dict:
        return {
            "title": self.title,
            "authors": self.authors,
            "format": self.format,
            "scene_count": len(self.scenes),
            "characters": self.characters,
            "scenes": [
                {
                    "index": s.index,
                    "heading": s.heading,
                    "characters": s.characters,
                    "synopsis": s.synopsis,
                    "dialogue_lines": sum(e.type == "dialogue" for e in s.elements),
                }
                for s in self.scenes
            ],
        }


# ---------- heading & character helpers ----------

HEADING_RE = re.compile(
    r"^(?P<prefix>INT\.?/EXT\.?|EXT\.?/INT\.?|INT\./EXT|I/E|INT|EXT|EST)[.\s]",
    re.IGNORECASE,
)
SCENE_NUMBER_RE = re.compile(r"\s*#([\w.\-]+)#\s*$")
TIMES = {
    "DAY", "NIGHT", "MORNING", "EVENING", "AFTERNOON", "DUSK", "DAWN", "SUNSET", "SUNRISE",
    "LATER", "CONTINUOUS", "MOMENTS LATER", "SAME", "SAME TIME", "MIDNIGHT", "NOON",
}  # fmt: skip


def is_heading(line: str) -> bool:
    return bool(HEADING_RE.match(line.strip()))


def parse_heading(raw: str) -> dict:
    """'INT. KITCHEN - NIGHT #12#' → int_ext, location, time_of_day, scene_number."""
    text = raw.strip()
    number = None
    if m := SCENE_NUMBER_RE.search(text):
        number = m.group(1)
        text = text[: m.start()].strip()
    int_ext = ""
    rest = text
    if m := HEADING_RE.match(text):
        prefix = m.group("prefix").upper().rstrip(".")
        int_ext = {"I/E": "INT/EXT", "INT./EXT": "INT/EXT", "EXT./INT": "INT/EXT"}.get(
            prefix, prefix.replace(".", "")
        )
        rest = text[m.end() :].strip(" .")
    location, time_of_day = rest, ""
    parts = re.split(r"\s+[-–—]\s+", rest)
    if len(parts) > 1 and parts[-1].upper().strip(". ") in TIMES:
        location, time_of_day = " - ".join(parts[:-1]), parts[-1].strip(". ")
    elif len(parts) > 1 and int_ext:
        location, time_of_day = " - ".join(parts[:-1]), parts[-1].strip()
    return {
        "heading": text.upper() if text.isupper() else text,
        "int_ext": int_ext,
        "location": location.strip(),
        "time_of_day": time_of_day.upper(),
        "scene_number": number,
    }


EXTENSION_RE = re.compile(r"\(([^)]*)\)")


def split_character(cue: str) -> tuple[str, str | None, bool]:
    """'@McCLANE (V.O.) ^' → ('MCCLANE', 'V.O.', dual=True)."""
    text = cue.strip()
    dual = text.endswith("^")
    text = text.rstrip("^ ").lstrip("@")
    extensions = [e.strip() for e in EXTENSION_RE.findall(text)]
    name = EXTENSION_RE.sub("", text).strip().upper()
    ext = ", ".join(e for e in extensions if e.upper() not in {"CONT'D", "CONT’D", "CONTD"})
    return name, ext or None, dual


def clean_inline(text: str) -> str:
    """Strip Fountain emphasis markers and collapse spaces inside lines."""
    text = re.sub(r"(\*{1,3}|_)(?=\S)(.+?)(?<=\S)\1", r"\2", text)
    return "\n".join(" ".join(line.split()) for line in text.splitlines()).strip()


# ---------- token stream → screenplay ----------

TokenType = Literal["heading", "action", "character", "parenthetical", "dialogue", "transition"]


class ScreenplayBuilder:
    """Groups a flat stream of (type, text) tokens into scenes and elements."""

    def __init__(self, fmt: str, title: str = "", authors: list[str] | None = None):
        self.play = Screenplay(format=fmt, title=title, authors=authors or [])
        self._scene: ParsedScene | None = None
        self._speaker: tuple[str, str | None, bool] | None = None
        self._paren: str | None = None
        self._fresh_cue = False

    def _current(self) -> ParsedScene:
        if self._scene is None:
            # Material before the first heading becomes an untitled opening scene.
            self._scene = ParsedScene(index=len(self.play.scenes), heading="")
            self.play.scenes.append(self._scene)
        return self._scene

    def add(self, kind: TokenType, text: str) -> None:
        text = clean_inline(text)
        if not text:
            return
        if kind == "heading":
            self._speaker = None
            self._scene = ParsedScene(index=len(self.play.scenes), **parse_heading(text))
            self.play.scenes.append(self._scene)
            return
        scene = self._current()
        if kind == "character":
            self._speaker = split_character(text)
            self._paren = None
            self._fresh_cue = True
        elif kind == "parenthetical" and self._speaker:
            self._paren = text
        elif kind == "dialogue" and self._speaker:
            name, ext, dual = self._speaker
            last = scene.elements[-1] if scene.elements else None
            continuing = not self._fresh_cue and not self._paren
            if continuing and last and last.type == "dialogue" and last.character == name:
                last.text = f"{last.text}\n{text}"
            else:
                scene.elements.append(
                    Element(
                        type="dialogue",
                        text=text,
                        character=name,
                        parenthetical=self._paren,
                        extension=ext,
                        dual=dual,
                    )
                )
            self._paren = None
            self._fresh_cue = False
        elif kind == "transition":
            self._speaker = None
            scene.elements.append(Element(type="transition", text=text.upper()))
        else:  # action, or a stray parenthetical/dialogue with no speaker
            self._speaker = None
            scene.elements.append(Element(type="action", text=text))

    def build(self) -> Screenplay:
        # Drop an opening scene that holds nothing.
        self.play.scenes = [s for s in self.play.scenes if s.heading or s.elements]
        for i, scene in enumerate(self.play.scenes):
            scene.index = i
        return self.play
