"""Documentation and examples must stay true to the code."""

from __future__ import annotations

import importlib.metadata
import json
import re
from pathlib import Path

import pytest

from mac_headless_ops import __version__
from mac_headless_ops.demo import render_demo
from mac_headless_ops.launchd import FIELDS, JobSpec, errors_only, validate

_DEMO_BLOCK = re.compile(
    r"<!-- macops-demo:start -->\n```console\n\$ macops demo\n(.*?)```\n<!-- macops-demo:end -->",
    re.DOTALL,
)


def _example_paths(repo_root: Path) -> list[Path]:
    return sorted((repo_root / "examples" / "launchd").glob("*.json"))


def test_pyproject_declares_the_cli_and_python_version(repo_root):
    # Read as text on purpose: tomllib only joins the standard library in 3.11.
    text = (repo_root / "pyproject.toml").read_text(encoding="utf-8")
    assert 'name = "mac-headless-ops"' in text
    assert 'macops = "mac_headless_ops.cli:main"' in text
    assert 'requires-python = ">=3.10"' in text
    assert "dependencies = []" in text


def test_installed_distribution_exposes_the_console_script():
    entry_points = importlib.metadata.entry_points()
    scripts = [
        entry for entry in entry_points.select(group="console_scripts") if entry.name == "macops"
    ]
    if not scripts:
        pytest.skip("the package is not installed in this environment")
    assert scripts[0].value == "mac_headless_ops.cli:main"


def test_readme_covers_install_usage_and_license(repo_root):
    readme = (repo_root / "README.md").read_text(encoding="utf-8")
    for needle in (
        "pip install",
        "macops doctor",
        "macops governor plan",
        "macops launchd render",
        "macops sanitize --root",
        "--install-hook",
        "MIT",
        "--fixture",
    ):
        assert needle in readme, f"README is missing {needle!r}"


def test_readme_states_the_safety_model(repo_root):
    readme = (repo_root / "README.md").read_text(encoding="utf-8").lower()
    assert "read-only" in readme
    assert "does not install" in readme or "nothing is installed" in readme


def test_contributing_exists(repo_root):
    text = (repo_root / "CONTRIBUTING.md").read_text(encoding="utf-8")
    assert "pytest" in text
    assert "ruff" in text


def test_example_jobs_use_known_fields(repo_root):
    paths = _example_paths(repo_root)
    assert paths, "expected at least one example job"
    for path in paths:
        payload = json.loads(path.read_text(encoding="utf-8"))
        assert set(payload) <= set(FIELDS), f"{path.name} uses an unknown field"


def test_example_jobs_validate_cleanly(repo_root):
    for path in _example_paths(repo_root):
        spec = JobSpec.from_file(path)
        assert errors_only(validate(spec)) == [], f"{path.name} has validation errors"


def test_readme_demo_block_is_the_real_macops_demo_output(repo_root):
    readme = (repo_root / "README.md").read_text(encoding="utf-8")
    match = _DEMO_BLOCK.search(readme)
    assert match, "README is missing the <!-- macops-demo:start --> console block"
    assert match.group(1) == render_demo()


def test_readme_doctor_summary_matches_the_fixtures(repo_root):
    readme = (repo_root / "README.md").read_text(encoding="utf-8")
    assert "Summary: 11 ok, 0 warn, 0 fail, 0 skip" in readme


def test_readme_links_codespaces_and_the_terminal_demo(repo_root):
    readme = (repo_root / "README.md").read_text(encoding="utf-8")
    assert "codespaces.new/linrise/mac-headless-ops" in readme
    assert "docs/demo.gif" in readme
    assert "macops demo" in readme


def test_demo_gif_is_a_gif(repo_root):
    path = repo_root / "docs" / "demo.gif"
    data = path.read_bytes()
    assert data[:6] in (b"GIF87a", b"GIF89a")
    assert len(data) < 2 * 1024 * 1024


def test_devcontainer_installs_the_package_and_runs_the_demo(repo_root):
    text = (repo_root / ".devcontainer" / "devcontainer.json").read_text(encoding="utf-8")
    payload = json.loads(text)
    assert payload["name"]
    assert "image" in payload or "build" in payload
    command = payload["postCreateCommand"]
    assert "pip install" in command
    assert "demo" in command
    assert "vscode" in payload["customizations"]


def test_changelog_records_the_current_version(repo_root):
    text = (repo_root / "CHANGELOG.md").read_text(encoding="utf-8")
    assert "Keep a Changelog" in text
    assert f"## [{__version__}]" in text
    assert "macops demo" in text
