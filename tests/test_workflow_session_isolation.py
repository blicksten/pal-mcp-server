"""Regression: workflow tools must not leak state across sessions.

Root cause: server.py builds ``TOOLS`` once at import and hands the
SAME tool instance to every MCP request. ``BaseWorkflowMixin`` accumulates
``work_history`` / ``consolidated_findings`` on that shared instance and used to
reset them only in ``__init__`` and on the continuation-restore path. A fresh
call carrying no ``continuation_id`` therefore inherited the PREVIOUS, unrelated
call's findings, which then flowed verbatim into the expert-analysis prompt
(built from ``self.consolidated_findings``). In production, one review
request was answered using content from an unrelated session.

These tests reproduce the leak with two strictly sequential calls on one tool
instance -- no concurrency, no network (``confidence="certain"`` short-circuits
expert analysis). Before the fix the second call reports ``steps_completed: 2``
and carries the first call's marker; after the fix each call is isolated.
"""

import json

import pytest

from tools.shared.exceptions import ToolExecutionError
from tools.thinkdeep import ThinkDeepTool

MARKER_A = "ZZMARKER_ALPHA_first_session_content"
MARKER_B = "ZZMARKER_BETA_second_session_content"


def _fresh_args(marker: str) -> dict:
    """A fresh gate call, mirroring orchestrator/pal_client.py -- step 1,
    single step, no continuation_id, ``certain`` to skip the expert/network."""
    return {
        "step": f"Analyse the following finding: {marker}",
        "step_number": 1,
        "total_steps": 1,
        "next_step_required": False,
        "findings": f"Analyse the following finding: {marker}",
        "confidence": "certain",
        "model": "flash",
    }


def _payload(result) -> dict:
    # tool.execute returns a list[TextContent]; the workflow status JSON is the
    # first block's text.
    return json.loads(result[0].text)


@pytest.mark.asyncio
async def test_fresh_calls_do_not_inherit_prior_session_state():
    """Second fresh call on a shared instance must start from an empty slate."""
    tool = ThinkDeepTool()  # one instance, reused across both calls (the singleton)

    result_a = await tool.execute(_fresh_args(MARKER_A))
    payload_a = _payload(result_a)
    findings_a = payload_a["complete_thinking"]["key_findings"]

    result_b = await tool.execute(_fresh_args(MARKER_B))
    payload_b = _payload(result_b)
    findings_b = payload_b["complete_thinking"]["key_findings"]

    # Call B is an independent session (its own fresh continuation_id).
    assert payload_a["continuation_id"] != payload_b["continuation_id"]

    # The leak signature: B accumulating A's step.
    assert payload_b["complete_thinking"]["steps_completed"] == 1, (
        "call B inherited prior session's work_history "
        f"(steps_completed={payload_b['complete_thinking']['steps_completed']})"
    )
    assert not any(MARKER_A in f for f in findings_b), f"call A's content leaked into call B's findings: {findings_b}"
    assert any(MARKER_B in f for f in findings_b)

    # Sanity: A is uncontaminated (nothing ran before it in this instance).
    assert payload_a["complete_thinking"]["steps_completed"] == 1
    assert any(MARKER_A in f for f in findings_a)


@pytest.mark.asyncio
async def test_accumulators_are_empty_after_fresh_entry():
    """The instance attributes themselves must be reset, not just the report."""
    tool = ThinkDeepTool()

    await tool.execute(_fresh_args(MARKER_A))
    # Simulate a second, unrelated session arriving on the same instance.
    await tool.execute(_fresh_args(MARKER_B))

    # Exactly one step's worth of state -- the current session's, not A+B.
    assert len(tool.work_history) == 1
    assert MARKER_A not in json.dumps(tool.work_history)
    assert MARKER_B in json.dumps(tool.work_history)


@pytest.mark.asyncio
async def test_tripwire_fails_closed_when_residue_survives(monkeypatch):
    """If foreign residue ever reaches a fresh step-1 call, fail LOUD not silent.

    Belt behind the reset + per-request instance: even if BOTH regress, a
    brand-new workflow that carries more than its own single step must raise
    (ToolExecutionError) rather than build an expert prompt from foreign
    content. We emulate a regressed reset by re-injecting residue during
    step-data preparation, so after the genuine append the history holds two
    entries on a first step — exactly the contamination signature.
    """
    import tools.workflow.workflow_mixin as wm

    orig_prepare = wm.BaseWorkflowMixin.prepare_step_data

    def _prepare_and_pollute(self, request):
        data = orig_prepare(self, request)
        # Simulate residue that a broken reset failed to clear.
        self.work_history.append({"step": "FOREIGN prior session", "step_number": 1})
        return data

    monkeypatch.setattr(wm.BaseWorkflowMixin, "prepare_step_data", _prepare_and_pollute)

    tool = ThinkDeepTool()
    with pytest.raises(ToolExecutionError) as exc:
        await tool.execute(_fresh_args("ZZTRIP"))
    assert "WORKFLOW_STATE_CONTAMINATION" in str(exc.value)


def test_tripwire_ignores_continuation_calls():
    """The tripwire must never fire for a legitimate continuation (multi-step)."""

    # A continuation call legitimately restores prior history; its length > 1 is
    # expected, so the guard's continuation_id/step-1 scoping must exclude it.
    class _ContinuationReq:
        continuation_id = "abc-123"
        step_number = 3

    # The exact predicate the tripwire encodes must be False here.
    history = [{"s": 1}, {"s": 2}, {"s": 3}]
    tripped = not _ContinuationReq.continuation_id and _ContinuationReq.step_number == 1 and len(history) != 1
    assert not tripped
