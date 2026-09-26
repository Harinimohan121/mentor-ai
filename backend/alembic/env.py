"""How Alembic finds the schema and the database.

Two decisions worth stating.

The URL is read from the application's own settings, not from
alembic.ini. A connection string is a secret; putting it in a file that
belongs in version control is how it ends up in version control. This
way there is exactly one place it lives — backend/.env — and exactly one
place it is normalized for psycopg 3.

The metadata is imported from the models, so `alembic revision
--autogenerate` compares the real tables against the real declarations.
Importing them needs no connection, which is why app/db/base.py holds
nothing but the declarative base.
"""

from logging.config import fileConfig

from sqlalchemy import engine_from_config, pool

from alembic import context

# Make the application importable when Alembic is run from backend/.
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.config import settings  # noqa: E402
from app.db.base import Base  # noqa: E402
import app.db.models  # noqa: E402,F401  (registers the tables on Base)

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def _url() -> str:
    """The configured database, already normalized for psycopg 3."""
    if not settings.database_url:
        raise RuntimeError(
            "DATABASE_URL is not set. Add it to backend/.env before running "
            "migrations."
        )
    return settings.database_url


def run_migrations_offline() -> None:
    """Emit SQL to stdout without connecting.

    Useful for reviewing exactly what a migration will do before it
    touches a real database — which is the recommended way to read one
    of these before running it against a project that has learners in
    it.
    """
    context.configure(
        url=_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Connect and run the migrations."""
    section = config.get_section(config.config_ini_section, {})
    section["sqlalchemy.url"] = _url()

    connectable = engine_from_config(
        section,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
