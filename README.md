# 生态巡护协同台

保护站、巡护员和管理局协同记录巡护路线、上报动植物观测、跟踪违法线索、评估栖息地变化并进行年度统计归档。

这是一个前后端分离的管理平台：前端 Vue 3 + Vite + TypeScript，后端 FastAPI（Python）。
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
| 巡护路线 | `patrol_route` | 路线 | 路线名称、覆盖区域、路线长度 |
| 物种观测 | `observation` | 观测记录 | 观测物种、观测数量、发现位置 |
| 违法线索 | `illegal_clue` | 线索 | 线索编号、违法类型、发现地点 |
| 栖息地评估 | `habitat` | 评估记录 | 评估区域、植被覆盖率、水源情况 |
| 红外相机 | `camera_trap` | 相机 | 相机编号、安装位置、安装日期 |
| 样本采集 | `sample` | 样本 | 样本编号、样本类型、采集地点 |
| 突发事件 | `incident` | 事件 | 事件类型、发生地点、发生时间 |
| 社区共管 | `community` | 共管记录 | 社区名称、共管区域、共管事项 |
| 装备管理 | `equipment` | 装备 | 装备名称、型号规格、配备人员 |
| 培训管理 | `training` | 培训记录 | 培训主题、培训对象、培训日期 |
| 气象记录 | `meteorology` | 气象数据 | 记录站点、气温、降水量 |
| 防火监测 | `fire_prevention` | 监测记录 | 监测区域、监测方式、火险等级 |
| 访客管理 | `tourism` | 访客 | 访客姓名、到访日期、到访区域 |
| 科研合作 | `research` | 合作项目 | 项目名称、合作单位、研究方向 |
| 种质保存 | `seed_bank` | 保存记录 | 物种名称、采集地点、采集数量 |
| 资金使用 | `funding` | 资金单 | 资金编号、资金来源、拨付金额 |
| 年度报告 | `report` | 报告 | 报告年份、报告类型、报告内容 |
| 志愿者管理 | `volunteer` | 志愿者 | 姓名、专业背景、服务领域 |
| 疫病监测 | `disease` | 监测记录 | 监测物种、疑似症状、样本送检 |
| 植被恢复 | `restoration` | 恢复记录 | 恢复区域、恢复面积、种植物种 |

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 每个业务模块的领域逻辑位于 `backend/app/services/`。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。

## 拨付汇总修复：拨付差错待核联 / 同号更正 / 资金分卷

年度报告与资金使用共用同一份拨付汇总（`backend/app/services/funding_reconcile.py`）。
旧实现直接 `float(拨付金额)`，一笔手写中文金额（如「十二万元」）无法解析就会让
`/api/cross/report/{id}/summary` 整体报错，其他有效拨付也读不到。修复后：

- 金额统一按**万元小数口径**解析（`backend/app/services/amounts.py`，接受 `12.01`、`12.01万元`、
  `120,100元`、千分位）；无法解析的金额（中文手写、描述性文本等）不抛错、不按 0 元计入，
  而是开立一张**拨付差错待核联**（`DH-2026-xxxx`），永久保留原异常原因。
- 有效凭证继续计入可核合计；未核准的更正只单列「待核拟正金额」，不进合计；
  核准后的更正小数金额替代原凭证口径，每张凭证最多贡献一个金额，不重复叠加。
- **同号更正重复提交只记一次**：按更正凭据编号去重（无编号时按同凭证+同金额+同凭据去重），
  重复请求返回原记录并标记 `duplicate: true`。
- 每次核对 / 分卷签发 / 报告发布都固化一条**不可变核对版本**（`HC-2026-xxxx`，含当时有效合计、
  待核原因与实际采用凭证）；已签发分卷固定签发瞬间的取数版本，后到的更正只产生新版本。
- 坏项未办结时可先签发**仅覆盖已核凭证**的资金分卷（如 0.01 万元独立凭证先供项目组对账），
  坏项始终保留在资金使用待核联；更正核准并重送后，两笔范围最终核对为 `12.01 + 0.01 = 12.02` 万元。
- 报告执行「审定发布」时，报告记录写入 `funding_publish_basis`，可查看实际采用的拨付凭证与更正凭据。

主要接口（均返回 `{ ok, message, ... }`）：

```text
GET  /api/cross/report/{id}/summary          年度报告跨模块汇总（funding 为修复后的拨付汇总）
GET  /api/cross/report/{id}/funding          报告使用的同一份拨付汇总
GET  /api/cross/report/{id}/pending-slips   原报告核对发现的待核联（资金使用据此找坏项）
POST /api/cross/report/{id}/recheck          更正通过后重送核对，生成新版本

GET  /api/funding/reconciliation?scope_ids=1,2   拨付汇总（有效合计/待核联/旧版本）
POST /api/funding/reconciliation/check           执行核对并留档 {scope_ids, report_id, note}
GET  /api/funding/slips?open_only=true          拨付差错待核联列表（资金复核入口）
GET  /api/funding/slips/{slip_id}               待核详情（原原因/更正/轨迹/历次观察）
POST /api/funding/slips/{slip_id}/corrections    提交更正 {correction_no, amount, credential}（同号去重）
POST /api/funding/corrections                   直接按资金单提交更正 {funding_id, ...}
POST /api/funding/corrections/{id}/approve      核准更正
POST /api/funding/corrections/{id}/reject       驳回更正
POST /api/funding/volumes/preview               分卷签发预检 {scope_ids, title}
POST /api/funding/volumes                      编制并签发分卷（固定取数版本）
GET  /api/funding/volumes                      分卷列表
GET  /api/funding/volumes/{id}                 分卷详情（覆盖凭证/排除坏项）
```

前端页面与入口：

- 年度报告列表每行「汇总核对」→ `/report/:reportId/funding`（报告资金汇总页，
  含可核合计、待核联卡片、旧核对版本、发布采用依据、重送/发布按钮）；
- 待核联卡片「进入待核详情页」→ `/funding/pending/:slipId`（原待核原因、提交同号更正、
  核准、重送核对、处理轨迹）；
- 侧边栏「拨付复核与分卷」或资金使用页头部按钮 → `/funding-review`
  （待核队列、更正核准、本期整卷待补清单、分卷预检与部分签发）。

回归测试：`backend/tests/test_funding_reconcile.py` 用「十二万元坏凭证 + 0.01 万元独立凭证」
完整复现并校验：接口不再报错、首次有效合计 0.01、同号更正只记一次、未核准前可签 0.01 部分分卷、
坏项始终留待核、核准重送后最终 12.02 且原原因与旧合计保留、发布凭据可查。

