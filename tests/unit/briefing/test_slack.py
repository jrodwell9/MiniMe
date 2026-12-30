from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from slack_sdk.errors import SlackApiError

from briefing.config import SlackConfig
from briefing.notify import (
    NotificationError,
    NotificationResult,
    Notifier,
    SlackNotifier,
    create_notifier,
)


class _FakeWebClient:
    def __init__(self, *, fail_with: Exception | None = None) -> None:
        self.fail_with = fail_with
        self.post_calls: list[dict[str, Any]] = []
        self.upload_calls: list[dict[str, Any]] = []
        self.post_response: dict[str, Any] = {"ok": True, "ts": "1735531200.000100"}
        self.upload_response: dict[str, Any] = {
            "ok": True,
            "file": {"id": "F01BRIEFING"},
        }

    def chat_postMessage(self, **kwargs: Any) -> dict[str, Any]:
        self.post_calls.append(kwargs)
        if self.fail_with is not None:
            raise self.fail_with
        return self.post_response

    def files_upload_v2(self, **kwargs: Any) -> dict[str, Any]:
        self.upload_calls.append(kwargs)
        if self.fail_with is not None:
            raise self.fail_with
        return self.upload_response


class _FakeWebhookResponse:
    def __init__(self, status_code: int = 200, body: str = "ok") -> None:
        self.status_code = status_code
        self.body = body


class _FakeWebhookClient:
    def __init__(
        self,
        *,
        status_code: int = 200,
        body: str = "ok",
        fail_with: Exception | None = None,
    ) -> None:
        self.status_code = status_code
        self.body = body
        self.fail_with = fail_with
        self.send_calls: list[dict[str, Any]] = []

    def send(self, **kwargs: Any) -> _FakeWebhookResponse:
        self.send_calls.append(kwargs)
        if self.fail_with is not None:
            raise self.fail_with
        return _FakeWebhookResponse(status_code=self.status_code, body=self.body)


# @happy
def test_given_slack_notifier_when_checked_against_protocol_then_conforms_and_factory_works() -> (
    None
):
    cfg = SlackConfig(enabled=False)
    notifier = create_notifier(cfg)
    assert isinstance(notifier, SlackNotifier)
    assert isinstance(notifier, Notifier)


# @happy
def test_given_bot_config_when_send_alert_called_then_chat_post_message_invoked_with_block_kit() -> (
    None
):
    cfg = SlackConfig(
        enabled=True,
        bot_token="xoxb-secret-token",
        channel_id="C01DAILYBRIEF",
    )
    web_client = _FakeWebClient()
    webhook_client = _FakeWebhookClient()
    notifier = SlackNotifier(
        cfg,
        web_client=web_client,
        webhook_client=webhook_client,
    )

    result = notifier.send_alert(
        "Print job failed",
        "CUPS printer offline after 3 retries",
        severity="error",
        details={"edition_date": "2026-12-30", "stage": "print"},
        link_url="https://briefing.example.com/editions/2026-12-30",
    )

    assert isinstance(result, NotificationResult)
    assert result.sent is True
    assert result.mode == "bot"
    assert result.channel_id == "C01DAILYBRIEF"
    assert result.message_ts == "1735531200.000100"
    assert len(web_client.post_calls) == 1
    assert len(webhook_client.send_calls) == 0

    call = web_client.post_calls[0]
    assert call["channel"] == "C01DAILYBRIEF"
    assert "Print job failed" in call["text"]
    assert "CUPS printer offline after 3 retries" in call["text"]
    blocks = call["blocks"]
    assert isinstance(blocks, list)
    assert blocks[0]["type"] == "header"
    assert "Print job failed" in blocks[0]["text"]["text"]
    assert blocks[1]["type"] == "section"
    assert "CUPS printer offline after 3 retries" in blocks[1]["text"]["text"]
    assert any(
        b.get("type") == "section"
        and any("edition_date" in f["text"] for f in b.get("fields", []))
        for b in blocks
    )
    assert any(
        b.get("type") == "context"
        and "https://briefing.example.com/editions/2026-12-30" in str(b.get("elements"))
        for b in blocks
    )


# @happy
def test_given_bot_config_when_upload_file_called_then_files_upload_v2_invoked_with_channel_and_metadata(
    tmp_path: Path,
) -> None:
    pdf_file = tmp_path / "daily-2026-12-30.pdf"
    pdf_file.write_bytes(b"%PDF-1.4 sample")

    cfg = SlackConfig(
        enabled=True,
        bot_token="xoxb-secret-token",
        channel_id="C01DAILYBRIEF",
    )
    web_client = _FakeWebClient()
    notifier = SlackNotifier(cfg, web_client=web_client)

    result = notifier.upload_file(
        pdf_file,
        title="Daily Briefing 2026-12-30",
        initial_comment="Printer fallback PDF attached.",
    )

    assert result.sent is True
    assert result.mode == "bot"
    assert result.channel_id == "C01DAILYBRIEF"
    assert result.file_id == "F01BRIEFING"
    assert len(web_client.upload_calls) == 1
    call = web_client.upload_calls[0]
    assert call["channel"] == "C01DAILYBRIEF"
    assert call["file"] == str(pdf_file)
    assert call["filename"] == "daily-2026-12-30.pdf"
    assert call["title"] == "Daily Briefing 2026-12-30"
    assert call["initial_comment"] == "Printer fallback PDF attached."


# @happy
def test_given_webhook_only_config_when_send_alert_called_then_posts_text_without_bot_api(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _fail_web_client(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("WebClient should never be instantiated in webhook mode")

    monkeypatch.setattr("briefing.notify.slack.WebClient", _fail_web_client)

    cfg = SlackConfig(
        enabled=True,
        webhook_url="https://hooks.slack.com/services/T000/B000/SECRETTOKEN",
    )
    webhook_client = _FakeWebhookClient()
    notifier = SlackNotifier(cfg, webhook_client=webhook_client)

    result = notifier.send_alert(
        "Morning Summary",
        "Edition 2026-12-30 ready",
        severity="success",
    )

    assert result.sent is True
    assert result.mode == "webhook"
    assert len(webhook_client.send_calls) == 1
    sent_payload = webhook_client.send_calls[0]
    assert "Morning Summary" in sent_payload["text"]
    assert "Edition 2026-12-30 ready" in sent_payload["text"]


# @happy
def test_given_webhook_only_config_when_upload_file_with_fallback_url_called_then_posts_link_via_webhook(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _fail_web_client(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("WebClient should never be instantiated in webhook mode")

    monkeypatch.setattr("briefing.notify.slack.WebClient", _fail_web_client)

    pdf_file = tmp_path / "daily-2026-12-30.pdf"
    pdf_file.write_bytes(b"%PDF-1.4")

    cfg = SlackConfig(
        enabled=True,
        webhook_url="https://hooks.slack.com/services/T000/B000/SECRETTOKEN",
    )
    webhook_client = _FakeWebhookClient()
    notifier = SlackNotifier(cfg, webhook_client=webhook_client)

    result = notifier.upload_file(
        pdf_file,
        title="2026-12-30 Edition",
        initial_comment="Printer unavailable",
        fallback_url="https://briefing.example.com/editions/2026-12-30",
    )

    assert result.sent is True
    assert result.mode == "webhook"
    assert len(webhook_client.send_calls) == 1
    sent_text = webhook_client.send_calls[0]["text"]
    assert "2026-12-30 Edition" in sent_text
    assert "https://briefing.example.com/editions/2026-12-30" in sent_text
    assert "Printer unavailable" in sent_text


# @offline @empty
def test_given_disabled_slack_config_when_send_alert_or_upload_file_called_then_no_ops_without_clients(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _fail_client(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("No Slack client should be instantiated when disabled")

    monkeypatch.setattr("briefing.notify.slack.WebClient", _fail_client)
    monkeypatch.setattr("briefing.notify.slack.WebhookClient", _fail_client)

    cfg = SlackConfig(enabled=False)
    notifier = SlackNotifier(cfg)

    alert_res = notifier.send_alert("Ignored", "Should no-op")
    upload_res = notifier.upload_file(tmp_path / "nonexistent.pdf")

    assert alert_res.sent is False
    assert alert_res.mode == "disabled"
    assert upload_res.sent is False
    assert upload_res.mode == "disabled"


# @empty
def test_given_empty_details_and_no_link_when_send_alert_called_then_omits_optional_blocks() -> (
    None
):
    cfg = SlackConfig(enabled=True, bot_token="xoxb-test", channel_id="C123")
    web_client = _FakeWebClient()
    notifier = SlackNotifier(cfg, web_client=web_client)

    notifier.send_alert("Pipeline OK", "Completed in 12s", severity="info", details={})

    blocks = web_client.post_calls[0]["blocks"]
    assert len(blocks) == 2
    assert blocks[0]["type"] == "header"
    assert blocks[1]["type"] == "section"
    assert "fields" not in blocks[1]


# @empty
def test_given_webhook_only_config_when_upload_file_without_fallback_called_then_returns_not_sent_cleanly(
    tmp_path: Path,
) -> None:
    cfg = SlackConfig(
        enabled=True,
        webhook_url="https://hooks.slack.com/services/T000/B000/SECRETTOKEN",
    )
    webhook_client = _FakeWebhookClient()
    notifier = SlackNotifier(cfg, webhook_client=webhook_client)

    result = notifier.upload_file(tmp_path / "edition.pdf")
    assert result.sent is False
    assert result.mode == "webhook"
    assert len(webhook_client.send_calls) == 0


# @boundary
def test_given_oversized_title_message_and_many_details_when_send_alert_called_then_truncates_to_block_kit_limits() -> (
    None
):
    cfg = SlackConfig(enabled=True, bot_token="xoxb-test", channel_id="C123")
    web_client = _FakeWebClient()
    notifier = SlackNotifier(cfg, web_client=web_client)

    long_title = "T" * 250
    long_message = "M" * 4500
    many_details = {f"key_{i}": f"val_{i}" for i in range(15)}

    notifier.send_alert(
        long_title,
        long_message,
        severity="warning",
        details=many_details,
    )

    blocks = web_client.post_calls[0]["blocks"]
    header_text = blocks[0]["text"]["text"]
    section_text = blocks[1]["text"]["text"]
    assert len(header_text) <= 150
    assert header_text.endswith("...")
    assert len(section_text) <= 3000
    assert section_text.endswith("...")
    fields_blocks = [b for b in blocks if b.get("type") == "section" and "fields" in b]
    assert len(fields_blocks) == 1
    assert len(fields_blocks[0]["fields"]) == 10


# @boundary
def test_given_str_file_path_without_title_when_upload_file_called_then_defaults_title_to_filename(
    tmp_path: Path,
) -> None:
    pdf_file = tmp_path / "briefing.pdf"
    pdf_file.write_bytes(b"%PDF-1.4")

    cfg = SlackConfig(enabled=True, bot_token="xoxb-test", channel_id="C123")
    web_client = _FakeWebClient()
    notifier = SlackNotifier(cfg, web_client=web_client)

    notifier.upload_file(str(pdf_file))

    call = web_client.upload_calls[0]
    assert call["filename"] == "briefing.pdf"
    assert call["title"] == "briefing.pdf"
    assert "initial_comment" not in call


# @error
@pytest.mark.parametrize(
    ("title", "message"),
    [
        ("", "valid message"),
        ("   ", "valid message"),
        ("valid title", ""),
        ("valid title", "  \n\t "),
    ],
)
def test_given_empty_or_whitespace_title_or_message_when_send_alert_called_then_raises_notification_error(
    title: str, message: str
) -> None:
    cfg = SlackConfig(enabled=True, bot_token="xoxb-test", channel_id="C123")
    notifier = SlackNotifier(cfg, web_client=_FakeWebClient())

    with pytest.raises(NotificationError):
        notifier.send_alert(title, message)


# @error
def test_given_missing_or_directory_file_path_when_upload_file_called_then_raises_notification_error(
    tmp_path: Path,
) -> None:
    cfg = SlackConfig(enabled=True, bot_token="xoxb-test", channel_id="C123")
    notifier = SlackNotifier(cfg, web_client=_FakeWebClient())

    with pytest.raises(NotificationError, match="does not exist"):
        notifier.upload_file(tmp_path / "missing.pdf")

    with pytest.raises(NotificationError, match="regular file"):
        notifier.upload_file(tmp_path)


# @error
def test_given_slack_api_or_webhook_failure_when_delivering_then_raises_notification_error_without_leaking_secrets(
    tmp_path: Path,
) -> None:
    bot_secret = "xoxb-super-secret-value-12345"
    cfg_bot = SlackConfig(enabled=True, bot_token=bot_secret, channel_id="C123")
    api_error = SlackApiError(
        message="channel_not_found",
        response={"ok": False, "error": "channel_not_found"},
    )
    bot_notifier = SlackNotifier(
        cfg_bot, web_client=_FakeWebClient(fail_with=api_error)
    )

    with pytest.raises(NotificationError, match="channel_not_found") as exc_info:
        bot_notifier.send_alert("Alert", "Failure")
    assert bot_secret not in str(exc_info.value)

    pdf_file = tmp_path / "daily.pdf"
    pdf_file.write_bytes(b"%PDF")
    with pytest.raises(NotificationError, match="channel_not_found"):
        bot_notifier.upload_file(pdf_file)

    webhook_secret = "https://hooks.slack.com/services/T000/B000/VERYSECRET999"
    cfg_hook = SlackConfig(enabled=True, webhook_url=webhook_secret)
    hook_notifier = SlackNotifier(
        cfg_hook,
        webhook_client=_FakeWebhookClient(status_code=500, body="invalid_payload"),
    )

    with pytest.raises(NotificationError, match="500") as hook_exc:
        hook_notifier.send_alert("Alert", "Failure")
    assert "VERYSECRET999" not in str(hook_exc.value)


# @error
def test_given_enabled_config_missing_credentials_when_delivering_then_raises_notification_error() -> (
    None
):
    unconfigured = SlackConfig.model_construct(
        enabled=True,
        bot_token=None,
        channel_id=None,
        webhook_url=None,
    )
    notifier = SlackNotifier(unconfigured)

    with pytest.raises(NotificationError, match="credentials"):
        notifier.send_alert("Alert", "Missing creds")


# @happy @offline
def test_given_default_clients_when_bot_or_webhook_delivers_then_clients_lazy_initialized_and_cached(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    created_web: list[tuple[str | None, _FakeWebClient]] = []
    created_hook: list[tuple[str, _FakeWebhookClient]] = []

    def _make_web(*, token: str | None = None, **kwargs: Any) -> _FakeWebClient:
        client = _FakeWebClient()
        created_web.append((token, client))
        return client

    def _make_hook(*, url: str, **kwargs: Any) -> _FakeWebhookClient:
        client = _FakeWebhookClient()
        created_hook.append((url, client))
        return client

    monkeypatch.setattr("briefing.notify.slack.WebClient", _make_web)
    monkeypatch.setattr("briefing.notify.slack.WebhookClient", _make_hook)

    bot_notifier = SlackNotifier(
        SlackConfig(enabled=True, bot_token="xoxb-lazy", channel_id="C99")
    )
    bot_notifier.send_alert("First", "One")
    bot_notifier.send_alert("Second", "Two")
    assert len(created_web) == 1
    assert created_web[0][0] == "xoxb-lazy"
    assert len(created_web[0][1].post_calls) == 2

    hook_notifier = SlackNotifier(
        SlackConfig(
            enabled=True,
            webhook_url="https://hooks.slack.com/services/T1/B1/LAZY",
        )
    )
    hook_notifier.send_alert("Hook", "Message")
    assert len(created_hook) == 1
    assert created_hook[0][0] == "https://hooks.slack.com/services/T1/B1/LAZY"


# @error
def test_given_ok_false_responses_and_empty_file_path_when_delivering_then_raises_notification_error(
    tmp_path: Path,
) -> None:
    cfg = SlackConfig(enabled=True, bot_token="xoxb-test", channel_id="C123")
    web_client = _FakeWebClient()
    web_client.post_response = {"ok": False, "error": "not_in_channel"}
    web_client.upload_response = {"ok": False, "error": "file_too_large"}
    notifier = SlackNotifier(cfg, web_client=web_client)

    with pytest.raises(NotificationError, match="not_in_channel"):
        notifier.send_alert("Alert", "Body")

    pdf_file = tmp_path / "edition.pdf"
    pdf_file.write_bytes(b"%PDF")
    with pytest.raises(NotificationError, match="file_too_large"):
        notifier.upload_file(pdf_file)

    with pytest.raises(NotificationError, match="must not be empty"):
        notifier.upload_file("   ")


# @error @boundary
def test_given_webhook_transport_exception_and_files_list_response_when_delivering_then_redacts_and_extracts_id(
    tmp_path: Path,
) -> None:
    webhook_url = "https://hooks.slack.com/services/T1/B1/TOPSECRET"
    hook_notifier = SlackNotifier(
        SlackConfig(enabled=True, webhook_url=webhook_url),
        webhook_client=_FakeWebhookClient(
            fail_with=OSError(f"connection reset for {webhook_url}")
        ),
    )
    with pytest.raises(NotificationError, match="REDACTED_WEBHOOK") as exc_info:
        hook_notifier.send_alert("Alert", "Body")
    assert "TOPSECRET" not in str(exc_info.value)

    pdf_file = tmp_path / "edition.pdf"
    pdf_file.write_bytes(b"%PDF")
    web_client = _FakeWebClient()
    web_client.upload_response = {"ok": True, "files": [{"id": "F99LIST"}]}
    bot_notifier = SlackNotifier(
        SlackConfig(enabled=True, bot_token="xoxb-test", channel_id="C123"),
        web_client=web_client,
    )
    res = bot_notifier.upload_file(pdf_file)
    assert res.file_id == "F99LIST"
