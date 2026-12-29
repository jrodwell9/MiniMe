# Specification: SourceConnector Protocol, Error-Isolated Runner & Store `list_raw_items` Seam (`PER-56`)

## 1. Overview & Scope
Establish the shared ingestion contract and persistence seams for `briefing` (`PER-56`), unblocking the four M1 source connectors (`PER-58` arXiv, `PER-59` RSS/Atom, `PER-60` Hacker News, `PER-61` GitHub) and lookback/dedupe pipeline (`PER-64`):
- `packages/briefing/pyproject.toml`: add `httpx>=0.28.0` runtime dependency.
- `packages/briefing/src/briefing/store.py`:
  - Add deterministic Firestore document-ID sanitization (`sanitize_doc_id`) to prevent `/` and reserved-ID crashes in Cloud Firestore.
  - Extend `BriefingStore` (`InMemoryBriefingStore` and `FirestoreBriefingStore`) with `list_raw_items(since=..., source=...)` and `get_source_state` / `set_source_state`.
- `packages/briefing/src/briefing/connectors/{__init__.py,base.py}`:
  - Define `SourceConnector` protocol, `FetchError`, `FetchBatch`, `FetchResult`, and error-isolated `ConnectorRunner`.
- `packages/briefing/src/briefing/__init__.py`: re-export new connector and store symbols cleanly.
- `tests/unit/briefing/test_connectors_base.py` and `tests/unit/briefing/test_store.py`: unit test coverage across happy path, boundary/timezone, validation/error, empty/missing config, and offline execution.

---

## 2. Public Interfaces, Signatures & Data Contracts

### 2.1 Firestore Document-ID Sanitization (`briefing.store`)
```python
def sanitize_doc_id(doc_id: str) -> str: ...
```
- Rejects empty or whitespace-only `doc_id` with `StoreError`.
- Leaves safe IDs without `/`, `%`, leading/trailing `.` / `..`, or `__*__` unchanged (e.g., `"raw-1"`, `"daily:2026-12-13"`, `"arxiv:2612.00001"`).
- Deterministically and injectively escapes `%` -> `%25` and `/` -> `%2F` (so `"github:owner/repo:v1.0"` -> `"github:owner%2Frepo:v1.0"` and `"arxiv:math/0601001"` -> `"arxiv:math%2F0601001"`).
- Escapes `"."` -> `"%2E"`, `".."` -> `"%2E%2E"`, and `"__...__"` -> `"%5F_...__"`.
- If the encoded UTF-8 byte length exceeds `1500` bytes, returns `f"sha256:{sha256(doc_id.encode('utf-8')).hexdigest()}"`.
- Applied by `FirestoreBriefingStore` on all `.document(...)` calls (`raw_items`, `story_clusters`, `briefings`, `briefing_items`, `pipeline_runs`, `source_states`).

### 2.2 `BriefingStore` Extensions (`briefing.store`)
```python
def list_raw_items(
    self,
    since: datetime | None = None,
    source: str | None = None,
) -> list[RawItem]: ...


def get_source_state(self, source_key: str) -> dict[str, Any] | None: ...


def set_source_state(self, source_key: str, state: dict[str, Any]) -> None: ...
```
- `list_raw_items(since=None, source=None)`:
  - Normalizes non-`None` `since` to UTC via `_ensure_utc(since)` (naive `datetime` treated as UTC; offset-aware converted to UTC).
  - Includes items where `item.published_at >= utc_since` and (if `source is not None`) `item.source == source`.
  - In `FirestoreBriefingStore`, uses at most one `FieldFilter` per query (`published_at >= utc_since` when `since` is given; `source == source` when only `source` is given) and post-filters `source` in Python when both are provided, avoiding composite Firestore index requirements.
  - Sorts results deterministically by `(item.published_at, item.id)` descending.
- `get_source_state(source_key)` / `set_source_state(source_key, state)`:
  - Validates `source_key` is non-empty (raises `StoreError` if empty/whitespace).
  - Stores arbitrary JSON/Firestore-safe metadata (e.g. `etag`, `last_modified`, `updated_at`) in `source_states` collection under `sanitize_doc_id(source_key)`.
  - `InMemoryBriefingStore` deep-copies stored/returned dicts to prevent caller mutation aliasing.

### 2.3 Connector Protocol & Runner (`briefing.connectors.base`)
```python
class FetchError(BaseModel):
    connector: str = Field(min_length=1)
    source_key: str | None = None
    error_type: str = Field(min_length=1)
    message: str = Field(min_length=1)
    occurred_at: datetime = Field(default_factory=_utc_now)  # UTC-normalized


class FetchBatch(BaseModel):
    items: list[RawItem] = Field(default_factory=list)
    errors: list[FetchError] = Field(default_factory=list)


@runtime_checkable
class SourceConnector(Protocol):
    @property
    def name(self) -> str: ...
    def fetch(self, since: datetime) -> Sequence[RawItem] | FetchBatch: ...


class FetchResult(BaseModel):
    since: datetime  # UTC-normalized
    status: PipelineStatus
    items_fetched: int = Field(default=0, ge=0)
    items_persisted: int = Field(default=0, ge=0)
    per_connector_counts: dict[str, int] = Field(default_factory=dict)
    succeeded_connectors: list[str] = Field(default_factory=list)
    failed_connectors: list[str] = Field(default_factory=list)
    errors: list[FetchError] = Field(default_factory=list)


class ConnectorRunner:
    def __init__(
        self,
        store: BriefingStore,
        connectors: Sequence[SourceConnector] = (),
    ) -> None: ...

    def run(self, since: datetime) -> FetchResult: ...
```
- `ConnectorRunner.run(since)`:
  - Normalizes `since` to UTC via `_ensure_utc(since)` before passing to each connector.
  - Accepts either a `Sequence[RawItem]` (including `list[RawItem]`) or a `FetchBatch(items, errors)` from `connector.fetch(utc_since)`.
  - Persists each returned `RawItem` via `store.upsert_raw_item(item)`.
  - Captures non-fatal `FetchBatch.errors` (e.g., per-feed RSS failures from `PER-59`) into `FetchResult.errors` while persisting healthy items.
  - Isolates uncaught exceptions from `connector.fetch(...)` or `store.upsert_raw_item(...)` into `FetchError` without aborting subsequent connectors.
  - Computes `FetchResult.status`:
    - `"succeeded"`: `len(errors) == 0` (including empty connector list).
    - `"partial_failure"`: `len(errors) > 0` and (`len(succeeded_connectors) > 0` or `items_persisted > 0`).
    - `"failed"`: `len(errors) > 0` and `len(succeeded_connectors) == 0` and `items_persisted == 0`.

---

## 3. Acceptance Criteria (Given/When/Then)
1. **Given** two registered `SourceConnector` mocks where one raises an HTTP/timeout exception and one returns `RawItem`s, **When** `ConnectorRunner.run()` executes, **Then** valid items from the healthy connector are persisted via `upsert_raw_item` and the failing connector's error is captured in `FetchResult.errors` without raising.
2. **Given** a connector returning a `FetchBatch` containing both valid `RawItem`s and per-feed `FetchError`s, **When** `ConnectorRunner.run()` executes, **Then** valid items persist, `FetchResult.errors` includes the non-fatal errors, and `status == "partial_failure"`.
3. **Given** `RawItem` records across multiple timestamps and sources, **When** `BriefingStore.list_raw_items(since=..., source=...)` is called on both `InMemoryBriefingStore` and mocked `FirestoreBriefingStore`, **Then** only matching UTC items (`published_at >= _ensure_utc(since)`) are returned.
4. **Given** IDs or `source_key`s containing `/` (e.g. `github:owner/repo:v1.0`, `arxiv:math/0601001`, `https://example.com/feed.xml`), **When** stored and retrieved via `FirestoreBriefingStore`, **Then** `.document(...)` never receives `/` and round-trips succeed.

---

## 4. Failure & Edge Modes
- Empty/whitespace document ID or `source_key` -> `StoreError`.
- Naive or non-UTC `since` datetime -> normalized to UTC before filtering or passing to connectors.
- Connector returning invalid type (not `FetchBatch` or sequence of `RawItem`) -> isolated into `FetchError`, remaining connectors continue.
- Store failure (`StoreError`) during `upsert_raw_item` -> isolated into `FetchError` for that connector, remaining connectors continue.
- Zero connectors registered -> `FetchResult(status="succeeded", items_fetched=0, items_persisted=0, errors=[])`.
