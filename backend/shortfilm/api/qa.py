"""Phase 3.5: read reviews and overrule them."""

from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from shortfilm.api.deps import SessionDep, get_or_404, project_or_404
from shortfilm.models import QAReport
from shortfilm.qa.report import Check, corrections
from shortfilm.qa.review import effective_verdict, is_outdated, latest_reports

router = APIRouter(prefix="/api/projects/{project_id}/qa", tags=["qa"])


class ReportView(BaseModel):
    report: QAReport
    verdict: str  # after the user's decision
    outdated: bool
    corrections: list[str]  # pass as a prompt pack's ``corrections`` to fix it by hand


class Decision(BaseModel):
    decision: Literal["accepted", "rejected"] | None


def _view(session, report: QAReport) -> ReportView:
    return ReportView(
        report=report, verdict=effective_verdict(report), outdated=is_outdated(session, report),
        corrections=corrections([Check.model_validate(c) for c in report.checks]),
    )  # fmt: skip


@router.get("")
def list_reports(project_id: str, session: SessionDep) -> list[ReportView]:
    """The newest review of each picture and clip."""
    project_or_404(session, project_id)
    return [_view(session, r) for r in latest_reports(session, project_id).values()]


@router.patch("/{report_id}")
def decide(project_id: str, report_id: str, body: Decision, session: SessionDep) -> ReportView:
    """Accept a picture the critic failed, reject one it passed, or clear the decision."""
    report = get_or_404(session, QAReport, report_id)
    if report.project_id != project_id:
        raise HTTPException(404, f"Review {report_id} not found in project")
    report.decision = body.decision
    session.add(report)
    session.commit()
    session.refresh(report)
    return _view(session, report)
