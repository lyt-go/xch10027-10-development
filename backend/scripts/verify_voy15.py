#!/usr/bin/env python3
"""voy_v15「复样合批签收」端到端核验脚本（仅用 Python 标准库）。

脚本会自启一个使用临时 sqlite 的后端，然后回放任务描述中的完整场景：

  1. 造数：voy_v15 两组各一主样一复样（共四管）；S21 主样下错挂着本属 S22 的 R 复份；
     另造 voy_v14 的同号 S21 干扰管，验证“主样/复样同航次、不得跨航次领同号管”。
  2. 确定性冲突轮：在错挂状态下发出整批签收 -> 无争议组交接、冲突组暂缓并登记责任；
     实验员执行拆管（R: S21 -> S22）-> 重发同一申请 -> 已签收管不重复签收、责任落到实验员；
     航次完成请求凭收样单核对并移交责任 -> 责任单继续处理补签收 -> 收样单全部交接。
  3. 并发轮：在另一航次上让“拆一管”与“整批签收”同时发出，验证串行化下的不变量
     （每管至多一条签收、无争议组必交接、重发幂等、结航责任有人接）。
  4. 跨航次守卫：显式引用 voy_v14 的 S21 管向 voy_v15 合批，必须被拒绝。

退出码 0 表示全部断言通过。
"""
from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
PASS = 0
FAIL = 0


def check(name: str, condition: bool, detail: str = "") -> None:
    global PASS, FAIL
    if condition:
        PASS += 1
        print(f"  ✅ {name}" + (f" — {detail}" if detail else ""))
    else:
        FAIL += 1
        print(f"  ❌ {name}" + (f" — {detail}" if detail else ""))


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Client:
    def __init__(self, base: str):
        self.base = base

    def call(self, method: str, path: str, body: dict | None = None, timeout: float = 30):
        data = None
        headers = {"Content-Type": "application/json"}
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(self.base + path, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            try:
                return exc.code, json.loads(exc.read().decode("utf-8"))
            except Exception:
                return exc.code, {"raw": exc.read().decode("utf-8", "ignore")}

    def post(self, path: str, body: dict | None = None):
        return self.call("POST", path, body or {})

    def get(self, path: str):
        return self.call("GET", path)


def wait_health(client: Client, timeout: float = 40) -> None:
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        try:
            status, data = client.get("/api/health")
            if status == 200 and data.get("ok"):
                return
            last = data
        except Exception as exc:  # 服务器尚未起来
            last = str(exc)
        time.sleep(0.4)
    raise RuntimeError(f"后端未就绪：{last}")


def create_voyage(client: Client, number: str, status: str = "执行中") -> int:
    status_code, data = client.post("/api/research_voyage", {
        "values": {
            "航次编号": number,
            "调查海域": "黄海北部核验海域",
            "起止日期": "2026-11-20至2026-12-02",
            "调查目标": "复样合批签收核验",
            "参与人员": "周签收,林拆",
            "船舶名称": "科学核验1号",
            "航次状态": status,
            "备注说明": f"{number} 沉积物复样合批场景",
        }
    })
    assert status_code == 200 and data.get("ok"), data
    return data["entry"]["id"]


def create_tube(client: Client, *, code: str, voyage: str, role: str, main: str = "",
                station: str = "核验站V15", remark: str = "") -> int:
    values = {
        "样品编号": code,
        "航次编号": voyage,
        "样品角色": role,
        "主样编号": main,
        "采样站点": station,
        "采样深度": "0-10cm",
        "粒度组成": "粉砂60%粘土30%砂10%",
        "备注说明": remark or f"{voyage} {code} 管",
    }
    status_code, data = client.post("/api/sediment_analysis", {"values": values})
    assert status_code == 200 and data.get("ok"), data
    return data["entry"]["id"]


def signed_line_counts(sheet: dict) -> dict[str, int]:
    counts: dict[str, int] = {}
    for tube in sheet["tubes"]:
        counts[tube["sample_code"]] = 1 if tube["receipt_status"] == "已签收" else 0
    return counts


def main() -> int:
    global PASS, FAIL
    port = free_port()
    db_path = Path(tempfile.mkdtemp(prefix="voy15-verify-")) / "workbench.sqlite3"
    env = dict(os.environ, WORKBENCH_DB=str(db_path), PYTHONUNBUFFERED="1")
    server = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app",
         "--host", "127.0.0.1", "--port", str(port)],
        cwd=str(BACKEND_DIR), env=env,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        preexec_fn=os.setsid if os.name != "nt" else None,
    )
    log_tail: list[str] = []

    def drain_log():
        try:
            for line in server.stdout:
                log_tail.append(line.rstrip())
                if len(log_tail) > 200:
                    log_tail.pop(0)
        except Exception:
            pass

    log_thread = threading.Thread(target=drain_log, daemon=True)
    log_thread.start()

    base = f"http://127.0.0.1:{port}"
    client = Client(base)
    try:
        wait_health(client)
        print(f"后端已启动：{base}（DB={db_path}）")

        # ============================================================ Phase A
        print("\n[Phase A] voy_v15 确定性冲突轮：错挂状态下整批签收 -> 拆管 -> 重发 -> 结航 -> 续办")
        voyage_id = create_voyage(client, "voy_v15")
        create_voyage(client, "voy_v14", status="已完成")  # 上一航次（干扰）

        # 上一航次同号 S21 干扰管
        decoy_s21_old = create_tube(
            client, code="S21", voyage="voy_v14", role="主样",
            station="上一航次站V14", remark="voy_v14 同号 S21 主样（跨航次干扰）",
        )
        # voy_v15 四管：无争议组 {S21, S21-R}；冲突组 {S22, R}，R 被错挂在 S21 下
        s21 = create_tube(client, code="S21", voyage="voy_v15", role="主样")
        s21r = create_tube(client, code="S21-R", voyage="voy_v15", role="复样", main="S21")
        s22 = create_tube(client, code="S22", voyage="voy_v15", role="主样")
        r_tube = create_tube(
            client, code="R", voyage="voy_v15", role="复样", main="S21",
            remark="R 复份错挂在 S21 主样下，实际应拆回 S22",
        )
        print(f"  造数完成：voy_v15 管 ids S21={s21} S21-R={s21r} S22={s22} R={r_tube}；"
              f"voy_v14 干扰 S21 id={decoy_s21_old}")

        _, sheet0_resp = client.get("/api/receipts/sheet/voy_v15")
        sheet0 = sheet0_resp["sheet"]
        check("收样单只含 voy_v15 四管，不含 voy_v14 同号 S21",
              sheet0["summary"]["tube_count"] == 4
              and {t["sample_code"] for t in sheet0["tubes"]} == {"S21", "S21-R", "S22", "R"},
              f"tubes={[t['sample_code'] for t in sheet0['tubes']]}")
        check("四管对应两个独立收样组（主样+认可复样每组计1）",
              sheet0["summary"]["independent_receipt_count"] == 2,
              str(sheet0["summary"]))

        application = {
            "voyage": "voy_v15",
            "operator": "岸上收样员-周签收",
            "remark": "航次收样单整批申请：两组各一主样一复样",
            "groups": [
                {"main": "S21", "replicates": ["S21-R"]},
                {"main": "S22", "replicates": ["R"]},
            ],
        }
        status, batch1 = client.post("/api/receipts/batch", application)
        check("首次整批签收 HTTP 200 且 ok", status == 200 and batch1.get("ok"), batch1.get("message", ""))
        b1 = batch1.get("batch", {})
        c1 = b1.get("counts", {})
        check("无争议组 {S21,S21-R} 两管当场签收",
              c1.get("signed_now") == 2 and c1.get("accepted_groups") == 1,
              json.dumps(c1, ensure_ascii=False))
        check("冲突组 {S22,R} 两管暂缓并登记 1 条收样责任",
              c1.get("deferred") == 2 and c1.get("responsibility_count") == 1,
              json.dumps(c1, ensure_ascii=False))
        check("收样单上两管去向分别可见（主样走主分析线、复样走留存复核线）",
              {d["sample_code"]: d["destination"]
               for g in batch1["sheet"]["groups"] for d in g["destinations"]}.get("S21", "").startswith("沉积物主分析线")
              and {d["sample_code"]: d["destination"]
                   for g in batch1["sheet"]["groups"] for d in g["destinations"]}.get("R", "").startswith("复样留存"),
              "主样/复样去向在收样单分行列示")
        resp_id = (b1.get("responsibility_ids") or [None])[0]
        check("冲突责任已登记（responsibility_id 非空）", bool(resp_id), f"responsibility_id={resp_id}")

        # 实验员拆一管：R 从错挂的 S21 拆回真正主样 S22
        status, split1 = client.post("/api/receipts/split", {
            "voyage": "voy_v15", "sample": "R", "from_main": "S21", "to_main": "S22",
            "operator": "岸上实验员-林拆", "remark": "错挂 S21 下的 R 复份拆回 S22 主样",
        })
        check("实验员拆管成功", status == 200 and split1.get("ok"), split1.get("message", ""))
        check("拆管后 R 的主样归属改为 S22",
              split1.get("to_main") == "S22" and split1["tube"]["main_code"] == "S22",
              json.dumps(split1.get("tube"), ensure_ascii=False))
        check("拆管操作把开放收样责任的责任人同步为实验员林拆",
              split1.get("responsibilities_updated", 0) >= 1,
              f"updated={split1.get('responsibilities_updated')}")

        # 重发同一申请（逐字节同构的 JSON 体）
        status, batch2 = client.post("/api/receipts/batch", application)
        check("重发同一申请被识别为重复申请（replayed）",
              status == 200 and batch2.get("ok") and batch2.get("replayed") is True,
              batch2.get("message", ""))
        _, batches_resp = client.get("/api/receipts/batches?voyage=voy_v15")
        check("重发没有生成第二张收样单/第二批",
              len(batches_resp.get("items", [])) == 1,
              f"batches={[b.get('sheet_no') for b in batches_resp.get('items', [])]}")
        _, sheet_after_resend_resp = client.get("/api/receipts/sheet/voy_v15")
        sheet_after_resend = sheet_after_resend_resp["sheet"]
        sc = signed_line_counts(sheet_after_resend)
        check("重发后已签收的 S21/S21-R 仍各只有一条签收",
              sc.get("S21") == 1 and sc.get("S21-R") == 1, str(sc))
        open_resps = [r for r in sheet_after_resend["responsibilities"] if r["status"] != "已处理"]
        check("冲突组责任仍在，且责任人为拆管实验员林拆（结航由谁接有着落）",
              len(open_resps) == 1 and "林拆" in (open_resps[0].get("owner") or ""),
              json.dumps([{k: r.get(k) for k in ("id", "owner", "owner_source", "tube_codes", "reason")}
                          for r in open_resps], ensure_ascii=False))

        # 航次详情页发出完成请求（专用核对端点；通用动作入口同样挂接核对逻辑）
        status, complete1 = client.post(f"/api/receipts/voyage/{voyage_id}/complete", {
            "operator": "航次负责人-王海",
        })
        check("完成请求返回 ok", status == 200 and complete1.get("ok"), complete1.get("message", ""))
        check("完成消息点名未清管由林拆继续处理",
              "林拆" in complete1.get("message", "") and "继续处理" in complete1.get("message", ""),
              complete1.get("message", ""))
        _, voyage_row = client.get(f"/api/research_voyage/{voyage_id}")
        check("航次状态已流转为已完成", voyage_row.get("status") == "已完成", voyage_row.get("status"))
        check("完成响应携带航次收样单核对结果",
              complete1.get("sheet", {}).get("summary", {}).get("tube_count") == 4,
              json.dumps(complete1.get("sheet", {}).get("summary"), ensure_ascii=False))

        # 责任继续处理：拆分已清楚，林拆核对后补签收
        status, cont = client.post(f"/api/receipts/responsibilities/{resp_id}/continue", {
            "operator": "岸上实验员-林拆", "note": "归属已拆清，核对无误，补签收 S22 与 R",
        })
        check("责任单继续处理并补签收成功", status == 200 and cont.get("ok"), cont.get("message", ""))
        _, sheet_final_resp = client.get("/api/receipts/sheet/voy_v15")
        sheet_final = sheet_final_resp["sheet"]
        summ = sheet_final["summary"]
        check("续办后四管全部已签收", summ["signed_tube_count"] == 4 and summ["pending_tube_count"] == 0,
              json.dumps(summ, ensure_ascii=False))
        check("两个独立收样组全部交接（独立收样数=2，不是4）",
              summ["group_count"] == 2 and summ["accepted_group_count"] == 2
              and summ["independent_receipt_count"] == 2, json.dumps(summ, ensure_ascii=False))
        check("收样单逐管可见两管去向且无开放责任",
              len(sheet_final["tubes"]) == 4 and len(sheet_final["responsibilities"]) == 0,
              f"responsibilities={len(sheet_final['responsibilities'])}")
        # 每张管在台账中至多一条已签收行
        _, all_batches = client.get("/api/receipts/batches?voyage=voy_v15")
        signed_per_tube: dict[int, int] = {}
        for b in all_batches["items"]:
            # 列表项是 public 视图，含 lines
            for line in b.get("lines", []):
                if line.get("status") == "已签收":
                    signed_per_tube[line["sample_id"]] = signed_per_tube.get(line["sample_id"], 0) + 1
        check("任何管都没有第二次签收记录（含补签沿用原暂缓行）",
              all(v == 1 for v in signed_per_tube.values()) and len(signed_per_tube) == 4,
              str(signed_per_tube))

        # 完成后再次重发同一申请：依旧幂等
        status, batch3 = client.post("/api/receipts/batch", application)
        check("补签后再次重发仍幂等且不新增签收",
              batch3.get("replayed") is True and batch3["summary"]["signed_tube_count"] == 4,
              batch3.get("message", ""))

        # 跨航次守卫：显式拿 voy_v14 的 S21 管向 voy_v15 申请
        status, cross = client.post("/api/receipts/batch", {
            "voyage": "voy_v15",
            "groups": [{"main": decoy_s21_old, "replicates": []}],
        })
        check("引用上一航次同号管凑组被拒绝",
              cross.get("ok") is False and "同一航次" in cross.get("message", ""),
              cross.get("message", ""))

        # 通用动作入口的完成航次也应做收样单核对（另建一个航次验证）
        voyage2 = create_voyage(client, "voy_v15-generic")
        create_tube(client, code="G1", voyage="voy_v15-generic", role="主样")
        create_tube(client, code="G1-R", voyage="voy_v15-generic", role="复样", main="G1")
        status, act = client.post(f"/api/research_voyage/{voyage2}/actions", {
            "action": "完成航次", "operator": "通用入口核验",
        })
        check("通用动作 POST /research_voyage/{id}/actions 完成航次挂接收样核对",
              status == 200 and act.get("ok") and "收样单" in act.get("message", ""),
              act.get("message", ""))

        # ============================================================ Phase B
        print("\n[Phase B] 并发轮：拆一管 与 整批签收 同时发出（voy_v15-race）")
        create_voyage(client, "voy_v15-race")
        rc_s21 = create_tube(client, code="RS21", voyage="voy_v15-race", role="主样")
        rc_s21r = create_tube(client, code="RS21-R", voyage="voy_v15-race", role="复样", main="RS21")
        rc_s22 = create_tube(client, code="RS22", voyage="voy_v15-race", role="主样")
        rc_r = create_tube(client, code="RR", voyage="voy_v15-race", role="复样", main="RS21",
                           remark="R 复份错挂 RS21，待拆回 RS22")
        race_app = {
            "voyage": "voy_v15-race",
            "operator": "并发收样员",
            "groups": [
                {"main": "RS21", "replicates": ["RS21-R"]},
                {"main": "RS22", "replicates": ["RR"]},
            ],
        }
        barrier = threading.Barrier(2)
        outcomes: dict[str, tuple] = {}

        def do_split():
            barrier.wait()
            outcomes["split"] = client.post("/api/receipts/split", {
                "voyage": "voy_v15-race", "sample": "RR", "to_main": "RS22",
                "operator": "岸上实验员-林拆",
            })

        def do_batch():
            barrier.wait()
            outcomes["batch"] = client.post("/api/receipts/batch", race_app)

        t1 = threading.Thread(target=do_split)
        t2 = threading.Thread(target=do_batch)
        t1.start(); t2.start(); t1.join(timeout=60); t2.join(timeout=60)

        split_status, split_data = outcomes.get("split", (0, {}))
        batch_status, batch_data = outcomes.get("batch", (0, {}))
        check("并发两个请求均正常返回",
              split_status == 200 and split_data.get("ok") and batch_status == 200 and batch_data.get("ok"),
              f"split={split_data.get('message')} batch={batch_data.get('message')}")

        # 重发同一申请
        _, race_resend = client.post("/api/receipts/batch", race_app)
        check("并发轮重发同一申请幂等", race_resend.get("replayed") is True, race_resend.get("message", ""))

        _, race_sheet_resp = client.get("/api/receipts/sheet/voy_v15-race")
        race_sheet = race_sheet_resp["sheet"]
        rsumm = race_sheet["summary"]
        # 不变量 1：无争议组 RS21/RS21-R 在任何调度顺序下都必须已交接
        clean_group = next((g for g in race_sheet["groups"] if g["main_code"] == "RS21"), None)
        check("无争议组 {RS21,RS21-R} 并发后必已交接",
              clean_group is not None and clean_group["group_status"] == "已交接"
              and clean_group["signed_tube_count"] == 2,
              json.dumps(clean_group and {k: clean_group[k] for k in ("main_code", "group_status", "signed_tube_count")},
                         ensure_ascii=False))
        # 不变量 2：每管至多一条签收
        _, race_batches = client.get("/api/receipts/batches?voyage=voy_v15-race")
        per_tube: dict[int, int] = {}
        for b in race_batches["items"]:
            for line in b.get("lines", []):
                if line.get("status") == "已签收":
                    per_tube[line["sample_id"]] = per_tube.get(line["sample_id"], 0) + 1
        check("并发后不存在重复签收", all(v == 1 for v in per_tube.values()), str(per_tube))
        # 不变量 3：结航核对总能给出责任落点或确认全清
        race_voyage_id = next(
            (v["id"] for v in client.get("/api/research_voyage?size=200")[1]["items"]
             if v.get("航次编号") == "voy_v15-race"), None)
        _, race_complete = client.post(f"/api/receipts/voyage/{race_voyage_id}/complete",
                                       {"operator": "航次负责人-王海"})
        check("并发轮完成请求成功并给出收样核对",
              race_complete.get("ok") and "收样单" in race_complete.get("message", ""),
              race_complete.get("message", ""))
        open_owner = [r.get("owner") for r in race_complete.get("responsibilities", [])]
        ordering = "拆分先落账（整批四管全签）" if rsumm["pending_tube_count"] == 0 else \
                   f"签收先判定冲突（剩余管责任：{open_owner}）"
        print(f"  ℹ️ 并发调度结果：{ordering}；summary={json.dumps(rsumm, ensure_ascii=False)}")
        if open_owner:
            check("并发冲突遗留管的收样责任落到拆管实验员",
                  any("林拆" in o for o in open_owner), str(open_owner))
        else:
            check("拆分先于签收落账时整批四管全部交接（无遗留责任）",
                  rsumm["signed_tube_count"] == 4 and not race_complete.get("responsibilities"),
                  json.dumps(rsumm, ensure_ascii=False))

    except AssertionError as exc:
        print(f"核验脚本异常：{exc}")
        FAIL += 1
    finally:
        print("\n--- 后端日志尾部 ---")
        print("\n".join(log_tail[-25:]))
        try:
            os.killpg(os.getpgid(server.pid), signal.SIGTERM)
            server.wait(timeout=10)
        except Exception:
            try:
                server.terminate()
            except Exception:
                pass

    print(f"\n========== 核验结果：PASS={PASS}  FAIL={FAIL} ==========")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
