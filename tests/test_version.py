from unittest.mock import patch

import pytest

from tools.version import VersionTool, compare_versions, parse_version


def test_parse_version_accepts_release_suffixes() -> None:
    assert parse_version("9.9.0-fork") == (9, 9, 0)
    assert parse_version("9.9.0+fork.1") == (9, 9, 0)


def test_parse_version_defaults_missing_components() -> None:
    assert parse_version("9") == (9, 0, 0)
    assert parse_version("9.8") == (9, 8, 0)


def test_parse_version_rejects_non_version_prefix() -> None:
    assert parse_version("fork-9.9.0") == (0, 0, 0)


def test_fork_version_is_ahead_of_older_upstream() -> None:
    assert compare_versions("9.9.0-fork", "9.8.2") == 1


@pytest.mark.asyncio
async def test_version_output_lists_all_native_provider_families() -> None:
    with (
        patch("tools.version.fetch_github_version", return_value=None),
        patch("providers.registry.ModelProviderRegistry.get_provider", return_value=None),
        patch("providers.registry.ModelProviderRegistry.get_available_models", return_value={}),
    ):
        result = await VersionTool().execute({})

    output = result[0].text
    assert "**OpenAI**" in output
    assert "**Anthropic Claude**" in output
    assert "**Azure OpenAI**" in output
