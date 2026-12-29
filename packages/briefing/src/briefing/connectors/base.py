from __future__ import annotations

import logging
from collections.abc import Sequence
from datetime import datetime
from typing import Protocol, runtime_checkable

from pydantic import BaseModel, Field, field_validator

from ..models import PipelineStatus, RawItem, _ensure_utc, _utc_now
from ..store import BriefingStore

logger = logging.getLogger(__name__)


class FetchError(BaseModel):
    """Non-fatal or connector-level ingestion error captured during a run."""

    connector: str = Field(min_length=1)
    source_key: str | None = None
    error_type: str = Field(min_length=1)
    message: str = Field(min_length=1)
    occurred_at: datetime = Field(default_factory=_utc_now)

    @field_validator("occurred_at", mode="after")
    @classmethod
    def _normalize_utc(cls, value: datetime) -> datetime:
        return _ensure_utc(value)


class FetchBatch(BaseModel):
    """Optional return envelope allowing connectors to report per-feed errors alongside items."""

    items: list[RawItem] = Field(default_factory=list)
    errors: list[FetchError] = Field(default_factory=list)


@runtime_checkable
class SourceConnector(Protocol):
    """Protocol implemented by all Daily Briefing source connectors."""

    @property
    def name(self) -> str: ...

    def fetch(self, since: datetime) -> Sequence[RawItem] | FetchBatch: ...


class FetchResult(BaseModel):
    """Aggregated outcome and error telemetry from a ConnectorRunner execution."""

    since: datetime
    status: PipelineStatus
    items_fetched: int = Field(default=0, ge=0)
    items_persisted: int = Field(default=0, ge=0)
    per_connector_counts: dict[str, int] = Field(default_factory=dict)
    succeeded_connectors: list[str] = Field(default_factory=list)
    failed_connectors: list[str] = Field(default_factory=list)
    errors: list[FetchError] = Field(default_factory=list)

    @field_validator("since", mode="after")
    @classmethod
    def _normalize_utc(cls, value: datetime) -> datetime:
        return _ensure_utc(value)


def _normalize_batch(
    connector_name: str, payload: Sequence[RawItem] | FetchBatch
) -> FetchBatch:
    if isinstance(payload, FetchBatch):
        return payload
    if isinstance(payload, (str, bytes)) or not isinstance(payload, Sequence):
        raise TypeError(
            f"Connector {connector_name!r} must return Sequence[RawItem] or FetchBatch, "
            f"got {type(payload).__name__}"
        )
    items: list[RawItem] = []
    for entry in payload:
        if not isinstance(entry, RawItem):
            raise TypeError(
                f"Connector {connector_name!r} yielded non-RawItem entry: "
                f"{type(entry).__name__}"
            )
        items.append(entry)
    return FetchBatch(items=items)


class ConnectorRunner:
    """Runs registered SourceConnectors with per-connector error isolation."""

    def __init__(
        self,
        store: BriefingStore,
        connectors: Sequence[SourceConnector] = (),
    ) -> None:
        self._store = store
        self._connectors = list(connectors)

    def run(self, since: datetime) -> FetchResult:
        utc_since = _ensure_utc(since)
        errors: list[FetchError] = []
        per_connector_counts: dict[str, int] = {}
        succeeded_connectors: list[str] = []
        failed_connectors: list[str] = []
        items_fetched = 0
        items_persisted = 0

        for connector in self._connectors:
            connector_name = str(getattr(connector, "name", "") or "").strip()
            if not connector_name:
                connector_name = type(connector).__name__

            try:
                raw_result = connector.fetch(utc_since)
                batch = _normalize_batch(connector_name, raw_result)
                for item in batch.items:
                    self._store.upsert_raw_item(item)
            except Exception as exc:
                logger.warning(
                    "Connector %r failed during fetch/persist: %s",
                    connector_name,
                    exc,
                    exc_info=True,
                )
                failed_connectors.append(connector_name)
                errors.append(
                    FetchError(
                        connector=connector_name,
                        error_type=type(exc).__name__,
                        message=str(exc) or type(exc).__name__,
                    )
                )
                continue

            count = len(batch.items)
            items_fetched += count
            items_persisted += count
            per_connector_counts[connector_name] = (
                per_connector_counts.get(connector_name, 0) + count
            )
            succeeded_connectors.append(connector_name)
            if batch.errors:
                errors.extend(batch.errors)

        status: PipelineStatus
        if not errors:
            status = "succeeded"
        elif succeeded_connectors or items_persisted > 0:
            status = "partial_failure"
        else:
            status = "failed"

        return FetchResult(
            since=utc_since,
            status=status,
            items_fetched=items_fetched,
            items_persisted=items_persisted,
            per_connector_counts=per_connector_counts,
            succeeded_connectors=succeeded_connectors,
            failed_connectors=failed_connectors,
            errors=errors,
        )
