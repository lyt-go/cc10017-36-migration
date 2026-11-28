# 岩土工程勘察数据管理系统

岩土工程师、钻探技师和试验员共同管理勘察钻孔数据，记录岩土样品试验结果，核验地层分层后按勘察规范编制报告。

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
| 项目登记 | `project_register` | 勘察项目 | 项目编号、项目名称、工程地点 |
| 钻孔记录 | `borehole_record` | 钻孔档案 | 钻孔编号、所属项目、钻孔深度 |
| 地层划分 | `stratum_layer` | 地层记录 | 所属钻孔、层序编号、层底深度 |
| 土样采集 | `soil_sample` | 土样档案 | 样品编号、取样钻孔、取样深度 |
| 室内试验 | `lab_test` | 试验记录 | 试验编号、样品编号、试验项目 |
| 原位测试 | `in_situ_test` | 测试记录 | 测试编号、测试钻孔、测试类型 |
| 岩样鉴定 | `rock_sample` | 岩样档案 | 岩样编号、取样钻孔、岩石名称 |
| 水文观测 | `groundwater_obs` | 水文记录 | 钻孔编号、初见水位、稳定水位 |
| 钻探日志 | `drilling_log` | 钻探记录 | 钻孔编号、钻进回次、进尺深度 |
| 测绘布点 | `survey_point` | 测点档案 | 测点编号、所属项目、坐标X |
| 剖面图编绘 | `profile_section` | 剖面资料 | 剖面编号、所属项目、剖面起点 |
| 承载力分析 | `bearing_capacity` | 分析结果 | 分析对象、持力层深度、承载力特征值 |
| 物探测试 | `seismic_survey` | 物探数据 | 测线编号、测试方法、测线长度 |
| 参数统计 | `parameter_stat` | 统计成果 | 统计范围、参数名称、样本数量 |
| 勘察报告 | `survey_report` | 报告编制 | 报告编号、所属项目、报告章节 |
| 质量审查 | `quality_check` | 审查记录 | 审查对象、审查类型、审查标准 |
| 仪器标定 | `equipment_calib` | 标定记录 | 仪器名称、仪器编号、标定日期 |
| 数据归档 | `data_archive` | 归档档案 | 归档对象、归档类型、数据量 |

## 约定

- 全部模块共享前端工作台和一套资源路由。各模块的业务规则位于 `backend/app/services/`。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。

## 时刻取证与仪器标定凭据核验

室内试验的存量「试验日期」只有日历日、没有时分和时区，迁移后保留**日期精度**
（`发生精度=date`），不虚构明确发生时刻；补报数据带 ISO-8601 偏移量时才生成
**明确时刻**（`发生精度=instant`），统一换算为 UTC 存储，反复导入只确认一次、
跨时区换算不重复偏移。专用工作流接口挂在 `/api/temporal` 下（不占用通用 18 模块
资源路由）：

| 接口 | 作用 |
| --- | --- |
| `POST /api/temporal/lab-test/migrate` | 存量试验日期迁移（幂等，重复执行只跳过） |
| `POST /api/temporal/lab-test/supplementary-import` | 试验员补报带时区时刻（按试验编号去重，只确认一次） |
| `GET  /api/temporal/lab-test/{id}/occurrence` | 回查发生时刻、精度与原始字符串 |
| `POST /api/temporal/calibration/credentials` | 登记并确认标定凭据（含明确生效窗口，如 09:00–17:00） |
| `POST /api/temporal/calibration/credentials/amend` | 发待确认更正（拟缩小准用范围，不撤销旧证） |
| `POST /api/temporal/calibration/credentials/{id}/confirm` | 确认更正版（确认后才替换旧版） |
| `GET  /api/temporal/reports/{id}/trace` | 历史报告仪器关联回查（原标定记录不可无证替换） |
| `POST /api/temporal/reviews` | 提交报告复核：消费凭据，受理后把认可设备版本回写报告复核入口 |
| `GET  /api/temporal/reviews` | 复核台账查询 |

核验规则：

- 只有 `confirmed` 凭据且生效窗口**闭区间覆盖**试验 UTC 时刻（含 09:00、17:00
  边界）才能作为正式准用依据；`pending` 更正不参与准用判断，旧确认版继续有效。
- 日期精度记录只能按天做参考性核对（`date_only`），复核状态为「待补证」，
  未明确覆盖试验发生时刻的证据不能认作新的正式准用依据。
- 历史已发布报告的仪器关联保留在 `equipment_calib` 原记录中可回查，新复核不能
  无证替换；受理后认可的凭据编号与设备版本回写到 `survey_report.复核入口`。
- 前端「时刻取证核验」页（`/temporal-evidence`）提供迁移、凭据登记/更正、补报
  导入与复核提交的完整操作界面。
