import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

from briefing import (
    BriefingItemRecord,
    BriefingRecord,
    InMemoryBriefingStore,
    PipelineRunRecord,
    RawItem,
    StoryCluster,
    create_store,
    load_config,
)


def test_scaffold_end_to_end_config_store_and_cli(tmp_path: Path) -> None:
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    (config_dir / "interest_profile.yaml").write_text(
        """
version: 1
preferred_depth: technical
topic_boosts:
  evals: 1.5
mute_keywords:
  - fundraising
editorial_guidelines:
  - Emphasize reproducible engineering details.
""".lstrip(),
        encoding="utf-8",
    )

    data_dir = tmp_path / "data"
    env_file = tmp_path / ".env"
    env_file.write_text(
        f"""
BRIEFING_DATA_DIR={data_dir}
BRIEFING_STORAGE_BACKEND=memory
BRIEFING_GCP_PROJECT=demo-gcp-project
BRIEFING_SLACK_ENABLED=true
SLACK_BOT_TOKEN=xoxb-test-token
SLACK_CHANNEL_ID=C123456
""".lstrip(),
        encoding="utf-8",
    )

    cfg = load_config(config_dir=config_dir, env_file=env_file, environ={})
    assert cfg.storage.backend == "memory"
    assert cfg.storage.gcp_project == "demo-gcp-project"
    assert cfg.slack.enabled is True
    assert cfg.interest_profile.topic_boosts["evals"] == 1.5

    store = create_store(cfg.storage)
    assert isinstance(store, InMemoryBriefingStore)
    assert store.initialize() == 1

    now = datetime(2026, 12, 13, 5, 45, tzinfo=UTC)
    store.upsert_raw_item(
        RawItem(
            id="raw-int-1",
            source="hacker_news",
            canonical_url="https://example.com/post",
            title="Deterministic Agent Evals",
            published_at=now,
        )
    )
    store.upsert_story_cluster(
        StoryCluster(
            id="cl-int-1",
            canonical_title="Deterministic Agent Evals",
            primary_url="https://example.com/post",
            item_ids=["raw-int-1"],
            created_at=now,
        )
    )
    briefing = BriefingRecord(
        edition_date="2026-12-13",
        title="Daily Briefing",
        created_at=now,
    )
    store.upsert_briefing(briefing)
    store.upsert_briefing_item(
        BriefingItemRecord(
            id="bi-int-1",
            briefing_id=briefing.id,
            cluster_id="cl-int-1",
            section="radar",
            position=1,
            title="Deterministic Agent Evals",
            primary_url="https://example.com/post",
        )
    )
    store.record_pipeline_run(
        PipelineRunRecord(
            id="run-int-1",
            edition_date="2026-12-13",
            stage="scaffold_test",
            status="succeeded",
            started_at=now,
        )
    )

    # Idempotent re-init preserves all records
    assert store.initialize() == 1
    assert store.get_briefing_by_date("2026-12-13") is not None
    assert len(store.list_briefing_items(briefing.id)) == 1
    assert len(store.list_pipeline_runs()) == 1

    proc = subprocess.run(
        [sys.executable, "-m", "briefing", "--help"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0
    assert "check-config" in proc.stdout
