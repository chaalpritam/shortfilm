"""What a review says: scored checks, each with a problem and a fix, and one verdict."""

from typing import Literal

from pydantic import BaseModel

CheckName = Literal[
    "technical", "composition", "identity", "continuity", "story", "artifacts", "style",
]  # fmt: skip
Verdict = Literal["pass", "warn", "fail"]
Source = Literal["measured", "critic"]

# How much each check counts. A face that changes between shots hurts the film most.
WEIGHTS: dict[str, float] = {
    "identity": 3, "composition": 2, "continuity": 2, "story": 2, "artifacts": 2, "style": 1,
    "technical": 1,
}  # fmt: skip
PASS_AT = 75
FAIL_BELOW = 50


class Check(BaseModel):
    name: CheckName
    score: int  # 0..100
    verdict: Verdict
    source: Source
    problem: str = ""  # what is wrong, empty when fine
    fix: str = ""  # what the picture should show instead, ready to add to a prompt


def verdict_for(score: int) -> Verdict:
    return "pass" if score >= PASS_AT else "warn" if score >= FAIL_BELOW else "fail"


def check(
    name: CheckName,
    score: float,
    source: Source,
    problem: str = "",
    fix: str = "",
    *,
    worst: Verdict = "fail",
) -> Check:
    """``worst="warn"`` is for measurements too rough to reject a picture on their own."""
    value = round(min(max(score, 0), 100))
    if worst == "warn":
        value = max(value, FAIL_BELOW)
    return Check(name=name, score=value, verdict=verdict_for(value), source=source,
                 problem=problem, fix=fix)  # fmt: skip


def overall(checks: list[Check]) -> tuple[int, Verdict]:
    """Weighted score, and the worst verdict of any check: one bad face is a bad frame."""
    if not checks:
        return 0, "fail"
    total = sum(WEIGHTS[c.name] for c in checks)
    score = round(sum(c.score * WEIGHTS[c.name] for c in checks) / total)
    verdicts = {c.verdict for c in checks}
    return score, "fail" if "fail" in verdicts else "warn" if "warn" in verdicts else "pass"


def corrections(checks: list[Check]) -> list[str]:
    """Fixes for a new attempt, worst problem first."""
    bad = sorted((c for c in checks if c.verdict != "pass" and c.fix), key=lambda c: c.score)
    return list(dict.fromkeys(c.fix.strip() for c in bad))
