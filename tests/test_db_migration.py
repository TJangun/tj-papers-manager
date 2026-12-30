"""Schema migration for bilingual papers and deleted browse history."""
from sqlalchemy import create_engine, inspect, text

import core.db


def test_migration_adds_title_zh_and_drops_browsed_papers(monkeypatch):
    old_engine = create_engine('sqlite:///:memory:')
    with old_engine.begin() as connection:
        connection.execute(text("""
            CREATE TABLE papers (
                id INTEGER PRIMARY KEY,
                title TEXT NOT NULL,
                level VARCHAR(20) DEFAULT 'overview',
                source VARCHAR(300),
                raw_references TEXT,
                ai_summary TEXT,
                experiment_data TEXT,
                citation_data TEXT,
                error_msg TEXT,
                pdf_path VARCHAR(500),
                status VARCHAR(20) DEFAULT 'idle'
            )
        """))
        connection.execute(text("""
            CREATE TABLE browsed_papers (
                id INTEGER PRIMARY KEY,
                title TEXT
            )
        """))

    monkeypatch.setattr(core.db, 'engine', old_engine)
    core.db._migrate_old_db()

    schema = inspect(old_engine)
    assert 'title_zh' in {
        column['name'] for column in schema.get_columns('papers')
    }
    assert 'browsed_papers' not in schema.get_table_names()



def test_migration_creates_knowledge_card_column(monkeypatch):
    old_engine = create_engine('sqlite:///:memory:')
    with old_engine.begin() as connection:
        connection.execute(text("""
            CREATE TABLE papers (
                id INTEGER PRIMARY KEY,
                title TEXT NOT NULL,
                level VARCHAR(20) DEFAULT 'overview',
                source VARCHAR(300),
                raw_references TEXT,
                ai_summary TEXT,
                experiment_data TEXT,
                citation_data TEXT,
                error_msg TEXT,
                pdf_path VARCHAR(500),
                status VARCHAR(20) DEFAULT 'idle'
            )
        """))

    monkeypatch.setattr(core.db, 'engine', old_engine)
    core.db._migrate_old_db()

    schema = inspect(old_engine)
    columns = {column['name'] for column in schema.get_columns('papers')}
    assert 'knowledge_card' in columns


def test_migration_creates_ai_qa_column(monkeypatch):
    old_engine = create_engine('sqlite:///:memory:')
    with old_engine.begin() as connection:
        connection.execute(text("""
            CREATE TABLE papers (
                id INTEGER PRIMARY KEY,
                title TEXT NOT NULL,
                level VARCHAR(20) DEFAULT 'overview',
                status VARCHAR(20) DEFAULT 'idle',
                pdf_path VARCHAR(500)
            )
        """))

    monkeypatch.setattr(core.db, 'engine', old_engine)
    core.db._migrate_old_db()

    schema = inspect(old_engine)
    columns = {column['name'] for column in schema.get_columns('papers')}
    assert 'ai_qa' in columns
