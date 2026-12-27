"""
WikiSkill: Compounding knowledge and self-evolving skill harness for AI agents (Claude Code, Antigravity, and beyond).
"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .adapters import (
        AgentLogAdapter,
        AgentLogAdapterFactory,
        AntigravityLogAdapter,
        ClaudeCodeLogAdapter,
        sanitize_project_path,
    )
    from .curator import WikiSkillCuratorAgent
    from .daemon import WikiSkillDaemon
    from .harness import WikiSkillHarness
    from .llm import (
        LLMConfigurationError,
        PatternEntry,
        WikiPatternSynthesisSignature,
        WikiPatternSynthesizer,
        WikiSkillLLMAdapter,
        WikiUpdateOutput,
    )
    from .marketplace import MarketplaceManager, bump_plugin_version
    from .models import SessionTrajectory, TrajectoryStep
    from .service import CuratorSandboxError, CuratorSandboxTools
    from .sync import GitHubSyncManager, ensure_agent_links
    from .wiki_manager import WikiManager

__version__ = "0.1.0"

_LAZY_EXPORTS: dict[str, tuple[str, str]] = {
    "AgentLogAdapter": (".adapters", "AgentLogAdapter"),
    "AgentLogAdapterFactory": (".adapters", "AgentLogAdapterFactory"),
    "AntigravityLogAdapter": (".adapters", "AntigravityLogAdapter"),
    "ClaudeCodeLogAdapter": (".adapters", "ClaudeCodeLogAdapter"),
    "CuratorSandboxError": (".service", "CuratorSandboxError"),
    "CuratorSandboxTools": (".service", "CuratorSandboxTools"),
    "GitHubSyncManager": (".sync", "GitHubSyncManager"),
    "LLMConfigurationError": (".llm", "LLMConfigurationError"),
    "MarketplaceManager": (".marketplace", "MarketplaceManager"),
    "PatternEntry": (".llm", "PatternEntry"),
    "SessionTrajectory": (".models", "SessionTrajectory"),
    "TrajectoryStep": (".models", "TrajectoryStep"),
    "WikiManager": (".wiki_manager", "WikiManager"),
    "WikiPatternSynthesisSignature": (".llm", "WikiPatternSynthesisSignature"),
    "WikiPatternSynthesizer": (".llm", "WikiPatternSynthesizer"),
    "WikiSkillCuratorAgent": (".curator", "WikiSkillCuratorAgent"),
    "WikiSkillDaemon": (".daemon", "WikiSkillDaemon"),
    "WikiSkillHarness": (".harness", "WikiSkillHarness"),
    "WikiSkillLLMAdapter": (".llm", "WikiSkillLLMAdapter"),
    "WikiUpdateOutput": (".llm", "WikiUpdateOutput"),
    "bump_plugin_version": (".marketplace", "bump_plugin_version"),
    "ensure_agent_links": (".sync", "ensure_agent_links"),
    "sanitize_project_path": (".adapters", "sanitize_project_path"),
}

__all__ = [
    "AgentLogAdapter",
    "AgentLogAdapterFactory",
    "AntigravityLogAdapter",
    "ClaudeCodeLogAdapter",
    "CuratorSandboxError",
    "CuratorSandboxTools",
    "GitHubSyncManager",
    "LLMConfigurationError",
    "MarketplaceManager",
    "PatternEntry",
    "SessionTrajectory",
    "TrajectoryStep",
    "WikiManager",
    "WikiPatternSynthesisSignature",
    "WikiPatternSynthesizer",
    "WikiSkillCuratorAgent",
    "WikiSkillDaemon",
    "WikiSkillHarness",
    "WikiSkillLLMAdapter",
    "WikiUpdateOutput",
    "bump_plugin_version",
    "ensure_agent_links",
    "sanitize_project_path",
]


def __getattr__(name: str) -> Any:
    target = _LAZY_EXPORTS.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module_name, attr_name = target
    value = getattr(importlib.import_module(module_name, __name__), attr_name)
    globals()[name] = value
    return value
