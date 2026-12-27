# ADR-003: Adopt Google Antigravity Python SDK Agent Harness (Cloud & Local Swappable)

- **Status:** Accepted (`2026-12-27`, amends [ADR-001](ADR-001-core-architecture.md))
- **Affected Issues / Modules:** `PER-6`, `PER-10`, `PER-11`, `PER-15`, `PER-18`, `PER-26`, `PER-46`, `PER-63`, `PER-66`, `PER-71`, `PER-77`, `PER-83`, `packages/briefing/src/briefing/config.py`, `packages/briefing/src/briefing/curation/`

## Context
Daily Briefing originally planned DSPy + Pydantic single-shot signatures for scoring, synthesis, memory consolidation, Obsidian analogies, and podcast scriptwriting. Using the **Google Antigravity Python SDK (`google-antigravity`)** gives us a stateful, tool-capable Python agent runtime (typed custom Python tools, Pydantic `response_schema`, `SKILL.md` editorial playbooks, `BudgetConfig` spend caps, and built-in output validation retries) plus a single-flag config swap between cloud Gemini/Vertex models and local open-weight models (`LiteRTAgentConfig` / `LocalOpenAIAgentConfig`).

## Decision
- Use the **`google-antigravity` Python SDK** for all LLM judgment & synthesis stages (`PER-66` scorer/provider, `PER-71` editorial synthesizer, `PER-83` feedback consolidation, `PER-10` adaptive ranking, `PER-46` Obsidian concept/analogy consolidation, and `PER-15` / `PER-26` podcast & weekly scriptwriting).
- Keep **deterministic Python** strictly responsible for non-LLM plumbing: source connectors (`PER-56`–`PER-61`), URL canonicalization & clustering (`PER-64`–`PER-65`), Cloud Firestore / `InMemoryBriefingStore` persistence, Markdown/HTML/WeasyPrint PDF rendering (`PER-75`, `PER-12`), CUPS/IPP printing (`PER-14`), Slack alerting (`PER-62`), and M4 TTS audio synthesis (`PER-69`, direct `google-genai` behind the `TTSProvider` Protocol).
- Standardize `LLMConfig` (implemented in `PER-66`) around a pluggable `BriefingAgentFactory` supporting four backends via `BRIEFING_LLM_BACKEND`:
  - `gemini` — `LocalAgentConfig` + `GEMINI_API_KEY` (default `fast_model = "gemini-3.5-flash-lite"`, `frontier_model = "gemini-helium"`, replacing retired `gemini-2.5-*`)
  - `vertex` — `LocalAgentConfig(vertex=True, ...)` via GCP Standard ADC (zero separate AI Studio API key)
  - `litert` — `LiteRTAgentConfig` running on-device `.litertlm` checkpoints such as `gemma-4-26B-A4B-it.litertlm` with automatic `.lightweight()` preset + 40k context compaction
  - `openai_local` — `LocalOpenAIAgentConfig` targeting Ollama (`:11434/v1`), vLLM (`:8000/v1`), or LM Studio (`:1234/v1`), locally or on the LAN GPU workhorse PC
- Apply default safety & cost controls on every agent:
  - `CapabilitiesConfig.custom_tools_only()` (minimizes system-prompt overhead and disables shell/arbitrary filesystem access unless explicitly needed for scoped M2.5 Obsidian vault tools)
  - `BudgetConfig` ceilings (`max_model_calls`, `max_tool_calls`, `max_output_tokens`)
  - `ThinkingLevel.LOW` / `MEDIUM` and optional `ServiceTier.FLEX` for background morning runs
  - `RetryConfig` (`ModelAPIRetryConfig` + `ModelOutputRetryConfig`)
- Wrap SDK invocation behind an injectable `AgentRunner` Protocol with an offline `FakeAgentRunner` so all unit tests and `briefing run --dry-run` execute without network calls or spawning the `localharness` Go binary.

## Alternatives Rejected
- **DSPy + Pydantic (`ADR-001` original):** Static signatures cannot deep-read candidate URLs or HN threads on demand, require bespoke retry/repair glue, and lack first-class local-model agent configs (`LiteRTAgentConfig` / `LocalOpenAIAgentConfig`).
- **Antigravity CLI (`agy -p`) subprocess + MCP:** Uses consumer subscription quota, but introduces 05:45 AM headless OAuth refresh fragility, shared 5-hour/weekly quota contention with interactive coding, weaker in-process typed testing, and no programmatic local-model backend switching.
- **Direct `google-genai` SDK without agent harness:** Requires hand-rolling tool loops, Pydantic output retries, context compaction, execution budgets, and local OpenAI/LiteRT adapters.

## Consequences
- **Single-flag cloud/local portability:** Changing `BRIEFING_LLM_BACKEND` moves cleanly across Gemini Developer API, GCP Vertex AI ADC, on-device LiteRT (`Gemma 4 26B A4B`), and local Ollama/vLLM servers with zero changes to tools or downstream renderers.
- **Packaging & dependency check (`PER-66`):** `google-antigravity` (`>=0.1.24`, `requires-python >= 3.10`) ships prebuilt platform wheels including the Go `localharness` binary and depends on `google-genai>=1.0`, `pydantic>=2.0`, `mcp>=1.0,<3.0`, and `protobuf>=7.35`. `PER-66` must verify clean `uv sync` on Python 3.14 alongside `google-cloud-firestore` (bumping the Firestore floor to `>=2.28.0` if needed for Protobuf 7.x compatibility).
- **Eval/optimization trade-off:** Replaces DSPy automated prompt compilers (`dspy.Evaluate`) with versioned `SKILL.md` editorial instructions plus deterministic offline replay metrics (`PER-11`).
- **M4 audio synthesis unchanged:** Multi-speaker TTS (`PER-69`) remains a direct `google-genai` call behind `TTSProvider` (swappable to local TTS later).
