# 定期论文概览：历史表格化 + 手动回刷

日期：2026-08-13
范围：`pages/discover.py`、`assets/dashAgGridComponentFunctions.js`、`tests/`

## 背景

「定期论文概览」页（`/discover`）当前用卡片展示两类任务视图（「待办」/「历史」），历史卡片占位过多。同时缺少手动补回历史遗漏待办的能力 —— 目前仅在页面加载时自动补生成最近 30 个工作日的待办。

两个改动：

1. 「历史」视图从卡片改为表格展示，减少占用。
2. 新增手动「回刷」按钮，可按自定义天数补生成缺失的历史待办；已完成（`completed`）/ 已跳过（`skipped`）的任务保持不动。

## 决策记录

| 决策点 | 结论 |
|---|---|
| 回刷范围 | 可自定义天数（输入框），默认 90，上限 3650 |
| 跳过任务处理 | 保留不动（回刷只插入缺失的 `pending`） |
| 表格化范围 | 仅「历史」视图；「待办」视图保留卡片（带完成/跳过按钮） |
| 表格组件 | `dash-ag-grid`（已在依赖中，与 library 页一致） |

## 1. 手动回刷历史待办

### UI

在页面头部视图切换 `RadioItems` 旁新增一组控件：

- `discover-backfill-days` — `dcc.Input(type='number', value=90, min=1, max=3650, step=1)`
- `discover-backfill-btn` — `dbc.Button('回刷历史待办')`
- `discover-backfill-alert` — 结果提示区

### 回调 `handle_backfill`

- 校验天数：必须是整数且落在 `[1, 3650]`；非法则弹 warning，不改数据。
- 调用 `ensure_recent_tracking_tasks(limit=days)` —— 复用现有函数，**不改 core**。
- 返回 `refresh + 1`（触发 stats + 列表重渲染）与提示：
  - 有新增：`已回刷，新增 X 个待办`
  - 无新增：`无新增，历史待办已是最新`

> 复用依据：`ensure_recent_tracking_tasks(today, limit)` 已接受任意 `limit`；`recent_scheduled_dates(limit=N)` 生成最近 N 个工作日；`create_tracking_tasks_if_missing` 用 `on_conflict_do_nothing((source_key, scheduled_date))` 只插入缺失行并返回 `rowcount`。因此「只补缺失、不动已有 completed/skipped」语义天然成立，需求 2 纯 UI + 回调，零 core 改动。

## 2. 历史任务表格化

- 只改「历史」视图；「待办」视图保留卡片（含完成/跳过按钮），`_build_task_item` 仅服务于待办。
- 新增静态 `dag.AgGrid(id='discover-history-grid')`，列：

| 列名 | field | 宽度 |
|---|---|---|
| 检查日期 | `scheduled_date` | ~110 |
| 目标日期 | `source_date` | ~110 |
| 状态 | `status`（`TrackingStatusBadge`） | ~90 |
| 处理时间 | `handled_at` | ~130 |
| 外链 | `source_url`（`SourceLink`） | flex 1 |

- `dashGridOptions`：`pagination`（pageSize 20）、`sortable`、`rowHeight ~40`、`getRowId`（`params.data.id.toString()`）。

### 新增 JS 渲染器（`assets/dashAgGridComponentFunctions.js`）

- `TrackingStatusBadge`：`completed → 已完成/success`，`skipped → 已跳过/secondary`。
- `SourceLink`：渲染 `<a href=source_url target=_blank rel=noopener noreferrer>` 文本「打开外链」。

## 3. 数据流与错误处理

- 回刷 → `ensure_recent_tracking_tasks` 返回插入数 → 自增 `discover-refresh` → 触发 `refresh_dashboard` 重算 stats（待处理/逾期）与当前视图列表。
- 非法天数 / 非数字输入 → warning alert，数据不动。
- 回刷 0 新增 → info 提示，不报错。

`refresh_dashboard` 回调扩展：按 `view_mode` 切换两个容器的显隐并喂数据 —— `history` 时给 `discover-history-grid.rowData` 喂行、隐藏卡片容器；`pending` 时反之。任务行数据已由 `TrackingTask.to_dict()` 提供所需字段（`scheduled_date`、`source_date`、`source_url`、`status`、`handled_at`、`id`）。

**布局落位**：`discover-history-grid` 与现有卡片容器 `discover-task-list` 作为兄弟节点放在同一个 `dbc.Col(xs=12, lg=8)` 内；两者通过 `dcc.Loading` 之外的显隐 `style`（`display: none/block`）互斥显示，不新增列结构。

## 4. 测试

- 单测 `ensure_recent_tracking_tasks` 自定义 `limit`：给定 `limit=N` 只生成 N 个工作日待办；重复调用幂等（行数不重复）。
- 单测「保留状态」：对已 `completed`/`skipped` 的 `scheduled_date` 再次回刷，状态不变（`on_conflict_do_nothing` 保证）。
- JS 渲染器靠手动跑 app 目检，不写自动测试。
