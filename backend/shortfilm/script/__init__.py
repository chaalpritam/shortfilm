"""Screenplay parsing: Fountain, Final Draft (.fdx) and PDF → Screenplay."""

from pathlib import Path

from shortfilm.script.model import Element, ParsedScene, Screenplay

SUPPORTED = {
    ".fountain": "fountain",
    ".spmd": "fountain",
    ".txt": "fountain",
    ".fdx": "fdx",
    ".pdf": "pdf",
}


class ScriptFormatError(ValueError):
    pass


def detect_format(filename: str, data: bytes) -> str:
    if data[:5] == b"%PDF-":
        return "pdf"
    if b"<FinalDraft" in data[:2000]:
        return "fdx"
    fmt = SUPPORTED.get(Path(filename).suffix.lower())
    if fmt is None:
        raise ScriptFormatError(
            f"Unsupported script file {filename!r}: use Fountain (.fountain), Final Draft (.fdx) or PDF"
        )
    return fmt


def parse_script(filename: str, data: bytes) -> Screenplay:
    fmt = detect_format(filename, data)
    title = Path(filename).stem.replace("_", " ")
    try:
        if fmt == "pdf":
            from shortfilm.script.pdf import parse_pdf

            play = parse_pdf(data, title="")
        elif fmt == "fdx":
            from shortfilm.script.fdx import parse_fdx

            play = parse_fdx(data)
        else:
            from shortfilm.script.fountain import parse_fountain

            play = parse_fountain(data.decode("utf-8-sig", errors="replace"))
    except ScriptFormatError:
        raise
    except Exception as exc:
        raise ScriptFormatError(f"Could not read {fmt} script: {exc}") from exc
    if not play.scenes:
        raise ScriptFormatError("No scenes found. Is this a screenplay?")
    play.title = play.title or title
    return play


__all__ = ["Element", "ParsedScene", "Screenplay", "ScriptFormatError", "parse_script"]
