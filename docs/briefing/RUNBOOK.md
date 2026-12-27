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

- **Laptop / GPU PC / Linux Home Server:**
  ```bash
  gcloud auth application-default login
  ```
- **Google Colab:**
  ```python
  from google.colab import auth
  auth.authenticate_user()
  ```
- **Minimal `.env` template:**
  ```dotenv
  BRIEFING_GCP_PROJECT=your-gcp-project-id
  BRIEFING_FIRESTORE_DATABASE=(default)
  # Optional namespace prefix so dev experiments don't touch production docs:
  BRIEFING_FIRESTORE_PREFIX=dev_
  # Antigravity SDK backend (ADR-003): gemini | vertex | litert | openai_local
  BRIEFING_LLM_BACKEND=gemini
  # Required for BRIEFING_LLM_BACKEND=gemini and M4 TTS (omit for vertex/local M1-M3):
  GEMINI_API_KEY=your-google-ai-key
  # Optional local model overrides (when BRIEFING_LLM_BACKEND=openai_local or litert):
  # BRIEFING_LOCAL_BASE_URL=http://localhost:11434/v1
  # BRIEFING_LITERT_MODEL_PATH=/path/to/gemma-4-26B-A4B-it.litertlm
  BRIEFING_FEEDBACK_BASE_URL=https://your-app.web.app
  ```
  > **Tip:** Set `BRIEFING_FIRESTORE_PREFIX=dev_` in your laptop/PC experiment `.env` so test runs never pollute live production mornings (`""` prefix).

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
