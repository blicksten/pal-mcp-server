# Model Capability Ranking

Auto mode needs a short, trustworthy list of models to suggest. The server
computes a capability rank for every model at runtime using a simple recipe:

1. Start with the human-supplied `intelligence_score` (1–20). This is the anchor.
   It is spread across the 0–100 scale at **4.8 points per tier**, so tier 20 lands
   on 96 and tier 1 on 4.
2. Collect a raw capability bonus, worth at most 13 points:
   - **Context window:** up to +5 (log-scale bonus when the model exceeds ~1K tokens).
   - **Output budget:** +2 for ≥65K tokens, +1 for ≥32K.
   - **Extended thinking:** +3 when the provider supports it.
   - **Function calling / JSON / images:** +1 each when available.
3. Rescale that raw bonus onto a band of **3 points** and add it. **Capability bonuses
   break ties inside a tier and can never lift a model out of one.**

   The band is 3 rather than 4 because of floor division. Tiers average 4.8 apart, but
   the gap between two *adjacent integer* bases is either 5 or 4 — tier 5 starts at 24
   and tier 6 at 28. A band of 4 would let tier 5 reach 28 and publish the same number
   as tier 6 at zero bonus. Three is strictly below the minimum gap of 4, so no score
   value is reachable from two different tiers.
4. Clamp to 0–100 so downstream callers can rely on the range.

In code this looks like:

```python
base = clamp(intelligence_score, 1, 20) * 24 // 5      # 4.8 per tier, integer math
raw_bonus = (
    min(5, max(0, log10(context_window) - 3))
    + (2 if max_output_tokens >= 65_000 else 1 if max_output_tokens >= 32_000 else 0)
    + (3 if supports_extended_thinking else 0)
    + (1 if supports_function_calling else 0)
    + (1 if supports_json_mode else 0)
    + (1 if supports_images else 0)
)
raw_bonus = clamp(raw_bonus, 0, 13)

effective_rank = clamp(base + raw_bonus * 3 // 13, 0, 100)
```

The rescale is deliberately coarse: raw 0–4 → +0, raw 5–8 → +1, raw 9–12 → +2, raw 13
→ +3. Only a ~100M-token context window reaches raw 13, so in practice the top band is
+2 and today's frontier models land on 98.

The bonuses are intentionally small—the human intelligence score does most
of the work so you can enforce organisational preferences easily.

### Why the tiers are spaced rather than multiplied by five

An earlier recipe used `intelligence_score * 5` and added the raw 13-point bonus
before clamping. That saturated the top of the scale: **every** model at tier 18 or
above with a full feature set landed on exactly 100, so the 20-vs-18 distinction this
rubric exists to express was erased at precisely the point where it matters most.

The consequence was not cosmetic. `ProviderBase.get_capabilities_by_rank` sorts by
rank and then falls through to the model name, so a wall of tied 100s was ordered
**alphabetically**: `gpt-5.2` (tier 18) was listed ahead of `gpt-5.6-sol` (tier 20)
because "5.2" sorts before "5.6", and the strongest configured model fell outside the
five-item `Top models` hint that auto mode shows callers. A caller reading that hint
would reasonably pick the weaker model, which is what happened in practice.

Two changes fixed it: the spacing above, and `intelligence_score` added to the sort
key ahead of the model name, so any remaining ties are resolved by human tier first.

The 0–100 clamp survives as a guard rail but is no longer reachable: tier 20 tops out at
99, and the current catalogue peaks at 98. That is preferable to a ceiling several models
pile onto — the invariants that matter are that no two tiers can share a value and that
nothing is pinned to the top.

Verified by enumeration rather than argument: all 20 tiers against all 14 raw-bonus
values, checking that adjacent tiers stay strictly separated, that no score is reachable
from two tiers, and that a higher tier always outranks a lower one at any bonus pairing.
The tightest gap is 1, at the 5→6, 10→11 and 15→16 boundaries — precisely where a band
of 4 collided.

> **Note on custom endpoints.** Earlier revisions of this document described a −1
> penalty for `ProviderType.CUSTOM`. No such penalty exists anywhere in the ranking
> code, and this document no longer claims one. If you want local models to sort
> behind hosted ones, lower their `intelligence_score` in the custom config — that is
> the supported lever.

## Picking an intelligence score

A straightforward rubric that mirrors typical provider tiers:

| Intelligence | Guidance                                                                                  |
|--------------|-------------------------------------------------------------------------------------------|
| 20    | Highest-capability frontier tier (for example GPT‑5.6 Sol, Claude Fable 5, Claude Opus 4.8) |
| 18–19 | Frontier/balanced reasoning tiers (for example GPT‑5.6 Terra, Claude Sonnet 5, current Gemini Pro) |
| 15–17 | Strong general or efficient frontier models (for example GPT‑5.6 Luna, O3 Pro, DeepSeek R1) |
| 12–14 | Balanced and fast assistants (for example Claude Haiku 4.5, Mistral Large)                 |
| 9–11  | Compact or cost-focused models (for example Gemini Flash, GPT-5 Mini)                      |
| 6–8   | Local or older efficiency-focused models (for example Llama 3 70B)                        |
| ≤5    | Experimental/lightweight models                                                           |

Record the reasoning for your scores so future updates stay consistent.

## How the rank is used

The ranked list is cached per provider and consumed by:
- Tool schemas (`model` parameter descriptions) when auto mode is active.
- The `listmodels` tool’s “top models” sections.
- Fallback messaging when a requested model is unavailable.

Because the rank is computed after restriction filters, only allowed models
appear in these summaries.

## Customising further

If you need a different weighting you can:
- Override `intelligence_score` in your provider or custom model config.
- Subclass `ModelCapabilities` and override `get_effective_capability_rank()`. Note the
  class: earlier revisions of this page said "subclass the provider", but the method
  lives on `ModelCapabilities`, so following that advice could not work.
- Override `ProviderBase.get_capabilities_by_rank()` in your provider to change the
  ordering without touching the arithmetic.

If you change the arithmetic, keep the ordering keys in step. Three call sites read the
tier and must agree: `get_effective_capability_rank`, `ProviderBase.get_capabilities_by_rank`,
and `BaseTool._collect_ranked_capabilities` — the last being the one that builds the
`Top models` hint. They share `ModelCapabilities.normalized_intelligence_score` for
exactly that reason.

Most teams find that adjusting `intelligence_score` alone is enough to keep
auto mode honest without revisiting code.
