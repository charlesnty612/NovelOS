"""写前叙事预报 REST（Wave 4 / A1，2026-11-25）。

- ``POST /projects/{pid}/chapters/{cid}/forecast``            —— 生成 2~5 条隔离分支；
- ``GET  /projects/{pid}/chapters/{cid}/forecasts``           —— 该章全部预报（含 is_stale）；
- ``GET  /projects/{pid}/chapters/{cid}/forecast/{fid}``      —— 单条；
- ``POST /projects/{pid}/chapters/{cid}/forecast/{fid}/select`` —— 采纳分支（只写 outline_json）。

stale 语义：预报生成时的 ``base_state_version`` != 当前正史版本 ⇒ 默认拒绝盲选（409），
``force=true`` 显式放行并留痕 ``forced_stale``。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

router = APIRouter(tags=["forecast"])


class ForecastGenerateRequest(BaseModel):
    branch_count: int = Field(default=3, ge=2, le=5)


class ForecastSelectRequest(BaseModel):
    branch_index: int = Field(ge=0)
    force: bool = False


class ForecastResponse(BaseModel):
    forecast_id: str
    project_id: str
    chapter_id: str
    base_state_version: int
    current_state_version: int
    is_stale: bool
    selected_index: int | None = None
    status: str
    created_at: str
    branches: list[dict] = []
    warnings: list[str] = []


class ForecastSelectResponse(BaseModel):
    forecast_id: str
    chapter_id: str
    branch_index: int
    is_stale: bool
    outline: dict[str, Any]


def _db(request: Request) -> str:
    return request.app.state.settings.db_path


@router.post(
    "/projects/{project_id}/chapters/{chapter_id}/forecast",
    response_model=ForecastResponse,
    status_code=201,
)
def create_forecast(
    project_id: str, chapter_id: str, body: ForecastGenerateRequest, request: Request
) -> dict[str, Any]:
    from packages.domain.chapter.forecast import generate_forecast

    result = generate_forecast(
        _db(request), project_id, chapter_id, branch_count=body.branch_count
    )
    if result is None:
        raise HTTPException(status_code=404, detail=f"chapter {chapter_id!r} not found")
    return result


@router.get(
    "/projects/{project_id}/chapters/{chapter_id}/forecasts",
    response_model=list[ForecastResponse],
)
def list_chapter_forecasts(project_id: str, chapter_id: str, request: Request) -> list[dict]:
    from packages.domain.chapter.forecast import list_forecasts

    return list_forecasts(_db(request), project_id, chapter_id)


@router.get(
    "/projects/{project_id}/chapters/{chapter_id}/forecast/{forecast_id}",
    response_model=ForecastResponse,
)
def get_chapter_forecast(
    project_id: str, chapter_id: str, forecast_id: str, request: Request
) -> dict:
    from packages.domain.chapter.forecast import get_forecast

    item = get_forecast(_db(request), forecast_id)
    if item is None or item["project_id"] != project_id or item["chapter_id"] != chapter_id:
        raise HTTPException(status_code=404, detail=f"forecast {forecast_id!r} not found")
    return item


@router.post(
    "/projects/{project_id}/chapters/{chapter_id}/forecast/{forecast_id}/select",
    response_model=ForecastSelectResponse,
)
def select_forecast_branch(
    project_id: str,
    chapter_id: str,
    forecast_id: str,
    body: ForecastSelectRequest,
    request: Request,
) -> dict[str, Any]:
    from packages.domain.chapter.forecast import (
        ForecastNotFound,
        StaleForecastError,
        select_branch,
    )

    try:
        return select_branch(
            _db(request),
            project_id,
            forecast_id,
            body.branch_index,
            force=body.force,
        )
    except StaleForecastError as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "forecast_stale",
                "base_state_version": exc.base_state_version,
                "current_state_version": exc.current_state_version,
                "hint": "正史已推进；确认后可用 force=true 显式采纳",
            },
        ) from exc
    except ForecastNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
