"""Shared pytest fixtures."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
for entry in (ROOT / "src", ROOT):
    if str(entry) not in sys.path:
        sys.path.insert(0, str(entry))


@pytest.fixture(scope="session")
def repo_root() -> Path:
    return ROOT


@pytest.fixture(scope="session")
def fixtures_dir() -> Path:
    return ROOT / "examples" / "fixtures"


class NoOutputRunner:
    """A runner that answers every command with 'not found'."""

    def run(self, argv):  # noqa: ANN001, ANN201 - mirrors CommandRunner
        from mac_headless_ops.runner import CommandResult

        return CommandResult(tuple(argv), 127, "", "command not found")


@pytest.fixture
def empty_runner() -> NoOutputRunner:
    return NoOutputRunner()
