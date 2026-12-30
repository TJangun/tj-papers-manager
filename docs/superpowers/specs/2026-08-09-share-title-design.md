# 分享标题推荐功能设计

## 概述

在分享 tab 顶部增加「分享标题推荐」模块，基于论文基础信息和知识卡片核心内容，调用 LLM 生成 5 个平实客观的分享标题，供用户手动复制使用。

## 修改范围

| 文件 | 改动 |
|---|---|
| `core/title_generator.py` | **新增** — LLM 标题生成核心逻辑 |
| `core/prompts.py` | 新增 `SHARE_TITLE_PROMPT` 常量 |
| `pages/reader.py` | 分享 tab 顶部增加标题推荐 UI + callback |

## UI 布局

分享 tab 顶部增加一个卡片区域，位于文章 Markdown 上方：

```
┌─────────────────────────────────────┐
│  💡 分享标题推荐                     │
│                                      │
│  [🎯 生成分享标题]                    │
│  （生成中显示 spinner + "生成中..."）  │
│                                      │
│  ① Transformer：注意力机制的革命       │
│  ② 从序列到并行：Transformer 解析      │
│  ③ Transformer 的核心创新与设计思想    │
│  ④ 为什么 Transformer 能取代 RNN      │
│  ⑤ 一文理解 Transformer 的注意力机制   │
│  ─────────────────────────────────── │
│  📋 复制全文                          │
│  （文章 Markdown 内容）               │
└─────────────────────────────────────┘
```

## 文章结构（保持不变）

分享 tab 的整体结构从上到下：

```
[标题推荐卡片]  ← 新增
[复制按钮]
[文章 Markdown]
```

## 核心模块：`core/title_generator.py`

### 函数签名

```python
from typing import List

def generate_share_titles(paper: dict) -> List[str]:
    """基于论文信息和知识卡片，调用 LLM 生成 5 个分享标题。

    Args:
        paper: get_paper_detail() 返回的论文 dict

    Returns:
        5 个标题字符串列表。LLM 失败时返回带错误提示的单元素列表。
    """
```

### LLM 输入

拼装以下模块作为 prompt 输入：

1. 论文标题（中英）
2. 作者
3. 第 1 节 一句话总结
4. 第 2 节 研究问题
5. 第 3 节 核心思想
6. 第 4 节 创新点
7. 第 11 节 可迁移思想

### Prompt 设计

新增 `core/prompts.py` 常量 `SHARE_TITLE_PROMPT`：

```
你是一名学术公众号编辑，需要为一篇论文推荐 5 个分享标题。

要求：
- 中文为主，客观平实，不要夸张用语
- 不要感叹号，不要标题党
- 每个标题 15-30 字
- 让读者一眼知道这篇论文的核心贡献
- 输出格式：每行一个标题，不要编号

以下是对论文的分析：
```

### 边界情况

- **无知识卡片**：返回提示「请先生成知识卡片」
- **LLM 未配置**：返回提示「请先在设置页配置 LLM」
- **LLM 调用失败**：返回提示「生成失败，请重试」
- **LLM 返回少于 5 个**：展示实际返回数量

## 数据流

```
用户点击「生成分享标题」
  → Dash callback 触发
  → 设置 loading 状态（spinner + 禁用按钮）
  → 后台线程调用 title_generator.generate_share_titles(paper)
  → LLM 返回 5 个标题
  → 更新 UI 展示列表
  → 清除 loading 状态
```

## 测试

- `tests/test_title_generator.py`（新增）
  - 正常论文 + 完整知识卡片 → 返回 5 个标题
  - 无知识卡片 → 返回提示
  - 无 LLM 配置 → 优雅降级提示