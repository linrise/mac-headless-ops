"""Scan a tree, or the git index, for anything that must not be published.

This repository is public, so a leaked address or token is permanent the moment
it reaches a remote. The rules below are the ones the CI public-safety job
enforces through ``tools/public_safe.py``; both use this module, so a local run
and CI agree on every finding:

* credentials - GitHub, OpenAI-style, AWS, Slack and GitLab tokens, private key blocks
* network details - private, CGNAT and IPv6 ULA addresses, tunnel hostnames
* personal data - e-mail addresses, absolute user-home paths, phone numbers and
  Korean resident registration numbers
* a project denylist - extra literal terms supplied by the caller

``macops sanitize`` scans the working tree (``--root``) or the content staged
for the next commit (``--staged``) and exits 1 when it finds something.
``--install-hook`` writes a ``pre-push`` hook that runs the same scan, so a
secret is caught before the commit leaves the machine.

The scan is local: nothing is uploaded, and the only file ever written is the
hook you explicitly ask for.
"""

from __future__ import annotations

import json
import re
import shlex
import sys
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from .runner import CommandResult, CommandRunner, SubprocessRunner

#: Directories that never hold source worth scanning.
SKIP_DIRS = frozenset(
    {
        ".git",
        ".hg",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        ".tox",
        ".venv",
        "__pycache__",
        "build",
        "dist",
        "htmlcov",
        "node_modules",
        "venv",
    }
)

#: Files larger than this are treated as data, not text.
MAX_BYTES = 2 * 1024 * 1024

#: (rule id, compiled pattern, human readable description)
RULES: tuple[tuple[str, re.Pattern[str], str], ...] = (
    (
        "email",
        re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9][A-Za-z0-9.-]*\.[A-Za-z]{2,}"),
        "email address",
    ),
    (
        "private-ipv4",
        re.compile(
            r"\b(?:"
            r"10\.\d{1,3}\.\d{1,3}\.\d{1,3}"
            r"|192\.168\.\d{1,3}\.\d{1,3}"
            r"|172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3}"
            r"|100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.\d{1,3}\.\d{1,3}"
            r")\b"
        ),
        "private, CGNAT or mesh VPN IPv4 address",
    ),
    (
        "ipv6-ula",
        re.compile(r"\b(?:fe80|f[cd][0-9a-f]{2}):[0-9a-f:]{2,}", re.IGNORECASE),
        "IPv6 link-local or unique-local address",
    ),
    (
        "token",
        re.compile(
            r"(?:"
            r"gh[pousr]_[A-Za-z0-9]{20,}"
            r"|github[_]pat_[A-Za-z0-9_]{20,}"
            r"|sk-[A-Za-z0-9]{20,}"
            r"|xox[abposr]-[A-Za-z0-9-]{10,}"
            r"|AKIA[0-9A-Z]{16}"
            r"|AIza[0-9A-Za-z_-]{30,}"
            r"|glpat-[A-Za-z0-9_-]{20,}"
            r")"
        ),
        "credential-shaped token",
    ),
    (
        "private-key",
        re.compile(r"-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----"),
        "private key block",
    ),
    (
        "tunnel-host",
        re.compile(
            r"(?:[A-Za-z0-9-]+\.)*(?:"
            r"trycloudflare\.com"
            r"|ngrok(?:-free)?\.(?:io|app)"
            r"|loca\.lt"
            r"|serveo\.net"
            r"|localhost\.run"
            r")"
        ),
        "public tunnel hostname",
    ),
    (
        "home-path",
        re.compile(r"(?<![\w-])/Users/[A-Za-z0-9._-]+/"),
        "absolute user home path",
    ),
    (
        "phone-kr",
        re.compile(r"(?<![\d-])01[016789]-?\d{3,4}-?\d{4}(?![\d-])"),
        "Korean mobile phone number",
    ),
    (
        "rrn-kr",
        re.compile(r"(?<![\d-])\d{6}-[1-4]\d{6}(?![\d-])"),
        "Korean resident registration number",
    ),
)

RULE_IDS: tuple[str, ...] = tuple(rule for rule, _pattern, _message in RULES)

#: First line of the hook this module installs; used to recognise its own work.
HOOK_MARKER = "# macops-sanitize pre-push hook"

HOOK_NAME = "pre-push"

#: Suffix used when ``--force`` moves an existing hook out of the way.
BACKUP_SUFFIX = ".pre-macops"


class SanitizeError(ValueError):
    """A problem that stops a scan or an install before it can finish."""


class HookConflict(SanitizeError):
    """An existing ``pre-push`` hook was written by someone else."""


@dataclass(frozen=True)
class Finding:
    """One rule hit. The matched value is never echoed."""

    path: str
    line: int
    rule: str
    message: str
    excerpt: str

    def __str__(self) -> str:
        return f"{self.path}:{self.line}: {self.rule}: {self.message} [{self.excerpt}]"

    def to_dict(self) -> dict[str, object]:
        return {
            "path": self.path,
            "line": self.line,
            "rule": self.rule,
            "message": self.message,
            "excerpt": self.excerpt,
        }


@dataclass(frozen=True)
class Scan:
    """The outcome of scanning a tree or the git index."""

    root: str
    mode: str
    files: tuple[str, ...]
    findings: tuple[Finding, ...]
    denylist_terms: int = 0

    @property
    def clean(self) -> bool:
        return not self.findings

    def counts(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for finding in self.findings:
            counts[finding.rule] = counts.get(finding.rule, 0) + 1
        return counts

    def exit_code(self) -> int:
        """0 when clean, 1 when at least one finding exists."""
        return 0 if self.clean else 1

    def summary_line(self) -> str:
        files = f"{len(self.files)} file(s)"
        if self.clean:
            return f"no findings in {files}"
        line = f"{len(self.findings)} finding(s) in {files}"
        counts = ", ".join(f"{rule} {count}" for rule, count in sorted(self.counts().items()))
        return f"{line}  ({counts})"

    def render_text(self) -> str:
        header = f"macops sanitize  ({self.mode}: {self.root}, {len(self.files)} files)"
        lines = [header, ""]
        locations = [f"{finding.path}:{finding.line}" for finding in self.findings]
        width_location = max((len(value) for value in locations), default=0)
        width_rule = max((len(finding.rule) for finding in self.findings), default=0)
        for finding, location in zip(self.findings, locations, strict=True):
            lines.append(
                f"FAIL  {location:<{width_location}}  {finding.rule:<{width_rule}}  "
                f"{finding.message}  [{finding.excerpt}]"
            )
        lines.append("")
        lines.append(f"Summary: {self.summary_line()}")
        return "\n".join(lines)

    def to_dict(self, tool: str = "macops", version: str = "0.1.0") -> dict[str, object]:
        return {
            "tool": tool,
            "version": version,
            "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "root": self.root,
            "mode": self.mode,
            "files_scanned": len(self.files),
            "denylist_terms": self.denylist_terms,
            "clean": self.clean,
            "exit_code": self.exit_code(),
            "summary": self.counts(),
            "findings": [finding.to_dict() for finding in self.findings],
        }

    def to_json(self, indent: int = 2, tool: str = "macops", version: str = "0.1.0") -> str:
        payload = self.to_dict(tool=tool, version=version)
        return json.dumps(payload, indent=indent, sort_keys=False)


@dataclass(frozen=True)
class HookResult:
    """What ``install_hook`` did, so the caller can say it plainly."""

    path: Path
    action: str
    backup: Path | None = None


# ---------------------------------------------------------------------------
# reading
# ---------------------------------------------------------------------------


def load_denylist(path: str | Path | None) -> tuple[str, ...]:
    """Read one term per line; blank lines and ``#`` comments are ignored."""
    if path is None:
        return ()
    terms: list[str] = []
    for raw_line in Path(path).read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        terms.append(line)
    return tuple(terms)


def _skip_path(parts: Iterable[str]) -> bool:
    return any(part in SKIP_DIRS or part.endswith(".egg-info") for part in parts)


def iter_files(root: Path) -> Iterator[Path]:
    """Every text candidate under ``root``, in a stable order."""
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        if _skip_path(path.relative_to(root).parts):
            continue
        yield path


def read_text(path: Path) -> str | None:
    """The file decoded as UTF-8, or ``None`` for binaries and oversized files."""
    try:
        if path.stat().st_size > MAX_BYTES:
            return None
        data = path.read_bytes()
    except OSError:
        return None
    if b"\x00" in data:
        return None
    return data.decode("utf-8", "ignore")


# ---------------------------------------------------------------------------
# scanning
# ---------------------------------------------------------------------------


def _excerpt(line: str, start: int, end: int, width: int = 24) -> str:
    """Show where the match sits without echoing its value.

    CI logs of a public repository are public too, so the matched span is
    replaced by ``***``: the reader learns the location, not the secret.
    """
    left = max(0, start - width)
    right = min(len(line), end + width)
    before = line[left:start]
    after = line[end:right]
    prefix = "..." if left > 0 else ""
    suffix = "..." if right < len(line) else ""
    return f"{prefix}{before.strip()}***{after.strip()}{suffix}"


def scan_text(
    text: str,
    path: str = "<string>",
    denylist: tuple[str, ...] = (),
) -> list[Finding]:
    """Every finding in one string, in file order."""
    findings: list[Finding] = []
    lowered_terms = [(term.lower(), term) for term in denylist]
    for number, line in enumerate(text.splitlines(), start=1):
        for rule, pattern, message in RULES:
            for match in pattern.finditer(line):
                findings.append(
                    Finding(
                        path=path,
                        line=number,
                        rule=rule,
                        message=message,
                        excerpt=_excerpt(line, match.start(), match.end()),
                    )
                )
        lowered = line.lower()
        for term_lower, term in lowered_terms:
            index = lowered.find(term_lower)
            if index >= 0:
                findings.append(
                    Finding(
                        path=path,
                        line=number,
                        rule="denylist",
                        message="reserved project term",
                        excerpt=_excerpt(line, index, index + len(term)),
                    )
                )
    return findings


def _scan_texts(
    pairs: Iterable[tuple[str, str | None]],
    denylist: tuple[str, ...],
) -> tuple[list[Finding], list[str]]:
    findings: list[Finding] = []
    scanned: list[str] = []
    for display, text in pairs:
        if text is None:
            continue
        scanned.append(display)
        findings.extend(scan_text(text, path=display, denylist=denylist))
    return findings, scanned


def scan_tree(root: str | Path = ".", denylist: tuple[str, ...] = ()) -> list[Finding]:
    """Every finding under ``root``."""
    root_path = Path(root)
    return _scan_texts(
        ((str(path.relative_to(root_path)), read_text(path)) for path in iter_files(root_path)),
        denylist,
    )[0]


def scan_repository(
    root: str | Path = ".",
    denylist: tuple[str, ...] = (),
    staged: bool = False,
    runner: CommandRunner | None = None,
) -> Scan:
    """Scan the working tree, or the content staged for the next commit.

    ``staged`` reads the index, not the working tree, because the index is what
    a commit would publish: a secret staged and then edited away locally is
    still a secret that would have been pushed.
    """
    root_path = Path(root)
    if not root_path.is_dir():
        raise SanitizeError(f"directory not found: {root}")

    if staged:
        pairs: Iterable[tuple[str, str | None]] = (
            (name, staged_text(root_path, name, runner=runner))
            for name in staged_paths(root_path, runner=runner)
        )
        mode = "staged"
    else:
        pairs = (
            (str(path.relative_to(root_path)), read_text(path)) for path in iter_files(root_path)
        )
        mode = "tree"

    findings, files = _scan_texts(pairs, denylist)
    return Scan(
        root=str(root),
        mode=mode,
        files=tuple(files),
        findings=tuple(findings),
        denylist_terms=len(denylist),
    )


# ---------------------------------------------------------------------------
# git
# ---------------------------------------------------------------------------


def _run_text(run: CommandRunner, argv: list[str]) -> CommandResult:
    """Run a command whose output may not be valid UTF-8."""
    try:
        return run.run(argv)
    except UnicodeDecodeError:
        return CommandResult(tuple(argv), 1, "", "output is not text")


def _git(root: Path, *args: str, runner: CommandRunner | None = None) -> CommandResult:
    run = runner or SubprocessRunner()
    return _run_text(run, ["git", "-C", str(root), *args])


def staged_text(
    root: str | Path = ".",
    name: str = "",
    runner: CommandRunner | None = None,
) -> str | None:
    """The staged content of ``name``, or ``None`` for a binary or missing blob."""
    result = _git(Path(root), "show", f":{name}", runner=runner)
    if not result.ok or b"\x00" in result.stdout.encode("utf-8", "ignore"):
        return None
    return result.stdout


def staged_paths(root: str | Path = ".", runner: CommandRunner | None = None) -> tuple[str, ...]:
    """Paths staged for the next commit, relative to ``root``."""
    result = _git(
        Path(root),
        "diff",
        "--cached",
        "--relative",
        "--name-only",
        "--diff-filter=ACMR",
        "-z",
        runner=runner,
    )
    if not result.ok:
        detail = result.stderr.strip() or f"git exited {result.returncode}"
        raise SanitizeError(f"not a git repository, or git failed: {detail}")
    return tuple(
        name for name in result.stdout.split("\0") if name and not _skip_path(Path(name).parts)
    )


def hooks_dir(root: str | Path = ".", runner: CommandRunner | None = None) -> Path:
    """The directory git runs hooks from, honouring ``core.hooksPath``."""
    root_path = Path(root)
    result = _git(root_path, "rev-parse", "--git-path", "hooks", runner=runner)
    if not result.ok:
        raise SanitizeError(f"not a git repository: {root}")
    directory = Path(result.stdout.strip())
    if not directory.is_absolute():
        directory = root_path / directory
    return directory


# ---------------------------------------------------------------------------
# the pre-push hook
# ---------------------------------------------------------------------------


def hook_script(python: str | None = None) -> str:
    """The hook body, pinned to the interpreter that installed it."""
    interpreter = python or sys.executable or "python3"
    return (
        "#!/bin/sh\n"
        f"{HOOK_MARKER}\n"
        "# Installed by `macops sanitize --install-hook`; run that again to refresh it.\n"
        "# Blocks a push while the repository still carries credentials, private network\n"
        "# details or personal text. Delete this file to stop checking.\n"
        "set -eu\n"
        "root=$(git rev-parse --show-toplevel)\n"
        f'exec {shlex.quote(interpreter)} -m mac_headless_ops sanitize --root "$root"\n'
    )


def _read_hook(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def _write_hook(path: Path, script: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(script, encoding="utf-8")
    path.chmod(0o755)


def install_hook(
    root: str | Path = ".",
    *,
    force: bool = False,
    python: str | None = None,
    runner: CommandRunner | None = None,
) -> HookResult:
    """Install or refresh ``pre-push`` without clobbering someone else's hook.

    * no hook yet - written and made executable (``installed``)
    * our hook, same text - left alone (``unchanged``), permissions re-checked
    * our hook, older text - rewritten (``updated``)
    * a foreign hook - :class:`HookConflict` unless ``force``, which keeps it as
      ``pre-push.pre-macops`` first
    """
    root_path = Path(root)
    directory = hooks_dir(root_path, runner=runner)
    target = directory / HOOK_NAME
    script = hook_script(python)

    if target.exists() or target.is_symlink():
        existing = _read_hook(target)
        if existing is not None and HOOK_MARKER in existing:
            if existing == script:
                target.chmod(0o755)
                return HookResult(target, "unchanged")
            _write_hook(target, script)
            return HookResult(target, "updated")

        if not force:
            raise HookConflict(
                f"{target} already exists and was not installed by macops; "
                f"re-run with --force to keep it as {target.name}{BACKUP_SUFFIX} "
                "and install the macops hook"
            )
        backup = target.with_name(target.name + BACKUP_SUFFIX)
        if backup.exists():
            raise HookConflict(
                f"{backup} already exists; move it away before installing over a hook with --force"
            )
        target.replace(backup)
        _write_hook(target, script)
        return HookResult(target, "installed", backup=backup)

    _write_hook(target, script)
    return HookResult(target, "installed")


__all__ = [
    "BACKUP_SUFFIX",
    "HOOK_MARKER",
    "HOOK_NAME",
    "MAX_BYTES",
    "RULES",
    "RULE_IDS",
    "SKIP_DIRS",
    "Finding",
    "HookConflict",
    "HookResult",
    "SanitizeError",
    "Scan",
    "hook_script",
    "hooks_dir",
    "install_hook",
    "iter_files",
    "load_denylist",
    "read_text",
    "scan_repository",
    "scan_text",
    "scan_tree",
    "staged_paths",
    "staged_text",
]
