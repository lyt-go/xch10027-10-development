"""通用接口契约；模块字段由领域服务持有，不再为每个模块复制一份模型类。"""
from __future__ import annotations

from typing import Any, Generic, TypeVar

from pydantic import BaseModel, Field

T = TypeVar("T")


class PageResult(BaseModel, Generic[T]):
    items: list[T]
    total: int
    page: int = 1
    size: int = 20


class ActionResult(BaseModel):
    ok: bool
    message: str
    entry: dict[str, Any] | None = None


class EntryPayload(BaseModel):
    values: dict[str, Any] = Field(default_factory=dict)
    remark: str | None = None


class ActionPayload(BaseModel):
    action: str
    remark: str | None = None
    # 复样合批签收 / 拆分复样等动作通过通用动作入口携带的上下文。
    operator: str | None = None
    voyage: str | None = None
    values: dict[str, Any] | None = None


class ReceiptBatchRequest(BaseModel):
    """复样合批签收申请：可给显式分组，也可只给实际管号由台账按归属分组。"""

    voyage: str | None = None
    voyage_no: str | None = None
    航次编号: str | None = None
    batch_no: str | None = None
    idempotency_key: str | None = None
    operator: str | None = None
    操作人: str | None = None
    remark: str | None = None
    # 扁平管引用：id、样品编号或 {id/code/样品编号/...} 均可。
    samples: list[Any] = Field(default_factory=list)
    sample_ids: list[Any] = Field(default_factory=list)
    tube_ids: list[Any] = Field(default_factory=list)
    tubes: list[Any] = Field(default_factory=list)
    codes: list[Any] = Field(default_factory=list)
    items: list[Any] = Field(default_factory=list)
    # 显式分组：[{"main": "S20", "replicates": ["S20-R"]}]
    groups: list[dict[str, Any]] = Field(default_factory=list)
    分组: list[dict[str, Any]] = Field(default_factory=list)
    all_voyage: bool = False


class SplitSampleRequest(BaseModel):
    """岸上实验员拆分错挂复样：把 R 管从错挂主样拆回真正的主样。"""

    voyage: str | None = None
    voyage_no: str | None = None
    sample: Any = None
    sample_id: int | None = None
    code: str | None = None
    from_main: str | None = None
    to_main: Any = None
    target_main: str | None = None
    operator: str | None = None
    操作人: str | None = None
    remark: str | None = None


class ResponsibilityActionRequest(BaseModel):
    """收样责任继续处理：拆分澄清后核对并补签收。"""

    operator: str | None = None
    note: str | None = None
    confirm: bool = True


class VoyageCompleteRequest(BaseModel):
    """航次详情页发出的完成请求：先核对航次收样单，再移交未清责任。"""

    operator: str | None = None
    操作人: str | None = None
    remark: str | None = None
