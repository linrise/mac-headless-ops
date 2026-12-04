#!/usr/bin/env python3
"""Fail a build when a file carries a secret, a private network detail or PII.

This repository is public. Anything committed here is permanent, indexable and
cached, so the checks below run in CI on every push and pull request:

* credentials - GitHub, OpenAI-style, AWS, Slack tokens, private key blocks
* network details - private, CGNAT and IPv6 ULA addresses, tunnel hostnames
* personal data - email addresses, absolute user-home paths, phone numbers,
  Korean resident registration numbers
* a project denylist - extra literal terms supplied by the caller, so a fork
  without the list still gets the generic checks

Usage::

    python tools/public_safe.py --root .
    python tools/public_safe.py --root . --denylist .git/public-safe-terms

The denylist file holds one term per line; blank lines and ``#`` comments are
ignored. Terms are matched case-insensitively as plain substrings.
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from pathlib import Path

SKIP_DIRS = {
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


@dataclass(frozen=True)
class Finding:
    path: str
    line: int
    rule: str
    message: str
    excerpt: str

    def __str__(self) -> str:
        return f"{self.path}:{self.line}: {self.rule}: {self.message} [{self.excerpt}]"


def load_denylist(path: str | Path | None) -> tuple[str, ...]:
    """Read one term per line; ``#`` starts a comment."""
    if path is None:
        return ()
    terms: list[str] = []
    for raw_line in Path(path).read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        terms.append(line)
    return tuple(terms)


def iter_files(root: Path):
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        parts = path.relative_to(root).parts
        if any(part in SKIP_DIRS or part.endswith(".egg-info") for part in parts):
            continue
        yield path


def read_text(path: Path) -> str | None:
    try:
        if path.stat().st_size > MAX_BYTES:
            return None
        data = path.read_bytes()
    except OSError:
        return None
    if b"\x00" in data:
        return None
    return data.decode("utf-8", "ignore")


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


def scan_tree(root: str | Path, denylist: tuple[str, ...] = ()) -> list[Finding]:
    root_path = Path(root)
    findings: list[Finding] = []
    for path in iter_files(root_path):
        text = read_text(path)
        if text is None:
            continue
        findings.extend(scan_text(text, path=str(path.relative_to(root_path)), denylist=denylist))
    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="public_safe",
        description="Scan a public repository tree for secrets, private network details and PII.",
    )
    parser.add_argument("--root", default=".", help="directory to scan (default: .)")
    parser.add_argument(
        "--denylist",
        metavar="FILE",
        help="file with extra literal terms to reject, one per line",
    )
    parser.add_argument("--quiet", action="store_true", help="print only the summary")
    args = parser.parse_args(argv)

    try:
        denylist = load_denylist(args.denylist)
    except OSError as exc:
        print(f"public_safe: cannot read denylist: {exc}", file=sys.stderr)
        return 2

    findings = scan_tree(args.root, denylist=denylist)
    if not args.quiet:
        for finding in findings:
            print(finding)
    if findings:
        print(f"public_safe: {len(findings)} finding(s) in the tree - refusing to publish")
        return 1
    scope = "generic rules"
    if denylist:
        scope += f" + {len(denylist)} denylist term(s)"
    print(f"public_safe: clean ({scope})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
