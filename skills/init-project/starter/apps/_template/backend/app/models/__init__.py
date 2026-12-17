"""Import each ORM model here so Alembic discovers its metadata."""

from app.core.database import Base

__all__ = ["Base"]
