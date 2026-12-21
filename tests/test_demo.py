"""The ``macops demo`` tour: synthetic, deterministic and host-free."""

from __future__ import annotations

from mac_headless_ops.cli import main
from mac_headless_ops.demo import SAMPLE_ROOT_PLACEHOLDER, render_demo
from mac_headless_ops.runner import SubprocessRunner


def test_demo_command_exits_zero_and_covers_every_tool(capsys):
    assert main(["demo"]) == 0
    out = capsys.readouterr().out
    for needle in (
        "synthetic data only",
        "[1/4] doctor",
        "[2/4] governor",
        "[3/4] launchd",
        "[4/4] sanitize",
        "Summary: 11 ok, 0 warn, 0 fail, 0 skip",
        "Verdict  ALLOW",
        "dev.example.macops-healthcheck: valid",
        "Summary: 4 finding(s) in 2 file(s)",
    ):
        assert needle in out


def test_demo_output_is_deterministic():
    assert render_demo() == render_demo()


def test_demo_masks_the_sample_secrets():
    out = render_demo()
    assert "***" in out
    leak_ip = ".".join(("10", "4", "5", "6"))
    leak_phone = "-".join(("010", "1234", "5678"))
    for fragment in ("A1b2C3d4E5f6G7h8I9j0K1l2", leak_ip, "example.invalid", leak_phone):
        assert fragment not in out


def test_demo_never_runs_a_real_command(monkeypatch):
    def fail(self, argv):  # noqa: ANN001, ANN201 - mirrors CommandRunner
        raise AssertionError(f"demo probed the host: {argv}")

    monkeypatch.setattr(SubprocessRunner, "run", fail)
    out = render_demo()
    assert "[4/4] sanitize" in out


def test_demo_hides_the_temporary_directory_path():
    out = render_demo()
    assert f"macops sanitize  (tree: {SAMPLE_ROOT_PLACEHOLDER}, 2 files)" in out
    assert "macops-demo-" not in out


def test_demo_fixtures_stay_in_sync_with_the_examples(repo_root):
    demo_dir = repo_root / "src" / "mac_headless_ops" / "demo_fixtures"
    example_dir = repo_root / "examples" / "fixtures"
    demo_files = sorted(path.name for path in demo_dir.iterdir() if path.is_file())
    example_files = sorted(path.name for path in example_dir.iterdir() if path.is_file())
    assert demo_files == example_files
    for name in demo_files:
        assert (demo_dir / name).read_bytes() == (example_dir / name).read_bytes()
