import subprocess
from pathlib import Path
from typing import Any

import pytest

from wikiskill.curator import (
    CuratorSandboxTools,
    WikiSkillCuratorAgent,
)
from wikiskill.sync import GitHubSyncManager


@pytest.fixture
def sandbox_env(tmp_path: Path) -> tuple[Path, Path]:
    project_dir = tmp_path / "workspace"
    project_dir.mkdir()
    (project_dir / "CLAUDE.md").write_text(
        "# Project Guide\nFollow TDD.", encoding="utf-8"
    )
    (project_dir / "AGENTS.md").write_text("@CLAUDE.md\n", encoding="utf-8")
    (project_dir / "src").mkdir()
    (project_dir / "src" / "app.py").write_text(
        "print('prod code')\n", encoding="utf-8"
    )

    hub_dir = tmp_path / "hub"
    sync_mgr = GitHubSyncManager(
        hub_dir=hub_dir, remote_url="https://github.com/test/skills-hub.git"
    )
    sync_mgr.init_hub()

    # Seed merged skills on hub main
    for skill_name, grp, initial_pat in [
        ("file-editing", "global", "edit-string-mismatch-loop"),
        ("cli-tool-execution", "python", "unprefixed-python-runner-loop"),
        ("dependency-management", "python", "missing-dependency-import-loop"),
    ]:
        merged_skill = hub_dir / "global" / "skills" / skill_name
        merged_skill.mkdir(parents=True, exist_ok=True)
        (merged_skill / "SKILL.md").write_text(
            f"---\nname: {skill_name}\ngroup: {grp}\ndescription: {skill_name} rules\nstatus: active\npatterns_addressed:\n  - {initial_pat}\n---\n\n# Operational Rules\n\n## Rules\n- Initial rule for {skill_name}.\n",
            encoding="utf-8",
        )
        (merged_skill / "PURPOSE.md").write_text(
            f"# Purpose {skill_name}\n", encoding="utf-8"
        )

    sync_mgr._run_git(["add", "."])
    sync_mgr._run_git(["commit", "-m", "Seed merged skills on main"])

    # Sync hub to project so .agents/skills is initialized
    sync_mgr.sync_hub_to_project(project_dir)

    return project_dir, hub_dir


def test_curator_discards_pattern_echoes_and_reconciles_skills_on_disk(
    sandbox_env: tuple[Path, Path],
):
    project_dir, hub_dir = sandbox_env

    # Simulate failure mode where ReAct LLM echoes raw pattern names as proposals and never writes files
    def bad_react_runner(tools: CuratorSandboxTools, **kwargs: Any) -> dict[str, Any]:
        return {
            "proposals": [
                {"name": "file-not-found-access-error", "group": None},
                {"name": "cli-external-command-not-found", "group": None},
                {"name": "python-linting-type-checking-errors", "group": None},
            ],
            "deleted_skills": [],
        }

    agent = WikiSkillCuratorAgent(
        project_dir=project_dir,
        hub_dir=hub_dir,
        react_runner=bad_react_runner,
    )

    extracted_patterns = [
        {
            "name": "file-not-found-access-error",
            "content": "# File Not Found\n\n## Problem\nview_file failed with file not found.\n\n## Fix\nVerify path existence with list_dir before viewing.\n",
        },
        {
            "name": "cli-external-command-not-found",
            "content": "# CLI Command Not Found\n\n## Problem\nCommand not found error in run_command.\n\n## Fix\nCheck tool installation and PATH.\n",
        },
        {
            "name": "python-linting-type-checking-errors",
            "content": "# Python Linting Errors\n\n## Problem\nRuff reported undefined name dspy.\n\n## Fix\nAdd missing imports and sync __all__.\n",
        },
    ]

    res = agent.curate_local_session(
        session_id="test-session-123",
        extracted_patterns=extracted_patterns,
        dry_run=False,
    )

    assert res["status"] == "success"
    proposals = res["proposals"]
    assert len(proposals) > 0

    # Ensure none of the proposals are raw pattern names
    proposal_names = [p["name"] for p in proposals]
    assert "file-not-found-access-error" not in proposal_names
    assert "cli-external-command-not-found" not in proposal_names
    assert "python-linting-type-checking-errors" not in proposal_names

    # Ensure mapped skills are present
    assert "file-editing" in proposal_names
    assert "cli-tool-execution" in proposal_names
    assert "dependency-management" in proposal_names

    # Verify that skill files were ACTUALLY written to disk on .agents/skills
    file_editing_md = (
        project_dir / ".agents" / "skills" / "file-editing" / "SKILL.md"
    ).read_text(encoding="utf-8")
    assert "file-not-found-access-error" in file_editing_md
    assert "Verify path existence" in file_editing_md

    cli_md = (
        project_dir / ".agents" / "skills" / "cli-tool-execution" / "SKILL.md"
    ).read_text(encoding="utf-8")
    assert "cli-external-command-not-found" in cli_md

    dep_md = (
        project_dir / ".agents" / "skills" / "dependency-management" / "SKILL.md"
    ).read_text(encoding="utf-8")
    assert "python-linting-type-checking-errors" in dep_md


def test_curator_dry_run_reconciles_proposals_without_writing_to_disk(
    sandbox_env: tuple[Path, Path],
):
    project_dir, hub_dir = sandbox_env

    def empty_react_runner(tools: CuratorSandboxTools, **kwargs: Any) -> dict[str, Any]:
        return {"proposals": [], "deleted_skills": []}

    agent = WikiSkillCuratorAgent(
        project_dir=project_dir,
        hub_dir=hub_dir,
        react_runner=empty_react_runner,
    )

    extracted_patterns = [
        {
            "name": "file-not-found-access-error",
            "content": "# File Not Found\n\n## Problem\nview_file failed.\n\n## Fix\nUse list_dir first.\n",
        }
    ]

    before_content = (
        project_dir / ".agents" / "skills" / "file-editing" / "SKILL.md"
    ).read_text(encoding="utf-8")

    res = agent.curate_local_session(
        session_id="test-session-dry",
        extracted_patterns=extracted_patterns,
        dry_run=True,
    )

    assert res["status"] == "dry_run"
    assert any(p["name"] == "file-editing" for p in res["proposals"])

    # Disk file must NOT be modified in dry_run
    after_content = (
        project_dir / ".agents" / "skills" / "file-editing" / "SKILL.md"
    ).read_text(encoding="utf-8")
    assert before_content == after_content


def test_sync_push_creates_skill_proposals_after_curator_consolidation(
    sandbox_env: tuple[Path, Path],
    monkeypatch: pytest.MonkeyPatch,
):
    project_dir, hub_dir = sandbox_env

    # Mock gh CLI
    class FakeProc:
        def __init__(self, returncode: int, stdout: str = "", stderr: str = ""):
            self.returncode = returncode
            self.stdout = stdout
            self.stderr = stderr

    gh_pr_created = []
    real_run = subprocess.run

    def fake_subprocess_run(cmd: list[str], *args: Any, **kwargs: Any) -> Any:
        if cmd[0] == "gh":
            if cmd[1:3] == ["auth", "status"]:
                return FakeProc(0, "Logged in")
            if cmd[1:3] == ["pr", "create"]:
                pr_url = (
                    f"https://github.com/test/skills-hub/pull/{len(gh_pr_created) + 1}"
                )
                gh_pr_created.append({"cmd": cmd, "url": pr_url})
                return FakeProc(0, pr_url)
        return real_run(cmd, *args, **kwargs)

    monkeypatch.setattr("subprocess.run", fake_subprocess_run)
    monkeypatch.setattr(
        "shutil.which", lambda prog: "C:/fake/gh.exe" if prog == "gh" else None
    )

    # 1. Curator consolidates patterns into skills on disk
    agent = WikiSkillCuratorAgent(
        project_dir=project_dir,
        hub_dir=hub_dir,
        react_runner=lambda *_, **__: {"proposals": [], "deleted_skills": []},
    )

    extracted_patterns = [
        {
            "name": "file-not-found-access-error",
            "content": "# File Not Found\n\n## Problem\nview_file failed.\n\n## Fix\nVerify path existence.\n",
        }
    ]

    res = agent.curate_local_session(
        session_id="session-e2e",
        extracted_patterns=extracted_patterns,
        dry_run=False,
    )
    assert res["status"] == "success"

    # Also seed the pattern file in .agents/wiki/patterns/
    pat_file = (
        project_dir / ".agents" / "wiki" / "patterns" / "file-not-found-access-error.md"
    )
    pat_file.parent.mkdir(parents=True, exist_ok=True)
    pat_file.write_text(extracted_patterns[0]["content"], encoding="utf-8")

    # 2. Sync project to hub and push
    sync_mgr = GitHubSyncManager(hub_dir=hub_dir)
    sync_res = sync_mgr.sync_project_to_hub(project_dir)
    assert "file-editing" in sync_res["synced_skills"]
    assert "file-not-found-access-error" in sync_res["synced_patterns"]

    push_res = sync_mgr.push_patterns()
    assert push_res.get("mode") == "pr" or len(push_res.get("proposals", [])) > 0
    proposals = push_res.get("proposals", [push_res])

    # The proposal must be a SKILL proposal, NOT a fallback pattern proposal
    skill_proposals = [p for p in proposals if p.get("name") == "file-editing"]
    assert len(skill_proposals) == 1
    assert "proposal/skill-file-editing" in skill_proposals[0]["branch"]


def test_merge_patterns_into_proposals_combines_existing_and_unaddressed():
    existing_proposals = [
        {
            "action": "update",
            "name": "file-editing",
            "group": "global",
            "rules": ["Always inspect exact lines before editing."],
            "patterns_addressed": ["edit-string-mismatch-loop"],
        }
    ]
    extracted_patterns = [
        {
            "name": "edit-string-mismatch-loop",
            "content": "## Fix\n- Always inspect exact lines before editing.\n",
        },
        {
            "name": "file-not-found-access-error",
            "content": "## Fix\n- Always inspect exact lines before editing.\n- Verify path existence with list_dir first.\n",
        },
    ]

    merged = WikiSkillCuratorAgent._merge_patterns_into_proposals(
        extracted_patterns=extracted_patterns,
        existing_proposals=existing_proposals,
    )

    assert set(merged.keys()) == {"file-editing"}
    assert merged["file-editing"]["patterns_addressed"] == [
        "edit-string-mismatch-loop",
        "file-not-found-access-error",
    ]
    assert merged["file-editing"]["rules"] == [
        "Always inspect exact lines before editing.",
        "Verify path existence with list_dir first.",
    ]


def test_render_skill_markdown_creates_new_and_appends_only_new_rules():
    fresh_md = WikiSkillCuratorAgent._render_skill_markdown(
        skill_name="git-workflow",
        group="global",
        description="Git workflow rules",
        session_id="sess-1",
        patterns=["git-branch-cleanup"],
        rules=["Never force push to main."],
    )
    assert "# Operational Rules" in fresh_md
    assert "patterns_addressed:\n  - git-branch-cleanup" in fresh_md
    assert "- Never force push to main." in fresh_md

    updated_md = WikiSkillCuratorAgent._render_skill_markdown(
        skill_name="git-workflow",
        group="global",
        description="Git workflow rules",
        session_id="sess-2",
        patterns=["git-branch-cleanup", "git-commit-discipline"],
        rules=["Never force push to main.", "Stage intended files only."],
        existing_content=fresh_md,
    )
    assert updated_md.count("Never force push to main.") == 1
    assert "### Additional Guidelines" in updated_md
    assert "- Stage intended files only." in updated_md
    assert "  - git-commit-discipline" in updated_md


def test_reconcile_creates_new_skill_files_when_missing_on_disk(
    sandbox_env: tuple[Path, Path],
):
    project_dir, hub_dir = sandbox_env
    agent = WikiSkillCuratorAgent(
        project_dir=project_dir,
        hub_dir=hub_dir,
        react_runner=lambda *_, **__: {"proposals": [], "deleted_skills": []},
    )

    res = agent.curate_local_session(
        session_id="session-new-skill",
        extracted_patterns=[
            {
                "name": "git-branch-cleanup",
                "content": "## Fix\n- Switch back to main after pushing.\n",
            }
        ],
        dry_run=False,
    )

    assert res["status"] == "success"
    git_skill_md = (
        project_dir / ".agents" / "skills" / "git-workflow" / "SKILL.md"
    ).read_text(encoding="utf-8")
    git_purpose_md = (
        project_dir / ".agents" / "skills" / "git-workflow" / "PURPOSE.md"
    ).read_text(encoding="utf-8")
    assert "git-branch-cleanup" in git_skill_md
    assert "Switch back to main after pushing." in git_skill_md
    assert "Origin Session: session-new-skill" in git_purpose_md
    assert "- `git-branch-cleanup`" in git_purpose_md


def test_static_skill_and_purpose_templates_exist_and_are_loaded():
    from importlib import resources

    templates_pkg = resources.files("wikiskill.templates")
    for filename in ("skill.md.tmpl", "skill_body.md.tmpl", "purpose.md.tmpl"):
        template_resource = templates_pkg.joinpath(filename)
        assert template_resource.is_file()
        assert WikiSkillCuratorAgent._load_template(
            filename
        ) == template_resource.read_text(encoding="utf-8")


def test_render_skill_and_purpose_use_static_templates(
    monkeypatch: pytest.MonkeyPatch,
):
    loaded_names: list[str] = []
    real_loader = WikiSkillCuratorAgent._load_template

    def tracking_loader(name: str) -> str:
        loaded_names.append(name)
        return real_loader(name)

    monkeypatch.setattr(WikiSkillCuratorAgent, "_load_template", tracking_loader)

    skill_md = WikiSkillCuratorAgent._render_skill_markdown(
        skill_name="file-editing",
        group="global",
        description="Safe editing rules",
        session_id="sess-tmpl",
        patterns=[],
        rules=["Inspect lines before editing."],
    )
    purpose_md = WikiSkillCuratorAgent._render_purpose_markdown(
        group="global",
        session_id="sess-tmpl",
        patterns=["edit-string-mismatch-loop"],
    )

    assert "skill.md.tmpl" in loaded_names
    assert "skill_body.md.tmpl" in loaded_names
    assert "purpose.md.tmpl" in loaded_names
    assert "origin_session: sess-tmpl\n---" in skill_md
    assert "patterns_addressed" not in skill_md
    assert "Origin Session: sess-tmpl" in purpose_md
    assert "- `edit-string-mismatch-loop`" in purpose_md


def test_mock_curate_skills_uses_standardized_templates(
    sandbox_env: tuple[Path, Path],
):
    project_dir, hub_dir = sandbox_env
    tools = CuratorSandboxTools(
        project_dir=project_dir, hub_dir=hub_dir, allow_hub_mutations=False
    )

    proposals = WikiSkillCuratorAgent._mock_curate_skills(
        tools=tools,
        session_id="mock-sess-1",
        extracted_patterns=[{"name": "edit-string-mismatch-loop", "content": ""}],
        dry_run=False,
    )

    assert len(proposals) == 1
    prop = proposals[0]
    expected_skill = WikiSkillCuratorAgent._render_skill_markdown(
        skill_name=prop["name"],
        group=prop["group"],
        description=prop["description"],
        session_id="mock-sess-1",
        patterns=prop["patterns_addressed"],
        rules=prop["rules"],
    )
    expected_purpose = WikiSkillCuratorAgent._render_purpose_markdown(
        group=prop["group"],
        session_id="mock-sess-1",
        patterns=prop["patterns_addressed"],
    )
    assert tools.read_local_file("skills/file-editing/SKILL.md") == expected_skill
    assert tools.read_local_file("skills/file-editing/PURPOSE.md") == expected_purpose


def test_curator_uses_small_llm_dynamic_classification_and_creates_new_skill(
    sandbox_env: tuple[Path, Path],
):
    from unittest.mock import MagicMock

    import dspy

    from wikiskill.llm import PatternSkillClassification, WikiSkillLLMAdapter

    project_dir, hub_dir = sandbox_env

    # Seed a custom local skill not in any static mapping
    custom_skill_dir = project_dir / ".agents" / "skills" / "cloud-deployment"
    custom_skill_dir.mkdir(parents=True, exist_ok=True)
    (custom_skill_dir / "SKILL.md").write_text(
        "---\nname: cloud-deployment\ngroup: devops\ndescription: Cloud deployment rules\nstatus: active\n---\n# Rules\n",
        encoding="utf-8",
    )

    fake_classifier_lm = MagicMock(spec=dspy.LM)
    llm_adapter = WikiSkillLLMAdapter(classifier_lm=fake_classifier_lm, mock=False)
    llm_adapter.pattern_classifier = MagicMock(
        return_value=dspy.Prediction(
            classification=PatternSkillClassification(
                action="create_new",
                skill_name="database-migrations",
                group="data",
                description="Safe schema migration and Alembic head management rules.",
                reasoning="No existing skill covers database migrations.",
            )
        )
    )

    agent = WikiSkillCuratorAgent(
        project_dir=project_dir,
        hub_dir=hub_dir,
        llm_adapter=llm_adapter,
        react_runner=lambda *_, **__: {"proposals": [], "deleted_skills": []},
    )

    res = agent.curate_local_session(
        session_id="session-llm-dynamic",
        extracted_patterns=[
            {
                "name": "alembic-head-divergence-error",
                "content": "# Alembic Head Divergence\n\n## Problem\nMultiple heads detected.\n\n## Fix\nRun alembic heads and merge revisions before upgrading.\n",
            }
        ],
        dry_run=False,
    )

    assert res["status"] == "success"
    llm_adapter.pattern_classifier.assert_called_once()
    classifier_kwargs = llm_adapter.pattern_classifier.call_args.kwargs
    # Dynamically discovered custom skill must be included in classifier context
    assert "cloud-deployment" in classifier_kwargs["available_skills_json"]
    assert "devops" in classifier_kwargs["available_groups_json"]

    assert len(res["proposals"]) == 1
    prop = res["proposals"][0]
    assert prop["action"] == "create"
    assert prop["name"] == "database-migrations"
    assert prop["group"] == "data"
    assert "alembic-head-divergence-error" in prop["patterns_addressed"]

    skill_md = (
        project_dir / ".agents" / "skills" / "database-migrations" / "SKILL.md"
    ).read_text(encoding="utf-8")
    assert "group: data" in skill_md
    assert "alembic-head-divergence-error" in skill_md
    assert "Run alembic heads and merge revisions before upgrading." in skill_md


def test_curator_fallback_creates_new_skill_for_unknown_activity_domain(
    sandbox_env: tuple[Path, Path],
):
    project_dir, hub_dir = sandbox_env
    agent = WikiSkillCuratorAgent(
        project_dir=project_dir,
        hub_dir=hub_dir,
        react_runner=lambda *_, **__: {"proposals": [], "deleted_skills": []},
    )

    res = agent.curate_local_session(
        session_id="session-unknown-domain",
        extracted_patterns=[
            {
                "name": "terraform-state-lock-timeout",
                "content": "# Terraform State Lock\n\n## Problem\nDynamoDB lock held.\n\n## Fix\nVerify active CI runs before forcing state unlock.\n",
            }
        ],
        dry_run=False,
    )

    assert res["status"] == "success"
    assert len(res["proposals"]) == 1
    prop = res["proposals"][0]
    # Must NOT blindly dump into static file-editing or cli-tool-execution
    assert prop["name"] not in {"file-editing", "cli-tool-execution"}
    # Must NOT echo the raw pattern slug
    assert prop["name"] != "terraform-state-lock-timeout"
    assert prop["action"] == "create"
    assert (project_dir / ".agents" / "skills" / prop["name"] / "SKILL.md").exists()


def test_curator_fallback_matches_dynamically_added_marketplace_skill(
    sandbox_env: tuple[Path, Path],
):
    project_dir, hub_dir = sandbox_env

    # Add a brand-new skill to local workspace not present in any static mapping
    k8s_dir = project_dir / ".agents" / "skills" / "kubernetes-deployments"
    k8s_dir.mkdir(parents=True, exist_ok=True)
    (k8s_dir / "SKILL.md").write_text(
        "---\nname: kubernetes-deployments\ngroup: devops\ndescription: Managing Kubernetes pods, rollouts, and resource quotas.\nstatus: active\n---\n# Rules\n- Check pod events.\n",
        encoding="utf-8",
    )

    agent = WikiSkillCuratorAgent(
        project_dir=project_dir,
        hub_dir=hub_dir,
        react_runner=lambda *_, **__: {"proposals": [], "deleted_skills": []},
    )

    res = agent.curate_local_session(
        session_id="session-dynamic-marketplace",
        extracted_patterns=[
            {
                "name": "kubernetes-pod-eviction-error",
                "content": "# Pod Eviction\n\n## Fix\nSet memory requests and limits on Kubernetes pods.\n",
            }
        ],
        dry_run=False,
    )

    assert res["status"] == "success"
    assert any(p["name"] == "kubernetes-deployments" for p in res["proposals"])
    updated_md = (k8s_dir / "SKILL.md").read_text(encoding="utf-8")
    assert "kubernetes-pod-eviction-error" in updated_md
