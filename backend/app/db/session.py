"""Opening a connection, and deciding where a transaction begins and ends.

Transaction boundaries are a deliberate design decision here, not an
accident of where a session object happened to be passed. `session_scope`
is the only thing that commits, and the orchestrator chooses exactly one
place to wrap: the moment a learner's evidence is recorded.

That choice is the reason for the ContextVar. The learner model, the
assessment store and the video-job store all need the same session, and
threading one through `update_learner_from_result(...)` would mean every
caller and every test had to know about databases in order to call a
function about mastery. The session follows the flow instead, exactly as
the correlation id does — and, like the correlation id, a background
render started inside a scope inherits it rather than borrowing another
thread's.

Absent on purpose: a global `engine` created at import. A missing
DATABASE_URL is a supported way to run this project — the learner model
falls back to memory and behaves as it did before this phase — so
building an engine is deferred until something actually asks for one.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.config import settings

logger = logging.getLogger(__name__)

_engine: Engine | None = None
_factory: sessionmaker[Session] | None = None

# The session the current unit of work is using. None means no
# transaction is open, which is the normal state outside a request and
# the permanent state when no database is configured.
_current: ContextVar[Session | None] = ContextVar("db_session", default=None)


class NoDatabaseConfigured(RuntimeError):
    """Something asked for a session and DATABASE_URL is not set."""


def configure(url: str | None = None, **engine_options) -> Engine:
    """Build the engine. Idempotent, and safe to call at import time.

    `pool_pre_ping` matters more than usual here: Supabase's pooler
    closes idle connections, and without it the first request after a
    quiet period fails on a socket the pool still believed in.
    """
    global _engine, _factory

    target = url or settings.database_url
    if not target:
        raise NoDatabaseConfigured(
            "DATABASE_URL is not set, so there is no database to connect to"
        )

    if _engine is not None and str(_engine.url) == target:
        return _engine

    if _engine is not None:
        _engine.dispose()

    options = {
        "pool_pre_ping": True,
        "pool_size": 5,
        "max_overflow": 5,
        "pool_recycle": 900,
        # Never echo. The URL carries a password and statements carry
        # learner answers; neither belongs in a log.
        "echo": False,
        **engine_options,
    }
    _engine = create_engine(target, **options)
    _factory = sessionmaker(bind=_engine, expire_on_commit=False)
    # Deliberately says nothing about which database, because the only
    # identifying part of the URL is the part that must not be logged.
    logger.info("database engine ready")
    return _engine


def engine() -> Engine:
    """The engine, building it on first use."""
    return _engine if _engine is not None else configure()


def dispose() -> None:
    """Close every pooled connection. For tests and shutdown."""
    global _engine, _factory
    if _engine is not None:
        _engine.dispose()
    _engine = None
    _factory = None


def is_configured() -> bool:
    return bool(settings.database_url)


@contextmanager
def session_scope(existing: Session | None = None) -> Iterator[Session | None]:
    """One transaction: everything inside commits together or not at all.

    Re-entrant. A nested `session_scope` joins the transaction already in
    progress rather than opening a second one, so a repository that
    wraps its own work still takes part in whatever unit of work its
    caller defined — which is what lets the orchestrator commit a
    learner update and an idempotency record as a single fact.

    Only the outermost scope commits or rolls back. An inner block that
    raises therefore still aborts the whole thing, because the exception
    propagates to the block that owns the transaction.

    Yields None when no database is configured, which is why callers
    use `with session_scope():` and reach for the session through
    `current_session()` rather than binding what this yields.
    """
    # No database configured is a supported way to run this project: the
    # stores fall back to memory and behave exactly as they did before
    # this phase. A scope then has nothing to open, and saying so here
    # means every caller can wrap its work in one without first asking
    # whether persistence exists.
    if not is_configured():
        yield None
        return

    active = _current.get()
    if active is not None:
        yield active
        return

    if existing is not None:
        token = _current.set(existing)
        try:
            yield existing
        finally:
            _current.reset(token)
        return

    if _factory is None:
        configure()
    assert _factory is not None

    session = _factory()
    token = _current.set(session)
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        _current.reset(token)
        session.close()


def current_session() -> Session:
    """The session of the transaction in progress.

    Raises rather than quietly opening one. A repository that finds no
    session has been called outside any unit of work, and silently
    starting a transaction it does not own is how writes end up
    committed in pieces.
    """
    session = _current.get()
    if session is None:
        raise NoDatabaseConfigured(
            "no database session is open; wrap this call in session_scope()"
        )
    return session


def has_session() -> bool:
    return _current.get() is not None
