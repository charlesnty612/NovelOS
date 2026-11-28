"""提案制修订 REST（Wave 4 / A4，2026-11-25）。

- ``POST /projects/{pid}/chapters/{cid}/proposals``                    —— 落提案（pending）；
- ``GET  /projects/{pid}/chapters/{cid}/proposals``                    —— 列表；
- ``POST /projects/{pid}/chapters/{cid}/proposals/{pid}/apply``        —— **显式用户主权端点**；
- ``POST /projects/{pid}/chapters/{cid}/proposals/{pid}/reject``       —— 驳回。

权限边界：模型/工作流只能 create_proposal；apply 不接受 agent 调用（router 不挂在
workflow run 的调用面上）。应用一律新建 draft 版本，旧版永不覆盖。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

router = APIRouter(tags=["proposals"])


class ProposalCreateRequest(BaseModel):
    content: str = Field(min_length=1)
    rationale: str | None = None
    source: str = "manual"


class ProposalApplyRequest(BaseModel):
    merge_strategy: str = Field(default="strict", pattern="^(strict|three_way)$")
    applied_by: str = "user:local"


class ProposalRejectRequest(BaseModel):
    rejected_by: str = "user:local"


class ProposalResponse(BaseModel):
    proposal_id: str
    project_id: str
    chapter_id: str
    base_draft_version: int
    base_content_hash: str
    proposed_content: str
    rationale: str | None = None
    source: str
    status: str
    created_by: str | None = None
    applied_draft_version: int | None = None
    applied_by: str | None = None
    applied_at: str | None = None
    created_at: str


class ProposalApplyResponse(BaseModel):
    proposal_id: str
    status: str
    draft_id: str
    draft_version: int
    applied_by: str
    merge: dict[str, Any]


def _db(request: Request) -> str:
    return request.app.state.settings.db_path


@router.post(
    "/projects/{project_id}/chapters/{chapter_id}/proposals",
    response_model=ProposalResponse,
    status_code=201,
)
def create_draft_proposal(
    project_id: str, chapter_id: str, body: ProposalCreateRequest, request: Request
) -> dict[str, Any]:
    from packages.domain.chapter.proposals import create_proposal

    result = create_proposal(
        _db(request),
        project_id,
        chapter_id,
        body.content,
        rationale=body.rationale,
        source=body.source,
    )
    if result is None:
        raise HTTPException(status_code=404, detail=f"chapter {chapter_id!r} not found")
    return result


@router.get(
    "/projects/{project_id}/chapters/{chapter_id}/proposals",
    response_model=list[ProposalResponse],
)
def list_draft_proposals(
    project_id: str, chapter_id: str, request: Request, status: str | None = None
) -> list[dict]:
    from packages.domain.chapter.proposals import list_proposals

    return list_proposals(_db(request), project_id, chapter_id, status=status)


@router.post(
    "/projects/{project_id}/chapters/{chapter_id}/proposals/{proposal_id}/apply",
    response_model=ProposalApplyResponse,
)
def apply_draft_proposal(
    project_id: str,
    chapter_id: str,
    proposal_id: str,
    body: ProposalApplyRequest,
    request: Request,
) -> dict[str, Any]:
    from packages.domain.chapter.proposals import (
        ProposalConflictError,
        ProposalNotFound,
        apply_proposal,
        get_proposal,
    )

    existing = get_proposal(_db(request), proposal_id)
    if (
        existing is None
        or existing["project_id"] != project_id
        or existing["chapter_id"] != chapter_id
    ):
        raise HTTPException(status_code=404, detail=f"proposal {proposal_id!r} not found")

    try:
        return apply_proposal(
            _db(request),
            proposal_id,
            merge_strategy=body.merge_strategy,
            applied_by=body.applied_by,
        )
    except ProposalConflictError as exc:
        raise HTTPException(status_code=409, detail=exc.detail) from exc
    except ProposalNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post(
    "/projects/{project_id}/chapters/{chapter_id}/proposals/{proposal_id}/reject",
    response_model=ProposalResponse,
)
def reject_draft_proposal(
    project_id: str,
    chapter_id: str,
    proposal_id: str,
    body: ProposalRejectRequest,
    request: Request,
) -> dict[str, Any]:
    from packages.domain.chapter.proposals import (
        ProposalConflictError,
        ProposalNotFound,
        get_proposal,
        reject_proposal,
    )

    existing = get_proposal(_db(request), proposal_id)
    if (
        existing is None
        or existing["project_id"] != project_id
        or existing["chapter_id"] != chapter_id
    ):
        raise HTTPException(status_code=404, detail=f"proposal {proposal_id!r} not found")

    try:
        return reject_proposal(
            _db(request), proposal_id, rejected_by=body.rejected_by
        )
    except ProposalNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ProposalConflictError as exc:
        raise HTTPException(status_code=409, detail=exc.detail) from exc
