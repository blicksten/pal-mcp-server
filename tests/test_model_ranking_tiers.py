"""Regression tests for capability-rank tier separation.

These lock down a real incident. `get_effective_capability_rank()` used to compute
`intelligence_score * 5`, add a raw capability bonus of up to 13, and clamp to 100.
Every model at tier 18 or above with a full feature set therefore landed on exactly
100 — six shipped models tied there — and the tie was broken by model NAME. That put
a tier-18 model above `gpt-5.6-sol` (tier 20) and pushed the strongest configured
model out of the five-item "Top models" hint in every tool schema. A caller read the
hint and picked the weaker model.

The arithmetic tests below enumerate the entire input domain rather than sampling it,
because the first attempted fix (a bonus band of 4) looked correct by argument and was
wrong at the tier 5/6, 10/11 and 15/16 boundaries, where floor division narrows the gap
between adjacent bases from 5 to 4.
"""

import pytest

from providers.shared.model_capabilities import ModelCapabilities
from providers.shared.provider_type import ProviderType

TIERS = range(1, 21)
MAX_RAW_BONUS = ModelCapabilities._MAX_RAW_CAPABILITY_BONUS


def caps_for(tier, *, context_window=200_000, max_output=8_000, full_features=False):
    """Build a capabilities object at a given tier with controllable bonuses."""

    return ModelCapabilities(
        provider=ProviderType.OPENAI,
        model_name=f"tier-{tier}-model",
        friendly_name=f"Tier {tier}",
        context_window=context_window,
        max_output_tokens=max_output,
        supports_extended_thinking=full_features,
        supports_function_calling=full_features,
        supports_json_mode=full_features,
        supports_images=full_features,
        intelligence_score=tier,
    )


def tier_bounds(tier):
    """Lowest and highest rank a tier can reach across every bonus combination."""

    lowest = caps_for(tier, context_window=1, max_output=0, full_features=False)
    highest = caps_for(tier, context_window=100_000_000, max_output=300_000, full_features=True)
    return lowest.get_effective_capability_rank(), highest.get_effective_capability_rank()


@pytest.mark.parametrize("tier", [t for t in TIERS if t < 20])
def test_adjacent_tiers_never_share_a_rank(tier):
    """A fully-loaded tier must still rank below a bare tier one step above it."""

    _, this_max = tier_bounds(tier)
    next_min, _ = tier_bounds(tier + 1)
    assert this_max < next_min, (
        f"tier {tier} reaches {this_max} while tier {tier + 1} starts at {next_min}: "
        "capability bonuses are lifting a model out of its intelligence tier"
    )


def test_no_rank_value_is_reachable_from_two_tiers():
    """A displayed rank must identify one tier unambiguously."""

    owner = {}
    for tier in TIERS:
        low, high = tier_bounds(tier)
        for value in range(low, high + 1):
            assert (
                owner.get(value, tier) == tier
            ), f"rank {value} is produced by both tier {owner[value]} and tier {tier}"
            owner[value] = tier


def test_higher_tier_always_outranks_lower_tier():
    """Checked across every pairing, not just neighbours."""

    bounds = {tier: tier_bounds(tier) for tier in TIERS}
    for low in TIERS:
        for high in TIERS:
            if high <= low:
                continue
            assert bounds[low][1] < bounds[high][0], f"tier {low} can outrank tier {high}"


def test_nothing_is_pinned_to_the_ceiling():
    """The saturation that caused the incident must not return."""

    top = caps_for(20, context_window=100_000_000, max_output=300_000, full_features=True)
    assert top.get_effective_capability_rank() < 100


def test_bonus_cannot_exceed_its_band():
    """The bonus band is the whole point: it must stay narrower than a tier step."""

    bare = caps_for(10, context_window=1, max_output=0, full_features=False)
    loaded = caps_for(10, context_window=100_000_000, max_output=300_000, full_features=True)
    spread = loaded.get_effective_capability_rank() - bare.get_effective_capability_rank()
    assert 0 < spread <= ModelCapabilities._CAPABILITY_BONUS_BAND


class TestNormalizedIntelligenceScore:
    """`None` means unscored; `0` is an explicit low value. They are not the same."""

    def test_none_falls_back_to_mid_scale(self):
        caps = caps_for(5)
        caps.intelligence_score = None
        assert caps.normalized_intelligence_score == 10

    def test_zero_clamps_to_the_bottom_not_the_middle(self):
        caps = caps_for(5)
        caps.intelligence_score = 0
        assert caps.normalized_intelligence_score == 1

    def test_above_domain_clamps_to_twenty(self):
        caps = caps_for(5)
        caps.intelligence_score = 99
        assert caps.normalized_intelligence_score == 20

    def test_in_domain_value_is_untouched(self):
        assert caps_for(17).normalized_intelligence_score == 17


def test_zero_scored_model_ranks_below_an_unscored_one():
    """The consequence of the None-vs-0 distinction, stated as behaviour."""

    zero = caps_for(5)
    zero.intelligence_score = 0
    unscored = caps_for(5)
    unscored.intelligence_score = None
    assert zero.get_effective_capability_rank() < unscored.get_effective_capability_rank()


def test_real_openai_catalogue_leads_with_the_top_tier():
    """Exercises the real provider sort, not a reimplementation of its key.

    This is the incident itself, expressed as an assertion: the tier-20 frontier model
    must lead the OpenAI list, and a lower-tier model must not precede `gpt-5.6-sol`.

    `gpt-5` is the adversarial choice now that the tier-18 model of the original
    incident has been removed from the catalogue: it sorts BEFORE `gpt-5.6-sol`
    alphabetically, so a name tie-break would put it first exactly as the
    incident did.
    """

    from providers.openai import OpenAIModelProvider

    provider = OpenAIModelProvider(api_key="test-key-not-used-for-capability-listing")
    ranked = provider.get_capabilities_by_rank()
    names = [name for name, _ in ranked]

    assert names[0] == "gpt-5.6-sol", f"expected gpt-5.6-sol first, got {names[0]}"
    assert names.index("gpt-5.6-sol") < names.index("gpt-5")

    for name, capabilities in ranked:
        assert capabilities.get_effective_capability_rank() < 100, f"{name} is pinned to the ceiling"


class _FlatRankCapabilities(ModelCapabilities):
    """A subclass that returns a constant rank, collapsing every tier onto one value.

    This is the documented extension point ("subclass ModelCapabilities and override
    get_effective_capability_rank"). It also recreates, on purpose, the cross-tier tie
    that the shipped formula now prevents — which is the only way to prove the tier
    tie-break in the sort keys actually fires rather than being decorative.
    """

    def get_effective_capability_rank(self) -> int:
        return 50


def _flat(name, tier):
    return _FlatRankCapabilities(
        provider=ProviderType.OPENAI,
        model_name=name,
        friendly_name=name,
        context_window=200_000,
        max_output_tokens=8_000,
        intelligence_score=tier,
    )


def test_tied_ranks_are_broken_by_tier_not_by_spelling():
    """collect_model_names drives list_models(), i.e. what `listmodels` prints."""

    # Names chosen adversarially: alphabetical order would put the weak model first.
    configs = {
        "aaa-weak-model": _flat("aaa-weak-model", 5),
        "zzz-strong-model": _flat("zzz-strong-model", 20),
    }

    names = ModelCapabilities.collect_model_names(configs, include_aliases=False)
    assert names == ["zzz-strong-model", "aaa-weak-model"], (
        "equal-rank models were ordered by name instead of intelligence tier — this is "
        "the exact defect that hid gpt-5.6-sol behind a lower-tier model"
    )


def test_real_openai_catalogue_is_ordered_by_rank_then_tier():
    """Guards the sort key itself, including the tier component added by the fix."""

    from providers.openai import OpenAIModelProvider

    provider = OpenAIModelProvider(api_key="test-key-not-used-for-capability-listing")
    ranked = provider.get_capabilities_by_rank()

    previous = None
    for name, capabilities in ranked:
        current = (
            capabilities.get_effective_capability_rank(),
            capabilities.normalized_intelligence_score,
        )
        if previous is not None:
            assert previous >= current, f"ordering breaks at {name}: {previous} then {current}"
        previous = current
