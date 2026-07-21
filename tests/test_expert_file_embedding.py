"""Regression tests: relevant_files content MUST reach the expert model prompt.

Defect: thinkdeep responses reported
``file_context: {type: "fully_embedded", ... "Full file content embedded for
expert analysis"}`` while the expert model replied
``files_required_to_continue`` — i.e. the expert never saw any file content.

Root cause: ``BaseWorkflowMixin._call_expert_analysis`` only embeds files when
``should_include_files_in_expert_prompt()`` returns True (workflow_mixin.py,
"Check if tool wants to include files in prompt"). ThinkDeepTool never
overrode it, so the mixin default (False) silently dropped all file content
from the outbound expert prompt, on both fresh and continuation calls. The
``fully_embedded`` metadata comes from the separate conversation-memory
embedding path (_handle_workflow_file_context) and never reflected what the
expert actually received.

These tests build the real outbound prompt with a stub provider and assert
the file content is present — for a fresh call and for a continuation call
whose files come from conversation history.
"""

from __future__ import annotations

import asyncio
from unittest.mock import MagicMock, patch

import pytest

from tools.shared.base_models import ConsolidatedFindings
from tools.thinkdeep import ThinkDeepTool

SENTINEL_FRESH = "UNIQUE_SENTINEL_CONTENT_FRESH_9f3a1c"
SENTINEL_HISTORY = "UNIQUE_SENTINEL_CONTENT_HISTORY_7b2d4e"


def _make_tool_with_captured_prompt(tmp_path, relevant_files):
    """Build a ThinkDeepTool wired to a stub provider that captures the prompt."""
    tool = ThinkDeepTool()
    tool.consolidated_findings = ConsolidatedFindings(
        relevant_files=set(relevant_files),
        findings=["Step 1: investigated the defect"],
    )

    captured = {}

    def _capturing_generate_content(*args, **kwargs):
        captured["prompt"] = kwargs.get("prompt") or (args[0] if args else "")
        captured["system_prompt"] = kwargs.get("system_prompt", "")
        return MagicMock(content='{"status": "analysis_complete"}', usage=None)

    fake_provider = MagicMock()
    fake_provider.generate_content = _capturing_generate_content

    fake_context = MagicMock()
    fake_context.provider = fake_provider
    fake_context.capabilities = None
    # Force the token-budget fallback path (100k) instead of a MagicMock number.
    fake_context.calculate_token_allocation = MagicMock(side_effect=RuntimeError("no budget in test"))
    tool._model_context = fake_context
    tool._current_model_name = "stub-model"

    return tool, captured


def _make_request():
    request = MagicMock()
    request.use_assistant_model = True
    request.thinking_mode = "low"
    request.temperature = 0.3
    return request


class TestExpertPromptFileEmbedding:
    """File content listed in relevant_files must appear in the expert prompt."""

    @pytest.mark.asyncio
    async def test_fresh_call_embeds_relevant_file_content(self, tmp_path):
        """Step-1 style call: relevant_files on consolidated_findings."""
        src = tmp_path / "module_under_review.py"
        src.write_text(f"def defect():\n    return '{SENTINEL_FRESH}'\n", encoding="utf-8")

        tool, captured = _make_tool_with_captured_prompt(tmp_path, [str(src)])
        request = _make_request()

        result = await asyncio.wait_for(tool._call_expert_analysis({}, request), timeout=30.0)

        assert isinstance(result, dict), result
        assert result.get("status") != "analysis_error", result
        outbound = captured.get("prompt", "") + captured.get("system_prompt", "")
        assert SENTINEL_FRESH in outbound, (
            "Expert prompt does not contain the relevant file's content — "
            "the expert model cannot see files despite 'fully_embedded' metadata"
        )

    @pytest.mark.asyncio
    async def test_continuation_call_embeds_files_from_conversation_history(self, tmp_path):
        """Step-2+ style call: files known only via conversation history."""
        hist_file = tmp_path / "from_history.py"
        hist_file.write_text(f"HISTORY = '{SENTINEL_HISTORY}'\n", encoding="utf-8")

        # No relevant_files on the current step — only in thread history.
        tool, captured = _make_tool_with_captured_prompt(tmp_path, [])
        tool._current_arguments = {"continuation_id": "test-thread-123"}
        request = _make_request()

        fake_thread = MagicMock()
        with (
            patch("utils.conversation_memory.get_thread", return_value=fake_thread),
            patch("utils.conversation_memory.get_conversation_file_list", return_value=[str(hist_file)]),
        ):
            result = await asyncio.wait_for(tool._call_expert_analysis({}, request), timeout=30.0)

        assert isinstance(result, dict), result
        assert result.get("status") != "analysis_error", result
        outbound = captured.get("prompt", "") + captured.get("system_prompt", "")
        assert SENTINEL_HISTORY in outbound, (
            "Expert prompt on continuation does not contain file content from "
            "conversation history — continuation expert calls are file-blind"
        )

    def test_thinkdeep_opts_into_expert_file_embedding(self):
        """Guard: ThinkDeepTool must keep should_include_files_in_expert_prompt True."""
        assert ThinkDeepTool().should_include_files_in_expert_prompt() is True
