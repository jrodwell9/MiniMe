# Daily Briefing — Operational Runbook (Mere-Mortal Cheatsheet)

Practical commands and setup notes for running **Daily Briefing** across your **Laptop**, **GPU Workhorse PC**, **Linux Home Server**, and **Google Colab**.

---

## 1. Local Development Setup (Any Machine)

```bash
# Sync all workspace packages and dev tools
uv sync --group dev

# Validate configuration
uv run briefing check-config

# Initialize an offline in-memory test run (zero GCP credentials needed)
uv run briefing init --backend memory
```

## 2. Connecting to Live Cloud Firestore & GCP (Laptop, GPU PC, Home Server, Colab)

Because every machine talks to the same Cloud Firestore database over HTTPS, use **GCP Application Default Credentials (ADC)**:

1. **Enable Cloud Firestore (Native mode)** in your GCP project and ensure the `(default)` database exists (or set `BRIEFING_FIRESTORE_DATABASE` accordingly).
2. **Authenticate with GCP ADC:**
   - **Laptop / GPU PC / Linux Home Server:**
     ```bash
     gcloud auth application-default login
     gcloud auth application-default set-quota-project your-gcp-project-id
     ```
   - **Google Colab:**
     ```python
     from google.colab import auth
     auth.authenticate_user()
     ```
3. **Copy [`.env.example`](../../.env.example) to `.env`** and fill in your GCP project ID, LLM auth, and optional Slack credentials:
   ```bash
   cp .env.example .env
   ```
   > **Tip:** Keep `BRIEFING_FIRESTORE_PREFIX=dev_` in your laptop/PC experiment `.env` so test runs never pollute live production mornings (`""` prefix).
   >
   > **Gotcha:** `packages/briefing/src/briefing/config.py` reads `.env` via `dotenv_values()` without mutating `os.environ`. That means `BRIEFING_GCP_PROJECT` works in `.env`, **but** if you use a service-account JSON via `GOOGLE_APPLICATION_CREDENTIALS`, export it in your shell instead of placing it in `.env`.
4. **Verify configuration and initialize Cloud Firestore (`meta/schema` v1):**
   ```bash
   uv run briefing check-config
   uv run briefing init --backend firestore
   ```

### Environment Variables Reference

All currently supported variables read by `packages/briefing/src/briefing/config.py`:

| Category | Variable | Default / Notes |
| :--- | :--- | :--- |
| **Storage / GCP** | `BRIEFING_STORAGE_BACKEND` | `firestore` (`firestore` \| `memory`) |
| | `BRIEFING_GCP_PROJECT` (fallback: `GOOGLE_CLOUD_PROJECT`) | `None` (falls back to ADC default project) |
| | `BRIEFING_FIRESTORE_DATABASE` | `(default)` |
| | `BRIEFING_FIRESTORE_PREFIX` | `""` (set `dev_` for local testing) |
| | `BRIEFING_DATA_DIR` | `data/briefing` |
| | `BRIEFING_EDITIONS_DIR` | `<BRIEFING_DATA_DIR>/editions` |
| | `BRIEFING_GCS_BUCKET` | `None` (M4 podcast hosting) |
| | `BRIEFING_GCS_PRIVATE_PREFIX` | `None` (M4 private RSS prefix) |
| **Config** | `BRIEFING_CONFIG_DIR` | `None` (directory for YAML overrides) |
| **LLM** | `BRIEFING_LLM_API_KEY` (fallback: `GEMINI_API_KEY`) | `None` |
| | `BRIEFING_FAST_MODEL` | `gemini/gemini-2.5-flash` |
| | `BRIEFING_FRONTIER_MODEL` | `gemini/gemini-2.5-pro` |
| **TTS** | `BRIEFING_TTS_PROVIDER` | `gemini` |
| **Slack** | `BRIEFING_SLACK_ENABLED` | `false` (`true/false/1/0/yes/no/on/off`) |
| | `SLACK_BOT_TOKEN` | `None` (required with `SLACK_CHANNEL_ID` when enabled, unless `SLACK_WEBHOOK_URL` is set) |
| | `SLACK_CHANNEL_ID` | `None` |
| | `SLACK_WEBHOOK_URL` | `None` |
| **Printer** | `BRIEFING_PRINTER_BACKEND` | `cups` (`cups` \| `noop`) |
| | `BRIEFING_PRINTER_NAME` | `None` |
| | `BRIEFING_PAPER_SIZE` | `A4` (`A4` \| `Letter`) |
| **Schedule** | `BRIEFING_START_TIME` | `05:45` (`HH:MM`) |
| | `BRIEFING_READY_BY` | `06:30` (`HH:MM`) |
| | `BRIEFING_LOOKBACK_HOURS` | `36` |
| | `BRIEFING_MONDAY_LOOKBACK_HOURS` | `72` |
| **Feedback** | `BRIEFING_FEEDBACK_BASE_URL` | `http://localhost:5000` |

> **Planned for `PER-66` (`ADR-003`):** `BRIEFING_LLM_BACKEND` (`gemini` \| `vertex` \| `litert` \| `openai_local`), `BRIEFING_LOCAL_BASE_URL`, and `BRIEFING_LITERT_MODEL_PATH` are included in [`.env.example`](../../.env.example) so you can configure them early, though `config.py` does not read them yet.

## 3. Running Quality Checks (Matches GitHub CI)

```bash
uv run ruff check
uv run ruff format --check packages/briefing tests/unit/briefing tests/integration/briefing
uv run ty check
uv run pyrefly check packages/briefing tests/unit/briefing tests/integration/briefing --summarize-errors
uv run pytest --cov=wikiskill --cov=briefing --cov-report=term-missing --cov-fail-under=90 -v
```

## 4. Linear & GitHub Branch Tracking Convention

Always create branches off `main` using the exact Linear issue `gitBranchName` (e.g., `jrodwell730/per-2-project-scaffold-typed-config-cloud`) so Linear's GitHub integration automatically links commits and PRs back to the ticket.
