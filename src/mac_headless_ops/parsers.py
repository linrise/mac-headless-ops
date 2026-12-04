"""Parsers for the macOS command output this toolkit relies on.

Every parser takes raw text and returns typed data, which is what makes the
toolkit testable on Linux: the probes are thin wrappers around these functions.

The formats below are the ones produced by macOS 13 through 15 (Ventura to
Sequoia). They are parsed leniently, so minor formatting differences degrade to
"unknown" rather than crashing.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

MIB = 1024 * 1024
GIB = 1024 * MIB


class ParseError(ValueError):
    """Raised when command output does not look like the expected format."""


# ---------------------------------------------------------------------------
# pmset -g custom
# ---------------------------------------------------------------------------

_SECTION_RE = re.compile(r"^([A-Za-z][A-Za-z0-9 ]*):\s*$")
_KV_RE = re.compile(r"^([A-Za-z][A-Za-z0-9_-]*)\s+(.+?)\s*$")


def parse_pmset_custom(text: str) -> dict[str, dict[str, str]]:
    """Parse ``pmset -g custom`` into ``{power source: {setting: value}}``.

    Example input fragment::

        AC Power:
         sleep                0
         womp                 1

    Returns a dict keyed by the section name, e.g. ``"AC Power"``.
    """
    sections: dict[str, dict[str, str]] = {}
    current: str | None = None
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        section = _SECTION_RE.match(line)
        if section:
            current = section.group(1).strip()
            sections.setdefault(current, {})
            continue
        if current is None:
            continue
        item = _KV_RE.match(line)
        if item:
            sections[current][item.group(1)] = item.group(2)
    if not sections:
        raise ParseError("pmset output contained no power source sections")
    return sections


def power_setting(sections: dict[str, dict[str, str]], key: str) -> str | None:
    """Look up one pmset setting, preferring the AC power source section."""
    ordered = sorted(
        sections.items(),
        key=lambda item: (0 if "ac" in item[0].lower() else 1, item[0]),
    )
    for _name, values in ordered:
        if key in values:
            return values[key]
    return None


# ---------------------------------------------------------------------------
# vm_stat / sysctl memory probes
# ---------------------------------------------------------------------------

_VM_HEADER_RE = re.compile(r"page size of\s+(\d+)\s+bytes", re.IGNORECASE)
_VM_LINE_RE = re.compile(r'^"?([A-Za-z][A-Za-z \-]*?)"?:\s+([0-9][0-9,]*?)\.?$')


@dataclass(frozen=True)
class VmStat:
    """A parsed ``vm_stat`` snapshot.

    Page counts stay in pages; use :meth:`bytes_of` and :meth:`available_bytes`
    for byte values. ``available`` is defined as free + inactive + speculative,
    the same approximation Activity Monitor uses for "Memory Available".
    """

    page_size: int
    pages: dict[str, int] = field(default_factory=dict)

    def bytes_of(self, name: str) -> int:
        return self.pages.get(name, 0) * self.page_size

    @property
    def free_bytes(self) -> int:
        return self.bytes_of("Pages free")

    @property
    def inactive_bytes(self) -> int:
        return self.bytes_of("Pages inactive")

    @property
    def speculative_bytes(self) -> int:
        return self.bytes_of("Pages speculative")

    @property
    def wired_bytes(self) -> int:
        return self.bytes_of("Pages wired down")

    @property
    def compressed_bytes(self) -> int:
        stored = self.pages.get("Pages occupied by compressor")
        if stored is None:
            stored = self.pages.get("Pages stored in compressor", 0)
        return stored * self.page_size

    @property
    def available_bytes(self) -> int:
        return self.free_bytes + self.inactive_bytes + self.speculative_bytes


def parse_vm_stat(text: str) -> VmStat:
    """Parse the output of ``vm_stat``."""
    header = _VM_HEADER_RE.search(text)
    page_size = int(header.group(1)) if header else 4096
    pages: dict[str, int] = {}
    for raw_line in text.splitlines():
        match = _VM_LINE_RE.match(raw_line.strip())
        if not match:
            continue
        name = match.group(1).strip()
        pages[name] = int(match.group(2).replace(",", ""))
    if not pages:
        raise ParseError("vm_stat output contained no page counters")
    return VmStat(page_size=page_size, pages=pages)


@dataclass(frozen=True)
class SwapUsage:
    total_bytes: int
    used_bytes: int
    free_bytes: int

    @property
    def used_ratio(self) -> float:
        if self.total_bytes <= 0:
            return 0.0
        return self.used_bytes / self.total_bytes


_SWAP_PART_RE = re.compile(r"(total|used|free)\s*=\s*([0-9.]+)\s*([KMG]?)", re.IGNORECASE)
_SWAP_UNITS = {"": 1, "k": 1024, "m": 1024**2, "g": 1024**3}


def parse_swap_usage(text: str) -> SwapUsage:
    """Parse ``sysctl -n vm.swapusage``.

    Example: ``total = 2048.00M  used = 0.00M  free = 2048.00M  (encrypted)``
    """
    values: dict[str, int] = {}
    for name, number, unit in _SWAP_PART_RE.findall(text):
        values[name.lower()] = int(round(float(number) * _SWAP_UNITS[unit.lower()]))
    if "total" not in values:
        raise ParseError(f"unrecognised swap usage output: {text.strip()!r}")
    total = values["total"]
    used = values.get("used", 0)
    free = values.get("free", max(total - used, 0))
    return SwapUsage(total_bytes=total, used_bytes=used, free_bytes=free)


def parse_sysctl_value(text: str) -> str:
    """Return the first non-empty line of ``sysctl -n`` output, stripped."""
    for line in text.splitlines():
        if line.strip():
            return line.strip()
    raise ParseError("empty sysctl output")


def parse_int_value(text: str) -> int:
    """Parse a plain integer, tolerating thousand separators and whitespace."""
    value = parse_sysctl_value(text).replace(",", "")
    if not value.isdigit():
        raise ParseError(f"not an integer: {value!r}")
    return int(value)


# ---------------------------------------------------------------------------
# df -kP
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class DiskUsage:
    """One row of ``df -kP``, with sizes converted to bytes."""

    filesystem: str
    total_bytes: int
    used_bytes: int
    available_bytes: int
    capacity_percent: float | None
    mount_point: str

    @property
    def available_ratio(self) -> float:
        if self.total_bytes <= 0:
            return 0.0
        return self.available_bytes / self.total_bytes


def parse_df(text: str) -> list[DiskUsage]:
    """Parse POSIX ``df -kP`` output.

    Blocks are 1024 bytes. The numeric triple is located instead of assumed at
    a fixed offset, so filesystem names containing a space (autofs mounts print
    as ``map auto_home``) and long device names still parse.
    """
    rows: list[DiskUsage] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.lower().startswith("filesystem"):
            continue
        parts = line.split()
        start = None
        for index in range(1, len(parts) - 3):
            if all(part.isdigit() for part in parts[index : index + 3]):
                start = index
                break
        if start is None:
            continue
        filesystem = " ".join(parts[:start])
        blocks, used, available = (int(part) for part in parts[start : start + 3])
        capacity: float | None = None
        capacity_field = parts[start + 3] if len(parts) > start + 3 else ""
        if capacity_field.endswith("%"):
            try:
                capacity = float(capacity_field.rstrip("%"))
            except ValueError:
                capacity = None
        mount_point = " ".join(parts[start + 4 :])
        if not mount_point:
            continue
        rows.append(
            DiskUsage(
                filesystem=filesystem,
                total_bytes=blocks * 1024,
                used_bytes=used * 1024,
                available_bytes=available * 1024,
                capacity_percent=capacity,
                mount_point=mount_point,
            )
        )
    if not rows:
        raise ParseError("df output contained no usable rows")
    return rows


# ---------------------------------------------------------------------------
# netstat -an -p tcp
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ListeningSocket:
    """A TCP socket in the LISTEN state."""

    protocol: str
    address: str
    port: int

    @property
    def is_wildcard(self) -> bool:
        return self.address in {"*", "0.0.0.0", "::"}


def parse_netstat_listening(text: str) -> list[ListeningSocket]:
    """Parse listening TCP sockets out of ``netstat -an -p tcp`` output.

    Example row::

        tcp4       0      0  127.0.0.1.22           *.*                    LISTEN
    """
    sockets: list[ListeningSocket] = []
    for raw_line in text.splitlines():
        parts = raw_line.split()
        if len(parts) < 5:
            continue
        protocol = parts[0]
        if not protocol.startswith("tcp"):
            continue
        if parts[-1] != "LISTEN":
            continue
        local = parts[3]
        address, _, port_text = local.rpartition(".")
        if not port_text.isdigit():
            continue
        sockets.append(
            ListeningSocket(
                protocol=protocol,
                address=address.strip("[]") or "*",
                port=int(port_text),
            )
        )
    return sockets


# ---------------------------------------------------------------------------
# Boolean switches
# ---------------------------------------------------------------------------

_STATE_RE = re.compile(r"state\s*=\s*([01])", re.IGNORECASE)


def parse_firewall_state(text: str) -> bool:
    """Parse ``socketfilterfw --getglobalstate``.

    The tool answers with ``Firewall is enabled. (State = 1)`` or
    ``Firewall is disabled. (State = 0)``.
    """
    lowered = text.lower()
    if "disabled" in lowered:
        return False
    if "enabled" in lowered:
        return True
    state = _STATE_RE.search(text)
    if state:
        return state.group(1) == "1"
    raise ParseError(f"unrecognised firewall state output: {text.strip()!r}")


_REMOTE_LOGIN_RE = re.compile(r"remote login:\s*(on|off)", re.IGNORECASE)


def parse_remote_login(text: str) -> bool:
    """Parse ``systemsetup -getremotelogin`` (``Remote Login: On``)."""
    match = _REMOTE_LOGIN_RE.search(text)
    if not match:
        raise ParseError(f"unrecognised remote login output: {text.strip()!r}")
    return match.group(1).lower() == "on"


def parse_macos_version(text: str) -> str:
    """Parse ``sw_vers -productVersion``."""
    return parse_sysctl_value(text)
