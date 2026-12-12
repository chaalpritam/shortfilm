"""Screenplay PDF parser.

PDFs carry no structure, so this reads the page text with its layout kept and classifies
each line by indentation, the way screenplay formatting encodes it:

    action / headings   at the left margin
    dialogue            indented ~10 columns
    parentheticals      indented ~15, wrapped in ( )
    character cues      indented ~20, upper case
    transitions         right-aligned, upper case, ending in "TO:" (or FADE OUT.)

Indents are measured relative to the page's own left margin, so different PDF exporters work.
It is a heuristic: always review the imported scenes.
"""

import io
import re
from collections import Counter

from pypdf import PdfReader

from shortfilm.script.model import Screenplay, ScreenplayBuilder, is_heading

NOISE_RE = re.compile(
    r"^(\d+\.?|\(?CONTINUED\)?:?|\(MORE\)|CONT(?:'|’)D:?|\d+\s+CONTINUED:?)$", re.IGNORECASE
)
LEADING_SCENE_NUMBER_RE = re.compile(r"^(\d+[A-Z]?)\s+(?=(?:INT|EXT|I/E|EST)\b)", re.IGNORECASE)
TRAILING_SCENE_NUMBER_RE = re.compile(r"\s+\d+[A-Z]?\*?$")


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def classify_layout_text(text: str, title: str = "") -> Screenplay:
    """Turn layout-preserving page text into a screenplay. Exposed for testing."""
    lines = [ln.rstrip() for ln in text.replace("\t", "    ").split("\n")]
    content = [ln for ln in lines if ln.strip() and not NOISE_RE.match(ln.strip())]
    if not content:
        return Screenplay(format="pdf", title=title)
    # The most common indent among long lines is the action margin.
    margins = Counter(_indent(ln) for ln in content if len(ln.strip()) > 30)
    margin = margins.most_common(1)[0][0] if margins else min(_indent(ln) for ln in content)

    builder = ScreenplayBuilder("pdf", title=title)
    block: list[str] = []
    block_kind: str | None = None
    in_dialogue = False

    def flush():
        nonlocal block, block_kind
        if block and block_kind:
            builder.add(block_kind, "\n".join(block))
        block, block_kind = [], None

    for raw in lines:
        stripped = raw.strip()
        if not stripped:
            flush()
            in_dialogue = False
            continue
        if NOISE_RE.match(stripped):
            continue
        rel = _indent(raw) - margin
        upper = stripped == stripped.upper() and any(c.isalpha() for c in stripped)
        heading_text = TRAILING_SCENE_NUMBER_RE.sub("", LEADING_SCENE_NUMBER_RE.sub("", stripped))

        if rel <= 4 and is_heading(heading_text):
            flush()
            builder.add("heading", heading_text)
            in_dialogue = False
        elif (
            upper
            and rel >= 25
            and (stripped.endswith("TO:") or stripped in {"FADE OUT.", "FADE TO BLACK."})
        ):
            flush()
            builder.add("transition", stripped)
            in_dialogue = False
        elif upper and 15 <= rel < 35 and len(stripped) < 40 and not stripped.endswith("TO:"):
            flush()
            builder.add("character", stripped)
            in_dialogue = True
        elif in_dialogue and stripped.startswith("(") and rel >= 8:
            flush()
            block, block_kind = [stripped], "parenthetical"
            if stripped.endswith(")"):
                flush()
        elif block_kind == "parenthetical":
            block.append(stripped)
            if stripped.endswith(")"):
                flush()
        elif in_dialogue and rel >= 5:
            if block_kind != "dialogue":
                flush()
                block_kind = "dialogue"
            block.append(stripped)
        else:
            if block_kind != "action":
                flush()
                block_kind = "action"
            in_dialogue = False
            block.append(stripped)
    flush()
    return builder.build()


def parse_pdf(data: bytes, title: str = "") -> Screenplay:
    reader = PdfReader(io.BytesIO(data))
    pages = []
    for page in reader.pages:
        try:
            pages.append(page.extract_text(extraction_mode="layout"))
        except Exception:  # noqa: BLE001 — some PDFs break layout mode; plain mode still works
            pages.append(page.extract_text())
    text = "\n\n".join(p for p in pages if p)
    if not text.strip():
        raise ValueError("No text found in the PDF (it may be scanned images; OCR it first)")
    if not title and reader.metadata and reader.metadata.title:
        title = str(reader.metadata.title)
    return classify_layout_text(text, title=title)
