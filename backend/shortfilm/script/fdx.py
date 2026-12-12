"""Final Draft (.fdx) parser. Uses defusedxml: scripts are user files, so no XML entity tricks."""

import defusedxml.ElementTree as ET

from shortfilm.script.model import Screenplay, ScreenplayBuilder

TYPE_MAP = {
    "scene heading": "heading",
    "action": "action",
    "general": "action",
    "shot": "action",
    "character": "character",
    "parenthetical": "parenthetical",
    "dialogue": "dialogue",
    "transition": "transition",
}


def _text(paragraph) -> str:
    return "".join(t.text or "" for t in paragraph.iter("Text"))


def parse_fdx(data: bytes, title: str = "") -> Screenplay:
    root = ET.fromstring(data)
    content = root.find("Content")
    if content is None:
        raise ValueError("Not a Final Draft file: no <Content> element")

    authors: list[str] = []
    title_page = root.find("TitlePage")
    if title_page is not None:
        lines = [_text(p).strip() for p in title_page.iter("Paragraph")]
        lines = [line for line in lines if line]
        if lines and not title:
            title = lines[0]
        for i, line in enumerate(lines):
            if line.lower() in {"by", "written by", "screenplay by"} and i + 1 < len(lines):
                authors.append(lines[i + 1])

    builder = ScreenplayBuilder("fdx", title=title, authors=authors)
    for paragraph in content.iter("Paragraph"):
        kind = TYPE_MAP.get((paragraph.get("Type") or "").strip().lower())
        if kind:
            builder.add(kind, _text(paragraph))
    return builder.build()
