"""调查航次领域服务：链接各调查模块和协作单位，并负责航次收样单核对与结航移交。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.cross_module import CrossModule
from app.services.receipt import receipt_service
from app.store import store


class ResearchVoyageService(BaseModuleService):
    MODULE = "research_voyage"
    ENTITY = "航次档案"
    OPERATION_TERM = "确认出航"
    ACTION_HOLD = None
    LIST_FIELDS = ["航次编号", "调查海域", "起止日期", "调查目标", "参与人员", "船舶名称", "航次状态", "备注说明"]
    REQUIRED_FIELDS = ["航次编号", "调查海域", "起止日期"]
    STATUS_ORDER = ["策划中", "已确认", "执行中", "已完成"]
    ACTION_RULES = {"确认出航": "已确认", "开始执行": "执行中", "完成航次": "已完成"}
    NEGATIVE_ACTIONS = []

    def list_entries(self, *, filters=None, keyword=None, status=None, page=1, size=20):
        items, total = super().list_entries(filters=filters, keyword=keyword, status=status, page=page, size=size)
        for item in items:
            area = item.get("调查海域", "")
            voyage = item.get("航次编号", "")
            plankton = [r for r in store.rows("plankton_survey") if voyage in r.get("备注说明", "")]
            benthos = [r for r in store.rows("benthos_survey") if voyage in r.get("备注说明", "")]
            sediment = [r for r in store.rows("sediment_analysis") if voyage in r.get("备注说明", "")]
            cooperation = store.rows("cooperation_unit")
            item["_link_plankton"] = len(plankton)
            item["_link_benthos"] = len(benthos)
            item["_link_sediment"] = len(sediment)
            item["_link_cooperation"] = len(cooperation)
            # 航次收样单口径：独立收样组（主样+认可复样计 1）与未清责任数。
            try:
                sheet = receipt_service.sheet(voyage) if voyage else None
            except Exception:  # 收样台账异常不应阻断航次列表
                sheet = None
            if sheet:
                item["_receipt_tubes"] = sheet["summary"]["tube_count"]
                item["_receipt_signed"] = sheet["summary"]["signed_tube_count"]
                item["_receipt_groups"] = sheet["summary"]["independent_receipt_count"]
                item["_receipt_accepted_groups"] = sheet["summary"]["accepted_group_count"]
                item["_receipt_open_responsibilities"] = sheet["summary"]["open_responsibility_count"]
        return items, total

    def run_action(self, entry_id: int, action: str, payload: Any = None):
        # 航次详情页发出“完成航次”请求时，先用航次收样单核对实际接受的样品，
        # 再为拆分未清楚的管登记可继续处理的收样责任，最后流转航次状态。
        if action == "完成航次":
            return self.complete_voyage_with_receipt(entry_id, payload)
        return super().run_action(entry_id, action, payload)

    def complete_voyage_with_receipt(
        self,
        entry_id: int,
        payload: Any = None,
    ) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        voyage_no = str(entry.get("航次编号", "")).strip()

        operator = ""
        if payload is not None:
            operator = str(
                getattr(payload, "operator", None)
                or getattr(payload, "操作人", None)
                or (payload.get("operator") if isinstance(payload, dict) else "")
                or ""
            ).strip()

        reconciliation = receipt_service.reconcile_completion(voyage_no, operator)
        entry, message = super().run_action(entry_id, "完成航次", payload)
        if entry is not None:
            sheet = reconciliation["sheet"]
            entry["_receipt_sheet"] = sheet
            entry["_receipt_responsibilities"] = reconciliation["responsibilities"]
            entry["_receipt_handover"] = reconciliation["message"]
            open_resps = reconciliation["responsibilities"]
            if open_resps:
                owners = "、".join(sorted({r.get("owner", "岸上实验员") for r in open_resps}))
                message = (
                    f"航次「{voyage_no}」已完成；收样单核对 {sheet['summary']['signed_tube_count']}/"
                    f"{sheet['summary']['tube_count']} 管已签收，折合 "
                    f"{sheet['summary']['accepted_group_count']}/{sheet['summary']['group_count']} 个独立收样组交接；"
                    f"{len(open_resps)} 组拆分未清的管已留收样责任，由 {owners} 结航后继续处理。"
                )
            else:
                message = f"航次「{voyage_no}」已完成；{reconciliation['message']}"
        return entry, message

    def _on_status_change(self, entry_id: int, action: str, target: str) -> None:
        if target == "执行中":
            entry = store.find(self.MODULE, entry_id)
            if entry:
                voyage = entry.get("航次编号", "")
                for r in store.rows("cooperation_unit"):
                    if r.get("status") == "待确认" and voyage in r.get("协作内容", ""):
                        r["status"] = "已确认"
                        r["pending"] = False
