"""The sanitize scanner, the git index mode and the pre-push hook.

Sample strings are assembled at runtime so that this file does not itself trip
the rules it tests.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from mac_headless_ops.sanitize import (
    HOOK_MARKER,
    MAX_BYTES,
    RULE_IDS,
    HookConflict,
    SanitizeError,
    hook_script,
    hooks_dir,
    install_hook,
    load_denylist,
    scan_repository,
    scan_text,
    scan_tree,
    staged_paths,
)

PRIVATE_IP = "10" + "." + "4.5.6"
CGNAT_IP = "100" + "." + "101.7.8"
PUBLIC_IP = "198" + "." + "51.100.9"
TOKEN = "gh" + "p_" + "A1b2C3d4E5f6G7h8I9j0"
EMAIL = "someone" + "@" + "internal.example"
PHONE = "010" + "-" + "1234" + "-" + "5678"
HOME_PATH = "/" + "Users" + "/someone/Library"
TUNNEL = "quick" + "-" + "tunnel." + "serveo" + ".net"
PRIVATE_KEY = "-----BEGIN " + "RSA PRIVATE KEY-----"
RRN = "900101" + "-" + "1234567"

needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")


# ---------------------------------------------------------------------------
# rules
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "rule"),
    [
        (f"contact {EMAIL} today", "email"),
        (f"host is {PRIVATE_IP}", "private-ipv4"),
        (f"mesh address {CGNAT_IP}", "private-ipv4"),
        (f"token {TOKEN}", "token"),
        (f"call {PHONE}", "phone-kr"),
        (f"born {RRN}", "rrn-kr"),
        (f"logs in {HOME_PATH}", "home-path"),
        (f"public url https://{TUNNEL}/x", "tunnel-host"),
        (PRIVATE_KEY, "private-key"),
    ],
    ids=[
        "email",
        "private-ipv4",
        "private-ipv4-mesh",
        "token",
        "phone",
        "rrn",
        "home-path",
        "tunnel",
        "private-key",
    ],
)
def test_each_rule_fires(text, rule):
    findings = scan_text(text, path="sample.md")
    assert [finding.rule for finding in findings] == [rule]
    assert rule in RULE_IDS


def test_loopback_and_documentation_addresses_are_allowed():
    text = f"bind 127.0.0.1 and 0.0.0.0, docs may use {PUBLIC_IP}"
    assert scan_text(text) == []


def test_denylist_matches_case_insensitively():
    findings = scan_text("This mentions SecretTerm here", denylist=("secretterm",))
    assert len(findings) == 1
    assert findings[0].rule == "denylist"


def test_denylist_file_ignores_comments_and_blanks(tmp_path):
    path = tmp_path / "terms.txt"
    path.write_text("# comment\n\nfirst\nsecond\n", encoding="utf-8")
    assert load_denylist(path) == ("first", "second")
    assert load_denylist(None) == ()


def test_line_numbers_are_reported():
    findings = scan_text("clean\nstill clean\n" + EMAIL + "\n")
    assert findings[0].line == 3


def test_findings_print_path_line_and_rule():
    finding = scan_text(EMAIL, path="docs/note.md")[0]
    assert str(finding).startswith("docs/note.md:1: email:")


def test_findings_do_not_echo_the_matched_value():
    finding = scan_text(f"token = {TOKEN}")[0]
    assert TOKEN not in str(finding)
    assert "***" in str(finding)
    assert TOKEN not in json.dumps(finding.to_dict())


def test_long_lines_keep_context_on_both_sides():
    finding = scan_text("z" * 80 + TOKEN + "/" * 80)[0]
    assert finding.excerpt.startswith("...")
    assert finding.excerpt.endswith("...")


# ---------------------------------------------------------------------------
# trees
# ---------------------------------------------------------------------------


def test_scan_tree_reports_relative_paths(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "settings.py").write_text(f"HOST = '{PRIVATE_IP}'\n", encoding="utf-8")
    findings = scan_tree(tmp_path)
    assert [finding.path for finding in findings] == ["src/settings.py"]
    assert findings[0].line == 1


def test_scan_tree_skips_noise_directories(tmp_path):
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "config").write_text(f"x {EMAIL}\n", encoding="utf-8")
    (tmp_path / "__pycache__").mkdir()
    (tmp_path / "__pycache__" / "notes.txt").write_text(f"x {EMAIL}\n", encoding="utf-8")
    (tmp_path / "keep.txt").write_text("clean\n", encoding="utf-8")
    assert scan_tree(tmp_path) == []


def test_scan_tree_skips_binary_and_oversized_files(tmp_path):
    (tmp_path / "blob.bin").write_bytes(b"\x00" + EMAIL.encode("utf-8"))
    (tmp_path / "big.txt").write_text("x" * (MAX_BYTES + 10), encoding="utf-8")
    assert scan_tree(tmp_path) == []


def test_scan_tree_survives_undecodable_bytes(tmp_path):
    (tmp_path / "latin.txt").write_bytes(b"caf\xe9 " + EMAIL.encode("utf-8"))
    findings = scan_tree(tmp_path)
    assert [finding.rule for finding in findings] == ["email"]


def test_scan_repository_reports_counts_and_exit_code(tmp_path):
    (tmp_path / "clean.md").write_text("nothing to see\n", encoding="utf-8")
    (tmp_path / "dirty.md").write_text(f"{EMAIL}\n{TOKEN}\n", encoding="utf-8")
    scan = scan_repository(tmp_path)
    assert scan.mode == "tree"
    assert scan.clean is False
    assert scan.exit_code() == 1
    assert len(scan.files) == 2
    assert scan.counts() == {"email": 1, "token": 1}


def test_clean_scan_exits_zero(tmp_path):
    (tmp_path / "readme.md").write_text(f"see {PUBLIC_IP}\n", encoding="utf-8")
    scan = scan_repository(tmp_path)
    assert scan.clean is True
    assert scan.exit_code() == 0
    assert "no findings" in scan.render_text()


def test_scan_render_text_lists_every_finding(tmp_path):
    (tmp_path / "notes.md").write_text(f"mail {EMAIL}\nhost {PRIVATE_IP}\n", encoding="utf-8")
    text = scan_repository(tmp_path).render_text()
    assert "notes.md:1" in text
    assert "notes.md:2" in text
    assert "Summary: 2 finding(s)" in text
    assert "email 1" in text


def test_scan_json_is_machine_readable(tmp_path):
    (tmp_path / "notes.md").write_text(f"mail {EMAIL}\n", encoding="utf-8")
    payload = json.loads(scan_repository(tmp_path).to_json())
    assert payload["tool"] == "macops"
    assert payload["mode"] == "tree"
    assert payload["clean"] is False
    assert payload["exit_code"] == 1
    assert payload["files_scanned"] == 1
    assert payload["summary"] == {"email": 1}
    assert payload["findings"][0]["path"] == "notes.md"
    assert EMAIL not in json.dumps(payload)


def test_missing_root_is_an_error(tmp_path):
    with pytest.raises(SanitizeError):
        scan_repository(tmp_path / "absent")


def test_denylist_terms_are_counted(tmp_path):
    (tmp_path / "notes.md").write_text("uses SecretTerm\n", encoding="utf-8")
    scan = scan_repository(tmp_path, denylist=("secretterm",))
    assert scan.denylist_terms == 1
    assert scan.counts() == {"denylist": 1}


# ---------------------------------------------------------------------------
# the git index
# ---------------------------------------------------------------------------


def _git_repo(path: Path) -> Path:
    email = "test" + "@" + "example.invalid"
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    subprocess.run(["git", "-C", str(path), "config", "user.name", "Test"], check=True)
    subprocess.run(["git", "-C", str(path), "config", "user.email", email], check=True)
    return path


@needs_git
def test_staged_mode_reports_only_the_index(tmp_path):
    repo = _git_repo(tmp_path)
    (repo / "staged.md").write_text(f"mail {EMAIL}\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "staged.md"], check=True)
    (repo / "untracked.md").write_text(f"mail {EMAIL}\n", encoding="utf-8")

    assert staged_paths(repo) == ("staged.md",)
    scan = scan_repository(repo, staged=True)
    assert scan.mode == "staged"
    assert scan.files == ("staged.md",)
    assert [finding.path for finding in scan.findings] == ["staged.md"]


@needs_git
def test_staged_mode_reads_the_index_not_the_working_tree(tmp_path):
    repo = _git_repo(tmp_path)
    (repo / "notes.md").write_text(f"mail {EMAIL}\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "notes.md"], check=True)
    (repo / "notes.md").write_text("mail is clean now\n", encoding="utf-8")

    assert scan_repository(repo).clean is True
    staged = scan_repository(repo, staged=True)
    assert [finding.rule for finding in staged.findings] == ["email"]


@needs_git
def test_staged_mode_is_empty_on_a_clean_index(tmp_path):
    repo = _git_repo(tmp_path)
    (repo / "ok.md").write_text("clean\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "ok.md"], check=True)
    scan = scan_repository(repo, staged=True)
    assert scan.clean is True
    assert scan.exit_code() == 0


@needs_git
def test_staged_mode_ignores_deleted_and_skipped_paths(tmp_path):
    repo = _git_repo(tmp_path)
    (repo / "gone.md").write_text("clean\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "gone.md"], check=True)
    subprocess.run(["git", "-C", str(repo), "rm", "-q", "--cached", "gone.md"], check=True)
    (repo / ".git" / "scratch.txt").write_text(f"{EMAIL}\n", encoding="utf-8")
    scan = scan_repository(repo, staged=True)
    assert scan.files == ()
    assert scan.clean is True


def test_staged_mode_outside_a_repository_is_an_error(tmp_path):
    with pytest.raises(SanitizeError):
        scan_repository(tmp_path, staged=True)


# ---------------------------------------------------------------------------
# the hook
# ---------------------------------------------------------------------------


def test_hook_script_has_a_shebang_and_the_marker():
    script = hook_script(sys.executable)
    assert script.startswith("#!/bin/sh\n")
    assert HOOK_MARKER in script
    assert "mac_headless_ops sanitize" in script


def test_hook_script_quotes_the_interpreter():
    assert "'" in hook_script("/opt/py thons/python3")


@needs_git
def test_install_hook_writes_an_executable_file(tmp_path):
    repo = _git_repo(tmp_path)
    result = install_hook(repo, python=sys.executable)
    assert result.action == "installed"
    assert result.backup is None
    assert result.path == hooks_dir(repo) / "pre-push"
    assert result.path.is_file()
    assert result.path.stat().st_mode & 0o111
    assert HOOK_MARKER in result.path.read_text(encoding="utf-8")


@needs_git
def test_installing_twice_changes_nothing(tmp_path):
    repo = _git_repo(tmp_path)
    first = install_hook(repo, python=sys.executable)
    before = first.path.read_text(encoding="utf-8")
    second = install_hook(repo, python=sys.executable)
    assert second.action == "unchanged"
    assert second.path.read_text(encoding="utf-8") == before


@needs_git
def test_an_older_macops_hook_is_refreshed(tmp_path):
    repo = _git_repo(tmp_path)
    target = hooks_dir(repo) / "pre-push"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(f"#!/bin/sh\n{HOOK_MARKER}\nold body\n", encoding="utf-8")
    result = install_hook(repo, python=sys.executable)
    assert result.action == "updated"
    assert "mac_headless_ops sanitize" in target.read_text(encoding="utf-8")


@needs_git
def test_a_foreign_hook_is_left_alone_by_default(tmp_path):
    repo = _git_repo(tmp_path)
    target = hooks_dir(repo) / "pre-push"
    target.parent.mkdir(parents=True, exist_ok=True)
    original = "#!/bin/sh\necho custom\n"
    target.write_text(original, encoding="utf-8")

    with pytest.raises(HookConflict) as excinfo:
        install_hook(repo, python=sys.executable)
    assert "--force" in str(excinfo.value)
    assert target.read_text(encoding="utf-8") == original


@needs_git
def test_force_keeps_the_foreign_hook_as_a_backup(tmp_path):
    repo = _git_repo(tmp_path)
    target = hooks_dir(repo) / "pre-push"
    target.parent.mkdir(parents=True, exist_ok=True)
    original = "#!/bin/sh\necho custom\n"
    target.write_text(original, encoding="utf-8")

    result = install_hook(repo, force=True, python=sys.executable)
    assert result.action == "installed"
    assert result.backup is not None
    assert result.backup.read_text(encoding="utf-8") == original
    assert HOOK_MARKER in target.read_text(encoding="utf-8")


@needs_git
def test_force_refuses_to_destroy_an_existing_backup(tmp_path):
    repo = _git_repo(tmp_path)
    target = hooks_dir(repo) / "pre-push"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("#!/bin/sh\necho custom\n", encoding="utf-8")
    backup = target.with_name(target.name + ".pre-macops")
    backup.write_text("#!/bin/sh\necho earlier\n", encoding="utf-8")

    with pytest.raises(HookConflict):
        install_hook(repo, force=True, python=sys.executable)
    assert target.read_text(encoding="utf-8").strip().endswith("echo custom")


@needs_git
def test_a_foreign_symlinked_hook_is_not_overwritten(tmp_path):
    repo = _git_repo(tmp_path)
    hooks = hooks_dir(repo)
    hooks.mkdir(parents=True, exist_ok=True)
    elsewhere = tmp_path / "shared-hook.sh"
    elsewhere.write_text("#!/bin/sh\necho shared\n", encoding="utf-8")
    (hooks / "pre-push").symlink_to(elsewhere)

    with pytest.raises(HookConflict):
        install_hook(repo, python=sys.executable)
    assert elsewhere.read_text(encoding="utf-8").strip().endswith("echo shared")


@needs_git
def test_hooks_dir_follows_core_hooks_path(tmp_path):
    repo = _git_repo(tmp_path)
    subprocess.run(["git", "-C", str(repo), "config", "core.hooksPath", "custom-hooks"], check=True)
    directory = hooks_dir(repo)
    assert directory.name == "custom-hooks"
    result = install_hook(repo, python=sys.executable)
    assert result.path.parent.name == "custom-hooks"
    assert result.path.is_file()


def test_hooks_dir_outside_a_repository_is_an_error(tmp_path):
    with pytest.raises(SanitizeError):
        hooks_dir(tmp_path)


@needs_git
def test_the_installed_hook_is_valid_shell(tmp_path):
    repo = _git_repo(tmp_path)
    result = install_hook(repo, python=sys.executable)
    shell = shutil.which("sh")
    if shell is None:
        pytest.skip("no POSIX shell available")
    completed = subprocess.run(
        [shell, "-n", str(result.path)], capture_output=True, text=True, check=False
    )
    assert completed.returncode == 0, completed.stderr
