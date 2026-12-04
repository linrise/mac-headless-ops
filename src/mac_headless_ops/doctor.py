"""Read-only diagnostics for a headless Apple Silicon Mac.

``macops doctor`` answers one question: *if I walk away from this machine and
come back in a month, will it still be reachable and will local models still
fit in memory?* It never changes a setting; every finding carries the command
or the UI path you would use to fix it.

All checks work on a :class:`Snapshot` of parsed command output, so they run
unchanged on Linux against :class:`~mac_headless_ops.runner.FixtureRunner`
fixtures.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass, field

from .parsers import (
    DiskUsage,
    ListeningSocket,
    ParseError,
    SwapUsage,
    VmStat,
    parse_df,
    parse_firewall_state,
    parse_int_value,
    parse_macos_version,
    parse_netstat_listening,
    parse_pmset_custom,
    parse_remote_login,
    parse_swap_usage,
    parse_sysctl_value,
    parse_vm_stat,
    power_setting,
)
from .report import Check, Report, Status
from .runner import CommandRunner
from .units import GIB, human_bytes

#: Below this share of total RAM being available, warn / fail.
MEMORY_AVAILABLE_WARN = 0.25
MEMORY_AVAILABLE_FAIL = 0.10
#: Below this share of the volume being free, warn / fail.
DISK_AVAILABLE_WARN = 0.15
DISK_AVAILABLE_FAIL = 0.07
#: Swap in use that suggests real memory pressure.
SWAP_WARN_BYTES = 2 * GIB
SWAP_FAIL_BYTES = 8 * GIB

SSH_PORT = 22
VNC_PORT = 5900


@dataclass
class Snapshot:
    """Everything the checks are allowed to look at."""

    platform: str = sys.platform
    macos_version: str | None = None
    cpu_brand: str | None = None
    pmset: dict[str, dict[str, str]] | None = None
    firewall: bool | None = None
    remote_login: bool | None = None
    listening: list[ListeningSocket] | None = None
    disks: list[DiskUsage] | None = None
    vm: VmStat | None = None
    memsize: int | None = None
    swap: SwapUsage | None = None
    problems: dict[str, str] = field(default_factory=dict)

    @property
    def is_macos(self) -> bool:
        return self.platform == "darwin" or self.macos_version is not None

    def disk(self, mount: str) -> DiskUsage | None:
        if not self.disks:
            return None
        for disk in self.disks:
            if disk.mount_point == mount:
                return disk
        return None


def _attempt(
    snapshot: Snapshot,
    label: str,
    runner: CommandRunner,
    argv: list[str],
    parser,
) -> object | None:
    result = runner.run(argv)
    if not result.ok:
        reason = "command not found" if result.missing else f"exit {result.returncode}"
        snapshot.problems[label] = reason
        return None
    try:
        return parser(result.stdout)
    except (ParseError, ValueError) as exc:
        snapshot.problems[label] = f"unparsable output: {exc}"
        return None


def collect(
    runner: CommandRunner,
    platform: str | None = None,
    mount: str = "/",
) -> Snapshot:
    """Run the probes through ``runner`` and parse everything into a snapshot."""
    snapshot = Snapshot(platform=platform or sys.platform)

    snapshot.macos_version = _attempt(
        snapshot, "sw_vers", runner, ["sw_vers", "-productVersion"], parse_macos_version
    )
    snapshot.cpu_brand = _attempt(
        snapshot, "cpu", runner, ["sysctl", "-n", "machdep.cpu.brand_string"], parse_sysctl_value
    )
    snapshot.pmset = _attempt(
        snapshot, "pmset", runner, ["pmset", "-g", "custom"], parse_pmset_custom
    )
    snapshot.firewall = _attempt(
        snapshot,
        "firewall",
        runner,
        ["/usr/libexec/ApplicationFirewall/socketfilterfw", "--getglobalstate"],
        parse_firewall_state,
    )
    snapshot.remote_login = _attempt(
        snapshot, "remote-login", runner, ["systemsetup", "-getremotelogin"], parse_remote_login
    )
    snapshot.listening = _attempt(
        snapshot, "netstat", runner, ["netstat", "-an", "-p", "tcp"], parse_netstat_listening
    )
    snapshot.disks = _attempt(snapshot, "df", runner, ["df", "-kP", mount], parse_df)
    snapshot.vm = _attempt(snapshot, "vm_stat", runner, ["vm_stat"], parse_vm_stat)
    snapshot.memsize = _attempt(
        snapshot, "memsize", runner, ["sysctl", "-n", "hw.memsize"], parse_int_value
    )
    snapshot.swap = _attempt(
        snapshot, "swapusage", runner, ["sysctl", "-n", "vm.swapusage"], parse_swap_usage
    )
    return snapshot


# ---------------------------------------------------------------------------
# Individual checks
# ---------------------------------------------------------------------------


def _skip(snapshot: Snapshot, check_id: str, title: str, label: str) -> Check:
    reason = snapshot.problems.get(label, "not collected")
    return Check(check_id, title, Status.SKIP, f"unavailable ({reason})")


def check_platform(snapshot: Snapshot) -> Check:
    if not snapshot.is_macos:
        return Check(
            "platform",
            "Host platform",
            Status.SKIP,
            f"{snapshot.platform}: hardware probes are macOS only "
            "(replay recorded output with --fixture)",
        )
    detail = f"macOS {snapshot.macos_version or 'unknown'}"
    data: dict[str, object] = {"version": snapshot.macos_version}
    if snapshot.cpu_brand:
        data["cpu"] = snapshot.cpu_brand
    return Check("platform", "Host platform", Status.OK, detail, data=data)


def check_ac_sleep(snapshot: Snapshot) -> Check:
    if snapshot.pmset is None:
        return _skip(snapshot, "power.sleep", "AC idle sleep", "pmset")
    raw = power_setting(snapshot.pmset, "sleep")
    if raw is None:
        return Check("power.sleep", "AC idle sleep", Status.SKIP, "sleep setting not reported")
    try:
        minutes = int(raw.split()[0])
    except ValueError:
        return Check("power.sleep", "AC idle sleep", Status.SKIP, f"unparsable value {raw!r}")
    if minutes == 0:
        return Check(
            "power.sleep",
            "AC idle sleep",
            Status.OK,
            "idle sleep is disabled, the machine stays awake on AC power",
            data={"minutes": 0},
        )
    return Check(
        "power.sleep",
        "AC idle sleep",
        Status.WARN,
        f"the machine idle-sleeps after {minutes} min on AC power and will drop off the network",
        hint="sudo pmset -a sleep 0",
        data={"minutes": minutes},
    )


def check_wake_on_lan(snapshot: Snapshot) -> Check:
    if snapshot.pmset is None:
        return _skip(snapshot, "power.wake-on-lan", "Wake on LAN", "pmset")
    raw = power_setting(snapshot.pmset, "womp")
    if raw is None:
        return Check("power.wake-on-lan", "Wake on LAN", Status.SKIP, "womp setting not reported")
    enabled = raw.split()[0] == "1"
    if enabled:
        return Check(
            "power.wake-on-lan",
            "Wake on LAN",
            Status.OK,
            "wake for network access is enabled",
            data={"enabled": True},
        )
    return Check(
        "power.wake-on-lan",
        "Wake on LAN",
        Status.WARN,
        "wake for network access is disabled; the host cannot be woken remotely",
        hint="sudo pmset -a womp 1",
        data={"enabled": False},
    )


def check_autorestart(snapshot: Snapshot) -> Check:
    if snapshot.pmset is None:
        return _skip(snapshot, "power.autorestart", "Restart after power loss", "pmset")
    raw = power_setting(snapshot.pmset, "autorestart")
    if raw is None:
        return Check(
            "power.autorestart",
            "Restart after power loss",
            Status.SKIP,
            "autorestart setting not reported",
        )
    enabled = raw.split()[0] == "1"
    if enabled:
        return Check(
            "power.autorestart",
            "Restart after power loss",
            Status.OK,
            "the machine restarts automatically after a power failure",
            data={"enabled": True},
        )
    return Check(
        "power.autorestart",
        "Restart after power loss",
        Status.WARN,
        "a power cut leaves the machine off until someone presses the button",
        hint="sudo pmset -a autorestart 1",
        data={"enabled": False},
    )


def check_firewall(snapshot: Snapshot) -> Check:
    if snapshot.firewall is None:
        return _skip(snapshot, "firewall.state", "Application firewall", "firewall")
    if snapshot.firewall:
        return Check(
            "firewall.state", "Application firewall", Status.OK, "the application firewall is on"
        )
    return Check(
        "firewall.state",
        "Application firewall",
        Status.WARN,
        "the application firewall is off on a machine that listens on the network",
        hint="sudo /usr/libexec/ApplicationFirewall/socketfilterfw --setglobalstate on",
        data={"enabled": False},
    )


def check_remote_login(snapshot: Snapshot) -> Check:
    if snapshot.remote_login is None:
        return _skip(snapshot, "access.remote-login", "Remote Login (SSH)", "remote-login")
    if snapshot.remote_login:
        return Check(
            "access.remote-login", "Remote Login (SSH)", Status.OK, "Remote Login is enabled"
        )
    return Check(
        "access.remote-login",
        "Remote Login (SSH)",
        Status.WARN,
        "Remote Login is off; a headless machine then needs another remote path in",
        hint="sudo systemsetup -setremotelogin on",
        data={"enabled": False},
    )


def check_ssh_port(snapshot: Snapshot) -> Check:
    if snapshot.listening is None:
        return _skip(snapshot, "access.ssh-port", "SSH listener", "netstat")
    sockets = [sock for sock in snapshot.listening if sock.port == SSH_PORT]
    if sockets:
        addresses = sorted({sock.address for sock in sockets})
        exposed = any(sock.is_wildcard for sock in sockets)
        detail = f"listening on tcp/{SSH_PORT}: {', '.join(addresses)}"
        if exposed:
            detail += " (all interfaces)"
        return Check(
            "access.ssh-port",
            "SSH listener",
            Status.OK,
            detail,
            data={"addresses": addresses, "all_interfaces": exposed},
        )
    if snapshot.remote_login:
        return Check(
            "access.ssh-port",
            "SSH listener",
            Status.FAIL,
            f"Remote Login reports enabled but nothing is listening on tcp/{SSH_PORT}",
            hint="sudo launchctl print system/com.openssh.sshd",
        )
    return Check(
        "access.ssh-port",
        "SSH listener",
        Status.SKIP,
        f"nothing listens on tcp/{SSH_PORT} and Remote Login is off",
    )


def check_vnc_port(snapshot: Snapshot) -> Check:
    if snapshot.listening is None:
        return _skip(snapshot, "access.vnc-port", "Screen Sharing (VNC)", "netstat")
    sockets = [sock for sock in snapshot.listening if sock.port == VNC_PORT]
    if sockets:
        addresses = sorted({sock.address for sock in sockets})
        return Check(
            "access.vnc-port",
            "Screen Sharing (VNC)",
            Status.OK,
            f"listening on tcp/{VNC_PORT}: {', '.join(addresses)}",
            data={"addresses": addresses},
        )
    return Check(
        "access.vnc-port",
        "Screen Sharing (VNC)",
        Status.WARN,
        f"nothing listens on tcp/{VNC_PORT}; a GUI-only fix would need physical access",
        hint="System Settings > General > Sharing > Screen Sharing",
    )


def check_memory_pressure(snapshot: Snapshot) -> Check:
    if snapshot.vm is None or snapshot.memsize is None:
        label = "vm_stat" if snapshot.vm is None else "memsize"
        return _skip(snapshot, "memory.pressure", "Unified memory pressure", label)
    total = snapshot.memsize
    available = min(snapshot.vm.available_bytes, total)
    ratio = available / total if total else 0.0
    detail = (
        f"{human_bytes(available)} available of {human_bytes(total)} ({ratio:.0%}); "
        f"wired {human_bytes(snapshot.vm.wired_bytes)}, "
        f"compressor {human_bytes(snapshot.vm.compressed_bytes)}"
    )
    data = {
        "available_bytes": available,
        "total_bytes": total,
        "available_ratio": round(ratio, 4),
        "wired_bytes": snapshot.vm.wired_bytes,
        "compressed_bytes": snapshot.vm.compressed_bytes,
    }
    if ratio >= MEMORY_AVAILABLE_WARN:
        return Check("memory.pressure", "Unified memory pressure", Status.OK, detail, data=data)
    hint = "unload idle models with a shorter OLLAMA_KEEP_ALIVE (see: macops governor plan --help)"
    if ratio >= MEMORY_AVAILABLE_FAIL:
        return Check(
            "memory.pressure",
            "Unified memory pressure",
            Status.WARN,
            detail,
            hint=hint,
            data=data,
        )
    return Check(
        "memory.pressure",
        "Unified memory pressure",
        Status.FAIL,
        detail,
        hint=hint,
        data=data,
    )


def check_swap(snapshot: Snapshot) -> Check:
    if snapshot.swap is None:
        return _skip(snapshot, "memory.swap", "Swap usage", "swapusage")
    used = snapshot.swap.used_bytes
    data = {"used_bytes": used, "total_bytes": snapshot.swap.total_bytes}
    if used == 0:
        return Check("memory.swap", "Swap usage", Status.OK, "no swap in use", data=data)
    detail = f"{human_bytes(used)} of {human_bytes(snapshot.swap.total_bytes)} swap in use"
    if used >= SWAP_FAIL_BYTES:
        return Check(
            "memory.swap",
            "Swap usage",
            Status.FAIL,
            detail + " - the working set no longer fits in unified memory",
            hint="reduce OLLAMA_NUM_PARALLEL / model size, or unload models when idle",
            data=data,
        )
    if used >= SWAP_WARN_BYTES:
        return Check(
            "memory.swap",
            "Swap usage",
            Status.WARN,
            detail,
            hint="shorter OLLAMA_KEEP_ALIVE keeps pressure off the SSD",
            data=data,
        )
    return Check(
        "memory.swap",
        "Swap usage",
        Status.OK,
        detail + " (small, still within a healthy range)",
        data=data,
    )


def check_disk(snapshot: Snapshot, mount: str = "/") -> Check:
    if snapshot.disks is None:
        return _skip(snapshot, "disk.root", f"Disk headroom ({mount})", "df")
    disk = snapshot.disk(mount)
    if disk is None:
        return Check(
            "disk.root",
            f"Disk headroom ({mount})",
            Status.SKIP,
            f"no df row for {mount}",
        )
    ratio = disk.available_ratio
    detail = (
        f"{human_bytes(disk.available_bytes)} free of {human_bytes(disk.total_bytes)} "
        f"on {disk.mount_point} ({ratio:.0%} of the volume)"
    )
    data = {
        "available_bytes": disk.available_bytes,
        "total_bytes": disk.total_bytes,
        "available_ratio": round(ratio, 4),
        "mount": disk.mount_point,
    }
    if ratio >= DISK_AVAILABLE_WARN:
        return Check("disk.root", f"Disk headroom ({mount})", Status.OK, detail, data=data)
    hint = "model blobs live under ~/.ollama/models; prune unused tags with: ollama rm <tag>"
    status = Status.WARN if ratio >= DISK_AVAILABLE_FAIL else Status.FAIL
    return Check(
        "disk.root",
        f"Disk headroom ({mount})",
        status,
        detail,
        hint=hint,
        data=data,
    )


# ---------------------------------------------------------------------------
# Report assembly
# ---------------------------------------------------------------------------


def run_doctor(
    runner: CommandRunner,
    platform: str | None = None,
    mount: str = "/",
) -> Report:
    """Collect probes, run every check and return the report."""
    snapshot = collect(runner, platform=platform, mount=mount)
    report = Report()
    if snapshot.is_macos:
        version = f"macOS {snapshot.macos_version}" if snapshot.macos_version else "macOS"
        report.platform = version
        report.hardware = snapshot.cpu_brand

    report.checks.append(check_platform(snapshot))
    if not snapshot.is_macos:
        return report

    report.checks.extend(
        [
            check_ac_sleep(snapshot),
            check_wake_on_lan(snapshot),
            check_autorestart(snapshot),
            check_firewall(snapshot),
            check_remote_login(snapshot),
            check_ssh_port(snapshot),
            check_vnc_port(snapshot),
            check_memory_pressure(snapshot),
            check_swap(snapshot),
            check_disk(snapshot, mount=mount),
        ]
    )
    return report
