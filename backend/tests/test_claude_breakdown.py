import asyncio
from types import SimpleNamespace

import pytest

from shortfilm.breakdown.base import BreakdownRequest
from shortfilm.breakdown.claude import MODEL, ClaudeBreakdownProvider, cost_usd
from shortfilm.breakdown.spec import SceneBreakdown, ShotSpec
from shortfilm.providers import registry
from shortfilm.providers.base import ProviderError
from tests.test_breakdown import imported_project, wc  # noqa: F401  (fixture)
from tests.test_jobs import wait_for


def usage(i=1000, o=2000, read=0, write=0):
    return SimpleNamespace(
        input_tokens=i,
        output_tokens=o,
        cache_read_input_tokens=read,
        cache_creation_input_tokens=write,
    )


class FakeStream:
    def __init__(self, message):
        self.message = message

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def get_final_message(self):
        return self.message


class FakeClient:
    """Records the request and returns a canned message."""

    def __init__(self, message):
        self.calls = []
        outer = self

        class Messages:
            def stream(self, **kwargs):
                outer.calls.append(kwargs)
                return FakeStream(message)

        self.beta = SimpleNamespace(messages=Messages())


def message(breakdown=None, stop="end_turn", model=MODEL, details=None):
    return SimpleNamespace(
        model=model,
        usage=usage(),
        stop_reason=stop,
        stop_details=details,
        parsed_output=breakdown,
        content=[],
    )


BREAKDOWN = SceneBreakdown(
    synopsis="Maya confronts Owen.",
    shots=[ShotSpec(description="Wide of the diner.", size="wide", lens_mm=24, subjects=["maya"])],
)

REQ = BreakdownRequest(
    heading="INT. DINER - NIGHT", scene_index=0, scene_count=1, scene_text="INT. DINER - NIGHT\n"
)


def run(provider):
    return asyncio.run(provider.breakdown_scene(REQ, None, {"ANTHROPIC_API_KEY": "k"}))


def test_request_shape_and_cost():
    keys = []
    fake = FakeClient(message(BREAKDOWN))
    provider = ClaudeBreakdownProvider(client_factory=lambda key: keys.append(key) or fake)
    result = run(provider)
    assert keys == ["k"]
    call = fake.calls[0]
    assert call["model"] == "claude-opus-5-5"
    assert call["output_format"] is SceneBreakdown
    assert call["fallbacks"] == "default"
    assert call["betas"] == ["server-side-fallback-2026-07-01"]
    assert call["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert "INT. DINER - NIGHT" in call["messages"][0]["content"]
    assert result.breakdown.shots[0].size == "wide"
    # 1000 in × $4/M + 2000 out × $20/M
    assert result.cost_usd == pytest.approx(0.044)


def test_cost_uses_serving_model_and_cache():
    assert cost_usd("claude-opus-5", usage(1_000_000, 0)) == pytest.approx(5.0)
    assert cost_usd(MODEL, usage(0, 0, read=1_000_000)) == pytest.approx(0.2)
    assert cost_usd(MODEL, usage(0, 0, write=1_000_000)) == pytest.approx(5.0)


def test_refusal_and_truncation_raise():
    details = SimpleNamespace(category="cyber", explanation="")
    with pytest.raises(ProviderError, match="declined"):
        run(ClaudeBreakdownProvider(lambda k: FakeClient(message(stop="refusal", details=details))))
    with pytest.raises(ProviderError, match="cut off"):
        run(ClaudeBreakdownProvider(lambda k: FakeClient(message(BREAKDOWN, stop="max_tokens"))))


def test_estimate_scales_with_scene_size():
    p = ClaudeBreakdownProvider(lambda k: None)
    small = p.estimate([REQ])
    big = p.estimate([REQ.model_copy(update={"elements": [{"type": "action", "text": "x"}] * 40})])
    assert 0 < small < big < 2


def test_job_records_cost_and_shots(wc, monkeypatch):  # noqa: F811
    fake = FakeClient(message(BREAKDOWN))
    monkeypatch.setitem(registry._ADAPTERS, "claude", ClaudeBreakdownProvider(lambda k: fake))
    pid, scenes = imported_project(wc)
    job = wc.post(
        f"/api/projects/{pid}/jobs",
        json={"kind": "script.breakdown", "params": {"provider": "claude"}},
    ).json()
    assert job["estimated_cost_usd"] > 0
    done = wait_for(wc, pid, job["id"])
    assert done["status"] == "succeeded", done
    assert len(fake.calls) == 3
    # Continuity flows: scene 2's request mentions scene 1's end state.
    assert "Previous scene" in fake.calls[1]["messages"][0]["content"]
    assert done["actual_cost_usd"] == pytest.approx(0.044 * 3)
    shots = wc.get(f"/api/projects/{pid}/scenes/{scenes[0]['id']}/shots").json()
    assert shots[0]["spec"]["subjects"] == ["MAYA"]
    costs = wc.get(f"/api/projects/{pid}/costs").json()
    assert costs["by_provider"] == {"claude": pytest.approx(0.132)}
