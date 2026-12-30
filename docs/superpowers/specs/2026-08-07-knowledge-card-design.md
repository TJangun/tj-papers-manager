# 知识卡片替换 AI 提取方案 · 设计文档

日期：2026-08-07
状态：已获用户批准（含布局修订）

## 背景与目标

当前"粗读级"升级管线用**三次独立 LLM 调用 + 一次非 LLM 引用匹配**产出摘要 / 实验数据 / 引用信息：

```
upgrade_to_browse()
  1. 下载 PDF                    (0-25%)
  2. generate_ai_summary()      → ai_summary      (Markdown 摘要, 25-50%)
  3. extract_experiment_data()  → experiment_data (JSON 表格, 50-75%)
  4. extract_citation_data()    → citation_data   (JSON + 库内引用匹配, 75-100%)
```

目标：用**一张 14 节的"知识卡片"**替代这三块，将论文提炼成可长期复用的结构化知识。整条升级管线收敛为"下载 PDF → 取全文 → **一次** LLM 调用产出知识卡片"。

## 用户已确认的决策

1. **彻底替换，弃用引用**：移除引用匹配链路（`references.py`）、引用图页面（`graph.py`）、`citation_data` 及精读页 Citations 卡片。
2. **知识卡片呈现**：手风琴（`dbc.Accordion`）+ 顶部目录索引（1–14 胶囊按钮，点击滚动定位）。
3. **输入文本策略**：喂全文，仅设高上限 `MAX_INPUT_CHARS = 30000` 作兜底；平时不截断、不分割。
4. **精读页布局（修订）**：左栏 `[PDF 原文] [知识卡片]` 两个 tab；右栏常驻"精读信息"（元数据 / 摘要 EN-ZH / 标签 / 逐页翻译+笔记）。AI Summary / Experiment Results 两张旧卡彻底移除。

## 数据模型

- `papers` 表新增列 `knowledge_card TEXT`，存整张知识卡片 Markdown。
- 在 `db.py._migrate_old_db()` 的 `new_cols` 字典中加 `'knowledge_card': 'TEXT'`，走现有 `ALTER TABLE` 迁移机制。
- 旧列 `ai_summary` / `experiment_data` / `citation_data` / `raw_references` **保留不删**（避免破坏性迁移）。已有论文的旧数据原样留在库里；新生成的论文不再写入这些字段。`knowledge_card` 为空的论文视为"尚未生成"。

## 提示词存放

- 新建 `core/prompts.py`，将用户提供的完整 14 节知识卡片提示词存为常量 `KNOWLEDGE_CARD_PROMPT`。
- 唯一规范化改动：把 `#14 Reusable Knowledge` 与 `#13` 之间挤在同一行的问题修正为独立行；其余逐字保留。
- 理由：14 节长提示词独立成文件，便于以后修改，不埋在 extractor 函数里。

## 提取管线（core/extractor.py 重写）

```
升级粗读 →
  1. 下载 PDF（progress 0/2）
  2. extract_full_text(pdf_path)        # 只取全文，不分割章节
  3. generate_knowledge_card(全文)       # 一次 LLM 调用 → 知识卡片 Markdown（progress 1/2）
```

### parser.py 新增 `extract_full_text()`

- 复用 `_extract_blocks()` 得到段落列表，把全文拼成单个字符串返回。
- **不做标题识别、不做章节合并**（`_split_sections` / `_merge_short` 不调用）——满足"不需要分割"。
- 现有 `parse_pdf()` 原样保留（`translator.py` 的逐页翻译仍依赖它的章节输出）。

### extractor.py

- 新增 `generate_knowledge_card(full_text) -> str`：
  - 输入 `full_text[:MAX_INPUT_CHARS]`
  - prompt = `KNOWLEDGE_CARD_PROMPT + "\n\n[论文正文]\n" + 输入`
  - `client.chat(..., max_tokens=8192)`（14 节卡片较长，配置默认 4096 会截断，需单独调大）
  - 失败时返回错误标记（沿用现有 `*(Summary generation failed: …)*` 模式）
- 新增 `regenerate_knowledge_card_for_paper(paper_id)`：后台重生成入口。
- 删除 `generate_ai_summary` / `extract_experiment_data` / `extract_citation_data` / `_find_experiment_text` / `regenerate_summary_for_paper` / `regenerate_experiment_for_paper`。
- 删除对 `core.references` 的 import。

### tasks.py

- `upgrade_to_browse` 阶段进度改为两阶段：`下载 PDF (0/2)` → `生成知识卡片 (1/2)`。
- `set_progress` / `get_progress` / `clear_progress` 机制不变。

## 精读页 UI（pages/reader.py）

### 布局结构（修订）

```
dbc.Row
├─ dbc.Col(width=8)   # 左栏
│   └─ dbc.Tabs([ "PDF 原文", "知识卡片" ])
│       ├─ tab-pdf      # 原有 pdf-viewer
│       └─ tab-card     # 知识卡片（手风琴 + 目录索引）
└─ dbc.Col(width=4)   # 右栏，常驻精读信息
    ├─ 元数据 Paper Info
    ├─ 摘要 Abstract EN/ZH
    ├─ 标签 Tags
    └─ 逐页翻译+笔记 Page Notes & Translation
```

### 知识卡片 tab 内容

- 顶部目录索引：1–14 胶囊按钮，点击滚动到对应手风琴项。
- `dbc.Accordion`：每节一个 `AccordionItem`，第一节默认展开，其余收起。
- 卡片头 `🔄 Regenerate` 按钮（替代原 Summary / Experiment 两个）。
- 处理中显示进度 alert（沿用 `tasks.get_progress()` + 轮询）。
- 空状态显示"尚未生成"。

### 新增 `parse_knowledge_card(md)`（模块级函数）

- 按 `^# N.` 行把 Markdown 切成 `{num, title, body}` 列表，喂给手风琴。
- 兜底：若 LLM 输出未按 `# N.` 分节，整段作为单节渲染，不崩溃。

### 移除

- `_build_summary_card` / `_build_experiment_card` / `_build_citation_card`
- Citations 相关回调与读取
- 两个 regenerate 回调 → 合并为一个知识卡片 regenerate

## 删除与清理

| 删除 | 说明 |
|---|---|
| `pages/graph.py` | 删文件即从导航消失（dash 自注册） |
| `core/references.py` | 调用方全移除，纯死代码 |
| `db.py` 中 `Citation` 模型 + `add_citation` stub | `citations` 表保留不迁移删除（避免破坏性操作） |
| reader 的 Citations 卡片、`citation_data` 读取 | |
| 库页升级弹窗文案 | "AI 内容总结/实验数据提取/引用信息提取" → "AI 生成结构化知识卡片" |

## 错误处理

- `generate_knowledge_card` 内 try/except，失败时返回错误标记字符串。
- `upgrade_to_browse` 外层 catch 不变（`update_paper(status='error', error_msg=str(e))`）。
- reader 空 `knowledge_card` 显示"尚未生成"。

## 不改动

- 概览级 / 精度级的逻辑
- 逐页翻译（`translator.py`、`PaperSection`）与标注（`PdfAnnotation`）
- 库页 / 发现页 / 设置页
- 现有样式（精读标注风）
- `raw_references` 字段及 parser 对 references 的提取保留（translator / 展示仍可能用到），仅停止作为引用匹配输入
