# mac-headless-ops

**Operate a headless Apple Silicon Mac like a server.** Diagnose why it fell off the network,
budget unified memory for local LLMs, and generate `launchd` jobs that load the first time.

[![CI](https://github.com/linrise/mac-headless-ops/actions/workflows/ci.yml/badge.svg)](https://github.com/linrise/mac-headless-ops/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/)
[![Open in GitHub Codespaces](https://github.com/codespaces/badge.svg)](https://codespaces.new/linrise/mac-headless-ops)

A Mac mini or Mac Studio left in a cupboard is a great little server — until it idles itself
to sleep, or a 14B model quietly pushes the whole machine into swap and SSH stops answering.
This tool covers the three things that actually break:

| Command | Question it answers |
| --- | --- |
| `macops doctor` | Will this machine still be reachable next month? |
| `macops governor` | Does this model fit, and which `OLLAMA_*` values make it fit? |
| `macops launchd` | Will this scheduled job actually load? |
| `macops sanitize` | Is anything in this tree too private to push? |
| `macops demo` | What do all of these look like on synthetic data? |

Everything is **read-only** except a plist you explicitly ask it to write, the local
`pre-push` hook you explicitly ask it to install, and the package has **no runtime
dependencies** beyond the Python standard library.

---

## Quick demo (30 seconds, synthetic data)

No Mac yet? `macops demo` replays a recorded Mac mini, a made-up 32 GiB machine and a sample
tree with deliberately fake leaks. It never probes the host and cleans up after itself.

![macops demo terminal recording](docs/demo.gif)

<details>
<summary>Text version of the same output</summary>

<!-- macops-demo:start -->
```console
$ macops demo
macops demo  (synthetic data only: nothing on this machine is probed)

[1/4] doctor - will a headless Mac stay reachable?
macops doctor  (macOS 14.6.1 on Apple M1 Pro)

OK    platform             macOS 14.6.1
OK    power.sleep          idle sleep is disabled, the machine stays awake on AC power
OK    power.wake-on-lan    wake for network access is enabled
OK    power.autorestart    the machine restarts automatically after a power failure
OK    firewall.state       the application firewall is on
OK    access.remote-login  Remote Login is enabled
OK    access.ssh-port      listening on tcp/22: * (all interfaces)
OK    access.vnc-port      listening on tcp/5900: *
OK    memory.pressure      19.76 GiB available of 32.00 GiB (62%); wired 3.61 GiB, compressor 764.06 MiB
OK    memory.swap          no swap in use
OK    disk.root            192.02 GiB free of 460.43 GiB on / (42% of the volume)

Summary: 11 ok, 0 warn, 0 fail, 0 skip

[2/4] governor - does a 7B model fit in 32 GiB?
Model    qwen2.5:7b-instruct-q4_k_m  (7B params, q4_k_m, context 8192)
  weights       4.15 GiB
  kv cache    448.00 MiB
  need          4.59 GiB
Memory
  total        32.00 GiB
  used         12.00 GiB
  reserve       8.00 GiB  (25% of total, min 6.00 GiB)
  available    12.00 GiB
Verdict  ALLOW - fits inside the headroom with 7.41 GiB to spare
Spare    7.41 GiB left after loading
Notes
  - room for up to 2 copies of this model in memory at once
  - OLLAMA_FLASH_ATTENTION=1 requires a model that supports it

export OLLAMA_KEEP_ALIVE="10m"
export OLLAMA_MAX_LOADED_MODELS="2"
export OLLAMA_NUM_PARALLEL="1"
export OLLAMA_FLASH_ATTENTION="1"
export OLLAMA_KV_CACHE_TYPE="f16"

[3/4] launchd - will this scheduled job load?
dev.example.macops-healthcheck: valid (~/Library/LaunchAgents/dev.example.macops-healthcheck.plist)

<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
	<key>EnvironmentVariables</key>
	<dict>
		<key>PATH</key>
		<string>/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin</string>
	</dict>
	<key>Label</key>
	<string>dev.example.macops-healthcheck</string>
	<key>ProcessType</key>
... 23 more line(s); `macops launchd render` writes the full plist

[4/4] sanitize - is anything here too private to push?
macops sanitize  (tree: <demo>, 2 files)

FAIL  notes/deploy.md:3  token         credential-shaped token  [token =***]
FAIL  notes/deploy.md:4  private-ipv4  private, CGNAT or mesh VPN IPv4 address  [host is***]
FAIL  notes/deploy.md:5  email         email address  [mail***]
FAIL  notes/deploy.md:6  phone-kr      Korean mobile phone number  [call***]

Summary: 4 finding(s) in 2 file(s)  (email 1, phone-kr 1, private-ipv4 1, token 1)

Demo finished: 4/4 commands ran on synthetic data. Run `macops <command> --help` for the real thing.
```
<!-- macops-demo:end -->

</details>

Prefer a browser?

* [Open the static demo on GitHub Pages](https://linrise.github.io/mac-headless-ops/) — a
  browser-only `macops doctor --json` dashboard (three synthetic Mac minis, or paste your own
  report) and a client-side `macops sanitize` paste scanner that runs the same rules as the
  CLI and masks every match. Everything is synthetic, and nothing you paste leaves the page.
  Source: [`docs/index.html`](docs/index.html).
* [Open in GitHub Codespaces](https://codespaces.new/linrise/mac-headless-ops) — the dev
  container installs the package and runs `macops demo` when it opens.

---

## Install

```bash
python3 -m pip install --user .
# or, isolated:
pipx install .
```

Python 3.10 or newer. macOS 13–15 is the supported target for live probing; every parser is
also exercised on Linux through recorded fixtures (see [Fixtures](#fixtures)).

---

## `macops doctor`

Eleven checks, no configuration, no root required for most of them:

```console
$ macops doctor
macops doctor  (macOS 14.6.1 on Apple M1 Pro)

OK    platform             macOS 14.6.1
OK    power.sleep          idle sleep is disabled, the machine stays awake on AC power
OK    power.wake-on-lan    wake for network access is enabled
OK    power.autorestart    the machine restarts automatically after a power failure
OK    firewall.state       the application firewall is on
OK    access.remote-login  Remote Login is enabled
OK    access.ssh-port      listening on tcp/22: * (all interfaces)
OK    access.vnc-port      listening on tcp/5900: *
OK    memory.pressure      19.76 GiB available of 32.00 GiB (62%); wired 3.61 GiB, compressor 764.06 MiB
OK    memory.swap          no swap in use
OK    disk.root            192.02 GiB free of 460.43 GiB on / (42% of the volume)

Summary: 11 ok, 0 warn, 0 fail, 0 skip
```

What it looks at:

* **Power** — `pmset -g custom`: AC idle sleep, wake-on-LAN, restart after power loss. A
  sleeping server is an unreachable server.
* **Network exposure** — application firewall state, Remote Login, and the actual LISTEN
  sockets from `netstat`, so "Remote Login is on but nothing listens on 22" is caught.
* **Unified memory** — `vm_stat` plus `hw.memsize`. Apple Silicon shares memory with the GPU,
  so wired and compressor pages matter more than the headline "used" number.
* **Disk** — free space on `/`, where model blobs and swap live.

Exit codes make it usable from cron or a `launchd` watchdog:

| Code | Meaning |
| --- | --- |
| `0` | healthy, warnings at most (`--strict` makes warnings fail) |
| `1` | at least one check failed |
| `2` | usage error, or a `--fixture` directory that cannot be read |

`--json` emits the same content for a dashboard or a log file. `--exit-zero` reports without
ever failing the caller.

---

## `macops governor`

Local models on Apple Silicon compete with the OS for one pool of memory. The governor turns
that into arithmetic you can put in a script.

```console
$ macops governor plan --model qwen2.5:7b-instruct-q4_k_m \
      --layers 28 --kv-heads 4 --head-dim 128 --ctx 8192 --env
Model    qwen2.5:7b-instruct-q4_k_m  (7B params, q4_k_m, context 8192)
  weights       4.15 GiB
  kv cache    448.00 MiB
  need          4.59 GiB
Memory
  total        32.00 GiB
  used         12.24 GiB
  reserve       8.00 GiB  (25% of total, min 6.00 GiB)
  available    11.76 GiB
Verdict  ALLOW - fits inside the headroom with 7.17 GiB to spare
Spare    7.17 GiB left after loading
Notes
  - room for up to 2 copies of this model in memory at once
  - OLLAMA_FLASH_ATTENTION=1 requires a model that supports it

export OLLAMA_KEEP_ALIVE="10m"
export OLLAMA_MAX_LOADED_MODELS="2"
export OLLAMA_NUM_PARALLEL="1"
export OLLAMA_FLASH_ATTENTION="1"
export OLLAMA_KV_CACHE_TYPE="f16"
```

### The arithmetic

* **Weights** — `params × bits_per_weight ÷ 8`, plus 5% runtime overhead. Bits per weight come
  from a table of GGUF quantisations (`f16` 16, `q8_0` 8.5, `q4_k_m` 4.85, `q3_k_m` 3.91, …),
  including the per-block scales those formats store.
* **KV cache** — `2 × layers × kv_heads × head_dim × ctx × element_size`. `kv_heads`, not
  attention heads: grouped-query models are the norm now, and using the wrong one overestimates
  by 4–8×. Pass the model architecture, or the plan says the KV cache is excluded.
* **Reserve** — the larger of `--reserve` (default 25% of RAM) and `--os-floor-gb` (default 6).
  Memory inside the reserve is never handed to a model, whatever the model wants.

Verdicts and what to do about them:

| Verdict | Exit code | Meaning |
| --- | --- | --- |
| `ALLOW` | 0 | fits inside the headroom with room to spare |
| `TIGHT` | 0 | fits, but under 10% of the headroom would remain — `q8_0` KV cache, short keep-alive |
| `WAIT` | 3 | would only fit by eating the reserve; unload something first |
| `REJECT` | 4 | does not fit in unallocated memory at all |

`macops governor check --need-gb 12` runs the same comparison for a workload that is not an
Ollama model. Omit `--total-gb`/`--used-gb` and the numbers are read from the running machine.

---

## `macops launchd`

Plists fail silently. This validates the traps first, then renders:

```console
$ macops launchd validate examples/launchd/macops-healthcheck.json
dev.example.macops-healthcheck: valid (~/Library/LaunchAgents/dev.example.macops-healthcheck.plist)

$ macops launchd render examples/launchd/macops-healthcheck.json --out /tmp/job.plist
wrote /tmp/job.plist
macops: install path ~/Library/LaunchAgents/dev.example.macops-healthcheck.plist
macops: load with: launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/dev.example.macops-healthcheck.plist
```

**Nothing is installed or loaded.** You copy the plist into place and run the `launchctl` line
it prints, so the change stays yours.

Errors (block rendering): reserved `com.apple.` labels, relative program paths, `KeepAlive`
together with `StartInterval`, `~` in any path, template placeholders, out-of-range calendar
keys, invalid environment variable names, system daemons working inside a user home.

Warnings (still rendered): missing log paths, log files in `/tmp`, stdout and stderr sharing
one file, `KeepAlive` with a calendar schedule, intervals under 10 s, a label without a dot.

Start from a complete example:

```bash
macops launchd example --domain user > my-job.json
$EDITOR my-job.json
macops launchd validate my-job.json
```

---

## `macops sanitize`

CI refuses a commit that carries a credential, and a public commit is permanent once it
lands. `sanitize` runs the same rules locally, on the working tree or on exactly what the
next commit would publish:

```console
$ macops sanitize --root .
macops sanitize  (tree: ., 34 files)

Summary: no findings in 34 file(s)

$ macops sanitize --staged
macops sanitize  (staged: ., 2 files)

FAIL  docs/notes.md:12  email         email address  [contact***today]
FAIL  docs/notes.md:14  private-ipv4  private, CGNAT or mesh VPN IPv4 address  [host is***]

Summary: 2 finding(s) in 2 file(s)  (email 1, private-ipv4 1)
```

What it looks for:

* **Credentials** — GitHub, OpenAI-style, AWS, Slack and GitLab tokens, private key blocks.
* **Network details** — private, CGNAT and IPv6 unique-local addresses, tunnel hostnames.
* **Personal data** — e-mail addresses, absolute user-home paths, phone numbers and Korean
  resident registration numbers.
* **Your own terms** — `--denylist FILE` rejects extra literals, one per line, `#` comments
  allowed, matched case-insensitively.

The matched value is never printed: the report shows the file, the line and the rule, with
the span replaced by `***`, so a CI log or a pasted report stays safe too.

| Exit code | Meaning |
| --- | --- |
| `0` | clean, or the hook was installed |
| `1` | findings exist; do not publish |
| `2` | usage error, an unreadable denylist, or a git problem |

`--root` walks the working tree and skips `.git`, caches and build output, plus binaries and
files over 2 MiB. `--staged` reads the index rather than the working tree, because the index
is what the commit would contain: a secret staged and then edited away locally is still a
secret that would have been pushed. `--json` emits the same content for a log file.

### The `pre-push` hook

```console
$ macops sanitize --install-hook
installed /path/to/repo/.git/hooks/pre-push
macops: this hook runs `macops sanitize` before every push
```

The hook pins the interpreter that installed it and scans the whole tree, so a push stops
before a secret leaves the machine. A `pre-push` that macops did not write is never
overwritten: the installer exits `2` and says so, and `--force` first keeps it as
`pre-push.pre-macops`. Running `--install-hook` again refreshes a hook macops wrote and
reports `already installed` when nothing changed. Nothing is installed without that flag.

---

## Fixtures

Every probe is text parsing behind a swappable command runner, and all output formats are
recorded in `examples/fixtures/`. That is how the tests run on Linux and how you can reproduce a
report from a machine you cannot reach right now:

```bash
macops doctor --fixture examples/fixtures
macops governor plan --fixture examples/fixtures --model llama3.1:8b
```

To capture a real machine, save the output of the same commands into a directory with those file
names (`pmset -g custom`, `vm_stat`, `df -kP /`, `sysctl -n hw.memsize`, …) plus a
`platform.txt` containing `darwin`.

Two more synthetic machines back the scenarios on the [static demo](https://linrise.github.io/mac-headless-ops/):
`examples/fixtures-sleepy/` trips the power, firewall, VNC and memory warnings, and
`examples/fixtures-overloaded/` fails on memory, swap and disk.

```bash
macops doctor --fixture examples/fixtures-sleepy
macops doctor --fixture examples/fixtures-overloaded
```

---

## Safety and scope

* `doctor` only reads: `pmset -g custom`, `socketfilterfw --getglobalstate`,
  `systemsetup -getremotelogin`, `netstat`, `df`, `vm_stat`, `sysctl`, `sw_vers`. Nothing is
  changed and no file is written.
* `launchd` renders a file; it never writes to `/Library` or `~/Library`, never calls
  `launchctl`, and never runs as root.
* `governor` is pure arithmetic except when it reads `hw.memsize` and `vm_stat`.
* `sanitize` only reads the files it reports on. It writes one file in one case: the
  `pre-push` hook, and only when you pass `--install-hook`.
* `demo` probes nothing: it replays bundled fixtures, does arithmetic on round numbers and
  scans a sample tree created and deleted inside a temporary directory.

Known limits: the parsers follow macOS 13–15 output. Apple is not involved in this project and
has not endorsed it; `pmset`, `launchd` and Ollama are their owners' products. Memory estimates
are estimates — treat `ALLOW` as "worth trying under load", not a guarantee, and watch `vm_stat`
while a model is actually serving.

---

## 한국어 안내

**헤드리스 Apple Silicon 맥(맥미니·맥스튜디오)을 서버처럼 쓰기 위한 도구입니다.**

설치:

```bash
python3 -m pip install --user .
```

네 가지 명령:

* `macops doctor` — 절전 설정(`pmset`), 방화벽, SSH/VNC 포트, 통합 메모리 압박, 디스크 여유를
  점검합니다. 읽기 전용이고, 실패가 있으면 종료 코드 1을 돌려줍니다.
* `macops governor` — 로컬 LLM(예: Ollama) 한 개가 메모리에 들어가는지 계산하고
  `OLLAMA_KEEP_ALIVE`, `OLLAMA_MAX_LOADED_MODELS`, `OLLAMA_KV_CACHE_TYPE` 같은 환경변수를
  판정에 맞춰 출력합니다. `--env`를 붙이면 `export` 줄로 나옵니다.
* `macops launchd` — JSON 작업 설명을 검증한 뒤 `.plist`로 렌더링합니다. 설치는 하지 않으므로,
  출력된 경로에 복사하고 안내되는 `launchctl bootstrap` 명령을 직접 실행하면 됩니다.
* `macops sanitize` — 토큰·개인키·사설망 주소·이메일·전화번호 같은 값이 섞였는지 작업 트리나
  스테이징된 내용을 검사합니다. 찾은 값은 `***`로 가려서 보여주고, 있으면 종료 코드 1입니다.
  `--install-hook`으로 `pre-push` 훅을 설치하면 push 전에 자동으로 검사합니다.
* `macops demo` — 맥이 없어도 네 명령을 합성 데이터로 30초 동안 시연합니다. 이 기기는
  읽지도 바꾸지도 않으며, 임시 폴더는 끝나면 지웁니다. GitHub Codespaces(개발 컨테이너)에서
  열면 설치와 `macops demo`가 자동으로 실행됩니다.

맥이 없어도 브라우저에서 바로 볼 수 있습니다: <https://linrise.github.io/mac-headless-ops/> —
합성 목업 데이터로 `macops doctor --json` 대시보드와 붙여넣기 `macops sanitize` 검사를 돌려
보는 정적 페이지입니다(모든 처리는 브라우저 안에서만 일어나고 업로드하지 않습니다).

맥이 없거나 원격지 맥의 상태를 재현하려면 `--fixture examples/fixtures`를 붙이면 됩니다.
자세한 사용법은 위 영문 절을 참고하세요.

---

## Contributing

Issues and pull requests are welcome — see [CONTRIBUTING.md](CONTRIBUTING.md). A new diagnostic
check needs a parser test, a threshold test and a fixture update, and CI runs a public-safety
scan on every push: no credentials, private addresses, e-mail addresses or personal paths.

## Changelog

Release notes are in [CHANGELOG.md](CHANGELOG.md).

## License

MIT — see [LICENSE](LICENSE).
