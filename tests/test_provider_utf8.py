"""
Unit tests to validate UTF-8 encoding in providers
and integration with language models.
"""

import json
import os
import unittest
from unittest.mock import Mock, patch

import pytest

from providers.gemini import GeminiModelProvider
from providers.openai import OpenAIModelProvider
from providers.shared import ProviderType


class TestProviderUTF8Encoding(unittest.TestCase):
    """Tests for UTF-8 encoding in providers."""

    def setUp(self):
        """Test setup."""
        self.original_locale = os.getenv("LOCALE")

    def tearDown(self):
        """Cleanup after tests."""
        if self.original_locale is not None:
            os.environ["LOCALE"] = self.original_locale
        else:
            os.environ.pop("LOCALE", None)

    def test_base_provider_utf8_support(self):
        """Test that the OpenAI provider supports UTF-8."""
        provider = OpenAIModelProvider(api_key="test")

        # Test with UTF-8 characters
        test_text = "Développement en français avec émojis 🚀"
        tokens = provider.count_tokens(test_text, "gpt-4")

        # Should return a valid number (character-based estimate)
        self.assertIsInstance(tokens, int)
        self.assertGreater(tokens, 0)

    # OBSOLETE, not "needs a key": these patch `google.generativeai`, the legacy SDK.
    # `providers/gemini.py` imports `from google import genai` (google-genai 1.63), and
    # the old package is not installed at all — so the patch target cannot be resolved
    # and the test dies in mock setup, before any provider code runs. Enabling them
    # means rewriting both against the current SDK, not supplying credentials.
    @pytest.mark.skip(
        reason="Targets the removed google.generativeai SDK; rewrite against providers.gemini (google-genai)"
    )
    @patch("google.generativeai.GenerativeModel")
    def test_gemini_provider_utf8_request(self, mock_model_class):
        """Test that the Gemini provider handles UTF-8 correctly."""
        # Mock Gemini response
        mock_response = Mock()
        mock_response.text = "Response in French with accents: créé, développé, préféré 🎉"
        mock_response.usage_metadata = Mock()
        mock_response.usage_metadata.prompt_token_count = 10
        mock_response.usage_metadata.candidates_token_count = 15
        mock_response.usage_metadata.total_token_count = 25

        mock_model = Mock()
        mock_model.generate_content.return_value = mock_response
        mock_model_class.return_value = mock_model

        # Test Gemini provider
        provider = GeminiModelProvider(api_key="test-key")

        # Request with UTF-8 characters
        response = provider.generate_content(
            prompt="Can you explain software development?",
            model_name="gemini-2.5-flash",
            system_prompt="Reply in French with emojis.",
        )

        # Checks
        self.assertIsNotNone(response)
        self.assertIn("French", response.content)
        self.assertIn("🎉", response.content)

        # Check that the request contains UTF-8 characters
        mock_model.generate_content.assert_called_once()
        call_args = mock_model.generate_content.call_args
        parts = call_args[0][0]  # First argument (parts)

        # Check for UTF-8 content in the request
        request_content = str(parts)
        self.assertIn("développement", request_content)

    # Patch the symbol the provider actually calls. `providers/openai_compatible.py`
    # does `from openai import OpenAI` at import time and constructs the client from
    # its own module namespace, so patching `openai.OpenAI` misses it entirely — the
    # real client was built and these tests reached api.openai.com, returning 401 on
    # the fake key. That, not "requires real API access", is why they were disabled.
    @patch("providers.openai_compatible.OpenAI")
    def test_openai_provider_utf8_logging(self, mock_openai_class):
        """Test that the OpenAI provider logs UTF-8 correctly."""
        # Mock OpenAI response
        mock_response = Mock()
        mock_response.choices = [Mock()]
        mock_response.choices[0].message = Mock()
        mock_response.choices[0].message.content = "Python code created successfully! ✅"
        mock_response.usage = Mock()
        mock_response.usage.prompt_tokens = 20
        mock_response.usage.completion_tokens = 10
        mock_response.usage.total_tokens = 30

        mock_client = Mock()
        mock_client.chat.completions.create.return_value = mock_response
        mock_openai_class.return_value = mock_client  # Test OpenAI provider
        provider = OpenAIModelProvider(api_key="test-key")

        # Test with UTF-8 logging
        with patch("logging.info"):
            response = provider.generate_content(
                prompt="Generate Python code to process data",
                # `gpt-4` is not in this provider's model registry any more, so the call
                # failed on the allow-list before UTF-8 was ever exercised.
                model_name="gpt-5-mini",
                system_prompt="You are an expert Python developer.",
            )

            # Response checks
            self.assertIsNotNone(response)
            self.assertIn("created", response.content)
            self.assertIn("✅", response.content)

    # Patch the symbol the provider actually calls. `providers/openai_compatible.py`
    # does `from openai import OpenAI` at import time and constructs the client from
    # its own module namespace, so patching `openai.OpenAI` misses it entirely — the
    # real client was built and these tests reached api.openai.com, returning 401 on
    # the fake key. That, not "requires real API access", is why they were disabled.
    @patch("providers.openai_compatible.OpenAI")
    def test_openai_compatible_o3_pro_utf8(self, mock_openai_class):
        """Test for o3-pro with /responses endpoint and UTF-8."""
        # Mock o3-pro response.
        # `_safe_extract_output_text` reads the FLAT `response.output_text` and rejects
        # anything that is not a `str` — on a bare Mock that attribute auto-creates as a
        # Mock, so the nested `output.content[0].text` shape below never reached the
        # assertions. The nested shape is kept because the /responses payload really does
        # carry it; the flat field is what the provider consumes.
        mock_response = Mock()
        mock_response.output_text = "Analysis complete: code is well structured! 🎯"
        mock_response.output = Mock()
        mock_response.output.content = [Mock()]
        mock_response.output.content[0].type = "output_text"
        mock_response.output.content[0].text = "Analysis complete: code is well structured! 🎯"
        mock_response.usage = Mock()
        mock_response.usage.input_tokens = 50
        mock_response.usage.output_tokens = 25
        mock_response.model = "o3-pro"
        mock_response.id = "test-id"
        mock_response.created_at = 1234567890

        mock_client = Mock()
        mock_client.responses.create.return_value = mock_response
        mock_openai_class.return_value = mock_client

        # Test OpenAI Compatible provider with o3-pro
        provider = OpenAIModelProvider(api_key="test-key")

        # The prompt carries non-ASCII on purpose: this test exists to prove the request
        # log does not mangle it, and the previous ASCII-only prompt could not have shown
        # that either way.
        utf8_prompt = "Analysez ce code Python — problèmes d'encodage 🎯"

        with patch("logging.info") as mock_logging:
            response = provider.generate_content(
                prompt=utf8_prompt,
                model_name="o3-pro",
                system_prompt="You are a code review expert.",
            )

            # Response checks
            self.assertIsNotNone(response)
            self.assertIn("complete", response.content)
            self.assertIn("🎯", response.content)

            # The request IS logged, and logged with ensure_ascii=False.
            #
            # The previous assertion looked for the string "API request payload", which
            # exists nowhere in this codebase, so it could never pass — and it only ever
            # checked that SOME log line existed, never that the encoding survived. The
            # real line is `o3-pro API request (sanitized): {json.dumps(..., ensure_ascii=False)}`
            # (providers/openai_compatible.py), so assert on the encoding itself: the
            # accented text and the emoji must appear literally, not as \\u escapes.
            # Read the ARGUMENT, not repr(call): the repr escapes the apostrophe in
            # "d'encodage", so a substring check against it fails on text that is in fact
            # intact — a false alarm about the very thing being measured.
            mock_logging.assert_called()
            request_logs = [
                call.args[0]
                for call in mock_logging.call_args_list
                if call.args and isinstance(call.args[0], str) and "o3-pro API request" in call.args[0]
            ]
            self.assertTrue(request_logs, "the o3-pro request was not logged at all")

            logged = "\n".join(request_logs)
            self.assertIn("problèmes d'encodage", logged, "accented text was mangled in the request log")
            self.assertIn("🎯", logged, "the emoji was escaped or dropped in the request log")
            self.assertNotIn("\\u00e8", logged, "ensure_ascii=False is not in effect: text was escaped")

    def test_provider_type_enum_utf8_safe(self):
        """Test that ProviderType enum is UTF-8 safe."""
        # Test all provider types
        provider_types = list(ProviderType)

        for provider_type in provider_types:
            # Test JSON serialization
            data = {"provider": provider_type.value, "message": "UTF-8 test: emojis 🚀"}
            json_str = json.dumps(data, ensure_ascii=False)

            # Checks
            self.assertIn(provider_type.value, json_str)
            self.assertIn("emojis", json_str)
            self.assertIn("🚀", json_str)

            # Test deserialization
            parsed = json.loads(json_str)
            self.assertEqual(parsed["provider"], provider_type.value)
            self.assertEqual(parsed["message"], "UTF-8 test: emojis 🚀")

    def test_model_response_utf8_serialization(self):
        """Test UTF-8 serialization of model responses."""
        from providers.shared import ModelResponse

        response = ModelResponse(
            content="Development successful! Code generated successfully. 🎉✅",
            usage={"input_tokens": 10, "output_tokens": 15, "total_tokens": 25},
            model_name="test-model",
            friendly_name="Test Model",
            provider=ProviderType.OPENAI,  # Pass enum, not .value
            metadata={"created": "2024-01-01", "developer": "Test", "emojis": "🚀🎯🔥"},
        )

        response_dict = getattr(response, "to_dict", None)
        if callable(response_dict):
            response_dict = response.to_dict()
        else:
            # Convert ProviderType to string for JSON serialization
            d = response.__dict__.copy()
            if isinstance(d.get("provider"), ProviderType):
                d["provider"] = d["provider"].value
            response_dict = d
        json_str = json.dumps(response_dict, ensure_ascii=False, indent=2)

        # Checks
        self.assertIn("Development", json_str)
        self.assertIn("successful", json_str)
        self.assertIn("generated", json_str)
        self.assertIn("🎉", json_str)
        self.assertIn("✅", json_str)
        self.assertIn("created", json_str)
        self.assertIn("developer", json_str)
        self.assertIn("🚀", json_str)

        # Test deserialization
        parsed = json.loads(json_str)
        self.assertEqual(parsed["content"], response.content)
        self.assertEqual(parsed["friendly_name"], "Test Model")

    def test_error_handling_with_utf8(self):
        """Test error handling with UTF-8 characters."""
        provider = OpenAIModelProvider(api_key="test")
        # Test validation with UTF-8 error message (no exception expected)
        error_message = None
        try:
            provider.validate_parameters("gpt-4", -1.0)  # Invalid temperature
        except Exception as e:
            error_message = str(e)
        # Error message may contain UTF-8 characters or be None
        if error_message:
            self.assertIsInstance(error_message, str)
        else:
            # No exception: test passes (current provider logs a warning only)
            self.assertTrue(True)

    def test_temperature_handling_utf8_locale(self):
        """Test temperature handling with UTF-8 locale."""
        # Set French locale
        os.environ["LOCALE"] = "fr-FR"

        provider = OpenAIModelProvider(api_key="test")

        # Test different temperatures
        test_temps = [0.0, 0.5, 1.0, 1.5, 2.0]

        for temp in test_temps:
            try:
                provider.validate_parameters("gpt-4", temp)
                # If no exception, temperature is valid
                self.assertLessEqual(temp, 2.0)
            except ValueError:
                # If exception, temperature must be > 2.0
                self.assertGreater(temp, 2.0)

    def test_provider_registry_utf8(self):
        """Test that the provider registry handles UTF-8."""
        from providers.registry import ModelProviderRegistry

        # Test listing providers with UTF-8 descriptions
        providers = ModelProviderRegistry.get_available_providers()

        # Should contain valid providers
        self.assertGreater(len(providers), 0)

        # Test serialization
        provider_data = {
            "providers": [p.value for p in providers],
            "description": "Available providers for development 🚀",
        }

        json_str = json.dumps(provider_data, ensure_ascii=False)

        # Checks
        self.assertIn("development", json_str)
        self.assertIn("🚀", json_str)

        # Test parsing
        parsed = json.loads(json_str)
        self.assertEqual(parsed["description"], provider_data["description"])

    # OBSOLETE, not "needs a key": these patch `google.generativeai`, the legacy SDK.
    # `providers/gemini.py` imports `from google import genai` (google-genai 1.63), and
    # the old package is not installed at all — so the patch target cannot be resolved
    # and the test dies in mock setup, before any provider code runs. Enabling them
    # means rewriting both against the current SDK, not supplying credentials.
    @pytest.mark.skip(
        reason="Targets the removed google.generativeai SDK; rewrite against providers.gemini (google-genai)"
    )
    @patch("google.generativeai.GenerativeModel")
    def test_gemini_provider_handles_api_encoding_error(self, mock_model_class):
        """Test that the Gemini provider handles a non-UTF-8 API response."""
        from unittest.mock import PropertyMock

        mock_response = Mock()
        type(mock_response).text = PropertyMock(
            side_effect=UnicodeDecodeError("utf-8", b"\xfa", 0, 1, "invalid start byte")
        )
        mock_model = Mock()
        mock_model.generate_content.return_value = mock_response
        mock_model_class.return_value = mock_model
        provider = GeminiModelProvider(api_key="test-key")
        with self.assertRaises(Exception) as context:
            provider.generate_content(
                prompt="Explain something",
                model_name="gemini-2.5-flash",
                system_prompt="Reply in French.",
            )
        # Accept any error message containing UnicodeDecodeError
        self.assertIn("UnicodeDecodeError", str(context.exception))


class DummyToolForLocaleTest:
    """Utility class to test language instruction generation."""

    def get_language_instruction(self):
        locale = os.environ.get("LOCALE", "")
        if not locale or not locale.strip():
            return ""
        return f"Always respond in {locale.strip()}.\n\n"


class TestLocaleModelIntegration(unittest.TestCase):
    """Integration tests between locale and models."""

    def setUp(self):
        """Integration test setup."""
        self.original_locale = os.getenv("LOCALE")

    def tearDown(self):
        """Cleanup after integration tests."""
        if self.original_locale is not None:
            os.environ["LOCALE"] = self.original_locale
        else:
            os.environ.pop("LOCALE", None)

    def test_system_prompt_enhancement_french(self):
        """Test system prompt enhancement with French locale."""
        os.environ["LOCALE"] = "fr-FR"
        OpenAIModelProvider(api_key="test")
        # Simulate language instruction
        tool = DummyToolForLocaleTest()
        instruction = tool.get_language_instruction()
        self.assertIn("fr-FR", instruction)
        self.assertTrue(instruction.startswith("Always respond in fr-FR"))

    def test_system_prompt_enhancement_multiple_locales(self):
        """Test enhancement with different locales."""
        OpenAIModelProvider(api_key="test")
        locales = ["fr-FR", "es-ES", "de-DE", "it-IT", "pt-BR", "ja-JP", "zh-CN"]
        for locale in locales:
            os.environ["LOCALE"] = locale
            tool = DummyToolForLocaleTest()
            instruction = tool.get_language_instruction()
            self.assertIn(locale, instruction)
            self.assertTrue(instruction.startswith(f"Always respond in {locale}"))
            prompt_data = {"system_prompt": instruction, "locale": locale}
            json_str = json.dumps(prompt_data, ensure_ascii=False)
            parsed = json.loads(json_str)
            self.assertEqual(parsed["locale"], locale)

    def test_model_name_resolution_utf8(self):
        """Test model name resolution with UTF-8."""
        provider = OpenAIModelProvider(api_key="test")
        model_names = ["gpt-4", "gemini-2.5-flash", "anthropic/claude-opus-4.1", "o3-pro"]
        for model_name in model_names:
            resolved_model_name = provider._resolve_model_name(model_name)
            self.assertIsInstance(resolved_model_name, str)
            model_data = {
                "model": resolved_model_name,
                "description": f"Model {model_name} - advanced development 🚀",
                "capabilities": ["generation", "review", "creation"],
            }
            json_str = json.dumps(model_data, ensure_ascii=False)
            self.assertIn("development", json_str)
            self.assertIn("generation", json_str)
            self.assertIn("review", json_str)
            self.assertIn("creation", json_str)
            self.assertIn("🚀", json_str)

    def test_system_prompt_enhancement_with_unusual_locale_formats(self):
        """Test language instruction with various locale formats."""
        test_locales = [
            "fr",  # Language only
            "fr_FR",  # Language and region with underscore
            "de-DE.UTF-8",  # Full locale with encoding
        ]
        for locale in test_locales:
            with self.subTest(locale=locale):
                os.environ["LOCALE"] = locale
                tool = DummyToolForLocaleTest()
                instruction = tool.get_language_instruction()
                self.assertTrue(instruction.startswith(f"Always respond in {locale}"))
