"""Doctor checks: thresholds, hints and report behaviour."""

from __future__ import annotations

import json

import pytest

from mac_headless_ops.doctor import (
    Snapshot,
    check_ac_sleep,
    check_autorestart,
    check_disk,
    check_firewall,
    check_memory_pressure,
    check_platform,
    check_remote_login,
    check_ssh_port,
    check_swap,
    check_vnc_port,
    check_wake_on_lan,
    run_doctor,
)
from mac_headless_ops.parsers import DiskUsage, ListeningSocket, SwapUsage, VmStat
from mac_headless_ops.report import Status
from mac_headless_ops.runner import FixtureRunner
from mac_headless_ops.units import GIB, MIB


def _snapshot(**kwargs) -> Snapshot:
    base = {"platform": "darwin", "macos_version": "14.6.1", "cpu_brand": "Apple M1 Pro"}
    base.update(kwargs)
    return Snapshot(**base)


def _vm(available_pages: int, page_size: int = 16384, wired_pages: int = 1000) -> VmStat:
    return VmStat(
        page_size=page_size,
        pages={
            "Pages free": available_pages,
            "Pages inactive": 0,
            "Pages speculative": 0,
            "Pages wired down": wired_pages,
            "Pages occupied by compressor": 0,
        },
    )


# ---------------------------------------------------------------------------
# fixture-driven end-to-end run
# ---------------------------------------------------------------------------


def test_healthy_fixture_reports_no_failures(fixtures_dir):
    report = run_doctor(FixtureRunner(fixtures_dir), platform="darwin")
    assert report.exit_code() == 0
    assert report.worst is not Status.FAIL
    assert report.counts()["fail"] == 0
    ids = {check.id for check in report.checks}
    assert {"power.sleep", "firewall.state", "memory.pressure", "disk.root"} <= ids
    assert report.platform == "macOS 14.6.1"
    assert report.hardware == "Apple M1 Pro"


def test_healthy_fixture_json_is_serialisable(fixtures_dir):
    report = run_doctor(FixtureRunner(fixtures_dir), platform="darwin")
    payload = json.loads(report.to_json())
    assert payload["summary"]["fail"] == 0
    assert payload["checks"][0]["id"] == "platform"
    assert payload["worst"] in {"ok", "warn", "skip"}


def test_non_macos_host_skips_hardware_checks(empty_runner):
    report = run_doctor(empty_runner, platform="linux")
    assert len(report.checks) == 1
    assert report.checks[0].status is Status.SKIP
    assert "macOS only" in report.checks[0].detail
    assert report.exit_code() == 0


# ---------------------------------------------------------------------------
# power
# ---------------------------------------------------------------------------


def test_ac_sleep_disabled_is_ok():
    snap = _snapshot(pmset={"AC Power": {"sleep": "0", "womp": "1", "autorestart": "1"}})
    check = check_ac_sleep(snap)
    assert check.status is Status.OK
    assert check.data["minutes"] == 0


def test_ac_sleep_enabled_warns_and_suggests_pmset():
    snap = _snapshot(pmset={"AC Power": {"sleep": "15"}})
    check = check_ac_sleep(snap)
    assert check.status is Status.WARN
    assert "pmset -a sleep 0" in (check.hint or "")


def test_power_checks_skip_when_pmset_is_missing():
    snap = _snapshot(problems={"pmset": "command not found"})
    for check in (check_ac_sleep(snap), check_wake_on_lan(snap), check_autorestart(snap)):
        assert check.status is Status.SKIP
        assert "command not found" in check.detail


def test_wake_on_lan_and_autorestart_flags():
    off = _snapshot(pmset={"AC Power": {"womp": "0", "autorestart": "0"}})
    assert check_wake_on_lan(off).status is Status.WARN
    assert check_autorestart(off).status is Status.WARN
    on = _snapshot(pmset={"AC Power": {"womp": "1", "autorestart": "1"}})
    assert check_wake_on_lan(on).status is Status.OK
    assert check_autorestart(on).status is Status.OK


# ---------------------------------------------------------------------------
# network exposure
# ---------------------------------------------------------------------------


def test_firewall_off_warns():
    check = check_firewall(_snapshot(firewall=False))
    assert check.status is Status.WARN
    assert "socketfilterfw" in (check.hint or "")
    assert check_firewall(_snapshot(firewall=True)).status is Status.OK


def test_remote_login_off_warns():
    check = check_remote_login(_snapshot(remote_login=False))
    assert check.status is Status.WARN
    assert "systemsetup" in (check.hint or "")


def test_ssh_port_ok_when_listening():
    sockets = [ListeningSocket("tcp6", "*", 22)]
    check = check_ssh_port(_snapshot(listening=sockets, remote_login=True))
    assert check.status is Status.OK
    assert check.data["all_interfaces"] is True


def test_ssh_port_fails_when_login_is_on_but_nothing_listens():
    check = check_ssh_port(_snapshot(listening=[], remote_login=True))
    assert check.status is Status.FAIL


def test_ssh_port_skipped_when_login_is_off():
    check = check_ssh_port(_snapshot(listening=[], remote_login=False))
    assert check.status is Status.SKIP


def test_vnc_port_reports_listener():
    sockets = [ListeningSocket("tcp4", "*", 5900)]
    assert check_vnc_port(_snapshot(listening=sockets)).status is Status.OK
    assert check_vnc_port(_snapshot(listening=[])).status is Status.WARN


# ---------------------------------------------------------------------------
# memory
# ---------------------------------------------------------------------------


def test_memory_pressure_ok_when_plenty_available():
    snap = _snapshot(memsize=32 * GIB, vm=_vm(available_pages=(16 * GIB) // 16384))
    check = check_memory_pressure(snap)
    assert check.status is Status.OK
    assert check.data["available_ratio"] == pytest.approx(0.5, abs=0.01)


def test_memory_pressure_warns_then_fails():
    warn = _snapshot(memsize=32 * GIB, vm=_vm(available_pages=(6 * GIB) // 16384))
    assert check_memory_pressure(warn).status is Status.WARN
    fail = _snapshot(memsize=32 * GIB, vm=_vm(available_pages=(1 * GIB) // 16384))
    assert check_memory_pressure(fail).status is Status.FAIL


def test_memory_pressure_skips_without_probes():
    check = check_memory_pressure(_snapshot(vm=None, memsize=32 * GIB))
    assert check.status is Status.SKIP


def test_swap_usage_levels():
    ok = _snapshot(swap=SwapUsage(2 * GIB, 0, 2 * GIB))
    small = _snapshot(swap=SwapUsage(8 * GIB, 3 * GIB, 5 * GIB))
    huge = _snapshot(swap=SwapUsage(16 * GIB, 9 * GIB, 7 * GIB))
    assert check_swap(ok).status is Status.OK
    assert check_swap(small).status is Status.WARN
    assert check_swap(huge).status is Status.FAIL


# ---------------------------------------------------------------------------
# disk
# ---------------------------------------------------------------------------


def _disk(available_ratio: float) -> DiskUsage:
    total = 500 * 1024**3 // 1024
    available = int(total * available_ratio)
    return DiskUsage(
        filesystem="/dev/disk3s1s1",
        total_bytes=total * 1024,
        used_bytes=(total - available) * 1024,
        available_bytes=available * 1024,
        capacity_percent=round((1 - available_ratio) * 100, 1),
        mount_point="/",
    )


def test_disk_headroom_levels():
    assert check_disk(_snapshot(disks=[_disk(0.5)])).status is Status.OK
    assert check_disk(_snapshot(disks=[_disk(0.10)])).status is Status.WARN
    fail = check_disk(_snapshot(disks=[_disk(0.02)]))
    assert fail.status is Status.FAIL
    assert "ollama rm" in (fail.hint or "")


def test_disk_skips_when_mount_is_absent():
    other = DiskUsage("/dev/disk9s1", 10 * GIB, GIB, 9 * GIB, 10.0, "/Volumes/other")
    assert check_disk(_snapshot(disks=[other])).status is Status.SKIP


# ---------------------------------------------------------------------------
# report semantics
# ---------------------------------------------------------------------------


def test_report_exit_codes_and_rendering(fixtures_dir):
    report = run_doctor(FixtureRunner(fixtures_dir), platform="darwin")
    text = report.render_text()
    assert "Summary:" in text
    assert "memory.pressure" in text

    report.add("x.fail", "Synthetic failure", Status.FAIL, "boom")
    assert report.exit_code() == 1
    assert report.worst is Status.FAIL
    assert "boom" in report.render_text(color=True)


def test_report_strict_mode_treats_warnings_as_failure(fixtures_dir):
    report = run_doctor(FixtureRunner(fixtures_dir), platform="darwin")
    report.add("x.warn", "Synthetic warning", Status.WARN, "meh")
    assert report.exit_code() == 0
    assert report.exit_code(strict=True) == 1


def test_platform_check_mentions_non_macos_platform():
    check = check_platform(Snapshot(platform="linux"))
    assert check.status is Status.SKIP
    assert "linux" in check.detail


def test_fixture_report_byte_values_are_consistent(fixtures_dir):
    report = run_doctor(FixtureRunner(fixtures_dir), platform="darwin")
    memory = next(check for check in report.checks if check.id == "memory.pressure")
    available = memory.data["available_bytes"]
    assert 19 * GIB < available < 20 * GIB
    assert memory.data["wired_bytes"] == 236789 * 16384
    assert MIB > 0
