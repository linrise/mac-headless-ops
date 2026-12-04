"""Governor arithmetic: estimates, budgets, verdicts and derived environment."""

from __future__ import annotations

import pytest

from mac_headless_ops.governor import (
    KV_BYTES_PER_ELEMENT,
    QUANT_BITS_PER_WEIGHT,
    ModelEstimate,
    Policy,
    Verdict,
    estimate_kv_cache,
    estimate_model,
    estimate_weights,
    guess_params_from_tag,
    plan_model,
    plan_need,
    quant_bits,
    read_memory,
)
from mac_headless_ops.runner import FixtureRunner
from mac_headless_ops.units import GIB

POLICY = Policy(total_bytes=32 * GIB, used_bytes=12 * GIB)


# ---------------------------------------------------------------------------
# estimates
# ---------------------------------------------------------------------------


def test_quant_bits_are_ordered_and_known():
    assert quant_bits("q4_k_m") == QUANT_BITS_PER_WEIGHT["q4_k_m"]
    assert quant_bits("Q4_K_M") == quant_bits("q4_k_m")
    assert quant_bits("q4") == quant_bits("q4_0")
    assert quant_bits("q8_0") > quant_bits("q4_k_m") > quant_bits("q3_k_m") > quant_bits("q2_k")
    with pytest.raises(ValueError, match="unknown quantisation"):
        quant_bits("q9_xl")


def test_weight_estimate_matches_hand_calculation():
    expected = int(7.0 * 1_000_000_000 * QUANT_BITS_PER_WEIGHT["q4_k_m"] / 8 * 1.05)
    assert estimate_weights(7.0, "q4_k_m") == expected
    assert estimate_weights(7.0, "f16") > estimate_weights(7.0, "q4_k_m")
    with pytest.raises(ValueError):
        estimate_weights(0)


def test_kv_cache_formula():
    # 2 (K and V) * layers * kv_heads * head_dim * ctx * bytes
    expected = 2 * 28 * 4 * 128 * 8192 * 2
    assert estimate_kv_cache(28, 4, 128, 8192) == expected == 469_762_048
    assert estimate_kv_cache(28, 4, 128, 8192, "q8_0") == expected // 2
    assert KV_BYTES_PER_ELEMENT["q8_0"] == 1
    with pytest.raises(ValueError):
        estimate_kv_cache(0, 4, 128, 8192)


def test_estimate_model_includes_kv_only_with_architecture():
    bare = estimate_model("qwen2.5:7b-instruct-q4_k_m")
    assert bare.kv_bytes == 0
    assert bare.total_bytes == bare.weight_bytes

    full = estimate_model(
        "qwen2.5:7b-instruct-q4_k_m", layers=28, kv_heads=4, head_dim=128, context=8192
    )
    assert full.kv_bytes == 469_762_048
    assert full.total_bytes == full.weight_bytes + full.kv_bytes


def test_estimate_model_requires_a_size():
    with pytest.raises(ValueError, match="parameter count"):
        estimate_model("some-embedding-model")


@pytest.mark.parametrize(
    ("tag", "expected"),
    [
        ("qwen2.5:7b-instruct-q4_k_m", 7.0),
        ("llama3.1:8b", 8.0),
        ("deepseek-r1:1.5b", 1.5),
        ("mistral-small:24b", 24.0),
        ("phi4:latest", None),
        ("nomic-embed-text", None),
    ],
)
def test_guess_params_from_tag(tag, expected):
    assert guess_params_from_tag(tag) == expected


# ---------------------------------------------------------------------------
# policy arithmetic
# ---------------------------------------------------------------------------


def test_policy_headroom_and_available():
    assert POLICY.headroom_bytes() == 8 * GIB
    assert POLICY.unallocated_bytes() == 20 * GIB
    assert POLICY.available_bytes() == 12 * GIB


def test_policy_os_floor_wins_on_small_machines():
    small = Policy(total_bytes=8 * GIB)
    assert small.headroom_bytes() == 6 * GIB
    assert small.available_bytes() == 2 * GIB


def test_policy_rejects_impossible_numbers():
    with pytest.raises(ValueError):
        Policy(total_bytes=0)
    with pytest.raises(ValueError):
        Policy(total_bytes=8 * GIB, used_bytes=8 * GIB)
    with pytest.raises(ValueError):
        Policy(total_bytes=8 * GIB, reserve_ratio=1.0)
    with pytest.raises(ValueError):
        Policy(total_bytes=8 * GIB, parallel=0)


def test_policy_from_gib():
    policy = Policy.from_gib(16, 4, reserve_ratio=0.5)
    assert policy.total_bytes == 16 * GIB
    assert policy.used_bytes == 4 * GIB
    assert policy.available_bytes() == 16 * GIB - 4 * GIB - 8 * GIB


# ---------------------------------------------------------------------------
# verdicts
# ---------------------------------------------------------------------------


def test_verdict_allow():
    plan = plan_need(5 * GIB, POLICY)
    assert plan.verdict is Verdict.ALLOW
    assert plan.exit_code == 0
    assert plan.spare_bytes == 7 * GIB


def test_verdict_tight_when_under_a_tenth_is_left():
    plan = plan_need(int(11.5 * GIB), POLICY)
    assert plan.verdict is Verdict.TIGHT
    assert plan.exit_code == 0
    assert "only" in plan.reason


def test_verdict_wait_when_only_the_reserve_could_absorb_it():
    plan = plan_need(14 * GIB, POLICY)
    assert plan.verdict is Verdict.WAIT
    assert plan.exit_code == 3
    assert plan.spare_bytes == 0


def test_verdict_reject_when_it_cannot_fit_at_all():
    plan = plan_need(25 * GIB, POLICY)
    assert plan.verdict is Verdict.REJECT
    assert plan.exit_code == 4
    assert "does not fit" in plan.reason


def test_plan_model_uses_weights_plus_kv():
    estimate = estimate_model(
        "qwen2.5:7b-instruct-q4_k_m", layers=28, kv_heads=4, head_dim=128, context=8192
    )
    plan = plan_model(estimate, POLICY)
    assert plan.need_bytes == estimate.total_bytes
    assert plan.verdict is Verdict.ALLOW
    assert plan.estimate is estimate


def test_plan_without_kv_is_flagged_in_notes():
    estimate = estimate_model("qwen2.5:7b-instruct-q4_k_m")
    plan = plan_model(estimate, POLICY)
    assert any("KV cache is not included" in note for note in plan.notes)


def test_plan_need_rejects_non_positive():
    with pytest.raises(ValueError):
        plan_need(0, POLICY)


# ---------------------------------------------------------------------------
# derived environment
# ---------------------------------------------------------------------------


def test_env_for_allow_keeps_models_warm():
    plan = plan_need(5 * GIB, POLICY)
    assert plan.env["OLLAMA_KEEP_ALIVE"] == "10m"
    assert plan.env["OLLAMA_MAX_LOADED_MODELS"] == "2"  # 12 GiB // 5 GiB
    assert plan.env["OLLAMA_KV_CACHE_TYPE"] == "f16"
    assert plan.env["OLLAMA_FLASH_ATTENTION"] == "1"
    assert plan.env["OLLAMA_NUM_PARALLEL"] == "1"


def test_env_for_tight_sheds_memory():
    plan = plan_need(int(11.5 * GIB), POLICY)
    assert plan.env["OLLAMA_KEEP_ALIVE"] == "1m"
    assert plan.env["OLLAMA_KV_CACHE_TYPE"] == "q8_0"
    assert plan.env["OLLAMA_MAX_LOADED_MODELS"] == "1"


def test_env_for_wait_unloads_immediately():
    plan = plan_need(14 * GIB, POLICY)
    assert plan.env["OLLAMA_KEEP_ALIVE"] == "0"
    assert plan.env["OLLAMA_MAX_LOADED_MODELS"] == "1"


def test_env_respects_policy_parallel_and_flash_attention():
    policy = Policy(total_bytes=64 * GIB, used_bytes=8 * GIB, parallel=4, flash_attention=False)
    plan = plan_need(6 * GIB, policy)
    assert plan.env["OLLAMA_NUM_PARALLEL"] == "4"
    assert plan.env["OLLAMA_FLASH_ATTENTION"] == "0"


def test_render_env_and_text_are_readable():
    plan = plan_need(5 * GIB, POLICY)
    env_text = plan.render_env()
    assert env_text.splitlines()[0] == 'export OLLAMA_KEEP_ALIVE="10m"'
    text = plan.render_text()
    assert "Verdict  ALLOW" in text
    assert "available" in text


def test_plan_to_dict_round_trips_numbers():
    estimate = estimate_model("qwen2.5:7b-instruct-q4_k_m", layers=28, kv_heads=4, head_dim=128)
    payload = plan_model(estimate, POLICY).to_dict()
    assert payload["verdict"] == "allow"
    assert payload["model"]["kv_bytes"] == 469_762_048
    assert payload["memory"]["reserve_ratio"] == 0.25


# ---------------------------------------------------------------------------
# live reading
# ---------------------------------------------------------------------------


def test_read_memory_from_recorded_output(fixtures_dir):
    reading = read_memory(FixtureRunner(fixtures_dir))
    assert reading.total_bytes == 34359738368
    assert reading.used_bytes == reading.total_bytes - reading.available_bytes
    assert 19 * GIB < reading.available_bytes < 20 * GIB


def test_read_memory_without_probes_explains_itself(empty_runner):
    with pytest.raises(RuntimeError, match="total-gb"):
        read_memory(empty_runner)


def test_model_estimate_to_dict_is_complete():
    estimate = ModelEstimate("tag:1b", 1.0, "q4_k_m", weight_bytes=600_000_000, kv_bytes=10)
    payload = estimate.to_dict()
    assert payload["total_bytes"] == 600_000_010
    assert payload["tag"] == "tag:1b"
