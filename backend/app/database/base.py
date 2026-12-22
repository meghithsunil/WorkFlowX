"""Shared SQLAlchemy declarative base for future model modules."""

from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """Base class for SQLAlchemy models.

    Models are intentionally not imported here and no tables are created at startup.
    """

