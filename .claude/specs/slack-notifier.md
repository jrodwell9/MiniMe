# Specification: Reusable SlackNotifier (`PER-62`)

## 1. Overview & Scope
Introduce `briefing.notify` (`packages/briefing/src/briefing/notify/`) providing a shared `Notifier` protocol and `SlackNotifier` implementation backed by `slack-sdk` and `SlackConfig` from `briefing.config`.

This component is shared across:
- M1 pipeline failure alerts (`PER-77`)
- M3 print-failure fallback alerts & PDF uploads (`PER-14`)
- M4 morning orchestration alerts & health summaries (`PER-18`)

---

## 2. Public Interfaces, Signatures & Data Contracts

### 2.1 Package Exports (`packages/briefing/src/briefing/notify/__init__.py` & `briefing/__init__.py`)
- `AlertSeverity = Literal["info", "success", "warning", "error"]`
- `DeliveryMode = Literal["disabled", "bot", "webhook"]`
- `NotificationError(RuntimeError)`
- `NotificationResult(BaseModel)`
  - `sent: bool`
  - `mode: DeliveryMode`
  - `channel_id: str | None = None`
  - `message_ts: str | None = None`
  - `file_id: str | None = None`
  - `detail: str | None = None`
- `Notifier(Protocol)` (`@runtime_checkable`):
  - `send_alert(self, title: str, message: str, *, severity: AlertSeverity = "error", details: Mapping[str, Any] | None = None, link_url: str | None = None) -> NotificationResult`
  - `upload_file(self, file_path: Path | str, *, title: str | None = None, initial_comment: str | None = None, fallback_url: str | None = None) -> NotificationResult`
- `SlackNotifier`:
  - `__init__(self, config: SlackConfig, *, web_client: Any | None = None, webhook_client: Any | None = None) -> None`
  - `send_alert(...) -> NotificationResult`
  - `upload_file(...) -> NotificationResult`
- `create_notifier(config: SlackConfig, *, web_client: Any | None = None, webhook_client: Any | None = None) -> SlackNotifier`

### 2.2 Delivery Modes & Behavior
1. **Disabled (`config.enabled is False`):**
   - `send_alert()` and `upload_file()` perform zero I/O, never instantiate `WebClient` or `WebhookClient`, and return `NotificationResult(sent=False, mode="disabled")`.
2. **Bot API mode (`config.enabled is True` and `config.bot_token` and `config.channel_id`):**
   - `send_alert()` constructs Slack Block Kit blocks (`header`, `section`, optional `fields` capped at 10 items, optional `context` link) plus plain-text fallback `text`, and invokes `web_client.chat_postMessage(channel=..., text=..., blocks=...)`.
   - `upload_file()` validates that `file_path` exists and is a regular file, then invokes `web_client.files_upload_v2(channel=..., file=str(path), filename=path.name, title=..., initial_comment=...)`.
3. **Webhook-only mode (`config.enabled is True` and `config.webhook_url` without bot credentials):**
   - Never instantiates or calls `WebClient` Bot API methods.
   - `send_alert()` invokes `webhook_client.send(text=..., blocks=...)` and checks HTTP status `< 400`.
   - `upload_file()` posts a clean text fallback message via `webhook_client.send(...)` including `fallback_url` when provided (or returns `NotificationResult(sent=False, mode="webhook", detail=...)` when no `fallback_url`/`initial_comment` is given).

---

## 3. Acceptance Criteria (Given/When/Then)
1. **Given** `SlackConfig(enabled=True, bot_token=..., channel_id=...)` with mocked `slack-sdk` client, **When** `send_alert()` or `upload_file()` is called, **Then** `chat.postMessage` / `files_upload_v2` are invoked with expected channel and Block Kit payload.
2. **Given** `SlackConfig(enabled=False)` or webhook-only mode, **When** `send_alert()` runs, **Then** disabled mode no-ops and webhook mode posts text cleanly without calling Bot API methods.
3. **Given** Slack API / HTTP errors, invalid empty inputs, or missing upload file paths, **When** delivery runs, **Then** `NotificationError` is raised with safe context (never leaking `bot_token` or `webhook_url` secrets).

---

## 4. Failure & Edge Modes
- Oversized `title` (> 150 chars), `message` (> 3000 chars), or > 10 `details` entries -> truncated deterministically to respect Slack Block Kit limits.
- Empty/whitespace `title` or `message` -> `NotificationError`.
- Missing or directory `file_path` on Bot API `upload_file()` -> `NotificationError`.
- `SlackApiError`, `SlackClientError`, `ok=False`, HTTP status >= 400, or transport `OSError` -> wrapped in `NotificationError` without exposing credentials.
- Unconfigured `SlackConfig` with `enabled=True` (e.g. via `model_construct`) -> `NotificationError`.
