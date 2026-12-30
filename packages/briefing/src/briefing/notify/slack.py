from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any, Literal, Protocol, runtime_checkable

from pydantic import BaseModel
from slack_sdk import WebClient
from slack_sdk.errors import SlackApiError, SlackClientError
from slack_sdk.webhook import WebhookClient

from ..config import SlackConfig

AlertSeverity = Literal["info", "success", "warning", "error"]
DeliveryMode = Literal["disabled", "bot", "webhook"]

_MAX_HEADER_CHARS = 150
_MAX_SECTION_CHARS = 3000
_MAX_FIELD_CHARS = 2000
_MAX_FIELDS = 10

_SEVERITY_PREFIX: dict[AlertSeverity, str] = {
    "info": "[INFO]",
    "success": "[OK]",
    "warning": "[WARN]",
    "error": "[ERROR]",
}


class NotificationError(RuntimeError):
    """Raised when Slack notification delivery or input validation fails."""


class NotificationResult(BaseModel):
    """Structured outcome returned by Notifier delivery methods."""

    sent: bool
    mode: DeliveryMode
    channel_id: str | None = None
    message_ts: str | None = None
    file_id: str | None = None
    detail: str | None = None


@runtime_checkable
class Notifier(Protocol):
    """Shared alerting and fallback file delivery contract."""

    def send_alert(
        self,
        title: str,
        message: str,
        *,
        severity: AlertSeverity = "error",
        details: Mapping[str, Any] | None = None,
        link_url: str | None = None,
    ) -> NotificationResult: ...

    def upload_file(
        self,
        file_path: Path | str,
        *,
        title: str | None = None,
        initial_comment: str | None = None,
        fallback_url: str | None = None,
    ) -> NotificationResult: ...


def _truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    if limit <= 3:
        return text[:limit]
    return f"{text[: limit - 3]}..."


def _redact_secrets(text: str, config: SlackConfig) -> str:
    redacted = text
    if config.bot_token:
        redacted = redacted.replace(config.bot_token, "[REDACTED]")
    if config.webhook_url:
        redacted = redacted.replace(config.webhook_url, "[REDACTED_WEBHOOK]")
    return redacted


def _build_alert_payload(
    title: str,
    message: str,
    *,
    severity: AlertSeverity,
    details: Mapping[str, Any] | None,
    link_url: str | None,
) -> tuple[str, list[dict[str, Any]]]:
    prefix = _SEVERITY_PREFIX[severity]
    header_text = _truncate(f"{prefix} {title.strip()}", _MAX_HEADER_CHARS)
    body_text = _truncate(message.strip(), _MAX_SECTION_CHARS)

    blocks: list[dict[str, Any]] = [
        {
            "type": "header",
            "text": {
                "type": "plain_text",
                "text": header_text,
                "emoji": True,
            },
        },
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": body_text,
            },
        },
    ]

    if details:
        field_items = list(details.items())[:_MAX_FIELDS]
        blocks.append(
            {
                "type": "section",
                "fields": [
                    {
                        "type": "mrkdwn",
                        "text": _truncate(f"*{key}:*\n{value}", _MAX_FIELD_CHARS),
                    }
                    for key, value in field_items
                ],
            }
        )

    clean_link = link_url.strip() if link_url else ""
    if clean_link:
        blocks.append(
            {
                "type": "context",
                "elements": [
                    {
                        "type": "mrkdwn",
                        "text": f"<{clean_link}|View details>",
                    }
                ],
            }
        )

    fallback_parts = [f"{prefix} {title.strip()}: {message.strip()}"]
    if clean_link:
        fallback_parts.append(clean_link)
    fallback_text = "\n".join(fallback_parts)
    return fallback_text, blocks


class SlackNotifier:
    """Reusable Slack notifier supporting Block Kit alerts, file uploads, and webhook fallback."""

    def __init__(
        self,
        config: SlackConfig,
        *,
        web_client: Any | None = None,
        webhook_client: Any | None = None,
    ) -> None:
        self.config = config
        self._web_client = web_client
        self._webhook_client = webhook_client

    def _resolve_mode(self) -> DeliveryMode:
        if not self.config.enabled:
            return "disabled"
        if self.config.bot_token and self.config.channel_id:
            return "bot"
        if self.config.webhook_url:
            return "webhook"
        raise NotificationError(
            "Slack is enabled but missing credentials: configure bot_token+channel_id or webhook_url"
        )

    def _get_web_client(self) -> Any:
        if self._web_client is None:
            self._web_client = WebClient(token=self.config.bot_token)
        return self._web_client

    def _get_webhook_client(self) -> Any:
        if self._webhook_client is None:
            assert self.config.webhook_url is not None
            self._webhook_client = WebhookClient(url=self.config.webhook_url)
        return self._webhook_client

    def _send_via_webhook(
        self,
        text: str,
        blocks: list[dict[str, Any]] | None = None,
    ) -> NotificationResult:
        try:
            client = self._get_webhook_client()
            kwargs: dict[str, Any] = {"text": text}
            if blocks is not None:
                kwargs["blocks"] = blocks
            response = client.send(**kwargs)
        except (SlackClientError, OSError, RuntimeError, ValueError) as exc:
            safe_msg = _redact_secrets(str(exc), self.config)
            raise NotificationError(
                f"Failed to deliver Slack webhook message: {safe_msg}"
            ) from exc

        status_code = int(getattr(response, "status_code", 200))
        if status_code >= 400:
            body = _redact_secrets(str(getattr(response, "body", "")), self.config)
            raise NotificationError(
                f"Slack webhook delivery failed with HTTP {status_code}: {body}"
            )

        return NotificationResult(sent=True, mode="webhook")

    def send_alert(
        self,
        title: str,
        message: str,
        *,
        severity: AlertSeverity = "error",
        details: Mapping[str, Any] | None = None,
        link_url: str | None = None,
    ) -> NotificationResult:
        mode = self._resolve_mode()
        if mode == "disabled":
            return NotificationResult(sent=False, mode="disabled")

        if not title.strip():
            raise NotificationError("Slack alert title must not be empty")
        if not message.strip():
            raise NotificationError("Slack alert message must not be empty")

        fallback_text, blocks = _build_alert_payload(
            title,
            message,
            severity=severity,
            details=details,
            link_url=link_url,
        )

        if mode == "webhook":
            return self._send_via_webhook(fallback_text, blocks=blocks)

        channel_id = self.config.channel_id
        try:
            response = self._get_web_client().chat_postMessage(
                channel=channel_id,
                text=fallback_text,
                blocks=blocks,
            )
        except (
            SlackApiError,
            SlackClientError,
            OSError,
            RuntimeError,
            ValueError,
        ) as exc:
            safe_msg = _redact_secrets(str(exc), self.config)
            raise NotificationError(
                f"Failed to post Slack alert to channel {channel_id!r}: {safe_msg}"
            ) from exc

        if isinstance(response, Mapping):
            if response.get("ok") is False:
                err = _redact_secrets(
                    str(response.get("error", "unknown_error")), self.config
                )
                raise NotificationError(
                    f"Slack chat.postMessage returned error for channel {channel_id!r}: {err}"
                )
            ts = response.get("ts")
            return NotificationResult(
                sent=True,
                mode="bot",
                channel_id=channel_id,
                message_ts=str(ts) if ts is not None else None,
            )

        return NotificationResult(sent=True, mode="bot", channel_id=channel_id)

    def upload_file(
        self,
        file_path: Path | str,
        *,
        title: str | None = None,
        initial_comment: str | None = None,
        fallback_url: str | None = None,
    ) -> NotificationResult:
        mode = self._resolve_mode()
        if mode == "disabled":
            return NotificationResult(sent=False, mode="disabled")

        raw_path = str(file_path).strip()
        if not raw_path:
            raise NotificationError("Upload file_path must not be empty")
        path = Path(raw_path)
        effective_title = (title or "").strip() or path.name

        if mode == "webhook":
            clean_url = fallback_url.strip() if fallback_url else ""
            clean_comment = initial_comment.strip() if initial_comment else ""
            if not clean_url and not clean_comment:
                return NotificationResult(
                    sent=False,
                    mode="webhook",
                    detail="File upload skipped in webhook-only mode without fallback_url",
                )
            lines = [f"File available: {effective_title}"]
            if clean_comment:
                lines.append(clean_comment)
            if clean_url:
                lines.append(clean_url)
            result = self._send_via_webhook("\n".join(lines))
            return result.model_copy(
                update={"detail": "Delivered fallback link via webhook"}
            )

        if not path.exists():
            raise NotificationError(f"Upload file does not exist: {path}")
        if not path.is_file():
            raise NotificationError(f"Upload path is not a regular file: {path}")

        channel_id = self.config.channel_id
        kwargs: dict[str, Any] = {
            "channel": channel_id,
            "file": str(path),
            "filename": path.name,
            "title": effective_title,
        }
        if initial_comment and initial_comment.strip():
            kwargs["initial_comment"] = initial_comment.strip()

        try:
            response = self._get_web_client().files_upload_v2(**kwargs)
        except (
            SlackApiError,
            SlackClientError,
            OSError,
            RuntimeError,
            ValueError,
        ) as exc:
            safe_msg = _redact_secrets(str(exc), self.config)
            raise NotificationError(
                f"Failed to upload file {path.name!r} to channel {channel_id!r}: {safe_msg}"
            ) from exc

        file_id: str | None = None
        if isinstance(response, Mapping):
            if response.get("ok") is False:
                err = _redact_secrets(
                    str(response.get("error", "unknown_error")), self.config
                )
                raise NotificationError(
                    f"Slack files_upload_v2 returned error for channel {channel_id!r}: {err}"
                )
            file_obj = response.get("file")
            if isinstance(file_obj, Mapping) and file_obj.get("id") is not None:
                file_id = str(file_obj["id"])
            elif isinstance(response.get("files"), list) and response["files"]:
                first_file = response["files"][0]
                if isinstance(first_file, Mapping) and first_file.get("id") is not None:
                    file_id = str(first_file["id"])

        return NotificationResult(
            sent=True,
            mode="bot",
            channel_id=channel_id,
            file_id=file_id,
        )


def create_notifier(
    config: SlackConfig,
    *,
    web_client: Any | None = None,
    webhook_client: Any | None = None,
) -> SlackNotifier:
    """Instantiate a configured SlackNotifier."""
    return SlackNotifier(
        config,
        web_client=web_client,
        webhook_client=webhook_client,
    )
