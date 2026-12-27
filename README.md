# MiniMe

Python workspace containing **Daily Briefing** (`packages/briefing/`) and **WikiSkill** (`packages/wikiskill/`).

## Workspace Packages

- [`packages/briefing`](packages/briefing/README.md) — Automated daily intelligence briefing for AI Engineering, Data Science, and Software Engineering (`briefing` CLI)
- [`packages/wikiskill`](packages/wikiskill/README.md) — Post-session wiki & skill evolution harness (`wikiskill` CLI)

## Quick Setup

```bash
uv sync --group dev
cp .env.example .env
uv run briefing check-config
uv run briefing init --backend memory
```

## Documentation

- [Daily Briefing Operational Runbook](docs/briefing/RUNBOOK.md) — GCP ADC setup, live Cloud Firestore initialization, environment variables, and CI checks
- [Daily Briefing Design & Operations Docs](docs/briefing/README.md) — Architecture, ADRs, and per-issue design cards
- [Environment Template (`.env.example`)](.env.example) — Copy to `.env` for local and production configuration
- [Daily Briefing Package README](packages/briefing/README.md)
- [WikiSkill Package README](packages/wikiskill/README.md)