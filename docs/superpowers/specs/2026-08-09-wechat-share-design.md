# 微信公众号文章分享功能设计

## 概述

在精读页面左侧 tab 栏新增「分享」标签，基于已有的知识卡片（14 节）和论文基础信息，通过纯模板编排生成可直接发表于微信公众号的 Markdown 文章。无需 LLM 调用、无需后台任务、零延迟。

## 修改范围

| 文件 | 改动 |
|---|---|
| `core/share_generator.py` | **新增** — 模板编排核心逻辑 |
| `pages/reader.py` | 新增 tab 标签、渲染面板、复制按钮 |

无需修改：数据库模型、`core/extractor.py`、`core/prompts.py`、`core/tasks.py`、配置文件。

## UI 布局

左侧 tab 栏从两个标签改为三个：

```
[PDF 原文] [知识卡片] [分享]
```

「分享」tab 内容：

```
┌─────────────────────────────────────┐
│  📋 复制全文        (复制按钮)      │
├─────────────────────────────────────┤
│  [dcc.Markdown 渲染的完整文章]      │
│                                     │
│  # 标题                             │
│  ## 副标题                          │
│  ...                                │
└─────────────────────────────────────┘
```

- 顶部：复制按钮（`dbc.Button` + `clientside_callback` 实现浏览器端复制）
- 主体：`dcc.Markdown` 渲染整篇文章

## 文章结构

```markdown
# 论文标题（英文）
## 论文标题（中文，如存在）

**作者** | **年份** | **来源**

**阅读时长**: 约 X 分钟 | **关键词**: tag1, tag2, ...

> 论文摘要（英文，如存在则放中文摘要）

---

### 一、一句话总结

{知识卡片 section 1 内容}

### 二、研究问题

{知识卡片 section 2 内容}

### 三、核心思想

{知识卡片 section 3 内容}

### 四、创新点

{知识卡片 section 4 内容}

### 五、方法概览

{知识卡片 section 5 内容}

### 六、实验结论

{知识卡片 section 6 内容}

### 七、核心假设

{知识卡片 section 7 内容}

### 八、局限

{知识卡片 section 8 内容}

### 九、适用范围

{知识卡片 section 9 内容}

### 十、知识定位

{知识卡片 section 10 内容}

### 十一、可迁移思想

{知识卡片 section 11 内容}

### 十二、关键词

{知识卡片 section 12 内容}

### 十三、阅读推荐

{知识卡片 section 13 内容}

### 十四、可复用知识

{知识卡片 section 14 内容，内部标题已降级，## → ####}

---

**阅读推荐**: {知识卡片 section 13 的评分 + 推荐语}
```

## 核心模块：`core/share_generator.py`

### 函数签名

```python
def generate_wechat_article(paper: dict) -> str:
    """基于论文 dict 和知识卡片，生成微信公众号 Markdown 文章。

    不调用 LLM，纯模板编排。论文 dict 格式同 get_paper_detail() 返回值。
    """
```

### 辅助函数

```python
def _estimate_read_time(text: str) -> str:
    """根据字数估算阅读时长（中文 300 字/分钟，英文 200 词/分钟）。"""
    import re
    # 中文字数
    zh_chars = len(re.findall(r'[一-鿿]', text))
    # 英文单词数
    en_words = len(re.findall(r'[a-zA-Z]+', text))
    total_minutes = max(1, round(zh_chars / 300 + en_words / 200))
    return f"约 {total_minutes} 分钟"

def _demote_headings(body: str, levels: int = 2) -> str:
    """将 body 中的内部标题降级，确保外层标题级别高于内部标题。

    例如知识卡片第 14 节包含 #### Design Pattern，外层用 ### 十四、
    则需将 ## 降级为 ####，避免 h2 > h3 的层级乱序。

    规则：每行开头的 # 序列，追加 levels 个 #。
    """
    import re
    return re.sub(r'^(#+)', lambda m: m.group(1) + '#' * levels, body, flags=re.MULTILINE)
```
```

### 章节编号映射

```python
SECTION_NUMBERS = [
    '一', '二', '三', '四', '五', '六', '七',
    '八', '九', '十', '十一', '十二', '十三', '十四',
]
```

### 边界情况

- **无知识卡片**：显示提示「尚未生成知识卡片，请先在知识卡片 tab 中生成」
- **知识卡片为空字符串**：同上
- **无中文标题**：不显示副标题行
- **无摘要**：跳过摘要引用块
- **无作者/年份/来源**：对应字段显示 `—`

## 数据流

```
用户打开精读页 → 点击「分享」tab
    → reader.py 的 load_paper 回调读取 paper detail
    → 调用 share_generator.generate_wechat_article(paper)
    → 返回 Markdown 字符串
    → 渲染为 dcc.Markdown 展示
    → 用户点击复制按钮
    → clientside_callback 调用 navigator.clipboard.writeText()
    → 提示复制成功
```

## 复制按钮实现

使用 Dash 的 `clientside_callback`，在浏览器端执行复制，无需服务器往返：

```python
app.clientside_callback(
    '''
    function(n_clicks, text) {
        if (!n_clicks || !text) return "";
        navigator.clipboard.writeText(text).then(function() {
            // 触发短暂的成功提示
        }).catch(function() {});
        return "已复制到剪贴板！";
    }
    ''',
    Output('share-copy-result', 'children'),
    Input('share-copy-btn', 'n_clicks'),
    State('share-markdown-store', 'data'),
    prevent_initial_call=True,
)
```

## 错误处理

| 场景 | 表现 |
|---|---|
| 论文无知识卡片 | 显示提示文字，不报错 |
| 论文部分字段缺失 | 对应字段显示 `—`，其他正常渲染 |
| store 数据为空 | 复制按钮无反应，不弹错 |

## 测试

- `tests/test_share_generator.py`（新增）
  - 正常论文 + 完整知识卡片 → 输出包含所有 14 节 + 基础信息
  - 无知识卡片 → 输出提示文字
  - 无中文标题 → 不包含副标题行
  - 阅读时长估算正确性