"""统一资源接口：查询、导出、登记和动作按模块 key 分派到领域服务。"""
from __future__ import annotations

import csv
import io
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from app import routing
from app.schemas import ActionPayload, ActionResult, EntryPayload, PageResult
from app.services import service_for
from app.store import store

router = APIRouter(prefix="/api", tags=["业务资源"])


class ThresholdPayload(BaseModel):
    threshold: float


def require_service(module: str):
    service = service_for(module)
    if service is None:
        raise HTTPException(status_code=404, detail=f"未知业务模块：{module}")
    return service


@router.get("/scoring/threshold")
def get_threshold() -> dict[str, Any]:
    return {"threshold": routing.review_threshold()}


@router.post("/scoring/threshold")
def update_threshold(payload: ThresholdPayload) -> dict[str, Any]:
    try:
        threshold = routing.set_review_threshold(payload.threshold)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))
    return {"ok": True, "threshold": threshold}


@router.post("/risk_result/{entry_id}/reassess", response_model=ActionResult)
def reassess_entry(entry_id: int) -> ActionResult:
    service = require_service("risk_result")
    assessment = service.get_entry(entry_id)
    if assessment is None:
        raise HTTPException(status_code=404, detail=f"风险评估 {entry_id} 不存在或已归档")
    with store.transaction("risk_result", "review", "triage"):
        outcome = routing.reassess(assessment)
    entry = outcome.get("assessment")
    return ActionResult(ok=True, message=outcome.get("message", "评估已重新评估"), entry=entry)


@router.post("/risk_result/reassess", response_model=ActionResult)
def reassess_all() -> ActionResult:
    with store.transaction("risk_result", "review", "triage"):
        outcomes = routing.reassess_all()
    return ActionResult(ok=True, message=f"已重新评估 {len(outcomes)} 条风险评估")


@router.get("/{module}", response_model=PageResult[dict])
def list_entries(
    module: str,
    request: Request,
    keyword: str | None = Query(default=None),
    status: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=200),
) -> PageResult[dict]:
    service = require_service(module)
    filters = {
        key: value.strip()
        for key, value in request.query_params.items()
        if key in service.LIST_FIELDS and value.strip()
    }
    items, total = service.list_entries(
        filters=filters, keyword=keyword, status=status, page=page, size=size)
    return PageResult(items=items, total=total, page=page, size=size)


@router.get("/{module}/export")
def export_entries(
    module: str,
    request: Request,
    keyword: str | None = Query(default=None),
    status: str | None = Query(default=None),
) -> StreamingResponse:
    service = require_service(module)
    filters = {
        key: value.strip()
        for key, value in request.query_params.items()
        if key in service.LIST_FIELDS and value.strip()
    }
    items, _ = service.list_entries(
        filters=filters, keyword=keyword, status=status, page=1, size=1_000_000)
    output = io.StringIO()
    output.write("\ufeff")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(["id", *service.LIST_FIELDS, "status"])
    for item in items:
        values = [item.get("id"), *(item.get(field, "") for field in service.LIST_FIELDS),
                  item.get("status", "")]
        writer.writerow([
            "'" + str(value) if str(value or "").startswith(("=", "+", "-", "@")) else value
            for value in values
        ])
    return StreamingResponse(
        iter([output.getvalue()]), media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{module}.csv"'},
    )


@router.get("/{module}/{entry_id}", response_model=dict)
def get_entry(module: str, entry_id: int) -> dict[str, Any]:
    service = require_service(module)
    entry = service.get_entry(entry_id)
    if entry is None:
        raise HTTPException(status_code=404, detail=f"{service.ENTITY} {entry_id} 不存在或已归档")
    return entry


@router.post("/{module}", response_model=ActionResult)
def create_entry(module: str, payload: EntryPayload) -> ActionResult:
    service = require_service(module)
    entry, missing = service.create_entry(payload.values)
    if missing:
        return ActionResult(ok=False, message=f"缺少必填字段：{'、'.join(missing)}")
    return ActionResult(ok=True, message=f"{service.ENTITY}已登记", entry=entry)


@router.post("/{module}/{entry_id}/actions", response_model=ActionResult)
def run_action(module: str, entry_id: int, payload: ActionPayload) -> ActionResult:
    service = require_service(module)
    values = {"remark": payload.remark.strip()} if payload.remark and payload.remark.strip() else {}
    values.update(payload.values)
    entry, message = service.run_action(entry_id, payload.action.strip(), values)
    return ActionResult(ok=entry is not None, message=message, entry=entry)
