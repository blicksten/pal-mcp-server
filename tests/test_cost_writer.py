"""Tests for provider-neutral usage logging and the model-call boundary."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from providers.shared import ProviderType
from tools.shared.cost_writer import log_model_response_cost, log_pal_cost
from tools.shared.model_call import call_model


def test_cost_writer_is_disabled_without_config(monkeypatch, tmp_path) -> None:
    monkeypatch.delenv("PAL_COST_LOG_PATH", raising=False)
    target = tmp_path / "costs.jsonl"

    log_pal_cost(model="example", total_tokens=12)

    assert not target.exists()


def test_cost_writer_rejects_relative_path(monkeypatch, tmp_path) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PAL_COST_LOG_PATH", "costs.jsonl")

    log_pal_cost(model="example", total_tokens=12)

    assert not (tmp_path / "costs.jsonl").exists()


def test_cost_writer_appends_usage_without_model_content(monkeypatch, tmp_path) -> None:
    target = tmp_path / "usage" / "costs.jsonl"
    monkeypatch.setenv("PAL_COST_LOG_PATH", str(target))
    response = SimpleNamespace(
        model_name="example-model",
        provider=ProviderType.ANTHROPIC,
        usage={"input_tokens": 11, "output_tokens": 7, "total_tokens": 18},
        content="must not be logged",
    )

    log_model_response_cost(response, tool_name="codereview", duration_ms=25)

    event = json.loads(target.read_text(encoding="utf-8"))
    assert event["model"] == "example-model"
    assert event["provider"] == "anthropic"
    assert event["input_tokens"] == 11
    assert event["output_tokens"] == 7
    assert event["total_tokens"] == 18
    assert event["duration_ms"] == 25
    assert event["estimated_cost_usd"] == 0.0
    assert event["source"] == "pal"
    assert event["tool_name"] == "codereview"
    assert event["timestamp"].endswith("Z")
    assert "content" not in event


def test_cost_writer_appends_one_json_object_per_call(monkeypatch, tmp_path) -> None:
    target = tmp_path / "costs.jsonl"
    monkeypatch.setenv("PAL_COST_LOG_PATH", str(target))

    log_pal_cost(model="first", total_tokens=3)
    log_pal_cost(model="second", input_tokens=2, output_tokens=4)

    events = [json.loads(line) for line in target.read_text(encoding="utf-8").splitlines()]
    assert [event["model"] for event in events] == ["first", "second"]
    assert [event["total_tokens"] for event in events] == [3, 6]


@pytest.mark.asyncio
async def test_shared_model_call_records_returned_usage(monkeypatch) -> None:
    recorded = []

    class Provider:
        def generate_content(self, **kwargs):
            assert kwargs == {"prompt": "hello", "model_name": "example"}
            return SimpleNamespace(usage={"total_tokens": 3})

    monkeypatch.setattr(
        "tools.shared.model_call.log_model_response_cost",
        lambda response, **kwargs: recorded.append((response, kwargs)),
    )

    response = await call_model(Provider(), tool_name="chat", prompt="hello", model_name="example")

    assert recorded[0][0] is response
    assert recorded[0][1]["tool_name"] == "chat"
    assert recorded[0][1]["duration_ms"] >= 0


@pytest.mark.asyncio
async def test_usage_writer_failure_never_fails_model_call(monkeypatch) -> None:
    response = SimpleNamespace(usage={"total_tokens": 3})
    provider = SimpleNamespace(generate_content=lambda **kwargs: response)

    def fail_to_record(*args, **kwargs):
        raise OSError("telemetry path unavailable")

    monkeypatch.setattr("tools.shared.model_call.log_model_response_cost", fail_to_record)

    assert await call_model(provider, tool_name="chat", prompt="hello") is response
