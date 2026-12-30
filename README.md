# Papers Manager

**本地优先的论文阅读管理器，基于 Plotly Dash。**  
**A local-first paper library and reading workbench built with Plotly Dash.**

[中文](#中文) · [English](#english)

---

## 界面速览 · Screenshots

> 点击图片可查看原图。截图中的论文与对话来自公开 arXiv 论文，仅用于演示界面功能。  
> Click any image to open the full-resolution screenshot. Papers shown are public arXiv papers used for demonstration.

<table>
  <tr>
    <td width="50%" valign="top">
      <a href="docs/screenshots/01-library.webp"><img src="docs/screenshots/01-library.webp" alt="论文库：概览 / 粗读 / 精读分级统计与筛选" width="100%"></a><br>
      <b>论文库 · Library</b>：概览 / 粗读 / 精读分级统计，标题、作者、摘要搜索，级别 / 状态 / 标签筛选一目了然。
    </td>
    <td width="50%" valign="top">
      <a href="docs/screenshots/02-reader-pdf.webp"><img src="docs/screenshots/02-reader-pdf.webp" alt="精读页：内嵌 PDF 原文与论文信息栏" width="100%"></a><br>
      <b>精读 · PDF 原文 · PDF Reader</b>：内嵌原生 PDF 阅读器，右侧常驻论文信息、作者 / 年份 / 来源、摘要与标签。
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <a href="docs/screenshots/03-reader-share.webp"><img src="docs/screenshots/03-reader-share.webp" alt="精读页：生成的分享文案与知识卡片" width="100%"></a><br>
      <b>精读 · 知识卡片与分享 · Share</b>：一键生成结构化知识卡片 / 分享长文，支持分享标题推荐与复制全文。
    </td>
    <td width="50%" valign="top">
      <a href="docs/screenshots/04-reader-ai-translation.webp"><img src="docs/screenshots/04-reader-ai-translation.webp" alt="精读页：AI 逐页精翻的原文与译文对照" width="100%"></a><br>
      <b>精读 · AI 逐页精翻 · AI Translation</b>：视觉模型逐页翻译，原文 / 译文对照，保留公式与表格；显示进度、tokens 与调用次数。
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <a href="docs/screenshots/05-reader-chat.webp"><img src="docs/screenshots/05-reader-chat.webp" alt="精读页：多轮论文对话与带依据的回答" width="100%"></a><br>
      <b>精读 · 多轮对话 · Paper Chat</b>：基于知识卡片或全文追问，流式回答并给出章节、公式等依据。
    </td>
    <td width="50%" valign="top">
      <a href="docs/screenshots/06-discover.webp"><img src="docs/screenshots/06-discover.webp" alt="定期论文概览：待处理任务与快速添加论文" width="100%"></a><br>
      <b>定期论文概览 · Discovery</b>：papers.cool cs.IR 待办 / 逾期任务工作台，粘贴分享文本即可快速收录论文。
    </td>
  </tr>
</table>

---

## 中文

### 这是什么

Papers Manager 是一个在本机运行的论文管理与精读工具：把论文元数据、PDF、知识卡片、多轮对话、翻译和阅读笔记放在同一个 Dash 应用里，数据保存在本机 SQLite 和本地文件里，不依赖项目方提供的云服务。

### 主要功能

- **论文库**（`/`）：AG Grid 列表，按概览 / 粗读 / 精读分级，支持状态筛选、标签、引文信息与后台处理状态。
- **定期论文概览**（`/discover`）：按 papers.cool `cs.IR` 工作日任务跟进；支持从分享文本本地解析中英文标题与摘要，查询 arXiv 官方元数据预览后快速添加概览论文。
- **精读页**（`/reader/<paper_id>`）：PDF 原文内嵌阅读、AI 知识卡片、分享文案、多轮论文对话和翻译。
  - 对话支持以知识卡片或全文为依据，流式回复并在会话间保留历史。
  - 翻译支持手动粘贴/保存译文，以及面向精读论文的 AI 视觉逐页精翻：逐页进度、取消、继续未完成页、单页重试和重新翻译全部，保留原文公式/表格结构并把论文原图挂回图注前。
- **会话管理**（`/sessions`）：跨论文查看、搜索、重命名和删除聊天会话。
- **设置**（`/settings`）：配置 Anthropic、火山方舟、OpenAI、DeepSeek 或自定义 OpenAI 兼容接口的模型与 API Key；可选 Semantic Scholar Key 与 Unpaywall 联系邮箱。
- **本地后台任务**：下载、解析、知识卡片、对话流式生成和翻译都由进程内后台线程执行，重启后会回滚卡住的状态。

### 安装与运行

要求 Python 3.9+（开发与测试环境为 Python 3.9）。

```bash
git clone <你的仓库地址>
cd <仓库目录>

python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install -r requirements.txt

python3 app.py
```

打开 <http://127.0.0.1:8052>。首次启动会自动创建空的 `storage/` 数据库，然后在 **设置** 页面填写自己的 LLM Provider、模型和 API Key。

> `app.py` 是开发模式（`debug=True`），监听 `0.0.0.0:8052`，仅适合本机或可信局域网使用；没有内置登录/权限，请不要直接暴露到公网。

### 数据与隐私

- **仓库不附带任何用户数据**：没有论文库、PDF、知识卡片、聊天、翻译结果、密钥或阅读清单。
- 运行数据默认全部在本地 `storage/`，已被 `.gitignore` 忽略：`papers.db`（论文、卡片、笔记、会话、翻译任务）、`pdfs/`、`figures/`、`config.json`（模型 Key、邮箱等）、`backups/`、`logs/`、`experiments/`。
- 根目录的 `weekly_recsys_arxiv_ids.*`、`.backup/`、`.superpowers/`、`.claude/`、`manual_doc/`、内部计划文档和 `docs/vision-page-translation.md` 也只在本地，不进入公开历史。
- 应用不会上报遥测，也没有项目方云同步；但使用功能时会直接请求你配置的第三方服务：LLM 供应商、arXiv、Semantic Scholar、OpenAlex、Unpaywall，页面还引入了 Google Fonts。发给这些服务的论文文本或元数据受各自隐私政策约束。
- 本地数据可用 `./scripts/backup_db.sh` 备份数据库与配置（加 `--with-pdfs` 一并备份 PDF）。

### 开发与测试

```bash
./scripts/run_tests.sh          # 完整测试套件
./scripts/run_tests.sh -q       # 安静输出
./scripts/run_tests.sh tests/test_arxiv.py
```

测试使用内存 SQLite，不依赖线上库或网络。`scripts/run_tests.sh` 会在 Apple Silicon 的 Rosetta 终端里自动切到原生 arm64 解释器，避免 PyMuPDF 架构不匹配。

目录概览：

| 路径 | 内容 |
|---|---|
| `app.py` | Dash 入口、导航与 Flask 路由 |
| `core/` | 数据模型、配置、arXiv/DOI 下载解析、知识卡片、对话、翻译、后台任务 |
| `pages/` | 论文库、定期论文概览、精读、会话管理、设置页面 |
| `assets/` | 全局样式与 AG Grid 渲染器 |
| `tests/` | pytest 测试套件 |
| `scripts/` | 测试、数据库备份、身份检查与发布脚本 |
| `docs/superpowers/specs/` | 已公开的功能设计文档 |
| `design_document.md` | 原始设计说明 |

### 发布与提交身份

公开 `main` 只包含维护者匿名身份（GitHub noreply）的快照提交，不推送本地私有历史。请遵循 [提交者身份规范](docs/COMMIT-IDENTITY.md)，并在本机一次性启用钩子：

```bash
git config user.name  'TJangun'
git config user.email '91322917+TJangun@users.noreply.github.com'
git config core.hooksPath .githooks
```

首次推送前，在 GitHub 新建空仓库并添加远端：

```bash
git remote add origin git@github.com:<你的账号>/<仓库名>.git
git push -u origin main
```

之后的每次发布（脚本会先跑测试、检查禁发文件、把相对 `origin/main` 的改动压成一个快照提交，用允许身份提交并只推送 `main`）：

```bash
python3 scripts/release.py --dry-run --message "release: ..."
python3 scripts/release.py --message "release: ..."
```

### License

[MIT](LICENSE)

---

## English

### What it is

Papers Manager is a local-first paper library and reading workbench built with Plotly Dash. It keeps paper metadata, PDFs, AI knowledge cards, multi-turn paper chat, page translations, and reading notes in one local app, with runtime data stored in a local SQLite database and files.

### Features

- **Library** (`/`): AG Grid list with overview / skim / deep-read levels, status, tags, metadata, and background processing state.
- **Discovery** (`/discover`): weekday `cs.IR` tracking tasks, plus bilingual quick add from share text with official arXiv metadata preview.
- **Reader** (`/reader/<paper_id>`): embedded PDF viewer, AI knowledge-card generation, share text, multi-turn streaming chat grounded in the card or full text, and translation.
  - Translation keeps manual paste/save alongside optional AI vision page-by-page translation for deep-read papers, with progress, cancellation, resume, per-page retry, figure extraction, and retranslation.
- **Sessions** (`/sessions`): search, rename, delete, and open paper chat sessions.
- **Settings** (`/settings`): configure Anthropic, Volcengine Ark, OpenAI, DeepSeek, or a custom OpenAI-compatible endpoint, plus optional Semantic Scholar and Unpaywall settings.
- **Local background tasks**: threads for downloads, parsing, cards, streaming chat, and translation; stale states are rolled back after restart.

### Run

Requires Python 3.9+ (developed and tested on Python 3.9).

```bash
git clone <your-repo-url>
cd <repo-directory>
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install -r requirements.txt
python3 app.py
```

Open <http://127.0.0.1:8052>, then configure your own model provider and API key on the Settings page. The first launch creates an empty local `storage/` database. `app.py` runs in debug mode on `0.0.0.0:8052` and has no built-in authentication; keep it on localhost or a trusted LAN and do not expose it directly to the public internet.

### Data and privacy

- The repository ships no user data: no paper library, PDFs, knowledge cards, chats, translations, credentials, or reading lists.
- Runtime data lives in `storage/` and is git-ignored: `papers.db`, `pdfs/`, `figures/`, `config.json` (provider keys and email), `backups/`, `logs/`, `experiments/`.
- `weekly_recsys_arxiv_ids.*`, `.backup/`, `.superpowers/`, `.claude/`, `manual_doc/`, internal plans, and `docs/vision-page-translation.md` are local-only as well.
- There is no project telemetry or cloud sync. Features call the third-party services you configure directly: LLM providers, arXiv, Semantic Scholar, OpenAlex, Unpaywall, and Google Fonts for the page stylesheet.
- Back up local data with `./scripts/backup_db.sh` (add `--with-pdfs` to include PDFs).

### Development

```bash
./scripts/run_tests.sh
./scripts/run_tests.sh -q
./scripts/run_tests.sh tests/test_arxiv.py
```

Tests use an in-memory SQLite database and need no live database or network. See [README 中文](#中文) for the project layout.

### Publishing and commit identity

Public `main` contains curated snapshot commits authored with the maintainer's GitHub noreply identity; local private history is never pushed. Follow [docs/COMMIT-IDENTITY.md](docs/COMMIT-IDENTITY.md) and enable the repository hooks:

```bash
git config user.name  'TJangun'
git config user.email '91322917+TJangun@users.noreply.github.com'
git config core.hooksPath .githooks
```

After pointing `origin` at an empty GitHub repository, release with:

```bash
python3 scripts/release.py --dry-run --message "release: ..."
python3 scripts/release.py --message "release: ..."
```

The script runs tests, rejects tracked local data, squashes the tree since `origin/main` into one snapshot commit under the allowed identity, and pushes only `main`.

### License

[MIT](LICENSE)
