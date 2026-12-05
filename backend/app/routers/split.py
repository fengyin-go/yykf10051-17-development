"""芯样批量分样路由：报送/重提批次、交接回执、实验室接收、延后补采与长度更正。

路由前缀 /api/core，与通用资源路由 /api/{module} 不冲突：
本文件的路径段数与字面量（split、measure、actions）都不会被通用路由命中。
业务判断全部在 app.services.split.CoreSplitService。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body
from pydantic import BaseModel, Field

from app.services.split import split_service

router = APIRouter(prefix="/api/core", tags=["芯样批量分样"])


class SplitLineIn(BaseModel):
    芯样编号: str
    用途: str
    需求长度: float | str | None = None
    安排长度: float | str | None = None
    实测长度: float | str | None = None
    设计长度: float | str | None = None


class SplitSubmitIn(BaseModel):
    批次号: str | None = None
    提交人: str | None = None
    试验室编号: str | None = None
    备注: str | None = None
    items: list[SplitLineIn] = Field(default_factory=list)


class HandoverIn(BaseModel):
    长度: float | str | None = None
    交接人: str | None = None
    备注: str | None = None
    策略: str = "reject"


class ReceiveIn(BaseModel):
    实收长度: float | str | None = None
    接收人: str | None = None
    接收编号: str | None = None
    备注: str | None = None


class DeferIn(BaseModel):
    补采长度: float | str | None = None
    原因: str | None = None
    备注: str | None = None


class MeasureIn(BaseModel):
    芯样编号: str
    实测长度: float | str
    设计长度: float | str | None = None
    备注: str | None = None


@router.get("/split/overview")
def split_overview() -> dict[str, Any]:
    """分样工作台总览：批次、子样台账、按芯样的长度核对与汇总。"""
    return split_service.overview()


@router.get("/split/batches")
def list_split_batches() -> dict[str, Any]:
    return {"ok": True, "items": split_service.list_batches()}


@router.get("/split/batches/{ref}")
def get_split_batch(ref: str) -> dict[str, Any]:
    batch = split_service.get_batch(ref)
    if batch is None:
        return {"ok": False, "message": f"分样批次 {ref} 不存在"}
    return {"ok": True, "batch": batch}


@router.get("/split/subsamples")
def list_split_subsamples(
    batch: str | None = None,
    core: str | None = None,
    state: str | None = None,
) -> dict[str, Any]:
    items = split_service.list_subsamples(batch_no=batch, core_no=core, state=state)
    return {"ok": True, "items": items, "total": len(items)}


@router.post("/split/submit")
def submit_split(payload: SplitSubmitIn) -> dict[str, Any]:
    """报送同一转运批次的逐根分样安排；同批次号重复提交按身份键幂等核对。"""
    return split_service.submit_batch(payload.model_dump())


@router.post("/split/subsamples/{sub_id}/handover")
def form_handover(sub_id: int, payload: HandoverIn | None = Body(default=None)) -> dict[str, Any]:
    """形成分样交接回执（在芯样实测长度内核验并占用长度）。"""
    body = payload or HandoverIn()
    return split_service.form_handover(
        sub_id,
        length=body.长度,
        handler=body.交接人,
        remark=body.备注,
        strategy=body.策略 or "reject",
    )


@router.post("/split/subsamples/{sub_id}/receive")
def confirm_receipt(sub_id: int, payload: ReceiveIn | None = Body(default=None)) -> dict[str, Any]:
    """实验室按交接回执确认收到的每个子样，登记实收长度与接收编号。"""
    body = payload or ReceiveIn()
    return split_service.confirm_receipt(
        sub_id,
        received=body.实收长度,
        receiver=body.接收人,
        receipt_no=body.接收编号,
        remark=body.备注,
    )


@router.post("/split/subsamples/{sub_id}/defer")
def defer_subsample(sub_id: int, payload: DeferIn | None = Body(default=None)) -> dict[str, Any]:
    """容量不足时延后该用途，并登记待补采数量依据。"""
    body = payload or DeferIn()
    return split_service.defer_subsample(
        sub_id,
        shortfall=body.补采长度,
        reason=body.原因 or body.备注,
        operator=None,
    )


@router.post("/measure")
def correct_core_measure(payload: MeasureIn) -> dict[str, Any]:
    """更正芯样实测可用长度（如 C12 实测由 100 更正为 90mm）。"""
    return split_service.correct_core_length(
        payload.芯样编号,
        payload.实测长度,
        design=payload.设计长度,
        remark=payload.备注,
    )
