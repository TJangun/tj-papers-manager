# 论文多轮对话与会话管理 · 设计（Spec）

- 日期：2026-09-21
- 状态：待评审
- 后续：[实施计划](../plans/2026-09-21-paper-chat-sessions.md)

## 1. 背景与目标

**现状**：精读页右栏有一个单次「追问」卡片，历史存 `Paper.ai_qa`（JSON），一问一答、历史不回传模型。实测该列 **0 行数据**（从未被使用）。

**目标**：把单次追问升级为**多轮对话 + 会话管理**，提供两个入口：

1. 每篇论文的精读页新增「对话」tab，位于「分享」右边
2. 顶部一级入口新增「会话管理」页，管理全局所有会话

### 已确认的决策

| 决策 | 选择 |
|---|---|
| 流式输出 | **方案 B**：provider 流式接口 → 进程内缓冲 → 前端 `dcc.Interval` 轮询。**不加新依赖**（已核实 anthropic 0.86.0 有 `messages.stream`、httpx 0.28.1 有 `stream`） |
| 旧「追问」 | **折进对话 tab**，删掉追问卡片与 `core/qa.py` |
| 上下文 | 滑动窗口（约 16k 字符预算），按会话记住 `context_mode` |
| 输出上限 | 每次回复显式 `max_tokens=2000`（补掉此前继承全局 32000 的成本缺口） |
| 会话归属 | 每个会话必绑一篇论文；一篇论文可有多个会话 |

### 非目标（YAGNI）

- 不做跨论文的「通用聊天」——每个会话必绑论文
- 不做 SSE/WebSocket；不做多模态（图片）；不做**显式**缓存标记（如 Anthropic 的 `cache_control`）——但供应商的自动前缀缓存是生效的，见 §5；不做会话级模型选择
- 不做半截回答的持久化（见 §9）
- 不删 `Paper.ai_qa` 列（按 `citations` 表先例：代码移除、存储保留）

## 2. 数据模型（2 张新表）

`init_db()` 里的 `Base.metadata.create_all(engine)` 会自动建新表，**不需要 ALTER 迁移**——`_migrate_old_db()` 不动。

```
chat_sessions
  id            INTEGER  PK
  paper_id      INTEGER  NOT NULL → papers.id
  title         TEXT                        -- 默认「新会话」，首次提问后自动命名
  context_mode  VARCHAR(20)  DEFAULT 'card' -- card | full_text
  created_at    DATETIME
  updated_at    DATETIME                    -- 每次追加消息时更新，用于列表排序

chat_messages
  id          INTEGER  PK
  session_id  INTEGER  NOT NULL → chat_sessions.id
  role        VARCHAR(20)                   -- user | assistant
  content     TEXT
  status      VARCHAR(20)  DEFAULT 'done'    -- streaming | done | error | interrupted
  error_msg   TEXT
  created_at  DATETIME
```

**级联删除**：本仓库没开 `PRAGMA foreign_keys`，删除靠 **ORM relationship 级联**（沿用现有 `sections` / `annotations` 的做法）：

- `Paper.chat_sessions` — `cascade='all, delete-orphan'`
- `ChatSession.messages` — `cascade='all, delete-orphan'`, `order_by='ChatMessage.id'`

**启动自愈**：`init_db()` 调用 `reset_stale_chat_messages()`，把残留的 `status='streaming'` 行标为 `interrupted`——对应现有 `_reset_stale_statuses()` 的模式，避免进程被杀后留下永远「正在生成」的消息。

## 3. 模块与接口

### `core/config.py`（改）

```python
LLMClient.chat(prompt, system='', max_tokens=None) -> str            # 保留，改为薄包装
LLMClient.chat_messages(messages, system='', max_tokens=None) -> str # 新增：多轮
LLMClient.chat_messages_stream(messages, system='', max_tokens=None) # 新增：流式，yield str 增量
LLMClient._base_url() -> str                                         # 抽出，4 个方法共用
LLMClient._headers() -> dict
```

- `messages` 形状：`[{'role': 'user' | 'assistant', 'content': str}]`
- **现有调用方一行都不用改**（`extractor` / `title_generator` / `share_generator` 仍用 `chat()`）
- provider 分派：anthropic → `client.messages.create` / `client.messages.stream`；OpenAI 兼容 → `httpx.post` / `httpx.stream` 解析 SSE `data:` 行到 `[DONE]`

### `core/chat_runtime.py`（新）

进程内状态，仿 `core/tasks.py`，不引 Celery/Redis：

```python
submit(session_id, func) -> bool        # 同会话不并发；后台 daemon 线程
is_generating(session_id) -> bool
append_partial(message_id, text) -> None
get_partial(message_id) -> str
clear_partial(message_id) -> None
```

**为什么放内存**：逐 token 落库会产生大量 SQLite 写；缓冲放内存，最终答案只落一次库。

### `core/chat.py`（新）

```python
MAX_INPUT_CHARS   = 320000   # 上下文截断上限（字符；实测 provider 单次接受 222k token 输入）
MAX_HISTORY_CHARS = 320000   # 回放历史的滑动窗口预算（同时是缓存开关，见 §5）
CHAT_MAX_TOKENS   = 320000   # 单次回复硬上限（同时限制推理与回答）

_read_full_text(pdf_path) -> str                  # lazy import core.parser：fitz 不进 app boot
build_paper_context(paper, context_mode) -> str    # 标题 + 摘要 + 知识卡片（+ 全文）
build_system_prompt(paper, context_mode) -> str    # PAPER_CHAT_PROMPT + [论文内容]
window_history(messages, budget) -> (kept, dropped)
build_messages(history, question) -> List[dict]
send_message(session_id, question) -> Optional[int]   # 落库 + 建占位 + 起线程；返回 assistant 消息 id
generate_reply(session_id, assistant_message_id) -> None  # 线程内：流式 → 缓冲 → 落库
```

### `core/db.py`（改）

```python
create_chat_session(paper_id, title=None, context_mode='card') -> int
get_or_create_chat_session(paper_id) -> int
get_chat_session(session_id) -> Optional[dict]
list_chat_sessions(paper_id=None, search='') -> List[dict]
list_chat_messages(session_id) -> List[dict]
add_chat_message(session_id, role, content='', status='done', error_msg=None) -> int
update_chat_message(message_id, **fields) -> bool
rename_chat_session(session_id, title) -> bool
set_chat_session_context_mode(session_id, mode) -> bool
delete_chat_session(session_id) -> bool
reset_stale_chat_messages() -> None
```

`list_chat_sessions` 每行额外带 `paper_title` / `message_count` / `last_preview`（最后一条 user 消息前 80 字），用两条聚合查询取，不遍历关系（避免 N+1）。

### `core/prompts.py`（改）

`PAPER_QA_PROMPT` → 重命名 `PAPER_CHAT_PROMPT`。**内容不动**——它本来就是「正在和研究者讨论一篇具体的论文」的系统提示，天然适用于多轮。

## 4. 流式机制（方案 B）

```
用户点「发送」
  └─ send_chat_message（Dash 回调，立即返回，不阻塞）
       ├─ 落库 user 消息（status=done）
       ├─ 落库 assistant 占位（status=streaming）
       └─ chat_runtime.submit(session_id, generate_reply)   ← 后台 daemon 线程
                                    │
                                    ├─ system  = PAPER_CHAT_PROMPT + [论文内容]（按会话 context_mode）
                                    ├─ messages = 窗口内历史 + 本次提问
                                    ├─ for delta in LLMClient().chat_messages_stream(..., max_tokens=2000):
                                    │       append_partial(assistant_id, delta)
                                    └─ update_chat_message(assistant_id, content=全文, status='done')
                                    │
前端 dcc.Interval(id='chat-poll', interval=600)
  └─ render_chat：从 DB 读消息；status='streaming' 的行用内存 partial 顶替
       → 正在生成时保持轮询；结束则 disabled=True
```

**一处渲染原则**：只有 `render_chat` 写 `chat-messages.children`，避免 Dash 重复输出（duplicate output）错误。

**中断语义**：进程重启后占位行残留 `streaming` → 启动时标 `interrupted`；partial 在内存，重启即丢，该轮只剩问句。

## 5. 上下文与成本

| 模式 | 上下文内容 | 估算输入 |
|---|---|---|
| `card`（默认） | 标题 + 摘要 + 知识卡片 | ≈ 4–6k token |
| `full_text` | 再加解析出的 PDF 全文（截断 320k 字符） | ≈ 13–27k token（实测；理论上限 ≈71k，中文更接近上限） |

- **历史窗口**：`MAX_HISTORY_CHARS = 320000`，从最新往回填，超预算丢最早的；界面标注「更早的 K 条未发送给模型」（单位是**条消息**，因为计数器数的是消息数，不是对话轮数）。**裁剪位置直接决定缓存命中**：实测末尾追加时 `cache_hit` 6912，一旦丢掉最旧一条就掉到 2048 —— 前缀从 system 之后分叉，其余全部全价重算。所以预算放宽到 320000，让正常长度的对话永不触发裁剪
- 论文上下文每轮重发，但**放 system 最前、历史只在 messages 末尾追加**，所以前缀稳定：实测 DeepSeek 的自动上下文缓存命中 14,720 / 14,920 prompt token（`prompt_cache_hit_tokens`），命中部分按缓存价计费；`full_text` 模式下上下文本身就压过历史预算，成本由它主导
- 每次回复 `max_tokens = 320000`。**这个预算同时限制推理与回答**：推理模型先流式输出 `reasoning_content` 再输出 `content`，2000 时实测推理本身就能把预算吃光（`finish_reason=length`），最坏情况 `content` 为空；且「流结束但无正文」一律记为 `status='error'` 而不是 `done`。实测 provider 接受 320000 且**不**校验 `prompt + max_tokens` 是否超窗口，因此这道闸门实际上被取消 —— 正常情况模型答完即停，极端情况单次回复可能很长
- 成本随轮数增长但有上限，且**真正会失控的是缓存失效而不是轮数**：前缀稳定时，重发的历史按缓存价计费；一旦前缀分叉（切换 card/full_text、重新生成知识卡片、触发历史裁剪、或缓存 TTL 过期后隔太久回来问）整段上下文就全价重算 —— 这也是把窗口放宽到 320k 的理由

## 6. UI

### 6.1 精读页「对话」tab（`pages/reader.py`）

tab 顺序：`PDF 原文 / 知识卡片 / 分享 / 对话 / 翻译`（对话在分享右边）

面板 `_build_chat_panel()`（**无参、不查库**），在 `layout()` 里**静态挂载**为 `dbc.Tab(_build_chat_panel(), ...)`：

> **不要**让 `load_paper` 输出这个面板（T5 评审的 Important 发现）。`load_paper` 会在每次轮询（处理中每 4 秒）以及**所有** `reader-refresh` 写入方（打标签、存笔记、评分、上传、重新生成卡片……共 9 处）时重跑；一旦它重新输出面板子树，面板内所有回调写入过的 prop 都会回退成初始值，而 `chat-question-input.value` 没有第二个所有者（`send_chat_message` 是 `prevent_initial_call=True`，且其一个输出在被替换的块内会被客户端的 input 过滤掉），于是**用户正在输入的问题会被读成空**。因此 `load_paper` 保持 **8 个 Output、三个 `return` 各 8 个值**；面板的选项 / 选中值 / 消息一概由 `render_chat` 独占。

- 会话下拉 `chat-session-select`（该论文的会话，最近活跃在前）+「新建会话」`chat-new-session-btn`
- 依据切换 `chat-context-mode`（`dcc.RadioItems`：知识卡片 / 附带全文），值落在会话上
- 消息区 `chat-messages`（用户靠右、助手靠左；助手用 `dcc.Markdown(mathjax=True)`）
- 输入 `chat-question-input` + 发送 `chat-send-btn` + 反馈 `chat-send-result`
- 布局级新增：`dcc.Location(id='reader-url')`、`dcc.Store(id='chat-session-id')`、`dcc.Store(id='chat-refresh')`、`dcc.Interval(id='chat-poll')`

**状态归属（关键）**：`dcc.Store(id='chat-session-id')` 是**唯一的权威当前会话**。下拉框 `chat-session-select` 只是它的视图——由 `render_chat` 单向写入，用户改下拉时由 `select_chat_session` 回写 Store。下拉框现在是 `layout()` 里**静态存在**的组件（R18 之后它不再由 `load_paper` 创建），Store 为权威可保证只有一个写者，且深链与首屏初始化都只经由 Store 这一条路径。

回调划分（职责单一，规避重复输出）：

| 回调 | 输入 → 输出 |
|---|---|
| `render_chat` | `chat-refresh` / `chat-poll.n_intervals` → `chat-messages`、`chat-status`、`chat-poll.disabled`、`chat-session-select.options`、`chat-session-select.value`、`chat-context-mode.value`（State：`chat-session-id`、`reader-paper-id`） |
| `select_chat_session` | `chat-session-select.value` → `chat-session-id`、`chat-refresh`（State：`chat-refresh`；**值未变则 `no_update`**） |
| `send_chat_message` | `chat-send-btn` → `chat-question-input.value`、`chat-refresh`、`chat-session-id`、`chat-send-result`（State：输入内容、`chat-session-id`、`reader-paper-id`） |
| `new_chat_session` | `chat-new-session-btn` → `chat-session-id`、`chat-refresh` |
| `set_context_mode` | `chat-context-mode.value` → `chat-refresh`（State：`chat-session-id`；**值未变则 `no_update`**） |
| `open_session_from_url` | `reader-url.search` → `chat-session-id`、`reader-tabs.active_tab`（State：`reader-paper-id`）。**兼作初始化**：无 `session` 参数时，填入该论文最近活跃的会话（没有则 `None`） |

**断环约定**：`render_chat` 会写 `chat-session-select.value` 和 `chat-context-mode.value`，而这两个控件又是 `select_chat_session` / `set_context_mode` 的输入。这两个回调都必须在「传进来的值 == 已存的值」时返回 `no_update` 且**不 bump `chat-refresh`**，反馈环才会在一轮内终止。这是本设计唯一依赖的隐含约定，实现时必须显式写出并配测试。

**多写者注意**：写 `chat-session-id` 的一共 4 个回调（`select_chat_session`、`send_chat_message`、`new_chat_session`、`open_session_from_url`）；其中 3 个需要标 `allow_duplicate=True`。`render_chat` **不写** Store——它只读。

**首次载入的时序**：`open_session_from_url` 同时依赖 `reader-url.search` 与 `reader-paper-id`（后者在 layout 里就有值），因此它在页面首次渲染时即可把 Store 初始化好；`render_chat` 随后读到 Store 并渲染。Store 为 `None`（该论文还没有会话）时显示空态提示，不建会话。

**不自动建会话**：只有真正发消息（或点「新建会话」）才创建，避免「逛一遍每篇论文都留下一个空会话」。

### 6.2 「会话管理」页（新 `pages/sessions.py`）

```python
dash.register_page(__name__, path='/sessions', name='会话管理', order=20)
```

`app.py:_navbar()` 已按 `order` 自动排序并列出所有静态路由页，**不需要改 app.py**；它会出现在「定期论文概览」(10) 和「设置」(99) 之间。

- 搜索框 `sessions-search`（匹配会话标题 / 论文标题）
- AG Grid `sessions-grid`：论文标题 / 会话标题 / 依据模式 / 消息数 / 最后活跃 / 最后提问预览
- 选中行后操作：打开（跳 `/reader/<paper_id>?tab=chat&session=<id>`）、重命名（`sessions-rename-modal`）、删除（确认弹窗）

### 6.3 深链

仓库此前**没有任何 `dcc.Location`**（跳转全靠 `href` 直链 + clientside `window.location.href`），而 reader 的 `active_tab` 是写死的 `'tab-pdf'`。因此新增 `dcc.Location(id='reader-url')`，让 `/reader/3?tab=chat&session=7` 能直接打开对话 tab 并选中会话。

## 7. 旧「追问」的处置

- **删代码**：`_build_qa_card` / `_render_qa_history` / `ask_paper_question` 回调（`pages/reader.py`）；`core/qa.py`（`build_paper_context` 迁入 `core/chat.py`）
- **删读写路径**：`Paper.get_ai_qa()`、`append_ai_qa`、`list_ai_qa`、`to_dict()['ai_qa']`、`get_paper_detail()['ai_qa_list']`
- **保留存储**：`ai_qa` 列与 `_migrate_old_db()` 中的条目（不破坏性迁移）
- **删测试**：`tests/test_qa.py`、`tests/test_qa_db.py`、`tests/test_reader_qa.py`——能力由 `tests/test_chat*.py` 覆盖

## 8. 测试策略

| 文件 | 覆盖 |
|---|---|
| `tests/test_config_messages.py` | `chat_messages` 在 anthropic / OpenAI 兼容下的负载（system 位置、顺序、max_tokens）；SSE 增量解析；anthropic 流式；`chat()` 兼容回归 |
| `tests/test_chat_db.py` | 会话/消息 CRUD、排序、预览与计数、删论文级联、启动自愈、未知 id |
| `tests/test_chat.py` | 上下文构建（card / full_text、card 模式不误触 PDF）、窗口裁剪、消息拼装、`send_message` 落库与占位、**流式中途 partial 可见**、错误落库 |
| `tests/test_chat_ui.py` | tab 顺序、面板 id、`render_chat` 渲染历史、发送回调清空输入并建会话、会话页 id |

统一用 `./scripts/run_tests.sh` 运行（本机 shell 在 Rosetta 下，必须走原生 arm64，见 `AGENTS.md`）。

## 9. 风险与已知取舍

| 风险 | 说明 / 缓解 |
|---|---|
| 轮询粒度 | 600ms 刷新，不是逐 token 实时；实际观感取决于 provider 的 chunk 大小 |
| 中断丢半截 | partial 在内存，进程重启后该轮只剩问句（标 `interrupted`）。要持久化半截需周期性落库，本期不做 |
| 同会话并发 | 生成中再次发送返回 `None`，界面提示「正在生成，请稍候」；不会排队 |
| 上下文成本 | `full_text` 模式每轮重发全文，成本约是 `card` 模式的 3–6 倍；开关落在会话上，默认 `card` |
| 深度嵌套回调 | `render_chat` 的 `options` 输出会重建下拉选项；用「值未变则 no_update」断环，已在上文标注 |

## 10. 实施顺序（任务概览）

详细的分步计划（含每步代码、验证命令、提交信息）见 `docs/superpowers/plans/2026-09-21-paper-chat-sessions.md`。

1. **LLMClient 多轮 + 流式**（`core/config.py`）— 打地基，不动任何现有调用方
2. **对话数据模型 + CRUD**（`core/db.py`）— 两张新表、级联、启动自愈
3. **对话域 + 运行态**（`core/chat.py`、`core/chat_runtime.py`）— 窗口裁剪、消息拼装、流式落库
4. **精读页「对话」tab**（`pages/reader.py`）— 面板、轮询渲染、发送；含深链
5. **折叠旧「追问」**（删 `core/qa.py` 与其测试、清 `ai_qa` 读写）
6. **「会话管理」页**（`pages/sessions.py`）— 列表、搜索、打开/重命名/删除
7. **文档 + 端到端冒烟**（`AGENTS.md` / `CLAUDE.md`、启动并真实提问一次）
