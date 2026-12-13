# PER-2: Project Scaffold, Typed Config & Cloud Firestore Persistence

- **Linear Issue:** [PER-2](https://linear.app/personal-projects-jr/issue/PER-2/project-scaffold-typed-config-and-cloud-firestore-persistence)
- **Specification:** [.claude/specs/briefing-scaffold.md](../../../.claude/specs/briefing-scaffold.md)
- **Branch:** `jrodwell730/per-2-project-scaffold-typed-config-cloud`
- **Milestone:** `M1: Core Ingestion, Curation & Briefing MVP`

## 1. Configuration Resolution & Precedence

```mermaid
flowchart LR
    Defaults["Packaged YAML Defaults (packages/briefing/src/briefing/defaults/*.yaml)"] --> Merge["Recursive _deep_merge"]
    UserYAML["Optional config_dir YAML Overrides (domains, sources, interest_profile)"] --> Merge
    Merge --> EnvLoad["Merge .env File + Process Environ"]
    EnvLoad --> Validate["Pydantic v2 Validation (BriefingConfig)"]
    Validate -->|"Valid"| Ready["Typed Config Ready"]
    Validate -->|"Bad YAML / Invalid Time / Missing Slack Creds"| Err["ConfigValidationError"]
```

## 2. Persistence Architecture (`BriefingStore`)

```mermaid
flowchart TD
    CLI["briefing CLI (init, check-config)"] --> Factory["create_store(StorageConfig)"]
    Factory -->|"backend = firestore"| FS["FirestoreBriefingStore (google-cloud-firestore + ADC)"]
    Factory -->|"backend = memory"| Mem["InMemoryBriefingStore (Offline Tests & Dry-Run)"]
    FS --> Wrap["_wrap_errors Context Manager -> StoreError"]
    Wrap --> GCP[("Cloud Firestore Collections (Optional collection_prefix)")]
```

## 3. Initial Collections (`schema v1`)

```mermaid
erDiagram
    META {
        string doc_id PK "schema"
        int version "1"
        datetime updated_at
    }
    RAW_ITEMS {
        string id PK
        string source
        string canonical_url
        datetime published_at
    }
    STORY_CLUSTERS {
        string id PK
        string primary_url
        float aggregate_score
        datetime created_at
    }
    BRIEFINGS ||--o{ BRIEFING_ITEMS : "briefing_id"
    BRIEFINGS {
        string id PK "daily:YYYY-MM-DD or weekly:YYYY-MM-DD"
        string edition_date
        string edition_type
        datetime created_at
    }
    BRIEFING_ITEMS {
        string id PK
        string briefing_id FK
        string section
        int position
    }
    PIPELINE_RUNS {
        string id PK
        string edition_date
        string stage
        string status
        datetime started_at
    }
```

## 4. Key Invariants Built in PER-2
- **Native UTC Timestamps:** Firestore documents store native UTC `datetime` values (Firestore `Timestamp` type) so `order_by("started_at")` sorts accurately regardless of fractional microseconds.
- **Deterministic Briefing Keys:** `BriefingRecord.id` enforces `make_briefing_id(edition_date, edition_type)` (`daily:YYYY-MM-DD` / `weekly:YYYY-MM-DD`), preventing duplicate documents on `--force` reruns and enabling O(1) document lookups in `get_briefing_by_date()`.
- **Deep-Merged Partial YAML Overrides:** Overriding a single setting in `sources.yaml` (e.g., `hacker_news.min_score`) merges recursively onto packaged defaults without wiping sibling feeds or categories.
- **Firebase Hosting Ready `FeedbackConfig`:** Simplified to `base_url` (`BRIEFING_FEEDBACK_BASE_URL`, defaulting to `http://localhost:5000` for Firebase Hosting emulator).
- **Referential Integrity:** `upsert_briefing_item()` verifies the parent `briefings/{briefing_id}` document exists and raises `StoreError` if missing.
