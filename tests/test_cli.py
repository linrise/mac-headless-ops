"""Command line behaviour: subcommands, output formats and exit codes."""

from __future__ import annotations

import json
import plistlib
import sys

import pytest

from mac_headless_ops import __version__
from mac_headless_ops.cli import main


def test_version_flag():
    with pytest.raises(SystemExit) as excinfo:
        main(["--version"])
    assert excinfo.value.code == 0


def test_no_arguments_is_a_usage_error():
    with pytest.raises(SystemExit) as excinfo:
        main([])
    assert excinfo.value.code == 2


def test_doctor_prints_a_summary(fixtures_dir, capsys):
    code = main(["doctor", "--fixture", str(fixtures_dir)])
    out = capsys.readouterr().out
    assert code == 0
    assert "Summary:" in out
    assert "macOS 14.6.1" in out


def test_doctor_json_is_machine_readable(fixtures_dir, capsys):
    code = main(["doctor", "--fixture", str(fixtures_dir), "--json"])
    payload = json.loads(capsys.readouterr().out)
    assert code == 0
    assert payload["tool"] == "macops"
    assert payload["version"] == __version__
    assert isinstance(payload["checks"], list)
    assert payload["exit_code"] == 0


def test_doctor_strict_turns_warnings_into_a_failure(tmp_path, capsys):
    fixture = tmp_path / "fixtures"
    fixture.mkdir()
    (fixture / "platform.txt").write_text("darwin\n", encoding="utf-8")
    (fixture / "pmset-custom.txt").write_text("AC Power:\n sleep                15\n")
    assert main(["doctor", "--fixture", str(fixture)]) == 0
    capsys.readouterr()
    assert main(["doctor", "--fixture", str(fixture), "--strict"]) == 1


def test_doctor_exit_zero_overrides_the_verdict(fixtures_dir):
    assert main(["doctor", "--fixture", str(fixtures_dir), "--exit-zero"]) == 0


def test_missing_fixture_directory_is_a_usage_error(tmp_path):
    assert main(["doctor", "--fixture", str(tmp_path / "nope")]) == 2


@pytest.mark.skipif(sys.platform == "darwin", reason="covers the non-macOS fallback of the CLI")
def test_doctor_without_macos_reports_skips(capsys):
    code = main(["doctor"])
    out = capsys.readouterr().out
    assert code == 0
    assert "macOS only" in out


def test_governor_plan_prints_env(fixtures_dir, capsys):
    code = main(
        [
            "governor",
            "plan",
            "--model",
            "qwen2.5:7b-instruct-q4_k_m",
            "--layers",
            "28",
            "--kv-heads",
            "4",
            "--head-dim",
            "128",
            "--fixture",
            str(fixtures_dir),
            "--env",
        ]
    )
    out = capsys.readouterr().out
    assert code == 0
    assert 'export OLLAMA_KEEP_ALIVE="10m"' in out
    assert "Verdict  ALLOW" in out


def test_governor_plan_json(fixtures_dir, capsys):
    code = main(
        [
            "governor",
            "plan",
            "--model",
            "llama3.1:8b",
            "--total-gb",
            "32",
            "--used-gb",
            "12",
            "--json",
        ]
    )
    payload = json.loads(capsys.readouterr().out)
    assert code == 0
    assert payload["verdict"] == "allow"
    assert payload["model"]["quant"] == "q4_k_m"


def test_governor_check_exit_codes():
    base = ["governor", "check", "--total-gb", "32", "--used-gb", "12"]
    assert main([*base, "--need-gb", "5"]) == 0
    assert main([*base, "--need-gb", "14"]) == 3
    assert main([*base, "--need-gb", "40"]) == 4


def test_governor_needs_both_memory_values():
    assert main(["governor", "check", "--need-gb", "5", "--total-gb", "32"]) == 2


def test_governor_unknown_quant_is_reported(capsys):
    code = main(
        [
            "governor",
            "plan",
            "--model",
            "tiny:1b",
            "--quant",
            "q9_xl",
            "--total-gb",
            "16",
            "--used-gb",
            "4",
        ]
    )
    assert code == 2
    assert "unknown quantisation" in capsys.readouterr().err


def test_launchd_validate_example(repo_root, capsys):
    spec = repo_root / "examples" / "launchd" / "macops-healthcheck.json"
    code = main(["launchd", "validate", str(spec)])
    out = capsys.readouterr().out
    assert code == 0
    assert "valid" in out


def test_launchd_render_writes_a_plist(repo_root, tmp_path):
    spec = repo_root / "examples" / "launchd" / "ollama-warmup.json"
    target = tmp_path / "out" / "job.plist"
    code = main(["launchd", "render", str(spec), "--out", str(target)])
    assert code == 0
    payload = plistlib.loads(target.read_bytes())
    assert payload["Label"] == "dev.example.ollama-warmup"
    assert payload["LowPriorityIO"] is True


def test_launchd_render_rejects_invalid_spec(tmp_path, capsys):
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"label": "a.b", "program": "relative-binary"}), encoding="utf-8")
    code = main(["launchd", "render", str(bad)])
    assert code == 2
    assert "nothing was rendered" in capsys.readouterr().err


def test_launchd_example_for_system_domain(capsys):
    assert main(["launchd", "example", "--domain", "system"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["domain"] == "system"
    assert payload["stdout_path"].startswith("/var/log/")


def test_launchd_missing_spec_is_a_usage_error(tmp_path):
    assert main(["launchd", "validate", str(tmp_path / "absent.json")]) == 2
