# Contributing

Thanks for taking a look. This is a small, deliberately boring tool: it should be easy to
audit, easy to run on a machine with no network, and hard to break.

## Development setup

```bash
git clone https://github.com/linrise/mac-headless-ops.git
cd mac-headless-ops
python3 -m venv .venv
. .venv/bin/activate
pip install -e ".[dev]"

pytest            # unit tests, no macOS required
ruff check .      # lint
ruff format .     # formatting (CI checks this)
python tools/public_safe.py --root .   # or: macops sanitize --root .
```

Everything runs on Linux: probes are text parsing behind `CommandRunner`, and recorded macOS
output lives in `examples/fixtures/`. If you do have a Mac, also run:

```bash
macops doctor
macops governor plan --model llama3.1:8b
```

## Ground rules

* **Standard library only at runtime.** Developers may need `pytest` and `ruff`; the installed
  package must import and run with no third-party dependencies.
* **Parsers stay pure.** `parsers.py` takes text and returns dataclasses. No `subprocess` calls
  below `runner.py`, so the whole toolkit is testable off-device.
* **Checks are read-only.** A diagnostic that changes a setting is a bug. Print the command a
  human should run instead.
* **Thresholds are constants.** If you tune a memory or disk threshold, change the module-level
  constant and the test that pins it, so the number is visible in review.
* **Nothing is published by this tool.** `launchd render` writes a file the caller names; it
  never touches `/Library`, `~/Library` or `launchctl`.

## Adding a diagnostic check

1. Add the probe to `collect()` in `doctor.py` and a parser test in `tests/test_parsers.py`.
2. Write the check as `check_<thing>(snapshot) -> Check`, with `hint=` carrying the exact command
   or UI path that fixes it.
3. Cover all four outcomes in `tests/test_doctor.py`: OK, WARN, FAIL and SKIP (probe missing).
4. If the check needs new command output, record it in `examples/fixtures/` and add the mapping
   to `FixtureRunner.FIXTURE_FILES`.
5. Mention the check in the README "What it looks at" list.

## Public-safety gate

This repository is public and `tools/public_safe.py` runs on every push. It rejects credentials,
private/CGNAT IPv6 and IPv4 addresses, tunnel hostnames, e-mail addresses, absolute user-home
paths, Korean phone numbers and resident registration numbers. `macops sanitize` runs the same
rules from the installed package, and `macops sanitize --install-hook` runs them before every
push.

Test only with documentation ranges (`198.51.100.0/24`, `203.0.113.0/24`) or loopback, and never
paste real `pmset`/`netstat` output that contains a machine name you would rather not publish.

## Pull requests

* One concern per pull request, with a short "why" in the description.
* `pytest` and `ruff check .` must pass; CI runs both on Python 3.10–3.13 plus a macOS smoke job.
* If a change alters output that the README shows, update the README in the same pull request.
* No secrets, tokens, private addresses or personal data in code, tests, fixtures or commit
  messages. Commit messages should describe the change, not the machine it was tested on.

## Reporting a problem

Open an issue with the failing command, the OS version, and the relevant `macops doctor --json`
output after removing anything you do not want public.
