# PDF Annotations Design

**Date:** 2026-07-23
**Status:** draft
**Goal:** Replace the browser-native PDF iframe with a pdf.js viewer that supports highlight and underline annotations persisted to the server database.

## Motivation

The current reader page (`pages/reader.py`) embeds the PDF via a plain `<iframe src="/pdf/<paper_id>">`. The browser's built-in PDF viewer allows drawing, highlighting, and text annotation, but those annotations are stored only in the browser's local cache. They are lost on page refresh, server restart, or when opening the paper from a different browser or device.

There is no browser API to extract annotations from the native PDF viewer or to write modified PDFs back. The only viable path to persisted annotations is to replace the native viewer with a custom renderer that captures annotation coordinates and stores them server-side.

## Scope

- **In scope:** highlight (semi-transparent rectangle overlay) and underline (thin line under text) on PDF pages. Stored per-page in SQLite. Loaded on page open and page turn. Toolbar with highlight/underline tool selection, undo, and delete-selected.
- **Out of scope:** freehand drawing, text sticky notes, annotation export to PDF, collaborative annotations, annotation search, offline support with local-fallback sync, mobile/touch interaction polish.

## Architecture overview

| Layer | File(s) | Change |
|---|---|---|
| Database model + CRUD | `core/db.py` | New `PdfAnnotation` model, `get_annotations`, `add_annotation`, `delete_annotation` |
| Server routes | `app.py` | New Flask routes: `GET/POST /annotations/<paper_id>`, `DELETE /annotations/<paper_id>/<ann_id>` |
| Reader page layout | `pages/reader.py` | `_build_pdf_panel` switches from `html.Iframe` to a `div#pdf-viewer` container; injects pdf.js CDN script and `pdfViewer.js` |
| Frontend viewer + annotation UI | `assets/pdfViewer.js` (new) | pdf.js renderer, transparent annotation-canvas overlay, toolbar, mouse interaction, fetch-based CRUD |
| Tests | `tests/test_annotations.py` (new) | CRUD tests for `PdfAnnotation` |

No new Python dependencies. pdf.js loaded from CDN (`cdnjs.cloudflare.com`). No build tooling required.

### Data flow

```
User opens reader
  → pdf.js renders page 1 into <canvas id="pdf-page-canvas">
  → JS fetches GET /annotations/<paper_id>?page=1
  → draws saved annotations onto <canvas id="annotation-canvas">

User draws a highlight
  → mousedown on annotation-canvas records start (x,y)
  → mousemove extends the preview rect
  → mouseup finalises → POST /annotations/<paper_id> with {page, rect, type, color}
  → returned annotation (with server-assigned id) added to local state

User clicks Undo
  → most recent annotation removed from local state
  → DELETE /annotations/<paper_id>/<ann_id> sent to server

User turns page
  → pdf.js renders new page
  → annotation-canvas cleared
  → annotations for new page fetched and drawn
```

### Why Flask routes instead of Dash callbacks

Annotation operations are pure data reads/writes (JSON in, JSON out). They don't update any Dash component tree. Using Flask routes keeps request bodies small, avoids the Dash callback overhead, and lets `pdfViewer.js` use plain `fetch()` without wiring through `clientside_callback`.

---

## Database

### PdfAnnotation model

```python
class PdfAnnotation(Base):
    __tablename__ = 'pdf_annotations'

    id          = Column(Integer, primary_key=True, autoincrement=True)
    paper_id    = Column(Integer, ForeignKey('papers.id', ondelete='CASCADE'), nullable=False)
    page_number = Column(Integer, nullable=False)
    rect        = Column(Text, nullable=False)   # JSON array: [x0, y0, x1, y1] in canvas coordinates
    type        = Column(String(20), default='highlight')  # 'highlight' | 'underline'
    color       = Column(String(20), default='#ffeb3b')
    created_at  = Column(DateTime, default=datetime.datetime.utcnow)

    paper = relationship('Paper', backref='annotations')
```

`rect` stores `[x0, y0, x1, y1]` as a JSON string. These are canvas-space coordinates (not PDF-internal coordinates), which means they are resolution-dependent. The pdf.js `render()` call uses a fixed scale factor, so coordinates remain consistent across sessions for the same paper.

### CRUD

```python
def get_annotations(paper_id: int, page_number: Optional[int] = None) -> List[dict]
    # Returns all annotations for a paper, optionally filtered by page.
    # Ordered by created_at ascending.

def add_annotation(paper_id: int, page_number: int, rect: list,
                   type: str = 'highlight', color: str = '#ffeb3b') -> dict
    # Inserts and returns the new row as a dict.

def delete_annotation(ann_id: int) -> bool
    # Deletes by id. Returns True if a row was deleted.
```

Follow existing patterns in `core/db.py`: session-scoped, commit inside the function, return dict via `.to_dict()`.

Table creation is automatic via `Base.metadata.create_all(engine)` in `init_db()`.

---

## Server routes

Added to `app.py`, mounted on the existing Flask `server` object:

### GET /annotations/\<paper_id\>

Query param `?page=N` (optional). Returns all annotations for the paper, filtered to that page when provided.

Response: `200` with JSON array `[{id, paper_id, page_number, rect, type, color, created_at}, ...]`.

### POST /annotations/\<paper_id\>

Request body: `{"page_number": int, "rect": [x0,y0,x1,y1], "type": "highlight"|"underline", "color": "#hex"}`.

Inserts via `add_annotation()`. Response: `201` with the created annotation as JSON.

### DELETE /annotations/\<paper_id\>/\<ann_id\>

Deletes via `delete_annotation(ann_id)`. Response: `204` no content.

---

## Frontend: pdfViewer.js

A single new file `assets/pdfViewer.js`, plain ES module JavaScript (no framework). Loaded via a `<script type="module">` tag injected by `reader.py`.

### DOM structure

```html
<div id="pdf-viewer" data-paper-id="123" data-pdf-url="/pdf/123">
  <div id="annotation-toolbar">
    <button data-tool="highlight" class="active">高亮</button>
    <button data-tool="underline">划线</button>
    <button id="btn-undo">撤销</button>
    <button id="btn-delete-selected">删除选中</button>
  </div>
  <div id="pdf-container" style="position:relative; overflow:auto;">
    <canvas id="pdf-page-canvas"></canvas>
    <canvas id="annotation-canvas" style="position:absolute; top:0; left:0;"></canvas>
  </div>
  <div id="page-controls">
    <button id="btn-prev">◀</button>
    <span id="page-indicator">1 / N</span>
    <button id="btn-next">▶</button>
  </div>
</div>
```

### Interaction states

| State | Trigger | Behaviour |
|---|---|---|
| Idle | Default | Hovered annotation shows highlight border |
| Drawing | mousedown with tool selected | Record start point; draw preview as mouse moves |
| Drawn | mouseup after drawing | Finalise rect, POST to server, add to local state, redraw |
| Selected | click on existing annotation | Show a darker selection border; enable Delete button |
| Undo | click Undo button | Remove last-drawn annotation, DELETE from server |

### Rendering

- pdf.js loads the PDF document once (`pdfjsLib.getDocument(url)`) and caches it.
- On page turn, calls `page.render({canvasContext, viewport})` with a fixed scale (e.g. 1.5) to render the new page.
- The annotation canvas is sized to match the rendered page dimensions exactly (same width/height from the viewport).
- Saved annotations are drawn by iterating the local annotation array and calling `ctx.fillRect()` (highlight) or drawing a thin line (underline).
- The current drawing preview (mousedown→mousemove, before mouseup) is drawn directly and not committed until mouseup.

### Fetch helpers

```js
async function loadAnnotations(paperId, page) { ... }   // GET
async function saveAnnotation(paperId, data) { ... }     // POST → returns created annotation with id
async function removeAnnotation(paperId, annId) { ... }  // DELETE
```

Annotations are held in a module-level `annotations[]` array, indexed by page for fast lookup. On each page turn, if the page's annotations have already been fetched (cache hit), they are drawn immediately without a network request. On initial load, annotations for the current page are fetched.

### Toolbar behaviour

- Tool buttons (`data-tool`) set the active tool. Only one active at a time.
- Undo removes the most recently created annotation (regardless of page). If the user has turned pages since creating it, undo still works by tracking a global creation-order stack.
- Delete-selected removes the currently-clicked annotation. Requires a prior click on an existing annotation to select it.

### Performance notes

- Annotation data per page is tiny (tens to low hundreds of rects = a few KB). Fetching per-page on page turn adds negligible latency.
- pdf.js renders only the current page. The PDF document object is kept in memory; `getPage(n)` fetches page content on demand.
- No pre-rendering of adjacent pages in v1 — keeps memory low. Can be added later if page-turn feel is sluggish on large PDFs.

---

## Reader page changes

`pages/reader.py` — only `_build_pdf_panel` changes:

```python
def _build_pdf_panel(p: dict):
    return html.Div([
        html.Script(
            src='https://cdnjs.cloudflare.com/ajax/libs/pdf.js/4.0.189/pdf.min.mjs',
            type='module',
        ),
        html.Script(src='/assets/pdfViewer.js', type='module'),
        html.Div(
            id='pdf-viewer',
            **{
                'data-paper-id': str(p['id']),
                'data-pdf-url': f'/pdf/{p["id"]}',
            },
            style={
                'width': '100%',
                'height': 'calc(100vh - 120px)',
                'overflow': 'auto',
            },
        ),
    ])
```

The existing `has_pdf` gating logic (only show viewer when `level in ('browse','deep_read')` and `pdf_path` exists) is preserved unchanged.

No new Dash callbacks are needed. All annotation I/O goes through the Flask routes.

---

## Testing

### test_annotations.py (new)

```python
def test_add_and_get_annotations():
    # Create a paper, add 2 annotations on different pages, get by page and all.

def test_delete_annotation():
    # Add, delete, verify it's gone.

def test_cascade_delete_on_paper_delete():
    # Delete a paper, verify its annotations are also deleted.

def test_get_empty_returns_list():
    # Paper with no annotations → get returns [].
```

Uses the existing in-memory SQLite test fixture (`conftest.py`).

### Existing tests

All existing tests must continue to pass. `test_discover_page.py` checks for `discover-quick-alert` in layout ids — that test should still pass since reader page changes don't touch discover.

---

## File manifest

| File | Action |
|---|---|
| `core/db.py` | Add `PdfAnnotation` model + 3 CRUD functions |
| `app.py` | Add 3 Flask routes |
| `pages/reader.py` | Modify `_build_pdf_panel` |
| `assets/pdfViewer.js` | **Create** — full viewer + annotation UI |
| `tests/test_annotations.py` | **Create** — CRUD tests |

---

## Out of scope (explicitly deferred)

- Freehand pen drawing
- Text sticky notes / comment popups
- Colour picker (default yellow; could be a simple palette later)
- Annotation opacity control
- Mobile / touch event support
- Export annotations to PDF or XFDF
- Annotation search / filter
- Collaborative / multi-user annotations
- Offline caching with server reconciliation
- Pre-rendering adjacent pages for smoother scrolling
