# Configuration Guide

This guide covers all configuration options for the PAL MCP Server. The server is configured through environment variables defined in your `.env` file.

## Quick Start Configuration

**Auto Mode (Recommended):** Set `DEFAULT_MODEL=auto` and let Claude intelligently select the best model for each task:

```env
# Basic configuration
DEFAULT_MODEL=auto
GEMINI_API_KEY=your-gemini-key
OPENAI_API_KEY=your-openai-key
ANTHROPIC_API_KEY=your-anthropic-key
```

## Complete Configuration Reference

### API Keys (At least one provider required)

Multiple native providers can be enabled in the same PAL process. For example,
OpenAI and Anthropic credentials may coexist and explicit model names route to
the matching provider. Avoid overlapping aliases across native, OpenRouter,
DIAL, and custom catalogues unless you intentionally control their priority.

**Option 1: Native APIs (Recommended for direct access)**
```env
# Google Gemini API
GEMINI_API_KEY=your_gemini_api_key_here
# Get from: https://makersuite.google.com/app/apikey

# OpenAI API  
OPENAI_API_KEY=your_openai_api_key_here
# Get from: https://platform.openai.com/api-keys

# Anthropic API
ANTHROPIC_API_KEY=your_anthropic_api_key_here
# Get from: https://console.anthropic.com/settings/keys

# X.AI GROK API
XAI_API_KEY=your_xai_api_key_here
# Get from: https://console.x.ai/
```

**Option 2: OpenRouter (Access multiple models through one API)**
```env
# OpenRouter for unified model access
OPENROUTER_API_KEY=your_openrouter_api_key_here
# Get from: https://openrouter.ai/
# If OpenRouter exposes the same aliases as a native provider, prefer explicit
# canonical model names or remove the overlapping credential/catalogue entry.
```

**Option 3: Custom API Endpoints (Local models)**
```env
# For Ollama, vLLM, LM Studio, etc.
CUSTOM_API_URL=http://localhost:11434/v1  # Ollama example
CUSTOM_API_KEY=                                      # Empty for Ollama
CUSTOM_MODEL_NAME=llama3.2                          # Default model
```

**Local Model Connection:**
- Use standard localhost URLs since the server runs natively
- Example: `http://localhost:11434/v1` for Ollama

### Model Configuration

**Default Model Selection:**
```env
# Options include 'auto', 'fable', 'opus', 'sonnet', 'haiku', 'gpt-5.6',
# 'sol', 'terra', 'luna', 'pro', 'flash', retained GPT-5/O-series aliases,
# and any configured provider-specific model name.
DEFAULT_MODEL=auto  # Claude picks best model for each task (recommended)
```

- **Available Models:** The canonical capability data for native providers lives in JSON manifests under `conf/`:
  - `conf/anthropic_models.json` - Anthropic Claude catalogue (`ANTHROPIC_MODELS_CONFIG_PATH`)
  - `conf/openai_models.json` – OpenAI catalogue (can be overridden with `OPENAI_MODELS_CONFIG_PATH`)
  - `conf/gemini_models.json` – Gemini catalogue (`GEMINI_MODELS_CONFIG_PATH`)
  - `conf/xai_models.json` – X.AI / GROK catalogue (`XAI_MODELS_CONFIG_PATH`)
  - `conf/openrouter_models.json` – OpenRouter catalogue (`OPENROUTER_MODELS_CONFIG_PATH`)
  - `conf/dial_models.json` – DIAL aggregation catalogue (`DIAL_MODELS_CONFIG_PATH`)
  - `conf/custom_models.json` – Custom/OpenAI-compatible endpoints (`CUSTOM_MODELS_CONFIG_PATH`)

  Each JSON file documents the allowed fields via its `_README` block and controls model aliases, capability limits, and feature flags (including `allow_code_generation`). Edit these files (or point the matching `*_MODELS_CONFIG_PATH` variable to your own copy) when you want to adjust context windows, enable JSON mode, enable structured code generation, or expose additional aliases without touching Python code.

  The shipped defaults cover:

  | Provider | Canonical Models | Notable Aliases |
  |----------|-----------------|-----------------|
  | Anthropic | `claude-fable-5`, `claude-opus-4-8`, `claude-sonnet-5`, `claude-sonnet-4-6`, `claude-haiku-4-5-20251001` | `fable`, `opus`, `sonnet`, `sonnet4.6`, `haiku` |
  | OpenAI | `gpt-5.6-sol`, `gpt-5.6-terra`, `gpt-5.6-luna`, plus retained GPT-5/O-series compatibility entries | `gpt-5.6`, `sol`, `terra`, `luna`, `gpt5.2`, `gpt5`, `mini`, `nano`, `o3mini`, `o3pro`, `o4mini` |
  | Gemini | `gemini-3-pro-preview`, `gemini-2.5-pro`, `gemini-2.5-flash`, `gemini-2.0-flash`, `gemini-2.0-flash-lite` | `pro`, `gemini-pro`, `gemini-pro-2.5`, `flash`, `flash-2.0`, `flashlite` |
  | X.AI | `grok-4`, `grok-4-1-fast-reasoning` | `grok`, `grok4`, `grok-4.1`, `grok-4.1-fast` |
  | OpenRouter | See `conf/openrouter_models.json` for the continually evolving catalogue | e.g., `opus`, `sonnet`, `flash`, `pro`, `mistral` |
  | Custom | User-managed entries such as `llama3.2` | Define your own aliases per entry |

  The current OpenAI family is GPT-5.6: `gpt-5.6-sol` is the frontier tier and the `gpt-5.6` alias points to it, `gpt-5.6-terra` balances capability and cost, and `gpt-5.6-luna` targets efficient high-volume work. All three expose 1.05M-token contexts, 128K maximum output, multimodal input, and Responses API reasoning. Older entries remain available for explicit compatibility and deployment allowlists.

  > **Tip:** Copy the JSON file you need, customise it, and point the corresponding `*_MODELS_CONFIG_PATH` environment variable to your version. This lets you enable or disable capabilities (JSON mode, function calling, temperature support, code generation) without editing Python.

### Code Generation Capability

**`allow_code_generation` Flag:**

The `allow_code_generation` capability enables models to generate complete, production-ready implementations in a structured format. When enabled, the `chat` tool will inject special instructions for substantial code generation tasks.

```json
{
  "model_name": "gpt-5",
  "allow_code_generation": true,
  ...
}
```

**When to Enable:**

- **Enable for**: Models suitable for complete implementation output, such as GPT-5.6 Sol or Claude Fable 5, when they add value beyond the primary CLI model
- **Purpose**: Get complete implementations from a more powerful reasoning model that your primary CLI can then review and apply
- **Use case**: Large-scale implementations, major refactoring, complete module creation

**Important Guidelines:**

1. Only enable for models significantly more capable than your primary CLI to ensure high-quality generated code
2. The capability triggers structured code output (`<GENERATED-CODE>` blocks) for substantial implementation requests
3. Minor code changes still use inline code blocks regardless of this setting
4. Generated code is saved to `pal_generated.code` in the user's working directory
5. Your CLI receives instructions to review and apply the generated code systematically

**Example Configuration:**

```json
// OpenAI models configuration (conf/openai_models.json)
{
  "models": [
    {
      "model_name": "gpt-5.6-sol",
      "allow_code_generation": true,
      "intelligence_score": 18,
      ...
    },
    {
      "model_name": "gpt-5.6-terra",
      "allow_code_generation": true,
      "intelligence_score": 19,
      ...
    }
  ]
}
```

**Typical Workflow:**
1. You ask your AI agent to implement a complex new feature using `chat` with a higher-reasoning model such as **gpt-5.6-sol**
2. GPT-5.6 Sol generates structured implementation and shares the complete implementation with PAL
3. PAL saves the code to `pal_generated.code` and asks AI agent to implement the plan
4. AI agent continues from the previous context, reads the file, applies the implementation

### Thinking Mode Configuration

**Default Thinking Mode for ThinkDeep:**
```env
# Applies to models supporting extended or adaptive thinking. Providers map
# these portable PAL modes to their native reasoning controls where possible.

DEFAULT_THINKING_MODE_THINKDEEP=high

# Available modes and token consumption:
#   minimal: 128 tokens   - Quick analysis, fastest response
#   low:     2,048 tokens - Light reasoning tasks  
#   medium:  8,192 tokens - Balanced reasoning
#   high:    16,384 tokens - Complex analysis (recommended for thinkdeep)
#   max:     32,768 tokens - Maximum reasoning depth
```

### Model Usage Restrictions

Control which models can be used from each provider for cost control, compliance, or standardization:

```env
# Format: Comma-separated list (case-insensitive, whitespace tolerant)
# Empty or unset = all models allowed (default)

# OpenAI model restrictions
OPENAI_ALLOWED_MODELS=gpt-5.6-sol,gpt-5.6-terra

# Anthropic model restrictions
ANTHROPIC_ALLOWED_MODELS=fable,opus,sonnet,haiku

# Gemini model restrictions  
GOOGLE_ALLOWED_MODELS=flash,pro

# X.AI GROK model restrictions
XAI_ALLOWED_MODELS=grok-4,grok-4.1-fast-reasoning

# OpenRouter model restrictions (affects models via custom provider)
OPENROUTER_ALLOWED_MODELS=opus,sonnet,mistral
```

**Supported Model Names:** The names/aliases listed in the JSON manifests above are the authoritative source. Keep in mind:

- Aliases are case-insensitive and defined per entry (for example, `mini` maps to `gpt-5-mini` by default, while `flash` maps to `gemini-2.5-flash`).
- When you override the manifest files you can add or remove aliases as needed; restriction policies (`*_ALLOWED_MODELS`) automatically pick up those changes.
- Models omitted from a manifest fall back to generic capability detection (where supported) and may have limited feature metadata.

**Example Configurations:**
```env
# Cost control - only cheap models
OPENAI_ALLOWED_MODELS=o4-mini
GOOGLE_ALLOWED_MODELS=flash

# High-performance setup
OPENAI_ALLOWED_MODELS=gpt-5.6-sol,gpt-5.6-terra
ANTHROPIC_ALLOWED_MODELS=fable,sonnet
GOOGLE_ALLOWED_MODELS=pro

# Single model standardization
OPENAI_ALLOWED_MODELS=o4-mini
GOOGLE_ALLOWED_MODELS=pro

# Balanced selection
GOOGLE_ALLOWED_MODELS=flash,pro
OPENAI_ALLOWED_MODELS=gpt-5.6-terra,gpt-5.6-luna
ANTHROPIC_ALLOWED_MODELS=sonnet,haiku
XAI_ALLOWED_MODELS=grok,grok-4.1-fast-reasoning
```

### Advanced Configuration

**Custom Model Configuration & Manifest Overrides:**
```env
# Override default location of built-in catalogues
OPENAI_MODELS_CONFIG_PATH=/path/to/openai_models.json
ANTHROPIC_MODELS_CONFIG_PATH=/path/to/anthropic_models.json
GEMINI_MODELS_CONFIG_PATH=/path/to/gemini_models.json
XAI_MODELS_CONFIG_PATH=/path/to/xai_models.json
OPENROUTER_MODELS_CONFIG_PATH=/path/to/openrouter_models.json
DIAL_MODELS_CONFIG_PATH=/path/to/dial_models.json
CUSTOM_MODELS_CONFIG_PATH=/path/to/custom_models.json
```

**Conversation Settings:**
```env
# How long inactive AI-to-AI conversation threads persist in memory (hours).
# Built-in default: 3. Threads are process-local and disappear on restart.
CONVERSATION_TIMEOUT_HOURS=3

# Maximum messages retained in a conversation. Built-in default: 50.
MAX_CONVERSATION_TURNS=50
```

**Provider and workflow timeouts:**
```env
# OpenAI-compatible HTTP timeout overrides. Defaults depend on endpoint:
# native OpenAI 30/180s, custom remote 45/900s, localhost 60/1800s.
CUSTOM_CONNECT_TIMEOUT=45
CUSTOM_READ_TIMEOUT=900
CUSTOM_WRITE_TIMEOUT=900
CUSTOM_POOL_TIMEOUT=900

# Per-model consensus deadline; default 240 seconds. 0 disables.
CONSENSUS_MODEL_TIMEOUT=240

# Direct workflow expert-analysis deadline; default 270 seconds. Explicit
# per-request expert_timeout_s values are capped at 600 seconds. 0 disables.
EXPERT_ANALYSIS_TIMEOUT=270

# Parse severity-tagged expert prose into structured gate findings.
# Enabled by default; set to 0 only for legacy compatibility.
CLAUDE_GATE_PARSE_RAW_ANALYSIS=1
```

**Workflow gate controls:**

- `gate_mode=true` adds `gate_verdict` (`PASS`, `HALT`, or
  `DISPUTE`), `gate_findings`, `gate_summary`, and `tokens_used` to a
  completed workflow response.
- `expert_timeout_s` overrides the expert deadline for one request and is
  capped at 600 seconds. It does not modify the process environment.
- `tokens_used=0` is an integrity signal that no usable expert result was
  produced; incomplete/time-out/error states return `DISPUTE`, never a clean
  `PASS`.
- Gate findings report currently open defects. Text describing a defect as
  fixed, resolved, or otherwise closed is not returned as an active blocker.
- Raw-analysis parsing is enabled by default. Set
  `CLAUDE_GATE_PARSE_RAW_ANALYSIS=0` only to reproduce legacy behavior.

**Logging Configuration:**
```env
# Logging level: DEBUG, INFO, WARNING, ERROR
LOG_LEVEL=DEBUG  # Default: shows detailed operational messages

# Optional location for rotating operational logs
PAL_LOG_DIR=/var/log/pal

# Optional JSONL export of provider-reported token usage. Disabled when unset.
PAL_COST_LOG_PATH=/var/log/pal/model-usage.jsonl
```

Clone-based launches default to `./logs`. Installed `uvx`/wheel launches use
`~/.pal/logs`, avoiding writes inside the installed package. Set `PAL_LOG_DIR`
to use an operator-managed location.

`PAL_COST_LOG_PATH` applies to every model call made by simple tools,
retries, consensus, and workflow expert analysis, independent of provider.
Each JSONL event includes model/provider, input/output/total tokens, duration,
tool name, and empty downstream-enrichment fields. PAL writes no prompt or
response content and leaves `estimated_cost_usd` at zero; the log consumer
must apply its own current pricing table. Use an absolute path outside the
repository and protect it as operational telemetry.

## Configuration Examples

### Development Setup
```env
# Development with multiple providers
DEFAULT_MODEL=auto
GEMINI_API_KEY=your-gemini-key
OPENAI_API_KEY=your-openai-key
ANTHROPIC_API_KEY=your-anthropic-key
GOOGLE_ALLOWED_MODELS=flash,pro
OPENAI_ALLOWED_MODELS=gpt-5.6-sol,gpt-5.6-terra
ANTHROPIC_ALLOWED_MODELS=fable,sonnet
XAI_API_KEY=your-xai-key
LOG_LEVEL=DEBUG
CONVERSATION_TIMEOUT_HOURS=1
```

### Production Setup
```env
# Production with cost controls
DEFAULT_MODEL=auto
GEMINI_API_KEY=your-gemini-key
OPENAI_API_KEY=your-openai-key
GOOGLE_ALLOWED_MODELS=flash
OPENAI_ALLOWED_MODELS=gpt-5.6-terra,gpt-5.6-luna
LOG_LEVEL=INFO
CONVERSATION_TIMEOUT_HOURS=3
```

### Local Development
```env
# Local models only
DEFAULT_MODEL=llama3.2
CUSTOM_API_URL=http://localhost:11434/v1
CUSTOM_API_KEY=
CUSTOM_MODEL_NAME=llama3.2
LOG_LEVEL=DEBUG
```

### OpenRouter Only
```env
# Single API for multiple models
DEFAULT_MODEL=auto
OPENROUTER_API_KEY=your-openrouter-key
OPENROUTER_ALLOWED_MODELS=opus,sonnet,gpt-4
LOG_LEVEL=INFO
```

## Important Notes

**Local Networking:**
- Use standard localhost URLs for local models
- The server runs as a native Python process

**API Key Priority:**
- Native APIs take priority over OpenRouter when both are configured
- One PAL process can register OpenAI and Anthropic together; the requested model determines routing
- Avoid configuring both native and OpenRouter for the same models

**Model Restrictions:**
- Apply to all usage including auto mode
- Empty/unset = all models allowed
- Invalid model names are warned about at startup

**Configuration Changes:**
- Restart the server with `./run-server.sh` after changing `.env`
- Configuration is loaded once at startup

## Related Documentation

- **[Advanced Usage Guide](advanced-usage.md)** - Advanced model usage patterns, thinking modes, and power user workflows
- **[Native Anthropic Provider](anthropic.md)** - Claude models, thinking modes, and credential-safe setup
- **[Context Revival Guide](context-revival.md)** - Conversation persistence and context revival across sessions
- **[AI-to-AI Collaboration Guide](ai-collaboration.md)** - Multi-model coordination and conversation threading
