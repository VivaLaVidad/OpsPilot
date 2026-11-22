"""Reusable SQLAlchemy types for PostgreSQL with SQLite test compatibility."""

from enum import StrEnum
from typing import TypeVar

from sqlalchemy import JSON, Enum
from sqlalchemy.dialects.postgresql import JSONB

EnumType = TypeVar("EnumType", bound=StrEnum)
JSON_VALUE = JSON().with_variant(JSONB(), "postgresql")


def enum_type(enum_class: type[EnumType], name: str) -> Enum:
    """Store enum values as constrained strings instead of unmanaged PG enum types."""
    return Enum(
        enum_class,
        name=name,
        native_enum=False,
        create_constraint=True,
        validate_strings=True,
        values_callable=lambda members: [member.value for member in members],
    )
