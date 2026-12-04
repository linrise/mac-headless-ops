"""Generate and validate ``launchd`` property lists.

Hand-written plists are the usual way a headless Mac loses its scheduler: a
typo in ``Label``, a ``~`` in ``StandardOutPath`` (launchd does not expand it),
or ``KeepAlive`` combined with ``StartInterval`` (launchd rejects the pair) all
fail at load time with unhelpful messages, or silently never run.

``macops launchd`` takes a small JSON job description, validates it against
those traps, and only then renders a plist. Nothing is installed and nothing
is loaded by this module; it prints the file and the command to load it.
"""

from __future__ import annotations

import difflib
import json
import plistlib
import re
from dataclasses import dataclass
from pathlib import Path

DOMAINS = ("user", "system")

#: Where a rendered plist belongs, per domain.
INSTALL_DIRS = {
    "user": "~/Library/LaunchAgents",
    "system": "/Library/LaunchDaemons",
}

#: Fields accepted in a job description.
FIELDS = (
    "label",
    "program",
    "args",
    "domain",
    "run_at_load",
    "keep_alive",
    "start_interval",
    "start_calendar",
    "working_directory",
    "stdout_path",
    "stderr_path",
    "environment",
    "process_type",
    "throttle_interval",
    "nice",
    "low_priority_io",
)

PROCESS_TYPES = ("Background", "Standard", "Adaptive", "Interactive")

CALENDAR_KEYS = {
    "Minute": (0, 59),
    "Hour": (0, 23),
    "Weekday": (0, 7),
    "Day": (1, 31),
    "Month": (1, 12),
}

_LABEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_ENV_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

#: Substrings that mean "this file was copied from a template and not filled in".
PLACEHOLDER_MARKERS = ("{{", "}}", "<", ">", "CHANGEME", "YOUR_", "REPLACE_ME", "TODO")


class SpecError(ValueError):
    """Raised when a job description cannot even be read."""


@dataclass(frozen=True)
class Issue:
    """One validation finding."""

    severity: str
    field: str
    message: str

    @property
    def is_error(self) -> bool:
        return self.severity == "error"

    def __str__(self) -> str:
        return f"{self.severity}: {self.field}: {self.message}"


@dataclass(frozen=True)
class JobSpec:
    """A validated-by-shape launchd job description."""

    label: str
    program: str
    args: tuple[str, ...] = ()
    domain: str = "user"
    run_at_load: bool = True
    keep_alive: bool = False
    start_interval: int | None = None
    start_calendar: tuple[dict[str, int], ...] = ()
    working_directory: str | None = None
    stdout_path: str | None = None
    stderr_path: str | None = None
    environment: tuple[tuple[str, str], ...] = ()
    process_type: str | None = None
    throttle_interval: int | None = None
    nice: int | None = None
    low_priority_io: bool = False

    # -- construction -----------------------------------------------------
    @classmethod
    def from_dict(cls, data: dict[str, object]) -> JobSpec:
        if not isinstance(data, dict):
            raise SpecError("job description must be a JSON object")
        unknown = [key for key in data if key not in FIELDS]
        if unknown:
            hints = []
            for key in unknown:
                close = difflib.get_close_matches(key, FIELDS, n=1)
                hints.append(f"{key!r}" + (f" (did you mean {close[0]!r}?)" if close else ""))
            raise SpecError(
                "unknown field(s): " + ", ".join(hints) + "; allowed: " + ", ".join(FIELDS)
            )

        label = _require_str(data, "label")
        program = _require_str(data, "program")
        domain = data.get("domain", "user")
        if not isinstance(domain, str):
            raise SpecError("'domain' must be 'user' or 'system'")
        args = _string_list(data, "args")
        calendar = _calendar_entries(data.get("start_calendar"))
        environment = data.get("environment", {})
        if not isinstance(environment, dict) or not all(
            isinstance(k, str) and isinstance(v, str) for k, v in environment.items()
        ):
            raise SpecError("'environment' must be an object of string values")

        spec = cls(
            label=label,
            program=program,
            args=args,
            domain=domain,
            run_at_load=_bool(data, "run_at_load", True),
            keep_alive=_bool(data, "keep_alive", False),
            start_interval=_optional_int(data, "start_interval"),
            start_calendar=calendar,
            working_directory=_optional_str(data, "working_directory"),
            stdout_path=_optional_str(data, "stdout_path"),
            stderr_path=_optional_str(data, "stderr_path"),
            environment=tuple(sorted(environment.items())),
            process_type=_optional_str(data, "process_type"),
            throttle_interval=_optional_int(data, "throttle_interval"),
            nice=_optional_int(data, "nice"),
            low_priority_io=_bool(data, "low_priority_io", False),
        )
        return spec

    @classmethod
    def from_json(cls, text: str) -> JobSpec:
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise SpecError(f"invalid JSON: {exc}") from exc
        return cls.from_dict(data)

    @classmethod
    def from_file(cls, path: str | Path) -> JobSpec:
        return cls.from_json(Path(path).read_text(encoding="utf-8"))

    # -- serialisation ----------------------------------------------------
    def to_dict(self) -> dict[str, object]:
        payload: dict[str, object] = {
            "label": self.label,
            "program": self.program,
            "domain": self.domain,
        }
        if self.args:
            payload["args"] = list(self.args)
        payload["run_at_load"] = self.run_at_load
        payload["keep_alive"] = self.keep_alive
        if self.start_interval is not None:
            payload["start_interval"] = self.start_interval
        if self.start_calendar:
            payload["start_calendar"] = [dict(entry) for entry in self.start_calendar]
        if self.working_directory:
            payload["working_directory"] = self.working_directory
        if self.stdout_path:
            payload["stdout_path"] = self.stdout_path
        if self.stderr_path:
            payload["stderr_path"] = self.stderr_path
        if self.environment:
            payload["environment"] = dict(self.environment)
        if self.process_type:
            payload["process_type"] = self.process_type
        if self.throttle_interval is not None:
            payload["throttle_interval"] = self.throttle_interval
        if self.nice is not None:
            payload["nice"] = self.nice
        if self.low_priority_io:
            payload["low_priority_io"] = True
        return payload

    @property
    def filename(self) -> str:
        return f"{self.label}.plist"

    @property
    def install_path(self) -> str:
        return f"{INSTALL_DIRS.get(self.domain, INSTALL_DIRS['user'])}/{self.filename}"

    def plist_payload(self) -> dict[str, object]:
        """The dict launchd will read, ready for ``plistlib``."""
        payload: dict[str, object] = {
            "Label": self.label,
            "ProgramArguments": [self.program, *self.args],
        }
        if self.run_at_load:
            payload["RunAtLoad"] = True
        if self.keep_alive:
            payload["KeepAlive"] = True
        if self.start_interval is not None:
            payload["StartInterval"] = int(self.start_interval)
        if self.start_calendar:
            entries: object
            if len(self.start_calendar) == 1:
                entries = dict(self.start_calendar[0])
            else:
                entries = [dict(entry) for entry in self.start_calendar]
            payload["StartCalendarInterval"] = entries
        if self.working_directory:
            payload["WorkingDirectory"] = self.working_directory
        if self.stdout_path:
            payload["StandardOutPath"] = self.stdout_path
        if self.stderr_path:
            payload["StandardErrorPath"] = self.stderr_path
        if self.environment:
            payload["EnvironmentVariables"] = dict(self.environment)
        if self.process_type:
            payload["ProcessType"] = self.process_type
        if self.throttle_interval is not None:
            payload["ThrottleInterval"] = int(self.throttle_interval)
        if self.nice is not None:
            payload["Nice"] = int(self.nice)
        if self.low_priority_io:
            payload["LowPriorityIO"] = True
        return payload

    def render(self) -> str:
        """Render the plist as XML text."""
        return plistlib.dumps(self.plist_payload(), fmt=plistlib.FMT_XML, sort_keys=True).decode(
            "utf-8"
        )

    def bootstrap_command(self) -> str:
        if self.domain == "system":
            return f"sudo launchctl bootstrap system {self.install_path}"
        return f"launchctl bootstrap gui/$(id -u) {self.install_path}"


# ---------------------------------------------------------------------------
# field helpers
# ---------------------------------------------------------------------------


def _require_str(data: dict[str, object], key: str) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value.strip():
        raise SpecError(f"'{key}' is required and must be a non-empty string")
    return value.strip()


def _optional_str(data: dict[str, object], key: str) -> str | None:
    value = data.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise SpecError(f"'{key}' must be a string")
    return value


def _bool(data: dict[str, object], key: str, default: bool) -> bool:
    value = data.get(key, default)
    if not isinstance(value, bool):
        raise SpecError(f"'{key}' must be true or false")
    return value


def _optional_int(data: dict[str, object], key: str) -> int | None:
    value = data.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise SpecError(f"'{key}' must be an integer")
    return value


def _string_list(data: dict[str, object], key: str) -> tuple[str, ...]:
    value = data.get(key)
    if value is None:
        return ()
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise SpecError(f"'{key}' must be a list of strings")
    return tuple(value)


def _calendar_entries(value: object) -> tuple[dict[str, int], ...]:
    if value is None:
        return ()
    entries: list[object]
    if isinstance(value, dict):
        entries = [value]
    elif isinstance(value, list):
        entries = list(value)
    else:
        raise SpecError("'start_calendar' must be an object or a list of objects")
    result: list[dict[str, int]] = []
    for entry in entries:
        if not isinstance(entry, dict) or not entry:
            raise SpecError("each 'start_calendar' entry must be a non-empty object")
        cleaned: dict[str, int] = {}
        for key, item in entry.items():
            if key not in CALENDAR_KEYS:
                allowed = ", ".join(CALENDAR_KEYS)
                raise SpecError(f"unknown calendar key {key!r}; allowed: {allowed}")
            if isinstance(item, bool) or not isinstance(item, int):
                raise SpecError(f"calendar key {key!r} must be an integer")
            cleaned[key] = item
        result.append(cleaned)
    return tuple(result)


# ---------------------------------------------------------------------------
# validation
# ---------------------------------------------------------------------------


def _has_placeholder(text: str) -> bool:
    return any(marker in text for marker in PLACEHOLDER_MARKERS)


def _is_absolute(path: str) -> bool:
    return path.startswith("/")


def validate(spec: JobSpec) -> list[Issue]:
    """Return every problem found in ``spec``; errors block rendering."""
    issues: list[Issue] = []

    def error(field_name: str, message: str) -> None:
        issues.append(Issue("error", field_name, message))

    def warning(field_name: str, message: str) -> None:
        issues.append(Issue("warning", field_name, message))

    # label
    if _has_placeholder(spec.label):
        error("label", "label still contains a template placeholder")
    elif not _LABEL_RE.match(spec.label):
        error("label", "label must use only letters, digits, dots, dashes and underscores")
    elif spec.label.lower().startswith("com.apple."):
        error("label", "labels starting with 'com.apple.' are reserved for Apple")
    elif "." not in spec.label:
        warning(
            "label",
            "launchd labels conventionally use reverse-DNS form, e.g. 'dev.example.backup'",
        )

    # domain
    if spec.domain not in DOMAINS:
        error("domain", f"domain must be one of {', '.join(DOMAINS)}")

    # program and arguments
    if _has_placeholder(spec.program):
        error("program", "program still contains a template placeholder")
    elif not _is_absolute(spec.program):
        error("program", "program must be an absolute path; launchd does not use $PATH")
    if spec.program.startswith("~"):
        error("program", "launchd does not expand '~' in paths")
    for index, arg in enumerate(spec.args):
        if _has_placeholder(arg):
            error(f"args[{index}]", "argument still contains a template placeholder")

    # scheduling conflicts
    if spec.keep_alive and spec.start_interval is not None:
        error("keep_alive", "KeepAlive and StartInterval cannot be combined in one job")
    if spec.start_interval is not None and spec.start_interval < 10:
        warning("start_interval", "intervals under 10 s are throttled by launchd")
    if spec.start_calendar:
        for entry in spec.start_calendar:
            if not entry:
                error("start_calendar", "calendar entries must not be empty")
            for key, value in entry.items():
                if key in CALENDAR_KEYS:
                    low, high = CALENDAR_KEYS[key]
                    if not low <= value <= high:
                        error("start_calendar", f"{key}={value} is outside {low}-{high}")
        if spec.keep_alive:
            warning(
                "keep_alive",
                "KeepAlive with a calendar schedule restarts the job even when it exits cleanly",
            )

    # paths
    for field_name in ("working_directory", "stdout_path", "stderr_path"):
        value = getattr(spec, field_name)
        if value is None:
            continue
        if "~" in value:
            error(field_name, "launchd does not expand '~'; use an absolute path")
        elif not _is_absolute(value):
            error(field_name, "must be an absolute path")
        elif _has_placeholder(value):
            error(field_name, "path still contains a template placeholder")

    if spec.stdout_path and spec.stderr_path and spec.stdout_path == spec.stderr_path:
        warning(
            "stderr_path",
            "stdout and stderr share one file; interleaved writes make failures hard to read",
        )
    if spec.stdout_path is None:
        warning("stdout_path", "no StandardOutPath: output is discarded")
    if spec.stderr_path is None:
        warning("stderr_path", "no StandardErrorPath: failures leave no trace")
    for field_name in ("stdout_path", "stderr_path"):
        value = getattr(spec, field_name)
        if value and value.startswith(("/tmp/", "/private/tmp/")):
            warning(field_name, "/tmp is cleared periodically; scheduled output will vanish")

    # environment
    for key, _value in spec.environment:
        if not _ENV_KEY_RE.match(key):
            error("environment", f"{key!r} is not a valid environment variable name")

    # process type
    if spec.process_type is not None and spec.process_type not in PROCESS_TYPES:
        error("process_type", f"process_type must be one of {', '.join(PROCESS_TYPES)}")

    # domain specific rules
    if spec.domain == "user":
        if spec.program.startswith("/private/var/"):
            warning(
                "program",
                "system daemons live under /private/var; this may need domain 'system'",
            )
        if spec.throttle_interval is not None and spec.throttle_interval < 0:
            error("throttle_interval", "throttle_interval must not be negative")
    else:
        if spec.working_directory and spec.working_directory.startswith(("/Users/", "~")):
            error(
                "working_directory",
                "system daemons run as root; keep their working directory outside user homes",
            )
        if spec.domain == "system" and spec.stdout_path and spec.stdout_path.startswith("/Users/"):
            warning(
                "stdout_path",
                "logs inside a user home from a system daemon may become unreadable after a reboot",
            )

    if spec.nice is not None and not -20 <= spec.nice <= 20:
        error("nice", "nice must be within -20..20")

    return issues


def errors_only(issues: list[Issue]) -> list[Issue]:
    return [issue for issue in issues if issue.is_error]


def render_checked(spec: JobSpec) -> str:
    """Render only when validation produced no errors."""
    issues = validate(spec)
    errors = errors_only(issues)
    if errors:
        raise SpecError("; ".join(str(issue) for issue in errors))
    return spec.render()


def load_json_file(path: str | Path) -> dict[str, object]:
    text = Path(path).read_text(encoding="utf-8")
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise SpecError(f"invalid JSON in {path}: {exc}") from exc
    return data


DEFAULT_EXAMPLE: dict[str, object] = {
    "label": "dev.example.macops-healthcheck",
    "program": "/opt/homebrew/bin/macops",
    "args": ["doctor", "--json", "--exit-zero"],
    "domain": "user",
    "run_at_load": True,
    "start_calendar": {"Hour": 9, "Minute": 0},
    "stdout_path": "/usr/local/var/log/macops/healthcheck.log",
    "stderr_path": "/usr/local/var/log/macops/healthcheck.err",
    "environment": {"PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"},
    "process_type": "Background",
}


def example_spec(domain: str = "user") -> JobSpec:
    """A complete, valid starting point for ``macops launchd example``."""
    data = dict(DEFAULT_EXAMPLE)
    data["domain"] = domain
    if domain == "system":
        data["stdout_path"] = "/var/log/macops-healthcheck.log"
        data["stderr_path"] = "/var/log/macops-healthcheck.err"
        data["environment"] = {"PATH": "/usr/local/bin:/usr/bin:/bin"}
    return JobSpec.from_dict(data)


__all__ = [
    "CALENDAR_KEYS",
    "DEFAULT_EXAMPLE",
    "DOMAINS",
    "FIELDS",
    "INSTALL_DIRS",
    "PLACEHOLDER_MARKERS",
    "Issue",
    "JobSpec",
    "SpecError",
    "errors_only",
    "example_spec",
    "load_json_file",
    "render_checked",
    "validate",
]
