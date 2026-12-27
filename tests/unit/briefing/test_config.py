from pathlib import Path

import pytest

from briefing.config import ConfigValidationError, load_config


def test_load_config_defaults() -> None:
    cfg = load_config(env_file=Path("nonexistent.env"), environ={})

    assert len(cfg.domains) == 4
    domain_ids = {d.id for d in cfg.domains}
    assert {
        "agentic_ai",
        "practical_swe",
        "data_science",
        "ml_theory",
    } == domain_ids

    assert "stat.ML" in cfg.sources.arxiv.categories
    assert "cs.DB" in cfg.sources.arxiv.categories
    assert cfg.sources.arxiv.require_code_link is False
    assert len(cfg.sources.rss.feeds) >= 10
    assert cfg.sources.hacker_news.top_comments_limit == 5
    assert "duckdb/duckdb" in cfg.sources.github.watched_repos

    assert cfg.interest_profile.version == 1
    assert cfg.interest_profile.preferred_depth == "technical"

    assert cfg.storage.backend == "firestore"
    assert cfg.storage.firestore_database == "(default)"
    assert cfg.storage.collection_prefix == ""

    assert cfg.llm.fast_model == "gemini/gemini-2.5-flash"
    assert cfg.llm.frontier_model == "gemini/gemini-2.5-pro"
    assert cfg.tts.provider == "gemini"
    assert cfg.schedule.start_time == "05:45"
    assert cfg.schedule.ready_by == "06:30"
    assert cfg.schedule.monday_lookback_hours == 72
    assert cfg.printer.backend == "cups"
    assert cfg.printer.paper_size == "A4"
    assert cfg.printer.duplex is True
    assert cfg.printer.grayscale is True
    assert cfg.slack.enabled is False
    assert cfg.feedback.base_url == "http://localhost:5000"


def test_load_config_partial_yaml_override(tmp_path: Path) -> None:
    config_dir = tmp_path / "cfg"
    config_dir.mkdir()
    (config_dir / "interest_profile.yaml").write_text(
        """
version: 2
preferred_depth: deep_research
topic_boosts:
  mechanistic_interpretability: 1.8
mute_keywords:
  - series a
editorial_guidelines:
  - Prefer proofs and ablation tables.
""".lstrip(),
        encoding="utf-8",
    )

    cfg = load_config(
        config_dir=config_dir, env_file=tmp_path / "missing.env", environ={}
    )

    assert cfg.interest_profile.version == 2
    assert cfg.interest_profile.preferred_depth == "deep_research"
    assert cfg.interest_profile.topic_boosts["mechanistic_interpretability"] == 1.8
    assert cfg.interest_profile.mute_keywords == ["series a"]
    # Defaults remain intact for files not overridden
    assert len(cfg.domains) == 4
    assert len(cfg.sources.arxiv.categories) >= 5


def test_load_config_deep_merges_partial_sources_yaml(tmp_path: Path) -> None:
    config_dir = tmp_path / "cfg"
    config_dir.mkdir()
    (config_dir / "sources.yaml").write_text(
        """
hacker_news:
  min_score: 120
""".lstrip(),
        encoding="utf-8",
    )

    cfg = load_config(
        config_dir=config_dir, env_file=tmp_path / "missing.env", environ={}
    )

    assert cfg.sources.hacker_news.min_score == 120
    assert cfg.sources.hacker_news.top_comments_limit == 5
    assert "stat.ML" in cfg.sources.arxiv.categories
    assert len(cfg.sources.rss.feeds) >= 10
    assert "duckdb/duckdb" in cfg.sources.github.watched_repos


def test_load_config_env_and_dotenv_precedence(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    data_dir = tmp_path / "briefing_data"
    env_file.write_text(
        f"""
BRIEFING_DATA_DIR={data_dir}
BRIEFING_STORAGE_BACKEND=memory
BRIEFING_GCP_PROJECT=dotenv-gcp-project
BRIEFING_FIRESTORE_DATABASE=dotenv-db
BRIEFING_FIRESTORE_PREFIX=dev_
BRIEFING_FAST_MODEL=gemini/gemini-2.5-flash-lite
BRIEFING_GCS_BUCKET=dotenv-bucket
BRIEFING_SLACK_ENABLED=true
SLACK_BOT_TOKEN=xoxb-dotenv
SLACK_CHANNEL_ID=C01DOTENV
""".lstrip(),
        encoding="utf-8",
    )

    environ = {
        "BRIEFING_GCP_PROJECT": "env-gcp-project",
        "BRIEFING_GCS_BUCKET": "env-override-bucket",
        "SLACK_CHANNEL_ID": "C02ENV",
        "BRIEFING_FEEDBACK_BASE_URL": "https://briefing-app.web.app",
    }

    cfg = load_config(env_file=env_file, environ=environ)

    assert cfg.storage.data_dir == data_dir
    assert cfg.storage.editions_dir == data_dir / "editions"
    assert cfg.storage.backend == "memory"
    assert cfg.storage.gcp_project == "env-gcp-project"
    assert cfg.storage.firestore_database == "dotenv-db"
    assert cfg.storage.collection_prefix == "dev_"
    assert cfg.llm.fast_model == "gemini/gemini-2.5-flash-lite"
    assert cfg.storage.gcs_bucket == "env-override-bucket"
    assert cfg.slack.enabled is True
    assert cfg.slack.bot_token == "xoxb-dotenv"
    assert cfg.slack.channel_id == "C02ENV"
    assert cfg.feedback.base_url == "https://briefing-app.web.app"


def test_load_config_google_cloud_project_fallback(tmp_path: Path) -> None:
    cfg = load_config(
        env_file=tmp_path / "none.env",
        environ={"GOOGLE_CLOUD_PROJECT": "fallback-gcp-proj"},
    )
    assert cfg.storage.gcp_project == "fallback-gcp-proj"


def test_load_config_malformed_yaml_raises(tmp_path: Path) -> None:
    config_dir = tmp_path / "cfg"
    config_dir.mkdir()
    (config_dir / "domains.yaml").write_text("domains: [unclosed", encoding="utf-8")

    with pytest.raises(ConfigValidationError, match="domains.yaml"):
        load_config(config_dir=config_dir, env_file=tmp_path / "none.env", environ={})


def test_load_config_duplicate_domain_id_raises(tmp_path: Path) -> None:
    config_dir = tmp_path / "cfg"
    config_dir.mkdir()
    (config_dir / "domains.yaml").write_text(
        """
domains:
  - id: dup
    name: First
    description: First track
    weight: 1.0
  - id: dup
    name: Second
    description: Second track
    weight: 1.0
""".lstrip(),
        encoding="utf-8",
    )

    with pytest.raises(ConfigValidationError, match="dup"):
        load_config(config_dir=config_dir, env_file=tmp_path / "none.env", environ={})


@pytest.mark.parametrize(
    ("env_overrides", "match"),
    [
        ({"BRIEFING_STORAGE_BACKEND": "sqlite"}, "backend"),
        ({"BRIEFING_START_TIME": "25:99"}, "start_time"),
        ({"BRIEFING_READY_BY": "6:30"}, "ready_by"),
        ({"BRIEFING_LOOKBACK_HOURS": "0"}, "lookback_hours"),
        ({"BRIEFING_SLACK_ENABLED": "true"}, "slack"),
        (
            {"BRIEFING_SLACK_ENABLED": "true", "SLACK_BOT_TOKEN": "xoxb-only"},
            "channel_id",
        ),
    ],
)
def test_load_config_validation_errors(
    tmp_path: Path, env_overrides: dict[str, str], match: str
) -> None:
    with pytest.raises(ConfigValidationError, match=match):
        load_config(env_file=tmp_path / "none.env", environ=env_overrides)
