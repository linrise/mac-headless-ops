"""launchd job descriptions: parsing, validation traps and plist rendering."""

from __future__ import annotations

import json
import plistlib

import pytest

from mac_headless_ops.launchd import (
    CALENDAR_KEYS,
    DOMAINS,
    FIELDS,
    JobSpec,
    SpecError,
    errors_only,
    example_spec,
    render_checked,
    validate,
)

# Built at runtime so the repository never carries an absolute home path.
HOME = "/" + "Users" + "/demo"


def make(**overrides) -> JobSpec:
    payload = {"label": "dev.example.job", "program": "/usr/local/bin/true"}
    payload.update(overrides)
    return JobSpec.from_dict(payload)


def messages(issues) -> str:
    return " | ".join(str(issue) for issue in issues)


# ---------------------------------------------------------------------------
# parsing
# ---------------------------------------------------------------------------


def test_minimal_description_gets_defaults():
    spec = make()
    assert spec.domain == "user"
    assert spec.run_at_load is True
    assert spec.keep_alive is False
    assert spec.args == ()
    assert spec.install_path.endswith("dev.example.job.plist")


def test_unknown_field_suggests_the_neighbour():
    with pytest.raises(SpecError) as excinfo:
        JobSpec.from_dict({"label": "dev.example.job", "program": "/bin/true", "lable": "typo"})
    assert "did you mean 'label'" in str(excinfo.value)


def test_unknown_field_without_neighbour_lists_allowed_fields():
    with pytest.raises(SpecError) as excinfo:
        JobSpec.from_dict({"label": "a.b", "program": "/bin/true", "wipe_disk": True})
    assert "allowed:" in str(excinfo.value)


def test_missing_required_fields_raise():
    with pytest.raises(SpecError, match="label"):
        JobSpec.from_dict({"program": "/bin/true"})
    with pytest.raises(SpecError, match="program"):
        JobSpec.from_dict({"label": "a.b"})


def test_wrong_types_are_rejected():
    with pytest.raises(SpecError, match="args"):
        JobSpec.from_dict({"label": "a.b", "program": "/bin/true", "args": "one"})
    with pytest.raises(SpecError, match="run_at_load"):
        JobSpec.from_dict({"label": "a.b", "program": "/bin/true", "run_at_load": "yes"})
    with pytest.raises(SpecError, match="start_interval"):
        JobSpec.from_dict({"label": "a.b", "program": "/bin/true", "start_interval": 1.5})
    with pytest.raises(SpecError, match="environment"):
        JobSpec.from_dict({"label": "a.b", "program": "/bin/true", "environment": {"A": 1}})


def test_invalid_json_is_reported():
    with pytest.raises(SpecError, match="invalid JSON"):
        JobSpec.from_json("{not json")


def test_dict_round_trip():
    spec = make(
        args=["--flag"],
        start_calendar={"Hour": 3},
        environment={"B": "2", "A": "1"},
        stdout_path="/var/log/a.log",
        stderr_path="/var/log/a.err",
    )
    again = JobSpec.from_dict(json.loads(json.dumps(spec.to_dict())))
    assert again == spec


def test_catalog_constants_are_documented():
    assert "label" in FIELDS and "program" in FIELDS
    assert set(DOMAINS) == {"user", "system"}
    assert CALENDAR_KEYS["Weekday"] == (0, 7)


# ---------------------------------------------------------------------------
# validation traps
# ---------------------------------------------------------------------------


def test_clean_job_has_no_errors():
    issues = validate(make(stdout_path="/var/log/a.log", stderr_path="/var/log/a.err"))
    assert errors_only(issues) == []


def test_keep_alive_with_start_interval_is_an_error():
    issues = validate(make(keep_alive=True, start_interval=300))
    assert any(i.is_error and "KeepAlive" in i.message for i in issues)


def test_relative_program_is_an_error():
    issues = validate(make(program="ollama"))
    assert any(i.is_error and "absolute" in i.message for i in issues)


def test_placeholder_program_is_an_error():
    issues = validate(make(program="/opt/homebrew/bin/{{BINARY}}"))
    assert any(i.is_error and "placeholder" in i.message for i in issues)


def test_reserved_apple_label_is_an_error():
    issues = validate(make(label="com.apple.myjob"))
    assert any(i.is_error and "reserved" in i.message for i in issues)


def test_label_without_a_dot_only_warns():
    issues = validate(make(label="myjob"))
    assert errors_only(issues) == []
    assert any(i.severity == "warning" and "reverse-DNS" in i.message for i in issues)


def test_tilde_paths_are_errors():
    issues = validate(make(stdout_path="~/Library/Logs/a.log"))
    assert any(i.is_error and "'~'" in i.message for i in issues)


def test_tmp_log_path_warns():
    issues = validate(make(stdout_path="/tmp/a.log"))
    assert any(i.severity == "warning" and "/tmp" in i.message for i in issues)


def test_missing_log_paths_warn():
    issues = validate(make())
    warnings = [i for i in issues if i.severity == "warning"]
    assert any("StandardOutPath" in w.message for w in warnings)
    assert any("StandardErrorPath" in w.message for w in warnings)


def test_shared_log_file_warns():
    issues = validate(make(stdout_path="/var/log/a.log", stderr_path="/var/log/a.log"))
    assert any("interleaved" in i.message for i in issues)


def test_calendar_range_is_checked():
    issues = validate(make(start_calendar={"Hour": 24}))
    assert any(i.is_error and "outside 0-23" in i.message for i in issues)


def test_calendar_keys_are_checked():
    with pytest.raises(SpecError, match="unknown calendar key"):
        make(start_calendar={"Second": 30})


def test_environment_names_are_checked():
    issues = validate(make(environment={"PATH-EXTRA": "/usr/bin"}))
    assert any(i.is_error and "environment" in i.message for i in issues)
    assert errors_only(validate(make(environment={"OLLAMA_KEEP_ALIVE": "10m"}))) == []


def test_process_type_is_checked():
    issues = validate(make(process_type="Fast"))
    assert any(i.is_error and "process_type" in i.message for i in issues)


def test_nice_range_is_checked():
    issues = validate(make(nice=99))
    assert any(i.is_error and "nice" in i.message for i in issues)


def test_system_daemon_cannot_work_inside_a_home():
    issues = validate(make(domain="system", working_directory=f"{HOME}/project"))
    assert any(i.is_error and "user homes" in i.message for i in issues)


def test_domain_must_be_known():
    issues = validate(make(domain="daemon"))
    assert any(i.is_error and "domain" in i.message for i in issues)


def test_short_interval_warns():
    issues = validate(make(start_interval=5))
    assert any(i.severity == "warning" and "10 s" in i.message for i in issues)


# ---------------------------------------------------------------------------
# rendering
# ---------------------------------------------------------------------------


def test_render_produces_a_loadable_plist():
    spec = make(
        args=["doctor", "--json"],
        start_calendar=[{"Hour": 8, "Minute": 15}, {"Hour": 20, "Minute": 15}],
        stdout_path="/var/log/a.log",
        stderr_path="/var/log/a.err",
        environment={"PATH": "/usr/bin:/bin"},
        process_type="Background",
        throttle_interval=30,
        nice=5,
        low_priority_io=True,
    )
    payload = plistlib.loads(spec.render().encode("utf-8"))
    assert payload["Label"] == "dev.example.job"
    assert payload["ProgramArguments"] == ["/usr/local/bin/true", "doctor", "--json"]
    assert payload["StartCalendarInterval"] == [
        {"Hour": 8, "Minute": 15},
        {"Hour": 20, "Minute": 15},
    ]
    assert payload["EnvironmentVariables"] == {"PATH": "/usr/bin:/bin"}
    assert payload["RunAtLoad"] is True
    assert payload["LowPriorityIO"] is True
    assert payload["Nice"] == 5
    assert "KeepAlive" not in payload
    assert "StartInterval" not in payload


def test_single_calendar_entry_is_a_dict():
    payload = plistlib.loads(make(start_calendar={"Minute": 5}).render().encode("utf-8"))
    assert payload["StartCalendarInterval"] == {"Minute": 5}


def test_start_interval_is_rendered_as_integer():
    payload = plistlib.loads(make(start_interval=600).render().encode("utf-8"))
    assert payload["StartInterval"] == 600


def test_render_checked_refuses_invalid_specs():
    with pytest.raises(SpecError, match="error"):
        render_checked(make(program="relative/path"))


def test_install_paths_and_bootstrap_commands():
    user = make(domain="user")
    system = make(domain="system")
    assert user.install_path.startswith("~/Library/LaunchAgents/")
    assert system.install_path.startswith("/Library/LaunchDaemons/")
    assert user.bootstrap_command().startswith("launchctl bootstrap gui/")
    assert system.bootstrap_command().startswith("sudo launchctl bootstrap system")


# ---------------------------------------------------------------------------
# example
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("domain", ["user", "system"])
def test_example_spec_is_valid(domain):
    spec = example_spec(domain)
    assert errors_only(validate(spec)) == []
    payload = plistlib.loads(spec.render().encode("utf-8"))
    assert payload["Label"] == spec.label
    assert spec.domain == domain
