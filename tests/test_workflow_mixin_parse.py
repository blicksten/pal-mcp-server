"""Regression tests for the caller-side ``raw_analysis`` gate parser.

The Bug B failure mode: PAL's ``_extract_gate_verdict`` reads only
``consolidated_findings.issues_found``. When expert analysis runs but the
findings stay in ``expert_analysis.raw_analysis`` (a prose-with-severity-
bullets text field), the gate reports PASS / 0-findings even when the
expert identified CRITICALs. The self-incriminating comment at
``tools/workflow/workflow_mixin.py:1195-1197`` documented the gap before
this fix.

The parser is enabled by default and can be disabled with
``CLAUDE_GATE_PARSE_RAW_ANALYSIS=0``. A defensive alarm
logs a warning + suffixes the gate summary when the parser returns
0 findings on text that nevertheless contains "critical" or "high"
(format-drift safety net).

These tests exercise both the parser primitive and the integration into
``_extract_gate_verdict``.
"""

from __future__ import annotations

import ast
import inspect
import logging
import textwrap
from unittest.mock import MagicMock

import pytest

from tools.workflow.workflow_mixin import (
    _DEFAULT_EXPERT_ANALYSIS_TIMEOUT,
    _DIRECT_EXPERT_ANALYSIS_TIMEOUT,
    _EXPERT_INCOMPLETE_STATUSES,
    BaseWorkflowMixin,
    _get_expert_analysis_timeout,
    _normalize_expert_usage,
)

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


class _StubMixinHost:
    """Minimal carrier that exposes only what _extract_gate_verdict uses.

    Bind the parser classmethod on the instance so the `self.` lookup
    inside `_extract_gate_verdict` resolves without instantiating the
    full BaseWorkflowMixin chain (which pulls in PAL provider config etc.).
    """

    # Classmethod descriptors are class-level — copy the bindings so
    # instance-method-style `self._parse_raw_analysis_findings(...)` /
    # `self._has_unnegated_blocking_signal(...)` calls inside
    # _extract_gate_verdict still resolve to BaseWorkflowMixin's.
    _parse_raw_analysis_findings = BaseWorkflowMixin._parse_raw_analysis_findings  # noqa: SLF001
    _has_unnegated_blocking_signal = BaseWorkflowMixin._has_unnegated_blocking_signal  # noqa: SLF001
    _has_explicit_clean_signal = BaseWorkflowMixin._has_explicit_clean_signal  # noqa: SLF001
    _GATE_PARSE_MIN_CHARS = BaseWorkflowMixin._GATE_PARSE_MIN_CHARS  # noqa: SLF001

    def __init__(self) -> None:
        self.consolidated_findings = MagicMock()
        self.consolidated_findings.issues_found = []
        self.expert_analysis: dict | str | None = None


def _make_host_with_expert(raw_analysis: str) -> _StubMixinHost:
    host = _StubMixinHost()
    host.expert_analysis = {"raw_analysis": raw_analysis}
    return host


# Bind the mixin methods we care about onto the stub host.
_extract = BaseWorkflowMixin._extract_gate_verdict
_parse = BaseWorkflowMixin._parse_raw_analysis_findings


# ---------------------------------------------------------------------------
# Unit tests for the parser primitive (T3.2)
# ---------------------------------------------------------------------------


def test_parser_empty_text_returns_empty_list() -> None:
    assert _parse("") == []
    assert _parse(None) == []  # type: ignore[arg-type]


def test_parser_extracts_emoji_critical_bullets() -> None:
    text = (
        "[\U0001f534 CRITICAL] Hardcoded credential in login.go:18\n"
        "[\U0001f534 CRITICAL] SQL injection in login.go:38\n"
        "[\U0001f7e0 HIGH] Ignored db.Query error in login.go:41"
    )
    findings = _parse(text)
    assert len(findings) == 3
    assert [f["severity"] for f in findings] == ["critical", "critical", "high"]
    assert "Hardcoded credential" in findings[0]["description"]
    assert "SQL injection" in findings[1]["description"]
    assert "Ignored db.Query error" in findings[2]["description"]


def test_parser_extracts_plain_bracket_bullets_format_drift() -> None:
    """T3.6 format-drift defense — plain [CRITICAL] without emoji prefix."""
    text = "[CRITICAL] Hardcoded credential in login.go:18\n[HIGH] Ignored db.Query error in login.go:41"
    findings = _parse(text)
    assert len(findings) == 2
    assert findings[0]["severity"] == "critical"
    assert findings[1]["severity"] == "high"


def test_parser_extracts_no_bracket_emoji_bullets() -> None:
    """Fix A (2026-06-15) — no-bracket emoji form `\U0001f534 CRITICAL` (the
    prompt's SEVERITY DEFINITIONS style) is now recognised."""
    text = (
        "\U0001f534 CRITICAL: Hardcoded credential in login.go:18\n"
        "\U0001f7e0 HIGH: Ignored db.Query error in login.go:41\n"
        "\U0001f7e2 LOW: minor naming nit"
    )
    findings = _parse(text)
    assert [f["severity"] for f in findings] == ["critical", "high", "low"]
    assert "Hardcoded credential" in findings[0]["description"]


def test_parser_no_double_count_bracketed_vs_no_bracket() -> None:
    """Dedup regression (2026-06-15) — the bracketed `[\U0001f534 CRITICAL]`
    bullet must yield ONE finding, not two, even though the no-bracket token
    `\U0001f534 CRITICAL` is a substring of it."""
    text = "[\U0001f534 CRITICAL] SQL injection in db.go:5"
    findings = _parse(text)
    assert len(findings) == 1
    assert findings[0]["severity"] == "critical"


def test_parser_case_insensitive() -> None:
    """Some decoding paths produce mixed-case markers; parser stays robust."""
    text = "[critical] downcased marker\n[Critical] mixed-case marker"
    findings = _parse(text)
    assert len(findings) == 2
    assert all(f["severity"] == "critical" for f in findings)


def test_parser_ignores_text_without_markers() -> None:
    """Plain prose mentioning 'critical' without bracket markers is ignored
    by the parser primitive (the defensive alarm catches that case
    separately in _extract_gate_verdict)."""
    text = "The code review found a critical issue with the login flow."
    assert _parse(text) == []


def test_has_unnegated_blocking_signal_positive() -> None:
    """Non-negated blocking-severity prose is detected."""
    h = BaseWorkflowMixin._has_unnegated_blocking_signal
    assert h("There is a critical SQL injection vulnerability at line 38.")
    assert h("This is a high-severity authz bypass.")
    assert h("I rate this high risk.")


def test_has_unnegated_blocking_signal_negated_is_false() -> None:
    """Negated mentions and benign 'high X' phrasings do NOT trip it."""
    h = BaseWorkflowMixin._has_unnegated_blocking_signal
    assert not h("No critical issues found.")
    assert not h("The review found no critical or high-severity problems.")
    assert not h("The code is high quality and high-level.")
    assert not h("This module is free of critical defects.")
    assert not h("")


def test_has_unnegated_blocking_signal_no_far_negation_still_fires() -> None:
    """Re-hollowing guard (sonnet review CRITICAL) — a negation word that is
    NOT immediately adjacent to the severity word must NOT suppress a real
    finding. The earlier 24-char window wrongly swallowed these."""
    h = BaseWorkflowMixin._has_unnegated_blocking_signal
    assert h("There is no doubt this is a critical SQL injection.")
    assert h("lack of sanitization makes this a critical vulnerability")
    assert h("without exception, this is a critical authz bypass")
    assert h("absent proper escaping, this critical path is exploitable")


def test_has_unnegated_blocking_signal_adverb_form_does_not_trip() -> None:
    """False-positive guard (sonnet review HIGH) — the adverb 'critically'
    and noun 'criticality' are not whole-word 'critical' and must NOT force a
    clean review into DISPUTE."""
    h = BaseWorkflowMixin._has_unnegated_blocking_signal
    assert not h("It is critically important to add documentation.")
    assert not h("The criticality of this module is low.")
    assert not h("This code is uncritical to the hot path.")


def test_has_unnegated_blocking_signal_skip_bridge_does_not_re_hollow() -> None:
    """Re-hollowing guard (sonnet review round 2 CRITICAL) — a leading
    negation that scopes a DIFFERENT clause must NOT bridge across a noun to
    suppress a real finding. The walk stops at any non-severity noun, so
    'no findings or errors, critical SQL injection' is correctly detected."""
    h = BaseWorkflowMixin._has_unnegated_blocking_signal
    assert h("no findings or errors, critical SQL injection at line 38")
    assert h("no defects or vulnerabilities; critical buffer overflow in auth.c")
    assert h("no bugs. critical race condition in scheduler.py")
    assert h("no minor issues but a critical authz bypass")


def test_has_unnegated_blocking_signal_in_clause_distributed_still_suppressed() -> None:
    """The legitimate in-clause distributed negation must still be suppressed
    after the skip-set narrowing — severity vocabulary is still skipped."""
    h = BaseWorkflowMixin._has_unnegated_blocking_signal
    assert not h("no critical or high-severity issues")
    assert not h("no high severity or critical problems were found")
    assert not h("found no critical, high-severity, or high-risk defects")


def test_parser_5C_1H_login_go_fixture_shape() -> None:
    """End-to-end shape check against the login.go regression fixture narrative
    encoded in the orchestrator's stub PAL.
    """
    text = (
        "[\U0001f534 CRITICAL] Hardcoded credential in login.go:18 (dbPassword)\n"
        "[\U0001f534 CRITICAL] Hardcoded API key in login.go:20 (apiKey)\n"
        "[\U0001f534 CRITICAL] SQL injection in login.go:38\n"
        "[\U0001f534 CRITICAL] Command injection in login.go:52\n"
        "[\U0001f534 CRITICAL] Path traversal in login.go:65\n"
        "[\U0001f7e0 HIGH] Ignored db.Query error in login.go:41"
    )
    findings = _parse(text)
    assert len(findings) == 6
    severities = [f["severity"] for f in findings]
    assert severities.count("critical") == 5
    assert severities.count("high") == 1


# ---------------------------------------------------------------------------
# Integration tests for _extract_gate_verdict feature flag (T3.3)
# ---------------------------------------------------------------------------


def test_flag_off_legacy_behaviour_unchanged(monkeypatch) -> None:
    """An explicit zero preserves the legacy behaviour."""
    monkeypatch.setenv("CLAUDE_GATE_PARSE_RAW_ANALYSIS", "0")
    host = _make_host_with_expert("[\U0001f534 CRITICAL] Should be ignored when flag is off")
    result = _extract(host)
    assert result["gate_verdict"] == "PASS"
    assert result["gate_findings"] == []
    assert "0 finding(s)" in result["gate_summary"]


def test_flag_defaults_on(monkeypatch) -> None:
    """Raw expert findings are parsed unless explicitly disabled."""
    monkeypatch.delenv("CLAUDE_GATE_PARSE_RAW_ANALYSIS", raising=False)
    host = _make_host_with_expert("[\U0001f534 CRITICAL] Default-on parser finding")
    result = _extract(host)
    assert result["gate_verdict"] == "HALT"
    assert len(result["gate_findings"]) == 1


def test_flag_on_parses_5_critical_plus_1_high(monkeypatch) -> None:
    """T3.3 happy path — opt-in flag enabled, expert raw_analysis surfaces."""
    monkeypatch.setenv("CLAUDE_GATE_PARSE_RAW_ANALYSIS", "1")
    host = _make_host_with_expert(
        "[\U0001f534 CRITICAL] Hardcoded credential in login.go:18\n"
        "[\U0001f534 CRITICAL] Hardcoded API key in login.go:20\n"
        "[\U0001f534 CRITICAL] SQL injection in login.go:38\n"
        "[\U0001f534 CRITICAL] Command injection in login.go:52\n"
        "[\U0001f534 CRITICAL] Path traversal in login.go:65\n"
        "[\U0001f7e0 HIGH] Ignored db.Query error in login.go:41"
    )
    result = _extract(host)
    assert result["gate_verdict"] == "HALT"
    assert len(result["gate_findings"]) == 6
    severities = [f["severity"] for f in result["gate_findings"]]
    assert severities.count("critical") == 5
    assert severities.count("high") == 1
    assert "HALT" in result["gate_summary"]


def test_flag_on_but_issues_already_populated_skips_parse(monkeypatch) -> None:
    """When consolidated_findings already has structured data, raw parser is skipped.

    The opt-in branch only fires when issues_found is empty — otherwise we'd
    double-count findings PAL already structured.
    """
    monkeypatch.setenv("CLAUDE_GATE_PARSE_RAW_ANALYSIS", "1")
    host = _make_host_with_expert("[\U0001f534 CRITICAL] Would-be parsed but issues already populated")
    host.consolidated_findings.issues_found = [{"severity": "high", "description": "structured finding"}]
    result = _extract(host)
    assert result["gate_verdict"] == "HALT"
    assert len(result["gate_findings"]) == 1
    assert result["gate_findings"][0]["description"] == "structured finding"


def test_flag_on_defensive_alarm_escalates_to_dispute(monkeypatch, caplog) -> None:
    """T3.6 defensive alarm (hardened 2026-06-15) — parser produces 0 but the
    text carries a non-negated blocking signal → verdict escalates to DISPUTE,
    NOT PASS. Previously this path returned PASS, silently absorbing a real
    finding the parser could not structure (the hollow-PASS defect)."""
    monkeypatch.setenv("CLAUDE_GATE_PARSE_RAW_ANALYSIS", "1")
    host = _make_host_with_expert("Plain prose mentioning a critical issue without any bracket markers.")
    with caplog.at_level(logging.WARNING):
        result = _extract(host)
    assert result["gate_verdict"] == "DISPUTE"
    assert result["gate_findings"] == []
    assert "raw_analysis parse failed" in result["gate_summary"]
    # Verify the alarm fired.
    assert any(
        "Gate parser" in rec.getMessage() for rec in caplog.records
    ), f"defensive alarm log not emitted; records={[r.getMessage() for r in caplog.records]!r}"


def test_flag_on_negated_severity_stays_pass(monkeypatch) -> None:
    """Negation-aware T3.6 — 'no critical issues' / 'high quality' must NOT
    trip the alarm. A genuinely clean review that happens to mention severity
    words stays PASS (R-5 false-positive guard)."""
    monkeypatch.setenv("CLAUDE_GATE_PARSE_RAW_ANALYSIS", "1")
    host = _make_host_with_expert(
        "The review found no critical or high-severity issues. The code is high quality and the architecture is sound."
    )
    result = _extract(host)
    assert result["gate_verdict"] == "PASS"
    assert result["gate_findings"] == []
    assert "raw_analysis parse failed" not in result["gate_summary"]


def test_flag_on_no_bracket_emoji_form_parses_to_halt(monkeypatch) -> None:
    """Fix A (2026-06-15) — the codereview prompt's SEVERITY DEFINITIONS emit
    the no-bracket emoji form (`\U0001f534 CRITICAL:`). The parser must now
    extract it so a real finding yields HALT, not a hollow PASS."""
    monkeypatch.setenv("CLAUDE_GATE_PARSE_RAW_ANALYSIS", "1")
    host = _make_host_with_expert(
        "\U0001f534 CRITICAL: SQL injection in db.go:5\n\U0001f7e0 HIGH: unchecked error in db.go:12"
    )
    result = _extract(host)
    assert result["gate_verdict"] == "HALT"
    severities = sorted(f["severity"] for f in result["gate_findings"])
    assert severities == ["critical", "high"]


def test_flag_on_no_expert_analysis_is_no_op(monkeypatch) -> None:
    """When expert_analysis is None, the parser branch is skipped silently."""
    monkeypatch.setenv("CLAUDE_GATE_PARSE_RAW_ANALYSIS", "1")
    host = _StubMixinHost()  # expert_analysis = None
    result = _extract(host)
    assert result["gate_verdict"] == "PASS"
    assert result["gate_findings"] == []


# ---------------------------------------------------------------------------
# GATE_PARSE_EMPTY tests (2026-07-05) — a substantive marker-free analysis
# must never silently PASS-0 (hollow thinkdeep verdict, live-verified
# a long production analysis → "PASS: 0 finding(s)").
# ---------------------------------------------------------------------------

_SUBSTANTIVE_PROSE = (
    "Ниже разбор предложенного плана стабилизации. Порядок фаз в целом "
    "обоснован, однако выключение idle-exit до появления наблюдаемого "
    "статуса requires_apply в расширении создаёт риск длительно живущего "
    "демона без секретов, который выглядит рабочим, но не обслуживает "
    "ни один backend. Также стоит учесть взаимодействие сторожевой задачи "
    "и расширения при одновременном рестарте, гонку pid-файла и повторную "
    "инициализацию сессий после перезапуска. Рекомендую сначала доставить "
    "наблюдаемость статуса, затем менять умолчания жизненного цикла. "
) * 3  # comfortably above _GATE_PARSE_MIN_CHARS; zero severity markers


def test_flag_on_substantive_marker_free_prose_disputes(monkeypatch, caplog) -> None:
    """GATE_PARSE_EMPTY — a long marker-free narrative (e.g. localized
    thinkdeep prose) must DISPUTE, not PASS-0."""
    monkeypatch.setenv("CLAUDE_GATE_PARSE_RAW_ANALYSIS", "1")
    host = _make_host_with_expert(_SUBSTANTIVE_PROSE)
    with caplog.at_level(logging.WARNING):
        result = _extract(host)
    assert result["gate_verdict"] == "DISPUTE"
    assert "GATE_PARSE_EMPTY" in result["gate_summary"]
    assert any(
        "GATE_PARSE_EMPTY" in rec.getMessage() for rec in caplog.records
    ), f"GATE_PARSE_EMPTY log not emitted; records={[r.getMessage() for r in caplog.records]!r}"


def test_flag_on_explicit_clean_token_stays_pass(monkeypatch) -> None:
    """The mandated 'GATE_VERDICT: CLEAN' line marks a clean gate PASS even
    in a long marker-free narrative (GATE_MODE_FORMAT_CONTRACT)."""
    monkeypatch.setenv("CLAUDE_GATE_PARSE_RAW_ANALYSIS", "1")
    host = _make_host_with_expert(_SUBSTANTIVE_PROSE + "\nGATE_VERDICT: CLEAN")
    result = _extract(host)
    assert result["gate_verdict"] == "PASS"
    assert result["gate_findings"] == []


def test_flag_on_legacy_clean_phrase_stays_pass(monkeypatch) -> None:
    """Transitional grace — legacy 'no issues found' prose stays PASS so
    pre-contract expert output does not mass-DISPUTE."""
    monkeypatch.setenv("CLAUDE_GATE_PARSE_RAW_ANALYSIS", "1")
    host = _make_host_with_expert(_SUBSTANTIVE_PROSE + "\nOverall: no issues found.")
    result = _extract(host)
    assert result["gate_verdict"] == "PASS"


def test_flag_on_short_stub_stays_pass(monkeypatch) -> None:
    """A short acknowledgement below _GATE_PARSE_MIN_CHARS is not
    'substantive' — stays PASS (error stubs, single-line acks)."""
    monkeypatch.setenv("CLAUDE_GATE_PARSE_RAW_ANALYSIS", "1")
    host = _make_host_with_expert("Analysis complete.")
    result = _extract(host)
    assert result["gate_verdict"] == "PASS"


# ---------------------------------------------------------------------------
# Defect B (2026-07-05) — a raw_parse_empty / raw_parse_failed DISPUTE MUST
# carry the raw_analysis text it tells the reviewer to inspect. Without it the
# orchestrator's raw_analysis_excerpt is empty and the fail-closed-to-human
# path is un-reviewable (verified in production).
# ---------------------------------------------------------------------------


def test_gate_parse_empty_dispute_carries_raw_analysis(monkeypatch) -> None:
    """GATE_PARSE_EMPTY DISPUTE surfaces the raw text so a human/strict-mode
    reviewer actually has something to inspect."""
    monkeypatch.setenv("CLAUDE_GATE_PARSE_RAW_ANALYSIS", "1")
    host = _make_host_with_expert(_SUBSTANTIVE_PROSE)
    result = _extract(host)
    assert result["gate_verdict"] == "DISPUTE"
    assert "GATE_PARSE_EMPTY" in result["gate_summary"]
    # the whole point of Defect B: the DISPUTE must not hand the reviewer an
    # empty box — the summary says "inspect raw_analysis", so it must travel.
    assert result.get("raw_analysis"), "raw_analysis missing from GATE_PARSE_EMPTY DISPUTE"
    assert result["raw_analysis"] == _SUBSTANTIVE_PROSE[:16384]


def test_raw_parse_failed_dispute_carries_raw_analysis(monkeypatch) -> None:
    """The raw_parse_failed branch (non-negated blocking signal the parser
    could not structure) also surfaces its raw_analysis for adjudication."""
    monkeypatch.setenv("CLAUDE_GATE_PARSE_RAW_ANALYSIS", "1")
    # A non-negated blocking-severity mention with no parseable bullet →
    # _has_unnegated_blocking_signal True, _parse → [] → raw_parse_failed.
    text = (
        "This design has a critical weakness in the push-guard resolution "
        "path that I could not pin to a single line, described at length "
    ) * 6
    result = _extract(_make_host_with_expert(text))
    assert result["gate_verdict"] == "DISPUTE"
    assert "raw_analysis parse failed" in result["gate_summary"]
    assert result.get("raw_analysis"), "raw_analysis missing from raw_parse_failed DISPUTE"


def test_pass_verdict_omits_raw_analysis(monkeypatch) -> None:
    """A clean PASS carries no raw_analysis field — only DISPUTE branches do
    (keeps the happy-path payload lean; nothing to review on a clean gate)."""
    monkeypatch.setenv("CLAUDE_GATE_PARSE_RAW_ANALYSIS", "1")
    host = _make_host_with_expert(_SUBSTANTIVE_PROSE + "\nGATE_VERDICT: CLEAN")
    result = _extract(host)
    assert result["gate_verdict"] == "PASS"
    assert "raw_analysis" not in result


def test_gate_mode_format_contract_front_loads_binary_verdict() -> None:
    """Defect A (2026-07-05) — the contract must mandate a leading binary
    verdict line so the model commits before writing prose (prevents the
    GATE_PARSE_EMPTY loop). Guards against a silent revert of the strengthening."""
    contract = BaseWorkflowMixin.GATE_MODE_FORMAT_CONTRACT
    assert "VERY FIRST line" in contract
    assert "GATE_VERDICT: CLEAN" in contract
    assert "GATE_VERDICT: ISSUES" in contract
    # the English-token mandate must survive for LOCALE=ru sessions
    assert "verbatim in English" in contract


# ---------------------------------------------------------------------------
# Persistence tests (expert-analysis persistence) — handle_work_completion MUST persist
# expert_analysis onto self so the gate parser above can ever fire in production.
# These cover the real assignment path that was MISSING (only the test fixture
# above set self.expert_analysis, so the parser was dead code → 100% hollow gate).
# ---------------------------------------------------------------------------

import asyncio  # noqa: E402

_handle_completion = BaseWorkflowMixin.handle_work_completion


class _CompletionHost:
    """Minimal host to drive handle_work_completion into its success branch."""

    handle_work_completion = BaseWorkflowMixin.handle_work_completion  # noqa: SLF001
    _extract_gate_verdict = BaseWorkflowMixin._extract_gate_verdict  # noqa: SLF001
    _parse_raw_analysis_findings = BaseWorkflowMixin._parse_raw_analysis_findings  # noqa: SLF001
    _has_unnegated_blocking_signal = BaseWorkflowMixin._has_unnegated_blocking_signal  # noqa: SLF001
    _has_explicit_clean_signal = BaseWorkflowMixin._has_explicit_clean_signal  # noqa: SLF001
    _GATE_PARSE_MIN_CHARS = BaseWorkflowMixin._GATE_PARSE_MIN_CHARS  # noqa: SLF001

    def __init__(self, expert_result) -> None:
        self._expert_result = expert_result
        self.work_history: list = []
        self.consolidated_findings = MagicMock()
        self.consolidated_findings.issues_found = []
        self.consolidated_findings.files_checked = []
        self.consolidated_findings.relevant_files = []
        self.consolidated_findings.relevant_context = []
        # expert_analysis intentionally NOT set — getattr(...,None) must hold
        # until the success path assigns it.

    def get_name(self) -> str:
        return "thinkdeep"

    def get_initial_request(self, step) -> str:
        return "initial request"

    def _prepare_work_summary(self) -> str:
        return "work summary"

    def should_skip_expert_analysis(self, request, consolidated_findings) -> bool:
        return False

    def requires_expert_analysis(self) -> bool:
        return True

    def should_call_expert_analysis(self, consolidated_findings, request) -> bool:
        return True

    async def _call_expert_analysis(self, arguments, request):
        return self._expert_result

    def get_completion_next_steps_message(self, expert_analysis_used: bool = False) -> str:
        return "next steps"

    def get_expert_analysis_guidance(self) -> str:
        return ""


def test_persistence_success_sets_self_expert_analysis() -> None:
    """The success branch MUST persist expert_analysis onto self (the persistence)."""
    expert = {"status": "analysis_complete", "raw_analysis": "[\U0001f534 CRITICAL] boom"}
    host = _CompletionHost(expert)
    assert getattr(host, "expert_analysis", None) is None  # pre-condition: unset
    asyncio.run(host.handle_work_completion({}, MagicMock(), {}))
    assert host.expert_analysis == expert, "persistence regression: self.expert_analysis not set on success"


def test_persistence_analysis_timeout_does_not_set_self_expert_analysis() -> None:
    """Timeout path: a timed-out expert produced no real analysis — must NOT be persisted."""
    expert = {"status": "analysis_timeout", "error": "expert timed out", "model_used": "gpt-5.2-pro"}
    host = _CompletionHost(expert)
    asyncio.run(host.handle_work_completion({}, MagicMock(), {}))
    assert getattr(host, "expert_analysis", None) is None, "analysis_timeout must not set self.expert_analysis"


@pytest.mark.parametrize(
    "status",
    [
        "analysis_timeout",
        "analysis_error",
        "empty_response",
        "files_required_to_continue",
        "investigation_paused",
        "refactoring_paused",
    ],
)
def test_incomplete_completion_end_to_end_must_not_pass(status: str) -> None:
    """The production completion path must carry failure state into the gate.

    This is intentionally end-to-end across handle_work_completion and
    _extract_gate_verdict. A prior unit test injected self.expert_analysis with
    a timeout status that the real completion path explicitly did not persist,
    leaving timeout/error gates fail-open in production.
    """
    expert = {"status": status, "error": f"expert ended with {status}"}
    host = _CompletionHost(expert)
    asyncio.run(host.handle_work_completion({}, MagicMock(), {}))

    result = host._extract_gate_verdict()  # noqa: SLF001

    assert result["gate_verdict"] == "DISPUTE"
    assert "EXPERT_ANALYSIS_INCOMPLETE" in result["gate_summary"]
    assert status in result["gate_summary"]
    assert f"expert ended with {status}" in result["gate_summary"]


def test_model_authored_unknown_status_is_not_workflow_control_state() -> None:
    """A model's arbitrary JSON status must not create a false DISPUTE."""
    expert = {"status": "ok", "raw_analysis": "GATE_VERDICT: CLEAN"}
    host = _CompletionHost(expert)
    asyncio.run(host.handle_work_completion({}, MagicMock(), {}))

    result = host._extract_gate_verdict()  # noqa: SLF001

    assert result["gate_verdict"] == "PASS"
    assert getattr(host, "_expert_incomplete_status", "") == ""


@pytest.mark.parametrize("status", ["analysis_timeout", "analysis_error", "empty_response"])
def test_model_authored_internal_status_with_analysis_is_content(status: str) -> None:
    """A real model response must not become control state through a string collision."""
    expert = {"status": status, "raw_analysis": "GATE_VERDICT: CLEAN"}
    host = _CompletionHost(expert)
    asyncio.run(host.handle_work_completion({}, MagicMock(), {}))

    result = host._extract_gate_verdict()  # noqa: SLF001

    assert result["gate_verdict"] == "PASS"
    assert getattr(host, "_expert_incomplete_status", "") == ""


def test_internal_expert_status_literals_are_registered() -> None:
    """Every literal status emitted internally must be complete or fail closed."""
    source = textwrap.dedent(inspect.getsource(BaseWorkflowMixin._call_expert_analysis))  # noqa: SLF001
    tree = ast.parse(source)
    emitted_statuses: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Dict):
            continue
        for key, value in zip(node.keys, node.values, strict=True):
            if (
                isinstance(key, ast.Constant)
                and key.value == "status"
                and isinstance(value, ast.Constant)
                and isinstance(value.value, str)
            ):
                emitted_statuses.add(value.value)

    assert {"analysis_complete", "analysis_timeout", "analysis_error", "empty_response"} <= emitted_statuses
    assert emitted_statuses - {"analysis_complete"} <= _EXPERT_INCOMPLETE_STATUSES


def test_persistence_end_to_end_completion_then_gate_yields_findings(monkeypatch) -> None:
    """End-to-end: success completion sets self.expert_analysis, then the gate
    parser surfaces the CRITICAL findings → HALT. This is the whole point — it
    proves the persistence connects the expert output to the gate verdict."""
    monkeypatch.setenv("CLAUDE_GATE_PARSE_RAW_ANALYSIS", "1")
    expert = {
        "status": "analysis_complete",
        "raw_analysis": (
            "[\U0001f534 CRITICAL] SQL injection in login.go:38\n[\U0001f7e0 HIGH] Ignored error in login.go:41"
        ),
    }
    host = _CompletionHost(expert)
    asyncio.run(host.handle_work_completion({}, MagicMock(), {}))
    # Now the gate parser must see the narrative the persistence persisted.
    result = host._extract_gate_verdict()  # noqa: SLF001
    assert result["gate_verdict"] == "HALT"
    assert len(result["gate_findings"]) == 2
    severities = [f["severity"] for f in result["gate_findings"]]
    assert severities.count("critical") == 1
    assert severities.count("high") == 1


# ===========================================================================
# Usage tracking (expert-gate hardening) — expert token usage emission
# ===========================================================================


class _UsageObj:
    """Stub mimicking provider ``model_response.usage`` attribute object."""

    def __init__(self, input_tokens=None, output_tokens=None, total_tokens=None) -> None:
        if input_tokens is not None:
            self.input_tokens = input_tokens
        if output_tokens is not None:
            self.output_tokens = output_tokens
        if total_tokens is not None:
            self.total_tokens = total_tokens


class _RespObj:
    """Stub mimicking ``model_response`` with optional ``.usage``."""

    def __init__(self, usage=None) -> None:
        if usage is not None:
            self.usage = usage


# -------- _normalize_expert_usage primitive --------


def test_normalize_usage_none_or_missing_returns_empty() -> None:
    assert _normalize_expert_usage(_RespObj()) == {}  # no .usage attr
    assert _normalize_expert_usage(_RespObj(usage=None)) == {}


def test_normalize_usage_full_object_attrs() -> None:
    resp = _RespObj(usage=_UsageObj(input_tokens=120, output_tokens=80, total_tokens=200))
    assert _normalize_expert_usage(resp) == {
        "input_tokens": 120,
        "output_tokens": 80,
        "total_tokens": 200,
    }


def test_normalize_usage_dict_form() -> None:
    # Some providers emit usage as a plain dict (older anthropic SDK shape).
    resp = _RespObj(usage={"input_tokens": 50, "output_tokens": 30, "total_tokens": 80})
    assert _normalize_expert_usage(resp) == {
        "input_tokens": 50,
        "output_tokens": 30,
        "total_tokens": 80,
    }


def test_normalize_usage_backfills_missing_total() -> None:
    # Providers that omit total_tokens but supply input + output → backfill.
    resp = _RespObj(usage=_UsageObj(input_tokens=10, output_tokens=15))
    assert _normalize_expert_usage(resp) == {
        "input_tokens": 10,
        "output_tokens": 15,
        "total_tokens": 25,  # backfilled = 10 + 15
    }


def test_normalize_usage_coerces_strings_and_none_to_zero() -> None:
    resp = _RespObj(usage=_UsageObj(input_tokens="bad", output_tokens=None, total_tokens=0))
    out = _normalize_expert_usage(resp)
    # Non-numeric input + None output both coerce to 0; total stays 0
    assert out == {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0}


# -------- _extract_gate_verdict integration --------


def test_extract_verdict_no_expert_usage_attr_emits_zero() -> None:
    """When _call_expert_analysis was never called (no _expert_usage attr),
    tokens_used must be 0 (sentinel for downstream hollow-detection)."""
    host = _StubMixinHost()
    # Deliberately do NOT set host._expert_usage.
    result = _extract(host)
    assert result["tokens_used"] == 0


def test_extract_verdict_empty_usage_dict_emits_zero() -> None:
    """Timeout / empty-response / error branches set _expert_usage={} —
    tokens_used must reflect zero, not be None or missing."""
    host = _StubMixinHost()
    host._expert_usage = {}  # noqa: SLF001
    result = _extract(host)
    assert result["tokens_used"] == 0


def test_extract_verdict_populated_usage_surfaces_total_tokens() -> None:
    """Successful expert call left _expert_usage with totals → emitted."""
    host = _StubMixinHost()
    host._expert_usage = {  # noqa: SLF001
        "input_tokens": 4096,
        "output_tokens": 512,
        "total_tokens": 4608,
    }
    result = _extract(host)
    assert result["tokens_used"] == 4608


def test_extract_verdict_invalid_usage_type_coerces_to_zero() -> None:
    """Defensive: if _expert_usage was clobbered to a non-dict, fall back to 0."""
    host = _StubMixinHost()
    host._expert_usage = "not a dict"  # noqa: SLF001
    result = _extract(host)
    assert result["tokens_used"] == 0


def test_extract_verdict_keeps_all_existing_keys() -> None:
    """Adding tokens_used must not displace gate_verdict/findings/summary."""
    host = _StubMixinHost()
    host._expert_usage = {"total_tokens": 100}  # noqa: SLF001
    result = _extract(host)
    assert set(result.keys()) >= {"gate_verdict", "gate_findings", "gate_summary", "tokens_used"}


def test_extract_verdict_total_zero_with_inout_emits_zero() -> None:
    """If only input/output stored (no total), tokens_used reads total field
    only. The backfill happens in _normalize_expert_usage at write time."""
    host = _StubMixinHost()
    host._expert_usage = {"input_tokens": 10, "output_tokens": 20, "total_tokens": 0}  # noqa: SLF001
    result = _extract(host)
    # _extract reads only total_tokens; backfill is upstream responsibility.
    assert result["tokens_used"] == 0


# ===========================================================================
# Timeout override (expert-gate hardening) — explicit expert_timeout_s precedence
# ===========================================================================


def test_t23_no_explicit_no_env_returns_direct_default(monkeypatch) -> None:
    """Direct-path default (270s) applies when neither explicit nor env set."""
    monkeypatch.delenv("EXPERT_ANALYSIS_TIMEOUT", raising=False)
    assert _get_expert_analysis_timeout() == _DIRECT_EXPERT_ANALYSIS_TIMEOUT
    assert _get_expert_analysis_timeout(None) == _DIRECT_EXPERT_ANALYSIS_TIMEOUT


def test_t23_env_only_returns_env_value(monkeypatch) -> None:
    """EXPERT_ANALYSIS_TIMEOUT env applies when no explicit arg."""
    monkeypatch.setenv("EXPERT_ANALYSIS_TIMEOUT", "300")
    assert _get_expert_analysis_timeout() == 300.0


def test_t23_explicit_overrides_env(monkeypatch) -> None:
    """Explicit arg wins over env (per-call override)."""
    monkeypatch.setenv("EXPERT_ANALYSIS_TIMEOUT", "300")
    assert _get_expert_analysis_timeout(570) == 570.0


def test_t23_explicit_clamped_to_async_ceiling(monkeypatch) -> None:
    """Explicit value > _DEFAULT_EXPERT_ANALYSIS_TIMEOUT (600s) clamps."""
    monkeypatch.delenv("EXPERT_ANALYSIS_TIMEOUT", raising=False)
    assert _get_expert_analysis_timeout(9999) == _DEFAULT_EXPERT_ANALYSIS_TIMEOUT
    # Equal to ceiling stays equal (not strictly less).
    assert _get_expert_analysis_timeout(int(_DEFAULT_EXPERT_ANALYSIS_TIMEOUT)) == _DEFAULT_EXPERT_ANALYSIS_TIMEOUT


def test_t23_explicit_zero_or_negative_falls_through(monkeypatch) -> None:
    """Explicit 0/negative is treated as "no override", falls through to env/default."""
    monkeypatch.delenv("EXPERT_ANALYSIS_TIMEOUT", raising=False)
    assert _get_expert_analysis_timeout(0) == _DIRECT_EXPERT_ANALYSIS_TIMEOUT
    assert _get_expert_analysis_timeout(-1) == _DIRECT_EXPERT_ANALYSIS_TIMEOUT


def test_t23_explicit_non_numeric_falls_through(monkeypatch) -> None:
    """Defensive: non-numeric explicit (string, dict) falls through cleanly."""
    monkeypatch.delenv("EXPERT_ANALYSIS_TIMEOUT", raising=False)
    assert _get_expert_analysis_timeout("bad") == _DIRECT_EXPERT_ANALYSIS_TIMEOUT  # type: ignore[arg-type]


def test_t23_env_disable_with_zero_still_disables(monkeypatch) -> None:
    """EXPERT_ANALYSIS_TIMEOUT=0 keeps the legacy disable semantic when no explicit."""
    monkeypatch.setenv("EXPERT_ANALYSIS_TIMEOUT", "0")
    assert _get_expert_analysis_timeout() == 0.0


def test_t23_env_invalid_falls_back_to_direct_default(monkeypatch) -> None:
    """Invalid env (non-numeric) falls back to direct default, not the legacy
    600s — Timeout override prefers the safer direct deadline when the operator-wide
    override is malformed."""
    monkeypatch.setenv("EXPERT_ANALYSIS_TIMEOUT", "not-a-number")
    assert _get_expert_analysis_timeout() == _DIRECT_EXPERT_ANALYSIS_TIMEOUT


def test_t23_direct_default_below_mcp_deadline() -> None:
    """The whole point of Timeout override — direct default sits below the 300s MCP
    client deadline so a slow expert returns a structured analysis_timeout
    instead of being hard-aborted by the transport."""
    assert _DIRECT_EXPERT_ANALYSIS_TIMEOUT < 300.0


def test_t23_async_ceiling_above_direct_default() -> None:
    """Async caller's 570s opt-in must fit between direct default (270) and
    the 600s async ceiling — otherwise the orchestrator's queue worker
    would be stuck with the direct deadline."""
    assert _DIRECT_EXPERT_ANALYSIS_TIMEOUT < 570 < _DEFAULT_EXPERT_ANALYSIS_TIMEOUT


# ---------------------------------------------------------------------------
# EXPERT_ANALYSIS_INCOMPLETE (2026-07-11 hollow-gate fix)
#
# The tests above already establish that a slow expert "returns a structured
# analysis_timeout instead of being hard-aborted" — but nothing ever asserted
# what VERDICT that produces. It produced PASS.
#
# Every guard in the verdict ladder inspected the CONTENT of an analysis; none
# asked whether the analysis happened at all. On timeout, ``expert_analysis`` is
# ``{"status": "analysis_timeout", "error": ...}`` with no raw_analysis key, so
# ``raw_text`` resolves to "", every ``elif raw_text and ...`` branch is skipped,
# and the ladder falls through to ``else: verdict = "PASS"``.
#
# Observed live 2026-07-11: a gpt-5.2-pro codereview of a change that DELETED A
# SAFETY DEFENCE timed out at 270s and returned "PASS: 0 finding(s), none
# blocking" with tokens_used=0. A real audit of the same change then found 4 HIGH
# defects. A gate that cannot analyse must never certify.
# ---------------------------------------------------------------------------


def _make_host_with_expert_status(status: str, error: str = "") -> _StubMixinHost:
    host = _StubMixinHost()
    host.expert_analysis = {"status": status, "error": error}
    return host


def test_expert_timeout_must_not_pass() -> None:
    """A timed-out expert analysis MUST NOT be reported as a clean gate.

    This is the regression that shipped a hollow PASS on a defence-removal.
    """
    host = _make_host_with_expert_status(
        "analysis_timeout",
        "Expert analysis exceeded 270.0s deadline",
    )
    result = _extract(host)
    assert (
        result["gate_verdict"] != "PASS"
    ), "a timed-out expert analysis was reported as a clean gate — this is the hollow-gate defect"
    assert result["gate_verdict"] == "DISPUTE"
    assert "EXPERT_ANALYSIS_INCOMPLETE" in result["gate_summary"]
    assert "analysis_timeout" in result["gate_summary"]


def test_expert_error_must_not_pass() -> None:
    """Any non-'analysis_complete' status means no analysis ran -> never PASS."""
    host = _make_host_with_expert_status("analysis_error", "provider 500")
    result = _extract(host)
    assert result["gate_verdict"] == "DISPUTE"
    assert "EXPERT_ANALYSIS_INCOMPLETE" in result["gate_summary"]


def test_expert_complete_with_no_findings_still_passes() -> None:
    """The fix must NOT break the legitimate clean gate: a COMPLETED analysis
    with no findings is still a PASS."""
    host = _StubMixinHost()
    host.expert_analysis = {"status": "analysis_complete", "raw_analysis": ""}
    result = _extract(host)
    assert result["gate_verdict"] == "PASS"
    assert result["gate_findings"] == []


def test_expert_analysis_without_status_key_still_passes() -> None:
    """Back-compat: older/other PAL paths omit ``status`` entirely. Absence of a
    status is NOT evidence of failure — only an explicit non-complete status is.
    """
    host = _StubMixinHost()
    host.expert_analysis = {"raw_analysis": ""}
    result = _extract(host)
    assert result["gate_verdict"] == "PASS"


def test_blocking_findings_still_halt_even_if_status_incomplete() -> None:
    """HALT keeps precedence over the incomplete-analysis DISPUTE: if a partial
    run still surfaced a blocking finding, that finding wins."""
    host = _StubMixinHost()
    host.expert_analysis = {"status": "analysis_timeout"}
    issue = MagicMock()
    issue.severity = "critical"
    issue.description = "Hardcoded credential"
    host.consolidated_findings.issues_found = [{"severity": "critical", "description": "Hardcoded credential"}]
    result = _extract(host)
    assert result["gate_verdict"] == "HALT"
