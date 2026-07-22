"""Tests for centralized environment normalization."""

from utils import env as env_config


def test_template_placeholder_in_process_environment_is_unset(monkeypatch):
    monkeypatch.setenv("PAL_TEST_API_KEY", "your_pal_test_api_key_here")
    env_config.reload_env({"PAL_MCP_FORCE_ENV_OVERRIDE": "false"})

    assert env_config.get_env("PAL_TEST_API_KEY") is None
    assert env_config.get_env("PAL_TEST_API_KEY", "fallback") == "fallback"


def test_real_process_environment_value_is_preserved(monkeypatch):
    monkeypatch.setenv("PAL_TEST_API_KEY", "real-provider-key")
    env_config.reload_env({"PAL_MCP_FORCE_ENV_OVERRIDE": "false"})

    assert env_config.get_env("PAL_TEST_API_KEY") == "real-provider-key"


def test_forced_dotenv_placeholder_is_unset(monkeypatch):
    monkeypatch.setenv("PAL_TEST_API_KEY", "real-provider-key")
    env_config.reload_env(
        {
            "PAL_MCP_FORCE_ENV_OVERRIDE": "true",
            "PAL_TEST_API_KEY": "your_pal_test_api_key_here",
        }
    )

    assert env_config.get_env("PAL_TEST_API_KEY") is None
