# 路面检测协作台

检测员协同记录路面裂缝、坑槽和车辙检测数据，分段评定路况等级并核对养护建议。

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
| 路段划分 | `segment` | 路段 | 路段编号、起点桩号、终点桩号 |
| 裂缝记录 | `crack` | 裂缝 | 裂缝编号、裂缝类型、裂缝长度 |
| 坑槽标记 | `pothole` | 坑槽 | 坑槽编号、坑槽面积、坑槽深度 |
| 车辙测量 | `rut` | 车辙 | 车辙编号、车辙深度、车辙宽度 |
| 路况评级 | `grade` | 路况评级 | 评级编号、路段编号、评定等级 |
| 养护方案 | `repair` | 养护方案 | 方案编号、病害类型、处置措施 |
| 纹理检测 | `texture` | 纹理 | 纹理编号、构造深度、摩擦系数 |
| 弯沉检测 | `deflection` | 弯沉 | 弯沉编号、弯沉数值、加载轴重 |
| 芯样采集 | `core` | 芯样 | 芯样编号、采集位置、芯样直径 |
| 标线评估 | `marking` | 标线 | 标线编号、标线类型、逆反射值 |
| 排水设施 | `drainage` | 排水设施 | 设施编号、设施类型、堵塞程度 |
| 材料取样 | `material` | 材料取样 | 取样编号、材料类型、取样日期 |
| 接缝检查 | `joint` | 接缝 | 接缝编号、接缝类型、嵌缝料状态 |
| 日常巡查 | `patrol` | 巡查 | 巡查编号、巡查路线、巡查日期 |
| 抗滑检测 | `skid` | 抗滑检测 | 检测编号、摆式摩擦值、检测速度 |
| 平整度测量 | `roughness` | 平整度 | 测量编号、IRI值、测量长度 |
| 桥面检测 | `bridge` | 桥面 | 桥面编号、桥面铺装、伸缩缝状态 |
| 气候记录 | `climate` | 气候 | 记录日期、气温读数、降水量值 |
| 完工验收 | `accept` | 完工验收 | 验收编号、养护方案、验收日期 |
| 费用台账 | `budget` | 费用台账 | 台账编号、费用类别、发生金额 |

## 芯样批量分样（送检 + 留样同批）

芯样采集新增「同一转运批次同时安排送检与留样」的批量分样能力，分样结果逐根回写到
材料取样待收清单，实验室按分样交接回执逐个子样确认实收。

- 领域服务：`backend/app/services/split.py`（`CoreSplitService`），路由：`backend/app/routers/split.py`。
- 子样以 `material` 集合中 `记录类别 == "芯样子样"` 的行落地，携带稳定 `子样编号`、
  `身份键=(批次号, 上游芯样编号, 用途)`、上游芯样编号、需求/安排/交接/实收长度、
  交接回执号、接收编号、待复核差额、待补采长度与生命周期状态。
- 不变量：
  - 同 `批次号` 重复提交按身份键 upsert，不新增子样；已接收子样的 `子样编号`/`接收编号` 冻结；
  - 每根芯样已交接长度合计 ≤ `实测长度`，超容量的交接被拒绝（`CAPACITY_EXCEEDED`），
    可将该用途延后并登记 `待补采长度` 与数量依据；
  - 已收长度（`实收长度`）与待复核差额（`交接长度 - 实收长度`）分别记账、分别核对。
- 主要接口（均返回 `{ok, message, ...}`，业务拒绝为 HTTP 200 + `ok:false`）：
  - `POST /api/core/split/submit` 报送/幂等重提批次（`{批次号, 提交人, items:[{芯样编号,用途,需求长度,安排长度,实测长度}]}`）
  - `GET  /api/core/split/overview` 批次、子样台账与逐芯样长度核对
  - `GET  /api/core/split/batches/{ref}`、`GET /api/core/split/subsamples`
  - `POST /api/core/split/subsamples/{id}/handover` 形成交接回执（body 可带 `长度`、`策略=partial`）
  - `POST /api/core/split/subsamples/{id}/receive` 实验室确认接收（body 可带 `实收长度`）
  - `POST /api/core/split/subsamples/{id}/defer` 延后并登记待补采
  - `POST /api/core/measure` 更正芯样实测长度（如 C12 由 100 更正为 90）
- 前端：`芯样采集` 页的 `CoreSplitPanel`（办事员报送/重提/核对）与 `材料取样` 页的
  `MaterialReceiptPanel`（实验室交接/接收/延后），共享 `components/SubsampleActions.vue`。
- 验收脚本式测试：`backend/tests/test_core_split.py`（含 C11/C12 90mm 双顺序、幂等、
  编号稳定、差额核对与 HTTP 用例）。

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。
