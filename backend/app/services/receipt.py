"""复样合批签收与航次收样单领域服务。

业务规则（沉积物复样合批签收）：

1. 同一航次的一份主样与其认可的一份复样组成一个“收样组”，在航次独立收样数中
   只计 1 个单位；但航次收样单逐管列示主样/复样两管的签收状态与去向。
2. 主样与复样必须属于同一航次；不能为凑齐某个同号主样而把上一航次的同号管
   领进本航次分组。
3. 合批签收按“管”生成签收行；已签收的管幂等，重发同一申请不会生成第二次签收。
4. 分组拆分未澄清的管不强行签收，进入冲突与收样责任台账；航次完成请求凭收样单
   核对实际接受样品，并为未清管留下有责任人、可继续处理的收样责任。

所有写操作都走 store 的事务；合批流程在一个事务内同时更新沉积物管记录与收样台账，
并发请求由 SQLite 写锁串行化，保证“拆分”与“合批签收”同时发出时账目一致。
"""
from __future__ import annotations

import hashlib
import re
from datetime import datetime
from typing import Any

from app.store import store


class ReceiptError(Exception):
    """业务校验失败：路由层按统一 {ok:false, message} 约定返回。"""

    def __init__(self, message: str, *, details: dict[str, Any] | None = None):
        super().__init__(message)
        self.message = message
        self.details = details or {}


CODE_KEYS = (
    "样品编号", "样本编号", "样品号", "样本号", "样品编码", "样本编码",
    "管号", "sample_code", "code",
)
VOYAGE_KEYS = (
    "航次编号", "航次号", "所属航次", "航次", "voyage_no", "voyage",
)
ROLE_KEYS = (
    "样品角色", "样本角色", "样品类型", "样本类型", "管型", "角色", "role",
)
MAIN_KEYS = (
    "主样编号", "主样本编号", "所属主样", "主样号", "主样",
    "parent_main", "main_code", "parent",
)
OPERATOR_KEYS = ("操作人", "经办人", "拆分人", "收样人", "责任人", "实验员", "operator")

DEFAULT_SPLIT_OWNER = "岸上实验员（收样拆分经办人）"
MAIN_DESTINATION = "沉积物主分析线（粒度/组分/有机碳/重金属）"
REPLICATE_DESTINATION = "复样留存与平行复核线"

_VOYAGE_TOKEN_RE = re.compile(r"voy[_\-]?[A-Za-z0-9]+", re.IGNORECASE)
_TRAILING_R_RE = re.compile(r"^(.*?)[-_]?R$", re.IGNORECASE)


def now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _text(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def first_field(row: dict[str, Any], keys: tuple[str, ...]) -> str:
    for key in keys:
        value = row.get(key)
        if value is not None and str(value).strip():
            return str(value).strip()
    return ""


def tube_code(row: dict[str, Any]) -> str:
    return first_field(row, CODE_KEYS)


def tube_voyage(row: dict[str, Any]) -> str:
    explicit = first_field(row, VOYAGE_KEYS)
    if explicit:
        return explicit
    # 兼容把航次写进备注等自由文本的既有约定（如“voy_v15 四管材料”）。
    for value in row.values():
        if isinstance(value, str):
            match = _VOYAGE_TOKEN_RE.search(value)
            if match:
                return match.group(0)
    return ""


def _voyage_token_pattern(voyage: str) -> re.Pattern[str]:
    # 航次号按编号 token 边界匹配：voy_v15 不得命中 voy_v15-race / voy_v150。
    return re.compile(r"(?<![A-Za-z0-9_\-])" + re.escape(voyage) + r"(?![A-Za-z0-9_\-])")


def voyage_matches(row: dict[str, Any], voyage: str) -> bool:
    voyage = _text(voyage)
    if not voyage:
        return False
    pattern = _voyage_token_pattern(voyage)
    # 显式航次字段具有权威性：登记了航次编号的管只按该字段判同域，
    # 不受备注里提到其他航次号的干扰（如跨航次干扰管的说明文字）。
    explicit = first_field(row, VOYAGE_KEYS)
    if explicit:
        return explicit == voyage or bool(pattern.search(explicit))
    # 未登记航次字段时，兼容把航次写进备注等自由文本的既有约定，按 token 边界核对。
    return any(
        isinstance(value, str) and pattern.search(value)
        for value in row.values()
    )


def role_kind(row: dict[str, Any]) -> str:
    """归一化为“主样”或“复样”。"""
    raw = first_field(row, ROLE_KEYS)
    if raw:
        if "复" in raw or "平行" in raw or raw.strip().upper() in {"R", "REP", "REPLICATE", "DUPLICATE"}:
            return "复样"
        if "主" in raw or raw.strip().upper() in {"M", "MAIN", "PRIMARY"}:
            return "主样"
    code = tube_code(row)
    if code.upper() == "R" or "复" in code or _TRAILING_R_RE.match(code):
        return "复样"
    return "主样"


def tube_main_code(row: dict[str, Any]) -> str:
    """复样当前挂靠的主样编号：显式字段优先，否则按编号后缀推断。"""
    explicit = first_field(row, MAIN_KEYS)
    if explicit:
        return explicit
    code = tube_code(row)
    if role_kind(row) == "复样" and code and code.upper() != "R":
        match = _TRAILING_R_RE.match(code)
        if match and match.group(1):
            return match.group(1)
    return code if role_kind(row) == "主样" else ""


def destination_for(role: str) -> str:
    return MAIN_DESTINATION if role == "主样" else REPLICATE_DESTINATION


def canonical_ref(ref: Any) -> Any:
    if isinstance(ref, dict):
        return {
            k: canonical_ref(v)
            for k, v in ref.items()
            if k in ("id", "sample_id", "code", "样品编号", "航次编号", "样品角色", "主样编号")
        }
    if isinstance(ref, list):
        return [canonical_ref(v) for v in ref]
    return ref


class ReceiptService:
    LEDGER_MODULE = "sample_receipt"
    SEDIMENT_MODULE = "sediment_analysis"

    # ------------------------------------------------------------------ ledger
    def _ledger_doc(self, ledger_rows: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        if ledger_rows is None:
            ledger_rows = store.rows(self.LEDGER_MODULE)
        for row in ledger_rows:
            if row.get("kind") == "receipt_ledger":
                return row
        if ledger_rows:
            return ledger_rows[0]
        # 理论上 seed 已建账，这里兜底，保证直接调用也可用。
        doc = {
            "id": 1, "kind": "receipt_ledger", "status": "active",
            "batches": [], "responsibilities": [], "voyage_checks": [], "events": [],
            "counters": {"batch": 0, "responsibility": 0, "receipt_line": 0},
        }
        ledger_rows.append(doc)
        return doc

    # ------------------------------------------------------------- tube resolve
    def _find_by_id(self, rows: list[dict[str, Any]], tube_id: int) -> dict[str, Any] | None:
        return next((r for r in rows if int(r.get("id", 0)) == tube_id), None)

    def _code_candidates(self, rows: list[dict[str, Any]], code: str) -> list[dict[str, Any]]:
        code = code.strip()
        exact, folded = [], []
        for row in rows:
            rc = tube_code(row)
            if not rc:
                continue
            if rc == code:
                exact.append(row)
            elif rc.casefold() == code.casefold():
                folded.append(row)
        return exact or folded

    def resolve_tube(
        self,
        ref: Any,
        rows: list[dict[str, Any]],
        voyage: str | None = None,
        *,
        what: str = "样品管",
    ) -> dict[str, Any]:
        """把 id / 编号 / 字典引用解析为沉积物管记录，并强制航次同域。"""
        if ref is None or ref == "":
            raise ReceiptError(f"合批申请缺少{what}引用")
        if isinstance(ref, dict):
            if ref.get("id") is not None or ref.get("sample_id") is not None or ref.get("sampleId") is not None:
                raw_id = ref.get("id") or ref.get("sample_id") or ref.get("sampleId")
                try:
                    row = self._find_by_id(rows, int(raw_id))
                except (TypeError, ValueError):
                    row = None
                if row is None:
                    raise ReceiptError(f"{what}不存在：id={raw_id}")
                self._assert_same_voyage(row, voyage, ref)
                return row
            for key in CODE_KEYS:
                if ref.get(key):
                    return self.resolve_tube(ref[key], rows, voyage, what=what)
            raise ReceiptError(f"无法识别的{what}引用：{ref}")

        if isinstance(ref, int) or (isinstance(ref, str) and ref.strip().isdigit()):
            row = self._find_by_id(rows, int(str(ref).strip()))
            if row is None:
                raise ReceiptError(f"{what}不存在：id={ref}")
            self._assert_same_voyage(row, voyage, ref)
            return row

        text = str(ref).strip()
        candidates = self._code_candidates(rows, text)
        if voyage:
            scoped = [r for r in candidates if voyage_matches(r, voyage)]
            if scoped:
                if len(scoped) > 1:
                    codes = [tube_code(r) for r in scoped]
                    raise ReceiptError(
                        f"样品编号 {text} 在航次 {voyage} 下存在多管（{codes}），请用管 id 指定"
                    )
                return scoped[0]
            other_voyages = sorted({tube_voyage(r) for r in candidates if tube_voyage(r)})
            if candidates:
                raise ReceiptError(
                    f"样品编号 {text} 属于航次 {'、'.join(other_voyages) or '未知航次'}，"
                    f"不能并入航次 {voyage} 的收样分组：主样与复样必须在同一航次，"
                    f"不得把上一航次同号管领进来"
                )
        if len(candidates) == 1:
            return candidates[0]
        if len(candidates) > 1 and not voyage:
            raise ReceiptError(f"样品编号 {text} 在多个航次出现，请指定航次后再签收")
        # 宽松匹配：任意字段包含该引用（例如把站点/备注当管号传入时）。
        fuzzy = [
            r for r in rows
            if any(text in str(v) for v in r.values() if isinstance(v, (str, int)))
        ]
        if len(fuzzy) == 1:
            self._assert_same_voyage(fuzzy[0], voyage, text)
            return fuzzy[0]
        if fuzzy:
            codes = [f"{tube_code(r) or r.get('id')}({tube_voyage(r) or '未知航次'})" for r in fuzzy]
            raise ReceiptError(f"{what}引用 {text} 匹配到多管：{'、'.join(codes)}，请用样品编号或 id 精确指定")
        raise ReceiptError(f"{what}不存在：{text}（航次 {voyage or '未指定'}）")

    def _assert_same_voyage(self, row: dict[str, Any], voyage: str | None, ref: Any) -> None:
        if not voyage:
            return
        if not voyage_matches(row, voyage):
            actual = tube_voyage(row) or "未知航次"
            code = tube_code(row) or row.get("id")
            raise ReceiptError(
                f"管 {code} 属于航次 {actual}，与本次合批航次 {voyage} 不一致；"
                f"主样和复份须在同一航次，不能跨航次领取同号管"
            )

    # ------------------------------------------------------------- read model
    def _all_batches(self, ledger: dict[str, Any], voyage: str | None = None) -> list[dict[str, Any]]:
        batches = ledger.get("batches", [])
        if voyage:
            return [b for b in batches if b.get("voyage") == voyage]
        return list(batches)

    def _latest_line_index(self, ledger: dict[str, Any]) -> dict[int, dict[str, Any]]:
        """sample_id -> 最近一条签收行（含暂缓/已签收等最终状态）。"""
        index: dict[int, dict[str, Any]] = {}
        for batch in ledger.get("batches", []):
            for line in batch.get("lines", []):
                sid = line.get("sample_id")
                if sid is not None:
                    index[int(sid)] = line
        return index

    def _signed_index(self, ledger: dict[str, Any]) -> dict[int, dict[str, Any]]:
        index: dict[int, dict[str, Any]] = {}
        for batch in ledger.get("batches", []):
            for line in batch.get("lines", []):
                if line.get("status") == "已签收":
                    index[int(line["sample_id"])] = line
        return index

    def sheet(self, voyage: str) -> dict[str, Any]:
        """航次收样单：逐管去向 + 收样组（主样+认可复样计 1）+ 责任台账。"""
        voyage = _text(voyage)
        rows = store.rows(self.SEDIMENT_MODULE)
        ledger = self._ledger_doc()
        latest_lines = self._latest_line_index(ledger)
        signed_lines = self._signed_index(ledger)

        voyage_record = next(
            (
                r for r in store.rows("research_voyage")
                if str(r.get("航次编号", "")) == voyage or str(r.get("id")) == voyage
            ),
            None,
        )

        voyage_tubes = [r for r in rows if voyage_matches(r, voyage)]

        def tube_view(row: dict[str, Any]) -> dict[str, Any]:
            code = tube_code(row) or f"管#{row.get('id')}"
            role = role_kind(row)
            main_code = tube_main_code(row)
            latest = latest_lines.get(int(row["id"]))
            signed = signed_lines.get(int(row["id"]))
            if signed is not None:
                receipt_status = "已签收"
                receipt_no = signed.get("receipt_no")
                signed_at = signed.get("signed_at")
                sign_operator = signed.get("operator")
            elif latest is not None and latest.get("status") == "冲突暂缓":
                receipt_status = "分组冲突暂缓"
                receipt_no = None
                signed_at = None
                sign_operator = latest.get("operator")
            elif latest is not None:
                receipt_status = latest.get("status", "待签收")
                receipt_no = latest.get("receipt_no")
                signed_at = latest.get("signed_at")
                sign_operator = latest.get("operator")
            else:
                receipt_status = "待签收"
                receipt_no = None
                signed_at = None
                sign_operator = None
            history = row.get("split_history") or []
            last_split = history[-1] if history else None
            return {
                "id": row.get("id"),
                "sample_code": code,
                "样品编号": tube_code(row),
                "voyage": tube_voyage(row) or voyage,
                "role": role,
                "样品角色": first_field(row, ROLE_KEYS) or role,
                "main_code": main_code or (code if role == "主样" else ""),
                "current_parent_code": tube_main_code(row),
                "receipt_status": receipt_status,
                "receipt_no": receipt_no,
                "signed_at": signed_at,
                "sign_operator": sign_operator,
                "destination": destination_for(role),
                "split_operator": (last_split or {}).get("operator", ""),
                "split_history": history,
                "station": row.get("采样站点", ""),
                "depth": row.get("采样深度", ""),
                "remark": row.get("备注说明", ""),
            }

        views = {int(r["id"]): tube_view(r) for r in voyage_tubes}

        # 组结构：优先沿用最近一次合批申请声明的分组（收样单口径），
        # 再把尚未进入任何申请的航次管按台账归属补成组，保证单实相符。
        groups: list[dict[str, Any]] = []
        covered_ids: set[int] = set()
        batches = self._all_batches(ledger, voyage)
        latest_batch = batches[-1] if batches else None

        if latest_batch is not None:
            for g in latest_batch.get("groups", []):
                member_ids = [g.get("main_id")] + list(g.get("replicate_ids", []))
                member_ids = [mid for mid in member_ids if mid is not None]
                members = [views[int(mid)] for mid in member_ids if int(mid) in views]
                covered_ids.update(int(mid) for mid in member_ids if int(mid) in views)
                groups.append(self._build_group(
                    voyage, g.get("main_code", ""), members, latest_batch,
                    conflict_info=next(
                        (c for c in latest_batch.get("conflicts", [])
                         if c.get("group_key") == f"{voyage}/{g.get('main_code', '')}"),
                        None,
                    ),
                ))

        # 未被最近申请覆盖的航次管：按当前台账归属分组。
        leftover = [v for tid, v in views.items() if tid not in covered_ids]
        registry_groups: dict[str, list[dict[str, Any]]] = {}
        for view in leftover:
            key_main = view["main_code"] or view["sample_code"]
            if view["role"] == "复样" and view["current_parent_code"]:
                key_main = view["current_parent_code"]
            registry_groups.setdefault(key_main, []).append(view)
        for main_code, members in registry_groups.items():
            main_view = next((m for m in members if m["role"] == "主样" and m["sample_code"] == main_code), None)
            if main_view is None:
                # 挂靠主样不在本批管内：补一个主样占位视图（若主样在航次管中会被上面覆盖）。
                main_row = next(
                    (r for r in voyage_tubes if tube_code(r) == main_code and role_kind(r) == "主样"),
                    None,
                )
                if main_row is not None:
                    main_view = views[int(main_row["id"])]
                    members = [main_view, *[m for m in members if m is not main_view]]
            groups.append(self._build_group(voyage, main_code, members, latest_batch, conflict_info=None))

        # 去重（同一 group_key 可能由申请组与登记组重复产生），保留信息更全的前者。
        deduped: dict[str, dict[str, Any]] = {}
        for group in groups:
            key = group["group_key"]
            if key not in deduped or len(group["tubes"]) > len(deduped[key]["tubes"]):
                deduped[key] = group
        groups = sorted(deduped.values(), key=lambda g: g["main_code"])

        responsibilities = [
            dict(r) for r in ledger.get("responsibilities", [])
            if r.get("voyage") == voyage and r.get("status") != "已处理"
        ]

        tube_count = len(views)
        signed_count = sum(1 for v in views.values() if v["receipt_status"] == "已签收")
        conflict_tube_count = sum(
            1 for v in views.values() if v["receipt_status"] == "分组冲突暂缓"
        )
        accepted_groups = sum(1 for g in groups if g["group_status"] == "已交接")
        conflict_groups = sum(1 for g in groups if g["group_status"] == "分组冲突待澄清")
        summary = {
            "tube_count": tube_count,
            "signed_tube_count": signed_count,
            "pending_tube_count": tube_count - signed_count,
            "conflict_tube_count": conflict_tube_count,
            "group_count": len(groups),
            "independent_receipt_count": len(groups),  # 主样+认可复样一组只计 1
            "accepted_group_count": accepted_groups,
            "accepted_independent_count": accepted_groups,
            "conflict_group_count": conflict_groups,
            "open_responsibility_count": len(responsibilities),
        }
        if summary["pending_tube_count"] == 0 and tube_count:
            handover = f"航次 {voyage} 收样单核对无误：{tube_count} 管全部签收，折合 {len(groups)} 个独立收样组（主样与认可复样每组计 1）。"
        elif responsibilities:
            owners = "、".join(sorted({r.get("owner", DEFAULT_SPLIT_OWNER) for r in responsibilities}))
            handover = (
                f"航次 {voyage} 收样单核对：实际到样 {tube_count} 管，已签收 {signed_count} 管、"
                f"折合 {accepted_groups}/{len(groups)} 个独立收样组完成交接；"
                f"另有 {tube_count - signed_count} 管分组拆分未清，已留收样责任由 {owners} 继续处理。"
            )
        else:
            handover = (
                f"航次 {voyage} 收样单核对：实际到样 {tube_count} 管，已签收 {signed_count} 管，"
                f"{tube_count - signed_count} 管待签收，暂未登记明确责任人。"
            )

        return {
            "voyage": voyage,
            "voyage_record": voyage_record,
            "generated_at": now_text(),
            "tubes": [views[int(r["id"])] for r in voyage_tubes],
            "groups": groups,
            "summary": summary,
            "responsibilities": responsibilities,
            "handover": handover,
        }

    def _build_group(
        self,
        voyage: str,
        main_code: str,
        members: list[dict[str, Any]],
        batch: dict[str, Any] | None,
        *,
        conflict_info: dict[str, Any] | None,
    ) -> dict[str, Any]:
        main_view = next((m for m in members if m["role"] == "主样"), members[0] if members else None)
        reps = [m for m in members if m is not main_view]
        signed = sum(1 for m in members if m["receipt_status"] == "已签收")
        deferred = [m for m in members if m["receipt_status"] == "分组冲突暂缓"]
        live_mismatch = any(
            m.get("current_parent_code") and main_code and m["current_parent_code"] != main_code
            for m in reps
        )
        # 状态以“当前签收结果 + 当前归属”为准；批次里的 conflict 只是历史冲突记录，
        # 责任单续办补签后组应转为已交接。
        if deferred or live_mismatch:
            status = "分组冲突待澄清"
        elif members and signed == len(members):
            status = "已交接"
        elif signed:
            status = "部分签收"
        else:
            status = "待签收"
        receipt_nos = sorted({m["receipt_no"] for m in members if m.get("receipt_no")})
        return {
            "group_key": f"{voyage}/{main_code}",
            "voyage": voyage,
            "main_code": main_code,
            "main_tube": main_view,
            "replicate_tubes": reps,
            "tubes": members,
            "tube_count": len(members),
            "independent_units": 1,
            "signed_tube_count": signed,
            "group_status": status,
            "live_parent_consistent": not live_mismatch,
            "receipt_nos": receipt_nos,
            "declared_in_batch_id": batch.get("id") if batch else None,
            "conflict": conflict_info,
            "destinations": [
                {"sample_code": m["sample_code"], "role": m["role"], "destination": m["destination"]}
                for m in members
            ],
        }

    # ------------------------------------------------------------- batch submit
    def submit_batch(self, payload: dict[str, Any]) -> dict[str, Any]:
        voyage = _text(payload.get("voyage") or payload.get("voyage_no") or payload.get("航次编号"))
        if not voyage:
            raise ReceiptError("缺少航次编号：复样合批签收必须指定航次（voyage）")
        operator = _text(payload.get("operator") or payload.get("操作人"))
        remark = _text(payload.get("remark"))
        idem = _text(
            payload.get("idempotency_key")
            or payload.get("idempotencyKey")
            or payload.get("batch_no")
            or payload.get("batchNo")
        )

        flat_refs: list[Any] = []
        for key in ("samples", "sample_ids", "tube_ids", "tubes", "codes", "items"):
            value = payload.get(key)
            if isinstance(value, list):
                flat_refs.extend(value)
        raw_groups = payload.get("groups") if isinstance(payload.get("groups"), list) else []
        if not raw_groups and isinstance(payload.get("分组"), list):
            raw_groups = payload["分组"]
        all_voyage = bool(payload.get("all_voyage"))

        fingerprint_source = {
            "voyage": voyage,
            "all_voyage": all_voyage,
            "refs": [canonical_ref(r) for r in flat_refs],
            "groups": [canonical_ref(g) for g in raw_groups],
        }
        fingerprint = hashlib.sha1(
            json_dumps(fingerprint_source).encode("utf-8")
        ).hexdigest()[:16]

        with store.edit_many(self.SEDIMENT_MODULE, self.LEDGER_MODULE) as records_map:
            sediment_rows = records_map[self.SEDIMENT_MODULE]
            ledger = self._ledger_doc(records_map[self.LEDGER_MODULE])

            existing = self._find_existing_batch(ledger, fingerprint, idem, voyage)
            if existing is not None:
                batch_view = self._batch_public(existing)
                replayed = True
            else:
                batch_view = self._create_batch_in_tx(
                    ledger, sediment_rows,
                    voyage=voyage, operator=operator, remark=remark, idem=idem,
                    fingerprint=fingerprint, flat_refs=flat_refs,
                    raw_groups=raw_groups, all_voyage=all_voyage,
                )
                replayed = False

        sheet = self.sheet(voyage)
        if replayed:
            signed_codes = [
                line["sample_code"] for line in batch_view["lines"]
                if line.get("status") == "已签收" and not line.get("reused")
            ]
            message = (
                f"同一合批申请已受理（收样单 {batch_view.get('sheet_no')}），"
                f"已签收管不重复生成签收；本单 {len(batch_view['lines'])} 管现状见航次收样单。"
            )
        else:
            counts = batch_view["counts"]
            if counts["deferred"]:
                message = (
                    f"复样合批签收完成：{counts['signed_now'] + counts['already_signed']} 管已签收"
                    f"（折合 {counts['accepted_groups']} 个独立收样组交接），"
                    f"{counts['deferred']} 管因分组冲突暂缓，已登记收样责任继续处理。"
                )
            else:
                message = (
                    f"复样合批签收完成：{counts['signed_now'] + counts['already_signed']} 管全部签收，"
                    f"折合 {counts['group_count']} 个独立收样组（主样与认可复样每组计 1）。"
                )

        return {
            "ok": True,
            "message": message,
            "replayed": replayed,
            "batch": batch_view,
            "receipt": batch_view,
            "sheet": sheet,
            "summary": sheet["summary"],
            "result": batch_view["counts"],
        }

    @staticmethod
    def _find_existing_batch(ledger: dict[str, Any], fingerprint: str, idem: str, voyage: str):
        for batch in ledger.get("batches", []):
            if batch.get("voyage") != voyage:
                continue
            if idem and batch.get("idempotency_key") == idem:
                return batch
            if batch.get("fingerprint") == fingerprint:
                return batch
        return None

    def _create_batch_in_tx(
        self,
        ledger: dict[str, Any],
        sediment_rows: list[dict[str, Any]],
        *,
        voyage: str,
        operator: str,
        remark: str,
        idem: str,
        fingerprint: str,
        flat_refs: list[Any],
        raw_groups: list[dict[str, Any]],
        all_voyage: bool,
    ) -> dict[str, Any]:
        counters = ledger.setdefault("counters", {"batch": 0, "responsibility": 0, "receipt_line": 0})
        counters["batch"] = int(counters.get("batch", 0)) + 1
        batch_id = counters["batch"]
        sheet_no = f"SYD-{voyage}-{batch_id:04d}"
        submitted_at = now_text()

        # 1) 解析申请中的收样组（显式分组优先；否则按实际管与台账归属推断）。
        plans: list[dict[str, Any]] = []
        if raw_groups:
            for raw_group in raw_groups:
                main_ref = (
                    raw_group.get("main") or raw_group.get("主样")
                    or raw_group.get("main_code") or raw_group.get("main_sample")
                )
                rep_refs = (
                    raw_group.get("replicates") or raw_group.get("复样")
                    or raw_group.get("replicas") or raw_group.get("rep")
                    or raw_group.get("replicate_codes") or []
                )
                if isinstance(rep_refs, (str, int, dict)):
                    rep_refs = [rep_refs]
                main_row = self.resolve_tube(main_ref, sediment_rows, voyage, what="主样")
                rep_rows = [self.resolve_tube(ref, sediment_rows, voyage, what="复样") for ref in rep_refs]
                plans.append({"main": main_row, "reps": rep_rows, "declared": True})
        else:
            refs = list(flat_refs)
            if all_voyage or not refs:
                voyage_rows = [r for r in sediment_rows if voyage_matches(r, voyage)]
                existing_ids = {r["id"] for r in refs if isinstance(r, int)}
                refs = [r["id"] for r in voyage_rows]
                if flat_refs:
                    for ref in flat_refs:
                        row = self.resolve_tube(ref, sediment_rows, voyage)
                        if row["id"] not in existing_ids:
                            refs.append(row["id"])
            selected = [self.resolve_tube(ref, sediment_rows, voyage) for ref in refs]
            plans = self._infer_plans(selected, sediment_rows, voyage)

        # 2) 逐组核验分组一致性并生成签收行 / 冲突 / 责任。
        lines: list[dict[str, Any]] = []
        conflicts: list[dict[str, Any]] = []
        responsibility_ids: list[int] = []
        signed_now = 0
        already_signed = 0
        deferred = 0
        accepted_groups = 0

        signed_index = self._signed_index(ledger)
        for plan in plans:
            main_row = plan["main"]
            rep_rows = plan["reps"]
            main_code = tube_code(main_row) or f"id{main_row['id']}"
            group_key = f"{voyage}/{main_code}"
            issues: list[dict[str, Any]] = []

            if plan.get("missing_main"):
                issues.append({
                    "type": "main_missing",
                    "tube_id": main_row.get("id"),
                    "sample_code": tube_code(main_row) or f"id{main_row.get('id')}",
                    "current_main": plan["missing_main"],
                    "expected_main": plan["missing_main"],
                    "message": f"复样 {tube_code(main_row)} 挂靠的主样 {plan['missing_main']} "
                               f"不在航次 {voyage} 的到样中，分组无法确认",
                })

            for rep in rep_rows:
                rep_code = tube_code(rep) or f"id{rep['id']}"
                current_parent = tube_main_code(rep)
                if plan["declared"] and current_parent and current_parent != main_code:
                    issues.append({
                        "type": "parent_mismatch",
                        "tube_id": rep["id"], "sample_code": rep_code,
                        "current_main": current_parent, "expected_main": main_code,
                        "message": f"复样 {rep_code} 现挂在主样 {current_parent} 下，"
                                   f"与申请分组主样 {main_code} 不一致（拆分归属尚未落定）",
                    })
            if len(rep_rows) > 1:
                issues.append({
                    "type": "multiple_replicates",
                    "main_code": main_code,
                    "codes": [tube_code(r) for r in rep_rows],
                    "message": f"主样 {main_code} 下挂了 {len(rep_rows)} 份复样，"
                               f"一份主样只认可一份复样，需先拆分澄清",
                })

            group_tubes = [main_row, *rep_rows]
            group_conflict = bool(issues)
            if group_conflict:
                conflict_record = {
                    "group_key": group_key, "main_code": main_code,
                    "issues": issues,
                    "message": "；".join(i["message"] for i in issues),
                    "tube_ids": [r["id"] for r in group_tubes],
                    "tube_codes": [tube_code(r) or f"id{r['id']}" for r in group_tubes],
                }
                conflicts.append(conflict_record)

            group_all_signed = True
            for tube in group_tubes:
                code = tube_code(tube) or f"管#{tube['id']}"
                role = role_kind(tube)
                prior = signed_index.get(int(tube["id"]))
                line_base = {
                    "batch_id": batch_id,
                    "group_key": group_key,
                    "sample_id": tube["id"],
                    "sample_code": code,
                    "role": role,
                    "main_code": main_code if role == "主样" else tube_main_code(tube) or main_code,
                    "destination": destination_for(role),
                    "operator": operator,
                    "remark": remark,
                }
                if prior is not None:
                    # 幂等：该管已签收，只引用原签收，绝不生成第二次签收。
                    already_signed += 1
                    group_all_signed = False if group_conflict else group_all_signed
                    lines.append({
                        **line_base,
                        "line_no": len(lines) + 1,
                        "status": "已签收",
                        "reused": True,
                        "receipt_no": prior.get("receipt_no"),
                        "signed_at": prior.get("signed_at"),
                        "sign_operator": prior.get("operator"),
                        "note": "重发同一申请：沿用首次签收，不重复生成签收",
                    })
                    tube["收样状态"] = "已签收"
                elif group_conflict:
                    deferred += 1
                    group_all_signed = False
                    lines.append({
                        **line_base,
                        "line_no": len(lines) + 1,
                        "status": "冲突暂缓",
                        "reused": False,
                        "receipt_no": None,
                        "signed_at": None,
                        "reason": conflict_record["message"],
                    })
                    tube["收样状态"] = "分组冲突暂缓"
                else:
                    counters["receipt_line"] = int(counters.get("receipt_line", 0)) + 1
                    receipt_no = f"QS{datetime.now().strftime('%Y%m%d')}-{counters['receipt_line']:04d}"
                    signed_at = now_text()
                    signed_now += 1
                    lines.append({
                        **line_base,
                        "line_no": len(lines) + 1,
                        "status": "已签收",
                        "reused": False,
                        "receipt_no": receipt_no,
                        "signed_at": signed_at,
                        "sign_operator": operator,
                    })
                    tube["收样状态"] = "已签收"
                    tube["签收单号"] = receipt_no
                    tube["签收时间"] = signed_at
                    if operator:
                        tube["收样操作员"] = operator
                    if not first_field(tube, VOYAGE_KEYS):
                        tube["航次编号"] = voyage

            if not group_conflict and group_all_signed:
                accepted_groups += 1

            if group_conflict:
                split_operator = self._latest_split_operator(group_tubes)
                counters["responsibility"] = int(counters.get("responsibility", 0)) + 1
                resp_id = counters["responsibility"]
                responsibility = {
                    "id": resp_id,
                    "voyage": voyage,
                    "batch_id": batch_id,
                    "group_key": group_key,
                    "main_code": main_code,
                    "tube_ids": [r["id"] for r in group_tubes],
                    "tube_codes": [tube_code(r) or f"id{r['id']}" for r in group_tubes],
                    "reason": conflict_record["message"],
                    "status": "待处理",
                    "owner": split_operator or operator or DEFAULT_SPLIT_OWNER,
                    "owner_source": "split_operator" if split_operator else (
                        "batch_operator" if operator else "default_role"
                    ),
                    "split_operator": split_operator,
                    "created_at": submitted_at,
                    "updated_at": submitted_at,
                    "resolved_at": None,
                    "resolver": None,
                    "note": "",
                }
                ledger.setdefault("responsibilities", []).append(responsibility)
                responsibility_ids.append(resp_id)
                ledger.setdefault("events", []).append({
                    "type": "responsibility_opened", "at": submitted_at,
                    "responsibility_id": resp_id, "voyage": voyage,
                    "group_key": group_key, "owner": responsibility["owner"],
                })

        batch = {
            "id": batch_id,
            "sheet_no": sheet_no,
            "kind": "batch_receipt",
            "voyage": voyage,
            "status": "全部签收" if deferred == 0 else ("部分签收" if signed_now + already_signed else "冲突待处理"),
            "fingerprint": fingerprint,
            "idempotency_key": idem,
            "operator": operator,
            "remark": remark,
            "submitted_at": submitted_at,
            "replayed": False,
            "groups": [
                {
                    "main_code": tube_code(p["main"]) or f"id{p['main']['id']}",
                    "main_id": p["main"]["id"],
                    "replicate_codes": [tube_code(r) or f"id{r['id']}" for r in p["reps"]],
                    "replicate_ids": [r["id"] for r in p["reps"]],
                    "declared": p["declared"],
                }
                for p in plans
            ],
            "lines": lines,
            "conflicts": conflicts,
            "responsibility_ids": responsibility_ids,
            "counts": {
                "tube_total": len(lines),
                "group_count": len(plans),
                "independent_receipt_count": len(plans),
                "signed_now": signed_now,
                "already_signed": already_signed,
                "deferred": deferred,
                "accepted_groups": accepted_groups,
                "responsibility_count": len(responsibility_ids),
            },
        }
        ledger.setdefault("batches", []).append(batch)
        ledger.setdefault("events", []).append({
            "type": "batch_receipt", "at": submitted_at, "batch_id": batch_id,
            "voyage": voyage, "sheet_no": sheet_no,
            "signed_now": signed_now, "already_signed": already_signed,
            "deferred": deferred, "operator": operator,
        })
        return batch

    def _infer_plans(
        self,
        selected: list[dict[str, Any]],
        rows: list[dict[str, Any]],
        voyage: str,
    ) -> list[dict[str, Any]]:
        """无显式分组时，按管记录上的主样归属/编号前缀把实际到样组成收样组。"""
        selected_ids = {r["id"] for r in selected}
        mains = [r for r in selected if role_kind(r) == "主样"]
        reps = [r for r in selected if role_kind(r) == "复样"]
        plans: list[dict[str, Any]] = []
        used_reps: set[int] = set()

        def find_main(code: str) -> dict[str, Any] | None:
            return next(
                (r for r in mains if tube_code(r) == code),
                next((r for r in rows if voyage_matches(r, voyage) and tube_code(r) == code and role_kind(r) == "主样"), None),
            )

        for main in mains:
            main_code = tube_code(main) or f"id{main['id']}"
            group_reps = []
            for rep in reps:
                if rep["id"] in used_reps:
                    continue
                parent = tube_main_code(rep)
                if parent == main_code:
                    group_reps.append(rep)
                    used_reps.add(rep["id"])
            plans.append({"main": main, "reps": group_reps, "declared": False})

        # 复样挂靠的主样不在所选主样中（典型错挂/漏选）：按当前归属立冲突组。
        for rep in reps:
            if rep["id"] in used_reps:
                continue
            parent = tube_main_code(rep)
            main_row = find_main(parent) if parent else None
            if main_row is not None:
                plans.append({"main": main_row, "reps": [rep], "declared": False})
            else:
                # 找不到挂靠主样：把复样本身作为组内管，标记缺主样，交由冲突责任处理。
                plans.append({"main": rep, "reps": [], "declared": False, "missing_main": parent})
            used_reps.add(rep["id"])
        return plans

    @staticmethod
    def _latest_split_operator(tubes: list[dict[str, Any]]) -> str:
        latest = None
        for tube in tubes:
            history = tube.get("split_history") or []
            if history:
                latest = history[-1]
        return _text((latest or {}).get("operator"))

    def _batch_public(self, batch: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": batch.get("id"),
            "sheet_no": batch.get("sheet_no"),
            "voyage": batch.get("voyage"),
            "status": batch.get("status"),
            "operator": batch.get("operator"),
            "submitted_at": batch.get("submitted_at"),
            "replayed": True,
            "idempotency_key": batch.get("idempotency_key"),
            "groups": batch.get("groups", []),
            "lines": batch.get("lines", []),
            "conflicts": batch.get("conflicts", []),
            "responsibility_ids": batch.get("responsibility_ids", []),
            "counts": batch.get("counts", {}),
            "message": "同一申请的既有签收单",
        }

    # ------------------------------------------------------------------ split
    def split_tube(self, payload: dict[str, Any]) -> dict[str, Any]:
        voyage = _text(payload.get("voyage") or payload.get("voyage_no"))
        ref = payload.get("sample")
        if ref is None:
            ref = payload.get("code") if payload.get("code") is not None else payload.get("sample_id")
        to_ref = payload.get("to_main")
        if to_ref is None:
            to_ref = payload.get("target_main")
        from_ref = payload.get("from_main")
        operator = _text(payload.get("operator") or payload.get("操作人")) or DEFAULT_SPLIT_OWNER
        remark = _text(payload.get("remark"))
        if ref is None or ref == "":
            raise ReceiptError("拆分操作缺少待拆管引用（sample/code/sample_id）")
        if to_ref is None or to_ref == "":
            raise ReceiptError("拆分操作缺少拆回目标主样（to_main）")

        with store.edit_many(self.SEDIMENT_MODULE, self.LEDGER_MODULE) as records_map:
            rows = records_map[self.SEDIMENT_MODULE]
            ledger = self._ledger_doc(records_map[self.LEDGER_MODULE])

            tube = self.resolve_tube(ref, rows, voyage or None, what="待拆复样管")
            tube_v = tube_voyage(tube) or voyage
            target = self.resolve_tube(to_ref, rows, tube_v or voyage or None, what="目标主样")
            if role_kind(target) == "复样":
                raise ReceiptError(
                    f"拆回目标 {tube_code(target)} 被登记为复样；拆分只能把复样拆回同一航次的主样"
                )
            target_code = tube_code(target) or f"id{target['id']}"
            from_code = _text(from_ref) or tube_main_code(tube) or tube_code(tube)
            split_at = now_text()

            tube["主样编号"] = target_code
            if not first_field(tube, ROLE_KEYS):
                tube["样品角色"] = "复样"
            history = tube.setdefault("split_history", [])
            history.append({
                "at": split_at, "operator": operator,
                "from_main": from_code, "to_main": target_code, "remark": remark,
            })
            tube["收样状态"] = "已拆分待复核签收"

            # 同步更新与该管相关的开放收样责任：责任人落到执行拆分的实验员。
            updated_resp = 0
            for resp in ledger.get("responsibilities", []):
                if resp.get("status") == "已处理":
                    continue
                related = tube["id"] in (resp.get("tube_ids") or []) or tube_code(tube) in (resp.get("tube_codes") or [])
                if not related:
                    continue
                resp["owner"] = operator
                resp["owner_source"] = "split_operator"
                resp["split_operator"] = operator
                resp["last_split_at"] = split_at
                resp["split_from"] = from_code
                resp["split_to"] = target_code
                resp["updated_at"] = split_at
                updated_resp += 1

            ledger.setdefault("events", []).append({
                "type": "split", "at": split_at,
                "tube_id": tube["id"], "sample_code": tube_code(tube),
                "from_main": from_code, "to_main": target_code,
                "operator": operator, "remark": remark,
                "responsibilities_updated": updated_resp,
            })

        sheet = self.sheet(tube_v or voyage)
        return {
            "ok": True,
            "message": f"已将复样 {tube_code(tube) or tube['id']} 从主样 {from_code} 拆回 {target_code}"
                       f"（经办人：{operator}）；相关收样责任已同步至该经办人继续处理。",
            "tube": self._tube_public(tube),
            "from_main": from_code,
            "to_main": target_code,
            "operator": operator,
            "responsibilities_updated": updated_resp,
            "sheet": sheet,
        }

    @staticmethod
    def _tube_public(row: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": row.get("id"),
            "sample_code": tube_code(row),
            "voyage": tube_voyage(row),
            "role": role_kind(row),
            "main_code": tube_main_code(row),
            "split_history": row.get("split_history", []),
        }

    # ------------------------------------------------------- completion check
    def reconcile_completion(self, voyage: str, operator: str = "") -> dict[str, Any]:
        """航次完成请求：凭收样单核对实际接受样品，为未清管确保收样责任。"""
        voyage = _text(voyage)
        if not voyage:
            raise ReceiptError("完成请求缺少航次编号")
        sheet = self.sheet(voyage)

        with store.edit(self.LEDGER_MODULE) as ledger_rows:
            ledger = self._ledger_doc(ledger_rows)
            counters = ledger.setdefault("counters", {"batch": 0, "responsibility": 0, "receipt_line": 0})
            ensured_ids: list[int] = []
            at = now_text()

            open_keys = {
                (r.get("voyage"), r.get("group_key"))
                for r in ledger.get("responsibilities", [])
                if r.get("status") != "已处理"
            }
            for group in sheet["groups"]:
                pending_members = [
                    m for m in group["tubes"]
                    if m["receipt_status"] != "已签收"
                ]
                if not pending_members:
                    continue
                key = (voyage, group["group_key"])
                if key in open_keys:
                    continue
                split_operator = next(
                    (m.get("split_operator") for m in pending_members if m.get("split_operator")),
                    "",
                )
                owner = split_operator or _text(operator) or DEFAULT_SPLIT_OWNER
                counters["responsibility"] = int(counters.get("responsibility", 0)) + 1
                resp_id = counters["responsibility"]
                resp = {
                    "id": resp_id,
                    "voyage": voyage,
                    "batch_id": group.get("declared_in_batch_id"),
                    "group_key": group["group_key"],
                    "main_code": group["main_code"],
                    "tube_ids": [m["id"] for m in pending_members if m.get("id") is not None],
                    "tube_codes": [m["sample_code"] for m in pending_members],
                    "reason": (group.get("conflict") or {}).get("message")
                              or "结航核对时该组仍有管未签收，分组拆分/收样归属未清楚",
                    "status": "待处理",
                    "owner": owner,
                    "owner_source": "split_operator" if split_operator else (
                        "request_operator" if operator else "default_role"
                    ),
                    "split_operator": split_operator,
                    "stage": "结航移交",
                    "created_at": at,
                    "updated_at": at,
                    "resolved_at": None,
                    "resolver": None,
                    "note": "航次完成请求核对收样单后登记，结航后由责任人继续核对并补签收",
                }
                ledger.setdefault("responsibilities", []).append(resp)
                ensured_ids.append(resp_id)
                open_keys.add(key)

            check = {
                "id": len(ledger.get("voyage_checks", [])) + 1,
                "voyage": voyage,
                "at": at,
                "operator": operator,
                "summary": sheet["summary"],
                "handover": sheet["handover"],
                "ensured_responsibility_ids": ensured_ids,
                "open_responsibility_ids": [
                    r["id"] for r in ledger["responsibilities"]
                    if r.get("voyage") == voyage and r.get("status") != "已处理"
                ],
            }
            ledger.setdefault("voyage_checks", []).append(check)
            ledger.setdefault("events", []).append({
                "type": "voyage_completion_check", "at": at, "voyage": voyage,
                "operator": operator, "ensured": ensured_ids,
            })

        fresh_sheet = self.sheet(voyage)
        return {
            "sheet": fresh_sheet,
            "responsibilities": fresh_sheet["responsibilities"],
            "check": check,
            "ensured_ids": ensured_ids,
            "message": fresh_sheet["handover"],
        }

    # ------------------------------------------------- responsibility follow-up
    def continue_responsibility(self, responsibility_id: int, payload: dict[str, Any]) -> dict[str, Any]:
        operator = _text(payload.get("operator") or payload.get("操作人"))
        note = _text(payload.get("note"))
        with store.edit_many(self.SEDIMENT_MODULE, self.LEDGER_MODULE) as records_map:
            rows = records_map[self.SEDIMENT_MODULE]
            ledger = self._ledger_doc(records_map[self.LEDGER_MODULE])
            resp = next(
                (r for r in ledger.get("responsibilities", []) if int(r.get("id", 0)) == int(responsibility_id)),
                None,
            )
            if resp is None:
                raise ReceiptError(f"收样责任单 {responsibility_id} 不存在")
            if resp.get("status") == "已处理":
                return {
                    "ok": True, "replayed": True,
                    "message": f"责任单 #{responsibility_id} 已处理完毕，无需重复签收",
                    "responsibility": resp, "sheet": self.sheet(resp["voyage"]),
                }

            tube_ids = [int(tid) for tid in resp.get("tube_ids", [])]
            group_tubes = [self._find_by_id(rows, tid) for tid in tube_ids]
            group_tubes = [t for t in group_tubes if t is not None]
            main_code = resp.get("main_code", "")
            # 继续处理前重新核对拆分归属是否已经清楚。
            for tube in group_tubes:
                if role_kind(tube) == "复样":
                    parent = tube_main_code(tube)
                    if main_code and parent and parent != main_code:
                        raise ReceiptError(
                            f"责任单 #{responsibility_id} 仍未澄清：复样 {tube_code(tube)} "
                            f"当前挂在 {parent}，目标主样为 {main_code}；请先完成拆分再补签收"
                        )
                    if not voyage_matches(tube, resp["voyage"]):
                        raise ReceiptError(
                            f"责任单 #{responsibility_id} 内管 {tube_code(tube)} 与航次 "
                            f"{resp['voyage']} 不同域，不能补签收"
                        )

            counters = ledger.setdefault("counters", {"batch": 0, "responsibility": 0, "receipt_line": 0})
            at = now_text()
            signed_codes: list[str] = []
            # 把该责任组相关的暂缓签收行补签（沿用原行，不生成第二次签收记录）。
            for batch in ledger.get("batches", []):
                if batch.get("voyage") != resp["voyage"]:
                    continue
                for line in batch.get("lines", []):
                    if line.get("sample_id") not in tube_ids:
                        continue
                    if line.get("status") == "已签收":
                        continue
                    if line.get("status") != "冲突暂缓":
                        continue
                    counters["receipt_line"] = int(counters.get("receipt_line", 0)) + 1
                    receipt_no = f"QS{datetime.now().strftime('%Y%m%d')}-{counters['receipt_line']:04d}"
                    line["status"] = "已签收"
                    line["receipt_no"] = receipt_no
                    line["signed_at"] = at
                    line["sign_operator"] = operator or resp.get("owner")
                    line["confirmed_via_responsibility"] = resp["id"]
                    line["reason"] = None
                    tube = self._find_by_id(rows, int(line["sample_id"]))
                    if tube is not None:
                        tube["收样状态"] = "已签收"
                        tube["签收单号"] = receipt_no
                        tube["签收时间"] = at
                        if operator or resp.get("owner"):
                            tube["收样操作员"] = operator or resp.get("owner")
                    signed_codes.append(line.get("sample_code", ""))

            resp["status"] = "已处理"
            resp["resolved_at"] = at
            resp["resolver"] = operator or resp.get("owner")
            resp["note"] = note or "拆分归属核对清楚，已补签收"
            resp["updated_at"] = at
            ledger.setdefault("events", []).append({
                "type": "responsibility_resolved", "at": at,
                "responsibility_id": resp["id"], "voyage": resp["voyage"],
                "signed_codes": signed_codes, "operator": resp["resolver"],
            })

        sheet = self.sheet(resp["voyage"])
        return {
            "ok": True,
            "message": f"责任单 #{responsibility_id} 已继续处理：{len(signed_codes)} 管补签收"
                       f"（{'、'.join(c for c in signed_codes if c)}），航次收样单已更新。",
            "responsibility": resp,
            "signed_codes": signed_codes,
            "sheet": sheet,
            "summary": sheet["summary"],
        }

    # ------------------------------------------------------------- listings
    def list_batches(self, voyage: str | None = None) -> list[dict[str, Any]]:
        ledger = self._ledger_doc()
        return [self._batch_public(b) for b in self._all_batches(ledger, voyage or None)]

    def list_responsibilities(self, voyage: str | None = None, open_only: bool = False) -> list[dict[str, Any]]:
        ledger = self._ledger_doc()
        result = list(ledger.get("responsibilities", []))
        if voyage:
            result = [r for r in result if r.get("voyage") == voyage]
        if open_only:
            result = [r for r in result if r.get("status") != "已处理"]
        return result


def json_dumps(value: Any) -> str:
    import json

    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


receipt_service = ReceiptService()
