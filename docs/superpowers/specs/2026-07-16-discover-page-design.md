# 定期论文概览页面 — 设计文档

**日期**: 2026-07-16
**状态**: 待审阅

---

## 1. 概述

在现有论文管理系统中新增「定期论文概览」页面（`/discover`），嵌入 `papers.cool` 供用户浏览和筛选论文，同时提供轻量浏览记录标记和一键添加到论文库的能力。

## 2. 数据模型

### 2.1 新表: `browsed_papers`

| 字段 | SQLAlchemy 类型 | DB 类型 | 说明 |
|---|---|---|---|
| `id` | `Integer, primary_key, autoincrement` | INTEGER | 自增主键 |
| `title` | `Text` | TEXT | 论文标题（可为空，仅浏览标记时） |
| `arxiv_id` | `String(50)` | VARCHAR | arXiv ID |
| `doi` | `String(200)` | VARCHAR | DOI |
| `source_url` | `Text` | TEXT | papers.cool 或其他来源 URL |
| `notes` | `Text` | TEXT | 用户随手备注 |
| `added_to_library` | `Boolean, default=False` | BOOLEAN | 是否已入库 |
| `paper_id` | `Integer, ForeignKey('papers.id'), nullable` | INTEGER | 关联的论文 ID |
| `created_at` | `DateTime, default=utcnow` | TIMESTAMP | 浏览时间 |

`paper_id` 是可选外键。当用户从浏览记录「添加到论文库」后，写入对应的 `Paper.id` 并置 `added_to_library=True`。

### 2.2 CRUD 操作（写入 `core/db.py`）

```python
def add_browsed_paper(title=None, arxiv_id=None, doi=None,
                      source_url=None, notes=None) -> BrowsedPaper:
    """创建浏览记录"""

def list_browsed_papers(limit=20) -> List[dict]:
    """按 created_at DESC 返回最近浏览记录"""

def mark_added_to_library(browsed_id: int, paper_id: int) -> bool:
    """更新 added_to_library=True + paper_id"""

def delete_browsed_paper(browsed_id: int) -> bool:
    """删除浏览记录（不影响已关联的 Paper）"""
```

### 2.3 数据库迁移

`init_db()` 中调用 `Base.metadata.create_all()` 会自动创建新表。如果旧库已有 `papers` 表，新表也会被创建，无需 ALTER TABLE。

---

## 3. 页面布局 (`pages/discover.py`)

路由: `/discover`，Dash 页面注册名: `定期论文概览`

### 3.1 整体结构

```
┌────────────────────────────────────────────────────────┐
│  导航栏:  论文库 │ 定期论文概览 │ 引用图 │ 设置       │
├───────────────────────────────────┬────────────────────┤
│                                   │  ➕ 快速操作        │
│                                   │  [标题]            │
│    papers.cool                    │  [arXiv ID 或 DOI]  │
│    (iframe, 65% 宽度, 全高)       │  [来源 URL]        │
│                                   │  [备注]            │
│                                   │  [标记已浏览]      │
│                                   │  [标记+添加到库]   │
│                                   │                    │
│                                   │  📜 浏览历史 (20条)│
│                                   │  · Paper A (1h ago)│
│                                   │    📎 已入库 → 链接│
│                                   │                   🗑│
│                                   │  · Paper B (3h ago)│
│                                   │    [添加到论文库]  │
│                                   │                   🗑│
└───────────────────────────────────┴────────────────────┘
```

### 3.2 左侧 iframe

```python
html.Iframe(
    src='https://papers.cool',
    style={
        'width': '100%',
        'height': 'calc(100vh - 80px)',
        'border': 'none',
        'borderRadius': '8px',
    },
)
```

`papers.cool` 经 curl 测试无 `X-Frame-Options` / `CSP frame-ancestors` 限制，可直接嵌入。

### 3.3 右侧面板

**快速操作表单**（顶部固定）:
- `title` 输入框（可选，占位符: "论文标题"）
- `arxiv_or_doi` 输入框（必填之一，占位符: "arXiv ID 或 DOI"；解析规则: `10.` 开头 → DOI，否则 → arXiv ID）
- `source_url` 输入框（可选，占位符: "来源 URL"）
- `notes` Textarea（可选，占位符: "备注…"）
- 两个按钮:
  - `标记已浏览` (outline-secondary) — 仅创建浏览记录
  - `标记+添加到库` (primary) — 创建浏览记录 + 创建 Paper + 触发下载

**浏览历史列表**（下方，可滚动）:
- 最近 20 条浏览记录，按 `created_at` 倒序
- 每条显示: 标题 | 标识符(arXiv/DOI) | 时间 | 状态标签
- 状态为「已入库」: 显示论文链接（点击跳转 `/reader/<paper_id>`）
- 状态为「未入库」: 显示「添加到论文库」按钮 + 删除按钮
- 删除按钮触发 `dbc.Modal` 确认对话框（模式同 `library.py` 的删除确认）

### 3.4 隐藏状态

- `dcc.Store(id='discover-refresh', data=0)` — 刷新信号
- 无需轮询（下载进度不在此页展示）

---

## 4. 交互流程

### 4.1 「标记已浏览」

```
表单输入 → 点击「标记已浏览」
  → add_browsed_paper(title, arxiv_id, doi, source_url, notes)
  → discover-refresh += 1
  → 清空表单
  → 提示: "✅ 已记录"
```

### 4.2 「标记+添加到库」

```
表单输入 → 点击「标记+添加到库」
  → Step 1: add_browsed_paper(...)
  → Step 2: 创建 Paper 记录
      - 若有 arxiv_id: add_paper(arxiv_id=..., title='[待拉取] {arxiv_id}', status='pending')
      - 若有 doi:      add_paper(doi=..., title='[待拉取] {doi}', status='pending')
      - 都无但 title:  add_paper(title=..., status='pending')
      - 都无:          报错
  → Step 3: 查重（arXiv ID 或 DOI 已存在 → 提示用户，使用已有 paper）
  → Step 4: mark_added_to_library(browsed_id, paper_id)
  → Step 5: tasks.submit(paper_id, process_paper)
  → discover-refresh += 1
  → 清空表单
  → 提示: "✅ 已添加并在后台下载"
```

### 4.3 从历史记录追加到论文库（已标记但未入库的条目）

```
历史列表中点击「添加到论文库」
  → 读取该浏览记录的 arxiv_id / doi / title
  → 同 4.2 Step 2-5
  → discover-refresh += 1
```

### 4.4 删除浏览记录

```
点击 🗑 → 确认对话框 → delete_browsed_paper(id)
  → discover-refresh += 1
  → 不影响已关联的 Paper
```

---

## 5. 文件变更清单

| 文件 | 操作 | 说明 |
|---|---|---|
| `core/db.py` | 修改 | 新增 `BrowsedPaper` 模型 + 4 个 CRUD 函数 |
| `pages/discover.py` | 新建 | 页面布局 + 全部 Callbacks |
| (无需修改 app.py) | — | `use_pages=True`，Dash 自动发现 `pages/` 下的新页面 |
| (无需修改 navbar) | — | `/discover` 无动态路由参数，自动出现在导航栏 |

---

## 6. 约束与注意点

- **Python 3.9**: 使用 `Optional[X]` / `List[X]`，不要用 `X | Y`
- **同源策略限制**: 无法读取 iframe 内 papers.cool 的 DOM，表单需手动填写
- **papers.cool 无 X-Frame-Options**: 已通过 `curl -sI` 确认
- **查重**: 添加论文前检查 arXiv ID / DOI 是否已在 `papers` 表中存在
- **BrowsedPaper.paper_id**: 删除 Paper 时不需要级联删除浏览记录（浏览记录是独立实体）
