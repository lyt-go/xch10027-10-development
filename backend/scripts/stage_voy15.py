#!/usr/bin/env python3
"""把 voy_v15 复样合批签收场景的“起始世界”登记到正在运行的后端。

起始状态（任务叙事的开场）：
- 调查航次 voy_v15（执行中）；
- voy_v15 四管：无争议组 {S21, S21-R} 与冲突组 {S22, R}；
  其中 R 复份被错挂在 S21 主样下（主样编号=S21），等待实验员拆回 S22；
- 上一航次 voy_v14 存在同号 S21 主样，用于检验“不得跨航次领同号管”。

脚本只造数、不触发签收/拆分，便于在前端「沉积物分析 / 调查航次」页面手工回放。
用法：BASE_URL=http://127.0.0.1:8000 python scripts/stage_voy15.py
"""
from __future__ import annotations

import json
import os
import urllib.request

BASE = os.environ.get("BASE_URL", "http://127.0.0.1:8000").rstrip("/")


def call(method: str, path: str, body: dict | None = None):
    data = json.dumps(body or {}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        BASE + path, data=data, headers={"Content-Type": "application/json"}, method=method
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def post_voyage(number: str, area: str) -> int:
    result = call("POST", "/api/research_voyage", {
        "values": {
            "航次编号": number,
            "调查海域": area,
            "起止日期": "2026-11-20至2026-12-02",
            "调查目标": "沉积物复样合批签收",
            "参与人员": "周签收,林拆",
            "船舶名称": "科学1号",
            "航次状态": "执行中",
            "备注说明": f"{number} 沉积物复样合批签收场景",
        }
    })
    if not result.get("ok"):
        raise SystemExit(f"航次 {number} 登记失败：{result.get('message')}")
    return result["entry"]["id"]


def post_tube(**kw) -> int:
    values = {
        "样品编号": kw["code"],
        "航次编号": kw["voyage"],
        "样品角色": kw["role"],
        "主样编号": kw.get("main", ""),
        "采样站点": kw.get("station", "voy_v15 核验站位"),
        "采样深度": "0-10cm",
        "粒度组成": "粉砂60%粘土30%砂10%",
        "备注说明": kw.get("remark") or f"{kw['voyage']} {kw['code']} 沉积物管",
    }
    result = call("POST", "/api/sediment_analysis", {"values": values})
    if not result.get("ok"):
        raise SystemExit(f"样品管 {kw['code']} 登记失败：{result.get('message')}")
    return result["entry"]["id"]


def main() -> None:
    health = call("GET", "/api/health")
    print(f"后端健康：{health}")
    post_voyage("voy_v15", "黄海北部 voy_v15 海域")
    post_voyage("voy_v14", "黄海北部 voy_v14 旧航次")
    # 上一航次同号 S21 干扰管
    post_tube(code="S21", voyage="voy_v14", role="主样", station="voy_v14 旧站位",
              remark="voy_v14 上一航次同号 S21 主样（跨航次干扰，不得并入 voy_v15）")
    # voy_v15 四管
    post_tube(code="S21", voyage="voy_v15", role="主样")
    post_tube(code="S21-R", voyage="voy_v15", role="复样", main="S21")
    post_tube(code="S22", voyage="voy_v15", role="主样")
    post_tube(code="R", voyage="voy_v15", role="复样", main="S21",
              remark="R 复份被错挂在 S21 主样下，岸上实验员应拆回真正主样 S22")
    sheet = call("GET", "/api/receipts/sheet/voy_v15")
    summary = sheet["sheet"]["summary"]
    print(f"voy_v15 起始收样单：{json.dumps(summary, ensure_ascii=False)}")
    print("场景已就绪：前端打开 /sediment_analysis 使用「复样合批签收」面板，"
          "或打开 /research_voyage 使用「航次收样单」面板回放。")


if __name__ == "__main__":
    main()
