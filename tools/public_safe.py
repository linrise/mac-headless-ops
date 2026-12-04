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

The rules live in ``mac_headless_ops.sanitize``, which ``macops sanitize`` uses
for a local run and for the optional pre-push hook, so the gate and the command
can never drift apart. This script only adds ``src/`` to ``sys.path``; it needs
no install step::

    python tools/public_safe.py --root .
    python tools/public_safe.py --root . --denylist .git/public-safe-terms

The denylist file holds one term per line; blank lines and ``#`` comments are
ignored. Terms are matched case-insensitively as plain substrings.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

_SRC = Path(__file__).resolve().parents[1] / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

try:
    from mac_headless_ops.sanitize import (  # noqa: E402
        RULES,
        Finding,
        load_denylist,
        scan_text,
        scan_tree,
    )
except ModuleNotFoundError as exc:  # pragma: no cover - only outside a checkout
    raise SystemExit(
        f"public_safe: cannot import mac_headless_ops ({exc}); "
        "run this script from a checkout of this repository, or install the package"
    ) from exc

__all__ = [
    "RULES",
    "Finding",
    "load_denylist",
    "main",
    "scan_text",
    "scan_tree",
]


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
