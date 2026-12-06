"""Immutable provenance of a normalized market record."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime

from .validators import (
    validate_aware_datetime,
    validate_calendar_date,
    validate_nonempty_string,
    validate_nonnegative_int,
    validate_optional_string,
)


@dataclass(frozen=True, slots=True)
class SourceMetadata:
    """Timestamps, dataset identity and explicit schema version."""

    source_id: str
    dataset_id: str
    retrieved_at: datetime
    event_at: datetime | None = None
    data_date: date | None = None
    schema_version: str = field(kw_only=True)
    provenance: str | None = None
    delay_seconds: int | None = None

    def __post_init__(self) -> None:
        validate_nonempty_string(self.source_id, "source_id")
        validate_nonempty_string(self.dataset_id, "dataset_id")
        validate_nonempty_string(self.schema_version, "schema_version")
        validate_aware_datetime(self.retrieved_at, "retrieved_at")
        if self.event_at is not None:
            validate_aware_datetime(self.event_at, "event_at")
        if self.data_date is not None:
            validate_calendar_date(self.data_date, "data_date")
        validate_optional_string(self.provenance, "provenance")
        validate_nonnegative_int(self.delay_seconds, "delay_seconds")

    @property
    def is_timezone_aware(self) -> bool:
        return self.retrieved_at.utcoffset() is not None

    @property
    def delay_is_known(self) -> bool:
        return self.delay_seconds is not None
