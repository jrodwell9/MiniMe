import os
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Literal

import yaml
from dotenv import dotenv_values
from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator

from .models import DomainTrack, InterestProfile, SourcesConfig

_DEFAULTS_DIR = Path(__file__).resolve().parent / "defaults"
_TIME_RE = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$")


class ConfigValidationError(ValueError):
    """Raised when briefing configuration files or env overrides fail validation."""


class LLMConfig(BaseModel):
    """DSPy model-routing configuration."""

    fast_model: str = "gemini/gemini-2.5-flash"
    frontier_model: str = "gemini/gemini-2.5-pro"
    api_key: str | None = None
    max_retries: int = Field(default=3, ge=0)


class TTSConfig(BaseModel):
    """Multi-speaker TTS configuration."""

    provider: str = "gemini"
    host_a_voice: str = "Kore"
    host_b_voice: str = "Puck"
    target_minutes: int = Field(default=11, gt=0)


class StorageConfig(BaseModel):
    """Cloud Firestore, local artifact directories, and GCS podcast bucket settings."""

    data_dir: Path = Path("data/briefing")
    editions_dir: Path = Path("data/briefing/editions")
    backend: Literal["firestore", "memory"] = "firestore"
    gcp_project: str | None = None
    firestore_database: str = "(default)"
    collection_prefix: str = ""
    gcs_bucket: str | None = None
    gcs_private_prefix: str | None = None


class PrinterConfig(BaseModel):
    """CUPS/IPP network printer configuration."""

    backend: Literal["cups", "noop"] = "cups"
    printer_name: str | None = None
    paper_size: Literal["A4", "Letter"] = "A4"
    duplex: bool = True
    grayscale: bool = True
    max_retries: int = Field(default=3, ge=0)


class ScheduleConfig(BaseModel):
    """Morning schedule and lookback window settings."""

    start_time: str = "05:45"
    ready_by: str = "06:30"
    timezone: str = "local"
    weekdays_only: bool = True
    sunday_weekly_enabled: bool = False
    lookback_hours: int = Field(default=36, gt=0)
    monday_lookback_hours: int = Field(default=72, gt=0)

    @field_validator("start_time", "ready_by")
    @classmethod
    def _validate_hhmm(cls, value: str) -> str:
        if not _TIME_RE.match(value):
            raise ValueError(f"Expected HH:MM 24-hour time, got {value!r}")
        return value


class SlackConfig(BaseModel):
    """Slack alerting and fallback PDF upload settings."""

    enabled: bool = False
    bot_token: str | None = None
    channel_id: str | None = None
    webhook_url: str | None = None

    @model_validator(mode="after")
    def _validate_credentials_when_enabled(self) -> SlackConfig:
        if not self.enabled:
            return self
        has_bot = bool(self.bot_token) and bool(self.channel_id)
        has_webhook = bool(self.webhook_url)
        if not (has_bot or has_webhook):
            if self.bot_token and not self.channel_id:
                raise ValueError(
                    "slack.channel_id is required when slack.bot_token is set"
                )
            raise ValueError(
                "slack requires either (bot_token and channel_id) or webhook_url when enabled"
            )
        return self


class FeedbackConfig(BaseModel):
    """Firebase Hosting mobile feedback web app configuration."""

    base_url: str = "http://localhost:5000"


class BriefingConfig(BaseModel):
    """Root validated configuration for the Daily Briefing package."""

    domains: list[DomainTrack] = Field(min_length=1)
    sources: SourcesConfig
    interest_profile: InterestProfile
    llm: LLMConfig = Field(default_factory=LLMConfig)
    tts: TTSConfig = Field(default_factory=TTSConfig)
    storage: StorageConfig = Field(default_factory=StorageConfig)
    printer: PrinterConfig = Field(default_factory=PrinterConfig)
    schedule: ScheduleConfig = Field(default_factory=ScheduleConfig)
    slack: SlackConfig = Field(default_factory=SlackConfig)
    feedback: FeedbackConfig = Field(default_factory=FeedbackConfig)

    @field_validator("domains")
    @classmethod
    def _validate_unique_domain_ids(cls, value: list[DomainTrack]) -> list[DomainTrack]:
        seen: set[str] = set()
        for track in value:
            if track.id in seen:
                raise ValueError(f"Duplicate domain id: {track.id!r}")
            seen.add(track.id)
        return value


def _read_yaml_mapping(path: Path) -> dict[str, Any]:
    try:
        raw_text = path.read_text(encoding="utf-8")
        parsed = yaml.safe_load(raw_text)
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigValidationError(
            f"Failed to parse YAML file {path.name}: {exc}"
        ) from exc

    if parsed is None:
        return {}
    if not isinstance(parsed, dict):
        raise ConfigValidationError(
            f"YAML file {path.name} must contain a mapping at top level"
        )
    return dict(parsed)


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """Recursively merge override mappings onto base; lists and scalars replace cleanly."""
    merged = dict(base)
    for key, val in override.items():
        if isinstance(val, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], val)
        else:
            merged[key] = val
    return merged


def _load_yaml_section(filename: str, config_dir: Path | None) -> dict[str, Any]:
    default_path = _DEFAULTS_DIR / filename
    data = _read_yaml_mapping(default_path)
    if config_dir is not None:
        override_path = config_dir / filename
        if override_path.exists():
            override_data = _read_yaml_mapping(override_path)
            data = _deep_merge(data, override_data)
    return data


def _parse_bool(value: str) -> bool:
    normalized = value.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise ConfigValidationError(f"Invalid boolean environment value: {value!r}")


def _resolve_env(
    env_file: Path | None, environ: Mapping[str, str] | None
) -> dict[str, str]:
    merged: dict[str, str] = {}
    target_env_file = env_file if env_file is not None else Path(".env")
    if target_env_file.exists():
        try:
            loaded = dotenv_values(target_env_file)
        except OSError as exc:
            raise ConfigValidationError(
                f"Failed to read env file {target_env_file}: {exc}"
            ) from exc
        for key, val in loaded.items():
            if val is not None:
                merged[key] = val

    active_env = os.environ if environ is None else environ
    for key, val in active_env.items():
        merged[key] = val
    return merged


def _build_env_overrides(env: Mapping[str, str]) -> dict[str, Any]:
    data_dir_str = env.get("BRIEFING_DATA_DIR")
    data_dir = Path(data_dir_str) if data_dir_str else Path("data/briefing")

    editions_dir = (
        Path(env["BRIEFING_EDITIONS_DIR"])
        if env.get("BRIEFING_EDITIONS_DIR")
        else data_dir / "editions"
    )

    storage: dict[str, Any] = {
        "data_dir": data_dir,
        "editions_dir": editions_dir,
    }
    if storage_backend := env.get("BRIEFING_STORAGE_BACKEND"):
        storage["backend"] = storage_backend
    if gcp_project := env.get("BRIEFING_GCP_PROJECT") or env.get(
        "GOOGLE_CLOUD_PROJECT"
    ):
        storage["gcp_project"] = gcp_project
    if firestore_db := env.get("BRIEFING_FIRESTORE_DATABASE"):
        storage["firestore_database"] = firestore_db
    if firestore_prefix := env.get("BRIEFING_FIRESTORE_PREFIX"):
        storage["collection_prefix"] = firestore_prefix
    if gcs_bucket := env.get("BRIEFING_GCS_BUCKET"):
        storage["gcs_bucket"] = gcs_bucket
    if gcs_prefix := env.get("BRIEFING_GCS_PRIVATE_PREFIX"):
        storage["gcs_private_prefix"] = gcs_prefix

    llm: dict[str, Any] = {}
    if fast_model := env.get("BRIEFING_FAST_MODEL"):
        llm["fast_model"] = fast_model
    if frontier_model := env.get("BRIEFING_FRONTIER_MODEL"):
        llm["frontier_model"] = frontier_model
    if api_key := env.get("BRIEFING_LLM_API_KEY") or env.get("GEMINI_API_KEY"):
        llm["api_key"] = api_key

    tts: dict[str, Any] = {}
    if tts_provider := env.get("BRIEFING_TTS_PROVIDER"):
        tts["provider"] = tts_provider

    printer: dict[str, Any] = {}
    if printer_backend := env.get("BRIEFING_PRINTER_BACKEND"):
        printer["backend"] = printer_backend
    if printer_name := env.get("BRIEFING_PRINTER_NAME"):
        printer["printer_name"] = printer_name
    if paper_size := env.get("BRIEFING_PAPER_SIZE"):
        printer["paper_size"] = paper_size

    schedule: dict[str, Any] = {}
    if start_time := env.get("BRIEFING_START_TIME"):
        schedule["start_time"] = start_time
    if ready_by := env.get("BRIEFING_READY_BY"):
        schedule["ready_by"] = ready_by
    if lookback := env.get("BRIEFING_LOOKBACK_HOURS"):
        schedule["lookback_hours"] = lookback
    if monday_lookback := env.get("BRIEFING_MONDAY_LOOKBACK_HOURS"):
        schedule["monday_lookback_hours"] = monday_lookback

    slack: dict[str, Any] = {}
    if slack_enabled := env.get("BRIEFING_SLACK_ENABLED"):
        slack["enabled"] = _parse_bool(slack_enabled)
    if bot_token := env.get("SLACK_BOT_TOKEN"):
        slack["bot_token"] = bot_token
    if channel_id := env.get("SLACK_CHANNEL_ID"):
        slack["channel_id"] = channel_id
    if webhook_url := env.get("SLACK_WEBHOOK_URL"):
        slack["webhook_url"] = webhook_url

    feedback: dict[str, Any] = {}
    if base_url := env.get("BRIEFING_FEEDBACK_BASE_URL"):
        feedback["base_url"] = base_url

    return {
        "llm": llm,
        "tts": tts,
        "storage": storage,
        "printer": printer,
        "schedule": schedule,
        "slack": slack,
        "feedback": feedback,
    }


def load_config(
    config_dir: Path | None = None,
    env_file: Path | None = None,
    environ: Mapping[str, str] | None = None,
) -> BriefingConfig:
    """Load and validate BriefingConfig from YAML defaults, overrides, .env, and env vars."""
    env = _resolve_env(env_file=env_file, environ=environ)
    effective_config_dir = config_dir
    if effective_config_dir is None and env.get("BRIEFING_CONFIG_DIR"):
        effective_config_dir = Path(env["BRIEFING_CONFIG_DIR"])

    domains_raw = _load_yaml_section("domains.yaml", effective_config_dir)
    sources_raw = _load_yaml_section("sources.yaml", effective_config_dir)
    interest_raw = _load_yaml_section("interest_profile.yaml", effective_config_dir)

    payload: dict[str, Any] = {
        "domains": domains_raw.get("domains", []),
        "sources": sources_raw,
        "interest_profile": interest_raw,
        **_build_env_overrides(env),
    }

    try:
        return BriefingConfig.model_validate(payload)
    except ValidationError as exc:
        raise ConfigValidationError(f"Invalid briefing configuration: {exc}") from exc
