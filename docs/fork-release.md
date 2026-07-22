# Fork Release 9.9.0

This document describes release `9.9.0` relative to upstream `main` at
`7afc7c1`. It is safe for a public repository: it contains no credentials,
local paths, private workspace names, or deployment-specific policy.

## Scope and History

The branch was rebuilt as one focused nine-commit product line. Independent
Claude review findings were reproduced and closed before release:

1. `fix(workflows): harden provider execution and expert gates`
2. `fix(thinkdeep): include relevant files in expert prompts`
3. `feat(providers): add native Anthropic Claude support`
4. `fix(workflows): preserve stateless continuation state`
5. `fix(providers): complete integration and usage accounting`
6. `fix(audit): close expert gate and version regressions`
7. `docs: record independent review closure`
8. `fix(audit): close post-review status risks`
9. `build(release): make fork independently installable`

Unrelated editor/assistant state, local configuration, logs, transcripts, and
changes from other projects were excluded. Commit metadata uses a public GitHub
noreply identity. The release target is one clean `main`; obsolete fork feature
branches are not part of the release.

## Documentation Audit Scope

The publication pass inspected all repository-visible documentation and
configuration surfaces: root guides and policy files, every page under
`docs/` and `docs/tools/`, environment examples, Docker files, MCP/CLI
examples, provider manifests, GitHub templates/workflows, and cassette
maintenance guidance. Files were edited only where behavior, models, paths,
defaults, links, or security guidance had changed. Historical changelog entries
and correct provider-specific snapshots were reviewed but not rewritten.

## Reconciliation With the Previous Fork

The previous remote fork contained 20 commits. They were not copied one by one:
product behavior was consolidated into the focused commits above, while
workspace-specific and formatting-only history was removed. The final two
commits are post-rebuild review closure, not recovered historical WIP.

| Previous fork work | Disposition in this branch |
|--------------------|----------------------------|
| Move synchronous model calls off the asyncio event loop | Preserved and covered by workflow/simple-tool tests |
| Provider timeout cascade, shorter retry tails, and double-load guard | Preserved and documented under runtime reliability |
| `gate_mode` and structured `PASS/HALT/DISPUTE` response | Preserved; fields are documented in configuration and advanced usage |
| Raw-analysis parser and front-loaded verdict contract | Preserved, default-on, with a legacy opt-out switch |
| Fail closed on empty, malformed, timed-out, or missing expert analysis | Preserved and extended so incomplete analysis cannot produce `PASS` |
| Persist expert analysis and reset per-run expert state | Preserved with regression coverage |
| Emit `tokens_used` as a hollow-analysis integrity signal | Preserved and documented |
| Report only open defects, excluding resolved/disposition text | Preserved and documented |
| Per-request `expert_timeout_s` | Preserved, capped at 600 seconds, and documented |
| Fresh tool instances to prevent cross-session contamination | Preserved; continuation state is restored from thread memory |
| API-key rotation requires process/container restart | Preserved in README, Docker, and lifecycle guidance |
| Unavailable-model “did you mean” diagnostics | Preserved with tests |
| GPT-5.1 Codex Mini Responses API capability flag | Preserved as a compatibility catalogue entry |
| Recorded cassette removals | Preserved; optional recordings are documented as on-demand artifacts |
| Formatting-only CI fixups | Not retained as standalone history; the branch passes pinned hooks |
| Assistant workspace files and expanded lint configuration | Excluded because they are not PAL product code and carried unrelated workspace state |
| Fire-and-forget cost writer call and untracked writer module | Recovered, decoupled from a deployment-specific path, and completed through one shared model-call boundary covering all PAL tool call paths |

All intended PAL runtime changes from the earlier fork are therefore retained.
Non-product state and non-working dead code are deliberately not retained.

### Recovery Audit

Before declaring the rebuilt branch complete, the audit inspected the working
tree, every local/remote ref, the stash and its index/untracked parents, the
reflog, and all dangling commits, trees, and blobs.

- One meaningful untracked product file was recovered: the cost writer. Its
  original caller covered only simple tools and its default output path was
  deployment-specific, so the implementation was completed as an opt-in,
  provider-neutral PAL feature instead of copied unchanged.
- Five older workflow WIP snapshots and the reset timeout-gate commit are all
  represented in the consolidated workflow commits and regression tests.
- Dangling trees are pre-commit index snapshots immediately followed by their
  retained commits; the single standalone blob was an earlier provider-registry
  draft superseded by the current implementation.
- The obsolete stash was removed after reconciliation. Its earlier cost-writer
  draft is superseded by the provider-neutral implementation in this release;
  formatting-only changes and run-specific cassettes were deliberately discarded.
- Assistant workspace files, private agent memory, a scratch import script, and
  a duplicate hook configuration backup were confirmed non-product state and
  were not published.

## What This Branch Adds

### Native Anthropic support in the existing PAL server

- Adds the official Anthropic Python SDK and a first-party Messages API provider.
- Registers Anthropic in the shared provider registry; a second MCP server is
  neither created nor required.
- Adds `conf/anthropic_models.json`, aliases, capability metadata, model
  restrictions, manifest overrides, Docker wiring, and `listmodels` visibility.
- Supports `ANTHROPIC_API_KEY`, `ANTHROPIC_BASE_URL`,
  `ANTHROPIC_TIMEOUT_S`, `ANTHROPIC_MAX_OUTPUT_TOKENS`,
  `ANTHROPIC_ALLOWED_MODELS`, and `ANTHROPIC_MODELS_CONFIG_PATH`.
- Maps PAL thinking modes to Anthropic adaptive/extended thinking controls and
  omits incompatible temperature parameters.
- Treats Claude Fable 5 HTTP-200 refusals as explicit non-retryable provider
  errors instead of empty successful responses.

Why: OpenAI and Anthropic should be selectable by model name inside one PAL
process. Product model support must remain independent of any deployment's
account entitlements or internal policy.

### Current OpenAI and Anthropic catalogues

- Adds GPT-5.6 Sol, Terra, and Luna to the native OpenAI catalogue.
- Routes extended work to Sol, balanced work to Terra, and fast/high-volume
  work to Luna when those models are allowed.
- Adds Claude Fable 5 and routes Fable for extended reasoning, Sonnet for
  balanced work, and Haiku for fast work.
- Corrects OpenAI Responses API calls to use `max_output_tokens`.
- Keeps earlier GPT-5 and O-series entries as compatibility options.

Why: auto mode and documentation should recommend current native model families
while preserving pinned deployments and older allowlists.

### Workflow and expert-gate hardening

- Moves synchronous provider generation off the asyncio event loop.
- Bounds consensus and expert calls with documented deadlines and structured
  timeout results.
- Exposes `gate_mode`, per-call `expert_timeout_s`, and structured
  `gate_verdict`, `gate_findings`, `gate_summary`, and `tokens_used`.
- Makes expert-backed gates fail closed when required analysis is missing,
  malformed, timed out, or disputed.
- Strengthens parsing of fenced, noisy, nested, and partially malformed expert
  output while preserving raw analysis for auditability.
- Keeps only currently open defects in gate findings; resolved/disposition text
  does not remain an active blocker.
- Prevents mutable workflow state from leaking between independent MCP calls.
- Reconstructs continuation state from conversation memory on fresh tool
  instances and preserves stateless continuation semantics.
- Includes relevant file content in ThinkDeep expert prompts.

Why: a slow or malformed provider response must not become a false approval,
block the event loop indefinitely, or contaminate another client session.

### Runtime and transport reliability

- Prevents `server.py` from loading twice when launched as a script and later
  imported as a module.
- Creates a fresh tool instance per execution while retaining the registry for
  schemas and metadata.
- Reduces remote OpenAI-compatible retry tails so provider timeouts finish
  within workflow backstops; custom and local endpoints retain longer,
  configurable profiles.
- Improves unavailable-model diagnostics and provider routing behavior.
- Preserves response usage metadata and adds opt-in JSONL usage/cost events for
  simple tools, retries, consensus consultations, and workflow expert calls
  through a shared provider-neutral boundary.
- Retains the fork version marker and documents restart-based credential
  rotation for process-lifetime provider caches.
- Propagates native Anthropic configuration through both first-run setup
  scripts and treats untouched `.env.example` placeholders as unset rather
  than attempting authentication with template strings.
- Reports Anthropic and Azure provider state in the version diagnostic.
- Keeps clone logs under `./logs`, while installed/`uvx` launches use the
  writable `~/.pal/logs` directory; `PAL_LOG_DIR` provides an explicit
  operator override.

Why: process-global side effects, stale tool state, and retry chains longer than
the client deadline caused duplicate handlers, session contamination, and
apparently hung workflows.

### Versioned distribution

- Publishes a pure-Python `9.9.0` wheel as the primary end-user and MCP-launcher artifact.
- Pins `uvx` examples to the GitHub Release wheel, avoiding a repository clone or local PAL build.
- Retains the source distribution for developers and downstream packaging.
- Keeps Docker publication optional and manual; publishing a GitHub Release does not build or push an image.

Why: users and generic MCP gateways need one immutable executable package, while
container publication is a separate deployment choice.

### Simulator and regression coverage

- Uses the official long-lived MCP stdio client instead of one subprocess per
  request, preserving in-memory continuation state.
- Adds Windows virtual-environment discovery, prefers `.pal_venv`, and uses
  UTF-8 transport plus an isolated stderr buffer.
- Fixes mocks to reflect synchronous provider methods and removes un-awaited
  coroutine warnings.
- Extends semantic cassette matching to GPT-5 while retaining O3-specific
  reasoning fields.
- Adds regression coverage for Anthropic requests, routing, refusals, Responses
  API parameters, expert timeouts, fail-closed gates, parser variants, file
  embedding, workflow isolation, and simulator transport.

Why: tests must exercise the same persistent MCP lifecycle as real clients and
fail for semantic regressions rather than prompt-only differences.

## Independent Claude Review Closure

A separate Claude Code Opus 4.8 session reviewed the complete candidate
directly from the repository, without calling PAL. It made no edits or remote
publication. Its findings were independently reproduced and dispositioned:

| Finding | Disposition |
|---------|-------------|
| Expert timeout/error could still become `PASS` | **Confirmed and fixed.** The production sequence `handle_work_completion → _extract_gate_verdict` now carries a separate per-call incomplete marker for timeout, error, empty response and paused states. End-to-end tests cover the real sequence rather than injecting unreachable state. |
| Adaptive thinking request shape was unverified | **Refuted as a code defect.** Current Anthropic documentation specifies `thinking={"type":"adaptive"}` with `output_config={"effort":...}`; installed SDK 0.117.0 exposes both typed parameters and accepted effort levels. A credentialed live call remains an optional deployment smoke test, not an unresolved request-schema question. |
| Arbitrary model JSON `status` could cause false `DISPUTE` | **Confirmed and fixed.** Only PAL's explicit internal incomplete-status allowlist is treated as workflow control state. |
| Per-call `expert_timeout_s=0` differs from environment `0` | **Accepted contract.** The public request schema requires `ge=1`; zero/negative is reserved for the operator-wide environment switch that disables the deadline. Invalid raw arguments fall back safely. |
| JSONL append has no cross-process lock | **Accepted low risk.** Each event is one compact `os.write` on an `O_APPEND` descriptor and contains counters only. The supported gateway deployment owns one PAL process. Cross-process transactional logging is not promised by this opt-in telemetry sink. |
| Fork version displayed a false update notice | **Confirmed and fixed.** Numeric parsing now accepts a suffix after the patch component and has direct regression coverage. |

The authoritative Anthropic reference for effort/adaptive thinking is
[Effort](https://platform.claude.com/docs/en/build-with-claude/effort).

### Post-Fix Independent Validation

A second read-only Claude Code Opus 4.8 session reviewed commits `26b92b9`
and `a98eab8` directly from the clean repository. It returned **PASS**, found
no blocking regression, reran 70 targeted cases and the complete 1,005-case
suite, and confirmed that the worktree remained unchanged.

Its only LOW observation was a future-maintenance risk: a newly introduced
literal failure status could be omitted from the explicit fail-closed set.
That observation was closed before publication rather than deferred:

- a source-contract regression test now requires every literal status emitted
  by `_call_expert_analysis` to be either successful or registered fail-closed;
- complete model JSON carrying `raw_analysis` remains analysis content even if
  its `status` string collides with an internal timeout/error name;
- all expert incomplete markers are reset at the start of every workflow run.

The follow-up changed no provider, routing, credential, or publication logic.

## Security and Publication Hygiene

- Real credentials belong only in a gitignored `.env`, process environment,
  MCP client secret store, or CI secrets.
- Documentation and tests use placeholders only.
- External model review is data export: only the sanitized PAL diff may be
  sent, and only after explicit approval.
- Generated cassettes require manual inspection because prompts and responses
  can contain proprietary content even when authorization headers are scrubbed.
- The publication check scans the complete branch range, not only the working
  tree, for credentials, private keys, local paths, private identities, and
  unrelated project references.

## Verification Record

The complete post-review verification on 2026-07-22 produced:

- `985 passed, 32 skipped, 3 warnings` from 1,017 collected pytest cases,
  including six recovered cost-writer/model-call tests, seven new end-to-end
  incomplete-gate cases, five version-diagnostic cases, four post-review
  status-contract cases, and seven first-run/environment/log-path cases.
- Pinned quality checks matching `.pre-commit-config.yaml`: Black 25.1.0,
  Ruff 0.12.8, and isort 6.0.1 all passed without changes.
- Zero broken local Markdown links or anchors, JSON parse errors, unbalanced
  code fences, or `git diff --check` errors.
- A live MCP `listmodels` smoke test confirming Anthropic registration.
- Final `9.9.0` sdist and wheel builds contained 152 and 126 entries
  respectively, with no tests, assistant/GitHub state, duplicate configuration
  payloads, credential-like material, or local identity paths.
- Public GitHub Actions passed lint and the complete unit-test matrix on Python
  3.10, 3.11, and 3.12 with the same pinned quality-tool versions.
- The final wheel installed with all public dependencies into an empty Python
  3.10.19 environment. Its console entry point completed a real MCP
  `initialize`/`list_tools` handshake, exposed the expected 12 enabled tools,
  loaded the packaged Anthropic/OpenAI catalogues and aliases, and wrote logs
  only to the configured writable directory.
- Zero real credential, private-key, JWT, private-identity, local-workspace, or
  unrelated-project matches in the complete candidate history and worktree
  before the review-closure commits; the closure diff was separately scanned
  with zero secret-pattern matches. Deliberate fake-key sanitizer fixtures and
  generic path fixtures were reviewed separately.
- One worktree, one local branch, nine commits ahead of upstream after release
  closure, and one public GitHub noreply author/committer identity across the
  branch.

The skipped cases are optional provider/cassette/CLI/platform paths. The three
warnings are two Python 3.14 asyncio deprecations and one Google SDK runtime
deprecation, not test failures.

## Release Checklist

- [x] All local documentation links and anchors resolve.
- [x] Active docs contain no stale recommendations or obsolete setup commands.
- [x] Full pytest suite passes and skip/warning counts are explained.
- [x] Pinned Black, Ruff, and isort checks pass on all files.
- [x] Complete history and tracked content pass credential/identity leak audit.
- [x] Commit authorship and branch topology are rechecked.
- [x] An independent Claude Code Opus review was completed in a separate local
      session without PAL; its blocking finding was reproduced and fixed.
- [x] A second read-only Opus review returned PASS; its sole LOW maintenance
      observation was closed with regression coverage and defensive resets.
- [x] Wheel and source distributions contain only intentional files, use
      consistent `9.9.0` metadata, and install into a clean environment with
      the console entry point and packaged model catalogues available.
- [x] The final review-closure diff is reviewed manually.

## Deliberate Non-Changes

- No second PAL or provider-specific MCP server was added.
- No deployment-specific restriction on Claude Fable 5 was added.
- No credentials, gateway settings, or client-specific secrets are included.
- Historical changelog entries and provider compatibility snapshots remain
  historical rather than being rewritten as current recommendations.
