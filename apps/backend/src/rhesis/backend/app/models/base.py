import uuid

from nanoid import generate
from sqlalchemy import (
    Column,
    DateTime,
    String,
    func,
    text,
)
from sqlalchemy.ext.hybrid import hybrid_property
from sqlalchemy.orm import as_declarative, declared_attr

from rhesis.backend.app.models.guid import GUID

# Define a custom alphabet without underscores
custom_alphabet = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"


@as_declarative()
class Base:
    # eager_defaults=False and the Python-side id below are what let SQLAlchemy write
    # a flush of N rows as one statement. Undoing either is silent and costly; both are
    # checked by tests/backend/utils/test_bulk_insert_batching.py, which explains why.
    __mapper_args__ = {"eager_defaults": False}

    id = Column(
        GUID(),
        primary_key=True,
        index=True,
        unique=True,
        default=uuid.uuid4,
        # Kept for inserts that do not go through the ORM.
        server_default=text("gen_random_uuid()"),
    )
    nano_id = Column(
        String, unique=True, default=lambda: generate(size=12, alphabet=custom_alphabet)
    )
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

    # Soft delete support
    deleted_at = Column(DateTime(timezone=True), nullable=True, index=True)

    @hybrid_property
    def is_deleted(self):
        """Check if this record is soft-deleted"""
        return self.deleted_at is not None

    @is_deleted.expression
    def is_deleted(cls):
        """SQL expression for is_deleted filter"""
        return cls.deleted_at.isnot(None)

    def soft_delete(self):
        """Mark this record as deleted"""
        from datetime import datetime, timezone

        self.deleted_at = datetime.now(timezone.utc)

    def restore(self):
        """Restore a soft-deleted record"""
        self.deleted_at = None

    @declared_attr
    def __tablename__(cls):
        return cls.__name__.lower()
