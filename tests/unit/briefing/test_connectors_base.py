from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import pytest

from briefing.connectors import (
    ConnectorRunner,
    FetchBatch,
    FetchError,
    FetchResult,
    SourceConnector,
)
from briefing.models import RawItem
from briefing.store import InMemoryBriefingStore, StoreError


def _make_raw_item(
    item_id: str,
    *,
    source: str = "arxiv",
    published_at: datetime | None = None,
) -> RawItem:
    return RawItem(
        id=item_id,
        source=source,
        canonical_url=f"https://example.com/{item_id}",
        title=f"Title for {item_id}",
        summary="Technical summary.",
        published_at=published_at or datetime(2026, 12, 28, 5, 0, tzinfo=UTC),
    )


class _HealthyListConnector:
    def __init__(self, name: str, items: list[RawItem]) -> None:
        self.name = name
        self._items = items
        self.received_since: list[datetime] = []

    def fetch(self, since: datetime) -> list[RawItem]:
        self.received_since.append(since)
        return list(self._items)


class _PropertyConnector:
    def __init__(self, items: list[RawItem]) -> None:
        self._items = items

    @property
    def name(self) -> str:
        return "property_source"

    def fetch(self, since: datetime) -> list[RawItem]:
        del since
        return list(self._items)


class _FailingConnector:
    def __init__(self, name: str, exc: Exception) -> None:
        self.name = name
        self._exc = exc

    def fetch(self, since: datetime) -> list[RawItem]:
        del since
        raise self._exc


class _BatchConnector:
    def __init__(self, name: str, batch: FetchBatch) -> None:
        self.name = name
        self._batch = batch

    def fetch(self, since: datetime) -> FetchBatch:
        del since
        return self._batch


@pytest.mark.parametrize("connector_cls", [_HealthyListConnector, _PropertyConnector])
def test_given_connector_protocol_when_checked_with_isinstance_then_attribute_and_property_connectors_conform(
    connector_cls: type[Any],
) -> None:
    """@happy: Both attribute-based and property-based connectors satisfy SourceConnector."""
    instance = (
        connector_cls("arxiv", [])
        if connector_cls is _HealthyListConnector
        else connector_cls([])
    )
    assert isinstance(instance, SourceConnector)


def test_given_healthy_connectors_when_runner_executes_then_items_persist_and_counts_match() -> (
    None
):
    """@happy: All items from healthy connectors persist and result status is succeeded."""
    store = InMemoryBriefingStore()
    store.initialize()

    item_1 = _make_raw_item("arxiv:2612.00001", source="arxiv")
    item_2 = _make_raw_item("hn:42", source="hacker_news")
    c1 = _HealthyListConnector("arxiv", [item_1])
    c2 = _HealthyListConnector("hacker_news", [item_2])

    runner = ConnectorRunner(store=store, connectors=[c1, c2])
    since = datetime(2026, 12, 27, 5, 0, tzinfo=UTC)
    result = runner.run(since)

    assert isinstance(result, FetchResult)
    assert result.status == "succeeded"
    assert result.since == since
    assert result.items_fetched == 2
    assert result.items_persisted == 2
    assert result.per_connector_counts == {"arxiv": 1, "hacker_news": 1}
    assert result.succeeded_connectors == ["arxiv", "hacker_news"]
    assert result.failed_connectors == []
    assert result.errors == []
    assert store.get_raw_item("arxiv:2612.00001") == item_1
    assert store.get_raw_item("hn:42") == item_2


def test_given_one_failing_connector_and_one_healthy_when_runner_executes_then_error_isolated_and_healthy_items_persist() -> (
    None
):
    """@error: Timeout/HTTP failure in one connector is captured in FetchResult.errors without aborting others."""
    store = InMemoryBriefingStore()
    store.initialize()

    healthy_item = _make_raw_item("arxiv:2612.11111", source="arxiv")
    failing = _FailingConnector("rss", TimeoutError("read timed out after 15s"))
    healthy = _HealthyListConnector("arxiv", [healthy_item])

    runner = ConnectorRunner(store=store, connectors=[failing, healthy])
    result = runner.run(datetime(2026, 12, 27, 5, 0, tzinfo=UTC))

    assert result.status == "partial_failure"
    assert result.items_fetched == 1
    assert result.items_persisted == 1
    assert result.succeeded_connectors == ["arxiv"]
    assert result.failed_connectors == ["rss"]
    assert len(result.errors) == 1
    err = result.errors[0]
    assert err.connector == "rss"
    assert err.error_type == "TimeoutError"
    assert "read timed out" in err.message
    assert err.occurred_at.tzinfo == UTC
    assert store.get_raw_item("arxiv:2612.11111") == healthy_item


def test_given_all_connectors_fail_when_runner_executes_then_status_is_failed_without_raising() -> (
    None
):
    """@error: When every registered connector raises, FetchResult.status is 'failed'."""
    store = InMemoryBriefingStore()
    c1 = _FailingConnector("arxiv", ConnectionError("network unreachable"))
    c2 = _FailingConnector("github", RuntimeError("rate limited"))

    result = ConnectorRunner(store=store, connectors=[c1, c2]).run(
        datetime(2026, 12, 27, 5, 0, tzinfo=UTC)
    )

    assert result.status == "failed"
    assert result.items_fetched == 0
    assert result.items_persisted == 0
    assert result.succeeded_connectors == []
    assert result.failed_connectors == ["arxiv", "github"]
    assert len(result.errors) == 2


def test_given_fetch_batch_with_per_feed_errors_when_runner_executes_then_valid_items_persist_and_errors_surface() -> (
    None
):
    """@error: FetchBatch lets multi-feed connectors (e.g. RSS) emit partial items plus non-fatal errors."""
    store = InMemoryBriefingStore()
    item = _make_raw_item("rss:anthropic-1", source="rss")
    feed_err = FetchError(
        connector="rss",
        source_key="https://broken-feed.example.com/rss.xml",
        error_type="HTTPStatusError",
        message="HTTP 500 Internal Server Error",
    )
    rss = _BatchConnector("rss", FetchBatch(items=[item], errors=[feed_err]))

    result = ConnectorRunner(store=store, connectors=[rss]).run(
        datetime(2026, 12, 27, 5, 0, tzinfo=UTC)
    )

    assert result.status == "partial_failure"
    assert result.items_fetched == 1
    assert result.items_persisted == 1
    assert result.per_connector_counts == {"rss": 1}
    assert result.succeeded_connectors == ["rss"]
    assert result.failed_connectors == []
    assert len(result.errors) == 1
    assert result.errors[0].source_key == "https://broken-feed.example.com/rss.xml"
    assert store.get_raw_item("rss:anthropic-1") == item


def test_given_store_upsert_raises_when_runner_executes_then_failure_is_isolated_per_connector() -> (
    None
):
    """@error: Persistence failure on one connector is isolated into FetchResult.errors."""

    class _FlakyStore(InMemoryBriefingStore):
        def upsert_raw_item(self, item: RawItem) -> None:
            if item.source == "bad_source":
                raise StoreError("simulated firestore outage")
            super().upsert_raw_item(item)

    store = _FlakyStore()
    bad = _HealthyListConnector(
        "bad_source", [_make_raw_item("bad:1", source="bad_source")]
    )
    good = _HealthyListConnector(
        "good_source", [_make_raw_item("good:1", source="good")]
    )

    result = ConnectorRunner(store=store, connectors=[bad, good]).run(
        datetime(2026, 12, 27, 5, 0, tzinfo=UTC)
    )

    assert result.status == "partial_failure"
    assert result.failed_connectors == ["bad_source"]
    assert result.succeeded_connectors == ["good_source"]
    assert result.items_persisted == 1
    assert len(result.errors) == 1
    assert result.errors[0].error_type == "StoreError"
    assert store.get_raw_item("good:1") is not None


def test_given_connector_returns_invalid_payload_when_runner_executes_then_validation_error_is_captured() -> (
    None
):
    """@error: Non-sequence or non-RawItem return values are caught as FetchError without crashing."""

    class _BrokenReturnConnector:
        name = "broken"

        def fetch(self, since: datetime) -> Any:
            del since
            return "not-a-list-of-raw-items"

    class _BadListEntryConnector:
        name = ""

        def fetch(self, since: datetime) -> Any:
            del since
            return ["invalid-entry"]

    store = InMemoryBriefingStore()
    result = ConnectorRunner(
        store=store,
        connectors=[_BrokenReturnConnector(), _BadListEntryConnector()],
    ).run(datetime(2026, 12, 27, 5, 0, tzinfo=UTC))

    assert result.status == "failed"
    assert result.failed_connectors == ["broken", "_BadListEntryConnector"]
    assert len(result.errors) == 2
    assert all(err.error_type == "TypeError" for err in result.errors)


def test_given_naive_or_non_utc_since_when_runner_executes_then_connector_receives_utc_timestamp() -> (
    None
):
    """@boundary: Naive and non-UTC offset datetimes are normalized to UTC before connector.fetch."""
    store = InMemoryBriefingStore()
    connector = _HealthyListConnector("arxiv", [])
    runner = ConnectorRunner(store=store, connectors=[connector])

    plus_two = timezone(timedelta(hours=2))
    aware_since = datetime(2026, 12, 28, 7, 0, tzinfo=plus_two)
    res_aware = runner.run(aware_since)

    naive_since = datetime(2026, 12, 28, 5, 0)
    res_naive = runner.run(naive_since)

    expected_utc = datetime(2026, 12, 28, 5, 0, tzinfo=UTC)
    assert res_aware.since == expected_utc
    assert res_naive.since == expected_utc
    assert connector.received_since == [expected_utc, expected_utc]

    err = FetchError(
        connector="rss",
        error_type="TimeoutError",
        message="timeout",
        occurred_at=naive_since,
    )
    assert err.occurred_at == expected_utc


def test_given_duplicate_item_ids_across_connectors_when_runner_executes_then_upsert_is_idempotent() -> (
    None
):
    """@boundary: Re-upserting identical item IDs stays idempotent in store."""
    store = InMemoryBriefingStore()
    item_v1 = _make_raw_item("shared:1", source="rss")
    item_v2 = _make_raw_item("shared:1", source="rss")
    c1 = _HealthyListConnector("rss_a", [item_v1])
    c2 = _HealthyListConnector("rss_b", [item_v2])

    result = ConnectorRunner(store=store, connectors=[c1, c2]).run(
        datetime(2026, 12, 27, 5, 0, tzinfo=UTC)
    )

    assert result.status == "succeeded"
    assert result.items_fetched == 2
    assert len(store.list_raw_items()) == 1


def test_given_no_registered_connectors_when_runner_executes_then_empty_succeeded_result_returned() -> (
    None
):
    """@empty: Running with zero connectors succeeds cleanly with zero items and zero errors."""
    store = InMemoryBriefingStore()
    result = ConnectorRunner(store=store, connectors=[]).run(
        datetime(2026, 12, 28, 0, 0, tzinfo=UTC)
    )

    assert result.status == "succeeded"
    assert result.items_fetched == 0
    assert result.items_persisted == 0
    assert result.errors == []
    assert store.list_raw_items() == []


def test_given_in_memory_store_and_mock_connectors_when_runner_executes_then_persists_offline_without_network() -> (
    None
):
    """@offline: End-to-end connector runner + list_raw_items roundtrip executes completely offline."""
    store = InMemoryBriefingStore()
    store.initialize()
    t0 = datetime(2026, 12, 28, 4, 0, tzinfo=UTC)
    t1 = datetime(2026, 12, 28, 6, 0, tzinfo=UTC)

    c1 = _HealthyListConnector("arxiv", [_make_raw_item("arxiv:1", published_at=t1)])
    c2 = _HealthyListConnector(
        "github",
        [_make_raw_item("github:owner/repo:v1", source="github", published_at=t0)],
    )

    result = ConnectorRunner(store=store, connectors=[c1, c2]).run(t0)

    assert result.status == "succeeded"
    assert len(store.list_raw_items(since=t0)) == 2
    assert [i.id for i in store.list_raw_items(since=t1)] == ["arxiv:1"]
    assert [i.id for i in store.list_raw_items(source="github")] == [
        "github:owner/repo:v1"
    ]
