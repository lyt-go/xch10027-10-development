# 海洋环境监测数据分析系统

海洋学家、监测工程师和数据分析师共同管理海洋监测站点，记录水质与生物多样性数据，分析生态环境变化趋势后按监测周期编制评估报告。

界面使用 Vue 3 + Vite + TypeScript，服务使用 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/data/modules.ts              18个业务模块配置
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/base.py     共享服务骨架
│   └── app/store.py          内存数据仓库与示例数据
├── .gitignore
└── docker-compose.yml
```

## 启动

### 后端

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh
```

健康检查：`curl http://127.0.0.1:8000/api/health`

### 前端

```bash
cd frontend
npm ci
npm run dev
```

前端默认监听 `http://127.0.0.1:5173/`，dev server 不会自动打开浏览器，
需要自己访问。`/api` 由 vite 代理到后端 `http://127.0.0.1:8000`。

## 业务模块

| 模块 | 目录 | 业务对象 | 主要字段 |
| --- | --- | --- | --- |
| 站点登记 | `station_register` | 监测站点 | 站点编号、站点名称、所属海域 |
| 水质监测 | `water_quality` | 水质数据 | 监测站点、水温读数、盐度读数 |
| 浮游生物调查 | `plankton_survey` | 浮游生物记录 | 调查站点、网具型号、采样深度 |
| 底栖生物调查 | `benthos_survey` | 底栖生物记录 | 调查站点、底质类型、采样工具 |
| 沉积物分析 | `sediment_analysis` | 沉积物样品 | 采样站点、采样深度、粒度组成 |
| 营养盐监测 | `nutrient_monitor` | 营养盐数据 | 监测站点、硝酸盐浓度、磷酸盐浓度 |
| 赤潮预警 | `red_tide_alert` | 赤潮记录 | 发生海域、优势藻种、藻密度 |
| 海气观测 | `meteorological_obs` | 气象数据 | 观测站点、风速读数、风向数据 |
| 海流测量 | `current_measure` | 海流数据 | 测量站点、流速数据、流向数据 |
| 生物多样性评估 | `biodiversity_index` | 评估记录 | 评估区域、Shannon指数、Simpson指数 |
| 污染源排查 | `pollution_source` | 排查记录 | 排查区域、污染类型、疑似来源 |
| 栖息地制图 | `habitat_map` | 栖息地图层 | 图层名称、覆盖海域、底质类型 |
| 设备部署 | `equipment_deploy` | 设备记录 | 设备编号、设备类型、部署站点 |
| 数据校准 | `data_calibration` | 校准记录 | 仪器编号、校准项目、标准值 |
| 调查航次 | `research_voyage` | 航次档案 | 航次编号、调查海域、起止日期 |
| 模型模拟 | `model_simulation` | 模拟记录 | 模拟主题、模型类型、输入参数 |
| 评价报告 | `assessment_report` | 报告档案 | 报告标题、监测周期、评价海域 |
| 协作单位 | `cooperation_unit` | 协作档案 | 单位名称、协作内容、协作周期 |

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。

## 沉积物复样合批签收

沉积物分析支持把同一航次的主样与认可复样按实际样本整批签收，调查航次凭**航次收样单**核对实际到样。
领域逻辑集中在 `backend/app/services/receipt.py`，台账持久化在 `sample_receipt` 模块（合批收样单、收样责任、结航核对、拆分事件）。

核心规则：

- 样品管在 `sediment_analysis` 记录上使用 `样品编号 / 航次编号 / 样品角色（主样|复样）/ 主样编号` 字段；登记接口兼容 `sample_code / voyage / role / main_code` 等别名。
- 一份主样 + 其认可的一份复样组成一个收样组，在航次**独立收样数**里只计 1；收样单逐管列示两管的签收状态、签收单号与去向（主样→主分析线，复样→留存与平行复核线）。
- 主样与复样必须同航次；按编号凑组时只在本航次内解析，上一航次的同号管会被拒绝（`不能跨航次领取同号管`）。
- 合批签收按管生成签收行；同一申请（相同请求指纹或 `idempotency_key`）重发只回放原单，已签收管引用原签收、**不生成第二次签收**。
- 分组与台账归属冲突（如 R 复份错挂在 S21 主样下、实际应拆回 S22）的组不强行签收，生成 `冲突暂缓` 行和**收样责任单**，责任人优先取执行拆分的实验员。
- 航次 `完成航次`（通用动作或专用完成接口）会先核对收样单、为未清管确保责任单并把航次流转为已完成；责任人在拆分澄清后调用责任单 `continue` 补签收，收样单转为全部交接。
- 合批与拆分都在 SQLite 写事务内提交（`Store.edit_many` 跨模块原子），并发请求由写锁串行化。

主要接口（均返回统一 `{ ok, message, ... }`，业务失败为 HTTP 200 + `ok:false`）：

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/receipts/sheet/{voyage_no}`（或 `/api/receipts/sheet?voyage=`） | 航次收样单：管明细、收样组、独立收样数、责任单 |
| POST | `/api/receipts/batch` | 复样合批签收；体含 `voyage`、`operator`、`groups:[{main,replicates[]}]` 或扁平 `samples/tubes`、`all_voyage`、`idempotency_key` |
| POST | `/api/receipts/split` | 实验员拆管：`{voyage, sample, to_main, operator, remark}` |
| GET | `/api/receipts/batches?voyage=` | 合批收样单台账 |
| GET | `/api/receipts/responsibilities?voyage=&open=true` | 收样责任列表 |
| POST | `/api/receipts/responsibilities/{id}/continue` | 责任继续处理：核对归属后补签收 |
| POST | `/api/receipts/voyage/{voyage_ref}/complete` | 航次完成请求：核对收样单 + 移交责任（`voyage_ref` 可为航次编号或 id） |
| POST | `/api/sediment_analysis/{id}/actions` | 通用动作入口也支持 `{"action":"拆分复样","values":{"to_main":"..."}}`；`完成航次` 动作自动挂接收样核对 |

前端入口：沉积物分析页的「复样合批签收 · 航次收样单」面板（分组申报核对、合批、拆分、责任续办），
调查航次页的「航次收样单 · 完成请求核对」面板（选航次、看独立收样数与责任人、发出完成请求）。

场景回放与核验脚本（仅用标准库，会自启临时后端与临时数据库）：

```bash
cd backend
.venv/bin/python scripts/verify_voy15.py     # 32 项断言：确定性冲突轮 + 并发拆管/签收 + 重发幂等 + 结航责任 + 跨航次守卫
BASE_URL=http://127.0.0.1:8000 .venv/bin/python scripts/stage_voy15.py  # 可选：向运行中的后端登记 voy_v15 起始世界
```
