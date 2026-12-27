# Daily Briefing (`briefing`)

Automated daily intelligence system for **AI Engineering**, **Data Science**, and **Software Engineering** inside the `MiniMe` workspace (`packages/briefing/`).

## Package Layout (`PER-2` Scaffold)

- `src/briefing/defaults/` — Editable starter YAML configs (`domains.yaml`, `sources.yaml`, `interest_profile.yaml`)
- `src/briefing/models.py` — Typed Pydantic v2 schemas for domains, sources, raw items, story clusters, editions, and pipeline runs
- `src/briefing/config.py` — Config loader merging packaged defaults, user YAML overrides, `.env`, and `BRIEFING_*` / `SLACK_*` / `GOOGLE_CLOUD_PROJECT` environment variables
- `src/briefing/store.py` — Cloud Firestore multi-writer persistence (`FirestoreBriefingStore` via GCP ADC) + `InMemoryBriefingStore` for offline tests and dry-runs
- `src/briefing/cli.py` — `briefing` CLI (`check-config`, `init`)

## Quick Commands

```bash
uv run briefing --help
uv run briefing check-config
uv run briefing init
```
