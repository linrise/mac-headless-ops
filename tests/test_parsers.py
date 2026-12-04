"""Parsers must be tolerant of real-world formatting and fail loudly on garbage."""

from __future__ import annotations

import pytest

from mac_headless_ops.parsers import (
    ParseError,
    parse_df,
    parse_firewall_state,
    parse_int_value,
    parse_macos_version,
    parse_netstat_listening,
    parse_pmset_custom,
    parse_remote_login,
    parse_swap_usage,
    parse_vm_stat,
    power_setting,
)
from mac_headless_ops.units import GIB, MIB, human_bytes, parse_size

PMSET = """Battery Power:
 sleep                10
 powernap             0

AC Power:
 sleep                0
 displaysleep         0
 womp                 1
 autorestart          1
 hibernatefile        /var/vm/sleepimage
"""

VM_STAT = """Mach Virtual Memory Statistics: (page size of 16384 bytes)
Pages free:                              812345.
Pages active:                            745678.
Pages inactive:                          421209.
Pages speculative:                        61234.
Pages wired down:                        236789.
Pages purgeable:                          12345.
"Translation faults":                 9987654321.
Pages stored in compressor:               48900.
Pages occupied by compressor:             48900.
"""

DF = """Filesystem     1024-blocks      Used  Available Capacity  Mounted on
/dev/disk3s1s1   482797652 281453140  201344512    58%     /
devfs                 336       336          0   100%     /dev
map auto_home           0         0          0   100%     /System/Volumes/Data/home
"""

NETSTAT = """Active Internet connections (including servers)
Proto Recv-Q Send-Q  Local Address          Foreign Address        (state)
tcp4       0      0  127.0.0.1.11434        *.*                    LISTEN
tcp6       0      0  *.22                   *.*                    LISTEN
tcp4       0      0  *.5900                 *.*                    LISTEN
tcp4    1234      0  127.0.0.1.49152        127.0.0.1.11434        ESTABLISHED
"""


def test_pmset_sections_are_split_by_power_source():
    sections = parse_pmset_custom(PMSET)
    assert set(sections) == {"Battery Power", "AC Power"}
    assert sections["AC Power"]["sleep"] == "0"
    assert sections["AC Power"]["hibernatefile"] == "/var/vm/sleepimage"


def test_power_setting_prefers_ac_power():
    sections = parse_pmset_custom(PMSET)
    assert power_setting(sections, "sleep") == "0"
    assert power_setting(sections, "nonexistent") is None


def test_pmset_without_sections_raises():
    with pytest.raises(ParseError):
        parse_pmset_custom("sleep 0\n")


def test_vm_stat_page_arithmetic():
    vm = parse_vm_stat(VM_STAT)
    assert vm.page_size == 16384
    assert vm.pages["Pages free"] == 812345
    assert vm.available_bytes == (812345 + 421209 + 61234) * 16384
    assert vm.wired_bytes == 236789 * 16384
    assert vm.compressed_bytes == 48900 * 16384


def test_vm_stat_defaults_page_size_when_header_missing():
    vm = parse_vm_stat("Pages free: 10.\n")
    assert vm.page_size == 4096
    assert vm.free_bytes == 10 * 4096


def test_vm_stat_garbage_raises():
    with pytest.raises(ParseError):
        parse_vm_stat("hello\n")


def test_swap_usage_is_parsed_into_bytes():
    swap = parse_swap_usage("total = 2048.00M  used = 512.00M  free = 1536.00M  (encrypted)")
    assert swap.total_bytes == 2048 * MIB
    assert swap.used_bytes == 512 * MIB
    assert swap.free_bytes == 1536 * MIB
    assert swap.used_ratio == pytest.approx(0.25)


def test_swap_usage_without_total_raises():
    with pytest.raises(ParseError):
        parse_swap_usage("nothing to see here")


def test_df_converts_blocks_to_bytes_and_skips_header():
    disks = parse_df(DF)
    assert [disk.mount_point for disk in disks] == [
        "/",
        "/dev",
        "/System/Volumes/Data/home",
    ]
    root = disks[0]
    assert root.total_bytes == 482797652 * 1024
    assert root.available_bytes == 201344512 * 1024
    assert root.capacity_percent == pytest.approx(58.0)
    assert root.available_ratio == pytest.approx(201344512 / 482797652)
    assert disks[1].capacity_percent == pytest.approx(100.0)


def test_df_garbage_raises():
    with pytest.raises(ParseError):
        parse_df("no rows here\n")


def test_netstat_returns_only_listening_tcp_sockets():
    sockets = parse_netstat_listening(NETSTAT)
    assert sorted({sock.port for sock in sockets}) == [22, 5900, 11434]
    wildcard = [sock for sock in sockets if sock.port == 22]
    assert wildcard[0].address == "*"
    assert wildcard[0].is_wildcard


def test_netstat_ignores_established_connections():
    sockets = parse_netstat_listening(NETSTAT)
    assert all(sock.port != 49152 for sock in sockets)


def test_firewall_state_reads_disabled_before_enabled():
    assert parse_firewall_state("Firewall is disabled. (State = 0)") is False
    assert parse_firewall_state("Firewall is enabled. (State = 1)") is True


def test_firewall_state_uses_numeric_state_when_words_are_missing():
    assert parse_firewall_state("State = 1") is True


def test_remote_login_flag():
    assert parse_remote_login("Remote Login: On") is True
    assert parse_remote_login("Remote Login: Off") is False
    with pytest.raises(ParseError):
        parse_remote_login("You need root privileges to run this command.")


def test_integer_parsing_tolerates_separators():
    assert parse_int_value(" 34,359,738,368\n") == 34359738368
    with pytest.raises(ParseError):
        parse_int_value("not a number")


def test_macos_version_uses_first_line():
    assert parse_macos_version("14.6.1\n") == "14.6.1"


def test_parse_size_units():
    assert parse_size("32") == 32
    assert parse_size("512MB") == 512 * MIB
    assert parse_size("1.5GiB") == int(1.5 * GIB)
    with pytest.raises(ValueError):
        parse_size("thirty")


def test_human_bytes_formats_binary_units():
    assert human_bytes(0) == "0 B"
    assert human_bytes(1536) == "1.50 KiB"
    assert human_bytes(2 * GIB) == "2.00 GiB"
    assert human_bytes(-GIB) == "-1.00 GiB"
