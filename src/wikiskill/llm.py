import json
import os
import re
from pathlib import Path
from typing import Any, Literal

import dspy
from pydantic import BaseModel, Field

from .models import SessionTrajectory


class LLMConfigurationError(RuntimeError):
    """Raised when an LLM call is attempted without a configured provider/API key and mock=False."""


class PatternEntry(BaseModel):
    name: str = Field(
        description="Kebab-case slug for the pattern (e.g. 'edit-string-mismatch-loop')"
    )
    content: str = Field(
        description="Markdown body with # Title, ## Problem, ## Root Cause, and ## Fix sections"
    )


class WikiUpdateOutput(BaseModel):
    create_patterns: list[PatternEntry] = Field(default_factory=list)
    update_patterns: list[PatternEntry] = Field(default_factory=list)
    index_additions: list[str] = Field(
        default_factory=list,
        description="Markdown bullet lines to append to index.md, e.g. '- [slug](wiki/patterns/slug.md): Summary.'",
    )
    append_log: str = Field(
        description="Single-line summary of session analysis for logs.md"
    )


class PatternSkillClassification(BaseModel):
    """Structured output for classifying a failure pattern into an existing or new domain skill."""

    action: Literal["existing", "create_new"] = Field(
        description="'existing' to consolidate into an existing domain skill from available_skills_json, or 'create_new' to create a new broad domain skill when no existing skill fits."
    )
    skill_name: str = Field(
        description="Kebab-case domain skill slug (e.g. 'file-editing', 'database-migrations'). NEVER echo the raw pattern_name."
    )
    group: str = Field(
        description="Kebab-case domain group name ('global', an existing group from available_groups_json, or a new domain group)."
    )
    description: str = Field(
        description="Concise 1-sentence summary description of the domain skill's operational purpose."
    )
    reasoning: str = Field(
        default="",
        description="Brief rationale for selecting an existing skill or creating a new domain skill.",
    )


class PatternDomainClassificationSignature(dspy.Signature):
    """Classify an extracted failure pattern into either an existing domain skill or a newly created broad operational domain skill.
    1. Inspect `available_skills_json` and `available_groups_json` to see all skills and groups currently in the marketplace and workspace.
    2. If an existing skill semantically covers the pattern's operational domain, set `action='existing'` and return that skill's exact `skill_name` and `group`.
    3. If the pattern comes from a new type of activity not covered by any existing skill, set `action='create_new'` and propose a broad, reusable kebab-case domain `skill_name`, an appropriate `group` (existing or new kebab-case group), and a concise `description`.
    4. Under NO circumstances should `skill_name` echo the raw `pattern_name` slug."""

    pattern_name: str = dspy.InputField(
        desc="Kebab-case slug of the extracted failure pattern"
    )
    pattern_content: str = dspy.InputField(
        desc="Markdown content of the extracted failure pattern"
    )
    available_skills_json: str = dspy.InputField(
        desc="JSON list of currently available domain skills ({name, group, description, patterns_addressed})"
    )
    available_groups_json: str = dspy.InputField(
        desc="JSON list of currently available domain groups"
    )
    classification: PatternSkillClassification = dspy.OutputField(
        desc="Structured domain skill classification result"
    )


class PatternDomainClassifier(dspy.Module):
    """Lightweight DSPy predictor that classifies a failure pattern into an existing or new domain skill."""

    def __init__(self) -> None:
        super().__init__()
        self.predict = dspy.Predict(PatternDomainClassificationSignature)

    def forward(
        self,
        pattern_name: str,
        pattern_content: str,
        available_skills_json: str,
        available_groups_json: str,
    ) -> Any:
        return self.predict(
            pattern_name=pattern_name,
            pattern_content=pattern_content,
            available_skills_json=available_skills_json,
            available_groups_json=available_groups_json,
        )


def _slugify_kebab(value: str) -> str:
    """Normalize an arbitrary label into a lowercase kebab-case slug."""
    cleaned = re.sub(r"[^a-z0-9-]+", "-", value.strip().lower())
    return re.sub(r"-{2,}", "-", cleaned).strip("-")


def _synthesize_domain_skill_slug(pattern_name: str) -> str:
    """Derive a broad domain skill slug from a pattern name without echoing the raw pattern slug."""
    raw_slug = _slugify_kebab(pattern_name)
    noise_tokens = {
        "error",
        "errors",
        "failure",
        "failures",
        "loop",
        "mismatch",
        "conflict",
        "timeout",
        "issue",
        "issues",
        "bug",
        "exception",
        "warning",
        "access",
        "miss",
        "leak",
        "crash",
        "crashloop",
        "oom",
        "divergence",
        "eviction",
        "not",
        "found",
        "denied",
    }
    domain_tokens = [
        tok for tok in raw_slug.split("-") if tok and tok not in noise_tokens
    ]
    base_tokens = domain_tokens[:2] if domain_tokens else ["general"]
    candidate = f"{'-'.join(base_tokens)}-operations"
    if candidate == raw_slug:
        candidate = f"{base_tokens[0]}-domain-skill"
    return candidate


class WikiPatternSynthesisSignature(dspy.Signature):
    """Analyze an AI agent session trajectory and existing wiki patterns to diagnose recurring tool execution failure patterns.
    1. Consolidate related session errors into a single cohesive pattern rather than creating multiple fragmented micro-patterns for the same tool/domain.
    2. Inspect existing_patterns_json first: when a session error belongs to a failure domain already covered by an existing pattern slug, use update_patterns with that existing pattern's name and an enriched markdown body rather than creating a duplicate file in create_patterns.
    3. Each pattern must include '# <Title>', '## Problem', '## Root Cause', and '## Fix'.
    4. Only extract actionable recurring failure patterns; if none exist, return empty lists."""

    session_id: str = dspy.InputField(desc="Unique identifier of the agent session")
    total_steps: int = dspy.InputField(
        desc="Total number of steps in the session trajectory"
    )
    error_steps_json: str = dspy.InputField(
        desc="JSON-serialized error steps with tool_name, tool_input, and observation"
    )
    wiki_context: str = dspy.InputField(desc="Existing wiki index.md content")
    existing_patterns_json: str = dspy.InputField(
        desc="JSON list of existing pattern files ({name, content}) currently in wiki/patterns/"
    )
    wiki_update: WikiUpdateOutput = dspy.OutputField(
        desc="Structured wiki update payload"
    )


class WikiPatternSynthesizer(dspy.Module):
    """DSPy module for extracting recurring failure patterns from session trajectories."""

    def __init__(self, compiled_path: str | Path | None = None) -> None:
        super().__init__()
        self.predict = dspy.ChainOfThought(WikiPatternSynthesisSignature)
        if compiled_path is not None:
            path_obj = Path(compiled_path)
            if not path_obj.exists():
                raise FileNotFoundError(
                    f"Compiled WikiPatternSynthesizer state not found at: {path_obj}"
                )
            self.load(str(path_obj))

    def forward(
        self,
        session_id: str,
        total_steps: int,
        error_steps_json: str,
        wiki_context: str,
        existing_patterns_json: str = "[]",
    ) -> Any:
        return self.predict(
            session_id=session_id,
            total_steps=total_steps,
            error_steps_json=error_steps_json,
            wiki_context=wiki_context,
            existing_patterns_json=existing_patterns_json,
        )


_GENERIC_SKILL_TOKENS = frozenset(
    {
        "active",
        "and",
        "best",
        "check",
        "codebase",
        "configuration",
        "debugging",
        "domain",
        "error",
        "errors",
        "execution",
        "failure",
        "fix",
        "for",
        "from",
        "guidance",
        "guidelines",
        "handling",
        "loop",
        "management",
        "operational",
        "operations",
        "pattern",
        "patterns",
        "practices",
        "project",
        "rules",
        "safe",
        "skill",
        "skills",
        "the",
        "tool",
        "tools",
        "using",
        "with",
        "workflow",
    }
)

_FALLBACK_DOMAIN_HINTS: tuple[
    tuple[tuple[str, ...], tuple[str, ...], str, str, str], ...
] = (
    (
        (
            "file-",
            "system-permission",
            "permission-denied",
            "edit-string",
            "file_not_found",
        ),
        ("view_file",),
        "file-editing",
        "global",
        "Best practices and guardrails for safe, exact file modifications and path validation.",
    ),
    (
        (
            "cli-",
            "subcommand",
            "unprefixed-python",
            "command-not-found",
            "syntax-error",
        ),
        ("run_command",),
        "cli-tool-execution",
        "python",
        "Rules for executing python tools, test runners, and linters in the project environment, including handling CLI argument parsing.",
    ),
    (
        (
            "dependency",
            "import",
            "module-resolution",
            "linting",
            "type-checking",
            "bad-dunder-all",
        ),
        ("pytest",),
        "dependency-management",
        "python",
        "Standards for adding dependencies, organizing package imports, and ensuring internal project modules are resolvable.",
    ),
    (
        ("contract", "refactor", "attribute-error", "typeerror"),
        (),
        "refactoring-api-management",
        "python",
        "Best practices for maintaining API contracts during refactoring to prevent TypeError and AttributeError.",
    ),
    (
        ("test-assertion", "test-failure", "test-debugging"),
        (),
        "test-debugging",
        "python",
        "Rules for diagnosing and fixing test assertion failures and ensuring test expectations are aligned with implementation.",
    ),
    (
        ("git-", "branch-", "commit-", "diff-buffer"),
        (),
        "git-workflow",
        "global",
        "Best practices for git branch management, commit discipline, and safe updates.",
    ),
    (
        ("llm-", "model-config", "dspy", "provider"),
        (),
        "llm-configuration",
        "ai-engineer",
        "Rules for configuring LLM providers and resolving model names for the WikiSkill LLM adapter.",
    ),
    (
        (
            "plugin-",
            "marketplace",
            "strict-validation",
            "hub-sync",
            "evolution",
        ),
        (),
        "wikiskill",
        "global",
        "Self-evolving knowledge and skill harness for Claude Code. Use to discover operational skills, consult diagnostic failure patterns, and record in-flight reflection patterns.",
    ),
)

_FALLBACK_GROUP_HINTS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("docker", "kubernetes", "k8s", "terraform", "helm", "ci-cd", "deploy"), "devops"),
    (("sql", "postgres", "alembic", "migration", "firestore", "database"), "data"),
    (("react", "next", "css", "html", "frontend", "ui", "tailwind"), "frontend"),
    (("llm", "dspy", "agent", "embedding", "prompt", "model"), "ai-engineer"),
    (("python", "pytest", "ruff", "uv ", "pyproject", "pip"), "python"),
)


def _tokenize_domain_terms(text: str) -> set[str]:
    return {
        tok
        for tok in re.findall(r"[a-z0-9]+", text.lower())
        if len(tok) >= 3 and tok not in _GENERIC_SKILL_TOKENS
    }


def _infer_fallback_group(full_text: str, available_groups: list[str] | None) -> str:
    lowered = full_text.lower()
    for markers, group_name in _FALLBACK_GROUP_HINTS:
        if any(m in lowered for m in markers):
            return group_name
    if available_groups:
        for grp in available_groups:
            clean_grp = _slugify_kebab(grp)
            if clean_grp and clean_grp != "global" and clean_grp in lowered:
                return clean_grp
    return "global"


def heuristic_classify_pattern(
    pattern_name: str,
    pattern_content: str = "",
    available_skills: list[dict[str, Any]] | None = None,
    available_groups: list[str] | None = None,
) -> dict[str, Any]:
    """Catalog-aware offline/mock fallback classifier when no live small LLM is invoked."""
    skills_catalog = available_skills or []
    p_lower = pattern_name.lower()
    full_text = f"{pattern_name} {pattern_content}".lower()

    # 1. Exact pattern_addressed match against live catalog
    for skill in skills_catalog:
        addressed = skill.get("patterns_addressed") or []
        if pattern_name in addressed:
            s_name = _slugify_kebab(str(skill.get("name", "")))
            if s_name:
                return {
                    "action": "existing",
                    "skill_name": s_name,
                    "group": _slugify_kebab(str(skill.get("group", ""))) or "global",
                    "description": str(skill.get("description", "")).strip()
                    or f"Operational guidance for {s_name}.",
                    "reasoning": "Pattern already listed in skill patterns_addressed.",
                }

    # 2. Dynamic token overlap against existing marketplace/local skills
    p_name_tokens = _tokenize_domain_terms(pattern_name)
    p_all_tokens = _tokenize_domain_terms(full_text)
    best_skill: dict[str, Any] | None = None
    best_score = 0

    for skill in skills_catalog:
        s_name = str(skill.get("name", "")).strip()
        if not s_name:
            continue
        s_name_tokens = _tokenize_domain_terms(s_name)
        s_desc_tokens = _tokenize_domain_terms(str(skill.get("description", "")))
        score = (len(s_name_tokens & p_name_tokens) * 3) + len(
            (s_name_tokens | s_desc_tokens) & p_all_tokens
        )
        if score > best_score:
            best_score = score
            best_skill = skill

    if best_skill is not None and best_score >= 3:
        s_name = _slugify_kebab(str(best_skill["name"]))
        return {
            "action": "existing",
            "skill_name": s_name,
            "group": _slugify_kebab(str(best_skill.get("group", ""))) or "global",
            "description": str(best_skill.get("description", "")).strip()
            or f"Operational guidance for {s_name}.",
            "reasoning": "Matched existing workspace/marketplace skill dynamically.",
        }

    # 3. Domain affinity hints mapped against existing skills or standard skills
    existing_by_name = {
        _slugify_kebab(str(s.get("name", ""))): s
        for s in skills_catalog
        if s.get("name")
    }
    for name_markers, text_markers, skill_name, grp, desc in _FALLBACK_DOMAIN_HINTS:
        if any(k in p_lower for k in name_markers) or any(
            k in full_text for k in text_markers
        ):
            matched = existing_by_name.get(skill_name)
            return {
                "action": "existing" if matched else "create_new",
                "skill_name": skill_name,
                "group": (
                    _slugify_kebab(str(matched.get("group", "")))
                    if matched and matched.get("group")
                    else grp
                ),
                "description": (
                    str(matched.get("description", "")).strip()
                    if matched and matched.get("description")
                    else desc
                ),
                "reasoning": "Matched domain affinity hint.",
            }

    # 4. Synthesize a new broad domain skill for unfamiliar activity domains
    new_skill = _synthesize_domain_skill_slug(pattern_name)
    inferred_group = _infer_fallback_group(full_text, available_groups)
    return {
        "action": "existing" if new_skill in existing_by_name else "create_new",
        "skill_name": new_skill,
        "group": inferred_group,
        "description": f"Operational guidance synthesized for {new_skill.replace('-', ' ')}.",
        "reasoning": "No existing skill matched; created new domain skill.",
    }


class WikiSkillLLMAdapter:
    """Adaptable multi-provider LLM execution layer powered by DSPy."""

    def __init__(
        self,
        model: str | None = None,
        lm: Any | None = None,
        mock: bool = False,
        api_key: str | None = None,
        api_base: str | None = None,
        compiled_wiki_module_path: str | Path | None = None,
        classifier_model: str | None = None,
        classifier_lm: Any | None = None,
        **lm_kwargs: Any,
    ) -> None:
        self.model = model
        self._lm = lm
        self.mock = mock
        self.api_key = api_key
        self.api_base = api_base
        self.lm_kwargs = lm_kwargs
        self.classifier_model = classifier_model
        self._classifier_lm = classifier_lm
        self.wiki_synthesizer = WikiPatternSynthesizer(
            compiled_path=compiled_wiki_module_path
        )
        self.pattern_classifier = PatternDomainClassifier()

    @staticmethod
    def _resolve_small_provider_model() -> str | None:
        """Resolve a small/fast default model from configured provider API key env vars."""
        if os.environ.get("OPENROUTER_API_KEY"):
            return "openrouter/google/gemini-2.5-flash"
        if os.environ.get("ANTHROPIC_API_KEY"):
            return "anthropic/claude-3-5-haiku-latest"
        if os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY"):
            return "gemini/gemini-2.5-flash"
        if os.environ.get("OPENAI_API_KEY"):
            return "openai/gpt-4o-mini"
        return None

    def resolve_model_name(self) -> str:
        """Resolve the target DSPy model string from explicit args or environment variables."""
        if self.model:
            return self.model
        env_model = os.environ.get("WIKISKILL_MODEL")
        if env_model:
            return env_model
        provider_default = self._resolve_small_provider_model()
        if provider_default:
            return provider_default
        raise LLMConfigurationError(
            "No LLM provider configured for WikiSkill. Set WIKISKILL_MODEL or one of "
            "OPENROUTER_API_KEY, ANTHROPIC_API_KEY, GEMINI_API_KEY, GOOGLE_API_KEY, or OPENAI_API_KEY, "
            "pass --model <provider/model>, or run with --mock for heuristic mode."
        )

    def resolve_classifier_model_name(self) -> str:
        """Resolve a small/fast DSPy model string for dynamic pattern-to-skill classification."""
        if self.classifier_model:
            return self.classifier_model
        env_classifier = os.environ.get("WIKISKILL_CLASSIFIER_MODEL")
        if env_classifier:
            return env_classifier
        provider_default = self._resolve_small_provider_model()
        if provider_default:
            return provider_default
        return self.resolve_model_name()

    def _build_lm(self, model_name: str) -> Any:
        kwargs: dict[str, Any] = dict(self.lm_kwargs)
        if self.api_key:
            kwargs["api_key"] = self.api_key
        if self.api_base:
            kwargs["api_base"] = self.api_base
        return dspy.LM(model_name, **kwargs)

    def get_lm(self) -> Any:
        """Return the configured DSPy LM instance, initializing it lazily if needed."""
        if self._lm is not None:
            return self._lm
        self._lm = self._build_lm(self.resolve_model_name())
        return self._lm

    def get_classifier_lm(self) -> Any:
        """Return the small/fast DSPy LM instance used for pattern-to-skill classification."""
        if self._classifier_lm is not None:
            return self._classifier_lm
        if self.classifier_model or os.environ.get("WIKISKILL_CLASSIFIER_MODEL"):
            self._classifier_lm = self._build_lm(self.resolve_classifier_model_name())
            return self._classifier_lm
        if self._lm is not None:
            return self._lm
        self._classifier_lm = self._build_lm(self.resolve_classifier_model_name())
        return self._classifier_lm

    def classify_pattern_to_domain_skill(
        self,
        pattern_name: str,
        pattern_content: str = "",
        available_skills: list[dict[str, Any]] | None = None,
        available_groups: list[str] | None = None,
    ) -> dict[str, Any]:
        """Classify a failure pattern into an existing or newly created domain skill using a small LLM."""
        skills_catalog = available_skills or []
        groups_catalog = available_groups or ["global"]

        if self.mock:
            return heuristic_classify_pattern(
                pattern_name=pattern_name,
                pattern_content=pattern_content,
                available_skills=skills_catalog,
                available_groups=groups_catalog,
            )

        lm = self.get_classifier_lm()
        with dspy.context(lm=lm):
            prediction = self.pattern_classifier(
                pattern_name=pattern_name,
                pattern_content=pattern_content,
                available_skills_json=json.dumps(skills_catalog),
                available_groups_json=json.dumps(groups_catalog),
            )

        raw_cls = getattr(prediction, "classification", prediction)
        if isinstance(raw_cls, PatternSkillClassification):
            parsed = raw_cls
        elif isinstance(raw_cls, dict):
            parsed = PatternSkillClassification.model_validate(raw_cls)
        else:
            parsed = PatternSkillClassification.model_validate_json(str(raw_cls))

        raw_pattern_slug = _slugify_kebab(pattern_name)
        skill_name = _slugify_kebab(parsed.skill_name)
        if not skill_name or skill_name == raw_pattern_slug:
            skill_name = _synthesize_domain_skill_slug(pattern_name)

        existing_names = {
            _slugify_kebab(str(s.get("name", ""))): s
            for s in skills_catalog
            if s.get("name")
        }
        if skill_name in existing_names:
            action = "existing"
            existing_group = _slugify_kebab(
                str(existing_names[skill_name].get("group", ""))
            )
            group = _slugify_kebab(parsed.group) or existing_group or "global"
        else:
            action = "create_new"
            group = _slugify_kebab(parsed.group) or "global"

        description = (
            parsed.description.strip()
            or f"Operational guidance synthesized for {skill_name}."
        )
        return {
            "action": action,
            "skill_name": skill_name,
            "group": group,
            "description": description,
            "reasoning": parsed.reasoning.strip(),
        }

    def synthesize_wiki_update(
        self,
        trajectory: SessionTrajectory,
        wiki_context: str,
        existing_patterns: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Synthesize wiki pattern updates from a session trajectory via DSPy or mock heuristics."""
        if self.mock:
            return self._heuristic_wiki_update(trajectory)

        lm = self.get_lm()
        error_steps = [
            {
                "step_number": s.step_number,
                "tool_name": s.tool_name,
                "tool_input": s.tool_input,
                "observation": s.observation,
            }
            for s in trajectory.steps
            if s.is_error
        ]

        with dspy.context(lm=lm):
            prediction = self.wiki_synthesizer(
                session_id=trajectory.session_id,
                total_steps=len(trajectory.steps),
                error_steps_json=json.dumps(error_steps),
                wiki_context=wiki_context,
                existing_patterns_json=json.dumps(existing_patterns or []),
            )

        raw_update = getattr(prediction, "wiki_update", prediction)
        if isinstance(raw_update, WikiUpdateOutput):
            parsed = raw_update
        elif isinstance(raw_update, dict):
            parsed = WikiUpdateOutput.model_validate(raw_update)
        else:
            parsed = WikiUpdateOutput.model_validate_json(str(raw_update))

        return {
            "create_patterns": [
                {"name": p.name, "content": p.content} for p in parsed.create_patterns
            ],
            "update_patterns": [
                {"name": p.name, "content": p.content} for p in parsed.update_patterns
            ],
            "update_index": {"additions": list(parsed.index_additions)},
            "append_log": parsed.append_log,
        }

    @staticmethod
    def _heuristic_wiki_update(trajectory: SessionTrajectory) -> dict[str, Any]:
        """Deterministic heuristic pattern synthesis for --mock mode."""
        create_patterns: list[dict[str, str]] = []
        update_patterns: list[dict[str, str]] = []
        additions: list[str] = []

        error_steps = [s for s in trajectory.steps if s.is_error]
        error_types: dict[str, list[Any]] = {}

        for s in error_steps:
            obs = s.observation.lower()
            if s.tool_name == "Edit" and ("not found" in obs or "replace" in obs):
                error_types.setdefault("edit-string-mismatch-loop", []).append(s)
            elif s.tool_name == "Bash" and ("command not found" in obs or "127" in obs):
                error_types.setdefault("unprefixed-python-runner-loop", []).append(s)
            elif "modulenotfounderror" in obs or "importerror" in obs:
                error_types.setdefault("missing-dependency-import-loop", []).append(s)
            elif "assertionerror" in obs or "failed" in obs:
                error_types.setdefault("test-assertion-failure-loop", []).append(s)
            else:
                error_types.setdefault("generic-tool-error-loop", []).append(s)

        if "edit-string-mismatch-loop" in error_types:
            count = len(error_types["edit-string-mismatch-loop"])
            content = f"""# Edit String Mismatch Loop

## Problem
Encountered {count} failure(s) where string replacement failed because the specified target string did not match the file content exactly.

## Root Cause
Imprecise whitespace, indentation, or outdated line numbers passed into the Edit tool without inspecting the file immediately beforehand.

## Fix
1. Always run View on the exact line range immediately before performing an Edit.
2. Ensure character-for-character exact whitespace in old_string.
3. For edits spanning >30 lines or 50% of the file, use whole-file Write.
"""
            create_patterns.append(
                {
                    "name": "edit-string-mismatch-loop",
                    "content": content,
                }
            )
            additions.append(
                "- [edit-string-mismatch-loop](wiki/patterns/edit-string-mismatch-loop.md): Edit tool failed to find target string. Cause: whitespace or line mismatch. Fix: view exact line range before editing or use whole-file write."
            )

        if "unprefixed-python-runner-loop" in error_types:
            count = len(error_types["unprefixed-python-runner-loop"])
            content = f"""# Unprefixed Python Runner Loop

## Problem
Encountered {count} command failure(s) with 'command not found' (Exit code 127) when attempting to run tools or test suites directly.

## Root Cause
Executing bare 'pytest', 'ruff', or python scripts in subshells where tools are not globally symlinked in the system PATH.

## Fix
Always execute commands using the uv virtual environment runner:
- `uv run pytest -v`
- `uv run ruff check .`
- `uv run python <script.py>`
"""
            create_patterns.append(
                {
                    "name": "unprefixed-python-runner-loop",
                    "content": content,
                }
            )
            additions.append(
                "- [unprefixed-python-runner-loop](wiki/patterns/unprefixed-python-runner-loop.md): Command not found when running python tools. Cause: bare invocation without virtualenv. Fix: prefix with 'uv run <command>'."
            )

        if "missing-dependency-import-loop" in error_types:
            count = len(error_types["missing-dependency-import-loop"])
            content = f"""# Missing Dependency Import Loop

## Problem
Encountered {count} import error(s) with ModuleNotFoundError.

## Root Cause
Import paths were not aligned with workspace package hierarchy or dependency was missing from pyproject.toml.

## Fix
Add missing dependencies with `uv add` and ensure package imports are referenced from the project root.
"""
            create_patterns.append(
                {
                    "name": "missing-dependency-import-loop",
                    "content": content,
                }
            )
            additions.append(
                "- [missing-dependency-import-loop](wiki/patterns/missing-dependency-import-loop.md): ModuleNotFoundError during execution. Cause: missing package or path issue. Fix: add via uv and align root package imports."
            )

        if "test-assertion-failure-loop" in error_types:
            count = len(error_types["test-assertion-failure-loop"])
            content = f"""# Test Assertion Failure Loop

## Problem
Encountered {count} test assertion failure(s) during test runner execution.

## Root Cause
Implementation did not fulfill expected contract or test expectations were outdated.

## Fix
Review failure logs, make minimal targeted code adjustments, and re-run tests until green.
"""
            create_patterns.append(
                {
                    "name": "test-assertion-failure-loop",
                    "content": content,
                }
            )
            additions.append(
                "- [test-assertion-failure-loop](wiki/patterns/test-assertion-failure-loop.md): Test assertion failed. Cause: contract mismatch. Fix: inspect test failure and apply targeted minimal patch."
            )

        if not create_patterns:
            log_entry = (
                f"Session {trajectory.session_id}: Analyzed {len(trajectory.steps)} steps "
                f"({len(error_steps)} errors); clean execution, no new patterns required."
            )
            return {
                "create_patterns": [],
                "update_patterns": [],
                "update_index": {"additions": []},
                "append_log": log_entry,
            }

        pattern_names = [p["name"] for p in create_patterns]
        log_entry = (
            f"Session {trajectory.session_id}: Analyzed {len(trajectory.steps)} steps "
            f"({len(error_steps)} errors); extracted patterns: {', '.join(pattern_names)}."
        )

        return {
            "create_patterns": create_patterns,
            "update_patterns": update_patterns,
            "update_index": {"additions": additions},
            "append_log": log_entry,
        }
