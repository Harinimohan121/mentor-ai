"""The declarative base every table shares.

Its own module so Alembic can import the metadata without dragging in a
session, an engine or a live connection — `alembic/env.py` needs the
table definitions at import time, and a base that opened a connection to
be imported would make generating a migration require a database.
"""

from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """SQLAlchemy 2.x declarative base for Mentor's tables."""
