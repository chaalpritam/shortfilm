"""Fountain (https://fountain.io) screenplay parser.

Covers what the breakdown needs: title page, scene headings (incl. forced ``.`` and scene
numbers), action (incl. forced ``!``), characters (incl. forced ``@``, extensions, dual ``^``),
parentheticals, dialogue, transitions (incl. forced ``>``). Notes ``[[…]]``, boneyard ``/*…*/``,
sections ``#``, synopses ``=``, page breaks ``===`` and centered text markers are dropped or
treated as action.
"""

import re

from shortfilm.script.model import Screenplay, ScreenplayBuilder, is_heading

TITLE_KEY_RE = re.compile(r"^([A-Za-z][A-Za-z ]*):\s*(.*)$")


def _strip_comments(text: str) -> str:
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.DOTALL)
    return re.sub(r"\[\[.*?\]\]", "", text, flags=re.DOTALL)


def _title_page(lines: list[str]) -> tuple[dict[str, str], int]:
    """Read ``Key: value`` lines at the top. Returns the fields and the first body line."""
    if not lines or not TITLE_KEY_RE.match(lines[0]):
        return {}, 0
    fields: dict[str, str] = {}
    key = None
    for i, line in enumerate(lines):
        if not line.strip():
            return fields, i + 1
        if m := TITLE_KEY_RE.match(line):
            key = m.group(1).strip().lower()
            fields[key] = m.group(2).strip()
        elif key:
            fields[key] = (fields[key] + "\n" + line.strip()).strip()
    return fields, len(lines)


def _is_character(line: str, next_line: str | None) -> bool:
    s = line.strip()
    if s.startswith("@"):
        return bool(next_line and next_line.strip())
    if not next_line or not next_line.strip():
        return False
    name = re.sub(r"\(.*?\)", "", s).rstrip("^ ").strip()
    return bool(name) and name == name.upper() and any(c.isalpha() for c in name)


def _is_transition(line: str) -> bool:
    s = line.strip()
    if s.startswith(">") and not s.endswith("<"):
        return True
    return s == s.upper() and s.endswith("TO:") and any(c.isalpha() for c in s)


def parse_fountain(text: str) -> Screenplay:
    text = _strip_comments(text.replace("\r\n", "\n").replace("\r", "\n").replace("\t", "    "))
    lines = text.split("\n")
    fields, start = _title_page(lines)
    authors = [
        a
        for a in re.split(
            r"\s*(?:\n|&| and )\s*", fields.get("author", "") or fields.get("authors", "")
        )
        if a
    ]
    builder = ScreenplayBuilder(
        "fountain", title=fields.get("title", "").replace("\n", " "), authors=authors
    )

    body = lines[start:]
    i = 0
    action: list[str] = []

    def flush_action():
        if action:
            builder.add("action", "\n".join(action))
            action.clear()

    while i < len(body):
        raw = body[i]
        line = raw.strip()
        prev_blank = i == 0 or not body[i - 1].strip()
        nxt = body[i + 1] if i + 1 < len(body) else None

        if not line:
            flush_action()
            i += 1
            continue
        if line.startswith(("#", "=")) and not line.startswith("==="):
            i += 1  # section or synopsis
            continue
        if line.startswith("==="):
            flush_action()
            i += 1
            continue
        if line.startswith("!"):
            action.append(line[1:])
            i += 1
            continue
        if prev_blank and line.startswith(".") and not line.startswith(".."):
            flush_action()
            builder.add("heading", line[1:])
            i += 1
            continue
        if prev_blank and is_heading(line):
            flush_action()
            builder.add("heading", line)
            i += 1
            continue
        if prev_blank and _is_transition(line) and (nxt is None or not nxt.strip()):
            flush_action()
            builder.add("transition", line.lstrip("> ").strip())
            i += 1
            continue
        if prev_blank and _is_character(line, nxt):
            flush_action()
            builder.add("character", line)
            i += 1
            # Dialogue block: until a blank line.
            while i < len(body) and body[i].strip():
                d = body[i].strip()
                if d.startswith("(") and d.endswith(")"):
                    builder.add("parenthetical", d)
                else:
                    builder.add("dialogue", d)
                i += 1
            continue
        if line.startswith(">") and line.endswith("<"):
            line = line[1:-1].strip()  # centered text → action
        action.append(line)
        i += 1
    flush_action()
    return builder.build()
