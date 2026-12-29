from copy import deepcopy
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import pytest
from google.api_core.exceptions import GoogleAPICallError
from google.cloud.firestore_v1.base_query import FieldFilter
from pydantic import ValidationError

from briefing.config import StorageConfig
from briefing.models import (
    BriefingItemRecord,
    BriefingRecord,
    PipelineRunRecord,
    RawItem,
    StoryCluster,
)
from briefing.store import (
    BriefingStore,
    FirestoreBriefingStore,
    InMemoryBriefingStore,
    StoreError,
    create_store,
    sanitize_doc_id,
)


class _FakeSnapshot:
    def __init__(self, doc_id: str, data: dict[str, Any] | None) -> None:
        self.id = doc_id
        self._data = deepcopy(data) if data is not None else None

    @property
    def exists(self) -> bool:
        return self._data is not None

    def to_dict(self) -> dict[str, Any] | None:
        return deepcopy(self._data) if self._data is not None else None


class _FakeDocumentRef:
    def __init__(self, store: dict[str, dict[str, Any]], doc_id: str) -> None:
        self._store = store
        self._doc_id = doc_id

    def set(self, data: dict[str, Any]) -> None:
        self._store[self._doc_id] = deepcopy(data)

    def get(self) -> _FakeSnapshot:
        return _FakeSnapshot(self._doc_id, self._store.get(self._doc_id))


class _FakeQuery:
    def __init__(
        self,
        store: dict[str, dict[str, Any]],
        filters: list[tuple[str, str, Any]] | None = None,
        order_field: str | None = None,
        descending: bool = False,
        limit_n: int | None = None,
    ) -> None:
        self._store = store
        self._filters = filters or []
        self._order_field = order_field
        self._descending = descending
        self._limit_n = limit_n

    def where(self, *, filter: FieldFilter) -> _FakeQuery:
        return _FakeQuery(
            self._store,
            [*self._filters, (filter.field_path, filter.op_string, filter.value)],
            self._order_field,
            self._descending,
            self._limit_n,
        )

    def order_by(self, field: str, direction: str = "ASCENDING") -> _FakeQuery:
        return _FakeQuery(
            self._store,
            self._filters,
            field,
            direction == "DESCENDING",
            self._limit_n,
        )

    def limit(self, count: int) -> _FakeQuery:
        return _FakeQuery(
            self._store,
            self._filters,
            self._order_field,
            self._descending,
            count,
        )

    def stream(self) -> list[_FakeSnapshot]:
        items: list[tuple[str, dict[str, Any]]] = []
        for doc_id, data in self._store.items():
            matched = True
            for field_path, op, val in self._filters:
                field_val = data.get(field_path)
                if op == "==" and field_val != val:
                    matched = False
                    break
                if op == ">=" and (field_val is None or field_val < val):
                    matched = False
                    break
            if matched:
                items.append((doc_id, data))

        if self._order_field is not None:
            field = self._order_field
            items.sort(
                key=lambda pair: pair[1][field],
                reverse=self._descending,
            )

        if self._limit_n is not None:
            items = items[: self._limit_n]

        return [_FakeSnapshot(doc_id, data) for doc_id, data in items]


class _FakeCollectionRef(_FakeQuery):
    def __init__(self, store: dict[str, dict[str, Any]]) -> None:
        super().__init__(store)

    def document(self, doc_id: str) -> _FakeDocumentRef:
        if not doc_id or "/" in doc_id or doc_id in {".", ".."}:
            raise ValueError(f"Invalid Firestore document ID: {doc_id!r}")
        return _FakeDocumentRef(self._store, doc_id)


class FakeFirestoreClient:
    """In-memory fake matching the google-cloud-firestore Client surface used by Briefing."""

    def __init__(self) -> None:
        self.collections: dict[str, dict[str, dict[str, Any]]] = {}

    def collection(self, name: str) -> _FakeCollectionRef:
        bucket = self.collections.setdefault(name, {})
        return _FakeCollectionRef(bucket)


def _sample_raw_item(item_id: str = "raw-1") -> RawItem:
    return RawItem(
        id=item_id,
        source="arxiv",
        canonical_url="https://arxiv.org/abs/2612.00001",
        title="Scaling Sparse Verification",
        summary="A theoretical and empirical study.",
        authors=["Ada Lovelace"],
        published_at=datetime(2026, 12, 13, 4, 0, tzinfo=UTC),
        engagement={"score": 42},
        tags=["cs.LG"],
        raw_payload={"category": "cs.LG"},
    )


def _sample_cluster(cluster_id: str = "cluster-1") -> StoryCluster:
    return StoryCluster(
        id=cluster_id,
        canonical_title="Scaling Sparse Verification",
        primary_url="https://arxiv.org/abs/2612.00001",
        item_ids=["raw-1"],
        source_urls=[
            "https://arxiv.org/abs/2612.00001",
            "https://news.ycombinator.com/item?id=999",
        ],
        domains=["ml_theory", "agentic_ai"],
        hn_comments=[{"author": "pg", "text": "Interesting ablation."}],
        aggregate_score=0.91,
        created_at=datetime(2026, 12, 13, 5, 0, tzinfo=UTC),
    )


@pytest.fixture(params=["memory", "firestore"])
def store(request: pytest.FixtureRequest) -> BriefingStore:
    if request.param == "memory":
        return InMemoryBriefingStore()
    return FirestoreBriefingStore(
        project="test-proj",
        database="(default)",
        client=FakeFirestoreClient(),
    )


def test_initialize_is_idempotent_and_preserves_documents(
    store: BriefingStore,
) -> None:
    assert store.get_schema_version() == 0
    assert store.initialize() == 1
    assert store.get_schema_version() == 1

    raw = _sample_raw_item()
    store.upsert_raw_item(raw)

    assert store.initialize() == 1
    fetched = store.get_raw_item("raw-1")
    assert fetched is not None
    assert fetched.title == raw.title
    assert fetched.published_at == raw.published_at


def test_crud_roundtrips_all_collections(store: BriefingStore) -> None:
    store.initialize()

    raw = _sample_raw_item()
    store.upsert_raw_item(raw)
    assert store.get_raw_item("raw-1") == raw
    assert store.get_raw_item("missing") is None

    cluster = _sample_cluster()
    store.upsert_story_cluster(cluster)
    assert store.get_story_cluster("cluster-1") == cluster
    assert store.get_story_cluster("missing") is None

    briefing = BriefingRecord(
        edition_date="2026-12-13",
        title="Daily Briefing — 2026-12-13",
        edition_type="daily",
        word_count=1050,
        markdown_path="editions/2026-12-13.md",
        payload={"radar": ["Bullet 1"]},
        created_at=datetime(2026, 12, 13, 5, 55, tzinfo=UTC),
    )
    assert briefing.id == "daily:2026-12-13"
    store.upsert_briefing(briefing)
    assert store.get_briefing_by_date("2026-12-13") == briefing
    assert store.get_briefing_by_date("1999-01-01") is None

    b_item_2 = BriefingItemRecord(
        id="item-2",
        briefing_id=briefing.id,
        cluster_id="cluster-1",
        section="quick_hit",
        position=2,
        title="Second Quick Hit",
        primary_url="https://example.com/2",
    )
    b_item_1 = BriefingItemRecord(
        id="item-1",
        briefing_id=briefing.id,
        cluster_id="cluster-1",
        section="deep_dive",
        position=1,
        title="Scaling Sparse Verification",
        primary_url="https://arxiv.org/abs/2612.00001",
        summary="Key insight.",
        is_exploration=False,
        metadata={"read_minutes": 2},
    )
    store.upsert_briefing_item(b_item_2)
    store.upsert_briefing_item(b_item_1)
    assert store.list_briefing_items(briefing.id) == [b_item_1, b_item_2]

    run_old = PipelineRunRecord(
        id="run-1",
        edition_date="2026-12-12",
        stage="curate",
        status="succeeded",
        started_at=datetime(2026, 12, 12, 5, 45, tzinfo=UTC),
        finished_at=datetime(2026, 12, 12, 5, 47, tzinfo=UTC),
        token_usage={"input_tokens": 1000, "output_tokens": 400},
        estimated_cost_usd=0.01,
    )
    run_new = PipelineRunRecord(
        id="run-2",
        edition_date="2026-12-13",
        stage="curate",
        status="succeeded",
        started_at=datetime(2026, 12, 13, 5, 45, tzinfo=UTC),
        finished_at=datetime(2026, 12, 13, 5, 47, tzinfo=UTC),
        token_usage={"input_tokens": 1200, "output_tokens": 450},
        estimated_cost_usd=0.012,
        details={"clusters": 14},
    )
    store.record_pipeline_run(run_old)
    store.record_pipeline_run(run_new)
    assert store.get_pipeline_run("run-2") == run_new
    assert store.list_pipeline_runs(limit=1) == [run_new]
    assert store.list_pipeline_runs(limit=5) == [run_new, run_old]


def test_missing_parent_briefing_raises_store_error(store: BriefingStore) -> None:
    store.initialize()

    orphan_item = BriefingItemRecord(
        id="orphan-1",
        briefing_id="missing-briefing-id",
        section="quick_hit",
        position=1,
        title="Orphan",
        primary_url="https://example.com/orphan",
    )

    with pytest.raises(StoreError, match="missing-briefing-id"):
        store.upsert_briefing_item(orphan_item)


def test_firestore_collection_prefix_isolates_namespaces() -> None:
    fake_client = FakeFirestoreClient()
    prefixed = FirestoreBriefingStore(
        project="proj",
        collection_prefix="dev_",
        client=fake_client,
    )
    prefixed.initialize()
    prefixed.upsert_raw_item(_sample_raw_item("raw-pref"))

    assert "dev_meta" in fake_client.collections
    assert "dev_raw_items" in fake_client.collections
    assert "meta" not in fake_client.collections


def test_firestore_api_error_wraps_as_store_error() -> None:
    class _BrokenClient:
        def collection(self, _name: str) -> Any:
            raise GoogleAPICallError("permission denied")

    broken = FirestoreBriefingStore(project="proj", client=_BrokenClient())
    with pytest.raises(StoreError, match="permission denied"):
        broken.initialize()


def test_create_store_selects_backend() -> None:
    mem_store = create_store(StorageConfig(backend="memory"))
    assert isinstance(mem_store, InMemoryBriefingStore)

    fs_store = create_store(
        StorageConfig(
            backend="firestore",
            gcp_project="my-proj",
            firestore_database="briefing-db",
            collection_prefix="prod_",
        ),
        client=FakeFirestoreClient(),
    )
    assert isinstance(fs_store, FirestoreBriefingStore)
    assert fs_store.collection_prefix == "prod_"


def test_pipeline_runs_timestamp_ordering_with_microseconds() -> None:
    fake_client = FakeFirestoreClient()
    fs_store = FirestoreBriefingStore(project="proj", client=fake_client)
    fs_store.initialize()

    t_exact = datetime(2026, 12, 13, 5, 45, 0, 0, tzinfo=UTC)
    t_micro = datetime(2026, 12, 13, 5, 45, 0, 500000, tzinfo=UTC)

    fs_store.record_pipeline_run(
        PipelineRunRecord(
            id="run-exact",
            edition_date="2026-12-13",
            stage="ingest",
            status="succeeded",
            started_at=t_exact,
        )
    )
    fs_store.record_pipeline_run(
        PipelineRunRecord(
            id="run-micro",
            edition_date="2026-12-13",
            stage="curate",
            status="succeeded",
            started_at=t_micro,
        )
    )

    stored = fake_client.collections["pipeline_runs"]["run-exact"]["started_at"]
    assert isinstance(stored, datetime)

    ordered = fs_store.list_pipeline_runs(limit=2)
    assert [r.id for r in ordered] == ["run-micro", "run-exact"]


def test_briefing_deterministic_key_daily_and_weekly_and_overwrite() -> None:
    fake_client = FakeFirestoreClient()
    fs_store = FirestoreBriefingStore(project="proj", client=fake_client)
    fs_store.initialize()

    daily_v1 = BriefingRecord(
        edition_date="2026-12-13",
        edition_type="daily",
        title="Daily v1",
    )
    daily_v2 = BriefingRecord(
        edition_date="2026-12-13",
        edition_type="daily",
        title="Daily v2",
    )
    weekly = BriefingRecord(
        edition_date="2026-12-13",
        edition_type="weekly",
        title="Sunday Week in Review",
    )

    fs_store.upsert_briefing(daily_v1)
    fs_store.upsert_briefing(daily_v2)
    fs_store.upsert_briefing(weekly)

    assert set(fake_client.collections["briefings"].keys()) == {
        "daily:2026-12-13",
        "weekly:2026-12-13",
    }
    loaded_daily = fs_store.get_briefing_by_date("2026-12-13", edition_type="daily")
    loaded_weekly = fs_store.get_briefing_by_date("2026-12-13", edition_type="weekly")
    assert loaded_daily is not None and loaded_daily.title == "Daily v2"
    assert loaded_weekly is not None and loaded_weekly.title == "Sunday Week in Review"


def test_briefing_record_rejects_mismatched_explicit_id() -> None:
    with pytest.raises(ValidationError, match="daily:2026-12-13"):
        BriefingRecord(
            id="arbitrary-id",
            edition_date="2026-12-13",
            edition_type="daily",
            title="Invalid ID",
        )


def test_given_raw_items_across_sources_and_timestamps_when_list_raw_items_called_then_filters_by_since_and_source(
    store: BriefingStore,
) -> None:
    """@happy: list_raw_items filters by UTC since and/or source on both memory and Firestore stores."""
    store.initialize()

    t_old = datetime(2026, 12, 26, 5, 0, tzinfo=UTC)
    t_mid = datetime(2026, 12, 27, 5, 0, tzinfo=UTC)
    t_new = datetime(2026, 12, 28, 5, 0, tzinfo=UTC)

    items = [
        _sample_raw_item("arxiv-old").model_copy(
            update={"source": "arxiv", "published_at": t_old}
        ),
        _sample_raw_item("arxiv-new").model_copy(
            update={"source": "arxiv", "published_at": t_new}
        ),
        _sample_raw_item("hn-mid").model_copy(
            update={"source": "hacker_news", "published_at": t_mid}
        ),
        _sample_raw_item("rss-new").model_copy(
            update={"source": "rss", "published_at": t_new}
        ),
    ]
    for item in items:
        store.upsert_raw_item(item)

    assert [i.id for i in store.list_raw_items()] == [
        "rss-new",
        "arxiv-new",
        "hn-mid",
        "arxiv-old",
    ]
    assert [i.id for i in store.list_raw_items(since=t_mid)] == [
        "rss-new",
        "arxiv-new",
        "hn-mid",
    ]
    assert [i.id for i in store.list_raw_items(source="arxiv")] == [
        "arxiv-new",
        "arxiv-old",
    ]
    assert [i.id for i in store.list_raw_items(since=t_mid, source="arxiv")] == [
        "arxiv-new",
    ]


def test_given_exact_boundary_naive_or_offset_since_when_list_raw_items_called_then_inclusive_utc_boundary_respected(
    store: BriefingStore,
) -> None:
    """@boundary: Naive and non-UTC datetimes normalize to UTC and include items at published_at == since."""
    store.initialize()

    t_exact = datetime(2026, 12, 28, 5, 0, tzinfo=UTC)
    t_before = datetime(2026, 12, 28, 4, 59, 59, tzinfo=UTC)
    store.upsert_raw_item(
        _sample_raw_item("before").model_copy(update={"published_at": t_before})
    )
    store.upsert_raw_item(
        _sample_raw_item("exact").model_copy(update={"published_at": t_exact})
    )

    naive_since = datetime(2026, 12, 28, 5, 0)
    assert [i.id for i in store.list_raw_items(since=naive_since)] == ["exact"]

    plus_two = timezone(timedelta(hours=2))
    offset_since = datetime(2026, 12, 28, 7, 0, tzinfo=plus_two)
    assert [i.id for i in store.list_raw_items(since=offset_since)] == ["exact"]


def test_given_empty_store_when_list_raw_items_or_get_source_state_called_then_returns_empty_and_none(
    store: BriefingStore,
) -> None:
    """@empty: Querying an empty store returns [] for list_raw_items and None for missing source_state."""
    store.initialize()
    assert store.list_raw_items() == []
    assert (
        store.list_raw_items(
            since=datetime(2026, 12, 28, 0, 0, tzinfo=UTC), source="rss"
        )
        == []
    )
    assert store.get_source_state("https://example.com/feed.xml") is None


def test_given_source_state_etag_and_last_modified_when_saved_and_loaded_then_roundtrips_cleanly(
    store: BriefingStore,
) -> None:
    """@happy: Source state cache persists ETag/Last-Modified without mutating caller dicts."""
    store.initialize()
    feed_key = "https://simonwillison.net/atom/everything/"
    payload = {"etag": '"abc-123"', "last_modified": "Mon, 28 Dec 2026 04:00:00 GMT"}
    store.set_source_state(feed_key, payload)
    payload["etag"] = "mutated-locally"

    loaded = store.get_source_state(feed_key)
    assert loaded == {
        "etag": '"abc-123"',
        "last_modified": "Mon, 28 Dec 2026 04:00:00 GMT",
    }


def test_given_ids_and_urls_with_slashes_or_reserved_segments_when_persisted_in_firestore_then_doc_ids_sanitized_and_roundtrip() -> (
    None
):
    """@boundary: Firestore doc-ID guard prevents '/' and reserved segments from reaching .document(...)."""
    fake_client = FakeFirestoreClient()
    fs_store = FirestoreBriefingStore(project="proj", client=fake_client)
    fs_store.initialize()

    slash_ids = [
        "github:anthropics/anthropic-sdk-python:v1.0.0",
        "arxiv:math/0601001",
        ".",
        "..",
        "__reserved__",
        "x/" * 900,
    ]
    for idx, doc_id in enumerate(slash_ids):
        item = _sample_raw_item(doc_id).model_copy(
            update={"source": "github" if idx == 0 else "arxiv"}
        )
        fs_store.upsert_raw_item(item)
        loaded = fs_store.get_raw_item(doc_id)
        assert loaded is not None
        assert loaded.id == doc_id

    for stored_key in fake_client.collections["raw_items"]:
        assert "/" not in stored_key
        assert stored_key not in {".", ".."}

    assert sanitize_doc_id("raw-1") == "raw-1"
    assert sanitize_doc_id("arxiv:math/0601001") == "arxiv:math%2F0601001"
    assert sanitize_doc_id("a%b/c") == "a%25b%2Fc"


def test_given_empty_or_whitespace_doc_id_or_source_key_when_accessed_then_store_error_raised(
    store: BriefingStore,
) -> None:
    """@error: Empty or whitespace-only IDs raise StoreError cleanly."""
    store.initialize()
    with pytest.raises(StoreError):
        sanitize_doc_id("")
    with pytest.raises(StoreError):
        sanitize_doc_id("   ")
    with pytest.raises(StoreError):
        store.set_source_state("   ", {"etag": '"1"'})
    with pytest.raises(StoreError):
        store.get_source_state("")
