"""Source provenance and timestamp validation."""

from dataclasses import FrozenInstanceError
from datetime import date, datetime, timezone, tzinfo

import pytest

from bond_intelligence.domain import SourceMetadata


class MissingOffset(tzinfo):
    def utcoffset(self, dt):
        return None


@pytest.fixture
def metadata_kwargs():
    return dict(
        source_id="synthetic",
        dataset_id="bonds",
        retrieved_at=datetime(2026, 12, 1, tzinfo=timezone.utc),
        schema_version="test-v1",
    )


def test_valid_creation(metadata_kwargs):
    metadata = SourceMetadata(**metadata_kwargs)
    assert metadata.source_id == "synthetic"
    assert metadata.dataset_id == "bonds"
    assert metadata.is_timezone_aware
    assert metadata.event_at is None
    assert metadata.data_date is None
    assert metadata.schema_version == "test-v1"
    assert metadata.provenance is None
    assert not metadata.delay_is_known


def test_optional_fields_and_historical_data(metadata_kwargs):
    metadata = SourceMetadata(
        **(
            metadata_kwargs
            | dict(
                event_at=datetime(2024, 1, 15, tzinfo=timezone.utc),
                data_date=date(2024, 1, 15),
                provenance="synthetic CSV",
                delay_seconds=3600,
            )
        )
    )
    assert metadata.event_at < metadata.retrieved_at
    assert metadata.data_date == date(2024, 1, 15)
    assert metadata.provenance == "synthetic CSV"
    assert metadata.delay_seconds == 3600 and metadata.delay_is_known


@pytest.mark.parametrize("field", ["retrieved_at", "event_at"])
@pytest.mark.parametrize(
    "value", [datetime(2024, 1, 15), datetime(2024, 1, 15, tzinfo=MissingOffset())]
)
def test_timezone_aware_required(metadata_kwargs, field, value):
    with pytest.raises(ValueError, match="timezone-aware"):
        SourceMetadata(**(metadata_kwargs | {field: value}))


@pytest.mark.parametrize(
    "field,value,error",
    [
        ("source_id", " ", ValueError),
        ("source_id", 1, TypeError),
        ("dataset_id", "", ValueError),
        ("dataset_id", 1, TypeError),
        ("schema_version", "", ValueError),
        ("schema_version", None, TypeError),
        ("retrieved_at", "2024-01-15", TypeError),
        ("event_at", 1, TypeError),
        ("data_date", datetime(2024, 1, 15), TypeError),
        ("data_date", "2024-01-15", TypeError),
        ("provenance", 1, TypeError),
        ("delay_seconds", -1, ValueError),
        ("delay_seconds", True, TypeError),
        ("delay_seconds", 1.5, TypeError),
    ],
)
def test_invalid_fields(metadata_kwargs, field, value, error):
    with pytest.raises(error):
        SourceMetadata(**(metadata_kwargs | {field: value}))


def test_schema_version_required(metadata_kwargs):
    metadata_kwargs.pop("schema_version")
    with pytest.raises(TypeError, match="schema_version"):
        SourceMetadata(**metadata_kwargs)


def test_delay_zero_distinct_from_unknown(metadata_kwargs):
    unknown = SourceMetadata(**metadata_kwargs)
    zero = SourceMetadata(**(metadata_kwargs | {"delay_seconds": 0}))
    assert unknown.delay_seconds is None and not unknown.delay_is_known
    assert zero.delay_seconds == 0 and zero.delay_is_known


def test_immutable(metadata_kwargs):
    metadata = SourceMetadata(**metadata_kwargs)
    with pytest.raises(FrozenInstanceError):
        metadata.source_id = ""
