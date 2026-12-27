# Specification: Daily Briefing Scaffold, Typed Config & Cloud Firestore Persistence (`PER-2`)

## 1. Overview & Scope
Introduce the `briefing` workspace package inside `MiniMe` (`packages/briefing/src/briefing/`) with:
- Hatchling workspace package & `briefing` CLI entrypoint registration in `packages/briefing/pyproject.toml` and root `pyproject.toml`.
- Editable YAML starter seed configs (`domains.yaml`, `sources.yaml`, `interest_profile.yaml`) packaged under `packages/briefing/src/briefing/defaults/`.
- Typed Pydantic v2 configuration (`BriefingConfig`) supporting partial user YAML overrides, `.env` loading, and environment variable overrides.
- **Cloud Firestore** multi-writer persistence (`BriefingStore` protocol with `FirestoreBriefingStore` via `google-cloud-firestore` + GCP ADC, and `InMemoryBriefingStore` for offline unit tests and dry-runs) storing `meta`, `raw_items`, `story_clusters`, `briefings`, `briefing_items`, and `pipeline_runs`.
- Unit and integration test suites under `tests/unit/briefing/` and `tests/integration/briefing/`.

---

## 2. Public Interfaces, Signatures & Data Contracts

### 2.1 Package Exports (`packages/briefing/src/briefing/__init__.py`)
Exports:
- `BriefingConfig`, `ConfigValidationError`, `load_config`
- `BriefingStore`, `FirestoreBriefingStore`, `InMemoryBriefingStore`, `StoreError`, `create_store`
- `DomainTrack`, `SourcesConfig`, `InterestProfile`
- `RawItem`, `StoryCluster`, `BriefingRecord`, `BriefingItemRecord`, `PipelineRunRecord`, `PipelineStatus`
- `make_briefing_id(edition_date: str, edition_type: Literal["daily", "weekly"] = "daily") -> str`

### 2.2 Domain & Persistence Models (`packages/briefing/src/briefing/models.py`)
All models inherit from `pydantic.BaseModel` and normalize timestamps to timezone-aware UTC `datetime`s.

- `PipelineStatus = Literal["running", "succeeded", "partial_failure", "failed"]`
- `DomainTrack`, `ArxivSourceConfig`, `RssFeedConfig`, `RssSourceConfig`, `HackerNewsSourceConfig`, `GitHubSourceConfig`, `SourcesConfig`, `InterestProfile`
- `RawItem`, `StoryCluster`, `BriefingRecord`, `BriefingItemRecord`, `PipelineRunRecord`
- `make_briefing_id(edition_date, edition_type="daily") -> str`: returns canonical `f"{edition_type}:{edition_date}"` (e.g., `"daily:2026-12-13"`, `"weekly:2026-12-20"`). `BriefingRecord.id` defaults to `""` and auto-populates via `@model_validator(mode="after")` to `make_briefing_id(...)`; supplying a mismatched non-empty `id` raises `ValueError`.

### 2.3 Configuration (`packages/briefing/src/briefing/config.py`)
- `class ConfigValidationError(ValueError)`: raised for invalid YAML syntax, missing/invalid config values, or failed Pydantic validation.
- Sub-configs (`BaseModel`):
  - `LLMConfig`: `fast_model: str = "gemini/gemini-2.5-flash"`, `frontier_model: str = "gemini/gemini-2.5-pro"`, `api_key: str | None = None`, `max_retries: int = 3` (`>= 0`).
  - `TTSConfig`: `provider: str = "gemini"`, `host_a_voice: str = "Kore"`, `host_b_voice: str = "Puck"`, `target_minutes: int = 11` (`> 0`).
  - `StorageConfig`:
    - `data_dir: Path = Path("data/briefing")`
    - `editions_dir: Path = Path("data/briefing/editions")`
    - `backend: Literal["firestore", "memory"] = "firestore"`
    - `gcp_project: str | None = None`
    - `firestore_database: str = "(default)"`
    - `collection_prefix: str = ""`
    - `gcs_bucket: str | None = None`
    - `gcs_private_prefix: str | None = None`
    Note: when `BRIEFING_DATA_DIR` is overridden without explicit `BRIEFING_EDITIONS_DIR`, `editions_dir` derives from `data_dir / "editions"`.
  - `PrinterConfig`: `backend: Literal["cups", "noop"] = "cups"`, `printer_name: str | None = None`, `paper_size: Literal["A4", "Letter"] = "A4"`, `duplex: bool = True`, `grayscale: bool = True`, `max_retries: int = 3` (`>= 0`).
  - `ScheduleConfig`: `start_time: str = "05:45"`, `ready_by: str = "06:30"`, `timezone: str = "local"`, `weekdays_only: bool = True`, `sunday_weekly_enabled: bool = False`, `lookback_hours: int = 36` (`> 0`), `monday_lookback_hours: int = 72` (`> 0`).
  - `SlackConfig`: `enabled: bool = False`, `bot_token: str | None = None`, `channel_id: str | None = None`, `webhook_url: str | None = None`. Model validator: if `enabled=True`, require either (`bot_token` and `channel_id`) or `webhook_url`.
  - `FeedbackConfig`: `base_url: str = "http://localhost:5000"` (local Firebase Hosting emulator or `https://<project>.web.app` in production).
- `load_config(config_dir: Path | None = None, env_file: Path | None = None, environ: Mapping[str, str] | None = None) -> BriefingConfig`:
  Recursively deep-merges user YAML mappings in `config_dir` onto packaged defaults (dicts merge recursively; lists and scalars replace cleanly), then applies `.env` and `environ` overrides including `BRIEFING_STORAGE_BACKEND`, `BRIEFING_GCP_PROJECT` (or `GOOGLE_CLOUD_PROJECT`), `BRIEFING_FIRESTORE_DATABASE`, `BRIEFING_FIRESTORE_PREFIX`, `BRIEFING_DATA_DIR`, `BRIEFING_EDITIONS_DIR`, `BRIEFING_GCS_BUCKET`, `BRIEFING_GCS_PRIVATE_PREFIX`, `BRIEFING_FAST_MODEL`, `BRIEFING_FRONTIER_MODEL`, `BRIEFING_LLM_API_KEY` / `GEMINI_API_KEY`, `BRIEFING_TTS_PROVIDER`, `BRIEFING_PRINTER_BACKEND`, `BRIEFING_PRINTER_NAME`, `BRIEFING_PAPER_SIZE`, `BRIEFING_START_TIME`, `BRIEFING_READY_BY`, `BRIEFING_LOOKBACK_HOURS`, `BRIEFING_MONDAY_LOOKBACK_HOURS`, `BRIEFING_SLACK_ENABLED`, `SLACK_BOT_TOKEN`, `SLACK_CHANNEL_ID`, `SLACK_WEBHOOK_URL`, `BRIEFING_FEEDBACK_BASE_URL`.

### 2.4 Persistence (`packages/briefing/src/briefing/store.py`)
- `class StoreError(RuntimeError)`: raised for Cloud Firestore API errors, missing parent documents on referential checks, or invalid persistence operations.
- `class BriefingStore(Protocol)`:
  - `initialize(self) -> int`
  - `get_schema_version(self) -> int`
  - `upsert_raw_item(self, item: RawItem) -> None`
  - `get_raw_item(self, item_id: str) -> RawItem | None`
  - `upsert_story_cluster(self, cluster: StoryCluster) -> None`
  - `get_story_cluster(self, cluster_id: str) -> StoryCluster | None`
  - `upsert_briefing(self, briefing: BriefingRecord) -> None`
  - `get_briefing_by_date(self, edition_date: str, edition_type: Literal["daily", "weekly"] = "daily") -> BriefingRecord | None`
  - `upsert_briefing_item(self, item: BriefingItemRecord) -> None`
  - `list_briefing_items(self, briefing_id: str) -> list[BriefingItemRecord]`
  - `record_pipeline_run(self, run: PipelineRunRecord) -> None`
  - `get_pipeline_run(self, run_id: str) -> PipelineRunRecord | None`
  - `list_pipeline_runs(self, limit: int = 20) -> list[PipelineRunRecord]`
- `class InMemoryBriefingStore`: in-memory reference implementation satisfying `BriefingStore` for offline unit tests and `--dry-run`.
- `class FirestoreBriefingStore`:
  - `__init__(self, project: str | None = None, database: str = "(default)", collection_prefix: str = "", client: Any | None = None) -> None`
  - Lazy-initializes `google.cloud.firestore.Client(project=project, database=database)` via GCP ADC when `client is None`.
  - Collections (optionally prefixed with `collection_prefix`): `meta`, `raw_items`, `story_clusters`, `briefings`, `briefing_items`, `pipeline_runs`.
  - Preserves native UTC `datetime` values (Firestore `Timestamp` type) during serialization so `order_by("started_at")` and range queries sort deterministically regardless of fractional microseconds.
  - `initialize()` writes `meta/schema` (`{"version": 1, "updated_at": ...}`) idempotently without touching existing documents in any collection.
  - `get_briefing_by_date(edition_date, edition_type="daily")` performs an O(1) direct document lookup at `briefings/{edition_type}:{edition_date}`.
  - `upsert_briefing_item(item)` verifies `briefings/{item.briefing_id}` exists (raising `StoreError` if missing).
  - `list_briefing_items(briefing_id)` queries `briefing_items` via `FieldFilter("briefing_id", "==", briefing_id)` and returns items sorted by `(section, position)`.
  - `list_pipeline_runs(limit)` queries `pipeline_runs` ordered by `started_at` descending with `.limit(limit)`.
  - Uses a consolidated `_wrap_errors` context manager to wrap `GoogleAPICallError` / Firestore client exceptions cleanly in `StoreError`.
- `create_store(storage: StorageConfig, client: Any | None = None) -> BriefingStore`

### 2.5 CLI (`packages/briefing/src/briefing/cli.py`)
- `build_parser() -> argparse.ArgumentParser`:
  - Top-level flags: `--config-dir`, `--env-file`
  - Subcommands:
    - `init [--backend {firestore,memory}]`: validates config, initializes the configured `BriefingStore` (or backend override), prints confirmation with backend + schema version.
    - `check-config`: validates config and prints a concise summary (domains, models, storage backend/database, schedule, slack status).
- `main(argv: Sequence[str] | None = None) -> int`: catches `ConfigValidationError` and `StoreError`, prints clean error message to `stderr`, and returns `1`.

---

## 3. Acceptance Criteria (Given/When/Then)
1. **Given** a fresh repository checkout, **When** `uv sync` and `uv run briefing --help` execute, **Then** `briefing` resolves cleanly and exits `0`.
2. **Given** default packaged YAML configs, **When** `load_config()` runs without overrides, **Then** 4 domain tracks, starter sources, `interest_profile` v1, Gemini Flash/Pro defaults, `storage.backend == "firestore"` (`database == "(default)"`), 05:45/06:30 schedule, CUPS A4 defaults, and `slack.enabled=False` are loaded.
3. **Given** `.env` and `environ` values for `BRIEFING_STORAGE_BACKEND`, `BRIEFING_GCP_PROJECT` / `GOOGLE_CLOUD_PROJECT`, `BRIEFING_FIRESTORE_DATABASE`, `BRIEFING_FIRESTORE_PREFIX`, **When** `load_config(...)` runs, **Then** `environ` overrides `.env` which overrides defaults.
4. **Given** an uninitialized store (Firestore or InMemory), **When** `initialize()` runs twice with documents inserted in between, **Then** `meta/schema` records version `1` idempotently and all documents across all 5 collections remain intact.
5. **Given** a `BriefingItemRecord` referencing a nonexistent `briefing_id`, **When** `upsert_briefing_item(...)` runs, **Then** `StoreError` is raised.
6. **Given** a Firestore client API exception, **When** any `FirestoreBriefingStore` method executes, **Then** it is caught and raised as `StoreError`.
7. **Given** `briefing init --backend memory`, **When** executed via CLI, **Then** it initializes the store cleanly and exits `0`.

---

## 4. Failure & Edge Modes
- Malformed YAML syntax -> `ConfigValidationError` naming the offending file.
- Invalid `BRIEFING_STORAGE_BACKEND` or `slack.enabled=True` without credentials -> `ConfigValidationError`.
- Missing parent `briefing_id` on `upsert_briefing_item` -> `StoreError`.
- Firestore `GoogleAPICallError` / transport error -> wrapped cleanly in `StoreError` with context.
- Invalid CLI config or store errors -> non-zero exit code (`1`) with clean `stderr` message, no uncaught traceback.
