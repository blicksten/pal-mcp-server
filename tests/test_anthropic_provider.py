import os
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from providers.anthropic import AnthropicModelProvider
from providers.registry import ModelProviderRegistry
from providers.shared import ModelResponse, ProviderType
from tools.models import ToolModelCategory


@pytest.fixture(autouse=True)
def reset_restrictions():
    import utils.model_restrictions

    original = utils.model_restrictions._restriction_service
    utils.model_restrictions._restriction_service = None
    yield
    utils.model_restrictions._restriction_service = original


def anthropic_response(model):
    return SimpleNamespace(
        content=[SimpleNamespace(type="text", text="Claude response")],
        model=model,
        stop_reason="end_turn",
        stop_details=None,
        stop_sequence=None,
        usage=SimpleNamespace(
            input_tokens=11,
            output_tokens=7,
            cache_creation_input_tokens=0,
            cache_read_input_tokens=3,
        ),
    )


def test_capabilities_and_aliases():
    provider = AnthropicModelProvider(api_key="test-key")

    assert provider.get_provider_type() == ProviderType.ANTHROPIC
    assert provider.validate_model_name("opus")
    assert provider.validate_model_name("sonnet")
    assert provider.validate_model_name("haiku")
    assert provider.validate_model_name("fable")

    opus = provider.get_capabilities("opus")
    assert opus.model_name == "claude-opus-4-8"
    assert opus.provider == ProviderType.ANTHROPIC
    assert opus.context_window == 1_000_000
    assert not opus.supports_temperature

    fable = provider.get_capabilities("fable")
    assert fable.model_name == "claude-fable-5"
    assert fable.context_window == 1_000_000
    assert fable.max_output_tokens == 128_000


def test_current_anthropic_model_preferences():
    provider = AnthropicModelProvider(api_key="test-key")
    models = provider.list_models(include_aliases=False, respect_restrictions=False)

    assert provider.get_preferred_model(ToolModelCategory.EXTENDED_REASONING, models) == "claude-fable-5"
    assert provider.get_preferred_model(ToolModelCategory.BALANCED, models) == "claude-sonnet-5"
    assert provider.get_preferred_model(ToolModelCategory.FAST_RESPONSE, models) == "claude-haiku-4-5-20251001"


@patch("providers.anthropic.Anthropic")
def test_adaptive_thinking_request_omits_temperature(anthropic_class):
    client = Mock()
    client.messages.create.return_value = anthropic_response("claude-opus-4-8")
    anthropic_class.return_value = client
    provider = AnthropicModelProvider(api_key="test-key")

    result = provider.generate_content(
        prompt="Review this change",
        model_name="opus",
        system_prompt="Be precise",
        temperature=0.9,
        max_output_tokens=4096,
        thinking_mode="high",
    )

    request = client.messages.create.call_args.kwargs
    assert request["model"] == "claude-opus-4-8"
    assert request["system"] == "Be precise"
    assert request["thinking"] == {"type": "adaptive"}
    assert request["output_config"] == {"effort": "high"}
    assert "temperature" not in request

    assert isinstance(result, ModelResponse)
    assert result.content == "Claude response"
    assert result.provider == ProviderType.ANTHROPIC
    assert result.usage == {
        "input_tokens": 11,
        "output_tokens": 7,
        "total_tokens": 18,
        "cache_read_input_tokens": 3,
    }


@patch("providers.anthropic.Anthropic")
def test_sonnet_46_uses_adaptive_thinking_without_temperature(anthropic_class):
    client = Mock()
    client.messages.create.return_value = anthropic_response("claude-sonnet-4-6")
    anthropic_class.return_value = client
    provider = AnthropicModelProvider(api_key="test-key")

    provider.generate_content(
        prompt="Review this change",
        model_name="sonnet4.6",
        temperature=0.7,
        max_output_tokens=4096,
        thinking_mode="high",
    )

    request = client.messages.create.call_args.kwargs
    assert request["model"] == "claude-sonnet-4-6"
    assert "temperature" not in request
    assert request["thinking"] == {"type": "adaptive"}
    assert request["output_config"] == {"effort": "high"}


@patch("providers.anthropic.Anthropic")
def test_sonnet_5_uses_implicit_adaptive_thinking(anthropic_class):
    client = Mock()
    client.messages.create.return_value = anthropic_response("claude-sonnet-5")
    anthropic_class.return_value = client
    provider = AnthropicModelProvider(api_key="test-key")

    provider.generate_content(
        prompt="Review this change",
        model_name="sonnet",
        temperature=0.7,
        max_output_tokens=4096,
        thinking_mode="medium",
    )

    request = client.messages.create.call_args.kwargs
    assert "thinking" not in request
    assert "temperature" not in request
    assert request["output_config"] == {"effort": "medium"}


@patch("providers.anthropic.Anthropic")
def test_fable_5_uses_implicit_adaptive_thinking(anthropic_class):
    client = Mock()
    client.messages.create.return_value = anthropic_response("claude-fable-5")
    anthropic_class.return_value = client
    provider = AnthropicModelProvider(api_key="test-key")

    provider.generate_content(
        prompt="Review this change",
        model_name="fable",
        temperature=0.7,
        max_output_tokens=4096,
        thinking_mode="max",
    )

    request = client.messages.create.call_args.kwargs
    assert request["model"] == "claude-fable-5"
    assert "thinking" not in request
    assert "temperature" not in request
    assert request["output_config"] == {"effort": "max"}


@patch("providers.anthropic.Anthropic")
def test_fable_refusal_is_explicit_and_not_retried(anthropic_class):
    client = Mock()
    client.messages.create.return_value = SimpleNamespace(
        content=[],
        model="claude-fable-5",
        stop_reason="refusal",
        stop_details=SimpleNamespace(category="cyber", explanation="Request declined"),
        stop_sequence=None,
        usage=SimpleNamespace(input_tokens=11, output_tokens=0),
    )
    anthropic_class.return_value = client
    provider = AnthropicModelProvider(api_key="test-key")

    with pytest.raises(RuntimeError, match="refused the request.*cyber.*Request declined"):
        provider.generate_content(
            prompt="Review this change",
            model_name="fable",
            max_output_tokens=4096,
        )

    client.messages.create.assert_called_once()


@patch("providers.anthropic.Anthropic")
def test_large_haiku_response_uses_streaming_and_manual_thinking(anthropic_class):
    client = Mock()
    stream = Mock()
    stream.__enter__ = Mock(return_value=stream)
    stream.__exit__ = Mock(return_value=False)
    stream.get_final_message.return_value = anthropic_response("claude-haiku-4-5-20251001")
    client.messages.stream.return_value = stream
    anthropic_class.return_value = client
    provider = AnthropicModelProvider(api_key="test-key")

    provider.generate_content(
        prompt="Review this change",
        model_name="haiku",
        temperature=0.7,
        max_output_tokens=32768,
        thinking_mode="low",
    )

    request = client.messages.stream.call_args.kwargs
    assert "temperature" not in request
    assert request["thinking"] == {"type": "enabled", "budget_tokens": 1966}
    client.messages.create.assert_not_called()


def test_registry_creates_native_anthropic_provider():
    registry = ModelProviderRegistry()
    original_providers = registry._providers.copy()
    original_instances = registry._initialized_providers.copy()
    try:
        registry._providers.clear()
        registry._initialized_providers.clear()
        ModelProviderRegistry.register_provider(ProviderType.ANTHROPIC, AnthropicModelProvider)
        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "test-key"}, clear=True):
            provider = ModelProviderRegistry.get_provider(ProviderType.ANTHROPIC)
        assert isinstance(provider, AnthropicModelProvider)
        assert provider.api_key == "test-key"
    finally:
        registry._providers.clear()
        registry._providers.update(original_providers)
        registry._initialized_providers.clear()
        registry._initialized_providers.update(original_instances)


def test_server_configures_anthropic_as_a_native_provider():
    from server import configure_providers

    registry = ModelProviderRegistry()
    original_providers = registry._providers.copy()
    original_instances = registry._initialized_providers.copy()
    try:
        registry._providers.clear()
        registry._initialized_providers.clear()
        with patch.dict(
            os.environ,
            {
                "ANTHROPIC_API_KEY": "test-key",
                "GEMINI_API_KEY": "",
                "OPENAI_API_KEY": "",
                "AZURE_OPENAI_API_KEY": "",
                "XAI_API_KEY": "",
                "DIAL_API_KEY": "",
                "OPENROUTER_API_KEY": "",
                "CUSTOM_API_URL": "",
            },
            clear=True,
        ):
            configure_providers()
        assert ModelProviderRegistry.get_available_providers() == [ProviderType.ANTHROPIC]
    finally:
        registry._providers.clear()
        registry._providers.update(original_providers)
        registry._initialized_providers.clear()
        registry._initialized_providers.update(original_instances)
