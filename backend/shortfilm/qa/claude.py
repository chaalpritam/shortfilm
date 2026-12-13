"""Claude as the critic: looks at the picture next to its references and scores it.

Besides scores, Claude returns a pixel box for each person. The composition score is then
computed from those boxes and the blockout's silhouettes rather than asked for.
"""

import base64
import io
import math
from pathlib import Path
from typing import Literal

from PIL import Image
from pydantic import BaseModel, Field

from shortfilm.models import Stage
from shortfilm.providers.base import ProviderError, ProviderInfo, ProviderType
from shortfilm.providers.claude_api import (
    FALLBACK_BETA,
    MODEL,
    PRICES,
    api_errors,
    cost_usd,
    default_client,
)
from shortfilm.qa.critic import Critic, CriticDeclined, CriticRequest, CriticResult
from shortfilm.qa.measure import open_image
from shortfilm.qa.report import check

MAX_TOKENS = 16000
OUTPUT_TOKENS = 3000  # typical review plus thinking, for estimates
FRAME_PX, REFERENCE_PX = 1280, 768  # long sides; inside the size Claude reads without resizing
PATCH = 28  # an image costs one token per 28×28 patch

INSTRUCTIONS = """\
You are the quality-control supervisor on a short film made with generated images and video.
You see the reference pictures, the brief for one shot, then the candidate. Decide whether the
candidate can go in the film. Judge only what you can see.

Score each check from 0 to 100: 75 or more means usable as it is, 50 to 74 means usable but
noticeably off, below 50 means it must be made again. Use the whole range. Set `applies` to
false when a check cannot be judged (no reference for it, or nobody in frame).

- identity: is each character the same person as in their reference sheet or face? Compare face
  shape, features, age, hair, skin tone and build. Clothing belongs under continuity.
- continuity: wardrobe, props in hand, physical state, time of day and weather match the brief,
  and the set matches the location reference.
- story: shot size, camera angle, action, eyelines and mood match the brief.
- artifacts: hands and fingers, faces, eyes, limbs, merged objects, garbled text, warped
  geometry. In a clip, also flicker, morphing and things that appear or vanish between frames.
- style: palette, contrast, grain and lens feel match the style reference and the brief.

The composition reference is a grey 3D blockout with mannequins. Use it only for where things
are. Never mark the candidate down for not looking like mannequins.

For every check under 75 write:
- problem: one concrete sentence naming who or what is wrong and where in the frame.
- fix: a short phrase describing what the picture should show instead. It is added word for word
  to an image prompt, so describe the correct picture and don't say "no", "avoid" or "fix".
  Good: "Maya's right hand resting on the cup, five fingers". Bad: "fix the extra finger".
Leave both empty otherwise.

`people`: every person visible in the candidate (the first frame, for a clip), with a tight box
in pixels from the top-left corner of the candidate, at the size stated. Use the character's name
from the brief, judging by looks and position, or "UNKNOWN" for anyone who should not be there.
Ignore blurred background extras the brief asks for.

`summary`: one or two sentences for the director, the most important thing first.
"""


class CriticCheck(BaseModel):
    name: Literal["identity", "continuity", "story", "artifacts", "style"]
    applies: bool
    score: int = Field(description="0 to 100")
    problem: str
    fix: str


class PersonBox(BaseModel):
    character: str
    left: int
    top: int
    right: int
    bottom: int


class CriticReply(BaseModel):
    summary: str
    people: list[PersonBox]
    checks: list[CriticCheck]


def _fitted(size: tuple[int, int], long_side: int) -> tuple[int, int]:
    scale = min(1.0, long_side / max(size))
    return max(1, round(size[0] * scale)), max(1, round(size[1] * scale))


def image_tokens(size: tuple[int, int], long_side: int) -> int:
    w, h = _fitted(size, long_side)
    return math.ceil(w / PATCH) * math.ceil(h / PATCH)


def _image_block(path: Path, long_side: int) -> tuple[dict, tuple[int, int]]:
    try:
        img = open_image(path)
    except OSError as exc:
        raise ProviderError(f"Could not read {path.name} as a picture") from exc
    size = _fitted(img.size, long_side)
    if size != img.size:
        img = img.resize(size, Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=90)
    data = base64.standard_b64encode(buf.getvalue()).decode()
    source = {"type": "base64", "media_type": "image/jpeg", "data": data}
    return {"type": "image", "source": source}, size


def build_content(req: CriticRequest) -> tuple[list[dict], tuple[int, int]]:
    """References and brief first (the same for every variant), then the candidate."""
    content: list[dict] = []
    for ref in req.references:
        block, _ = _image_block(ref.path, REFERENCE_PX)
        content += [{"type": "text", "text": f"Reference ({ref.role}): {ref.label}"}, block]
    expected = ", ".join(req.expected) or "nobody"
    brief: dict = {
        "type": "text",
        "text": f"Brief for {req.title}:\n{req.brief}\n\nCharacters expected in frame: {expected}.",
    }
    if req.reuse_references:
        brief["cache_control"] = {"type": "ephemeral"}
    content.append(brief)
    size = (0, 0)
    for n, path in enumerate(req.frames):
        block, frame_size = _image_block(path, FRAME_PX)
        size = size if n else frame_size
        label = (
            f"Candidate clip, frame {n + 1} of {len(req.frames)}" if req.is_clip else "Candidate"
        )
        content += [
            {"type": "text", "text": f"{label} ({frame_size[0]}×{frame_size[1]} pixels):"}, block,
        ]  # fmt: skip
    content.append({"type": "text", "text": "Review the candidate."})
    return content, size


def to_result(
    reply: CriticReply, size: tuple[int, int], expected: list[str], cost: float, model: str
) -> CriticResult:
    wanted = {name.upper() for name in expected}
    boxes, extras = {}, 0
    for p in reply.people:
        name = p.character.strip().upper()
        if name not in wanted or name in boxes:
            extras += 1
            continue
        xs = sorted(min(max(x / size[0], 0.0), 1.0) for x in (p.left, p.right))
        ys = sorted(min(max(y / size[1], 0.0), 1.0) for y in (p.top, p.bottom))
        boxes[name] = (xs[0], ys[0], xs[1], ys[1])
    return CriticResult(
        checks=[check(c.name, c.score, "critic", c.problem.strip(), c.fix.strip())
                for c in {c.name: c for c in reply.checks}.values() if c.applies],
        summary=reply.summary.strip(), boxes=boxes, extras=extras, located=True,
        cost_usd=round(cost, 6), model=model,
    )  # fmt: skip


class ClaudeCritic(Critic):
    info = ProviderInfo(
        id="claude-critic",
        name="Claude (Anthropic)",
        type=ProviderType.vision,
        stages=[Stage.qa],
        optional_secrets=["ANTHROPIC_API_KEY"],
        notes=f"{MODEL}. Compares each picture with the character sheets, set, look and brief, "
        "and says what to change. Sends those pictures to Anthropic. "
        "Uses ANTHROPIC_API_KEY, or the environment / `ant auth login`.",
    )

    def __init__(self, client_factory=None, model: str = MODEL):
        self._client_factory = client_factory or default_client
        self.model = model

    def estimate(self, req: CriticRequest) -> float:
        price_in, price_out = PRICES[self.model]
        tokens = (len(INSTRUCTIONS) + len(req.brief)) / 3.5 + 300
        for paths, px in (([r.path for r in req.references], REFERENCE_PX), (req.frames, FRAME_PX)):
            for path in paths:
                try:
                    with Image.open(path) as img:
                        tokens += image_tokens(img.size, px)
                except OSError:  # sampled clip frames don't exist yet when pricing
                    tokens += image_tokens((px, px), px)
        return round((tokens * price_in + OUTPUT_TOKENS * price_out) / 1_000_000, 4)

    async def review(self, req: CriticRequest, ctx, secrets) -> CriticResult:
        content, size = build_content(req)
        client = self._client_factory(secrets.get("ANTHROPIC_API_KEY"))
        with api_errors():
            async with client.beta.messages.stream(
                model=self.model,
                max_tokens=MAX_TOKENS,
                system=INSTRUCTIONS,
                messages=[{"role": "user", "content": content}],
                output_format=CriticReply,
                output_config={"effort": "high"},
                betas=[FALLBACK_BETA],
                fallbacks="default",
            ) as stream:
                message = await stream.get_final_message()

        served_by = getattr(message, "model", None) or self.model
        spent = round(cost_usd(served_by, message.usage), 6)
        if message.stop_reason == "refusal":
            raise CriticDeclined("Claude declined to review this picture", spent, served_by)
        reply = getattr(message, "parsed_output", None)
        if message.stop_reason == "max_tokens" or reply is None:
            raise CriticDeclined("Claude's review came back incomplete", spent, served_by)
        return to_result(reply, size, req.expected, spent, served_by)
