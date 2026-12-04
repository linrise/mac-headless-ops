"""Check results and their text / JSON rendering."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum


class Status(str, Enum):
    """Outcome of a single check, ordered by severity."""

    OK = "ok"
    WARN = "warn"
    FAIL = "fail"
    SKIP = "skip"

    @property
    def rank(self) -> int:
        return {"skip": 0, "ok": 1, "warn": 2, "fail": 3}[self.value]

    @property
    def label(self) -> str:
        return {"ok": "OK", "warn": "WARN", "fail": "FAIL", "skip": "SKIP"}[self.value]


_COLORS = {
    Status.OK: "\033[32m",
    Status.WARN: "\033[33m",
    Status.FAIL: "\033[31m",
    Status.SKIP: "\033[90m",
}
_RESET = "\033[0m"


@dataclass(frozen=True)
class Check:
    """One named diagnostic result."""

    id: str
    title: str
    status: Status
    detail: str
    hint: str | None = None
    data: dict[str, object] = field(default_factory=dict)

    def to_dict(self) -> dict[str, object]:
        payload: dict[str, object] = {
            "id": self.id,
            "title": self.title,
            "status": self.status.value,
            "detail": self.detail,
        }
        if self.hint:
            payload["hint"] = self.hint
        if self.data:
            payload["data"] = self.data
        return payload


@dataclass
class Report:
    """An ordered collection of checks plus its summary."""

    checks: list[Check] = field(default_factory=list)
    platform: str | None = None
    hardware: str | None = None

    def add(
        self,
        check_id: str,
        title: str,
        status: Status,
        detail: str,
        hint: str | None = None,
        data: dict[str, object] | None = None,
    ) -> Check:
        check = Check(
            id=check_id,
            title=title,
            status=status,
            detail=detail,
            hint=hint,
            data=data or {},
        )
        self.checks.append(check)
        return check

    def extend(self, checks: list[Check]) -> None:
        self.checks.extend(checks)

    def counts(self) -> dict[str, int]:
        counts = {status.value: 0 for status in Status}
        for check in self.checks:
            counts[check.status.value] += 1
        return counts

    @property
    def worst(self) -> Status:
        if not self.checks:
            return Status.SKIP
        return max((check.status for check in self.checks), key=lambda s: s.rank)

    def exit_code(self, strict: bool = False) -> int:
        """0 when healthy (or only warnings), 1 when a check failed.

        With ``strict`` a warning is also treated as a failure.
        """
        if self.worst is Status.FAIL:
            return 1
        if strict and self.worst is Status.WARN:
            return 1
        return 0

    def summary_line(self) -> str:
        counts = self.counts()
        return (
            f"{counts['ok']} ok, {counts['warn']} warn, "
            f"{counts['fail']} fail, {counts['skip']} skip"
        )

    def render_text(self, color: bool = False, title: str = "macops doctor") -> str:
        header = title
        context = " on ".join(part for part in (self.platform, self.hardware) if part)
        if context:
            header = f"{title}  ({context})"
        lines = [header, ""]
        width = max((len(check.id) for check in self.checks), default=0)
        for check in self.checks:
            label = check.status.label
            if color:
                label = f"{_COLORS[check.status]}{label}{_RESET}"
            lines.append(f"{label:<4}  {check.id:<{width}}  {check.detail}")
            if check.hint:
                lines.append(f"      {'':<{width}}  hint: {check.hint}")
        lines.append("")
        lines.append(f"Summary: {self.summary_line()}")
        return "\n".join(lines)

    def to_dict(self, tool: str = "macops", version: str = "0.1.0") -> dict[str, object]:
        return {
            "tool": tool,
            "version": version,
            "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "platform": self.platform,
            "hardware": self.hardware,
            "summary": self.counts(),
            "worst": self.worst.value,
            "exit_code": self.exit_code(),
            "checks": [check.to_dict() for check in self.checks],
        }

    def to_json(self, indent: int = 2, tool: str = "macops", version: str = "0.1.0") -> str:
        return json.dumps(self.to_dict(tool=tool, version=version), indent=indent, sort_keys=False)
