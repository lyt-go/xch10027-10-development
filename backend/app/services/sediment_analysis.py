"""沉积物分析领域服务：链接浮游生物、底栖生物和栖息地制图。

复样合批签收能力的领域入口：
- 沉积物记录同时承载“样品管”身份（样品编号/航次编号/样品角色/主样编号）；
- 合批签收、拆管、收样单逻辑在 app.services.receipt.ReceiptService；
- 列表行附带每管的签收状态，供工作台直接展示航次收样进度。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.cross_module import CrossModule
from app.services.receipt import (
    DEFAULT_SPLIT_OWNER,
    ReceiptError,
    receipt_service,
    tube_code,
)
from app.store import store


# 登记时允许的历史/别名键，统一归一到规范字段，方便按场景脚本直接造数。
_FIELD_ALIASES = {
    "sample_code": "样品编号",
    "code": "样品编号",
    "样本编号": "样品编号",
    "样品号": "样品编号",
    "样本号": "样品编号",
    "voyage": "航次编号",
    "voyage_no": "航次编号",
    "航次号": "航次编号",
    "所属航次": "航次编号",
    "sample_role": "样品角色",
    "role": "样品角色",
    "样本类型": "样品角色",
    "样品类型": "样品角色",
    "main_code": "主样编号",
    "parent_main": "主样编号",
    "主样本编号": "主样编号",
    "所属主样": "主样编号",
}


class SedimentAnalysisService(BaseModuleService):
    MODULE = "sediment_analysis"
    ENTITY = "沉积物样品"
    OPERATION_TERM = "开始分析"
    ACTION_HOLD = None
    # 新增的样品管身份字段追加在既有分析字段之后，保持旧清单列序稳定。
    LIST_FIELDS = [
        "采样站点", "采样深度", "粒度组成", "有机碳含量", "重金属指标",
        "分析人", "分析日期", "备注说明",
        "样品编号", "航次编号", "样品角色", "主样编号", "收样状态",
    ]
    REQUIRED_FIELDS = ["采样站点", "采样深度", "粒度组成"]
    STATUS_ORDER = ["待分析", "分析中", "已提交", "已复核"]
    ACTION_RULES = {"开始分析": "分析中", "提交结果": "已提交", "复核通过": "已复核"}
    NEGATIVE_ACTIONS = []

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        normalized = dict(values or {})
        for alias, canonical in _FIELD_ALIASES.items():
            if alias in normalized and not str(normalized.get(canonical) or "").strip():
                normalized[canonical] = normalized[alias]
        return super()._create_entry(normalized)

    def list_entries(self, *, filters=None, keyword=None, status=None, page=1, size=20):
        items, total = super().list_entries(filters=filters, keyword=keyword, status=status, page=page, size=size)
        ledger_lines = receipt_service._latest_line_index(receipt_service._ledger_doc())
        for item in items:
            site = item.get("采样站点", "")
            plankton = CrossModule.plankton_by_station(store, site)
            benthos = CrossModule.benthos_by_station(store, site)
            habitat = CrossModule.habitat_maps(store, site)
            item["_link_plankton"] = len(plankton)
            item["_link_benthos"] = len(benthos)
            item["_link_habitat"] = len(habitat)
            line = ledger_lines.get(int(item.get("id", 0)))
            item["_receipt_status"] = item.get("收样状态") or (line.get("status") if line else "未签收")
            item["_receipt_no"] = (line or {}).get("receipt_no")
            item["_sample_code"] = tube_code(item)
        return items, total

    def run_action(self, entry_id: int, action: str, payload: Any = None):
        # 实验员拆管属于收样域动作，不是分析状态流转；兼容通用动作入口。
        if action == "拆分复样":
            return self._split_replicate_action(entry_id, payload)
        return super().run_action(entry_id, action, payload)

    def _split_replicate_action(self, entry_id: int, payload: Any) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"

        def _pick(*names: str) -> str:
            for name in names:
                value = getattr(payload, name, None) if payload is not None else None
                if value is not None and str(value).strip():
                    return str(value).strip()
            values = getattr(payload, "values", None) or {}
            for name in names:
                if name in values and str(values[name] or "").strip():
                    return str(values[name]).strip()
            return ""

        to_main = _pick("to_main", "target_main", "toMain") or (
            payload.remark.strip() if payload is not None and getattr(payload, "remark", None) else ""
        )
        # 兼容把目标主样写进备注的调用（如“拆回 S22 主样”）：从句子里抽取编号 token。
        if to_main and (any("一" <= ch <= "鿿" for ch in to_main) or " " in to_main):
            import re

            match = re.search(r"[A-Za-z]{1,4}[-_]?\d{1,4}(?:[-_]?R)?|(?<![A-Za-z])R(?![A-Za-z])", to_main)
            if match:
                to_main = match.group(0)
        operator = _pick("operator", "操作人") or DEFAULT_SPLIT_OWNER
        voyage = _pick("voyage") or entry.get("航次编号", "")
        try:
            result = receipt_service.split_tube({
                "voyage": voyage,
                "sample": entry_id,
                "to_main": to_main,
                "operator": operator,
                "remark": getattr(payload, "remark", None) or "",
            })
        except ReceiptError as exc:
            return None, exc.message
        # 拆分事务已提交，回读完整管记录作为动作入口的 entry，保持与通用动作契约一致。
        updated = store.find(self.MODULE, entry_id) or entry
        return updated, result["message"]
