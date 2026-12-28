# Changelog

All notable changes to this project are documented in this file. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- GitHub Pages static demo (`docs/index.html`, `docs/assets/`): a browser-only dashboard that
  renders `macops doctor --json` reports for three synthetic machines (healthy, sleepy,
  overloaded) or any pasted report, and a client-side `macops sanitize` paste scanner that
  mirrors the CLI rules and masks every match. No third-party requests, no uploads.
- Two more synthetic fixture sets, `examples/fixtures-sleepy/` (power, firewall, VNC and
  memory warnings) and `examples/fixtures-overloaded/` (memory, swap and disk failures), used
  by the static demo and runnable with `macops doctor --fixture DIR`.

## [0.1.0] - 2026-12-21

First public release.

### Added

- `macops doctor` — read-only checks for idle sleep, wake-on-LAN, restart after power loss,
  application firewall, Remote Login, listening SSH and VNC ports, unified memory pressure,
  swap usage and disk headroom. Text and `--json` output, `--strict`, `--exit-zero` and
  `--fixture DIR` to replay recorded command output.
- `macops governor plan` / `check` — estimates model weights (GGUF bits-per-weight table plus
  5% runtime overhead) and KV cache, compares them with the memory budget kept away from the
  OS, and prints the matching `OLLAMA_*` environment variables. Verdicts `ALLOW`, `TIGHT`,
  `WAIT` and `REJECT` with distinct exit codes.
- `macops launchd validate` / `render` / `example` — JSON job descriptions validated against
  the usual plist traps, then rendered to a property list. Nothing is installed or loaded.
- `macops sanitize` — scans a working tree, the git index (`--staged`) or a custom tree for
  credentials, private/CGNAT/ULA addresses, tunnel hostnames, e-mail addresses, home paths,
  Korean phone and resident-registration numbers, plus an optional `--denylist FILE`. Matched
  values are masked in the report. `--install-hook` installs a `pre-push` hook without
  overwriting someone else's.
- `macops demo` — a 30-second offline tour of all four commands using bundled fixtures, round
  memory numbers and a deliberately leaky sample tree; it never probes the host.
- GitHub Codespaces dev container (`.devcontainer/devcontainer.json`) that installs the
  package and runs `macops demo` on creation.
- Recorded macOS fixtures in `examples/fixtures/` and bundled copies for the demo.
- Test suite covering parsers, checks, thresholds, CLI behaviour, documentation truth and a
  public-safety scan; CI runs it on Python 3.10–3.13 plus a macOS smoke job.

[Unreleased]: https://github.com/linrise/mac-headless-ops/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/linrise/mac-headless-ops/releases/tag/v0.1.0
