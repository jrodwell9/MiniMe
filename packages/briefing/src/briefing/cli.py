import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from .config import ConfigValidationError, load_config
from .store import StoreError, create_store


def build_parser() -> argparse.ArgumentParser:
    """Create the CLI argument parser for the Daily Briefing package."""
    parser = argparse.ArgumentParser(
        prog="briefing",
        description="Daily Briefing: automated AI Engineering, Data Science & SWE intelligence.",
    )
    parser.add_argument(
        "--config-dir",
        type=Path,
        default=None,
        help="Optional directory with domains.yaml, sources.yaml, or interest_profile.yaml overrides.",
    )
    parser.add_argument(
        "--env-file",
        type=Path,
        default=None,
        help="Optional path to a .env file.",
    )

    subparsers = parser.add_subparsers(dest="command", required=True)

    init_parser = subparsers.add_parser(
        "init",
        help="Validate configuration and initialize the persistence store.",
    )
    init_parser.add_argument(
        "--backend",
        choices=["firestore", "memory"],
        default=None,
        help="Override storage backend for initialization.",
    )

    subparsers.add_parser(
        "check-config",
        help="Validate configuration and print a concise summary.",
    )

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint for `briefing`."""
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)

    try:
        cfg = load_config(config_dir=args.config_dir, env_file=args.env_file)
        if args.command == "check-config":
            domain_ids = ", ".join(d.id for d in cfg.domains)
            print(
                f"Daily Briefing config OK | domains=[{domain_ids}] "
                f"| store={cfg.storage.backend}:{cfg.storage.firestore_database} "
                f"| models={cfg.llm.fast_model} -> {cfg.llm.frontier_model} "
                f"| schedule={cfg.schedule.start_time}..{cfg.schedule.ready_by} "
                f"| slack={'enabled' if cfg.slack.enabled else 'disabled'}"
            )
            return 0

        if args.command == "init":
            storage_cfg = (
                cfg.storage.model_copy(update={"backend": args.backend})
                if args.backend is not None
                else cfg.storage
            )
            store = create_store(storage_cfg)
            version = store.initialize()
            print(
                f"Initialized Daily Briefing store ({storage_cfg.backend}, schema v{version})"
            )
            return 0
    except (ConfigValidationError, StoreError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    return 0
