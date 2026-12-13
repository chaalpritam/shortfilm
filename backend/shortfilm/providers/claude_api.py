"""What every Claude-backed provider shares: model, prices, client and error messages."""

from collections.abc import Iterator
from contextlib import contextmanager

import anthropic

from shortfilm.providers.base import ProviderError

MODEL = "claude-opus-5-5"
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


def default_client(api_key: str | None) -> anthropic.AsyncAnthropic:
    """With no key, the SDK looks in the environment and then at ``ant auth login``."""
    return anthropic.AsyncAnthropic(api_key=api_key) if api_key else anthropic.AsyncAnthropic()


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


@contextmanager
def api_errors() -> Iterator[None]:
    """Turn SDK exceptions into messages the user can act on."""
    try:
        yield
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
