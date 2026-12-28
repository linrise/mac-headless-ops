"""The GitHub Pages static demo in ``docs/`` must stay true to the package.

``docs/index.html`` ships the doctor reports and the sanitize rules as embedded
JSON data blocks. These tests re-generate both from the package code and the
fixtures and compare them, so the browser demo cannot drift from the CLI it
demonstrates. The JavaScript scanner is checked against the Python one on a
battery of cases when Node.js is available (it is on the CI runners).
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from mac_headless_ops import __version__
from mac_headless_ops.doctor import run_doctor
from mac_headless_ops.runner import FixtureRunner
from mac_headless_ops.sanitize import RULES, Scan, scan_text

_JSON_BLOCK = re.compile(
    r'<script type="application/json" id="(?P<id>[a-z0-9-]+)">\n(?P<body>.*?)\n</script>',
    re.DOTALL,
)

_SCENARIOS = {
    "healthy": "fixtures",
    "sleepy": "fixtures-sleepy",
    "overloaded": "fixtures-overloaded",
}

#: Fixed timestamp embedded in the static samples so the page is deterministic.
_SAMPLE_TIMESTAMP = "2026-12-21T00:15:00+00:00"

_NODE_HARNESS = Path(__file__).resolve().parent / "js" / "sanitize_parity.cjs"

PRIVATE_IP = "10" + "." + "4.5.6"
CGNAT_IP = "100" + "." + "101.7.8"
ULA_IP = "fd" + "12:3456:789a::1"
TOKEN = "gh" + "p_" + "A1b2C3d4E5f6G7h8I9j0"
EMAIL = "someone" + "@" + "internal.example"
PHONE = "010" + "-" + "1234" + "-" + "5678"
RRN = "900101" + "-" + "1234567"
HOME_PATH = "/" + "Users" + "/someone/Library"
TUNNEL = "quick" + "-" + "tunnel." + "serveo" + ".net"
PRIVATE_KEY = "-----BEGIN " + "RSA PRIVATE KEY-----"


def _pages(repo_root: Path) -> Path:
    return repo_root / "docs"


def _html(repo_root: Path) -> str:
    return (_pages(repo_root) / "index.html").read_text(encoding="utf-8")


def _json_block(html: str, block_id: str):
    for match in _JSON_BLOCK.finditer(html):
        if match.group("id") == block_id:
            return json.loads(match.group("body"))
    raise AssertionError(f"docs/index.html is missing the JSON block #{block_id}")


def _expected_rules() -> list[dict[str, str]]:
    """The sanitize rules exactly as the embedded JSON block should list them."""
    rules: list[dict[str, str]] = []
    for rule_id, pattern, description in RULES:
        flags = "g" + ("i" if pattern.flags & re.IGNORECASE else "")
        rules.append(
            {
                "id": rule_id,
                "description": description,
                "source": pattern.pattern,
                "flags": flags,
            }
        )
    return rules


def _parse_denylist(text: str) -> tuple[str, ...]:
    terms = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if line and not line.startswith("#"):
            terms.append(line)
    return tuple(terms)


# ---------------------------------------------------------------------------
# static files and page structure
# ---------------------------------------------------------------------------


def test_pages_files_and_assets_exist(repo_root):
    pages = _pages(repo_root)
    assert (pages / "index.html").is_file()
    assert (pages / "assets" / "demo.css").is_file()
    assert (pages / "assets" / "demo.js").is_file()
    assert (pages / ".nojekyll").is_file(), "GitHub Pages would run Jekyll over docs/ without it"
    html = _html(repo_root)
    assert 'href="assets/demo.css"' in html
    assert 'src="assets/demo.js"' in html
    for element_id in (
        "doctor-summary",
        "doctor-checks",
        "doctor-json-input",
        "doctor-raw",
        "sanitize-input",
        "sanitize-output",
        "sanitize-rules",
    ):
        assert f'id="{element_id}"' in html, f"index.html is missing #{element_id}"
    assert "synthetic" in html.lower()
    assert "Nothing is uploaded" in html


def test_pages_demo_makes_no_third_party_requests(repo_root):
    pages = _pages(repo_root)
    html = (pages / "index.html").read_text(encoding="utf-8")
    css = (pages / "assets" / "demo.css").read_text(encoding="utf-8")
    script = (pages / "assets" / "demo.js").read_text(encoding="utf-8")
    assert not re.search(r'<script[^>]+\bsrc="(?:https?:)?//', html)
    assert not re.search(r'<link[^>]+\bhref="(?:https?:)?//', html)
    assert not re.search(r"@import\s+(?:url\()?\s*['\"]?(?:https?:)?//", css)
    assert "url(http" not in css
    # The page states the guarantee with a CSP that also blocks any upload.
    assert "default-src 'self'" in html
    assert "fetch(" not in script
    assert "XMLHttpRequest" not in script
    assert "sendBeacon" not in script


def test_demo_script_only_uses_dom_ids_that_exist(repo_root):
    html = _html(repo_root)
    script = (_pages(repo_root) / "assets" / "demo.js").read_text(encoding="utf-8")
    ids = set(re.findall(r'getElementById\("([^"]+)"\)', script))
    ids |= set(re.findall(r'readJsonBlock\("([^"]+)"\)', script))
    assert ids, "expected the demo script to look up elements by id"
    for element_id in sorted(ids):
        assert f'id="{element_id}"' in html, f"demo.js references missing id {element_id!r}"
    assert 'querySelectorAll("[data-scenario]")' in script
    assert "data-scenario=" in html


# ---------------------------------------------------------------------------
# embedded data must be the real output of the current package
# ---------------------------------------------------------------------------


def test_embedded_doctor_samples_are_the_current_fixture_reports(repo_root):
    samples = _json_block(_html(repo_root), "macops-doctor-samples")
    assert list(samples) == list(_SCENARIOS)
    for key, directory in _SCENARIOS.items():
        report = run_doctor(FixtureRunner(repo_root / "examples" / directory), platform="darwin")
        expected = report.to_dict(version=__version__)
        expected["generated_at"] = _SAMPLE_TIMESTAMP
        assert samples[key] == expected, (
            f"the {key!r} sample is stale; regenerate it from examples/{directory}"
        )


def test_embedded_doctor_samples_span_healthy_warn_and_fail(repo_root):
    samples = _json_block(_html(repo_root), "macops-doctor-samples")
    assert samples["healthy"]["summary"] == {"ok": 11, "warn": 0, "fail": 0, "skip": 0}
    assert samples["healthy"]["worst"] == "ok"
    assert samples["healthy"]["exit_code"] == 0

    assert samples["sleepy"]["summary"] == {"ok": 5, "warn": 6, "fail": 0, "skip": 0}
    assert samples["sleepy"]["worst"] == "warn"
    assert samples["sleepy"]["exit_code"] == 0

    assert samples["overloaded"]["summary"] == {"ok": 8, "warn": 0, "fail": 3, "skip": 0}
    assert samples["overloaded"]["worst"] == "fail"
    assert samples["overloaded"]["exit_code"] == 1


def test_embedded_sanitize_rules_are_the_package_rules(repo_root):
    embedded = _json_block(_html(repo_root), "macops-sanitize-rules")
    assert embedded == _expected_rules()


def test_readme_and_changelog_link_the_static_demo(repo_root):
    readme = (repo_root / "README.md").read_text(encoding="utf-8")
    assert "https://linrise.github.io/mac-headless-ops/" in readme
    assert "docs/index.html" in readme
    changelog = (repo_root / "CHANGELOG.md").read_text(encoding="utf-8")
    assert "GitHub Pages" in changelog


# ---------------------------------------------------------------------------
# the JavaScript scanner mirrors the Python scanner
# ---------------------------------------------------------------------------


def _parity_cases() -> list[dict[str, str]]:
    return [
        {"id": "email", "text": f"contact {EMAIL} today"},
        {"id": "private-ipv4", "text": f"host is {PRIVATE_IP}"},
        {"id": "private-ipv4-cgnat", "text": f"mesh address {CGNAT_IP}"},
        {"id": "ipv6-ula-uppercase", "text": f"link {ULA_IP.upper()}"},
        {"id": "token", "text": f"token = {TOKEN}"},
        {"id": "private-key", "text": PRIVATE_KEY},
        {"id": "tunnel-host", "text": f"public url https://{TUNNEL}/x"},
        {"id": "home-path", "text": f"logs in {HOME_PATH}"},
        {"id": "phone-kr", "text": f"call {PHONE} now"},
        {"id": "rrn-kr", "text": f"born {RRN}"},
        {"id": "clean", "text": "bind 127.0.0.1 and 0.0.0.0, docs may use 198.51.100.9"},
        {"id": "multiline", "text": "clean\nstill clean\n" + EMAIL + "\n"},
        {"id": "two-rules-one-line", "text": f"token {TOKEN} mail {EMAIL}\ntoken {TOKEN}"},
        {"id": "long-line", "text": "z" * 80 + TOKEN + "/" * 80},
        {
            "id": "trailing-newline-rrn",
            "text": f"x\n{RRN}\n\n",
        },
        {
            "id": "denylist",
            "text": "This mentions SecretTerm here and secretterm again",
            "denylist": "# comment\n\nsecretterm\nother\n",
        },
    ]


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_the_web_scanner_matches_the_python_rules():
    payload = {"rules": _expected_rules(), "cases": _parity_cases()}
    completed = subprocess.run(
        ["node", str(_NODE_HARNESS)],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    results = json.loads(completed.stdout)["results"]
    assert len(results) == len(payload["cases"])

    for case, result in zip(payload["cases"], results, strict=True):
        denylist = _parse_denylist(case.get("denylist", ""))
        findings = scan_text(case["text"], path="pasted.txt", denylist=denylist)
        expected = [
            {
                "line": finding.line,
                "rule": finding.rule,
                "message": finding.message,
                "excerpt": finding.excerpt,
            }
            for finding in findings
        ]
        assert result["id"] == case["id"]
        assert result["findings"] == expected, case["id"]
        scan = Scan(
            root="pasted.txt",
            mode="paste",
            files=("pasted.txt",),
            findings=tuple(findings),
            denylist_terms=len(denylist),
        )
        assert result["summary"] == scan.summary_line(), case["id"]
