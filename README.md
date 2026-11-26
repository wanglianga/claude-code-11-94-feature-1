# 退役电池包收货与安全放行 · 储能站温升告警处置与客户复电

面向拆解中心的收货、隔离、拆解、检测、安全放行、仓库拣货与下游签收一体化应用，
并覆盖储能站 R1 模组温升告警的现场处置到客户复电链路。
技术栈：**Vue 3 + Vite（前端）**、**FastAPI + SQLAlchemy（后端）**、**PostgreSQL（数据库）**。

---

## 1. 业务能力与规则落地

| 需求点 | 实现位置/行为 |
| --- | --- |
| 每包唯一序列号；重复扫码只返回原收货单 | `services/receiving.py::receive_pack`，响应字段 `duplicated=true` |
| 收货单显示隔离位、责任班组、未完成前置项 | 收货单与包列表均返回 `pending_preconditions`（碰撞/浸水未复检、热事件未结案、缺隔离位/班组） |
| 整批隔离 vs 单包隔离 | `freeze_batch` / `quarantine_pack`；整批冻结挡住同车所有包，单包隔离仅冻结风险包 |
| 双方见证扫码建立包→模组父子关系 | `services/dismantling.py::link_module`，两名见证者必须不同 |
| 重贴标签保留旧号、操作者、时间，两人分别确认 | `label_history` 表 + `relabel` 两阶段接口（发起→第二人确认生效） |
| 无法确认父子关系的模组隔离待核 | `register_unknown_module`：`pack_id=NULL、unknown_parent=true`，工单挂起，**绝不自动归到最相似序列号** |
| BMS 正常不能抵消碰撞/浸水历史 | `services/safety.py::echelon_blockers` 明确提示该原则，必须有复检合格回执 |
| 校准过期 / 绝缘失败 / 热事件未结案禁止梯次利用 | 同上函数的硬门禁，任一命中即 409 拒绝 |
| 8 种状态互不混淆 | `enums.PackStatus`：接收、隔离、拆解、待检、待审批、可复用、待回收、已出库 |
| 退回补检后旧放行单失效 | `_void_active_approvals`：旧单 `voided`，待拣货单 `corrected`，已通知买家收到更正通知 |
| 仓库只能按已批准去向拣货 | `warehouse.pick` 校验放行单有效性并沿父子链重新校验 |
| 出库单限数量、用途、收货人 | 梯次利用批准时自动生成 `outbound_orders`，超限量出库被拒绝 |
| 买家拒收只能退回隔离待复核 | `sign_off(rejected)`：包回到 `quarantined+frozen`，不自动回可用库存 |
| 装车货物不能删除，只能召回/退运 | `recall_or_return`，历史出库单与审计日志保留 |
| 数量核对：放行/拆出/称重/已发差额未解释阻止结清 | `compute_reconciliation` + `close_batch`（409 `reconciliation_blocked`） |
| 单包策略下每次拆分/换标/出库沿父子链重校验 | `revalidate_parent_chain` 在拣货、装车前强制执行 |
| 全链路留痕 | `audit_logs` 表 + `/api/audit/logs` |

### 样例 L-7（种子数据自动播种）

- **P-1**：碰撞记录（COL-2026-001）且未复检；**P-2 / P-3 / P-4**：身份链完整、检测合格、无共同热事件。
- 前端「L-7 场景」页或 `POST /api/scenario/l7/compare` 可对比两种策略（仿真在独立事务中回滚，不污染真实数据）：
  - 整批冻结：P-1~P-4 全部不可放行，待拣货单 0、买家通知 0；
  - 单包隔离：P-2/P-3/P-4 先放行（3 张拣货单、3 条买家通知）；P-3 收到迟到浸水回执后仅暂停 P-3，旧放行单失效、拣货单更正、买家收更正通知，P-2/P-4 继续流转；P-1 拆解发现失配重贴标签 → 模组 `M-UNKNOWN-9` 隔离待核、工单挂起。

### 储能站温升告警处置与客户复电（R1 模组温升）

种子数据预设站点 **S1**：关键回路（医院通信/控制）**40kW**、可延后辅助负荷 **6kW**，总负荷 **46kW**；
两条直流支路 **R1/R2 各 50kW** 额定、备用机组 **G1 60kW** 额定，均按设备规程保留 **20% 容量余量**（允许上限 R2/G1 分别为 **40/48kW**）；机组切换 **12 分钟**，关键回路可承受中断 **15 分钟**。

| 需求点 | 实现位置/行为 |
| --- | --- |
| 站方记录告警与支路拓扑 | `POST /api/station/incidents`，事件号 `INT-2026-NNN`，写入告警读数、来源与拓扑说明 |
| 两种供电方式容量核算 | `POST /api/station/plans/compare`：方案A（隔离 R1、切 6kW，R2 带 40kW，余量 0）；方案B（停开两电池支路、切机组带 46kW，上限 48kW，中断 12min） |
| 不得按“50kW 额定值足够”合闸 | `naive_rated_check.allowed=false`；隔离/合闸门禁按 `额定 × (1−20%)` 校验并要求**已确认**实时读数 |
| 任何方案不得突破余量 | `select_plan`（不可行方案/中断超限 409）、`transition_branch`（`capacity_exceeded` 409） |
| 切换操作关联许可/读数/责任人/通知 | `POST /api/station/switches`，缺任一即 409（`permit_missing`/`reading_unconfirmed`/`notification_missing`）；许可一次性（执行后转 `closed`） |
| 复测判为传感器故障 | `POST /api/station/reviews`：撤回召回候选（`withdrawn`）但保留告警与事件；不冻结同批 |
| 确认模组异常 | 同批 `B-M-2026-01` 未装件全部冻结，保留召回候选 |
| 拆下件指回原槽位 | `ModuleReplacement` + 库存件 `status=removed, slot_code=R1-S07` |
| 替换件迟到 | `POST /api/station/replacements` `late=true` → 显示临时供电责任（原因/责任人） |
| 业主确认供电方案 | `POST /api/station/owner-confirmations`（仅 owner 角色），且不能替代工程复测 |
| 客户复电门禁 | `POST /api/station/restore`：需 工程复测合格 + 业主确认 + 方案切换完成 + 合闸后已确认计量 |
| 辅助负荷恢复时点 | 复电完成且 R1 复投后，46kW 在 R1+R2 合计 80kW 上限内才允许 `restore_auxiliary` |

前端「储能站处置」页（`/station`）按处置链路分区展示：支路容量表、两种方案核算与反例、实时计量、许可/通知、切换操作、厂家复核与库存冻结、更换/复测、业主确认、复电阻塞项与审计轨迹。

---

## 2. 测试账号（种子数据，无密码，登录后请求自动带 `X-Username` 头）

| 账号 | 姓名 | 角色 | 班组 |
| --- | --- | --- | --- |
| `u_receiver` | 王接收 | 接收员 receiver | 收货一班 |
| `u_dismantler` | 李拆解 | 拆解员 dismantler | 拆解一班 |
| `u_dismantler2` | 赵拆解 | 拆解员 dismantler（双见证/换标第二人） | 拆解二班 |
| `u_safety` | 陈安全 | 安全工程师 safety | 安全工程组 |
| `u_warehouse` | 孙仓储 | 仓库 warehouse | 仓储班 |
| `u_downstream` | 周买家 | 下游买家 downstream | 华东储能公司 |
| `u_admin` | 管理员 | 中心管理员 admin | 中心管理组 |
| `u_station` | 钱值班 | 储能站运行 station_ops | 储能站运行班 |
| `u_manufacturer` | 吴厂家 | 电池厂家 manufacturer | 电芯厂质量部 |
| `u_installer` | 郑安装 | 安装人员 installer | 现场安装队 |
| `u_owner` | 冯业主 | 业主 owner | 医院后勤处 |

种子检测设备：`DEV-OK`（校准有效 1 年）、`DEV-EXPIRED`（校准已过期 30 天，用于验证门禁）。

---

## 3. 一键启动（Docker Compose）

```bash
cd /workspace/94-feature-1
docker compose up --build
```

- 前端：http://localhost:8080
- 后端 API：http://localhost:8000
- 交互式 API 文档（Swagger UI）：http://localhost:8000/docs
- 首次启动自动建表并播种 L-7 场景与储能站 S1 数据。

---

## 4. 本地开发启动（容器内预装运行时方式）

### 4.1 后端

```bash
cd backend
/opt/python-3.12/bin/python3 -m venv .venv
.venv/bin/pip install -i https://pypi.tuna.tsinghua.edu.cn/simple -r requirements.txt
# 数据库指向本机 PostgreSQL（预装库 ccdev，或自建 battery_demo）
export DATABASE_URL="postgresql+psycopg2://ccdev:ccdev@127.0.0.1:5432/battery_demo"
.venv/bin/uvicorn app.main:app --reload --port 8000
```

服务启动时自动 `create_all` 建表并播种；Swagger UI：http://127.0.0.1:8000/docs。

### 4.2 前端

```bash
cd frontend
/opt/node-22/bin/npm install --registry=https://registry.npmmirror.com --cache=./.npm-cache
/opt/node-22/bin/npm run dev      # http://127.0.0.1:5173 ，/api 已代理到 8000
# 生产构建/预览
/opt/node-22/bin/npm run build && /opt/node-22/bin/npm run preview   # http://127.0.0.1:8080
```

---

## 5. 验证方式

### 5.1 自动化测试（44 个用例）

```bash
cd backend
# 先建测试库：psql -h 127.0.0.1 -U ccdev -d ccdev -c "CREATE DATABASE battery_test;"
DATABASE_URL="postgresql+psycopg2://ccdev:ccdev@127.0.0.1:5432/battery_test" \
  .venv/bin/python -m pytest tests/ -v
```

覆盖（原 27 例）：重复扫码、收货单前置项、整批/单包隔离、出库包只能召回、角色鉴权、双见证、同人见证拒绝、未知模组隔离与工单挂起、换标两人确认与留痕、碰撞/浸水 BMS 不可抵消、复检解除、校准过期、绝缘失败、热事件结案、退回补检失效与下游更正、拒收回隔离、召回退运、数量核对阻截结清、L-7 双策略对比与回滚无污染。

储能站新增 17 例（`tests/test_station.py`）：方案容量核算与“50kW 额定看似够但禁止合闸”反例、隔离未切除辅助负荷被容量门禁拦截、未确认读数不得合闸、切除→确认 40kW→隔离 R1、许可/读数/责任人/通知缺一即拒且许可一次性、机组方案 46kW/48kW 带载与超限拦截、切换中断超 15 分钟拒选、传感器故障撤回召回但保留告警且不冻结同批、确认模组异常冻结同批并拒绝领用冻结件、更换后拆下件指回原槽位、业主签字不能替代复测、告警支路无复测不得复投、替换件迟到显示临时供电责任、方案 A 全流程复电与辅助负荷恢复时点、仅 R2 在线时禁止恢复辅助负荷、角色鉴权。

### 5.2 命令行演示

```bash
DATABASE_URL="postgresql+psycopg2://ccdev:ccdev@127.0.0.1:5432/battery_demo" \
  .venv/bin/python demo_l7.py
DATABASE_URL="postgresql+psycopg2://ccdev:ccdev@127.0.0.1:5432/battery_demo" \
  .venv/bin/python demo_station.py      # 用 46kW 负荷核对两种供电方式并跑通方案 A 复电
```

### 5.3 界面手工验证路径

L-7（原功能）：

1. 用 `u_receiver` 登录，在「收货/隔离」页扫码收一包并再次扫同一序列号 → 提示返回原收货单；
2. 「L-7 场景」页点击运行仿真，对比两种策略的可放行包、待拣货单、买家通知；
3. 切 `u_safety`：查看 P-1 门禁（碰撞未复检）→ 对 P-2 批准梯次利用（自动生成出库单与买家通知）；
4. 切 `u_warehouse`：拣货 → 装车；切 `u_downstream`：拒收 → 回「收货/隔离」确认包回到隔离冻结；
5. 「仓库/核对」页对 L-7 尝试结清 → 存在差额时被阻止，填写解释后可结清。

储能站温升告警（本题）：

1. 用 `u_station` 登录，在「储能站处置」页点击“记录告警与支路拓扑”（或事件已存在则直接选中）；
2. 查看两种供电方式核算：方案A 40/40kW（余量 0）、方案B 46/48kW、中断 12 ≤ 15 分钟；红字提示“50kW 额定看似够但禁止合闸”；
3. 选方案A → 记录 `处置前 46kW` 已确认读数 → 签发“切除辅助负荷”许可、记录通知 → 执行切除；再记录 `切除辅助后 40kW` 已确认读数 → 签发“隔离 R1”许可 → 执行隔离 R1；
4. （反例验证）若把读数标记为“未确认”或未切除辅助负荷就尝试隔离 R1，会被 409 拦截（容量/读数门禁）；
5. 切 `u_manufacturer`：判“传感器故障”→ 召回候选撤回且告警保留；或判“模组异常”→ 同批 `M-SP-01/02/03` 变为冻结；
6. 切 `u_installer`：登记替换件 `M-XB-01`（可勾选“替换件迟到”观察临时供电责任）→ 提交工程复测；
7. 切 `u_owner`：确认方案A；回到 `u_station` 尝试复电：无复测时被阻止，复投 R1 并记录 `复投后` 已确认读数后复电成功；再执行“恢复辅助负荷”。

---

## 6. 实际执行过的验证结论（本工作区）

- ✅ `pytest tests/`：**44 passed**（PostgreSQL `battery_test` 库，真实 PG 18 而非 SQLite）。其中新增储能站用例 17 个全部通过。
- ✅ `demo_l7.py`（原功能回归）：整批冻结可放行 `[]`、拣货单 0、通知 0；单包隔离初始放行 `['P-2','P-3','P-4']`、拣货单 3、通知 3；P-3 迟到浸水后拣货 `blocked`、更正通知 1 条、P-2/P-4 继续流转；P-1 失配模组 `M-UNKNOWN-9` 为 `quarantine_review` 且 `pack_id=None`，工单关闭被阻止。
- ✅ `demo_station.py`：方案A 承载 40/40kW（关键负荷持续满足、余量 0）、方案B 46/48kW、中断 12 分钟；反例 `naive_rated_check.allowed=False`；实际执行“切除→隔离 R1→确认模组异常（同批 3 件冻结）→换件→复测 pass→业主确认→复投 R1→复电”；拆下件 `M-R1-07` 状态 `removed` 且槽位仍为 `R1-S07`；`power_restored=True`、辅助负荷保持切除待恢复。
- ✅ HTTP 端到端抽验（uvicorn 实跑，独立库 `battery_e2e`）：记录告警→核算（40/48）→选定方案A→切除→确认 40kW→隔离 R1（R1=isolated, R2=connected, G1=standby）→复核 `module_anomaly`/`sensor_fault` 召回候选切换→业主确认→无复测时复电 409（含“业主签字不能代替复测”）→替换件迟到显示临时供电责任→换件→复测 pass→复投 R1→复电 200→恢复辅助 200；审计日志 22 条站务记录。
- ✅ 前端 `npm run build` 构建成功（含 `Station` 页面产物）；`vite preview`（8080）HTTP 200，且 `preview` 已配置 `/api` 代理到后端（`GET /api/station/overview` 经 8080 正常返回）。
- ⚠️ 当前容器未安装 docker CLI，`docker compose up --build` 配置已交付但**未在本容器内实际执行**；在具备 Docker 的环境中可直接一键启动。

---

## 7. 目录结构

```
94-feature-1/
├── docker-compose.yml          # 一键启动 db + backend + frontend
├── backend/
│   ├── Dockerfile / entrypoint.sh
│   ├── requirements.txt
│   ├── demo_l7.py              # L-7 命令行演示
│   ├── demo_station.py         # 储能站温升告警处置与复电演示
│   ├── app/
│   │   ├── main.py             # FastAPI 入口（异常处理/CORS/建表播种）
│   │   ├── models.py           # SQLAlchemy 模型（含 station_* 处置域模型）
│   │   ├── enums.py            # 包状态与储能站处置枚举
│   │   ├── seed.py             # 账号/设备/L-7/站点 S1 种子
│   │   ├── services/           # 收货、拆解、安全放行、仓库、L-7 仿真、station 处置
│   │   └── routers/            # API 路由（含 /api/station/*）
│   └── tests/                  # pytest 44 例（含 test_station.py 17 例）
└── frontend/
    ├── Dockerfile / nginx.conf
    └── src/views/              # 收货、拆解、检测台、安全审批、仓库、下游签收、储能站处置、L-7、审计
```
