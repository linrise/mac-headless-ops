"""Command execution behind a tiny interface.

The toolkit never calls :mod:`subprocess` from its parsing code. It talks to a
:class:`CommandRunner`, which yields :class:`CommandResult` objects:

* :class:`SubprocessRunner` runs the real command (macOS, or Linux for tests).
* :class:`FixtureRunner` replays recorded output from a directory, so the tool
  can be demonstrated and regression-tested on any platform.

A fixture directory maps a known command to a text file. ``platform.txt`` is
optional and overrides the detected platform name.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, runtime_checkable


@dataclass(frozen=True)
class CommandResult:
    """The outcome of one command invocation."""

    argv: tuple[str, ...]
    returncode: int
    stdout: str = ""
    stderr: str = ""

    @property
    def ok(self) -> bool:
        return self.returncode == 0

    @property
    def missing(self) -> bool:
        """True when the command itself could not be found (exit code 127)."""
        return self.returncode == 127


@runtime_checkable
class CommandRunner(Protocol):
    """Anything that can run a command and return its captured output."""

    def run(self, argv: list[str]) -> CommandResult:  # pragma: no cover - protocol
        ...


class SubprocessRunner:
    """Run real commands with a timeout and captured output."""

    def __init__(self, timeout: float = 10.0) -> None:
        self.timeout = timeout

    def run(self, argv: list[str]) -> CommandResult:
        try:
            completed = subprocess.run(
                argv,
                capture_output=True,
                text=True,
                timeout=self.timeout,
                check=False,
            )
        except FileNotFoundError:
            return CommandResult(tuple(argv), 127, "", f"{argv[0]}: command not found")
        except subprocess.TimeoutExpired:
            return CommandResult(tuple(argv), 124, "", f"{argv[0]}: timed out")
        except OSError as exc:  # pragma: no cover - platform specific
            return CommandResult(tuple(argv), 126, "", str(exc))
        return CommandResult(
            tuple(argv),
            completed.returncode,
            completed.stdout or "",
            completed.stderr or "",
        )


class FixtureRunner:
    """Replay recorded command output from a directory.

    Only commands listed in :data:`FIXTURE_FILES` are answered; anything else
    reports exit code 127, exactly like a missing binary.
    """

    FIXTURE_FILES: dict[tuple[str, ...], str] = {
        ("pmset", "-g", "custom"): "pmset-custom.txt",
        ("/usr/libexec/ApplicationFirewall/socketfilterfw", "--getglobalstate"): (
            "socketfilterfw-state.txt"
        ),
        ("systemsetup", "-getremotelogin"): "systemsetup-remotelogin.txt",
        ("netstat", "-an", "-p", "tcp"): "netstat-tcp.txt",
        ("df", "-kP", "/"): "df-root.txt",
        ("vm_stat",): "vm_stat.txt",
        ("sysctl", "-n", "hw.memsize"): "sysctl-memsize.txt",
        ("sysctl", "-n", "vm.swapusage"): "sysctl-swapusage.txt",
        ("sysctl", "-n", "machdep.cpu.brand_string"): "sysctl-cpu.txt",
        ("sw_vers", "-productVersion"): "sw_vers.txt",
    }

    PLATFORM_FILE = "platform.txt"

    def __init__(self, directory: str | Path) -> None:
        self.directory = Path(directory)
        if not self.directory.is_dir():
            raise FileNotFoundError(f"fixture directory not found: {self.directory}")

    @property
    def platform(self) -> str | None:
        path = self.directory / self.PLATFORM_FILE
        if not path.is_file():
            return None
        value = path.read_text(encoding="utf-8").strip()
        return value or None

    def run(self, argv: list[str]) -> CommandResult:
        filename = self.FIXTURE_FILES.get(tuple(argv))
        if filename is None:
            return CommandResult(tuple(argv), 127, "", "no fixture recorded for this command")
        path = self.directory / filename
        if not path.is_file():
            return CommandResult(tuple(argv), 127, "", f"fixture missing: {filename}")
        return CommandResult(tuple(argv), 0, path.read_text(encoding="utf-8"), "")
