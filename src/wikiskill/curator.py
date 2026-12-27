import json
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

import dspy

from .llm import (
    LLMConfigurationError,
    WikiSkillLLMAdapter,
    heuristic_classify_pattern,
)
from .marketplace import bump_plugin_version
from .service import (
    CuratorSandboxError,
    CuratorSandboxTools,
    collect_available_skills_and_groups,
    infer_skill_group,
    load_template,
    read_existing_skill_state,
    render_purpose_markdown,
    render_skill_markdown,
)
from .sync import _parse_frontmatter

__all__ = [
    "CuratorLocalSessionSignature",
    "CuratorSandboxError",
    "CuratorSandboxTools",
    "WikiSkillCuratorAgent",
    "bump_plugin_version",
]


class CuratorLocalSessionSignature(dspy.Signature):
    """Curate and consolidate newly extracted session failure patterns into `<project_dir>/.agents/{wiki,skills}` using the provided sandboxed tools.
    1. Inspect existing local skills/patterns and hub groups/plugins/open PRs first (`list_hub_groups_and_plugins`, `list_hub_skills_and_open_prs`).
    2. Consolidate overlapping patterns into existing domain skills (`skills/<name>/SKILL.md` and `PURPOSE.md`) rather than creating fragmented micro-skills.
    3. Under NO circumstances should `proposals` list raw pattern slugs or failure pattern names. Each entry in `proposals` MUST be a broad operational domain skill (e.g. 'file-editing', 'cli-tool-execution', 'dependency-management') that addresses one or more patterns.
    4. Distinguish which domain group each skill belongs to (`global` for universal workflows like git/file-editing, an existing domain group like `python` or `ai-engineer`, or a new kebab-case group if needed) and include `group: <group-name>` in the skill's YAML frontmatter and proposal object.
    5. When `dry_run=False`, you MUST invoke `write_local_file('skills/<name>/SKILL.md', ...)` and `write_local_file('skills/<name>/PURPOSE.md', ...)` to persist the updated skill and its frontmatter/rules to disk.
    6. If an unmerged local micro-skill is superseded by a broader domain skill, merge its rules/patterns and call `delete_unmerged_local_skill`.
    7. Return a JSON summary with keys `proposals` (list of updated/created domain skill objects including `group`, `rules`, and `patterns_addressed`) and `deleted_skills` (list of deleted skill names)."""

    session_id: str = dspy.InputField(desc="Session identifier")
    extracted_patterns_json: str = dspy.InputField(
        desc="JSON list of newly extracted/updated wiki patterns ({name, content})"
    )
    curation_summary_json: str = dspy.OutputField(
        desc="JSON object with keys 'proposals' (list of domain skills, NEVER raw pattern names) and 'deleted_skills'"
    )


class WikiSkillCuratorAgent:
    """Embedded DSPy ReAct sub-agent for sandboxing skill consolidation and hub PR curation."""

    def __init__(
        self,
        project_dir: Path | str,
        hub_dir: Path | str | None = None,
        skills_dir: Path | str | None = None,
        wiki_dir: Path | str | None = None,
        llm_adapter: WikiSkillLLMAdapter | None = None,
        max_iters: int = 10,
        react_runner: Callable[..., dict[str, Any]] | None = None,
    ) -> None:
        self.project_dir = Path(project_dir).resolve()
        self.hub_dir = Path(
            os.path.expanduser(str(hub_dir or "~/.claude/wikiskill-hub"))
        ).resolve()
        self.skills_dir = Path(skills_dir).resolve() if skills_dir else None
        self.wiki_dir = Path(wiki_dir).resolve() if wiki_dir else None
        self.llm_adapter = llm_adapter
        self.max_iters = max_iters
        self.react_runner = react_runner

    def curate_local_session(
        self,
        session_id: str,
        extracted_patterns: list[dict[str, Any]],
        dry_run: bool = False,
    ) -> dict[str, Any]:
        """Consolidate extracted patterns and skills inside `<project_dir>/.agents/` using hub `main` and open PRs as read context."""
        if not extracted_patterns:
            return {
                "status": "clean_session",
                "proposals": [],
                "deleted_skills": [],
            }

        tools = CuratorSandboxTools(
            project_dir=self.project_dir,
            hub_dir=self.hub_dir,
            skills_dir=self.skills_dir,
            wiki_dir=self.wiki_dir,
            allow_hub_mutations=False,
        )

        if self.react_runner is not None:
            out = self.react_runner(
                tools=tools,
                session_id=session_id,
                extracted_patterns=extracted_patterns,
                dry_run=dry_run,
            )
            raw_proposals = out.get("proposals", [])
            deleted_skills = out.get("deleted_skills", [])
        elif self.llm_adapter is not None and not self.llm_adapter.mock:
            lm = self.llm_adapter.get_lm()
            react_tools: list[Callable[..., Any]] = [
                tools.read_project_context,
                tools.list_local_skills_and_patterns,
                tools.read_local_file,
                tools.list_hub_groups_and_plugins,
                tools.list_hub_skills_and_open_prs,
                tools.read_hub_file,
            ]
            if not dry_run:
                react_tools.extend(
                    [
                        tools.write_local_file,
                        tools.delete_unmerged_local_skill,
                    ]
                )
            react_module = dspy.ReAct(
                CuratorLocalSessionSignature,
                tools=react_tools,
                max_iters=self.max_iters,
            )
            with dspy.context(lm=lm):
                pred = react_module(
                    session_id=session_id,
                    extracted_patterns_json=json.dumps(extracted_patterns),
                )
            raw_json = getattr(pred, "curation_summary_json", "{}")
            try:
                parsed = (
                    raw_json
                    if isinstance(raw_json, dict)
                    else json.loads(str(raw_json))
                )
            except json.JSONDecodeError:
                parsed = {"proposals": [], "deleted_skills": []}
            raw_proposals = parsed.get("proposals", [])
            deleted_skills = parsed.get("deleted_skills", [])
        else:
            raw_proposals = self._mock_curate_skills(
                tools=tools,
                session_id=session_id,
                extracted_patterns=extracted_patterns,
                dry_run=dry_run,
            )
            deleted_skills = []

        # Filter out raw pattern names mistakenly returned as proposals
        extracted_pattern_names = {
            p.get("name") for p in extracted_patterns if p.get("name")
        }
        valid_proposals: list[dict[str, Any]] = []
        for prop in raw_proposals:
            if not isinstance(prop, dict):
                continue
            prop_name = str(prop.get("name", "")).strip()
            if not prop_name or prop_name in extracted_pattern_names:
                continue
            valid_proposals.append(prop)

        # Reconcile unaddressed patterns and ensure disk persistence
        reconciled_proposals = self._reconcile_patterns_into_skills(
            tools=tools,
            session_id=session_id,
            extracted_patterns=extracted_patterns,
            existing_proposals=valid_proposals,
            dry_run=dry_run,
            llm_adapter=self.llm_adapter,
        )

        return {
            "status": "dry_run" if dry_run else "success",
            "proposals": reconciled_proposals,
            "deleted_skills": deleted_skills,
        }

    @classmethod
    def _collect_available_skills_and_groups(
        cls, tools: CuratorSandboxTools
    ) -> tuple[list[dict[str, Any]], list[str]]:
        """Discover live skills and domain groups from the hub marketplace and local workspace."""
        return collect_available_skills_and_groups(
            tools, state_reader=cls._read_existing_skill_state
        )

    @classmethod
    def classify_pattern_to_domain_skill(
        cls,
        pattern_name: str,
        content: str = "",
        available_skills: list[dict[str, Any]] | None = None,
        available_groups: list[str] | None = None,
        llm_adapter: WikiSkillLLMAdapter | None = None,
    ) -> dict[str, Any]:
        """Dynamically classify a pattern into an existing or newly created domain skill via a small LLM."""
        if llm_adapter is not None and not llm_adapter.mock:
            try:
                return llm_adapter.classify_pattern_to_domain_skill(
                    pattern_name=pattern_name,
                    pattern_content=content,
                    available_skills=available_skills,
                    available_groups=available_groups,
                )
            except (
                LLMConfigurationError,
                ValueError,
                RuntimeError,
                json.JSONDecodeError,
            ):
                pass
        return heuristic_classify_pattern(
            pattern_name=pattern_name,
            pattern_content=content,
            available_skills=available_skills,
            available_groups=available_groups,
        )

    @classmethod
    def map_pattern_to_domain_skill(
        cls,
        pattern_name: str,
        content: str = "",
        available_skills: list[dict[str, Any]] | None = None,
        available_groups: list[str] | None = None,
        llm_adapter: WikiSkillLLMAdapter | None = None,
    ) -> tuple[str, str, str]:
        """Map a failure pattern to a canonical or newly created domain skill name, group, and summary description."""
        classified = cls.classify_pattern_to_domain_skill(
            pattern_name=pattern_name,
            content=content,
            available_skills=available_skills,
            available_groups=available_groups,
            llm_adapter=llm_adapter,
        )
        return (
            classified["skill_name"],
            classified["group"],
            classified["description"],
        )

    @staticmethod
    def _extract_fix_or_rules(content: str) -> list[str]:
        """Extract actionable rule bullet points from a pattern's Fix section."""
        rules: list[str] = []
        if not content:
            return rules
        lines = content.splitlines()
        in_fix = False
        for line in lines:
            line_str = line.strip()
            if any(
                h in line_str.lower()
                for h in (
                    "## fix",
                    "## recommended fix",
                    "## prevention",
                    "## rules",
                )
            ):
                in_fix = True
                continue
            if in_fix and line_str.startswith("## "):
                break
            if in_fix and line_str:
                if line_str.startswith(("- ", "* ")) or (
                    len(line_str) > 2
                    and line_str[0].isdigit()
                    and line_str[1] in (".", ")")
                ):
                    cleaned = line_str.lstrip("0123456789.-*) ").strip()
                else:
                    cleaned = line_str
                if cleaned.startswith("**") and "**:" in cleaned:
                    cleaned = cleaned.split("**:", 1)[1].strip()
                elif cleaned.startswith("**") and "**" in cleaned:
                    cleaned = cleaned.replace("**", "")
                if cleaned:
                    rules.append(cleaned)
        return rules

    @classmethod
    def _merge_patterns_into_proposals(
        cls,
        extracted_patterns: list[dict[str, Any]],
        existing_proposals: list[dict[str, Any]],
        available_skills: list[dict[str, Any]] | None = None,
        available_groups: list[str] | None = None,
        llm_adapter: WikiSkillLLMAdapter | None = None,
    ) -> dict[str, dict[str, Any]]:
        """Group existing proposals by skill and merge unaddressed patterns into domain skills."""
        proposals_by_skill: dict[str, dict[str, Any]] = {}
        addressed_patterns: set[str] = set()
        skills_catalog = list(available_skills or [])
        groups_catalog = list(available_groups or ["global"])

        for proposal in existing_proposals:
            skill_name = proposal.get("name")
            if not skill_name:
                continue
            entry = dict(proposal)
            if "rules" in entry and isinstance(entry["rules"], list):
                entry["rules"] = list(entry["rules"])
            if "patterns_addressed" in entry and isinstance(
                entry["patterns_addressed"], list
            ):
                entry["patterns_addressed"] = list(entry["patterns_addressed"])
            proposals_by_skill[skill_name] = entry
            addressed_patterns.update(entry.get("patterns_addressed", []))

        for pat_dict in extracted_patterns:
            pat_name = pat_dict.get("name")
            if not pat_name or pat_name in addressed_patterns:
                continue
            pat_content = pat_dict.get("content", "")
            classified = cls.classify_pattern_to_domain_skill(
                pattern_name=pat_name,
                content=pat_content,
                available_skills=skills_catalog,
                available_groups=groups_catalog,
                llm_adapter=llm_adapter,
            )
            target_skill = classified["skill_name"]
            grp = classified["group"]
            desc = classified["description"]
            action = "create" if classified["action"] == "create_new" else "update"
            pat_rules = cls._extract_fix_or_rules(pat_content)

            if target_skill not in proposals_by_skill:
                proposals_by_skill[target_skill] = {
                    "action": action,
                    "name": target_skill,
                    "group": grp,
                    "description": desc,
                    "status": "active",
                    "rules": list(pat_rules),
                    "patterns_addressed": [pat_name],
                }
                if not any(s.get("name") == target_skill for s in skills_catalog):
                    skills_catalog.append(
                        {
                            "name": target_skill,
                            "group": grp,
                            "description": desc,
                            "patterns_addressed": [pat_name],
                        }
                    )
                if grp and grp not in groups_catalog:
                    groups_catalog.append(grp)
                continue

            existing_entry = proposals_by_skill[target_skill]
            pats_list = existing_entry.setdefault("patterns_addressed", [])
            if pat_name not in pats_list:
                pats_list.append(pat_name)
            rules_list = existing_entry.setdefault("rules", [])
            for rule in pat_rules:
                if rule not in rules_list:
                    rules_list.append(rule)

        return proposals_by_skill

    @classmethod
    def _normalize_skill_proposal(
        cls, skill_name: str, prop: dict[str, Any]
    ) -> dict[str, Any]:
        """Ensure proposal has a resolved domain group and deduplicated patterns."""
        normalized = dict(prop)
        normalized["group"] = normalized.get("group") or cls.infer_skill_group(
            skill_name, {}
        )
        normalized["patterns_addressed"] = list(
            dict.fromkeys(normalized.get("patterns_addressed", []))
        )
        return normalized

    _read_existing_skill_state = staticmethod(read_existing_skill_state)
    _load_template = staticmethod(load_template)

    @classmethod
    def _render_skill_markdown(
        cls,
        skill_name: str,
        group: str,
        description: str,
        session_id: str,
        patterns: list[str],
        rules: list[str],
        existing_content: str = "",
    ) -> str:
        """Render SKILL.md content from static templates, appending new rules when an existing skill body is present."""
        return render_skill_markdown(
            skill_name=skill_name,
            group=group,
            description=description,
            session_id=session_id,
            patterns=patterns,
            rules=rules,
            existing_content=existing_content,
            template_loader=cls._load_template,
        )

    @classmethod
    def _render_purpose_markdown(
        cls, group: str, session_id: str, patterns: list[str]
    ) -> str:
        """Render PURPOSE.md from the static template tracking session origin and addressed failure patterns."""
        return render_purpose_markdown(
            group=group,
            session_id=session_id,
            patterns=patterns,
            template_loader=cls._load_template,
        )

    @classmethod
    def _persist_reconciled_skill(
        cls,
        tools: CuratorSandboxTools,
        session_id: str,
        skill_name: str,
        prop: dict[str, Any],
    ) -> dict[str, Any]:
        """Merge disk skill state with the reconciled proposal and write SKILL.md and PURPOSE.md."""
        skill_rel = f"skills/{skill_name}/SKILL.md"
        purpose_rel = f"skills/{skill_name}/PURPOSE.md"
        existing_content, existing_pats, existing_desc = cls._read_existing_skill_state(
            tools, skill_rel
        )

        updated_prop = dict(prop)
        grp = updated_prop["group"]
        desc = (
            existing_desc
            or updated_prop.get("description")
            or f"Operational guidance for {skill_name}."
        )
        all_pats = list(
            dict.fromkeys(
                list(existing_pats) + updated_prop.get("patterns_addressed", [])
            )
        )
        updated_prop["patterns_addressed"] = all_pats

        skill_md = cls._render_skill_markdown(
            skill_name=skill_name,
            group=grp,
            description=desc,
            session_id=session_id,
            patterns=all_pats,
            rules=updated_prop.get("rules", []),
            existing_content=existing_content,
        )
        purpose_md = cls._render_purpose_markdown(
            group=grp,
            session_id=session_id,
            patterns=all_pats,
        )
        tools.write_local_file(skill_rel, skill_md)
        tools.write_local_file(purpose_rel, purpose_md)
        return updated_prop

    @classmethod
    def _reconcile_patterns_into_skills(
        cls,
        tools: CuratorSandboxTools,
        session_id: str,
        extracted_patterns: list[dict[str, Any]],
        existing_proposals: list[dict[str, Any]],
        dry_run: bool,
        llm_adapter: WikiSkillLLMAdapter | None = None,
    ) -> list[dict[str, Any]]:
        """Ensure every extracted pattern is consolidated into a domain skill, and write skills to disk if not dry_run."""
        available_skills, available_groups = cls._collect_available_skills_and_groups(
            tools
        )
        proposals_by_skill = cls._merge_patterns_into_proposals(
            extracted_patterns=extracted_patterns,
            existing_proposals=existing_proposals,
            available_skills=available_skills,
            available_groups=available_groups,
            llm_adapter=llm_adapter,
        )

        final_proposals: list[dict[str, Any]] = []
        for skill_name, prop in proposals_by_skill.items():
            normalized = cls._normalize_skill_proposal(skill_name, prop)
            if not dry_run:
                normalized = cls._persist_reconciled_skill(
                    tools=tools,
                    session_id=session_id,
                    skill_name=skill_name,
                    prop=normalized,
                )
            final_proposals.append(normalized)

        return final_proposals

    @classmethod
    def _mock_curate_skills(
        cls,
        tools: CuratorSandboxTools,
        session_id: str,
        extracted_patterns: list[dict[str, Any]],
        dry_run: bool,
    ) -> list[dict[str, Any]]:
        """Deterministic skill curation for `--mock` mode executed strictly via CuratorSandboxTools."""
        pattern_names = {p.get("name", "") for p in extracted_patterns}
        heuristic_specs = [
            (
                "edit-string-mismatch-loop",
                "file-editing",
                "global",
                "Best practices and guardrails for safe, exact file modifications.",
                [
                    "Always inspect the exact line range with View immediately before Edit.",
                    "Never guess whitespace, indentation, or newlines in old_string.",
                    "If an edit spans more than 30 lines or 50% of a file, use whole-file write instead of Edit.",
                ],
            ),
            (
                "unprefixed-python-runner-loop",
                "cli-tool-execution",
                "python",
                "Rules for executing python tools, test runners, and linters in the project environment.",
                [
                    "Always prefix python commands and test runners with 'uv run' (e.g. 'uv run pytest', 'uv run ruff check .').",
                    "Never invoke bare 'pytest' or 'python' directly in shell subshells.",
                ],
            ),
            (
                "missing-dependency-import-loop",
                "dependency-management",
                "python",
                "Standards for adding dependencies and organizing package imports.",
                [
                    "Add new project dependencies using 'uv add <package>'.",
                    "Ensure package imports are aligned with workspace root hierarchy.",
                ],
            ),
        ]

        proposals: list[dict[str, Any]] = []
        for pat_slug, skill_name, grp, desc, rules in heuristic_specs:
            if pat_slug not in pattern_names:
                continue
            proposal = {
                "action": "create",
                "name": skill_name,
                "group": grp,
                "description": desc,
                "status": "active",
                "rules": rules,
                "patterns_addressed": [pat_slug],
            }
            proposals.append(proposal)
            if not dry_run:
                skill_md = cls._render_skill_markdown(
                    skill_name=skill_name,
                    group=grp,
                    description=desc,
                    session_id=session_id,
                    patterns=[pat_slug],
                    rules=rules,
                )
                purpose_md = cls._render_purpose_markdown(
                    group=grp,
                    session_id=session_id,
                    patterns=[pat_slug],
                )
                tools.write_local_file(f"skills/{skill_name}/SKILL.md", skill_md)
                tools.write_local_file(f"skills/{skill_name}/PURPOSE.md", purpose_md)

        return proposals

    infer_skill_group = staticmethod(infer_skill_group)

    def sync_and_propose_hub_prs(
        self,
        direct: bool = False,
        interactive: bool = False,
    ) -> dict[str, Any]:
        """Reconcile `<project_dir>/.agents/` with `<hub_dir>`, push canonical `proposal/skill-<name>` branches, and create/update PRs without clobbering local skills."""
        tools = CuratorSandboxTools(
            project_dir=self.project_dir,
            hub_dir=self.hub_dir,
            skills_dir=self.skills_dir,
            wiki_dir=self.wiki_dir,
            allow_hub_mutations=True,
        )
        tools.sync_manager.init_hub()

        if direct:
            tools.sync_manager.sync_project_to_hub(self.project_dir, prune=False)
            return tools.sync_manager.push_patterns(
                direct=True, interactive=interactive
            )

        local_state = tools.list_local_skills_and_patterns()
        proposals: list[dict[str, Any]] = []

        for skill_name in local_state["skills"]:
            if skill_name == "wikiskill":
                continue
            skill_md = tools.read_local_file(f"skills/{skill_name}/SKILL.md")
            try:
                purpose_md = tools.read_local_file(f"skills/{skill_name}/PURPOSE.md")
            except FileNotFoundError:
                purpose_md = f"# Purpose: {skill_name}\n"

            try:
                hub_skill_md = tools.read_hub_file(
                    f"skills/{skill_name}/SKILL.md", branch="main"
                )
            except FileNotFoundError:
                hub_skill_md = None

            fm = _parse_frontmatter(skill_md)
            target_group = self.infer_skill_group(skill_name, fm)
            raw_pats = fm.get("patterns_addressed") or fm.get("patterns") or []
            if isinstance(raw_pats, str):
                pats = [raw_pats]
            else:
                pats = list(raw_pats)

            bundled_patterns: dict[str, str] = {}
            patterns_changed = False
            for pat in pats:
                clean_pat = pat.removesuffix(".md")
                try:
                    pat_text = tools.read_local_file(f"wiki/patterns/{clean_pat}.md")
                    bundled_patterns[clean_pat] = pat_text
                    try:
                        hub_pat = tools.read_hub_file(
                            f"wiki/patterns/{clean_pat}.md", branch="main"
                        )
                        if hub_pat.strip() != pat_text.strip():
                            patterns_changed = True
                    except FileNotFoundError:
                        patterns_changed = True
                except FileNotFoundError:
                    continue

            if (
                hub_skill_md is not None
                and hub_skill_md.strip() == skill_md.strip()
                and not patterns_changed
            ):
                continue

            change_label = "Updated" if hub_skill_md is not None else "New"
            commit_prefix = "fix(skill)" if hub_skill_md is not None else "feat(skill)"
            desc = fm.get("description", "Consolidated operational skill.")
            pr_body = (
                f"## WikiSkill Knowledge Evolution Proposal\n\n"
                f"### Proposed & Updated Skills\n"
                f"- **`{skill_name}`** (`{change_label}`, `group: {target_group}`, `status: {fm.get('status', 'active')}`):\n"
                f"  - **Purpose**: {desc}\n"
                f"  - **Patterns Addressed**: `{', '.join(pats)}`\n"
            )
            res = tools.upsert_skill_proposal_pr(
                skill_name=skill_name,
                skill_md_content=skill_md,
                purpose_md_content=purpose_md,
                patterns=bundled_patterns,
                pr_title=f"WikiSkill Proposal: {skill_name}",
                pr_body=pr_body,
                group=target_group,
                commit_message=f"{commit_prefix}: curate {skill_name} in {target_group} group",
            )
            if res.get("action") != "no_changes":
                proposals.append(res)

        if not proposals:
            return {
                "status": "no_changes",
                "message": "No new patterns or skills to push.",
                "success": True,
            }

        first = proposals[0]
        return {
            "status": "success",
            "mode": "pr",
            "branch": first.get("branch"),
            "pr_url": first.get("pr_url"),
            "description": first.get("description"),
            "proposals": proposals,
            "success": True,
        }
