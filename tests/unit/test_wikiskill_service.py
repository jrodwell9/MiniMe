import subprocess
import sys
from pathlib import Path

from wikiskill.sync import GitHubSyncManager


def test_service_import_does_not_load_dspy() -> None:
    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys, wikiskill.service; assert 'dspy' not in sys.modules, 'dspy must not be imported by wikiskill.service'",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"stderr: {proc.stderr}\nstdout: {proc.stdout}"


def test_service_reexports_and_lazy_package_imports() -> None:
    import wikiskill
    import wikiskill.curator
    import wikiskill.service

    assert (
        wikiskill.curator.CuratorSandboxTools is wikiskill.service.CuratorSandboxTools
    )
    assert (
        wikiskill.curator.CuratorSandboxError is wikiskill.service.CuratorSandboxError
    )
    assert wikiskill.CuratorSandboxTools is wikiskill.service.CuratorSandboxTools
    assert wikiskill.CuratorSandboxError is wikiskill.service.CuratorSandboxError
    assert wikiskill.WikiSkillCuratorAgent is wikiskill.curator.WikiSkillCuratorAgent
    assert wikiskill.WikiSkillLLMAdapter is not None


def test_service_collect_available_skills_and_groups(tmp_path: Path) -> None:
    from wikiskill.service import (
        CuratorSandboxTools,
        collect_available_skills_and_groups,
    )

    project_dir = tmp_path / "workspace"
    project_dir.mkdir()
    hub_dir = tmp_path / "hub"

    sync_mgr = GitHubSyncManager(
        hub_dir=hub_dir, remote_url="https://github.com/test/skills-hub.git"
    )
    sync_mgr.init_hub()

    hub_skill = hub_dir / "global" / "skills" / "git-workflow"
    hub_skill.mkdir(parents=True, exist_ok=True)
    (hub_skill / "SKILL.md").write_text(
        "---\nname: git-workflow\ngroup: global\ndescription: Git rules\n---\n# Rules\n",
        encoding="utf-8",
    )
    sync_mgr._run_git(["add", "."])
    sync_mgr._run_git(["commit", "-m", "Seed hub skill"])

    tools = CuratorSandboxTools(
        project_dir=project_dir, hub_dir=hub_dir, allow_hub_mutations=False
    )
    tools.write_local_file(
        "skills/cloud-deploy/SKILL.md",
        "---\nname: cloud-deploy\ngroup: devops\ndescription: Cloud deployment rules\npatterns_addressed:\n  - terraform-state-lock\n---\n# Rules\n",
    )

    skills, groups = collect_available_skills_and_groups(tools)
    by_name = {s["name"]: s for s in skills}

    assert "git-workflow" in by_name
    assert by_name["git-workflow"]["group"] == "global"
    assert "cloud-deploy" in by_name
    assert by_name["cloud-deploy"]["group"] == "devops"
    assert by_name["cloud-deploy"]["description"] == "Cloud deployment rules"
    assert by_name["cloud-deploy"]["patterns_addressed"] == ["terraform-state-lock"]
    assert groups == ["devops", "global"]


def test_service_render_skill_and_purpose_markdown() -> None:
    from wikiskill.service import (
        infer_skill_group,
        load_template,
        render_purpose_markdown,
        render_skill_markdown,
    )

    assert "{name}" in load_template("skill.md.tmpl")
    assert "{patterns_bullets}" in load_template("purpose.md.tmpl")

    fresh_md = render_skill_markdown(
        skill_name="file-editing",
        group="global",
        description="Safe file edits",
        session_id="sess-1",
        patterns=["edit-string-mismatch-loop"],
        rules=["Inspect exact lines before editing."],
    )
    assert "name: file-editing" in fresh_md
    assert "patterns_addressed:\n  - edit-string-mismatch-loop" in fresh_md
    assert "- Inspect exact lines before editing." in fresh_md

    updated_md = render_skill_markdown(
        skill_name="file-editing",
        group="global",
        description="Safe file edits",
        session_id="sess-2",
        patterns=["edit-string-mismatch-loop", "file-not-found-access-error"],
        rules=[
            "Inspect exact lines before editing.",
            "Verify path existence first.",
        ],
        existing_content=fresh_md,
    )
    assert updated_md.count("Inspect exact lines before editing.") == 1
    assert "### Additional Guidelines" in updated_md
    assert "- Verify path existence first." in updated_md
    assert "  - file-not-found-access-error" in updated_md

    purpose_md = render_purpose_markdown(
        group="global",
        session_id="sess-2",
        patterns=["edit-string-mismatch-loop", "file-not-found-access-error"],
    )
    assert "Origin Session: sess-2" in purpose_md
    assert "Group: global" in purpose_md
    assert "- `file-not-found-access-error`" in purpose_md

    assert infer_skill_group("llm-configuration", {}) == "ai-engineer"
    assert infer_skill_group("pytest-helpers", {}) == "python"
    assert infer_skill_group("git-workflow", {}) == "global"
    assert infer_skill_group("custom", {"group": "devops"}) == "devops"
