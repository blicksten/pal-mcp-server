# ChatGPT-plan models through the Codex CLI

PAL can use the models of a ChatGPT plan without an API key. It runs `codex exec` once per request with the
login of the Codex CLI. Adapted from [rpeck/pal-mcp-server](https://github.com/rpeck/pal-mcp-server) (Apache 2.0).

## Setup

1. Install the Codex CLI and run `codex login` with the ChatGPT account.
2. Set the environment of PAL:

| Variable | Value |
|----------|-------|
| `CHATGPT_ENABLED` | `true` switches the provider on. Default: off |
| `CHATGPT_CODEX_COMMAND` | Full path of the native `codex.exe`. On Windows the npm launcher `codex.cmd` is refused |
| `OPENAI_API_KEY` | Leave it empty. With a key, auto mode prefers the paid API |
| `CHATGPT_TIMEOUT_SECONDS` | Limit of one call. Default: 600 |
| `CHATGPT_MODELS_CONFIG_PATH` | Own model list instead of `conf/chatgpt_models.json` |

On Windows with npm, `codex.exe` is below
`%APPDATA%\npm\node_modules\@openai\codex\node_modules\@openai\codex-win32-x64\vendor\x86_64-pc-windows-msvc\bin`.

## Models

`chatgpt/astra`, `chatgpt/sol`, `chatgpt/terra` and `chatgpt/luna` point to the newest model of each tier.
`codex debug models` lists what the plan offers. To add a model, edit `conf/chatgpt_models.json`.

## What the model can do

It works as a plain text model. It sees the prompt and the files that the PAL tool embeds, and nothing else.

- The shell, image viewing, plugins and connectors are switched off, and the sandbox is read-only.
- The user's `config.toml` is not loaded, so its MCP servers are not available.
- Codex gets a short list of environment variables, no keys.
- A reply is refused when a tool ran or when the turn did not complete.
- At a timeout, or when PAL ends, Windows ends Codex and its child processes.

Do not replace these switches with an instruction in the prompt: text in reviewed code can override it.

## Limits

- Each call uses the Codex limits of the plan, with about 11,000 input tokens of overhead.
- Temperature and the output limit cannot be set and are ignored.
- The Codex command line is not a stable API. Tested with codex-cli 0.178.0.
- A call that PAL gives up on earlier runs on until its own limit.
