"""Test configuration: redirect database operations to in-memory SQLite."""
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker


@pytest.fixture(autouse=True, scope='session')
def override_db_engine():
    import core.db

    from sqlalchemy.pool import StaticPool

    test_engine = create_engine(
        'sqlite://',
        connect_args={'check_same_thread': False},
        poolclass=StaticPool,
    )
    test_session = sessionmaker(bind=test_engine)
    original_engine = core.db.engine
    original_session = core.db.Session

    core.db.engine = test_engine
    core.db.Session = test_session
    yield
    core.db.engine = original_engine
    core.db.Session = original_session


@pytest.fixture(autouse=True)
def reset_db_schema(override_db_engine):
    import core.db

    core.db.Base.metadata.create_all(core.db.engine)
    yield
    core.db.Base.metadata.drop_all(core.db.engine)
