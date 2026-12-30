# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Running the App

```bash
python3 app.py          # starts on http://0.0.0.0:8052 (debug mode, LAN accessible)
```

To kill and restart cleanly:
```bash
lsof -ti:8052 | xargs kill -9 2>/dev/null; sleep 1 && python3 app.py
```

## Tests

Pytest suite in `tests/`. `tests/conftest.py` redirects the DB to an in-memory SQLite, so tests are self-contained (no live DB/network).

```bash
./scripts/run_tests.sh           # full suite (preferred — see arch note below)
python3 -m pytest                # full suite, only from a native arm64 shell
python3 -m pytest tests/test_arxiv.py        # one file
python3 -m pytest tests/test_arxiv.py::test_normalizes_modern_and_legacy_versioned_ids   # one test
```

**Architecture note (Apple Silicon).** This machine is arm64 and the packages in
`~/Library/Python/3.9/...` are arm64 wheels, but a shell running under Rosetta
reports `x86_64`. In such a shell bare `python3` picks the x86_64 slice of the
universal `/usr/bin/python3` and cannot load `pymupdf`:

```
ImportError: .../pymupdf/_extra.so (have 'arm64', need 'x86_64')
```

so `tests/test_extractor.py` fails at **collection** (the other tests still pass,
which hides the problem). `scripts/run_tests.sh` detects this via
`sysctl -n sysctl.proc_translated` and re-execs under `arch -arm64`, so the suite
always runs completely however the shell was started. The app itself is not
affected — it parses PDFs normally when launched from a native terminal.

No linter or formatter is configured (mypy/ruff caches exist but there are no config files).

## Data safety

`storage/papers.db` is the only irreplaceable artefact here — the PDFs are 255 MB of mostly re-downloadable files, but the papers, knowledge cards, chat sessions, notes and annotations are not. Before any risky operation (a schema migration, a row-touching script, or callback debugging), take a **verified** snapshot:

```bash
./scripts/backup_db.sh              # database + config.json (a few MB)
./scripts/backup_db.sh --with-pdfs  # also the PDFs (~255 MB)
```

It copies the database with SQLite's online backup API (consistent even while the app is running), then verifies `PRAGMA integrity_check` and every table's row count against the live database, exiting non-zero on any mismatch. Snapshots land in `storage/backups/<timestamp>/` and are never rotated.

**Never drive a mutating callback against the live database.** POSTing to `/_dash-update-component` by hand really does execute the callback: `confirm_delete_session` deletes whatever `sessions-selected` holds, because it trusts `prevent_initial_call=True` instead of checking `n_clicks`. When probing callbacks, point `core.db.engine` / `core.db.Session` at a **copy** before importing `app`, and exclude every writing or deleting callback by name — not just the one you happen to remember.

## Architecture

This is a **Plotly Dash 2.15.0 / dash-bootstrap-components 1.5.0 multi-page app** (`use_pages=True`). All pages live in `pages/` and self-register via `dash.register_page()`. The entry point `app.py` initialises the DB, builds the navbar (filtering out dynamic-route pages by `path_template` — Dash's `_infer_path` rewrites a template page's registry `path` to the literal `/reader/none`, so a `'<' in path` test never matches and would leave a dead navbar link), and adds Flask routes: `/pdf/<paper_id>` for serving PDF files, `/annotations/...` for the annotation API, and a stub `/graph` route returning 404 (the citation-graph page was removed; Dash's SPA otherwise serves HTTP 200 for unknown paths, so the explicit route keeps `/graph` correctly 404).

The citation-graph feature was removed (2026-08): `pages/graph.py`, `core/references.py`, and the `Citation` ORM model are gone; the `citations` SQLite table is left in place (not migrated away).

### Project layout

```
app.py                  # entry point
core/                   # business logic (empty __init__.py)
  db.py                 # SQLAlchemy models + CRUD
  config.py             # LLM config + LLMClient
  chat.py               # multi-turn paper chat: context assembly + streaming reply
  chat_runtime.py       # in-process streaming buffer for chat replies
  arxiv.py              # canonical arXiv ID parsing/normalisation
  downloader.py         # metadata fetching + PDF download
  parser.py             # PyMuPDF → structured sections + full-text extraction
  extractor.py          # single-call knowledge-card generation pipeline
  prompts.py            # knowledge-card LLM prompt template
  tasks.py              # thread-based background task queue
  tracking.py           # fixed cs.IR weekday task generation/backfill
  share_parser.py       # network-free papers.cool share parser + CJK detection
  quick_add.py          # official-arXiv bilingual quick-add orchestration
pages/                  # Dash pages (empty __init__.py)
  library.py            # / — AG Grid paper list
  reader.py             # /reader/<id> — paper detail + PDF / knowledge-card / chat reader
  discover.py           # /discover — task workbench + bilingual quick add
  sessions.py           # /sessions — global chat session management
  settings.py           # /settings — LLM provider config
assets/
  custom.css            # global styles
  dashAgGridComponentFunctions.js  # StatusBadge + ActionButtons renderers
storage/                # runtime data (gitignored)
  papers.db             # SQLite database
  config.json           # LLM provider settings
  pdfs/                 # downloaded PDFs named as <paper_id>.pdf
design_document.md      # original design spec (partially outdated — references PyPDF2 but actual uses PyMuPDF; file structure differs)
```

### Core modules (`core/`)

| Module | Responsibility |
|---|---|
| `db.py` | SQLAlchemy models (`Paper`, `PaperSection`, `PdfAnnotation`, `TrackingTask`, `ChatSession`, `ChatMessage`) + all CRUD. DB at `storage/papers.db`, PDFs at `storage/pdfs/`. The `papers` table includes `knowledge_card` for browse+ knowledge-card Markdown. `chat_sessions` / `chat_messages` back the multi-turn chat (messages cascade-delete with their session; `init_db()` marks messages left in `streaming` by a restart as `interrupted`). `Paper.ai_qa` is **deprecated** — the column is kept for storage compatibility, but its read/write path was removed together with the single-shot 追问. On startup, `init_db()` rolls back stale in-progress statuses so papers never get stuck after a restart, and runs schema migration for columns added after initial creation. `create_overview_paper_if_missing()` inserts a paper without PDF or background tasks; `create_tracking_tasks_if_missing()` idempotently inserts tracking-task rows. |
| `arxiv.py` | Canonical arXiv ID parsing and normalisation. Strips `arxiv:` prefixes, URL fragments, version suffixes (`v1`), and `.pdf` extensions to produce bare IDs like `2301.12345`. Shared by all entry points (`share_parser.py`, `quick_add.py`, `downloader.py`). |
| `config.py` | Reads/writes `storage/config.json`. `LLMClient` dispatches to Anthropic SDK or httpx OpenAI-compatible endpoint based on `provider` field. Supports 5 providers: Anthropic, 火山方舟, OpenAI, DeepSeek, and custom OpenAI-compatible. |
| `downloader.py` | Fetches metadata then streams the PDF. **Metadata fallback chain**: arXiv Atom API → Semantic Scholar API → OpenAlex API. **PDF sources**: arXiv direct download (for arXiv papers) or Unpaywall API (for DOI papers, finds OA PDFs). The main entry point is `process_paper(paper_id)` — called from a background thread via `tasks.submit()`. Also exposes `fetch_arxiv_metadata_official()` for quick-add (no fallbacks, no Web-scraping). |
| `extractor.py` | Single-entry knowledge-card extraction pipeline. `generate_knowledge_card(full_text)` performs one LLM call to generate a 14-section Markdown knowledge card, truncating input at `MAX_INPUT_CHARS = 100000`. `extract_all_for_browse(paper_id)` stores the generated card in `Paper.knowledge_card`, and `regenerate_knowledge_card_for_paper(paper_id)` refreshes it from the existing PDF. |
| `parser.py` | PyMuPDF PDF parsing utilities. `parse_pdf()` still extracts structured sections plus reference lines using heading detection based mainly on content patterns (Roman numerals, ALL CAPS, numbered headings, keywords), with font size and bold as auxiliary signals. `extract_full_text(pdf_path)` returns full plain text without section splitting for the knowledge-card pipeline. |
| `prompts.py` | Holds `KNOWLEDGE_CARD_PROMPT`, the canonical prompt template for 14-section knowledge-card generation, `SHARE_TITLE_PROMPT` for share titles, and `PAPER_CHAT_PROMPT`, the multi-turn chat system prompt. |
| `chat.py` | Multi-turn paper chat domain. `build_system_prompt()` puts the role rules plus the paper context (knowledge card, or parsed full text truncated at `MAX_INPUT_CHARS = 320000`; a truncation is logged as a warning, never silent) in the system message; `window_history()` trims the replayed history to `MAX_HISTORY_CHARS = 320000` (raised from 16000 because trimming from the oldest **breaks the provider's prefix cache** — measured `cache_hit` 6912 → 2048 the moment the oldest block is dropped); `drop_failed_exchanges()` keeps failed turns out of replay. `send_message(session_id, question)` persists the user turn, opens a `streaming` assistant turn and hands generation to `chat_runtime`, returning the assistant message id (or `None` when the question is empty, the session is missing, or a reply is already in flight). `generate_reply()` streams provider deltas into the runtime buffer and writes the final answer once, with `CHAT_MAX_TOKENS = 320000` as the per-reply cap (raised from 8192 at the user's request; the provider accepts it and does not validate `prompt + max_tokens` against its window). **That budget covers reasoning *and* the answer**: a reasoning model (e.g. `deepseek-v4-flash`) streams hidden `reasoning_content` before any `content`, so the former 2000-token cap was empirically consumed by reasoning alone (`finish_reason=length`) and could produce a completely empty reply. A stream that ends with no content is recorded as `status='error'`, never `done`. The PyMuPDF import sits behind `_read_full_text()` so the module stays importable without the PDF stack. |
| `chat_runtime.py` | In-process streaming state for chat replies, modelled on `tasks.py` (plain threads + a `threading.Lock`, no Celery/Redis). `submit(session_id, func)` runs the reply worker on a daemon thread and returns `False` if that session already has a reply running; `is_generating(session_id)` reports whether a reply is in flight; `append_partial()` / `get_partial()` / `clear_partial()` hold in-flight text keyed by assistant message id. The buffer is memory-only on purpose: persisting every token would mean a flood of SQLite writes, and the final answer is written to the DB once. |
| `tasks.py` | Thread-based background task runner. `submit(paper_id, func)` prevents duplicate runs — `func` must be a callable that takes `paper_id` as its only argument. Also holds in-memory progress state (`set_progress` / `get_progress`) used by the reader processing progress UI. `clear_progress()` is called automatically when the worker finishes. |
| `tracking.py` | Computes the fixed weekday schedule for the papers.cool `cs.IR` source. `recent_scheduled_dates()` returns the latest 30 Monday-Friday dates. `build_task_payload()` maps a scheduled date to the papers.cool `?date=` URL (scheduled_date minus 7 days). `ensure_recent_tracking_tasks()` idempotently backfills missing tasks — opening the discover page triggers it. |
| `share_parser.py` | Network-free parser for papers.cool share text. Extracts the `Authors:` and `Summary:` blocks, the arXiv URL, and the Chinese title/summary via CJK detection. Returns a structured dict with `arxiv_id`, `share_title`, `share_authors`, `share_summary`, `title_zh`, and `abstract_zh`. Does not call any external API. |
| `quick_add.py` | Application service for bilingual quick-add. `prepare_quick_add()` calls `fetch_arxiv_metadata_official()` (never the fallback-enabled wrapper) to fetch official English metadata, then returns a preview. `confirm_quick_add()` inserts an overview paper via `create_overview_paper_if_missing()` — no PDF download, no background task. API failure on the official endpoint must prevent paper creation. |

### Paper status flow

```
idle → processing → done
                 ↘ error
```

All long-running transitions (downloading, extraction) are executed in daemon threads via `core/tasks.py`. The UI polls via `dcc.Interval`. On server restart, `_reset_stale_statuses()` in `db.py` rolls back any papers stuck in `processing` to `idle`, so they can be re-triggered.

### Pages (`pages/`)

- **`library.py`** — AG Grid table with custom JS cell renderers (`StatusBadge`, `ActionButtons` in `assets/dashAgGridComponentFunctions.js`). Navigation to reader uses a `dcc.Store` + clientside callback doing `window.location.href` (plain `dcc.Location` updates don't force a re-render on the target page). Polling interval dynamically adjusts: 3s when background tasks are running, 30s otherwise.
- **`reader.py`** — Reading page with left tabs (`PDF 原文` / `知识卡片` / `分享` / `对话` / `翻译`) and a right-side constant info panel for metadata, abstract EN/ZH, tags and related actions. The `PDF 原文` tab embeds the browser's own PDF viewer (`html.Iframe` → `/pdf/<id>` inside `div#pdf-viewer`, which `assets/custom.css` styles as the paper sheet); the former custom pdf.js canvas viewer (`assets/pdfViewer.js`) and its highlight/annotation toolbar were removed — `pdf_annotations` rows and the `/annotations` REST API remain, but no UI surfaces them. `/pdf/<id>` serves `application/pdf` inline with Range support, so the native viewer streams and jumps pages. The knowledge-card tab renders the stored Markdown as an accordion with a TOC-style button index and shows live processing progress from `tasks.get_progress()` while a card is being generated or regenerated. The 对话 tab is the paper's multi-turn chat: session picker, a 依据 switch (`card` / `full_text`), streaming display driven by the `chat-poll` `dcc.Interval`, and the deep link `/reader/3?tab=chat&session=7` handled by `open_session_from_url()`. Components are created dynamically per `paper_id`, which is why `suppress_callback_exceptions=True` is needed globally.
- **`discover.py`** — Task workbench for a fixed papers.cool `cs.IR` source. Opening the page idempotently backfills the latest 30 Monday-Friday tasks; each task links directly to papers.cool using `scheduled_date - 7 days`. Quick add parses pasted share text locally, fetches official English metadata through `fetch_arxiv_metadata_official()`, previews English + Chinese fields, and inserts an overview paper without downloading a PDF or starting a background task.
- **`sessions.py`** — Global chat session management at `/sessions` (a static route, so `_navbar()` picks it up automatically). An AG Grid list of every paper's chat sessions (paper title, session title, 依据, message count, last question, last activity) with search, plus 打开 / 重命名 / 删除 — rename and delete confirm through modals. 打开 reuses the existing clientside `window.location.href` pattern to deep-link into the reader's 对话 tab.
- **`settings.py`** — LLM provider config form. Writes to `storage/config.json`. Includes connection test button. Also configures optional Semantic Scholar API key.

### Key implementation details

- **Python 3.9**: use `Optional[X]` / `List[X]` from `typing`, not `X | Y` or `list[x]`. No variable-width lookbehinds in `re`.
- **Plotly Dash 2.15.0 / dash-bootstrap-components 1.5.0** are the versions actually installed — the pins in `requirements.txt` are stale, so check the environment rather than the file. `dbc.Spinner` has no `className` kwarg (passing it raises `TypeError`; the real knobs are `spinner_class_name` / `fullscreen_class_name`) — use `html.Span(className='spinner-border ...')` instead.
- **`suppress_callback_exceptions=True`** is set globally because reader page components are created dynamically per `paper_id`.
- `authors`, `tags`, `keywords` on `Paper` are stored as JSON strings; use `get_authors()` / `get_tags()` / `get_keywords()` helpers, never parse the column directly.
- Translation and notes are stored per page in the PaperSection model (`text_zh`, `notes_md`); the reader's "Page Notes & Translation" card loads/saves them via `upsert_section()`.
- The AG Grid `ActionButtons` renderer uses `props.setData()` to communicate actions back to Dash callbacks via `cellRendererData`.
- Background tasks are dispatched via `tasks.submit(paper_id, func)` where `func` takes `paper_id` as its only parameter. The task runner prevents duplicate submissions for the same paper.
- **Chat streaming** is provider stream → in-process buffer (`core/chat_runtime.py`) → `dcc.Interval` polling; the finished answer is written to the DB once, when the stream ends. `chat-messages.children` has exactly one writer, `render_chat()` in `pages/reader.py`. The paper context is deliberately placed in the **system** message with history appended at the end, which keeps the prompt prefix stable: measured DeepSeek cache hit **14,720 / 14,920 prompt tokens**. Reordering that assembly (or switching mode) silently loses the cache and multiplies input cost.
- **Verifying a Dash route**: `curl` returning 200 proves **nothing** — the SPA shell is static and a page's layout is built server-side by a callback. Failures like `TypeError: layout() got an unexpected keyword argument 'tab'` (Dash calls `layout(**path_variables, **query_parameters, **states)`, so *any* page whose layout lacks `**kwargs` 500s on *any* query string) surface only when you drive that callback through `/_dash-update-component`. Pull the callback ids and output spec from `/_dash-dependencies`; the page-layout callback is the one whose inputs are `_pages_location.pathname` / `.search`. Layout probes are read-only and safe; never probe a writing callback (see Data safety).
- **Two writers on one prop**: Dash keys a callback by its output plus a hash of its inputs (`<prop>@<md5 of inputs>`), so two callbacks can share an output only when it is declared as `Output(..., allow_duplicate=True)`. Two writers *without* the flag do **not** raise — Dash keeps a single `callback_map` entry and the later registration silently replaces the earlier one, so the first writer simply stops firing. A callback that owns an `allow_duplicate=True` output must use `prevent_initial_call='initial_duplicate'` if it also needs to run on first paint: under Dash 2.15, `allow_duplicate=True` with `prevent_initial_call=False` raises `DuplicateCallback` at import time.
- `Paper.title` / `Paper.abstract` are official English metadata; `Paper.title_zh` / `Paper.abstract_zh` contain user-confirmed Chinese text. Library and reader display English first with optional Chinese subtitle/content.
- Tracking task states are `pending` / `completed` / `skipped`. `core/tracking.py` is the only place that computes the fixed weekday schedule and papers.cool `date` parameter.
- Discover quick add must call `fetch_arxiv_metadata_official()`, not the fallback-enabled `fetch_arxiv_metadata()`. API failure must not create a paper.
- LLM config (`storage/config.json`) structure:
  ```json
  {
    "llm": {
      "provider": "anthropic",
      "api_key": "...",
      "model": "claude-sonnet-4-6",
      "base_url": "",
      "max_tokens": 4096
    },
    "s2_api_key": "..."
  }
  ```
  The `provider` field determines whether `LLMClient` uses the Anthropic SDK or an OpenAI-compatible HTTP endpoint.
