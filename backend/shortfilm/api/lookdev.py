"""Phase 3: prompt packs for look frames, kits and keyframes (generate by API or by hand)."""

from fastapi import APIRouter, HTTPException

from shortfilm.api.deps import SessionDep, StorageDep, project_or_404
from shortfilm.lookdev.prompts import PackError, PromptPack, Target, build_pack

router = APIRouter(tags=["lookdev"])


@router.post("/api/projects/{project_id}/prompt-pack")
def prompt_pack(
    project_id: str, target: Target, session: SessionDep, storage: StorageDep
) -> PromptPack:
    """The prompt, Midjourney prompt and reference images for one image.

    POST because it may save the blockout frame as a reference image the first time.
    To add a result made elsewhere, upload it with the pack's kind, slot, scene, shot and refs.
    """
    project = project_or_404(session, project_id)
    try:
        return build_pack(session, storage, project, target)
    except PackError as exc:
        raise HTTPException(404 if "not found" in str(exc) else 400, str(exc)) from exc
