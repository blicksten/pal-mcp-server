# Native Anthropic Provider

PAL can call the Anthropic Messages API directly through the official Python
SDK. The native provider is activated when `ANTHROPIC_API_KEY` is available.

## One PAL Server, Multiple Providers

A separate MCP server is not required for each provider. One PAL process can
register OpenAI, Anthropic, Gemini, and other configured providers at the same
time:

```env
OPENAI_API_KEY=your-openai-key
ANTHROPIC_API_KEY=your-anthropic-key
DEFAULT_MODEL=auto
```

Provider selection follows the requested model name. For example, `gpt-5.6`
routes to OpenAI, while `fable` or `sonnet` routes to Anthropic. PAL does not infer the
provider from the calling client, so integrations that require deterministic
routing should pass an explicit model or use provider-specific aliases.

## Supported Models

The bundled catalogue is stored in `conf/anthropic_models.json`. It currently
defines:

| Model | Common aliases | Context | Thinking |
|-------|----------------|---------|----------|
| `claude-fable-5` | `fable`, `fable5` | 1M | adaptive, always on |
| `claude-opus-4-8` | `opus`, `claude-opus` | 1M | adaptive |
| `claude-sonnet-5` | `sonnet`, `sonnet5` | 1M | adaptive |
| `claude-sonnet-4-6` | `sonnet4.6` | 1M | adaptive |
| `claude-haiku-4-5-20251001` | `haiku`, `haiku4.5` | 200K | extended |

The catalogue was reviewed against Anthropic's
[official model overview](https://platform.claude.com/docs/en/about-claude/models/overview)
on 2026-07-21. Account availability remains provider-controlled, so
`listmodels` plus a short request is the deployment-level source of truth.

Override the bundled catalogue with `ANTHROPIC_MODELS_CONFIG_PATH` when a
deployment needs a different model allowlist or updated capability metadata.

## Configuration

```env
# Required
ANTHROPIC_API_KEY=your-anthropic-key

# Optional
ANTHROPIC_ALLOWED_MODELS=fable,opus,sonnet,haiku
ANTHROPIC_BASE_URL=
ANTHROPIC_TIMEOUT_S=600
ANTHROPIC_MAX_OUTPUT_TOKENS=32768
ANTHROPIC_MODELS_CONFIG_PATH=/absolute/path/to/anthropic_models.json
```

`ANTHROPIC_ALLOWED_MODELS` accepts canonical names and aliases. Empty or unset
means that every model in the active Anthropic catalogue is available.

Adaptive-thinking models omit temperature and translate PAL thinking modes to
Anthropic effort levels. Models using budget-based extended thinking keep the
thinking budget below the request output-token limit.

Claude Fable 5 can return `stop_reason: "refusal"` with HTTP 200 and an empty
content list. PAL treats that response as an explicit, non-retryable provider
error rather than an empty successful answer. Deployments that want automatic
fallback should choose and configure that policy outside the shared catalogue.
See Anthropic's
[refusal and fallback guidance](https://platform.claude.com/docs/en/build-with-claude/refusals-and-fallback).

## Verify the Provider

Restart PAL after adding or rotating credentials, then call `listmodels`.
Anthropic should be reported as configured and the Claude models should appear.
A successful model listing proves configuration and registration; a short
`chat` call is still required to verify account access, workspace limits, and
the selected model entitlement.

## Credential Safety

- Keep real keys only in a gitignored `.env`, process environment, MCP client
  secret store, or CI secret.
- Never put a real key in `.env.example`, documentation, test fixtures, command
  transcripts, screenshots, or a pull request description.
- Before publishing a branch, inspect the exact commit range and scan tracked
  content. Do not publish local `.claude` state, logs, gateway configuration, or
  unrelated workspace files.
- Rotate the key immediately if it ever appears in Git history or a public
  artifact. Removing it from the latest commit is not sufficient.

## Troubleshooting

- `Not configured`: confirm `ANTHROPIC_API_KEY` is visible to the PAL process
  and restart the server.
- `invalid_api_key`: verify that an API key was supplied, not a Claude
  subscription OAuth token.
- `usage limits`: raise the Anthropic workspace limit or wait for its reset.
- Model unavailable: run `listmodels`, check `ANTHROPIC_ALLOWED_MODELS`, and
  confirm the model ID in `conf/anthropic_models.json`.
