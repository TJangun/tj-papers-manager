"""
Data layer: SQLAlchemy models + CRUD for three-level paper library.
"""
import os
import json
import datetime
import shutil
from typing import Optional, List, Tuple
from sqlalchemy.exc import IntegrityError
from core.arxiv import normalize_arxiv_id
from core.doi import normalize_doi
from sqlalchemy import (
    create_engine, Column, Integer, String, Text,
    CheckConstraint, Date, DateTime, ForeignKey, UniqueConstraint,
)
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker, relationship

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_PATH  = os.path.join(BASE_DIR, 'storage', 'papers.db')
PDF_DIR  = os.path.join(BASE_DIR, 'storage', 'pdfs')
FIGURE_DIR = os.path.join(BASE_DIR, 'storage', 'figures')

engine  = create_engine(f'sqlite:///{DB_PATH}', connect_args={"check_same_thread": False})
Session = sessionmaker(bind=engine)
Base    = declarative_base()


# ──────────────────────────── Models ────────────────────────────

class Paper(Base):
    __tablename__ = 'papers'

    id              = Column(Integer, primary_key=True, autoincrement=True)
    level           = Column(String(20), default='overview')  # overview | browse | deep_read
    title           = Column(Text, nullable=False)
    title_zh        = Column(Text)
    authors         = Column(Text)        # JSON list of strings
    year            = Column(Integer)
    source          = Column(String(300)) # journal / conference / arXiv
    doi             = Column(String(200), unique=True, nullable=True)
    arxiv_id        = Column(String(50),  unique=True, nullable=True)
    abstract        = Column(Text)
    abstract_zh     = Column(Text)
    keywords        = Column(Text)        # JSON list of strings
    raw_references  = Column(Text)        # JSON list of raw reference strings
    ai_summary      = Column(Text)        # browse+: Markdown multi-section summary
    experiment_data = Column(Text)        # browse+: JSON structured experiment extraction
    citation_data   = Column(Text)        # browse+: JSON structured citations + matched edges
    knowledge_card  = Column(Text)        # browse+: 14-section knowledge card Markdown
    ai_qa           = Column(Text)        # browse+: JSON list of {q, a, created_at}
    translation_text = Column(Text)       # deep_read: full Doubao translation output
    doubao_url      = Column(Text)       # deep_read: saved Doubao thread URL
    pdf_path        = Column(String(500)) # browse+: PDF file path
    status          = Column(String(20), default='idle')  # idle | processing | done | error
    error_msg       = Column(Text)        # most recent error
    rating          = Column(Integer, default=0)  # 0-5
    tags            = Column(Text)        # JSON list of strings
    created_at      = Column(DateTime, default=datetime.datetime.utcnow)
    read_at         = Column(DateTime)

    sections = relationship('PaperSection', back_populates='paper',
                            cascade='all, delete-orphan')
    annotations = relationship('PdfAnnotation', back_populates='paper',
                               cascade='all, delete-orphan')
    chat_sessions = relationship('ChatSession', back_populates='paper',
                                 cascade='all, delete-orphan')

    # ── helpers ──────────────────────────────────────────────────
    def get_authors(self):
        return json.loads(self.authors) if self.authors else []

    def set_authors(self, lst):
        self.authors = json.dumps(lst, ensure_ascii=False)

    def get_tags(self):
        return json.loads(self.tags) if self.tags else []

    def set_tags(self, lst):
        self.tags = json.dumps(lst, ensure_ascii=False)

    def get_keywords(self):
        return json.loads(self.keywords) if self.keywords else []

    def authors_str(self):
        authors = self.get_authors()
        if not authors:
            return ''
        if len(authors) <= 3:
            return ', '.join(authors)
        return ', '.join(authors[:3]) + ' et al.'

    def to_dict(self):
        return {
            'id':              self.id,
            'level':           self.level,
            'title':           self.title,
            'title_zh':        self.title_zh,
            'authors':         self.authors_str(),
            'year':            self.year,
            'source':          self.source,
            'doi':             self.doi,
            'arxiv_id':        self.arxiv_id,
            'abstract':        self.abstract,
            'abstract_zh':     self.abstract_zh,
            'ai_summary':      self.ai_summary,
            'experiment_data': self.experiment_data,
            'citation_data':   self.citation_data,
            'knowledge_card':  self.knowledge_card,
            'translation_text': self.translation_text,
            'doubao_url':       self.doubao_url,
            'pdf_path':        self.pdf_path,
            'status':          self.status,
            'error_msg':       self.error_msg,
            'rating':          self.rating,
            'tags':            self.get_tags(),
            'created_at':      self.created_at.strftime('%Y-%m-%d') if self.created_at else '',
            'read_at':         self.read_at.strftime('%Y-%m-%d') if self.read_at else '',
        }


class PaperSection(Base):
    """Per-page translation and notes for deep_read level papers."""
    __tablename__ = 'paper_sections'
    __table_args__ = (UniqueConstraint('paper_id', 'page_number'),)

    id          = Column(Integer, primary_key=True, autoincrement=True)
    paper_id    = Column(Integer, ForeignKey('papers.id'), nullable=False)
    page_number = Column(Integer, nullable=False)
    text_en     = Column(Text)  # English text for this page
    text_zh     = Column(Text)  # Chinese translation
    notes_md    = Column(Text)  # Markdown notes
    created_at  = Column(DateTime, default=datetime.datetime.utcnow)
    updated_at  = Column(DateTime, default=datetime.datetime.utcnow,
                         onupdate=datetime.datetime.utcnow)

    paper = relationship('Paper', back_populates='sections')

    def to_dict(self):
        return {
            'id':          self.id,
            'paper_id':    self.paper_id,
            'page_number': self.page_number,
            'text_en':     self.text_en,
            'text_zh':     self.text_zh,
            'notes_md':    self.notes_md,
            'created_at':  self.created_at.strftime('%Y-%m-%d %H:%M') if self.created_at else '',
            'updated_at':  self.updated_at.strftime('%Y-%m-%d %H:%M') if self.updated_at else '',
        }


class PdfAnnotation(Base):
    """Highlight and underline annotations drawn on PDF pages."""
    __tablename__ = 'pdf_annotations'

    id          = Column(Integer, primary_key=True, autoincrement=True)
    paper_id    = Column(Integer, ForeignKey('papers.id', ondelete='CASCADE'), nullable=False)
    page_number = Column(Integer, nullable=False)
    rect        = Column(Text, nullable=False)   # JSON: [x0, y0, x1, y1]
    type        = Column(String(20), default='highlight')  # highlight | underline
    color       = Column(String(20), default='#ffeb3b')
    created_at  = Column(DateTime, default=datetime.datetime.utcnow)

    paper = relationship('Paper', back_populates='annotations')

    def to_dict(self):
        return {
            'id':          self.id,
            'paper_id':    self.paper_id,
            'page_number': self.page_number,
            'rect':        json.loads(self.rect) if self.rect else [],
            'type':        self.type,
            'color':       self.color,
            'created_at':  self.created_at.strftime('%Y-%m-%d %H:%M:%S') if self.created_at else '',
        }


class ChatSession(Base):
    """一篇论文下的一段多轮对话。"""
    __tablename__ = 'chat_sessions'

    id           = Column(Integer, primary_key=True, autoincrement=True)
    paper_id     = Column(Integer, ForeignKey('papers.id'), nullable=False)
    title        = Column(Text)
    context_mode = Column(String(20), default='card')  # card | full_text
    created_at   = Column(DateTime, default=datetime.datetime.utcnow)
    updated_at   = Column(DateTime, default=datetime.datetime.utcnow)

    paper    = relationship('Paper', back_populates='chat_sessions')
    messages = relationship('ChatMessage', back_populates='session',
                            cascade='all, delete-orphan',
                            order_by='ChatMessage.id')

    def to_dict(self):
        return {
            'id':           self.id,
            'paper_id':     self.paper_id,
            'title':        self.title,
            'context_mode': self.context_mode,
            'created_at':   self.created_at.strftime('%Y-%m-%d %H:%M') if self.created_at else '',
            'updated_at':   self.updated_at.strftime('%Y-%m-%d %H:%M') if self.updated_at else '',
        }


class ChatMessage(Base):
    """会话中的一条消息。status: streaming | done | error | interrupted。"""
    __tablename__ = 'chat_messages'

    id         = Column(Integer, primary_key=True, autoincrement=True)
    session_id = Column(Integer, ForeignKey('chat_sessions.id', ondelete='CASCADE'),
                        nullable=False)
    role       = Column(String(20), nullable=False)     # user | assistant
    content    = Column(Text, default='')
    status     = Column(String(20), default='done')
    error_msg  = Column(Text)
    created_at = Column(DateTime, default=datetime.datetime.utcnow)

    session = relationship('ChatSession', back_populates='messages')

    def to_dict(self):
        return {
            'id':         self.id,
            'session_id': self.session_id,
            'role':       self.role,
            'content':    self.content or '',
            'status':     self.status,
            'error_msg':  self.error_msg,
            'created_at': self.created_at.strftime('%Y-%m-%d %H:%M') if self.created_at else '',
        }


class TrackingTask(Base):
    """One persistent papers.cool check for a scheduled weekday."""
    __tablename__ = 'tracking_tasks'
    __table_args__ = (
        UniqueConstraint('source_key', 'scheduled_date'),
        CheckConstraint(
            "status IN ('pending', 'completed', 'skipped')",
            name='ck_tracking_task_status',
        ),
    )

    id             = Column(Integer, primary_key=True, autoincrement=True)
    source_key     = Column(String(50), nullable=False)
    scheduled_date = Column(Date, nullable=False)
    source_date    = Column(Date, nullable=False)
    source_url     = Column(Text, nullable=False)
    status         = Column(String(20), nullable=False, default='pending')
    created_at     = Column(DateTime, nullable=False,
                            default=datetime.datetime.utcnow)
    handled_at     = Column(DateTime)

    def to_dict(self):
        return {
            'id': self.id,
            'source_key': self.source_key,
            'scheduled_date': self.scheduled_date.isoformat(),
            'source_date': self.source_date.isoformat(),
            'source_url': self.source_url,
            'status': self.status,
            'created_at': self.created_at.strftime('%Y-%m-%d %H:%M')
                if self.created_at else '',
            'handled_at': self.handled_at.strftime('%Y-%m-%d %H:%M')
                if self.handled_at else '',
        }


class TranslationJob(Base):
    """One AI page-by-page vision translation run for a deep-read paper.

    status: pending | running | cancelling | done | partial | error | cancelled | interrupted
    """
    __tablename__ = 'translation_jobs'

    id              = Column(Integer, primary_key=True, autoincrement=True)
    paper_id        = Column(Integer, ForeignKey('papers.id', ondelete='CASCADE'),
                             nullable=False, unique=True)
    status          = Column(String(20), nullable=False, default='pending')
    total_pages     = Column(Integer, nullable=False, default=0)
    completed_pages = Column(Integer, nullable=False, default=0)
    failed_pages    = Column(Integer, nullable=False, default=0)
    current_page    = Column(Integer)
    error_msg       = Column(Text)
    created_at      = Column(DateTime, default=datetime.datetime.utcnow)
    updated_at      = Column(DateTime, default=datetime.datetime.utcnow,
                             onupdate=datetime.datetime.utcnow)
    started_at      = Column(DateTime)
    finished_at     = Column(DateTime)

    pages = relationship('TranslationPage', back_populates='job',
                         cascade='all, delete-orphan',
                         order_by='TranslationPage.page_number')

    def to_dict(self):
        return {
            'id':              self.id,
            'paper_id':        self.paper_id,
            'status':          self.status,
            'total_pages':     self.total_pages or 0,
            'completed_pages': self.completed_pages or 0,
            'failed_pages':    self.failed_pages or 0,
            'current_page':    self.current_page,
            'error_msg':       self.error_msg,
            'created_at':      self.created_at.strftime('%Y-%m-%d %H:%M') if self.created_at else '',
            'updated_at':      self.updated_at.strftime('%Y-%m-%d %H:%M') if self.updated_at else '',
            'started_at':      self.started_at.strftime('%Y-%m-%d %H:%M') if self.started_at else '',
            'finished_at':     self.finished_at.strftime('%Y-%m-%d %H:%M') if self.finished_at else '',
        }


class TranslationPage(Base):
    """Persisted structured bilingual blocks and usage for one PDF page."""
    __tablename__ = 'translation_pages'
    __table_args__ = (UniqueConstraint('job_id', 'page_number'),)

    id                = Column(Integer, primary_key=True, autoincrement=True)
    job_id            = Column(Integer, ForeignKey('translation_jobs.id', ondelete='CASCADE'),
                               nullable=False, index=True)
    page_number       = Column(Integer, nullable=False)
    status            = Column(String(20), nullable=False, default='pending')  # pending | processing | done | error
    blocks_json       = Column(Text)
    error_msg         = Column(Text)
    attempts          = Column(Integer, nullable=False, default=0)
    api_calls         = Column(Integer, nullable=False, default=0)
    prompt_tokens     = Column(Integer, nullable=False, default=0)
    completion_tokens = Column(Integer, nullable=False, default=0)
    reasoning_tokens  = Column(Integer, nullable=False, default=0)
    elapsed_ms        = Column(Integer, nullable=False, default=0)
    created_at        = Column(DateTime, default=datetime.datetime.utcnow)
    updated_at        = Column(DateTime, default=datetime.datetime.utcnow,
                               onupdate=datetime.datetime.utcnow)

    job = relationship('TranslationJob', back_populates='pages')

    def get_blocks(self) -> list:
        if not self.blocks_json:
            return []
        try:
            data = json.loads(self.blocks_json)
            return data if isinstance(data, list) else []
        except (TypeError, ValueError):
            return []


# ──────────────────────────── Init ──────────────────────────────

def init_db():
    os.makedirs(PDF_DIR, exist_ok=True)
    Base.metadata.create_all(engine)
    _migrate_old_db()
    _reset_stale_statuses()
    reset_stale_chat_messages()
    _reset_stale_translation_jobs()


def _reset_stale_statuses():
    """On startup, roll back papers stuck in 'processing' to 'idle'."""
    with Session() as s:
        stale = s.query(Paper).filter(Paper.status == 'processing').all()
        for p in stale:
            p.status = 'idle'
            p.error_msg = 'Server restart, task interrupted, please retry'
        if stale:
            s.commit()


def _reset_stale_translation_jobs():
    """Roll back in-flight AI translation state after a server restart.

    Done pages are preserved so the user can resume; a page that was being
    translated when the process died is marked failed and is retryable.
    """
    with Session() as s:
        jobs = s.query(TranslationJob).filter(
            TranslationJob.status.in_(('pending', 'running', 'cancelling'))
        ).all()
        for job in jobs:
            for page in job.pages:
                if page.status == 'processing':
                    page.status = 'error'
                    page.error_msg = '服务重启，该页翻译中断，可重试'
                elif page.status == 'pending' and job.status == 'running':
                    # Never started before the restart; leave it pending for resume.
                    pass
            job.status = 'interrupted'
            job.current_page = None
            job.error_msg = '服务重启，翻译任务中断，已完成页面已保留，可点击继续翻译'
            job.completed_pages = sum(1 for p in job.pages if p.status == 'done')
            job.failed_pages = sum(1 for p in job.pages if p.status == 'error')
        if jobs:
            s.commit()


def _migrate_old_db():
    """Add columns to existing databases from v1 schema."""
    from sqlalchemy import inspect, text
    insp = inspect(engine)
    existing = {c['name'] for c in insp.get_columns('papers')}
    with engine.begin() as conn:
        new_cols = {
            'level':           "VARCHAR(20) DEFAULT 'overview'",
            'source':          'VARCHAR(300)',
            'raw_references':  'TEXT',
            'ai_summary':      'TEXT',
            'experiment_data': 'TEXT',
            'citation_data':   'TEXT',
            'knowledge_card':  'TEXT',
            'translation_text': 'TEXT',
            'doubao_url':       'TEXT',
            'ai_qa':            'TEXT',
            'error_msg':       'TEXT',
            'title_zh':        'TEXT',
        }
        for col, col_def in new_cols.items():
            if col not in existing:
                conn.execute(text(f'ALTER TABLE papers ADD COLUMN {col} {col_def}'))
        # Venue → source migration: if venue still exists, copy data to source
        if 'venue' in existing:
            # source may already have been created by create_all; copy data over
            conn.execute(text(
                "UPDATE papers SET source = venue WHERE (source IS NULL OR source = '') AND venue IS NOT NULL AND venue != ''"
            ))
        # Migrate old status values: if status is one of the old pipeline values
        # and paper has pdf, set level to browse; if translated, set level to deep_read
        # Otherwise keep level as overview
        conn.execute(text(
            "UPDATE papers SET level = 'browse' WHERE pdf_path IS NOT NULL AND pdf_path != '' AND level = 'overview'"
        ))
        conn.execute(text(
            "UPDATE papers SET level = 'deep_read' WHERE status IN ('translated', 'read') AND level IN ('overview', 'browse')"
        ))
        # Reset old pipeline statuses to idle/done/error
        conn.execute(text(
            "UPDATE papers SET status = 'done' WHERE status IN ('downloaded', 'parsed', 'translated', 'read')"
        ))
        conn.execute(text(
            "UPDATE papers SET status = 'idle' WHERE status = 'pending'"
        ))
        conn.execute(text('DROP TABLE IF EXISTS browsed_papers'))


# ──────────────────────────── CRUD ──────────────────────────────

def get_session():
    return Session()


def list_papers(search: str = '', level: str = '', tag: str = '') -> List[dict]:
    with Session() as s:
        q = s.query(Paper)
        if search:
            like = f'%{search}%'
            q = q.filter(
                Paper.title.ilike(like) |
                Paper.title_zh.ilike(like) |
                Paper.authors.ilike(like) |
                Paper.abstract.ilike(like) |
                Paper.abstract_zh.ilike(like)
            )
        if level:
            q = q.filter(Paper.level == level)
        if tag:
            q = q.filter(Paper.tags.ilike(f'%{tag}%'))
        papers = q.order_by(Paper.created_at.desc()).all()
        return [p.to_dict() for p in papers]


def get_paper(paper_id: int) -> Optional[Paper]:
    with Session() as s:
        return s.query(Paper).get(paper_id)


def _canonical_arxiv_match(s, arxiv_id: str) -> Optional[Paper]:
    clean_id = normalize_arxiv_id(arxiv_id)
    if not clean_id:
        return None
    candidates = s.query(Paper).filter(Paper.arxiv_id.isnot(None)).all()
    return next(
        (paper for paper in candidates
         if normalize_arxiv_id(paper.arxiv_id) == clean_id),
        None,
    )


def get_paper_by_arxiv_id(arxiv_id: str) -> Optional[dict]:
    with Session() as s:
        paper = _canonical_arxiv_match(s, arxiv_id)
        return paper.to_dict() if paper else None


def create_overview_paper_if_missing(arxiv_id: str, **kwargs) -> Tuple[int, bool]:
    clean_id = normalize_arxiv_id(arxiv_id)
    if not clean_id:
        raise ValueError('arXiv ID is required')

    with Session() as s:
        existing = _canonical_arxiv_match(s, clean_id)
        if existing:
            return existing.id, False

        values = dict(kwargs)
        values.update({
            'arxiv_id': clean_id,
            'level': 'overview',
            'status': 'idle',
        })
        paper = Paper(**values)
        s.add(paper)
        try:
            s.commit()
            s.refresh(paper)
            return paper.id, True
        except IntegrityError:
            s.rollback()
            existing = _canonical_arxiv_match(s, clean_id)
            if existing:
                return existing.id, False
            raise


def _canonical_doi_match(s, doi: str) -> Optional[Paper]:
    """Match a DOI case-insensitively, since DOIs are case-insensitive by spec."""
    clean = normalize_doi(doi)
    if not clean:
        return None
    candidates = s.query(Paper).filter(Paper.doi.isnot(None)).all()
    return next(
        (paper for paper in candidates
         if normalize_doi(paper.doi).lower() == clean.lower()),
        None,
    )


def get_paper_by_doi(doi: str) -> Optional[dict]:
    with Session() as s:
        paper = _canonical_doi_match(s, doi)
        return paper.to_dict() if paper else None


def create_overview_paper_for_doi_if_missing(doi: str, **kwargs) -> Tuple[int, bool]:
    """Insert an overview paper keyed by DOI; mirrors the arXiv version."""
    clean = normalize_doi(doi)
    if not clean:
        raise ValueError('DOI is required')

    with Session() as s:
        existing = _canonical_doi_match(s, clean)
        if existing:
            return existing.id, False

        values = dict(kwargs)
        values.update({
            'doi': clean,
            'level': 'overview',
            'status': 'idle',
        })
        paper = Paper(**values)
        s.add(paper)
        try:
            s.commit()
            s.refresh(paper)
            return paper.id, True
        except IntegrityError:
            s.rollback()
            existing = _canonical_doi_match(s, clean)
            if existing:
                return existing.id, False
            raise


def list_papers_with_arxiv_id() -> List[dict]:
    """Candidate rows for metadata backfill: every paper carrying an arXiv ID."""
    with Session() as s:
        papers = s.query(Paper).filter(Paper.arxiv_id.isnot(None)).all()
        return [
            {
                'id':       p.id,
                'arxiv_id': p.arxiv_id,
                'title':    p.title,
                'title_zh': p.title_zh,
                'year':     p.year,
                'source':   p.source,
            }
            for p in papers
            if (p.arxiv_id or '').strip()
        ]


def add_paper(**kwargs) -> Paper:
    with Session() as s:
        paper = Paper(**kwargs)
        s.add(paper)
        s.commit()
        s.refresh(paper)
        return paper


def update_paper(paper_id: int, **kwargs) -> bool:
    with Session() as s:
        paper = s.query(Paper).get(paper_id)
        if not paper:
            return False
        for k, v in kwargs.items():
            setattr(paper, k, v)
        s.commit()
        return True


def delete_paper(paper_id: int) -> bool:
    with Session() as s:
        paper = s.query(Paper).get(paper_id)
        if not paper:
            return False
        jobs = s.query(TranslationJob).filter(TranslationJob.paper_id == paper_id).all()
        for job in jobs:
            s.delete(job)
        if paper.pdf_path and os.path.exists(paper.pdf_path):
            os.remove(paper.pdf_path)
        s.delete(paper)
        s.commit()
    shutil.rmtree(os.path.join(FIGURE_DIR, f'paper_{paper_id}'), ignore_errors=True)
    return True


def stats() -> dict:
    with Session() as s:
        total      = s.query(Paper).count()
        overview   = s.query(Paper).filter(Paper.level == 'overview').count()
        browse     = s.query(Paper).filter(Paper.level == 'browse').count()
        deep_read  = s.query(Paper).filter(Paper.level == 'deep_read').count()
        return {
            'total':     total,
            'overview':  overview,
            'browse':    browse,
            'deep_read': deep_read,
        }


def get_paper_detail(paper_id: int) -> Optional[dict]:
    """Return full detail dict with authors_list, tags, keywords, sections."""
    with Session() as s:
        paper = s.query(Paper).get(paper_id)
        if not paper:
            return None
        d = paper.to_dict()
        d['authors_list'] = paper.get_authors()
        d['tags']         = paper.get_tags()
        d['keywords']     = paper.get_keywords()
        d['sections']     = [sec.to_dict() for sec in paper.sections]
        return d


def create_chat_session(paper_id: int, title: Optional[str] = None,
                        context_mode: str = 'card') -> int:
    with Session() as s:
        session = ChatSession(paper_id=paper_id, title=title or '新会话',
                              context_mode=context_mode)
        s.add(session)
        s.commit()
        s.refresh(session)
        return session.id


def get_or_create_chat_session(paper_id: int) -> int:
    with Session() as s:
        session = (s.query(ChatSession)
                    .filter(ChatSession.paper_id == paper_id)
                    .order_by(ChatSession.id.desc())
                    .first())
        if session:
            return session.id
    return create_chat_session(paper_id)


def get_chat_session(session_id: int) -> Optional[dict]:
    with Session() as s:
        session = s.query(ChatSession).get(session_id)
        if not session:
            return None
        data = session.to_dict()
        paper = s.query(Paper).get(session.paper_id)
        data['paper_title'] = paper.title if paper else ''
        return data


def list_chat_sessions(paper_id: Optional[int] = None,
                       search: str = '') -> List[dict]:
    """会话列表，最近活跃在前。附带论文标题、消息数与最后一条提问预览。"""
    from sqlalchemy import func

    with Session() as s:
        query = s.query(ChatSession, Paper.title).join(
            Paper, ChatSession.paper_id == Paper.id)
        if paper_id:
            query = query.filter(ChatSession.paper_id == paper_id)

        search = (search or '').strip()
        if search:
            # autoescape=True：否则搜索 '%' / '_' 会被当成 LIKE 通配符，
            # 匹配到所有会话。
            query = query.filter(
                ChatSession.title.contains(search, autoescape=True) |
                Paper.title.contains(search, autoescape=True))

        rows = query.order_by(ChatSession.updated_at.desc(),
                              ChatSession.id.desc()).all()

        ids = [session.id for session, _ in rows]
        counts = {}
        previews = {}
        if ids:
            counts = dict(
                s.query(ChatMessage.session_id, func.count(ChatMessage.id))
                 .filter(ChatMessage.session_id.in_(ids))
                 .group_by(ChatMessage.session_id).all()
            )
            for _mid, sid, content in (
                s.query(ChatMessage.id, ChatMessage.session_id, ChatMessage.content)
                 .filter(ChatMessage.session_id.in_(ids),
                         ChatMessage.role == 'user')
                 .order_by(ChatMessage.id).all()
            ):
                previews[sid] = (content or '')[:80]

        result = []
        for session, paper_title in rows:
            data = session.to_dict()
            data['paper_title'] = paper_title or ''
            data['message_count'] = counts.get(session.id, 0)
            data['last_preview'] = previews.get(session.id, '')
            result.append(data)
        return result


def list_chat_messages(session_id: int) -> List[dict]:
    with Session() as s:
        session = s.query(ChatSession).get(session_id)
        if not session:
            return []
        return [message.to_dict() for message in session.messages]


def add_chat_message(session_id: int, role: str, content: str = '',
                     status: str = 'done',
                     error_msg: Optional[str] = None) -> int:
    with Session() as s:
        message = ChatMessage(session_id=session_id, role=role, content=content,
                              status=status, error_msg=error_msg)
        s.add(message)
        session = s.query(ChatSession).get(session_id)
        if session:
            session.updated_at = datetime.datetime.utcnow()
        s.commit()
        s.refresh(message)
        return message.id


def update_chat_message(message_id: int, **fields) -> bool:
    with Session() as s:
        message = s.query(ChatMessage).get(message_id)
        if not message:
            return False
        for key, value in fields.items():
            setattr(message, key, value)
        s.commit()
        return True


def rename_chat_session(session_id: int, title: str) -> bool:
    with Session() as s:
        session = s.query(ChatSession).get(session_id)
        if not session:
            return False
        session.title = title
        s.commit()
        return True


def set_chat_session_context_mode(session_id: int, mode: str) -> bool:
    with Session() as s:
        session = s.query(ChatSession).get(session_id)
        if not session:
            return False
        session.context_mode = mode
        s.commit()
        return True


def delete_chat_session(session_id: int) -> bool:
    with Session() as s:
        session = s.query(ChatSession).get(session_id)
        if not session:
            return False
        s.delete(session)
        s.commit()
        return True


def reset_stale_chat_messages() -> None:
    """启动时把被中断的流式回复标为 interrupted（对应 _reset_stale_statuses）。"""
    with Session() as s:
        stale = s.query(ChatMessage).filter(
            ChatMessage.status == 'streaming').all()
        for message in stale:
            message.status = 'interrupted'
            message.error_msg = 'Server restart, reply interrupted'
        if stale:
            s.commit()


def upsert_section(paper_id: int, page_number: int,
                   text_en: Optional[str] = None,
                   text_zh: Optional[str] = None,
                   notes_md: Optional[str] = None) -> PaperSection:
    """Create or update a paper section for a given page."""
    with Session() as s:
        sec = s.query(PaperSection).filter(
            PaperSection.paper_id == paper_id,
            PaperSection.page_number == page_number,
        ).first()
        if sec:
            if text_en is not None:
                sec.text_en = text_en
            if text_zh is not None:
                sec.text_zh = text_zh
            if notes_md is not None:
                sec.notes_md = notes_md
            sec.updated_at = datetime.datetime.utcnow()
        else:
            sec = PaperSection(
                paper_id=paper_id,
                page_number=page_number,
                text_en=text_en,
                text_zh=text_zh,
                notes_md=notes_md,
            )
            s.add(sec)
        s.commit()
        s.refresh(sec)
        return sec


def get_sections(paper_id: int) -> List[dict]:
    """Get all sections for a paper, ordered by page_number."""
    with Session() as s:
        sections = s.query(PaperSection).filter(
            PaperSection.paper_id == paper_id
        ).order_by(PaperSection.page_number).all()
        return [sec.to_dict() for sec in sections]


def delete_section(section_id: int) -> bool:
    with Session() as s:
        sec = s.query(PaperSection).get(section_id)
        if not sec:
            return False
        s.delete(sec)
        s.commit()
        return True


# ──────────────────────────── Annotations ─────────────────────────

def get_annotations(paper_id: int, page_number: Optional[int] = None) -> List[dict]:
    """Return annotations for a paper, optionally filtered to one page."""
    with Session() as s:
        q = s.query(PdfAnnotation).filter(PdfAnnotation.paper_id == paper_id)
        if page_number is not None:
            q = q.filter(PdfAnnotation.page_number == page_number)
        return [ann.to_dict() for ann in q.order_by(PdfAnnotation.created_at.asc())]


def add_annotation(paper_id: int, page_number: int, rect: list,
                   type: str = 'highlight', color: str = '#ffeb3b') -> dict:
    """Create and return a new annotation."""
    with Session() as s:
        ann = PdfAnnotation(
            paper_id=paper_id,
            page_number=page_number,
            rect=json.dumps(rect),
            type=type,
            color=color,
        )
        s.add(ann)
        s.commit()
        s.refresh(ann)
        return ann.to_dict()


def delete_annotation(ann_id: int) -> bool:
    """Delete annotation by id. Returns True if deleted."""
    with Session() as s:
        ann = s.query(PdfAnnotation).get(ann_id)
        if not ann:
            return False
        s.delete(ann)
        s.commit()
        return True


TRACKING_TERMINAL_STATUSES = ('completed', 'skipped')


def create_tracking_tasks_if_missing(task_rows: List[dict]) -> int:
    if not task_rows:
        return 0
    normalized_rows = []
    for row in task_rows:
        normalized = dict(row)
        normalized['status'] = 'pending'
        normalized.pop('handled_at', None)
        normalized_rows.append(normalized)
    with Session() as s:
        statement = sqlite_insert(TrackingTask).values(normalized_rows)
        statement = statement.on_conflict_do_nothing(
            index_elements=['source_key', 'scheduled_date']
        )
        result = s.execute(statement)
        s.commit()
        return max(result.rowcount or 0, 0)


def list_tracking_tasks(statuses: Optional[List[str]] = None,
                        source_key: str = '',
                        limit: Optional[int] = None) -> List[dict]:
    with Session() as s:
        query = s.query(TrackingTask)
        if statuses:
            query = query.filter(TrackingTask.status.in_(statuses))
        if source_key:
            query = query.filter(TrackingTask.source_key == source_key)
        if statuses == ['pending']:
            query = query.order_by(TrackingTask.scheduled_date.asc())
        else:
            query = query.order_by(
                TrackingTask.handled_at.desc(), TrackingTask.id.desc()
            )
        if limit is not None:
            query = query.limit(limit)
        return [task.to_dict() for task in query.all()]


def transition_tracking_task(task_id: int, target_status: str) -> bool:
    if target_status not in TRACKING_TERMINAL_STATUSES:
        return False
    with Session() as s:
        updated = s.query(TrackingTask).filter(
            TrackingTask.id == task_id,
            TrackingTask.status == 'pending',
        ).update({
            TrackingTask.status: target_status,
            TrackingTask.handled_at: datetime.datetime.utcnow(),
        }, synchronize_session=False)
        s.commit()
        return updated == 1


def tracking_task_stats(today: Optional[datetime.date] = None,
                        source_key: str = '') -> dict:
    current_day = today or datetime.date.today()
    with Session() as s:
        query = s.query(TrackingTask).filter(
            TrackingTask.status == 'pending'
        )
        if source_key:
            query = query.filter(TrackingTask.source_key == source_key)
        pending = query.count()
        overdue = query.filter(
            TrackingTask.scheduled_date < current_day
        ).count()
        return {'pending': pending, 'overdue': overdue}


# ═══════════════════════════════════════════════════════════════════
# Backward-compatible stubs (to be removed when pages are migrated)
# These exist only so the app imports don't fail. Later tasks in the
# 10-task plan will update each page and remove these stubs.
# ═══════════════════════════════════════════════════════════════════

import logging as _logging
_logger = _logging.getLogger(__name__)

# -- Note stubs (needed by reader.py) --
def add_note(paper_id, content):
    _logger.warning('add_note is a stub — notes moved to PaperSection in Task 6')
    return None


def list_notes(paper_id):
    _logger.warning('list_notes is a stub — notes moved to PaperSection in Task 6')
    return []


def delete_note(note_id):
    _logger.warning('delete_note is a stub — notes moved to PaperSection in Task 6')
    return False

