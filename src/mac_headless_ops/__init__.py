"""Toolkit for running Apple Silicon macOS machines headless.

The package has one public entry point, the ``macops`` command line tool, and
four building blocks behind it:

``macops.doctor``
    Read-only diagnostics for power, firewall, remote access, unified memory
    pressure and disk headroom.
``macops.governor``
    Arithmetic for budgeting local LLM memory (weights + KV cache) and for
    deriving conservative Ollama environment variables.
``macops.launchd``
    A small, validated generator for ``launchd`` plists.
``macops.sanitize``
    A local secret, private-network and PII scan for a tree or the git index,
    plus the ``pre-push`` hook that runs it.

Every hardware probe is expressed as text parsing plus a swappable command
runner, so the whole toolkit can be exercised on Linux and inside CI.
"""

from __future__ import annotations

__version__ = "0.1.0"

from .doctor import Report, Snapshot, collect, run_doctor
from .governor import (
    ModelEstimate,
    Plan,
    Policy,
    Verdict,
    estimate_model,
    plan_model,
    plan_need,
)
from .launchd import Issue, JobSpec, validate
from .sanitize import Finding, Scan, install_hook, scan_repository

__all__ = [
    "Finding",
    "Issue",
    "JobSpec",
    "ModelEstimate",
    "Plan",
    "Policy",
    "Report",
    "Scan",
    "Snapshot",
    "Verdict",
    "__version__",
    "collect",
    "estimate_model",
    "install_hook",
    "plan_model",
    "plan_need",
    "run_doctor",
    "scan_repository",
    "validate",
]
