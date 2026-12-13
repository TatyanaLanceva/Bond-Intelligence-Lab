"""Provider-neutral descriptions for an ISS dataset.

The profile documents a candidate source contract. It does not grant network
permission and is deliberately independent from the HTTP transport.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class IssSourceProfile:
    """Validated description of one ISS dataset and its expected blocks."""

    source_id: str
    dataset_id: str
    schema_version: str
    endpoint_template: str
    blocks: tuple[str, ...]
    notes: str | None = None

    def __post_init__(self) -> None:
        for name in (
            "source_id",
            "dataset_id",
            "schema_version",
            "endpoint_template",
        ):
            value = getattr(self, name)
            if not isinstance(value, str):
                raise TypeError(f"{name} must be str")
            if not value.strip() or value != value.strip():
                raise ValueError(f"{name} must be a nonblank canonical string")
        if not isinstance(self.blocks, tuple) or not self.blocks:
            raise TypeError("blocks must be a nonempty tuple")
        if any(
            not isinstance(block, str) or not block.strip() or block != block.strip()
            for block in self.blocks
        ):
            raise ValueError("blocks must contain canonical nonblank strings")
        if len(set(self.blocks)) != len(self.blocks):
            raise ValueError("blocks must be unique")
        if self.notes is not None:
            if not isinstance(self.notes, str):
                raise TypeError("notes must be str or None")
            if not self.notes.strip() or self.notes != self.notes.strip():
                raise ValueError("notes must be nonblank without surrounding spaces")
