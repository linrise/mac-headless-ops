"""Memory budgeting for local LLMs on Apple Silicon.

On Apple Silicon the GPU shares the same unified memory as the CPU, so an
oversized model does not merely swap: it pushes the whole machine - SSH,
schedulers, the window server - into compression and swap. The governor turns
that into arithmetic you can put in a script:

* estimate the resident size of a model (weights plus KV cache),
* compare it against the memory you are willing to hand out,
* derive conservative ``OLLAMA_*`` settings for that verdict.

The numbers are estimates, deliberately on the pessimistic side: GGUF weights
are approximated by bits-per-weight tables and 5% runtime overhead is added on
top, so a plan that says "fits" has some real margin.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum

from .units import GIB, human_bytes

#: Approximate bits per weight for common llama.cpp / GGUF quantisations,
#: including the per-block scales those formats store alongside the weights.
QUANT_BITS_PER_WEIGHT: dict[str, float] = {
    "f32": 32.0,
    "f16": 16.0,
    "bf16": 16.0,
    "q8_0": 8.5,
    "q6_k": 6.56,
    "q5_k_m": 5.69,
    "q4_k_m": 4.85,
    "q4_0": 4.5,
    "q3_k_m": 3.91,
    "q2_k": 3.35,
}

#: Runtime allocation slop on top of the raw weight size (metadata, scratch
#: buffers, graph allocator).
MODEL_OVERHEAD_RATIO = 0.05

#: Bytes per KV cache element: f16 by default, q8_0 halves it.
KV_BYTES_PER_ELEMENT = {"f16": 2, "q8_0": 1}

_TAG_PARAMS_RE = re.compile(r"(?<![0-9.])(\d+(?:\.\d+)?)\s*b(?![0-9a-z])", re.IGNORECASE)


class Verdict(str, Enum):
    """What the governor thinks of a model against the current budget."""

    ALLOW = "allow"
    TIGHT = "tight"
    WAIT = "wait"
    REJECT = "reject"

    @property
    def exit_code(self) -> int:
        return {"allow": 0, "tight": 0, "wait": 3, "reject": 4}[self.value]


def quant_bits(quant: str) -> float:
    """Bits per weight for a quantisation label, e.g. ``"q4_k_m"`` -> 4.85."""
    key = quant.strip().lower().replace("-", "_")
    if key.startswith("q") and "_" not in key and key not in QUANT_BITS_PER_WEIGHT:
        # tolerate "q4" as shorthand for q4_0
        key = f"{key}_0"
    try:
        return QUANT_BITS_PER_WEIGHT[key]
    except KeyError:
        known = ", ".join(sorted(QUANT_BITS_PER_WEIGHT))
        raise ValueError(f"unknown quantisation {quant!r}; known: {known}") from None


def guess_params_from_tag(tag: str) -> float | None:
    """Infer parameter count in billions from a model tag.

    ``"qwen2.5:7b-instruct-q4_k_m"`` -> ``7.0``; returns ``None`` when the tag
    carries no size token.
    """
    match = _TAG_PARAMS_RE.search(tag)
    if not match:
        return None
    return float(match.group(1))


@dataclass(frozen=True)
class ModelEstimate:
    """Estimated resident size of one model at a given context length."""

    tag: str
    params_b: float
    quant: str
    weight_bytes: int
    kv_bytes: int = 0
    context: int = 0
    kv_cache_type: str = "f16"

    @property
    def total_bytes(self) -> int:
        return self.weight_bytes + self.kv_bytes

    def to_dict(self) -> dict[str, object]:
        return {
            "tag": self.tag,
            "params_b": self.params_b,
            "quant": self.quant,
            "context": self.context,
            "kv_cache_type": self.kv_cache_type,
            "weight_bytes": self.weight_bytes,
            "kv_bytes": self.kv_bytes,
            "total_bytes": self.total_bytes,
        }


def estimate_weights(params_b: float, quant: str = "q4_k_m") -> int:
    """Bytes for the weights of a ``params_b`` billion parameter model."""
    if params_b <= 0:
        raise ValueError("params_b must be positive")
    raw = params_b * 1_000_000_000 * quant_bits(quant) / 8
    return int(raw * (1 + MODEL_OVERHEAD_RATIO))


def estimate_kv_cache(
    layers: int,
    kv_heads: int,
    head_dim: int,
    context: int,
    kv_cache_type: str = "f16",
) -> int:
    """Bytes for the KV cache: ``2 * layers * kv_heads * head_dim * ctx * size``.

    ``kv_heads`` is the number of key/value heads, which is smaller than the
    attention head count in every grouped-query model. For a full multi-head
    model they are equal.
    """
    if min(layers, kv_heads, head_dim, context) <= 0:
        raise ValueError("layers, kv_heads, head_dim and context must all be positive")
    try:
        element = KV_BYTES_PER_ELEMENT[kv_cache_type]
    except KeyError:
        known = ", ".join(sorted(KV_BYTES_PER_ELEMENT))
        raise ValueError(f"unknown kv cache type {kv_cache_type!r}; known: {known}") from None
    return 2 * layers * kv_heads * head_dim * context * element


def estimate_model(
    tag: str,
    params_b: float | None = None,
    quant: str = "q4_k_m",
    context: int = 8192,
    layers: int | None = None,
    kv_heads: int | None = None,
    head_dim: int | None = None,
    kv_cache_type: str = "f16",
) -> ModelEstimate:
    """Estimate one model, including the KV cache when its shape is known."""
    size = params_b if params_b is not None else guess_params_from_tag(tag)
    if size is None:
        raise ValueError(
            f"cannot infer the parameter count from tag {tag!r}; pass params_b explicitly"
        )
    weights = estimate_weights(size, quant)
    kv_bytes = 0
    if layers is not None and kv_heads is not None and head_dim is not None:
        kv_bytes = estimate_kv_cache(layers, kv_heads, head_dim, context, kv_cache_type)
    return ModelEstimate(
        tag=tag,
        params_b=float(size),
        quant=quant,
        weight_bytes=weights,
        kv_bytes=kv_bytes,
        context=context,
        kv_cache_type=kv_cache_type,
    )


@dataclass(frozen=True)
class Policy:
    """How much of the machine you are willing to dedicate to models."""

    total_bytes: int
    used_bytes: int = 0
    reserve_ratio: float = 0.25
    os_floor_bytes: int = 6 * GIB
    keep_alive: str = "10m"
    tight_keep_alive: str = "1m"
    parallel: int = 1
    flash_attention: bool = True

    def __post_init__(self) -> None:
        if self.total_bytes <= 0:
            raise ValueError("total_bytes must be positive")
        if self.used_bytes < 0:
            raise ValueError("used_bytes must not be negative")
        if self.used_bytes >= self.total_bytes:
            raise ValueError("used_bytes must be smaller than total_bytes")
        if not 0.0 <= self.reserve_ratio < 1.0:
            raise ValueError("reserve_ratio must be within [0, 1)")
        if self.parallel < 1:
            raise ValueError("parallel must be at least 1")

    @classmethod
    def from_gib(cls, total_gb: float, used_gb: float = 0.0, **kwargs: object) -> Policy:
        return cls(
            total_bytes=int(total_gb * GIB),
            used_bytes=int(used_gb * GIB),
            **kwargs,  # type: ignore[arg-type]
        )

    def headroom_bytes(self) -> int:
        """Memory kept away from models: the larger of the ratio and the floor."""
        return int(max(self.total_bytes * self.reserve_ratio, self.os_floor_bytes))

    def unallocated_bytes(self) -> int:
        return max(0, self.total_bytes - self.used_bytes)

    def available_bytes(self) -> int:
        """Memory that may be given to models without touching the reserve."""
        return max(0, self.unallocated_bytes() - self.headroom_bytes())


@dataclass(frozen=True)
class Plan:
    """A verdict plus the environment that implements it."""

    verdict: Verdict
    need_bytes: int
    available_bytes: int
    unallocated_bytes: int
    headroom_bytes: int
    reason: str
    env: dict[str, str] = field(default_factory=dict)
    notes: tuple[str, ...] = ()
    estimate: ModelEstimate | None = None
    policy: Policy | None = None

    @property
    def exit_code(self) -> int:
        return self.verdict.exit_code

    @property
    def spare_bytes(self) -> int:
        return max(0, self.available_bytes - self.need_bytes)

    def render_env(self) -> str:
        return "\n".join(f'export {key}="{value}"' for key, value in self.env.items())

    def render_text(self) -> str:
        lines: list[str] = []
        if self.estimate is not None:
            est = self.estimate
            lines.append(
                f"Model    {est.tag}  ({est.params_b:g}B params, {est.quant}, "
                f"context {est.context})"
            )
            lines.append(f"  weights     {human_bytes(est.weight_bytes):>10}")
            if est.kv_bytes:
                lines.append(f"  kv cache    {human_bytes(est.kv_bytes):>10}")
            else:
                lines.append(f"  kv cache    {'not included':>10}")
            lines.append(f"  need        {human_bytes(est.total_bytes):>10}")
        else:
            lines.append(f"Need     {human_bytes(self.need_bytes)}")

        if self.policy is not None:
            policy = self.policy
            lines.append("Memory")
            lines.append(f"  total       {human_bytes(policy.total_bytes):>10}")
            lines.append(f"  used        {human_bytes(policy.used_bytes):>10}")
            lines.append(
                f"  reserve     {human_bytes(self.headroom_bytes):>10}"
                f"  ({policy.reserve_ratio:.0%} of total, min {human_bytes(policy.os_floor_bytes)})"
            )
            lines.append(f"  available   {human_bytes(self.available_bytes):>10}")

        lines.append(f"Verdict  {self.verdict.value.upper()} - {self.reason}")
        if self.verdict in (Verdict.ALLOW, Verdict.TIGHT):
            lines.append(f"Spare    {human_bytes(self.spare_bytes)} left after loading")
        if self.notes:
            lines.append("Notes")
            lines.extend(f"  - {note}" for note in self.notes)
        return "\n".join(lines)

    def to_dict(self) -> dict[str, object]:
        payload: dict[str, object] = {
            "verdict": self.verdict.value,
            "exit_code": self.exit_code,
            "need_bytes": self.need_bytes,
            "available_bytes": self.available_bytes,
            "unallocated_bytes": self.unallocated_bytes,
            "headroom_bytes": self.headroom_bytes,
            "reason": self.reason,
            "env": dict(self.env),
            "notes": list(self.notes),
        }
        if self.estimate is not None:
            payload["model"] = self.estimate.to_dict()
        if self.policy is not None:
            payload["memory"] = {
                "total_bytes": self.policy.total_bytes,
                "used_bytes": self.policy.used_bytes,
                "reserve_ratio": self.policy.reserve_ratio,
                "os_floor_bytes": self.policy.os_floor_bytes,
            }
        return payload


def _build_env(verdict: Verdict, policy: Policy, available: int, need: int) -> dict[str, str]:
    if verdict in (Verdict.ALLOW, Verdict.TIGHT):
        slots = available // need if need > 0 else 1
        max_loaded = max(1, min(4, int(slots)))
    else:
        max_loaded = 1

    if verdict is Verdict.ALLOW:
        keep_alive = policy.keep_alive
        parallel = policy.parallel
        kv_type = "f16"
    elif verdict is Verdict.TIGHT:
        keep_alive = policy.tight_keep_alive
        parallel = 1
        kv_type = "q8_0"
    else:
        keep_alive = "0"
        parallel = 1
        kv_type = "q8_0"

    return {
        "OLLAMA_KEEP_ALIVE": keep_alive,
        "OLLAMA_MAX_LOADED_MODELS": str(max_loaded),
        "OLLAMA_NUM_PARALLEL": str(parallel),
        "OLLAMA_FLASH_ATTENTION": "1" if policy.flash_attention else "0",
        "OLLAMA_KV_CACHE_TYPE": kv_type,
    }


def plan_need(
    need_bytes: int,
    policy: Policy,
    estimate: ModelEstimate | None = None,
) -> Plan:
    """Compare a memory requirement against the policy."""
    if need_bytes <= 0:
        raise ValueError("need_bytes must be positive")

    available = policy.available_bytes()
    unallocated = policy.unallocated_bytes()
    headroom = policy.headroom_bytes()
    notes: list[str] = []

    if need_bytes <= available:
        if need_bytes > available * 0.9:
            verdict = Verdict.TIGHT
            reason = (
                "fits inside the headroom, but only "
                f"{human_bytes(available - need_bytes)} would remain free"
            )
        else:
            verdict = Verdict.ALLOW
            reason = f"fits inside the headroom with {human_bytes(available - need_bytes)} to spare"
    elif need_bytes <= unallocated:
        verdict = Verdict.WAIT
        reason = (
            f"needs {human_bytes(need_bytes - available)} more than the headroom allows; "
            "it only fits by eating into the reserve"
        )
    else:
        verdict = Verdict.REJECT
        reason = (
            f"does not fit in unallocated memory: {human_bytes(need_bytes - unallocated)} short"
        )

    if estimate is not None and estimate.kv_bytes == 0:
        notes.append(
            "KV cache is not included in this estimate; pass --layers, --kv-heads and "
            "--head-dim for the full resident size"
        )
    if verdict in (Verdict.WAIT, Verdict.REJECT):
        notes.append(
            "lower the quantisation (q4_k_m), shorten the context, or raise --reserve "
            "only after watching `vm_stat` under real load"
        )
    if verdict is Verdict.ALLOW:
        env = _build_env(verdict, policy, available, need_bytes)
        if env["OLLAMA_MAX_LOADED_MODELS"] != "1":
            notes.append(
                f"room for up to {env['OLLAMA_MAX_LOADED_MODELS']} copies of this model "
                "in memory at once"
            )
    if verdict is Verdict.TIGHT:
        notes.append("q8_0 KV cache and a short keep-alive are selected to keep the fit")
    if policy.flash_attention:
        notes.append("OLLAMA_FLASH_ATTENTION=1 requires a model that supports it")

    return Plan(
        verdict=verdict,
        need_bytes=need_bytes,
        available_bytes=available,
        unallocated_bytes=unallocated,
        headroom_bytes=headroom,
        reason=reason,
        env=_build_env(verdict, policy, available, need_bytes),
        notes=tuple(notes),
        estimate=estimate,
        policy=policy,
    )


def plan_model(estimate: ModelEstimate, policy: Policy) -> Plan:
    """Plan for a full model estimate (weights + KV cache)."""
    return plan_need(estimate.total_bytes, policy, estimate=estimate)


@dataclass(frozen=True)
class MemoryReading:
    """Currently observed memory, from ``vm_stat`` and ``sysctl``."""

    total_bytes: int
    available_bytes: int

    @property
    def used_bytes(self) -> int:
        return max(0, self.total_bytes - self.available_bytes)


def read_memory(runner) -> MemoryReading:  # noqa: ANN001 - CommandRunner protocol
    """Read total and available memory through a command runner.

    Raises :class:`RuntimeError` when the probes are unavailable, which is the
    normal case on Linux without fixtures.
    """
    from .parsers import parse_int_value, parse_vm_stat

    total = runner.run(["sysctl", "-n", "hw.memsize"])
    if not total.ok:
        raise RuntimeError("sysctl hw.memsize is unavailable; pass --total-gb explicitly")
    vm = runner.run(["vm_stat"])
    if not vm.ok:
        raise RuntimeError("vm_stat is unavailable; pass --used-gb explicitly")
    total_bytes = parse_int_value(total.stdout)
    reading = MemoryReading(
        total_bytes=total_bytes,
        available_bytes=min(parse_vm_stat(vm.stdout).available_bytes, total_bytes),
    )
    return reading
