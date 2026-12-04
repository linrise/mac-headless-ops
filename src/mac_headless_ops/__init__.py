"""Toolkit for running Apple Silicon macOS machines headless.

The package has one public entry point, the ``macops`` command line tool, and
three building blocks behind it:

``macops.doctor``
    Read-only diagnostics for power, firewall, remote access, unified memory
    pressure and disk headroom.
``macops.governor``
    Arithmetic for budgeting local LLM memory (weights + KV cache) and for
    deriving conservative Ollama environment variables.
``macops.launchd``
    A small, validated generator for ``launchd`` plists.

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

__all__ = [
    "Issue",
    "JobSpec",
    "ModelEstimate",
    "Plan",
    "Policy",
    "Report",
    "Snapshot",
    "Verdict",
    "__version__",
    "collect",
    "estimate_model",
    "plan_model",
    "plan_need",
    "run_doctor",
    "validate",
]
