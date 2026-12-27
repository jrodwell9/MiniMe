from pathlib import Path

import pytest

from briefing.cli import build_parser, main


def test_build_parser_has_expected_subcommands() -> None:
    parser = build_parser()
    args = parser.parse_args(["check-config"])
    assert args.command == "check-config"


def test_cli_help_exits_zero() -> None:
    with pytest.raises(SystemExit) as exc_info:
        main(["--help"])
    assert exc_info.value.code == 0


def test_cli_check_config_success_and_failure(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    missing_env = tmp_path / "missing.env"
    code = main(["--env-file", str(missing_env), "check-config"])
    assert code == 0
    captured = capsys.readouterr()
    assert "agentic_ai" in captured.out
    assert "firestore" in captured.out

    bad_cfg = tmp_path / "bad_cfg"
    bad_cfg.mkdir()
    (bad_cfg / "domains.yaml").write_text("domains: [broken", encoding="utf-8")

    err_code = main(
        ["--config-dir", str(bad_cfg), "--env-file", str(missing_env), "check-config"]
    )
    assert err_code == 1
    err_out = capsys.readouterr()
    assert "domains.yaml" in err_out.err


def test_cli_init_initializes_memory_store(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("", encoding="utf-8")

    code = main(["--env-file", str(env_file), "init", "--backend", "memory"])
    assert code == 0
    captured = capsys.readouterr()
    assert "memory" in captured.out
    assert "schema v1" in captured.out
