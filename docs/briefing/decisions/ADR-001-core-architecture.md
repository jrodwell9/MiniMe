# ADR-001: Core Stack, Cloud Persistence, Alerting & Second Brain

- **Status:** Accepted (`2026-12-13`, amended by [ADR-002](ADR-002-firebase-feedback-app.md) and [ADR-003](ADR-003-antigravity-sdk-agent-harness.md))
- **Project:** Daily Briefing (`packages/briefing/`)

## Context
We are building an automated daily AI/DS/SWE briefing system with a 2-page A4 printout, mobile feedback, an Obsidian Second Brain, and a 2-host companion podcast. The system must run reliably on an always-on Linux home server before 06:30 while allowing interchangeable development and experiments across a laptop, a GPU workhorse PC, and Google Colab with minimal operational bloat.

## Decisions

| Area | Decision | Rejected Alternatives | Why |
| :--- | :--- | :--- | :--- |
| **Live Persistence** | **Cloud Firestore** (`BriefingStore` + `InMemoryBriefingStore`) | Synced SQLite `.db`, Turso, Cloud SQL Postgres | Free-tier, 100% GCP (via ADC), true multi-writer across laptop, GPU PC, Linux server, and Colab without SQLite file-sync corruption or paid Postgres instances. |
| **LLM Framework & Routing** | **Google Antigravity Python SDK + Pydantic** (`gemini-3.5-flash-lite` / `gemini-helium` cloud, or swappable `LiteRTAgentConfig` / `LocalOpenAIAgentConfig` local models; [ADR-003](ADR-003-antigravity-sdk-agent-harness.md)) | DSPy + Pydantic (superseded by ADR-003), `agy -p` CLI subprocess, direct `google-genai` without harness | Stateful tool-capable Python agent runtime with `response_schema`, `SKILL.md` playbooks, `BudgetConfig` caps, and one-flag switching between Gemini API, Vertex ADC, LiteRT, and Ollama/vLLM. |
| **Podcast Audio & Hosting** | **Gemini Multi-Speaker TTS** + `ffmpeg` (`-16 LUFS`) -> **GCS Private RSS** | ElevenLabs + Cloudflare R2 | Keeps LLM, TTS, and RSS storage in one GCP stack with an unguessable private feed URL auto-synced by mobile podcast apps. |
| **Alerting & Print Fallback** | **Slack** (`SLACK_BOT_TOKEN` + `files_upload_v2`, optional webhook) | Gmail / SMTP | Cleaner Block Kit failure alerts and direct 2-page PDF upload into Slack if the home printer is offline. |
| **Morning Print & Schedule** | **Linux Home Server** (`systemd`/cron + **CUPS/IPP**, 06:30 ready, **Mon-Fri + Sun Weekly**) | Windows sleep-wake Task Scheduler | Always-on Linux server avoids laptop wake reliability issues; 2-column broadsheet fits strictly on 2 pages (1 duplex sheet). |
| **Feedback UX** | **Firebase Hosting + Firebase Auth** talking directly to Cloud Firestore ([ADR-002](ADR-002-firebase-feedback-app.md)) | Tailscale-only FastAPI server | Works anywhere on mobile data or Wi-Fi with zero server-to-maintain, native Firestore client SDK, and single-owner security rules. |
| **Preference Governance** | `interest_profile.yaml` cold start + **auto-apply** consolidation with rollback + **15-20% explore budget** | Manual approval gates, pure greedy ranking | Keeps daily learning zero-friction and reversible while preventing echo-chamber ("sycophancy") collapse. |
| **Second Brain** | **Obsidian OKF Vault** (`Briefings/` subfolder) + **Firestore** `kb_*` + optional ephemeral local FTS5 cache | Separate Neo4j / Qdrant / vector DB server | Zero extra database services; personal Obsidian notes stay untouched; Markdown remains the human-readable source of truth. |

## Consequences
- Every machine (laptop, GPU PC, home server, Colab) needs valid GCP ADC credentials to talk to live Firestore/GCS, while unit tests and `--dry-run` run offline via `InMemoryBriefingStore`.
- Each Linear issue links to a `docs/briefing/issues/<ISSUE-ID>-<slug>.md` visual design card for fast review before implementation.
