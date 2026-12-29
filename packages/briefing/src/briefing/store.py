import hashlib
from collections.abc import Generator
from contextlib import contextmanager
from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, Protocol, runtime_checkable

from google.cloud import firestore
from google.cloud.firestore_v1.base_query import FieldFilter

from .config import StorageConfig
from .models import (
    BriefingItemRecord,
    BriefingRecord,
    PipelineRunRecord,
    RawItem,
    StoryCluster,
    _ensure_utc,
    make_briefing_id,
)

_SCHEMA_VERSION = 1
_MAX_FIRESTORE_DOC_ID_BYTES = 1500


class StoreError(RuntimeError):
    """Raised when Cloud Firestore or store persistence operations fail."""


def sanitize_doc_id(doc_id: str) -> str:
    """Return a Cloud Firestore-safe document ID free of '/' and reserved segments."""
    if not doc_id or not doc_id.strip():
        raise StoreError("Document ID must be a non-empty string")
    encoded = doc_id.replace("%", "%25").replace("/", "%2F")
    if encoded == ".":
        encoded = "%2E"
    elif encoded == "..":
        encoded = "%2E%2E"
    elif len(encoded) >= 4 and encoded.startswith("__") and encoded.endswith("__"):
        encoded = f"%5F{encoded[1:]}"
    if len(encoded.encode("utf-8")) > _MAX_FIRESTORE_DOC_ID_BYTES:
        digest = hashlib.sha256(doc_id.encode("utf-8")).hexdigest()
        return f"sha256:{digest}"
    return encoded


@runtime_checkable
class BriefingStore(Protocol):
    """Persistence contract for Daily Briefing records."""

    def initialize(self) -> int: ...

    def get_schema_version(self) -> int: ...

    def upsert_raw_item(self, item: RawItem) -> None: ...

    def get_raw_item(self, item_id: str) -> RawItem | None: ...

    def list_raw_items(
        self, since: datetime | None = None, source: str | None = None
    ) -> list[RawItem]: ...

    def get_source_state(self, source_key: str) -> dict[str, Any] | None: ...

    def set_source_state(self, source_key: str, state: dict[str, Any]) -> None: ...

    def upsert_story_cluster(self, cluster: StoryCluster) -> None: ...

    def get_story_cluster(self, cluster_id: str) -> StoryCluster | None: ...

    def upsert_briefing(self, briefing: BriefingRecord) -> None: ...

    def get_briefing_by_date(
        self, edition_date: str, edition_type: Literal["daily", "weekly"] = "daily"
    ) -> BriefingRecord | None: ...

    def upsert_briefing_item(self, item: BriefingItemRecord) -> None: ...

    def list_briefing_items(self, briefing_id: str) -> list[BriefingItemRecord]: ...

    def record_pipeline_run(self, run: PipelineRunRecord) -> None: ...

    def get_pipeline_run(self, run_id: str) -> PipelineRunRecord | None: ...

    def list_pipeline_runs(self, limit: int = 20) -> list[PipelineRunRecord]: ...


def _coerce_firestore_value(value: Any) -> Any:
    """Keep native UTC datetimes intact while coercing Paths for Firestore serialization."""
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, dict):
        return {k: _coerce_firestore_value(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_coerce_firestore_value(v) for v in value]
    return value


def _serialize_model(model: Any) -> dict[str, Any]:
    """Dump Pydantic model preserving native datetime objects for Firestore Timestamps."""
    raw = model.model_dump(mode="python")
    return dict(_coerce_firestore_value(raw))


class InMemoryBriefingStore:
    """In-memory BriefingStore implementation for offline unit tests and dry-runs."""

    def __init__(self) -> None:
        self._schema_version = 0
        self._raw_items: dict[str, dict[str, Any]] = {}
        self._source_states: dict[str, dict[str, Any]] = {}
        self._story_clusters: dict[str, dict[str, Any]] = {}
        self._briefings: dict[str, dict[str, Any]] = {}
        self._briefing_items: dict[str, dict[str, Any]] = {}
        self._pipeline_runs: dict[str, dict[str, Any]] = {}

    def initialize(self) -> int:
        self._schema_version = max(self._schema_version, _SCHEMA_VERSION)
        return self._schema_version

    def get_schema_version(self) -> int:
        return self._schema_version

    def upsert_raw_item(self, item: RawItem) -> None:
        sanitize_doc_id(item.id)
        self._raw_items[item.id] = _serialize_model(item)

    def get_raw_item(self, item_id: str) -> RawItem | None:
        sanitize_doc_id(item_id)
        raw = self._raw_items.get(item_id)
        return RawItem.model_validate(deepcopy(raw)) if raw is not None else None

    def list_raw_items(
        self, since: datetime | None = None, source: str | None = None
    ) -> list[RawItem]:
        utc_since = _ensure_utc(since) if since is not None else None
        items: list[RawItem] = []
        for data in self._raw_items.values():
            item = RawItem.model_validate(deepcopy(data))
            if utc_since is not None and item.published_at < utc_since:
                continue
            if source is not None and item.source != source:
                continue
            items.append(item)
        items.sort(key=lambda item: (item.published_at, item.id), reverse=True)
        return items

    def get_source_state(self, source_key: str) -> dict[str, Any] | None:
        sanitize_doc_id(source_key)
        state = self._source_states.get(source_key)
        return deepcopy(state) if state is not None else None

    def set_source_state(self, source_key: str, state: dict[str, Any]) -> None:
        sanitize_doc_id(source_key)
        coerced = _coerce_firestore_value(dict(state))
        self._source_states[source_key] = deepcopy(dict(coerced))

    def upsert_story_cluster(self, cluster: StoryCluster) -> None:
        sanitize_doc_id(cluster.id)
        self._story_clusters[cluster.id] = _serialize_model(cluster)

    def get_story_cluster(self, cluster_id: str) -> StoryCluster | None:
        sanitize_doc_id(cluster_id)
        raw = self._story_clusters.get(cluster_id)
        return StoryCluster.model_validate(deepcopy(raw)) if raw is not None else None

    def upsert_briefing(self, briefing: BriefingRecord) -> None:
        self._briefings[briefing.id] = _serialize_model(briefing)

    def get_briefing_by_date(
        self, edition_date: str, edition_type: Literal["daily", "weekly"] = "daily"
    ) -> BriefingRecord | None:
        doc_id = make_briefing_id(edition_date, edition_type)
        raw = self._briefings.get(doc_id)
        return BriefingRecord.model_validate(deepcopy(raw)) if raw is not None else None

    def upsert_briefing_item(self, item: BriefingItemRecord) -> None:
        if item.briefing_id not in self._briefings:
            raise StoreError(
                f"Cannot upsert briefing item {item.id!r}: missing briefing {item.briefing_id!r}"
            )
        self._briefing_items[item.id] = _serialize_model(item)

    def list_briefing_items(self, briefing_id: str) -> list[BriefingItemRecord]:
        items = [
            BriefingItemRecord.model_validate(deepcopy(data))
            for data in self._briefing_items.values()
            if data.get("briefing_id") == briefing_id
        ]
        items.sort(key=lambda item: (item.section, item.position))
        return items

    def record_pipeline_run(self, run: PipelineRunRecord) -> None:
        self._pipeline_runs[run.id] = _serialize_model(run)

    def get_pipeline_run(self, run_id: str) -> PipelineRunRecord | None:
        raw = self._pipeline_runs.get(run_id)
        return (
            PipelineRunRecord.model_validate(deepcopy(raw)) if raw is not None else None
        )

    def list_pipeline_runs(self, limit: int = 20) -> list[PipelineRunRecord]:
        runs = [
            PipelineRunRecord.model_validate(deepcopy(data))
            for data in self._pipeline_runs.values()
        ]
        runs.sort(key=lambda run: run.started_at, reverse=True)
        return runs[:limit]


class FirestoreBriefingStore:
    """Cloud Firestore persistence backend using GCP Application Default Credentials."""

    def __init__(
        self,
        project: str | None = None,
        database: str = "(default)",
        collection_prefix: str = "",
        client: Any | None = None,
    ) -> None:
        self.project = project
        self.database = database
        self.collection_prefix = collection_prefix
        self._client = client

    @contextmanager
    def _wrap_errors(self, context: str) -> Generator[None]:
        try:
            yield
        except StoreError:
            raise
        except Exception as exc:
            raise StoreError(f"{context}: {exc}") from exc

    def _get_client(self) -> Any:
        if self._client is None:
            with self._wrap_errors("Failed to initialize Firestore client"):
                self._client = firestore.Client(
                    project=self.project,
                    database=self.database,
                )
        return self._client

    def _collection(self, base_name: str) -> Any:
        with self._wrap_errors(f"Firestore error accessing collection {base_name!r}"):
            return self._get_client().collection(f"{self.collection_prefix}{base_name}")

    def get_schema_version(self) -> int:
        with self._wrap_errors("Failed to read Firestore schema version"):
            snap = self._collection("meta").document("schema").get()
            if not snap.exists:
                return 0
            data = snap.to_dict() or {}
            return int(data.get("version", 0))

    def initialize(self) -> int:
        current_version = self.get_schema_version()
        if current_version >= _SCHEMA_VERSION:
            return current_version

        with self._wrap_errors("Failed to initialize Firestore schema metadata"):
            self._collection("meta").document("schema").set(
                {
                    "version": _SCHEMA_VERSION,
                    "updated_at": datetime.now(UTC),
                }
            )
            return _SCHEMA_VERSION

    def upsert_raw_item(self, item: RawItem) -> None:
        doc_id = sanitize_doc_id(item.id)
        with self._wrap_errors(f"Failed to upsert raw_item {item.id!r}"):
            self._collection("raw_items").document(doc_id).set(_serialize_model(item))

    def get_raw_item(self, item_id: str) -> RawItem | None:
        doc_id = sanitize_doc_id(item_id)
        with self._wrap_errors(f"Failed to read raw_item {item_id!r}"):
            snap = self._collection("raw_items").document(doc_id).get()
            return RawItem.model_validate(snap.to_dict()) if snap.exists else None

    def list_raw_items(
        self, since: datetime | None = None, source: str | None = None
    ) -> list[RawItem]:
        utc_since = _ensure_utc(since) if since is not None else None
        with self._wrap_errors("Failed to list raw_items"):
            col = self._collection("raw_items")
            if utc_since is not None:
                query = col.where(filter=FieldFilter("published_at", ">=", utc_since))
            elif source is not None:
                query = col.where(filter=FieldFilter("source", "==", source))
            else:
                query = col

            items = [RawItem.model_validate(snap.to_dict()) for snap in query.stream()]
            if utc_since is not None and source is not None:
                items = [item for item in items if item.source == source]
            items.sort(key=lambda item: (item.published_at, item.id), reverse=True)
            return items

    def get_source_state(self, source_key: str) -> dict[str, Any] | None:
        doc_id = sanitize_doc_id(source_key)
        with self._wrap_errors(f"Failed to read source_state {source_key!r}"):
            snap = self._collection("source_states").document(doc_id).get()
            if not snap.exists:
                return None
            return dict(snap.to_dict() or {})

    def set_source_state(self, source_key: str, state: dict[str, Any]) -> None:
        doc_id = sanitize_doc_id(source_key)
        with self._wrap_errors(f"Failed to set source_state {source_key!r}"):
            coerced = _coerce_firestore_value(dict(state))
            self._collection("source_states").document(doc_id).set(dict(coerced))

    def upsert_story_cluster(self, cluster: StoryCluster) -> None:
        doc_id = sanitize_doc_id(cluster.id)
        with self._wrap_errors(f"Failed to upsert story_cluster {cluster.id!r}"):
            self._collection("story_clusters").document(doc_id).set(
                _serialize_model(cluster)
            )

    def get_story_cluster(self, cluster_id: str) -> StoryCluster | None:
        doc_id = sanitize_doc_id(cluster_id)
        with self._wrap_errors(f"Failed to read story_cluster {cluster_id!r}"):
            snap = self._collection("story_clusters").document(doc_id).get()
            return StoryCluster.model_validate(snap.to_dict()) if snap.exists else None

    def upsert_briefing(self, briefing: BriefingRecord) -> None:
        doc_id = sanitize_doc_id(briefing.id)
        with self._wrap_errors(f"Failed to upsert briefing {briefing.id!r}"):
            self._collection("briefings").document(doc_id).set(
                _serialize_model(briefing)
            )

    def get_briefing_by_date(
        self, edition_date: str, edition_type: Literal["daily", "weekly"] = "daily"
    ) -> BriefingRecord | None:
        doc_id = sanitize_doc_id(make_briefing_id(edition_date, edition_type))
        with self._wrap_errors(f"Failed to read briefing {doc_id!r}"):
            snap = self._collection("briefings").document(doc_id).get()
            return (
                BriefingRecord.model_validate(snap.to_dict()) if snap.exists else None
            )

    def upsert_briefing_item(self, item: BriefingItemRecord) -> None:
        briefing_doc_id = sanitize_doc_id(item.briefing_id)
        item_doc_id = sanitize_doc_id(item.id)
        with self._wrap_errors(f"Failed to upsert briefing_item {item.id!r}"):
            parent_snap = self._collection("briefings").document(briefing_doc_id).get()
            if not parent_snap.exists:
                raise StoreError(
                    f"Cannot upsert briefing item {item.id!r}: missing briefing {item.briefing_id!r}"
                )
            self._collection("briefing_items").document(item_doc_id).set(
                _serialize_model(item)
            )

    def list_briefing_items(self, briefing_id: str) -> list[BriefingItemRecord]:
        with self._wrap_errors(f"Failed to list briefing_items for {briefing_id!r}"):
            query = self._collection("briefing_items").where(
                filter=FieldFilter("briefing_id", "==", briefing_id)
            )
            items = [
                BriefingItemRecord.model_validate(snap.to_dict())
                for snap in query.stream()
            ]
            items.sort(key=lambda item: (item.section, item.position))
            return items

    def record_pipeline_run(self, run: PipelineRunRecord) -> None:
        doc_id = sanitize_doc_id(run.id)
        with self._wrap_errors(f"Failed to record pipeline_run {run.id!r}"):
            self._collection("pipeline_runs").document(doc_id).set(
                _serialize_model(run)
            )

    def get_pipeline_run(self, run_id: str) -> PipelineRunRecord | None:
        doc_id = sanitize_doc_id(run_id)
        with self._wrap_errors(f"Failed to read pipeline_run {run_id!r}"):
            snap = self._collection("pipeline_runs").document(doc_id).get()
            return (
                PipelineRunRecord.model_validate(snap.to_dict())
                if snap.exists
                else None
            )

    def list_pipeline_runs(self, limit: int = 20) -> list[PipelineRunRecord]:
        with self._wrap_errors("Failed to list pipeline_runs"):
            query = (
                self._collection("pipeline_runs")
                .order_by("started_at", direction=firestore.Query.DESCENDING)
                .limit(limit)
            )
            return [
                PipelineRunRecord.model_validate(snap.to_dict())
                for snap in query.stream()
            ]


def create_store(storage: StorageConfig, client: Any | None = None) -> BriefingStore:
    """Instantiate the configured BriefingStore backend."""
    if storage.backend == "memory":
        return InMemoryBriefingStore()
    return FirestoreBriefingStore(
        project=storage.gcp_project,
        database=storage.firestore_database,
        collection_prefix=storage.collection_prefix,
        client=client,
    )
