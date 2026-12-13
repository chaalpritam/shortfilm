"""The look bible: one description of how the film looks, added to every image prompt.

Keeping it in one place is what makes forty keyframes from different sessions (or different
models) cut together.
"""

import re

from pydantic import BaseModel, Field, field_validator

HEX = re.compile(r"^#[0-9a-fA-F]{6}$")


class Look(BaseModel):
    style: str = Field("", description="One line, e.g. 'grounded neo-noir, naturalistic'")
    palette: list[str] = Field(default=[], description="Hex colours, most important first")
    palette_notes: str = Field("", description="e.g. 'sodium orange against teal shadows'")
    contrast: str = ""  # e.g. "low-key, deep blacks"
    film_stock: str = ""  # e.g. "Kodak Vision3 500T"
    grain: str = ""  # e.g. "fine grain"
    lens: str = ""  # lens character, e.g. "vintage anamorphic, soft edges, oval bokeh"
    era: str = ""  # e.g. "present day, small-town America"
    references: str = ""  # films, photographers or painters to evoke
    avoid: str = ""  # goes into negative prompts

    @field_validator("palette")
    @classmethod
    def _hex(cls, colours: list[str]) -> list[str]:
        out = []
        for c in colours:
            c = c.strip()
            if not c.startswith("#"):
                c = f"#{c}"
            if not HEX.match(c):
                raise ValueError(f"{c!r} is not a hex colour like #1a2b3c")
            out.append(c.lower())
        return out[:8]

    def is_empty(self) -> bool:
        return not any(v for v in self.model_dump().values())

    def phrase(self) -> str:
        """The look as prompt text: comma-separated, most defining first."""
        parts = [
            self.style,
            self.palette_notes or (f"palette {' '.join(self.palette)}" if self.palette else ""),
            self.contrast,
            f"shot on {self.film_stock}" if self.film_stock else "",
            self.grain,
            self.lens,
            self.era,
            f"in the spirit of {self.references}" if self.references else "",
        ]
        return ", ".join(p.strip() for p in parts if p.strip())


def project_look(raw: dict | None) -> Look:
    try:
        return Look.model_validate(raw or {})
    except ValueError:
        return Look()
