"""复样合批签收 / 航次收样单接口：路由只做参数接转，业务判定全部在 receipt 服务。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import ConfigDict

from app.schemas import (
    ResponsibilityActionRequest,
    ReceiptBatchRequest,
    SplitSampleRequest,
    VoyageCompleteRequest,
)
from app.services import service_for
from app.services.receipt import ReceiptError, receipt_service
from app.store import store

router = APIRouter(prefix="/api", tags=["复样合批签收"])


class _ExtraAllow(ReceiptBatchRequest):
    model_config = ConfigDict(extra="allow")


class _SplitExtraAllow(SplitSampleRequest):
    model_config = ConfigDict(extra="allow")


def _error(exc: ReceiptError) -> dict[str, Any]:
    return {"ok": False, "message": exc.message, "details": exc.details}


# ---------------------------------------------------------------- 航次收样单
@router.get("/receipts/sheet/{voyage_no}")
def receipt_sheet_by_path(voyage_no: str) -> dict[str, Any]:
    try:
        return {"ok": True, "sheet": receipt_service.sheet(voyage_no)}
    except ReceiptError as exc:
        return _error(exc)


@router.get("/receipts/sheet")
def receipt_sheet(voyage: str | None = None, voyage_no: str | None = None) -> dict[str, Any]:
    voyage_ref = voyage or voyage_no or ""
    if not voyage_ref:
        return {"ok": False, "message": "缺少查询参数 voyage（航次编号）"}
    try:
        return {"ok": True, "sheet": receipt_service.sheet(voyage_ref)}
    except ReceiptError as exc:
        return _error(exc)


# ---------------------------------------------------------------- 合批签收
@router.post("/receipts/batch")
def batch_receipt(payload: _ExtraAllow) -> dict[str, Any]:
    try:
        return receipt_service.submit_batch(payload.model_dump())
    except ReceiptError as exc:
        return _error(exc)


# 语义别名路径，便于不同调用方按业务术语命中。
@router.post("/receipts/batch-receipt")
def batch_receipt_alias(payload: _ExtraAllow) -> dict[str, Any]:
    return batch_receipt(payload)


@router.post("/sediment_analysis/batch-receipt")
def sediment_batch_receipt(payload: _ExtraAllow) -> dict[str, Any]:
    return batch_receipt(payload)


@router.post("/sediment_analysis/receipt-batch")
def sediment_receipt_batch(payload: _ExtraAllow) -> dict[str, Any]:
    return batch_receipt(payload)


# ---------------------------------------------------------------- 拆管
@router.post("/receipts/split")
def split_replicate(payload: _SplitExtraAllow) -> dict[str, Any]:
    try:
        return receipt_service.split_tube(payload.model_dump())
    except ReceiptError as exc:
        return _error(exc)


@router.post("/sediment_analysis/split-replicate")
def sediment_split_replicate(payload: _SplitExtraAllow) -> dict[str, Any]:
    return split_replicate(payload)


# ---------------------------------------------------------------- 台账查询
@router.get("/receipts/batches")
def list_receipt_batches(voyage: str | None = None) -> dict[str, Any]:
    return {"ok": True, "items": receipt_service.list_batches(voyage)}


@router.get("/receipts/responsibilities")
def list_responsibilities(voyage: str | None = None, open: bool = False) -> dict[str, Any]:
    return {"ok": True, "items": receipt_service.list_responsibilities(voyage, open_only=open)}


# ---------------------------------------------------------------- 责任继续处理
@router.post("/receipts/responsibilities/{responsibility_id}/continue")
def continue_responsibility(responsibility_id: int, payload: ResponsibilityActionRequest) -> dict[str, Any]:
    try:
        return receipt_service.continue_responsibility(responsibility_id, payload.model_dump())
    except ReceiptError as exc:
        return _error(exc)


@router.post("/receipts/responsibilities/{responsibility_id}/resolve")
def resolve_responsibility(responsibility_id: int, payload: ResponsibilityActionRequest) -> dict[str, Any]:
    return continue_responsibility(responsibility_id, payload)


# ---------------------------------------------------------------- 航次完成核对
@router.post("/receipts/voyage/{voyage_ref}/complete")
def complete_voyage_with_receipt(voyage_ref: str, payload: VoyageCompleteRequest | None = None) -> dict[str, Any]:
    voyage = next(
        (
            r for r in store.rows("research_voyage")
            if str(r.get("航次编号", "")) == voyage_ref or str(r.get("id")) == voyage_ref
        ),
        None,
    )
    if voyage is None:
        return {"ok": False, "message": f"未找到航次档案：{voyage_ref}"}
    service = service_for("research_voyage")
    body = payload or VoyageCompleteRequest()
    entry, message = service.complete_voyage_with_receipt(int(voyage["id"]), body)
    if entry is None:
        return {"ok": False, "message": message}
    return {
        "ok": True,
        "message": message,
        "entry": entry,
        "sheet": entry.get("_receipt_sheet"),
        "responsibilities": entry.get("_receipt_responsibilities", []),
    }


@router.post("/research_voyage/{voyage_ref}/complete-receipt")
def complete_research_voyage(voyage_ref: str, payload: VoyageCompleteRequest | None = None) -> dict[str, Any]:
    return complete_voyage_with_receipt(voyage_ref, payload)
