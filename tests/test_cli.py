"""Command line behaviour: subcommands, output formats and exit codes."""

from __future__ import annotations

import json
import plistlib
import shutil
import subprocess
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


# ---------------------------------------------------------------------------
# sanitize
# ---------------------------------------------------------------------------

CLEAN_MD = "nothing to see here\n"
EMAIL = "someone" + "@" + "internal.example"


def _write_tree(path):
    (path / "clean.md").write_text(CLEAN_MD, encoding="utf-8")
    (path / "dirty.md").write_text(f"mail {EMAIL}\n", encoding="utf-8")
    return path


def _git_repo(path):
    email = "test" + "@" + "example.invalid"
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    subprocess.run(["git", "-C", str(path), "config", "user.name", "Test"], check=True)
    subprocess.run(["git", "-C", str(path), "config", "user.email", email], check=True)
    return path


def test_sanitize_clean_tree_exits_zero(tmp_path, capsys):
    (tmp_path / "clean.md").write_text(CLEAN_MD, encoding="utf-8")
    assert main(["sanitize", "--root", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "macops sanitize" in out
    assert "no findings" in out


def test_sanitize_findings_exit_nonzero_and_name_the_location(tmp_path, capsys):
    _write_tree(tmp_path)
    assert main(["sanitize", "--root", str(tmp_path)]) == 1
    out = capsys.readouterr().out
    assert "dirty.md:1" in out
    assert "email" in out
    assert "Summary: 1 finding(s)" in out


def test_sanitize_json_payload(tmp_path, capsys):
    _write_tree(tmp_path)
    code = main(["sanitize", "--root", str(tmp_path), "--json"])
    payload = json.loads(capsys.readouterr().out)
    assert code == 1
    assert payload["tool"] == "macops"
    assert payload["version"] == __version__
    assert payload["clean"] is False
    assert payload["exit_code"] == 1
    assert payload["files_scanned"] == 2
    assert payload["findings"][0]["path"] == "dirty.md"
    assert [finding["rule"] for finding in payload["findings"]] == ["email"]
    assert EMAIL not in json.dumps(payload)


def test_sanitize_denylist_option(tmp_path, capsys):
    (tmp_path / "notes.md").write_text("mentions SecretTerm\n", encoding="utf-8")
    terms = tmp_path / "terms.txt"
    terms.write_text("# comment\nsecretterm\n", encoding="utf-8")
    assert main(["sanitize", "--root", str(tmp_path)]) == 0
    capsys.readouterr()
    assert main(["sanitize", "--root", str(tmp_path), "--denylist", str(terms)]) == 1
    assert "denylist" in capsys.readouterr().out


def test_sanitize_missing_denylist_is_a_usage_error(tmp_path, capsys):
    assert main(["sanitize", "--root", str(tmp_path), "--denylist", str(tmp_path / "no")]) == 2
    assert "denylist" in capsys.readouterr().err


def test_sanitize_missing_root_is_a_usage_error(tmp_path, capsys):
    assert main(["sanitize", "--root", str(tmp_path / "absent")]) == 2
    assert "not found" in capsys.readouterr().err


@pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")
def test_sanitize_staged_only_reads_the_index(tmp_path, capsys):
    repo = _git_repo(tmp_path)
    (repo / "staged.md").write_text(f"host {'10' + '.' + '4.5.6'}\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "staged.md"], check=True)
    (repo / "staged.md").write_text("host 127.0.0.1\n", encoding="utf-8")

    # the index still holds the address even though the file on disk is clean
    assert main(["sanitize", "--root", str(repo)]) == 0
    capsys.readouterr()
    assert main(["sanitize", "--root", str(repo), "--staged"]) == 1
    out = capsys.readouterr().out
    assert "(staged:" in out
    assert "staged.md:1" in out

    subprocess.run(["git", "-C", str(repo), "add", "staged.md"], check=True)
    assert main(["sanitize", "--root", str(repo), "--staged"]) == 0
    assert "no findings" in capsys.readouterr().out


@pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")
def test_sanitize_staged_outside_a_repository_is_a_usage_error(tmp_path, capsys):
    assert main(["sanitize", "--root", str(tmp_path), "--staged"]) == 2
    assert "git" in capsys.readouterr().err


@pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")
def test_sanitize_install_hook_reports_installed(tmp_path, capsys):
    repo = _git_repo(tmp_path)
    assert main(["sanitize", "--root", str(repo), "--install-hook"]) == 0
    out = capsys.readouterr().out
    assert "installed" in out
    assert "pre-push" in out
    assert "macops sanitize" in out

    capsys.readouterr()
    assert main(["sanitize", "--root", str(repo), "--install-hook"]) == 0
    assert "already installed" in capsys.readouterr().out


@pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")
def test_sanitize_install_hook_json(tmp_path, capsys):
    repo = _git_repo(tmp_path)
    assert main(["sanitize", "--root", str(repo), "--install-hook", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["hook"]["action"] == "installed"
    assert payload["hook"]["path"].endswith("pre-push")
    assert payload["hook"]["backup"] is None


@pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")
def test_sanitize_install_hook_refuses_a_foreign_hook(tmp_path, capsys):
    repo = _git_repo(tmp_path)
    hooks = repo / ".git" / "hooks"
    hooks.mkdir(parents=True, exist_ok=True)
    (hooks / "pre-push").write_text("#!/bin/sh\necho mine\n", encoding="utf-8")

    assert main(["sanitize", "--root", str(repo), "--install-hook"]) == 2
    err = capsys.readouterr().err
    assert "--force" in err
    assert (hooks / "pre-push").read_text(encoding="utf-8").strip().endswith("echo mine")


@pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")
def test_sanitize_install_hook_force_keeps_a_backup(tmp_path, capsys):
    repo = _git_repo(tmp_path)
    hooks = repo / ".git" / "hooks"
    hooks.mkdir(parents=True, exist_ok=True)
    (hooks / "pre-push").write_text("#!/bin/sh\necho mine\n", encoding="utf-8")

    assert main(["sanitize", "--root", str(repo), "--install-hook", "--force"]) == 0
    out = capsys.readouterr().out
    assert "kept the previous hook" in out
    assert (hooks / "pre-push.pre-macops").read_text(encoding="utf-8").strip().endswith("echo mine")


def test_sanitize_force_without_install_hook_is_a_usage_error(tmp_path, capsys):
    assert main(["sanitize", "--root", str(tmp_path), "--force"]) == 2
    assert "--install-hook" in capsys.readouterr().err


@pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")
def test_sanitize_staged_and_install_hook_conflict(tmp_path, capsys):
    repo = _git_repo(tmp_path)
    assert main(["sanitize", "--root", str(repo), "--install-hook", "--staged"]) == 2
    assert "--install-hook" in capsys.readouterr().err
