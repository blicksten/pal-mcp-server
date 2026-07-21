"""Native Anthropic Claude API provider implementation."""

from __future__ import annotations

import base64
import logging
from typing import TYPE_CHECKING, ClassVar

import anthropic
from anthropic import Anthropic

from utils.env import get_env
from utils.image_utils import validate_image

from .base import ModelProvider
from .registries.anthropic import AnthropicModelRegistry
from .registry_provider_mixin import RegistryBackedProviderMixin
from .shared import ModelCapabilities, ModelResponse, ProviderType, RangeTemperatureConstraint

if TYPE_CHECKING:
    from tools.models import ToolModelCategory

logger = logging.getLogger(__name__)


class AnthropicRefusalError(RuntimeError):
    """Raised when Claude returns a policy refusal as a successful response."""


class AnthropicModelProvider(RegistryBackedProviderMixin, ModelProvider):
    """First-party Claude integration built on Anthropic's official SDK."""

    REGISTRY_CLASS = AnthropicModelRegistry
    MODEL_CAPABILITIES: ClassVar[dict[str, ModelCapabilities]] = {}

    _ADAPTIVE_THINKING_MODELS = frozenset({"claude-opus-4-8", "claude-sonnet-4-6"})
    _IMPLICIT_ADAPTIVE_THINKING_MODELS = frozenset({"claude-fable-5", "claude-sonnet-5"})
    _THINKING_RATIOS = {
        "minimal": 0.04,
        "low": 0.12,
        "medium": 0.33,
        "high": 0.67,
        "max": 1.0,
    }
    _EFFORT_BY_MODE = {
        "minimal": "low",
        "low": "low",
        "medium": "medium",
        "high": "high",
        "max": "max",
    }

    def __init__(self, api_key: str, **kwargs):
        self._ensure_registry()
        super().__init__(api_key, **kwargs)
        self._client = None
        self._base_url = kwargs.get("base_url") or get_env("ANTHROPIC_BASE_URL")
        self._timeout = self._resolve_timeout(kwargs.get("timeout"))
        self._invalidate_capability_cache()

    @staticmethod
    def _resolve_timeout(explicit_timeout: object) -> float:
        raw = explicit_timeout if explicit_timeout is not None else get_env("ANTHROPIC_TIMEOUT_S", "600")
        try:
            value = float(raw)
        except (TypeError, ValueError):
            logger.warning("Invalid ANTHROPIC_TIMEOUT_S value %r; using 600s", raw)
            return 600.0
        if value <= 0:
            logger.warning("ANTHROPIC_TIMEOUT_S must be positive; using 600s")
            return 600.0
        return value

    @property
    def client(self) -> Anthropic:
        """Lazily construct the official Anthropic client."""
        if self._client is None:
            client_kwargs = {
                "api_key": self.api_key,
                "timeout": self._timeout,
                "max_retries": 0,
            }
            if self._base_url:
                client_kwargs["base_url"] = self._base_url
            self._client = Anthropic(**client_kwargs)
        return self._client

    def get_provider_type(self) -> ProviderType:
        return ProviderType.ANTHROPIC

    def _finalise_capabilities(
        self,
        capabilities: ModelCapabilities,
        canonical_name: str,
        requested_name: str,
    ) -> ModelCapabilities:
        capabilities.provider = ProviderType.ANTHROPIC
        if capabilities.supports_temperature:
            capabilities.temperature_constraint = RangeTemperatureConstraint(0.0, 1.0, 0.3)
        return capabilities

    def _raise_unsupported_model(self, model_name: str) -> None:
        raise ValueError(f"Unsupported Anthropic model: {model_name}")

    def generate_content(
        self,
        prompt: str,
        model_name: str,
        system_prompt: str | None = None,
        temperature: float = 0.3,
        max_output_tokens: int | None = None,
        thinking_mode: str = "medium",
        images: list[str] | None = None,
        **kwargs,
    ) -> ModelResponse:
        self.validate_parameters(model_name, temperature)
        capabilities = self.get_capabilities(model_name)
        resolved_model = self._resolve_model_name(model_name)

        max_tokens = self._resolve_max_tokens(max_output_tokens, capabilities)
        request = {
            "model": resolved_model,
            "max_tokens": max_tokens,
            "messages": [{"role": "user", "content": self._build_user_content(prompt, images, capabilities)}],
        }
        if system_prompt:
            request["system"] = system_prompt

        self._apply_thinking(request, resolved_model, capabilities, thinking_mode, max_tokens)

        effective_temperature = capabilities.get_effective_temperature(temperature)
        if effective_temperature is not None and "thinking" not in request:
            request["temperature"] = effective_temperature

        stop_sequences = kwargs.get("stop_sequences") or kwargs.get("stop")
        if stop_sequences:
            request["stop_sequences"] = [stop_sequences] if isinstance(stop_sequences, str) else stop_sequences

        attempt_counter = {"value": 0}

        def _attempt() -> ModelResponse:
            attempt_counter["value"] += 1
            if max_tokens > 21_333:
                with self.client.messages.stream(**request) as stream:
                    response = stream.get_final_message()
            else:
                response = self.client.messages.create(**request)
            self._raise_if_refusal(response)
            content = "\n".join(
                block.text for block in response.content if getattr(block, "type", None) == "text" and block.text
            )
            usage = self._extract_usage(response)
            return ModelResponse(
                content=content,
                usage=usage,
                model_name=getattr(response, "model", None) or resolved_model,
                friendly_name="Anthropic Claude",
                provider=ProviderType.ANTHROPIC,
                metadata={
                    "finish_reason": getattr(response, "stop_reason", None),
                    "stop_sequence": getattr(response, "stop_sequence", None),
                    "thinking_mode": thinking_mode if capabilities.supports_extended_thinking else None,
                },
            )

        try:
            return self._run_with_retries(
                operation=_attempt,
                max_attempts=2,
                delays=[3],
                log_prefix=f"Anthropic API ({resolved_model})",
            )
        except Exception as exc:
            attempts = max(attempt_counter["value"], 1)
            raise RuntimeError(
                f"Anthropic API error for model {resolved_model} after {attempts} attempt"
                f"{'s' if attempts > 1 else ''}: {exc}"
            ) from exc

    @staticmethod
    def _raise_if_refusal(response) -> None:
        """Turn Fable's HTTP-200 refusal into an explicit non-retryable error."""
        if getattr(response, "stop_reason", None) != "refusal":
            return

        details = getattr(response, "stop_details", None)
        category = getattr(details, "category", None)
        explanation = getattr(details, "explanation", None)
        context = ", ".join(part for part in (category, explanation) if part)
        suffix = f" ({context})" if context else ""
        raise AnthropicRefusalError(f"Anthropic model refused the request{suffix}")

    @staticmethod
    def _resolve_max_tokens(requested: int | None, capabilities: ModelCapabilities) -> int:
        default = min(capabilities.max_output_tokens or 32_768, 32_768)
        raw = requested if requested is not None else get_env("ANTHROPIC_MAX_OUTPUT_TOKENS", str(default))
        try:
            value = int(raw)
        except (TypeError, ValueError):
            value = default
        value = max(1, value)
        if capabilities.max_output_tokens:
            value = min(value, capabilities.max_output_tokens)
        return value

    def _apply_thinking(
        self,
        request: dict,
        model_name: str,
        capabilities: ModelCapabilities,
        thinking_mode: str,
        max_tokens: int,
    ) -> None:
        if not capabilities.supports_extended_thinking:
            return

        mode = thinking_mode if thinking_mode in self._THINKING_RATIOS else "medium"
        if model_name in self._IMPLICIT_ADAPTIVE_THINKING_MODELS:
            request["output_config"] = {"effort": self._EFFORT_BY_MODE[mode]}
            return

        if model_name in self._ADAPTIVE_THINKING_MODELS:
            request["thinking"] = {"type": "adaptive"}
            request["output_config"] = {"effort": self._EFFORT_BY_MODE[mode]}
            return

        if capabilities.max_thinking_tokens <= 0 or max_tokens <= 1024:
            return
        budget = int(capabilities.max_thinking_tokens * self._THINKING_RATIOS[mode])
        budget = max(1024, min(budget, max_tokens - 1))
        request["thinking"] = {"type": "enabled", "budget_tokens": budget}

    @staticmethod
    def _build_user_content(
        prompt: str,
        images: list[str] | None,
        capabilities: ModelCapabilities,
    ):
        if not images:
            return prompt
        if not capabilities.supports_images:
            logger.warning(
                "Model %s does not support images; ignoring %d image(s)", capabilities.model_name, len(images)
            )
            return prompt

        blocks = []
        for image_path in images:
            try:
                image_bytes, mime_type = validate_image(image_path, capabilities.max_image_size_mb or None)
            except ValueError as exc:
                logger.warning("Skipping invalid image %s: %s", image_path, exc)
                continue
            blocks.append(
                {
                    "type": "image",
                    "source": {
                        "type": "base64",
                        "media_type": mime_type,
                        "data": base64.b64encode(image_bytes).decode("ascii"),
                    },
                }
            )
        blocks.append({"type": "text", "text": prompt})
        return blocks

    @staticmethod
    def _extract_usage(response) -> dict[str, int]:
        raw = getattr(response, "usage", None)
        input_tokens = int(getattr(raw, "input_tokens", 0) or 0)
        output_tokens = int(getattr(raw, "output_tokens", 0) or 0)
        usage = {
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "total_tokens": input_tokens + output_tokens,
        }
        for name in ("cache_creation_input_tokens", "cache_read_input_tokens"):
            value = int(getattr(raw, name, 0) or 0)
            if value:
                usage[name] = value
        return usage

    def _is_error_retryable(self, error: Exception) -> bool:
        if isinstance(error, (anthropic.APITimeoutError, anthropic.APIConnectionError)):
            return True
        status_code = getattr(error, "status_code", None)
        return isinstance(status_code, int) and status_code >= 500

    def get_preferred_model(self, category: ToolModelCategory, allowed_models: list[str]) -> str | None:
        from tools.models import ToolModelCategory

        if not allowed_models:
            return None

        if category == ToolModelCategory.EXTENDED_REASONING:
            preferences = ["claude-fable-5", "claude-opus-4-8", "claude-sonnet-5", "claude-sonnet-4-6"]
        elif category == ToolModelCategory.FAST_RESPONSE:
            preferences = ["claude-haiku-4-5-20251001", "claude-sonnet-5", "claude-sonnet-4-6"]
        else:
            preferences = ["claude-sonnet-5", "claude-opus-4-8", "claude-fable-5", "claude-sonnet-4-6"]

        return next((model for model in preferences if model in allowed_models), allowed_models[0])

    def close(self) -> None:
        if self._client is not None:
            self._client.close()
            self._client = None


AnthropicModelProvider._ensure_registry()
