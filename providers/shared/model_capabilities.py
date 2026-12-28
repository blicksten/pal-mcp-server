"""Dataclass describing the feature set of a model exposed by a provider."""

import math
from dataclasses import dataclass, field
from typing import Optional

from .provider_type import ProviderType
from .temperature import RangeTemperatureConstraint, TemperatureConstraint

__all__ = ["ModelCapabilities", "capability_tier"]


def capability_tier(capabilities) -> int:
    """Read an intelligence tier from a capabilities-like object, tolerantly.

    The ranked listings are not always handed a real :class:`ModelCapabilities`. The
    OpenRouter provider resolves its own registry config objects, and tests stub minimal
    doubles that implement only ``get_effective_capability_rank``. Those callers worked
    while the sort keys touched nothing but the rank and the model name; reading a new
    attribute directly broke them, because a ``Mock`` returns another ``Mock`` and
    negating it raises ``TypeError`` inside the sort.

    So the tier is read through ``getattr`` and accepted only when it is a real int.
    Anything else sorts as 0, which keeps duck-typed callers working and leaves the
    rank as the deciding key for them — exactly the behaviour they had before.

    ``bool`` is excluded deliberately: it is a subclass of ``int``, and a stub returning
    ``True`` should not be read as tier 1.
    """

    value = getattr(capabilities, "normalized_intelligence_score", None)
    if isinstance(value, bool) or not isinstance(value, int):
        return 0
    return value


@dataclass
class ModelCapabilities:
    """Static description of what a model can do within a provider.

    Role
        Acts as the canonical record for everything the server needs to know
        about a model—its provider, token limits, feature switches, aliases,
        and temperature rules. Providers populate these objects so tools and
        higher-level services can rely on a consistent schema.

    Typical usage
        * Provider subclasses declare `MODEL_CAPABILITIES` maps containing these
          objects (for example ``OpenAIModelProvider``)
        * Helper utilities (e.g. restriction validation, alias expansion) read
          these objects to build model lists for tooling and policy enforcement
        * Tool selection logic inspects attributes such as
          ``supports_extended_thinking`` or ``context_window`` to choose an
          appropriate model for a task.
        * The ``allow_code_generation`` flag enables structured code generation
          in the chat tool for models more capable than the primary CLI.
    """

    provider: ProviderType
    model_name: str
    friendly_name: str
    intelligence_score: int = 10  # Human-curated 1–20 score reflecting general capability
    description: str = ""
    aliases: list[str] = field(default_factory=list)

    # Capacity limits / resource budgets
    context_window: int = 0
    max_output_tokens: int = 0
    max_thinking_tokens: int = 0

    # Capability flags
    supports_extended_thinking: bool = False
    supports_system_prompts: bool = True
    supports_streaming: bool = True
    supports_function_calling: bool = False
    supports_images: bool = False
    supports_json_mode: bool = False
    supports_temperature: bool = True
    use_openai_response_api: bool = False
    default_reasoning_effort: Optional[str] = None
    effort_levels: Optional[list[str]] = None  # Efforts the Codex CLI accepts for the model, least to most
    allow_code_generation: bool = (
        False  # Enables structured code generation in chat tool for substantial implementations
    )

    # Additional attributes
    max_image_size_mb: float = 0.0
    temperature_constraint: TemperatureConstraint = field(
        default_factory=lambda: RangeTemperatureConstraint(0.0, 2.0, 0.3)
    )

    def get_effective_temperature(self, requested_temperature: float) -> Optional[float]:
        """Return the temperature that should be sent to the provider.

        Models that do not support temperature return ``None`` so that callers
        can omit the parameter entirely.  For supported models, the configured
        constraint clamps the requested value into a provider-safe range.
        """

        if not self.supports_temperature:
            return None

        return self.temperature_constraint.get_corrected_value(requested_temperature)

    # Capability bonuses are a tie-breaker WITHIN an intelligence tier, never a way
    # to climb out of one. The widest possible raw bonus is 13 (5 context + 2 output
    # + 3 thinking + 1 function calling + 1 JSON + 1 images); it is rescaled onto a
    # band of 3.
    #
    # The band is 3 rather than 4 for an exact reason. Tiers are spaced 4.8 apart, but
    # floor division makes the gap between two *adjacent* integer bases either 5 or 4 —
    # e.g. tier 5 starts at 24 and tier 6 at 28, a gap of 4. With a band of 4, tier 5
    # at full bonus reaches 28 and collides with tier 6 at zero bonus. That is never an
    # inversion, but it does publish two equal numbers for models a whole tier apart.
    # A band of 3 is strictly smaller than the minimum gap of 4, so no two tiers can
    # share a value at all.
    #
    # This spacing replaces an earlier `intelligence * 5` baseline that added the raw
    # 13-point bonus and then clamped to 100. That clamp silently saturated the top
    # of the scale: every model scoring 18 or above with a full feature set landed on
    # exactly 100, which erased the 20-vs-18 distinction the rubric in
    # docs/model_ranking.md exists to express. Because the sort in
    # ProviderBase.get_capabilities_by_rank falls through to the model name on equal
    # rank, the surviving order was alphabetical — so an older model (intelligence 18)
    # outranked `gpt-5.6-sol` (intelligence 20) purely because its name sorts
    # first, and the strongest available model was pushed out of the five-item
    # "Top models" hint that auto mode shows callers.
    _MAX_RAW_CAPABILITY_BONUS = 13
    _CAPABILITY_BONUS_BAND = 3
    # 4.8 per tier, expressed as integer arithmetic (x * 24 // 5) to avoid float
    # rounding drift: tier 20 → 96, so the practical maximum is 96 + 3 = 99. The
    # documented 0–100 clamp stays as a guard rail; it is simply no longer reachable,
    # which is preferable to a ceiling that several models pile onto.
    _TIER_NUMERATOR = 24
    _TIER_DENOMINATOR = 5

    @property
    def normalized_intelligence_score(self) -> int:
        """The intelligence tier, clamped to the documented 1–20 domain.

        `None` means "nobody scored this model" and falls back to the mid-scale default
        of 10. A configured `0` is NOT the same statement: it is an explicit, below-domain
        value, and it clamps to 1.

        An earlier `self.intelligence_score if self.intelligence_score else 10` conflated
        the two, so a model deliberately scored 0 was silently promoted to the middle of
        the scale — a jump from rank 4 to rank 48 caused by a config value whose whole
        purpose was to bury it.

        Exposed as a property because three call sites need to agree on it: this class's
        own rank computation, `ProviderBase.get_capabilities_by_rank`, and
        `BaseTool._collect_ranked_capabilities`. When those three disagreed, the
        auto-mode "Top models" hint disagreed with the provider's own ordering.
        """

        score = 10 if self.intelligence_score is None else self.intelligence_score
        return max(1, min(20, score))

    def get_effective_capability_rank(self) -> int:
        """Calculate the runtime capability rank from intelligence + capabilities."""

        # Human signal drives the baseline (1–20 → 4–96 before bonuses)
        score = self.normalized_intelligence_score * self._TIER_NUMERATOR // self._TIER_DENOMINATOR

        # Context window bonus with gentle diminishing returns
        raw_bonus = 0
        ctx = max(self.context_window, 0)
        if ctx > 0:
            raw_bonus += int(min(5, max(0.0, math.log10(ctx) - 3)))

        # Output token capacity adds a small bonus
        if self.max_output_tokens >= 65_000:
            raw_bonus += 2
        elif self.max_output_tokens >= 32_000:
            raw_bonus += 1

        # Feature-level boosts
        if self.supports_extended_thinking:
            raw_bonus += 3
        if self.supports_function_calling:
            raw_bonus += 1
        if self.supports_json_mode:
            raw_bonus += 1
        if self.supports_images:
            raw_bonus += 1

        raw_bonus = max(0, min(self._MAX_RAW_CAPABILITY_BONUS, raw_bonus))
        score += raw_bonus * self._CAPABILITY_BONUS_BAND // self._MAX_RAW_CAPABILITY_BONUS

        return max(0, min(100, score))

    @staticmethod
    def collect_aliases(model_configs: dict[str, "ModelCapabilities"]) -> dict[str, list[str]]:
        """Build a mapping of model name to aliases from capability configs."""

        return {
            base_model: capabilities.aliases
            for base_model, capabilities in model_configs.items()
            if capabilities.aliases
        }

    @staticmethod
    def collect_model_names(
        model_configs: dict[str, "ModelCapabilities"],
        *,
        include_aliases: bool = True,
        lowercase: bool = False,
        unique: bool = False,
    ) -> list[str]:
        """Build an ordered list of model names and aliases.

        Args:
            model_configs: Mapping of canonical model names to capabilities.
            include_aliases: When True, include aliases for each model.
            lowercase: When True, normalize names to lowercase.
            unique: When True, ensure each returned name appears once (after formatting).

        Returns:
            Ordered list of model names (and optionally aliases) formatted per options.
        """

        formatted_names: list[str] = []
        seen: set[str] | None = set() if unique else None

        def append_name(name: str) -> None:
            formatted = name.lower() if lowercase else name

            if seen is not None:
                if formatted in seen:
                    return
                seen.add(formatted)

            formatted_names.append(formatted)

        # Rank descending, then intelligence tier, then name for deterministic ordering.
        # This is the fourth site that has to agree on the tie-break; the others are
        # get_effective_capability_rank, ProviderBase.get_capabilities_by_rank and
        # BaseTool._collect_ranked_capabilities. This one drives list_models(), i.e. the
        # order the `listmodels` tool prints, so leaving it on rank-then-name would have
        # kept publishing a lower tier above a higher one wherever ranks tie.
        sorted_items = sorted(
            model_configs.items(),
            key=lambda item: (
                -item[1].get_effective_capability_rank(),
                -capability_tier(item[1]),
                item[0],
            ),
        )

        for base_model, capabilities in sorted_items:
            append_name(base_model)

            if include_aliases and capabilities.aliases:
                for alias in capabilities.aliases:
                    append_name(alias)

        return formatted_names
