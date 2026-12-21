"""A self-contained tour of every ``macops`` command on synthetic data.

``macops demo`` is meant to be the first thing a reader runs: it needs no Mac,
no network and no recorded output on disk, and it never probes the machine it
runs on. Doctor output is replayed from fixtures bundled with the package, the
governor uses round numbers for a fictional 32 GiB machine, the launchd job is
a generated example, and the sanitize step scans a sample tree built at runtime
whose only secrets are deliberately fake.

Everything the demo writes lives in a temporary directory that is removed when
the tour ends.
"""

from __future__ import annotations

from importlib import resources
from pathlib import Path
from tempfile import TemporaryDirectory

from .doctor import run_doctor
from .governor import Policy, estimate_model, plan_model
from .launchd import example_spec, validate
from .runner import FixtureRunner
from .sanitize import scan_repository

#: Lines of the rendered plist shown in the tour; the full file is printed by
#: ``macops launchd render``.
PLIST_PREVIEW_LINES = 12

#: Marker that replaces the temporary directory path in the sanitize report so
#: the demo output is identical on every machine and every run.
SAMPLE_ROOT_PLACEHOLDER = "<demo>"

_DEMO_FIXTURES = "demo_fixtures"
_STEP_TOTAL = 4


def _copy_fixtures(target: Path) -> Path:
    """Write the package's recorded macOS output into ``target``."""
    target.mkdir(parents=True, exist_ok=True)
    source = resources.files("mac_headless_ops").joinpath(_DEMO_FIXTURES)
    for item in source.iterdir():
        if item.is_file():
            with item.open("rb") as handle:
                (target / item.name).write_bytes(handle.read())
    return target


def _sample_tree(root: Path) -> Path:
    """Write a small tree whose only job is to trip a few sanitize rules.

    The sample values are assembled at runtime so that this module itself
    stays clean under ``macops sanitize``.
    """
    leak_token = "gh" + "p_" + "A1b2C3d4E5f6G7h8I9j0K1l2"
    leak_ip = ".".join(("10", "4", "5", "6"))
    leak_email = "ops" + "@" + "example.invalid"
    leak_phone = "-".join(("010", "1234", "5678"))

    root.mkdir(parents=True, exist_ok=True)
    (root / "README.md").write_text(
        "# Synthetic sample tree\n\nNothing real lives here.\n", encoding="utf-8"
    )
    notes = root / "notes"
    notes.mkdir()
    (notes / "deploy.md").write_text(
        "# Deployment notes (synthetic)\n"
        "\n"
        f"token = {leak_token}\n"
        f"host is {leak_ip}\n"
        f"mail {leak_email}\n"
        f"call {leak_phone}\n",
        encoding="utf-8",
    )
    return root


def _step(number: int, title: str, body: str) -> str:
    return f"[{number}/{_STEP_TOTAL}] {title}\n{body}"


def _launchd_body() -> str:
    spec = example_spec("user")
    issues = validate(spec)
    if issues:
        raise RuntimeError(f"the bundled example job should be valid: {issues}")
    lines = spec.render().splitlines()
    preview = lines[:PLIST_PREVIEW_LINES]
    remaining = len(lines) - len(preview)
    return "\n".join(
        [
            f"{spec.label}: valid ({spec.install_path})",
            "",
            *preview,
            f"... {remaining} more line(s); `macops launchd render` writes the full plist",
        ]
    )


def _governor_body() -> str:
    plan = plan_model(
        estimate_model(
            tag="qwen2.5:7b-instruct-q4_k_m",
            context=8192,
            layers=28,
            kv_heads=4,
            head_dim=128,
        ),
        Policy.from_gib(total_gb=32, used_gb=12),
    )
    return f"{plan.render_text()}\n\n{plan.render_env()}"


def render_demo() -> str:
    """Return the full text of the ``macops demo`` tour."""
    with TemporaryDirectory(prefix="macops-demo-") as tmp:
        root = Path(tmp)

        fixtures = _copy_fixtures(root / "fixtures")
        report = run_doctor(FixtureRunner(fixtures), platform="darwin")

        sample = _sample_tree(root / "sample")
        scan = scan_repository(sample)
        sanitize_body = scan.render_text().replace(str(sample), SAMPLE_ROOT_PLACEHOLDER)

    header = "macops demo  (synthetic data only: nothing on this machine is probed)"
    footer = (
        "Demo finished: 4/4 commands ran on synthetic data. "
        "Run `macops <command> --help` for the real thing."
    )
    sections = [
        header,
        _step(1, "doctor - will a headless Mac stay reachable?", report.render_text()),
        _step(2, "governor - does a 7B model fit in 32 GiB?", _governor_body()),
        _step(3, "launchd - will this scheduled job load?", _launchd_body()),
        _step(4, "sanitize - is anything here too private to push?", sanitize_body),
        footer,
    ]
    return "\n\n".join(sections) + "\n"


__all__ = [
    "PLIST_PREVIEW_LINES",
    "SAMPLE_ROOT_PLACEHOLDER",
    "render_demo",
]
