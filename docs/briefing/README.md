# Daily Briefing — Design & Operations Docs

This directory keeps visual architecture diagrams, Architecture Decision Records (ADRs), an operational runbook, and per-issue visual review cards tightly coupled to `packages/briefing/`.

> **Live Roadmap & Changelog:** Issue dependencies, milestones, per-issue shipping summaries, and project status updates are tracked directly in Linear ([Personal Projects / PER](https://linear.app/personal-projects-jr/project/daily-briefing-50e63ceffd93)) rather than duplicated in Markdown.

## Document Map

| Artifact | Purpose |
| :--- | :--- |
| [architecture.md](architecture.md) | End-to-end morning pipeline, cross-machine GCP/Firebase topology, Cloud Firestore schema, and feedback/Second Brain loops |
| [RUNBOOK.md](RUNBOOK.md) | Mere-mortal setup & operations cheatsheet across Laptop, Workhorse PC, Linux Home Server, and Colab |
| [decisions/README.md](decisions/README.md) | Index of Architecture Decision Records (ADRs) + lightweight [TEMPLATE.md](decisions/TEMPLATE.md) |
| [issues/PER-2-scaffold.md](issues/PER-2-scaffold.md) | Visual design card for **PER-2** (Config precedence, `BriefingStore`, Firestore collections) |

## Diagram-First Issue Review Convention

Every Linear issue in **Daily Briefing** links to a compact visual design card in `docs/briefing/issues/<ISSUE-ID>-<slug>.md` containing:
1. A focused Mermaid diagram (component flow, sequence, or data model) of the proposed changes.
2. Key invariants and edge cases.
3. Exact verification checklist before merging.
