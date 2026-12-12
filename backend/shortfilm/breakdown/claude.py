"""Scene breakdown with Claude (Anthropic API).

One streamed request per scene with a structured-output schema (``SceneBreakdown``), so the
reply is always a valid shot list. The fixed instructions are prompt-cached across scenes.
Server-side fallback is on: if the model declines a scene for policy reasons, the API retries
it on its default fallback model inside the same call.

Credentials: ``ANTHROPIC_API_KEY`` saved in Settings, or the environment / ``ant auth login``.
"""

import anthropic

from shortfilm.breakdown.base import BreakdownProvider, BreakdownRequest, BreakdownResult
from shortfilm.breakdown.spec import SceneBreakdown
from shortfilm.models import Stage
from shortfilm.providers.base import ProviderError, ProviderInfo, ProviderType

MODEL = "claude-opus-5-5"
MAX_TOKENS = 64000  # streamed, so no HTTP timeout concerns
FALLBACK_BETA = "server-side-fallback-2026-07-01"

# USD per million tokens: (input, output). Cache reads 5%, 5-minute cache writes 125% of input.
PRICES = {
    "claude-opus-5-5": (4.0, 20.0),
    "claude-opus-5": (5.0, 25.0),
    "claude-opus-4-8": (5.0, 25.0),
    "claude-sonnet-5-5": (2.0, 10.0),
    "claude-sonnet-5": (2.0, 10.0),
    "claude-fable-5-2": (8.0, 40.0),
}

INSTRUCTIONS = """\
You are a film director and script supervisor preparing a short film for production. The
pipeline after you builds a 3D blockout in Blender from your shot list, then generates keyframe
images and video per shot, so every field you write is used literally.

Break the scene you are given into shots, in story order, covering every line of dialogue and
every story beat exactly once.

Shot design
- Choose coverage that serves the drama: establish geography early, then tighten as tension
  rises. Use inserts for important props. Avoid redundant angles.
- Coverage must be cuttable: for dialogue, give matching singles or over-the-shoulders.
- Off-screen lines (V.O., O.S.) play over a shot of someone on screen; never put an
  off-screen speaker in frame or in `subjects`.
- `size`, `angle`, `lens_mm` (full-frame), `camera_move`: pick deliberately; match lens to size.
- `duration_s`: realistic screen time. Dialogue ≈ 2.5 words per second plus reaction time.
- `description`: what the audience sees, concrete and visual, one or two sentences.
- `mood` and `lighting`: short phrases a cinematographer could light from (motivated sources,
  direction, quality, colour).

Staging (the blockout depends on this)
- `blocking`: for each character in the shot, what they do and where they are, both in the set
  ("behind the counter") and in frame ("frame left").
- `subjects`: character names in UPPER CASE as they appear in the script.

Film grammar
- `camera_side`: draw the line of action between the main characters. Keep every shot on side
  "A" unless you deliberately cross it, and only cross after a "neutral" shot (on the line, or a
  camera move across it).
- `eyelines`: in singles, the screen direction each character looks. Characters talking to each
  other must look in opposite directions, consistently for the whole exchange.
- `movement_direction`: screen direction of the main movement; keep it consistent across cuts
  of the same action.

Continuity (record it for every shot)
- `continuity` holds the state at that shot: time of day, weather, each character's wardrobe,
  props in hand, physical state (wet, injured, bloodied, crying…), and notes.
- Start from the previous scene's end state when one is given, unless the script changes it.
- Carry state forward shot to shot; change it only when the action changes it.

Also return a one-sentence `synopsis`, and Bible notes: `characters` (look and this scene's
wardrobe), `locations` and important `props`. Reuse the existing Bible's descriptions; never
contradict them. Invent plausible visual detail only where the script is silent.
"""


def _bible_text(req: BreakdownRequest) -> str:
    if not req.bible:
        return "Project Bible: (empty)"
    lines = ["Project Bible (keep consistent):"]
    for note in sorted(req.bible, key=lambda n: (n.kind, n.name)):
        attrs = "; ".join(f"{k}: {v}" for k, v in note.attributes.items() if v)
        detail = " — ".join(x for x in (note.description, attrs) if x)
        lines.append(f"- {note.kind} {note.name}" + (f": {detail}" if detail else ""))
    return "\n".join(lines)


def _user_text(req: BreakdownRequest) -> str:
    parts = [
        f"Scene {req.scene_index + 1} of {req.scene_count}. Frame: {req.aspect_ratio}.",
    ]
    if req.style_notes:
        parts.append(f"Director's style notes: {req.style_notes}")
    if req.previous_continuity:
        parts.append(
            f"Previous scene ({req.previous_heading or 'untitled'}) ended with continuity:\n"
            + req.previous_continuity.model_dump_json(indent=1)
        )
    parts.append("Scene:\n\n" + req.scene_text)
    return "\n\n".join(parts)


def cost_usd(model: str, usage) -> float:
    price_in, price_out = PRICES.get(model, PRICES[MODEL])
    cached_read = getattr(usage, "cache_read_input_tokens", 0) or 0
    cached_write = getattr(usage, "cache_creation_input_tokens", 0) or 0
    return (
        usage.input_tokens * price_in
        + cached_read * price_in * 0.05
        + cached_write * price_in * 1.25
        + usage.output_tokens * price_out
    ) / 1_000_000


class ClaudeBreakdownProvider(BreakdownProvider):
    info = ProviderInfo(
        id="claude",
        name="Claude (Anthropic)",
        type=ProviderType.llm,
        stages=[Stage.breakdown],
        optional_secrets=["ANTHROPIC_API_KEY"],
        notes=f"{MODEL}. Shot design, blocking, eyelines and continuity from the script's intent. "
        "Uses ANTHROPIC_API_KEY, or the environment / `ant auth login`.",
    )

    def __init__(self, client_factory=None, model: str = MODEL):
        self._client_factory = client_factory or self._default_client
        self.model = model

    @staticmethod
    def _default_client(api_key: str | None) -> anthropic.AsyncAnthropic:
        return anthropic.AsyncAnthropic(api_key=api_key) if api_key else anthropic.AsyncAnthropic()

    def estimate(self, requests: list[BreakdownRequest]) -> float:
        price_in, price_out = PRICES[self.model]
        total = 0.0
        for req in requests:
            chars = len(INSTRUCTIONS) + len(_bible_text(req)) + len(_user_text(req))
            tokens_in = chars / 3.5
            # Shot JSON plus adaptive thinking; deliberately generous.
            tokens_out = min(MAX_TOKENS, 3000 + 450 * max(1, len(req.elements)))
            total += (tokens_in * price_in + tokens_out * price_out) / 1_000_000
        return round(total, 4)

    async def breakdown_scene(self, req: BreakdownRequest, ctx, secrets) -> BreakdownResult:
        client = self._client_factory(secrets.get("ANTHROPIC_API_KEY"))
        try:
            async with client.beta.messages.stream(
                model=self.model,
                max_tokens=MAX_TOKENS,
                system=[
                    {"type": "text", "text": INSTRUCTIONS, "cache_control": {"type": "ephemeral"}},
                    {"type": "text", "text": _bible_text(req)},
                ],
                messages=[{"role": "user", "content": _user_text(req)}],
                output_format=SceneBreakdown,
                output_config={"effort": "high"},
                betas=[FALLBACK_BETA],
                fallbacks="default",
            ) as stream:
                message = await stream.get_final_message()
        except anthropic.AuthenticationError as exc:
            raise ProviderError(
                "Anthropic rejected the credentials: add ANTHROPIC_API_KEY in Settings "
                "or run `ant auth login`"
            ) from exc
        except anthropic.PermissionDeniedError as exc:
            raise ProviderError(f"Anthropic API key lacks permission: {exc.message}") from exc
        except anthropic.RateLimitError as exc:
            raise ProviderError("Anthropic rate limit hit after retries; try again later") from exc
        except anthropic.BadRequestError as exc:
            raise ProviderError(f"Anthropic rejected the request: {exc.message}") from exc
        except anthropic.APIStatusError as exc:
            raise ProviderError(f"Anthropic API error {exc.status_code}: {exc.message}") from exc
        except anthropic.APIConnectionError as exc:
            raise ProviderError("Could not reach the Anthropic API (network)") from exc
        except anthropic.AnthropicError as exc:
            # e.g. no credentials found at all
            raise ProviderError(
                f"Anthropic client error: {exc}. Add ANTHROPIC_API_KEY in Settings "
                "or run `ant auth login`."
            ) from exc

        served_by = getattr(message, "model", None) or self.model
        spent = cost_usd(served_by, message.usage)
        if message.stop_reason == "refusal":
            details = getattr(message, "stop_details", None)
            category = getattr(details, "category", None) if details else None
            raise ProviderError(
                f"Claude declined this scene ({category or 'no category'}); "
                "edit the scene or use the rule-based breakdown"
            )
        if message.stop_reason == "max_tokens":
            raise ProviderError("The shot list was cut off (max tokens); split the scene")

        parsed = getattr(message, "parsed_output", None)
        if parsed is None:
            text = "".join(b.text for b in message.content if getattr(b, "type", "") == "text")
            try:
                parsed = SceneBreakdown.model_validate_json(text)
            except ValueError as exc:
                raise ProviderError("Claude's reply was not a valid shot list") from exc
        if not parsed.shots:
            raise ProviderError("Claude returned no shots for this scene")
        return BreakdownResult(breakdown=parsed, cost_usd=round(spent, 6), model=served_by)
