"""The ``macops`` command line interface."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .demo import render_demo
from .doctor import run_doctor
from .governor import Policy, estimate_model, plan_model, plan_need, read_memory
from .launchd import JobSpec, SpecError, errors_only, example_spec, validate
from .runner import CommandRunner, FixtureRunner, SubprocessRunner
from .sanitize import HookResult, install_hook, load_denylist, scan_repository
from .units import GIB

PROG = "macops"


class UsageError(Exception):
    """A problem with how the command was invoked."""


# ---------------------------------------------------------------------------
# runner and platform
# ---------------------------------------------------------------------------


def _runner(args: argparse.Namespace) -> CommandRunner:
    fixture = getattr(args, "fixture", None)
    if fixture:
        try:
            return FixtureRunner(Path(fixture))
        except FileNotFoundError as exc:
            raise UsageError(str(exc)) from exc
    return SubprocessRunner()


def _platform(runner: CommandRunner) -> str:
    return getattr(runner, "platform", None) or sys.platform


# ---------------------------------------------------------------------------
# demo
# ---------------------------------------------------------------------------


def cmd_demo(args: argparse.Namespace) -> int:
    print(render_demo(), end="")
    return 0


# ---------------------------------------------------------------------------
# doctor
# ---------------------------------------------------------------------------


def cmd_doctor(args: argparse.Namespace) -> int:
    runner = _runner(args)
    report = run_doctor(runner, platform=_platform(runner), mount=args.mount)
    if args.json:
        print(report.to_json())
    else:
        color = sys.stdout.isatty() and not args.no_color
        print(report.render_text(color=color))
    if args.exit_zero:
        return 0
    return report.exit_code(strict=args.strict)


# ---------------------------------------------------------------------------
# governor
# ---------------------------------------------------------------------------


def _policy(args: argparse.Namespace) -> Policy:
    runner = _runner(args)
    if args.total_gb is not None and args.used_gb is not None:
        total_bytes = int(args.total_gb * GIB)
        used_bytes = int(args.used_gb * GIB)
    elif args.total_gb is None and args.used_gb is None:
        try:
            reading = read_memory(runner)
        except (RuntimeError, ValueError) as exc:
            raise UsageError(
                f"{exc}. Pass --total-gb and --used-gb, or --fixture DIR with recorded output"
            ) from exc
        total_bytes = reading.total_bytes
        used_bytes = reading.used_bytes
    else:
        raise UsageError("pass both --total-gb and --used-gb, or neither to read them live")

    return Policy(
        total_bytes=total_bytes,
        used_bytes=used_bytes,
        reserve_ratio=args.reserve,
        os_floor_bytes=int(args.os_floor_gb * GIB),
        keep_alive=args.keep_alive,
        tight_keep_alive=args.tight_keep_alive,
        parallel=args.parallel,
        flash_attention=not args.no_flash_attention,
    )


def _emit_plan(plan, args: argparse.Namespace) -> int:
    if args.json:
        print(json.dumps(plan.to_dict(), indent=2, sort_keys=False))
    else:
        print(plan.render_text())
        if args.env:
            print()
            print(plan.render_env())
    return plan.exit_code


def cmd_governor(args: argparse.Namespace) -> int:
    policy = _policy(args)

    if args.action == "plan":
        estimate = estimate_model(
            tag=args.model,
            params_b=args.params,
            quant=args.quant,
            context=args.ctx,
            layers=args.layers,
            kv_heads=args.kv_heads,
            head_dim=args.head_dim,
            kv_cache_type=args.kv_cache_type,
        )
        return _emit_plan(plan_model(estimate, policy), args)

    if args.action == "check":
        need_bytes = int(args.need_gb * GIB)
        return _emit_plan(plan_need(need_bytes, policy), args)

    raise UsageError(f"unknown governor action {args.action!r}")  # pragma: no cover


# ---------------------------------------------------------------------------
# launchd
# ---------------------------------------------------------------------------


def _load_spec(path: str) -> JobSpec:
    try:
        return JobSpec.from_file(path)
    except FileNotFoundError as exc:
        raise UsageError(f"job description not found: {path}") from exc
    except SpecError as exc:
        raise UsageError(str(exc)) from exc


def cmd_launchd(args: argparse.Namespace) -> int:
    if args.action == "example":
        print(json.dumps(example_spec(args.domain).to_dict(), indent=2))
        return 0

    spec = _load_spec(args.spec)
    if args.domain:
        spec = JobSpec.from_dict({**spec.to_dict(), "domain": args.domain})

    issues = validate(spec)
    errors = errors_only(issues)

    if args.action == "validate":
        if not issues:
            print(f"{spec.label}: valid ({spec.install_path})")
            return 0
        for issue in issues:
            print(f"{spec.label}: {issue}")
        return 2 if errors else 0

    if args.action == "render":
        if errors:
            for issue in errors:
                print(f"macops: {issue}", file=sys.stderr)
            print(f"macops: {len(errors)} error(s): nothing was rendered", file=sys.stderr)
            return 2

        rendered = spec.render()
        if args.out:
            target = Path(args.out)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(rendered, encoding="utf-8")
            print(f"wrote {target}")
        else:
            print(rendered, end="")

        for issue in issues:
            print(f"macops: {issue}", file=sys.stderr)
        print(f"macops: install path {spec.install_path}", file=sys.stderr)
        print(f"macops: load with: {spec.bootstrap_command()}", file=sys.stderr)
        return 0

    raise UsageError(f"unknown launchd action {args.action!r}")  # pragma: no cover


# ---------------------------------------------------------------------------
# sanitize
# ---------------------------------------------------------------------------


def _scan_denylist(path: str | None) -> tuple[str, ...]:
    if path is None:
        return ()
    try:
        return load_denylist(path)
    except OSError as exc:
        raise UsageError(f"cannot read denylist: {exc}") from exc


def _report_hook(result: HookResult, args: argparse.Namespace) -> int:
    if args.json:
        payload = {
            "tool": PROG,
            "version": __version__,
            "hook": {
                "path": str(result.path),
                "action": result.action,
                "backup": str(result.backup) if result.backup else None,
            },
        }
        print(json.dumps(payload, indent=2))
        return 0

    messages = {
        "installed": f"installed {result.path}",
        "updated": f"refreshed {result.path}",
        "unchanged": f"already installed: {result.path}",
    }
    print(messages.get(result.action, f"{result.action}: {result.path}"))
    if result.backup:
        print(f"macops: kept the previous hook as {result.backup}")
    print("macops: this hook runs `macops sanitize` before every push")
    return 0


def cmd_sanitize(args: argparse.Namespace) -> int:
    if args.install_hook:
        if args.staged:
            raise UsageError("--staged scans files; it cannot be combined with --install-hook")
        return _report_hook(install_hook(args.root, force=args.force), args)

    if args.force:
        raise UsageError("--force only applies with --install-hook")

    scan = scan_repository(
        args.root,
        denylist=_scan_denylist(args.denylist),
        staged=args.staged,
    )
    if args.json:
        print(scan.to_json(version=__version__))
    else:
        print(scan.render_text())
    return scan.exit_code()


# ---------------------------------------------------------------------------
# parser
# ---------------------------------------------------------------------------


def _add_fixture_option(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--fixture",
        metavar="DIR",
        help="replay recorded command output from DIR instead of probing this machine",
    )


def _add_memory_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--total-gb", type=float, help="installed unified memory in GiB")
    parser.add_argument("--used-gb", type=float, help="currently used memory in GiB")
    parser.add_argument(
        "--reserve",
        type=float,
        default=0.25,
        help="fraction of total memory kept away from models (default: 0.25)",
    )
    parser.add_argument(
        "--os-floor-gb",
        type=float,
        default=6.0,
        help="minimum reserve in GiB regardless of --reserve (default: 6)",
    )
    parser.add_argument(
        "--parallel", type=int, default=1, help="OLLAMA_NUM_PARALLEL to allow (default: 1)"
    )
    parser.add_argument(
        "--keep-alive", default="10m", help="OLLAMA_KEEP_ALIVE when the model fits (default: 10m)"
    )
    parser.add_argument(
        "--tight-keep-alive",
        default="1m",
        help="OLLAMA_KEEP_ALIVE when the fit is tight (default: 1m)",
    )
    parser.add_argument(
        "--no-flash-attention",
        action="store_true",
        help="emit OLLAMA_FLASH_ATTENTION=0",
    )
    _add_fixture_option(parser)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=PROG,
        description="Operate a headless Apple Silicon Mac: diagnostics, local LLM memory "
        "budgeting, launchd job generation, a pre-push secret scan and a synthetic demo.",
        epilog="Every command is read-only unless it writes a file you name with --out, "
        "or the pre-push hook you ask for with --install-hook.",
    )
    parser.add_argument("--version", action="version", version=f"{PROG} {__version__}")

    subparsers = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    demo = subparsers.add_parser(
        "demo",
        help="run a 30-second tour of every command on synthetic data",
        description="Replays bundled fixtures, a made-up 32 GiB machine and a sample tree built "
        "in a temporary directory. Nothing on this machine is probed and nothing is "
        "written outside that directory.",
    )
    demo.set_defaults(func=cmd_demo)

    doctor = subparsers.add_parser(
        "doctor",
        help="check power, firewall, remote access, memory pressure and disk headroom",
        description="Read-only diagnostics. Exit code 1 means at least one check failed.",
    )
    doctor.add_argument("--json", action="store_true", help="emit JSON instead of text")
    doctor.add_argument("--mount", default="/", help="volume to report disk headroom for")
    doctor.add_argument("--no-color", action="store_true", help="disable ANSI colours")
    doctor.add_argument(
        "--strict", action="store_true", help="treat warnings as failures for the exit code"
    )
    doctor.add_argument("--exit-zero", action="store_true", help="always exit 0 (report only)")
    _add_fixture_option(doctor)
    doctor.set_defaults(func=cmd_doctor)

    governor = subparsers.add_parser(
        "governor",
        help="budget local LLM memory and derive Ollama environment variables",
    )
    governor_sub = governor.add_subparsers(dest="action", required=True, metavar="ACTION")

    plan = governor_sub.add_parser("plan", help="plan one model against the memory budget")
    plan.add_argument("--model", required=True, help="model tag, e.g. qwen2.5:7b-instruct-q4_k_m")
    plan.add_argument(
        "--params",
        type=float,
        help="parameter count in billions (inferred from the tag if omitted)",
    )
    plan.add_argument("--quant", default="q4_k_m", help="quantisation label (default: q4_k_m)")
    plan.add_argument("--ctx", type=int, default=8192, help="context length in tokens")
    plan.add_argument("--layers", type=int, help="transformer layers, for the KV cache estimate")
    plan.add_argument("--kv-heads", type=int, help="key/value heads, for the KV cache estimate")
    plan.add_argument("--head-dim", type=int, help="attention head dimension")
    plan.add_argument(
        "--kv-cache-type", default="f16", choices=["f16", "q8_0"], help="KV cache element type"
    )
    plan.add_argument("--env", action="store_true", help="also print export lines")
    plan.add_argument("--json", action="store_true", help="emit JSON instead of text")
    _add_memory_options(plan)
    plan.set_defaults(func=cmd_governor)

    check = governor_sub.add_parser("check", help="test a memory requirement against the budget")
    check.add_argument("--need-gb", type=float, required=True, help="memory the workload needs")
    check.add_argument("--env", action="store_true", help="also print export lines")
    check.add_argument("--json", action="store_true", help="emit JSON instead of text")
    _add_memory_options(check)
    check.set_defaults(func=cmd_governor)

    launchd = subparsers.add_parser(
        "launchd", help="validate and render launchd job plists from a JSON description"
    )
    launchd_sub = launchd.add_subparsers(dest="action", required=True, metavar="ACTION")

    for name, help_text in (
        ("render", "validate a job description and print the plist"),
        ("validate", "report validation issues without rendering"),
    ):
        action = launchd_sub.add_parser(name, help=help_text)
        action.add_argument("spec", help="path to a job description (.json)")
        action.add_argument(
            "--domain", choices=["user", "system"], help="override the domain in the description"
        )
        if name == "render":
            action.add_argument("--out", help="write the plist to this file instead of stdout")
        action.set_defaults(func=cmd_launchd)

    example = launchd_sub.add_parser("example", help="print a complete example job description")
    example.add_argument("--domain", choices=["user", "system"], default="user")
    example.set_defaults(func=cmd_launchd)

    sanitize = subparsers.add_parser(
        "sanitize",
        help="scan a tree or the git index for secrets, private network details and PII",
        description="The same rules the CI public-safety job uses. Exit code 1 means findings "
        "exist, so the tree must not be published.",
    )
    sanitize.add_argument("--root", default=".", help="directory to scan (default: .)")
    sanitize.add_argument(
        "--staged", action="store_true", help="scan only the files staged for the next commit"
    )
    sanitize.add_argument("--json", action="store_true", help="emit JSON instead of text")
    sanitize.add_argument(
        "--denylist",
        metavar="FILE",
        help="file with extra literal terms to reject, one per line",
    )
    sanitize.add_argument(
        "--install-hook",
        action="store_true",
        help="install or verify the .git/hooks/pre-push hook instead of scanning",
    )
    sanitize.add_argument(
        "--force",
        action="store_true",
        help="with --install-hook, keep an existing hook as pre-push.pre-macops",
    )
    sanitize.set_defaults(func=cmd_sanitize)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except UsageError as exc:
        print(f"{PROG}: {exc}", file=sys.stderr)
        return 2
    except (ValueError, OSError) as exc:
        print(f"{PROG}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
