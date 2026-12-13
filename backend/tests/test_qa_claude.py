"""Phase 3.5: Claude as the critic, against a stubbed client."""

import asyncio
import base64
import io

import pytest
from PIL import Image

from shortfilm.providers import registry
from shortfilm.qa.claude import ClaudeCritic, CriticCheck, CriticReply, PersonBox, image_tokens
from shortfilm.qa.critic import CriticDeclined, CriticRequest, Reference
from tests.test_claude_breakdown import FakeClient, message

REPLY = CriticReply(
    summary="Maya's face is wrong.",
    people=[
        PersonBox(character="Maya", left=128, top=72, right=640, bottom=720),
        PersonBox(character="UNKNOWN", left=900, top=100, right=1000, bottom=400),
    ],
    checks=[
        CriticCheck(name="identity", applies=True, score=30, problem="Older than the sheet.",
                    fix="Maya in her late twenties"),
        CriticCheck(name="style", applies=False, score=0, problem="", fix=""),
        CriticCheck(name="story", applies=True, score=130, problem="", fix=""),
    ],
)  # fmt: skip


def request(tmp_path, **kw):
    sheet, shot = tmp_path / "sheet.png", tmp_path / "shot.png"
    Image.new("RGB", (2000, 1000), (90, 60, 50)).save(sheet)
    Image.new("RGB", (2560, 1440), (20, 40, 60)).save(shot)
    return CriticRequest(
        title="Shot 1.3", brief="Close-up of Maya.", expected=["MAYA"],
        references=[Reference(role="character", label="Maya sheet", path=sheet)],
        frames=[shot], **kw,
    )  # fmt: skip


def review(req, msg):
    fake = FakeClient(msg)
    critic = ClaudeCritic(client_factory=lambda key: fake)
    return asyncio.run(critic.review(req, None, {})), fake.calls[0]


def test_request_and_result(tmp_path):
    result, call = review(request(tmp_path, reuse_references=True), message(REPLY))
    assert call["model"] == "claude-opus-5-5" and call["output_format"] is CriticReply
    assert call["fallbacks"] == "default"
    content = call["messages"][0]["content"]
    assert [b["type"] for b in content] == ["text", "image", "text", "text", "image", "text"]
    assert content[2]["cache_control"] == {"type": "ephemeral"}  # references reused per variant
    assert "Candidate (1280×720 pixels)" in content[3]["text"]
    sent = Image.open(io.BytesIO(base64.b64decode(content[4]["source"]["data"])))
    assert sent.size == (1280, 720)  # downscaled, so the boxes are in this space

    assert result.boxes == {"MAYA": (0.1, 0.1, 0.5, 1.0)} and result.extras == 1
    assert [(c.name, c.score, c.verdict) for c in result.checks] == [
        ("identity", 30, "fail"), ("story", 100, "pass"),
    ]  # fmt: skip
    assert result.cost_usd == pytest.approx(0.044)


def test_declined_still_reports_its_cost(tmp_path):
    for msg in (message(stop="refusal"), message(REPLY, stop="max_tokens"), message(None)):
        with pytest.raises(CriticDeclined) as exc:
            review(request(tmp_path), msg)
        assert exc.value.cost_usd == pytest.approx(0.044)


def test_estimate(tmp_path):
    assert image_tokens((1280, 720), 1280) == 46 * 26
    one = ClaudeCritic().estimate(request(tmp_path))
    assert 0.06 < one < 0.15


def test_measured_is_the_free_default():
    assert next(p.id for p in registry.runnable_for("qa")) == "measured"
    assert registry.info("claude-critic").optional_secrets == ["ANTHROPIC_API_KEY"]
