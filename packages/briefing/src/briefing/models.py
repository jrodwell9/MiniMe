from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

PipelineStatus = Literal["running", "succeeded", "partial_failure", "failed"]


def _ensure_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _utc_now() -> datetime:
    return datetime.now(UTC)


class DomainTrack(BaseModel):
    """Domain focus track with positive ranking weight."""

    id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    description: str = ""
    weight: float = Field(default=1.0, gt=0.0)
    keywords: list[str] = Field(default_factory=list)


class ArxivSourceConfig(BaseModel):
    """Configuration for arXiv ingestion."""

    enabled: bool = True
    categories: list[str] = Field(default_factory=list)
    queries: list[str] = Field(default_factory=list)
    require_code_link: bool = False
    max_results_per_category: int = Field(default=50, gt=0)


class RssFeedConfig(BaseModel):
    """Single RSS/Atom feed subscription."""

    name: str = Field(min_length=1)
    url: str = Field(min_length=1)
    category: str = "engineering"
    weight: float = Field(default=1.0, gt=0.0)


class RssSourceConfig(BaseModel):
    """Configuration for curated RSS/Atom feeds."""

    enabled: bool = True
    timeout_seconds: float = Field(default=15.0, gt=0.0)
    feeds: list[RssFeedConfig] = Field(default_factory=list)


class HackerNewsSourceConfig(BaseModel):
    """Configuration for Hacker News ingestion."""

    enabled: bool = True
    min_score: int = Field(default=50, ge=0)
    min_comments: int = Field(default=10, ge=0)
    top_comments_limit: int = Field(default=5, ge=0)
    max_stories: int = Field(default=60, gt=0)


class GitHubSourceConfig(BaseModel):
    """Configuration for GitHub Trending and watched releases."""

    enabled: bool = True
    trending_languages: list[str] = Field(default_factory=list)
    trending_topics: list[str] = Field(default_factory=list)
    watched_repos: list[str] = Field(default_factory=list)


class SourcesConfig(BaseModel):
    """Aggregated source connector configuration."""

    arxiv: ArxivSourceConfig
    rss: RssSourceConfig
    hacker_news: HackerNewsSourceConfig
    github: GitHubSourceConfig


class InterestProfile(BaseModel):
    """Cold-start and consolidated user preference profile."""

    version: int = Field(default=1, ge=1)
    preferred_depth: Literal["executive", "technical", "deep_research"] = "technical"
    topic_boosts: dict[str, float] = Field(default_factory=dict)
    source_boosts: dict[str, float] = Field(default_factory=dict)
    mute_keywords: list[str] = Field(default_factory=list)
    editorial_guidelines: list[str] = Field(default_factory=list)


class RawItem(BaseModel):
    """Normalized item emitted by a source connector."""

    id: str = Field(min_length=1)
    source: str = Field(min_length=1)
    canonical_url: str = Field(min_length=1)
    title: str = Field(min_length=1)
    summary: str = ""
    authors: list[str] = Field(default_factory=list)
    published_at: datetime
    fetched_at: datetime = Field(default_factory=_utc_now)
    engagement: dict[str, Any] = Field(default_factory=dict)
    tags: list[str] = Field(default_factory=list)
    raw_payload: dict[str, Any] = Field(default_factory=dict)

    @field_validator("published_at", "fetched_at", mode="after")
    @classmethod
    def _normalize_utc(cls, value: datetime) -> datetime:
        return _ensure_utc(value)


class StoryCluster(BaseModel):
    """Cross-source deduplicated cluster with promoted primary URL."""

    id: str = Field(min_length=1)
    canonical_title: str = Field(min_length=1)
    primary_url: str = Field(min_length=1)
    item_ids: list[str] = Field(min_length=1)
    source_urls: list[str] = Field(default_factory=list)
    domains: list[str] = Field(default_factory=list)
    hn_comments: list[dict[str, Any]] = Field(default_factory=list)
    aggregate_score: float = 0.0
    created_at: datetime = Field(default_factory=_utc_now)

    @field_validator("created_at", mode="after")
    @classmethod
    def _normalize_utc(cls, value: datetime) -> datetime:
        return _ensure_utc(value)


def make_briefing_id(
    edition_date: str, edition_type: Literal["daily", "weekly"] = "daily"
) -> str:
    """Build the deterministic Firestore document ID for a briefing edition."""
    return f"{edition_type}:{edition_date}"


class BriefingRecord(BaseModel):
    """Persisted daily or weekly synthesized briefing edition."""

    id: str = ""
    edition_date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    title: str = Field(min_length=1)
    edition_type: Literal["daily", "weekly"] = "daily"
    word_count: int = Field(default=0, ge=0)
    markdown_path: str | None = None
    html_path: str | None = None
    pdf_path: str | None = None
    audio_path: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=_utc_now)

    @field_validator("created_at", mode="after")
    @classmethod
    def _normalize_utc(cls, value: datetime) -> datetime:
        return _ensure_utc(value)

    @model_validator(mode="after")
    def _enforce_canonical_id(self) -> BriefingRecord:
        canonical = make_briefing_id(self.edition_date, self.edition_type)
        if not self.id:
            self.id = canonical
        elif self.id != canonical:
            raise ValueError(
                f"BriefingRecord.id must match canonical {canonical!r}, got {self.id!r}"
            )
        return self


class BriefingItemRecord(BaseModel):
    """Individual item rendered inside a BriefingRecord."""

    id: str = Field(min_length=1)
    briefing_id: str = Field(min_length=1)
    cluster_id: str | None = None
    section: Literal["radar", "deep_dive", "quick_hit", "release_paper"]
    position: int = Field(ge=1)
    title: str = Field(min_length=1)
    primary_url: str = Field(min_length=1)
    summary: str = ""
    is_exploration: bool = False
    metadata: dict[str, Any] = Field(default_factory=dict)


class PipelineRunRecord(BaseModel):
    """Audit and telemetry log for a pipeline execution stage."""

    id: str = Field(min_length=1)
    edition_date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    stage: str = Field(min_length=1)
    status: PipelineStatus
    started_at: datetime = Field(default_factory=_utc_now)
    finished_at: datetime | None = None
    token_usage: dict[str, int] = Field(default_factory=dict)
    estimated_cost_usd: float = Field(default=0.0, ge=0.0)
    error_message: str | None = None
    details: dict[str, Any] = Field(default_factory=dict)

    @field_validator("started_at", mode="after")
    @classmethod
    def _normalize_started_utc(cls, value: datetime) -> datetime:
        return _ensure_utc(value)

    @field_validator("finished_at", mode="after")
    @classmethod
    def _normalize_finished_utc(cls, value: datetime | None) -> datetime | None:
        return _ensure_utc(value) if value is not None else None
