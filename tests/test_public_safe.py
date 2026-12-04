"""The public-safety scanner and the repository's own clean state.

Sample strings are assembled at runtime so that this file does not itself trip
the rules it tests.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools.public_safe import load_denylist, scan_text, scan_tree  # noqa: E402

PRIVATE_IP = "10" + "." + "4.5.6"
CGNAT_IP = "100" + "." + "101.7.8"
TOKEN = "gh" + "p_" + "A1b2C3d4E5f6G7h8I9j0"
EMAIL = "someone" + "@" + "internal.example"
PHONE = "010" + "-" + "1234" + "-" + "5678"
HOME_PATH = "/" + "Users" + "/someone/Library"
TUNNEL = "quick" + "-" + "tunnel." + "serveo" + ".net"
PRIVATE_KEY = "-----BEGIN " + "RSA PRIVATE KEY-----"


@pytest.mark.parametrize(
    ("text", "rule"),
    [
        (f"contact {EMAIL} today", "email"),
        (f"host is {PRIVATE_IP}", "private-ipv4"),
        (f"mesh address {CGNAT_IP}", "private-ipv4"),
        (f"token {TOKEN}", "token"),
        (f"call {PHONE}", "phone-kr"),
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
        "home-path",
        "tunnel",
        "private-key",
    ],
)
def test_each_rule_fires(text, rule):
    findings = scan_text(text, path="sample.md")
    assert [finding.rule for finding in findings] == [rule]


def test_loopback_and_public_addresses_are_allowed():
    text = "bind 127.0.0.1 and 0.0.0.0, docs may use 198.51.100.9"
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


def test_findings_print_path_line_rule():
    finding = scan_text(EMAIL, path="docs/note.md")[0]
    rendered = str(finding)
    assert rendered.startswith("docs/note.md:1: email:")


def test_findings_do_not_echo_the_matched_value():
    finding = scan_text(f"token = {TOKEN}")[0]
    assert TOKEN not in str(finding)
    assert "***" in str(finding)


def test_denylist_findings_do_not_echo_the_term():
    finding = scan_text("uses SecretTerm here", denylist=("secretterm",))[0]
    assert "SecretTerm" not in str(finding)
    assert "***" in str(finding)


def test_repository_tree_is_public_safe(repo_root):
    findings = scan_tree(repo_root)
    assert findings == [], "public-safety findings:\n" + "\n".join(map(str, findings))
